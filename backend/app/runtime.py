from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import re
import sys
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("hyperagent.runtime")

from .model_catalog import model_http_client
from .models import DEFAULT_AUTO_COMPACT_THRESHOLD, ModelCapability, ModelProfile, RequestProtocol, RuntimeEvent


_BASE_CHAT_TOOL_MARKUP = re.compile(r"<[|｜]{1,2}DSML[|｜]{1,2}", re.IGNORECASE)
_BASE_CHAT_TOOL_MESSAGE = "This conversation is in BaseChat mode, so local file operations are not enabled."
_AUTO_COMPACT_KEEP_FRACTION = 0.10
BASE_CHAT_SYSTEM_PROMPT = (
    "You are HyperAgent in base chat mode. Answer from the conversation only. "
    "This Run has no filesystem, shell, web, MCP, or subagent tools. "
    "Do not claim to inspect project files, execute commands, or change local data."
)


class RuntimeDependencyError(Exception):
    """The optional Deep Agents runtime dependencies are unavailable."""


class BaseChatStreamGuard:
    """Prevent tool-trained models from presenting textual tool markup as a reply."""

    def __init__(self) -> None:
        self._pending = ""
        self._blocked = False
        self._emitted_text = False

    def feed(self, text: str) -> list[str]:
        if self._blocked:
            return []
        self._pending += text
        if _BASE_CHAT_TOOL_MARKUP.search(self._pending):
            self._blocked = True
            self._pending = ""
            prefix = "\n\n" if self._emitted_text else ""
            self._emitted_text = True
            return [f"{prefix}{_BASE_CHAT_TOOL_MESSAGE}"]
        if len(self._pending) <= 16:
            return []
        safe_text, self._pending = self._pending[:-16], self._pending[-16:]
        self._emitted_text = True
        return [safe_text]

    def finish(self) -> list[str]:
        if self._blocked or not self._pending:
            return []
        text, self._pending = self._pending, ""
        self._emitted_text = True
        return [text]


@dataclass(frozen=True)
class RunRequest:
    run_id: str
    thread_id: str
    project_path: Path
    prompt: str
    profile: ModelProfile | None
    capability: ModelCapability | None = None
    auto_compact_threshold: float = DEFAULT_AUTO_COMPACT_THRESHOLD
    cancel_event: threading.Event | None = None


def assistant_text(message: Any) -> str:
    """Return text from either legacy string content or Responses content blocks."""
    text = getattr(message, "text", None)
    if isinstance(text, str):
        return text

    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    return ""


def capability_model_profile(capability: ModelCapability | None) -> dict[str, int]:
    """Expose the model context window to local middleware without request caps."""

    if capability is None:
        return {}

    profile: dict[str, int] = {}
    if capability.context_window is not None:
        profile["max_input_tokens"] = capability.context_window
    return profile


