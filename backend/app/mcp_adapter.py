"""Official MCP SDK adapter used by connection tests and Run resolution."""

from __future__ import annotations

import os
import re
import asyncio
import threading
import time
from ipaddress import ip_address, ip_network
from contextlib import asynccontextmanager
from dataclasses import dataclass
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, AsyncIterator, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from .mcp import McpManager, McpScope, McpTransport, normalize_host_path, normalize_transport
from .product import lookup_env_value

try:
    import httpx
except ImportError:  # pragma: no cover - MCP HTTP transports require httpx
    httpx = None  # type: ignore[assignment]

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "0.0.0.0", "[::1]"}
_LAN_NETWORKS = tuple(ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def _is_loopback_url(value: str) -> bool:
    """Whether an MCP endpoint points at the local machine.

    Loopback endpoints must bypass any system proxy: routing them through a
    local proxy (common on developer machines) yields a 502 for 127.0.0.1 and
    breaks local HTTP MCP servers.
    """
    try:
        host = (urlsplit(value).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOOPBACK_HOSTS


def _is_direct_url(value: str) -> bool:
    """Recognize local/LAN endpoints without resolving arbitrary DNS names."""

    if _is_loopback_url(value):
        return True
    try:
        host = (urlsplit(value).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    try:
        address = ip_address(host)
    except ValueError:
        # Single-label names and mDNS .local names normally belong to the LAN.
        # Never infer an IP range from a domain prefix such as 10.example.com.
        return bool(host) and ":" not in host and (
            "." not in host or host.endswith(".local") or host.endswith(".localhost")
        )
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_link_local or any(
        address.version == network.version and address in network
        for network in _LAN_NETWORKS
    )


def _loopback_http_client_factory(headers=None, timeout=None, auth=None):
    """Bypass environment proxies while preserving environment CA settings."""
    # The transport reads SSL_CERT_FILE/SSL_CERT_DIR but does not discover
    # proxies. Proxy discovery belongs to AsyncClient and is disabled there.
    transport = httpx.AsyncHTTPTransport(trust_env=True)
    return httpx.AsyncClient(
        headers=headers, timeout=timeout, auth=auth,
        transport=transport, trust_env=False,
    )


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


def _expand(value: str, *, field: str, variables: Mapping[str, str] | None = None) -> str:
    context = variables if variables is not None else os.environ

    def replace(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        resolved = lookup_env_value(name, context)
        if resolved:
            return resolved
        if default is not None:
            return default
        raise McpConnectionError(f"{field} references unset environment variable {name}")

    result = _ENV_REF.sub(replace, value)
    if "${" in result:
        raise McpConnectionError(f"{field} contains a malformed environment reference")
    return result


def _expanded_mapping(values: Mapping[str, Any], *, field: str, variables: Mapping[str, str] | None = None) -> dict[str, str]:
    return {str(key): _expand(str(value), field=f"{field}.{key}", variables=variables) for key, value in values.items()}


def _environment_context(config: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve one MCP's local variables over HyperAgent/host environment."""

    baseline = dict(os.environ)
    local_values = config.get("env", {})
    if not isinstance(local_values, Mapping):
        local_values = {}
    local = _expanded_mapping(local_values, field="env", variables=baseline)
    merged = dict(baseline)
    merged.update(local)
    return merged, local


def connection_from_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """Translate the persisted wrapper into langchain-mcp-adapters input."""

    transport = normalize_transport(config.get("type"), command=config.get("command"), url=config.get("url"))
    variables, local_env = _environment_context(config)
    connection: dict[str, Any] = {"transport": transport}
    if transport == "stdio":
        connection["command"] = normalize_host_path(_expand(str(config["command"]), field="command", variables=variables))
        connection["args"] = [normalize_host_path(_expand(str(value), field=f"args[{index}]", variables=variables)) for index, value in enumerate(config.get("args", []))]
        # MCP's stdio adapter receives an explicit environment mapping. Merge
        # with the host environment so installed commands resolve naturally.
        env = dict(variables)
        npm_global_bin = config.get("npmGlobalBin")
        if isinstance(npm_global_bin, str) and npm_global_bin.strip():
            inherited_path = env.get("PATH", "")
            env["PATH"] = npm_global_bin + (os.pathsep + inherited_path if inherited_path else "")
        env.update(local_env)
        connection["env"] = env
    else:
        connection["url"] = _expand(str(config["url"]), field="url", variables=variables)
        connection["headers"] = _expanded_mapping(config.get("headers", {}), field="headers", variables=variables)
        if httpx is not None and _is_direct_url(connection["url"]):
            # Local and LAN HTTP MCP servers must bypass environment proxies.
            connection["httpx_client_factory"] = _loopback_http_client_factory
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

    def __init__(
        self,
        manager: McpManager,
        refs: tuple[str, ...],
        project_path: Path,
        *,
        max_concurrency: int = 1,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("MCP max_concurrency must be at least 1")
        self.manager = manager
        self.refs = refs
        self.project_path = project_path
        self.max_concurrency = max_concurrency
        self.tools: list[Any] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._closed = False
        self._phase_lock = threading.Lock()
        self._phase = "initial"
        self._startup_error: BaseException | None = None
        self._stack: AsyncExitStack | None = None
        self.server_transports: dict[str, str] = {}
        self._pending_calls: set[Any] = set()
        self._pending_call_owners: dict[Any, str | None] = {}
        self._pending_calls_lock = threading.RLock()
        self._call_owner = threading.local()
        self._call_slots = threading.BoundedSemaphore(max_concurrency)
        self._active_calls = 0
        self._run_owners: set[str] = set()
        self._draining = False
        self._last_used = time.monotonic()
        self._state_condition = threading.Condition(self._pending_calls_lock)

    def bind_run(self, run_id: str) -> None:
        """Associate calls made by the current agent worker with one Run."""

        with self._state_condition:
            if self._closed or self._draining:
                raise McpConnectionError("MCP Run session is closed")
            self._call_owner.run_id = run_id
            self._run_owners.add(run_id)
            self._last_used = time.monotonic()

    @property
    def active_runs(self) -> int:
        with self._state_condition:
            return len(self._run_owners)

    @property
    def active_calls(self) -> int:
        with self._state_condition:
            return self._active_calls

    @property
    def draining(self) -> bool:
        with self._state_condition:
            return self._draining

    @property
    def closed(self) -> bool:
        with self._phase_lock:
            return self._closed

    @property
    def last_used(self) -> float:
        with self._state_condition:
            return self._last_used

    def begin_draining(self) -> None:
        """Stop assigning this session to new Runs and close it when idle."""

        should_close = False
        with self._state_condition:
            self._draining = True
            should_close = not self._run_owners and not self._active_calls
        if should_close:
            self.close()

    def wait_for_idle(self, timeout: float | None = None) -> bool:
        """Wait until all Run leases and in-flight calls have left the session."""

        deadline = None if timeout is None else time.monotonic() + timeout
        with self._state_condition:
            while self._run_owners or self._active_calls:
                if deadline is None:
                    self._state_condition.wait()
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._state_condition.wait(timeout=remaining)
            return True

    def release_run(self, run_id: str) -> None:
        """Release a Run lease and finish a draining session when it is idle."""

        should_close = False
        with self._state_condition:
            self._run_owners.discard(run_id)
            self._last_used = time.monotonic()
            should_close = self._draining and not self._run_owners and not self._active_calls
            self._state_condition.notify_all()
        if should_close:
            self.close()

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
            # Startup failures are already being unwound by the worker thread.
            # Scheduling another close coroutine against that loop can race its
            # final shutdown and conceal the actual MCP protocol error.
            self._closed = True
            if self._thread is not None:
                self._thread.join(timeout=10)
            if isinstance(error, McpConnectionError):
                raise error
            raise McpConnectionError(f"MCP Run session initialization failed: {error}") from error
        return list(self.tools)

    @property
    def healthy(self) -> bool:
        with self._phase_lock:
            return (
                not self._closed
                and self._phase == "running"
                and self._thread is not None
                and self._thread.is_alive()
            )

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        with self._phase_lock:
            self._phase = "starting"
        try:
            loop.run_until_complete(self._open())
            with self._phase_lock:
                self._phase = "running"
            self._ready.set()
            if not self._closed:
                loop.run_forever()
        except BaseException as exc:
            self._startup_error = exc
            with self._phase_lock:
                self._phase = "failed"
            self._ready.set()
        finally:
            with self._phase_lock:
                self._phase = "closing"
            try:
                loop.run_until_complete(self._close_async())
            except BaseException:
                pass
            loop.close()
            with self._phase_lock:
                self._phase = "closed"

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
                connection = connection_from_config(config)
                # MCP subprocesses receive a native project path; the agent's
                # virtual filesystem root (/) is not meaningful to the host OS.
                if connection["transport"] == "stdio":
                    connection["cwd"] = self.project_path
                self.server_transports[ref] = str(connection["transport"])
                session = await self._stack.enter_async_context(create_session(connection))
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
        owner = getattr(self._call_owner, "run_id", None)
        with self._state_condition:
            unavailable = self._closed or self._loop is None or (
                self._draining and owner not in self._run_owners
            )
        if unavailable:
            close = getattr(coroutine, "close", None)
            if callable(close):
                close()
            raise McpConnectionError("MCP Run session is closed")
        while not self._call_slots.acquire(timeout=0.1):
            with self._state_condition:
                if self._closed or (self._draining and owner not in self._run_owners):
                    close = getattr(coroutine, "close", None)
                    if callable(close):
                        close()
                    raise McpConnectionError("MCP Run session is closed")
        with self._state_condition:
            if self._closed or (self._draining and owner not in self._run_owners):
                self._call_slots.release()
                close = getattr(coroutine, "close", None)
                if callable(close):
                    close()
                raise McpConnectionError("MCP Run session is closed")
            self._active_calls += 1
            self._last_used = time.monotonic()
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        except RuntimeError as exc:
            with self._state_condition:
                self._active_calls -= 1
                self._state_condition.notify_all()
            self._call_slots.release()
            close = getattr(coroutine, "close", None)
            if callable(close):
                close()
            raise McpConnectionError("MCP Run session is closed") from exc
        with self._pending_calls_lock:
            if self._closed:
                future.cancel()
                with self._state_condition:
                    self._active_calls -= 1
                    self._state_condition.notify_all()
                self._call_slots.release()
                raise McpConnectionError("MCP Run session is closed")
            self._pending_calls.add(future)
            self._pending_call_owners[future] = owner
        try:
            return future.result(timeout=300)
        except Exception:
            future.cancel()
            raise
        finally:
            with self._pending_calls_lock:
                self._pending_calls.discard(future)
                self._pending_call_owners.pop(future, None)
            with self._state_condition:
                self._active_calls -= 1
                self._last_used = time.monotonic()
                self._state_condition.notify_all()
            self._call_slots.release()
            with self._state_condition:
                should_close = self._draining and not self._run_owners and not self._active_calls
            if should_close:
                self.close()

    def cancel_pending(self, run_id: str | None = None) -> None:
        """Cancel calls belonging to a Run while keeping the MCP session alive."""

        with self._pending_calls_lock:
            if run_id is None:
                pending_calls = tuple(self._pending_calls)
            else:
                pending_calls = tuple(
                    future for future in self._pending_calls
                    if self._pending_call_owners.get(future) == run_id
                )
            for future in pending_calls:
                self._pending_calls.discard(future)
                self._pending_call_owners.pop(future, None)
        for future in pending_calls:
            future.cancel()

    async def _close_async(self) -> None:
        if self._stack is not None:
            stack, self._stack = self._stack, None
            await stack.aclose()

    def close(self) -> None:
        with self._phase_lock:
            if self._closed:
                return
            self._closed = True
            loop, thread = self._loop, self._thread
            phase = self._phase
        # A close from the Run cancellation path must also unblock a tool call
        # waiting in _submit(), rather than leaving it until the 300s timeout.
        self.cancel_pending()
        # Only the successful steady-state owns a running loop. During failed
        # startup the worker is already closing its AsyncExitStack, so do not
        # submit a second close task to a loop that is about to be closed.
        if phase == "running" and loop is not None and not loop.is_closed():
            future = asyncio.run_coroutine_threadsafe(self._close_async(), loop)
            try:
                future.result(timeout=10)
            except Exception:
                future.cancel()
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                # The worker can only close its loop after it has been asked to
                # stop; either way the session cleanup above has completed.
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=10)
