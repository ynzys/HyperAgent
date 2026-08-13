"""Official MCP SDK adapter used by connection tests and Run resolution."""

from __future__ import annotations

import os
import re
import asyncio
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, AsyncIterator, Mapping

from pydantic import BaseModel, ConfigDict, Field

from .mcp import McpManager, McpScope, McpTransport, normalize_transport

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


class McpToolDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)


class McpPromptDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    arguments: list[dict[str, Any]] = Field(default_factory=list)


class McpResourceDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uri: str
    name: str | None = None
    description: str | None = None
    mime_type: str | None = None


class McpDiscoveryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tools: list[McpToolDescriptor] = Field(default_factory=list)
    prompts: list[McpPromptDescriptor] = Field(default_factory=list)
    resources: list[McpResourceDescriptor] = Field(default_factory=list)


class McpConnectionError(RuntimeError):
    """Connection/initialization failure safe to show in Settings."""


def _expand(value: str, *, field: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        resolved = os.environ.get(name)
        if resolved:
            return resolved
        if default is not None:
            return default
        raise McpConnectionError(f"{field} references unset environment variable {name}")

    result = _ENV_REF.sub(replace, value)
    if "${" in result:
        raise McpConnectionError(f"{field} contains a malformed environment reference")
    return result


def _expanded_mapping(values: Mapping[str, Any], *, field: str) -> dict[str, str]:
    return {str(key): _expand(str(value), field=f"{field}.{key}") for key, value in values.items()}


def connection_from_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """Translate the persisted wrapper into langchain-mcp-adapters input."""

    transport = normalize_transport(config.get("type"), command=config.get("command"), url=config.get("url"))
    connection: dict[str, Any] = {"transport": transport}
    if transport == "stdio":
        connection["command"] = _expand(str(config["command"]), field="command")
        connection["args"] = [_expand(str(value), field=f"args[{index}]") for index, value in enumerate(config.get("args", []))]
        # MCP's stdio adapter receives an explicit environment mapping. Merge
        # with the host environment so installed commands resolve naturally.
        env = dict(os.environ)
        env.update(_expanded_mapping(config.get("env", {}), field="env"))
        connection["env"] = env
    else:
        connection["url"] = _expand(str(config["url"]), field="url")
        connection["headers"] = _expanded_mapping(config.get("headers", {}), field="headers")
    return connection


async def _paged(session: Any, method_name: str) -> list[Any]:
    values: list[Any] = []
    cursor: str | None = None
    while True:
        result = await getattr(session, method_name)(cursor)
        values.extend(getattr(result, method_name.removeprefix("list_") , []) or [])
        cursor = getattr(result, "nextCursor", None)
        if not cursor:
            return values


async def enumerate_session(session: Any) -> McpDiscoveryResult:
    """Enumerate all supported MCP capabilities, following pagination."""

    tools = await _paged(session, "list_tools")
    try:
        prompts = await _paged(session, "list_prompts")
    except Exception:
        prompts = []
    try:
        resources = await _paged(session, "list_resources")
    except Exception:
        resources = []
    return McpDiscoveryResult(
        tools=[McpToolDescriptor(name=item.name, description=getattr(item, "description", None), input_schema=getattr(item, "inputSchema", {}) or {}) for item in tools],
        prompts=[McpPromptDescriptor(name=item.name, description=getattr(item, "description", None), arguments=[argument.model_dump(mode="json") if hasattr(argument, "model_dump") else dict(argument) for argument in (getattr(item, "arguments", None) or [])]) for item in prompts],
        resources=[McpResourceDescriptor(uri=str(item.uri), name=getattr(item, "name", None), description=getattr(item, "description", None), mime_type=getattr(item, "mimeType", None)) for item in resources],
    )


@dataclass
class McpAdapter:
    manager: McpManager

    @asynccontextmanager
    async def session(self, scope: McpScope, server_id: str, project_path=None) -> AsyncIterator[Any]:
        config = self.manager.server_config(scope, server_id, project_path)
        if not bool(config.get("enabled", False)):
            raise McpConnectionError(f"MCP server '{server_id}' is disabled")
        if not bool(config.get("trusted", False)):
            raise McpConnectionError(f"MCP server '{server_id}' is not trusted")
        from langchain_mcp_adapters.sessions import create_session

        try:
            async with create_session(connection_from_config(config)) as session:
                await session.initialize()
                yield session
        except McpConnectionError:
            raise
        except Exception as exc:
            raise McpConnectionError(f"MCP server '{server_id}' connection failed: {exc}") from exc

    async def discover(self, scope: McpScope, server_id: str, project_path=None) -> McpDiscoveryResult:
        async with self.session(scope, server_id, project_path) as session:
            return await enumerate_session(session)


def _parse_capability_ref(value: str) -> tuple[McpScope, str]:
    parts = value.split(":", 2)
    if len(parts) != 3 or parts[0] != "mcp" or parts[1] not in {"global", "project"} or not parts[2].strip():
        raise McpConnectionError(f"Invalid MCP capability reference '{value}'")
    return parts[1], parts[2]


class McpRunToolSet:
    """Keep Run MCP sessions on one asyncio loop and expose sync LangChain tools.

    DeepAgents 0.6.x drives ``agent.stream`` synchronously. The MCP SDK and
    LangChain adapter are async, so this bridge owns a private loop for the
    lifetime of one Run. Each wrapper blocks only while its corresponding MCP
    request executes; no process or HTTP session is recreated per call.
    """

    def __init__(self, manager: McpManager, refs: tuple[str, ...], project_path: Path) -> None:
        self.manager = manager
        self.refs = refs
        self.project_path = project_path
        self.tools: list[Any] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._closed = False
        self._startup_error: BaseException | None = None
        self._stack: AsyncExitStack | None = None

    def start(self) -> list[Any]:
        if not self.refs:
            return []
        self._thread = threading.Thread(target=self._thread_main, name="hyperagent-mcp-run", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=30):
            self.close()
            raise McpConnectionError("MCP Run session initialization timed out")
        if self._startup_error:
            error = self._startup_error
            self.close()
            if isinstance(error, McpConnectionError):
                raise error
            raise McpConnectionError(f"MCP Run session initialization failed: {error}") from error
        return list(self.tools)

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._open())
            self._ready.set()
            loop.run_forever()
        except BaseException as exc:
            self._startup_error = exc
            self._ready.set()
        finally:
            try:
                loop.run_until_complete(self._close_async())
            except BaseException:
                pass
            loop.close()

    async def _open(self) -> None:
        from langchain_mcp_adapters.sessions import create_session
        from langchain_mcp_adapters.tools import convert_mcp_tool_to_langchain_tool
        from langchain_core.tools import StructuredTool

        self._stack = AsyncExitStack()
        try:
            for ref in self.refs:
                scope, server_id = _parse_capability_ref(ref)
                config = self.manager.server_config(scope, server_id, self.project_path)
                if not bool(config.get("enabled", False)):
                    raise McpConnectionError(f"MCP server '{server_id}' is disabled")
                if not bool(config.get("trusted", False)):
                    raise McpConnectionError(f"MCP server '{server_id}' is not trusted")
                session = await self._stack.enter_async_context(create_session(connection_from_config(config)))
                await session.initialize()
                raw_tools = await _paged(session, "list_tools")
                allowlist = set(config.get("toolAllowlist", []))
                denylist = set(config.get("toolDenylist", []))
                for raw_tool in raw_tools:
                    if allowlist and raw_tool.name not in allowlist:
                        continue
                    if raw_tool.name in denylist:
                        continue
                    async_tool = convert_mcp_tool_to_langchain_tool(
                        session,
                        raw_tool,
                        server_name=f"{scope}_{server_id}",
                        tool_name_prefix=True,
                    )
                    qualified_name = f"mcp__{scope}__{server_id}__{raw_tool.name}"

                    def call_sync(_tool=async_tool, **kwargs: Any) -> Any:
                        return self._submit(_tool.ainvoke(kwargs))

                    self.tools.append(StructuredTool.from_function(
                        func=call_sync,
                        name=qualified_name,
                        description=raw_tool.description or "MCP tool",
                        args_schema=async_tool.args_schema,
                    ))
        except BaseException:
            await self._close_async()
            raise

    def _submit(self, coroutine: Any) -> Any:
        if self._closed or self._loop is None:
            raise McpConnectionError("MCP Run session is closed")
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        try:
            return future.result(timeout=300)
        except Exception:
            future.cancel()
            raise

    async def _close_async(self) -> None:
        if self._stack is not None:
            stack, self._stack = self._stack, None
            await stack.aclose()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        loop, thread = self._loop, self._thread
        if loop is not None and loop.is_running():
            future = asyncio.run_coroutine_threadsafe(self._close_async(), loop)
            try:
                future.result(timeout=10)
            except Exception:
                future.cancel()
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=10)