class DeepAgentsAdapter:
    """Maps a HyperAgent Run to Deep Agents while retaining SDK-owned state."""

    def __init__(self, runtime_dir: Path) -> None:
        self.runtime_dir = runtime_dir
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self._thread_locks: dict[str, threading.Lock] = {}
        self._thread_locks_guard = threading.Lock()
        self._active_clients: dict[str, Any] = {}
        self._active_clients_guard = threading.Lock()

    def _thread_lock(self, thread_id: str) -> threading.Lock:
        with self._thread_locks_guard:
            return self._thread_locks.setdefault(thread_id, threading.Lock())

    def cancel_run(self, run_id: str) -> None:
        """Interrupt an in-flight model stream when the transport exposes one."""

        with self._active_clients_guard:
            client = self._active_clients.get(run_id)
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                # The Run cancellation state is still authoritative. A client can
                # already be closing naturally while this best-effort interrupt runs.
                pass

    def _register_active_client(self, run_id: str, client: Any) -> None:
        with self._active_clients_guard:
            self._active_clients[run_id] = client

    def _release_active_client(self, run_id: str, client: Any) -> None:
        with self._active_clients_guard:
            if self._active_clients.get(run_id) is client:
                self._active_clients.pop(run_id, None)

    def delete_thread(self, thread_id: str) -> None:
        """Remove one Conversation's LangGraph checkpoint history.

        Foundation records live in a different SQLite database, so callers use
        this before deleting their metadata. Any failure intentionally bubbles
        up and leaves the Foundation Conversation available for retry.
        """

        checkpoint_path = self.runtime_dir / "langgraph.sqlite3"
        with self._thread_lock(thread_id):
            if not checkpoint_path.exists():
                return
            from langgraph.checkpoint.sqlite import SqliteSaver

            with SqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
                checkpointer.delete_thread(thread_id)

    def _load_runtime_dependencies(self) -> tuple[Any, Any, Any, Any, Any, Any]:
        """Import optional runtime dependencies from the worker thread.

        These imports load a substantial part of LangChain and LangGraph on
        their first use. Keeping them out of the asyncio event loop lets the
        message endpoint return and the UI show the Run state immediately.
        """

        try:
            from deepagents import create_deep_agent
            from deepagents.backends import StateBackend
            from deepagents.middleware.summarization import SummarizationMiddleware
        except ImportError:
            # When developing from this monorepo, deepagents may be a local
            # source tree rather than an installed package.
            source_package = Path(__file__).resolve().parents[2] / "deepagents" / "libs" / "deepagents"
            if not source_package.is_dir():
                raise RuntimeDependencyError("Deep Agents runtime is not installed.") from None
            if str(source_package) not in sys.path:
                sys.path.insert(0, str(source_package))
            sys.modules.pop("deepagents", None)
            from deepagents import create_deep_agent
            from deepagents.backends import StateBackend
            from deepagents.middleware.summarization import SummarizationMiddleware

        try:
            from langchain.agents.middleware.types import AgentMiddleware
            from langchain_openai import ChatOpenAI
            from langgraph.checkpoint.sqlite import SqliteSaver
        except ImportError as exc:
            raise RuntimeDependencyError(f"Deep Agents runtime is not installed: {exc}") from exc

        return create_deep_agent, StateBackend, ChatOpenAI, AgentMiddleware, SummarizationMiddleware, SqliteSaver

    async def start(self, request: RunRequest) -> AsyncIterator[RuntimeEvent]:
        if request.profile is None:
            async for event in self._demo_stream(request):
                yield event
            return

        api_key = os.environ.get(request.profile.api_key_env, "") if request.profile.api_key_env else ""
        if not api_key:
            yield RuntimeEvent(kind="error", payload={"code": "model_not_configured", "message": f"Set {request.profile.api_key_env or 'an API key environment variable'} to run {request.profile.name}."})
            return

        started_at = time.perf_counter()
        timing_logs_enabled = os.environ.get("HYPERAGENT_TIMING_LOGS") == "1"

        def log_timing(stage: str, **fields: object) -> None:
            if not timing_logs_enabled:
                return
            details = " ".join(f"{name}={value}" for name, value in fields.items())
            logger.warning(
                "run_timing run_id=%s stage=%s elapsed_ms=%.1f%s",
                request.run_id,
                stage,
                (time.perf_counter() - started_at) * 1000,
                f" {details}" if details else "",
            )

        log_timing("runtime_state_emitted")
        yield RuntimeEvent(kind="runtime", payload={"phase": "building", "adapter": "base-chat"})

        try:
            checkpoint_path = self.runtime_dir / "langgraph.sqlite3"
            loop = asyncio.get_running_loop()
            chunks: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

            def publish(kind: str, payload: Any = None) -> None:
                loop.call_soon_threadsafe(chunks.put_nowait, (kind, payload))

            def run_sync_agent() -> None:
                try:
                    if request.cancel_event and request.cancel_event.is_set():
                        return
                    log_timing("worker_started")
                    try:
                        create_deep_agent, StateBackend, ChatOpenAI, AgentMiddleware, SummarizationMiddleware, SqliteSaver = self._load_runtime_dependencies()
                    except RuntimeDependencyError as exc:
                        publish("runtime_event", RuntimeEvent(kind="error", payload={"code": "deepagents_unavailable", "message": str(exc)}))
                        return
                    log_timing("dependencies_loaded")

                    backend = StateBackend()

                    class BaseChatToolPolicyMiddleware(AgentMiddleware):
                        """Keep the default conversational runtime free of agent tools."""

                        def wrap_model_call(self, model_request, handler):
                            return handler(model_request.override(tools=[]))

                    def request_started(_request: Any) -> None:
                        log_timing("model_http_request_started")

                    def response_headers_received(response: Any) -> None:
                        log_timing("model_http_response_headers", status=response.status_code)

                    with self._thread_lock(request.thread_id):
                        if request.cancel_event and request.cancel_event.is_set():
                            return
                        with model_http_client(
                            request.profile.transport_mode,
                            request.profile.proxy_url,
                            timeout=120.0,
                            event_hooks={"request": [request_started], "response": [response_headers_received]},
                        ) as http_client:
                            self._register_active_client(request.run_id, http_client)
                            try:
                                if request.cancel_event and request.cancel_event.is_set():
                                    return
                                model_options: dict[str, Any] = {
                                    "model": request.profile.model,
                                    "api_key": api_key,
                                    "base_url": request.profile.base_url or None,
                                    "temperature": request.profile.temperature,
                                    "http_client": http_client,
                                    "timeout": 120.0,
                                }
                                model_options["use_responses_api"] = request.profile.request_protocol is RequestProtocol.RESPONSES
                                model = ChatOpenAI(**model_options)
                                model.profile = {**(getattr(model, "profile", None) or {}), **capability_model_profile(request.capability)}
                                middleware: list[Any] = [BaseChatToolPolicyMiddleware()]
                                if request.capability and request.capability.context_window is not None:
                                    middleware.append(
                                        SummarizationMiddleware(
                                            model=model,
                                            backend=backend,
                                            trigger=("fraction", request.auto_compact_threshold),
                                            keep=("fraction", _AUTO_COMPACT_KEEP_FRACTION),
                                            truncate_args_settings={
                                                "trigger": ("fraction", request.auto_compact_threshold),
                                                "keep": ("fraction", _AUTO_COMPACT_KEEP_FRACTION),
                                            },
                                        )
                                    )
                                with SqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
                                    agent = create_deep_agent(
                                        model=model,
                                        backend=backend,
                                        checkpointer=checkpointer,
                                        middleware=middleware,
                                        system_prompt=BASE_CHAT_SYSTEM_PROMPT,
                                    )
                                    log_timing("agent_ready")
                                    first_chunk_received = False
                                    for chunk in agent.stream(
                                        {"messages": [{"role": "user", "content": request.prompt}]},
                                        config={"configurable": {"thread_id": request.thread_id}},
                                        stream_mode="messages",
                                    ):
                                        if request.cancel_event and request.cancel_event.is_set():
                                            return
                                        if not first_chunk_received:
                                            first_chunk_received = True
                                            log_timing("model_first_stream_chunk")
                                        publish("chunk", chunk)
                            finally:
                                self._release_active_client(request.run_id, http_client)
                except Exception as exc:
                    publish("error", exc)
                finally:
                    publish("done")

            worker = asyncio.create_task(asyncio.to_thread(run_sync_agent))
            stream_guard = BaseChatStreamGuard()
            last_metadata: Any = {}
            try:
                while True:
                    kind, payload = await chunks.get()
                    if kind == "chunk":
                        message, metadata = payload
                        last_metadata = metadata
                        text = assistant_text(message)
                        if text:
                            for safe_text in stream_guard.feed(text):
                                yield RuntimeEvent(kind="assistant_delta", payload={"text": safe_text, "metadata": metadata})
                    elif kind == "runtime_event":
                        yield payload
                        if payload.kind == "error":
                            return
                    elif kind == "error":
                        await worker
                        raise payload
                    else:
                        await worker
                        break
            finally:
                if not worker.done():
                    worker.cancel()
            for safe_text in stream_guard.finish():
                yield RuntimeEvent(kind="assistant_delta", payload={"text": safe_text, "metadata": last_metadata})
            yield RuntimeEvent(kind="completed")
        except Exception as exc:
            yield RuntimeEvent(kind="error", payload={"code": "runtime_error", "message": str(exc)})

    async def _demo_stream(self, request: RunRequest) -> AsyncIterator[RuntimeEvent]:
        """Offline mode makes the SDK lifecycle demonstrable before model setup."""
        yield RuntimeEvent(kind="runtime", payload={"phase": "demo", "adapter": "local-demo"})
        text = (
            "The conversation, Run, and runtime binding have been persisted. "
            f"This Run is bound to **{request.project_path.name}** and uses the same thread on the next message.\n\n"
            "Configure a model profile in Settings to run Deep Agents against your API."
        )
        for word in text.split(" "):
            await asyncio.sleep(0.012)
            yield RuntimeEvent(kind="assistant_delta", payload={"text": word + " "})
        yield RuntimeEvent(kind="completed")
