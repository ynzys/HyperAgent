from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model_catalog import model_http_client
from .models import ModelProfile, RequestProtocol, RuntimeEvent


@dataclass(frozen=True)
class RunRequest:
    run_id: str
    thread_id: str
    project_path: Path
    prompt: str
    profile: ModelProfile | None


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


class DeepAgentsAdapter:
    """Maps a HyperAgent Run to Deep Agents while retaining SDK-owned state."""

    def __init__(self, runtime_dir: Path) -> None:
        self.runtime_dir = runtime_dir
        self.runtime_dir.mkdir(parents=True, exist_ok=True)

    async def start(self, request: RunRequest) -> AsyncIterator[RuntimeEvent]:
        if request.profile is None:
            async for event in self._demo_stream(request):
                yield event
            return

        api_key = os.environ.get(request.profile.api_key_env, "") if request.profile.api_key_env else ""
        if not api_key:
            yield RuntimeEvent(kind="error", payload={"code": "model_not_configured", "message": f"Set {request.profile.api_key_env or 'an API key environment variable'} to run {request.profile.name}."})
            return

        try:
            # This repository also contains a top-level `deepagents/` source checkout.
            # Prefer its distributable package path over that namespace directory when
            # developing HyperAgent directly from this checkout.
            source_package = Path(__file__).resolve().parents[2] / "deepagents" / "libs" / "deepagents"
            if source_package.is_dir() and str(source_package) not in sys.path:
                sys.path.insert(0, str(source_package))
            sys.modules.pop("deepagents", None)
            from deepagents import create_deep_agent
            from deepagents.backends import LocalShellBackend
            from langchain_openai import ChatOpenAI
            from langgraph.checkpoint.sqlite import SqliteSaver
        except ImportError as exc:
            yield RuntimeEvent(kind="error", payload={"code": "deepagents_unavailable", "message": f"Deep Agents runtime is not installed: {exc}"})
            return

        yield RuntimeEvent(kind="runtime", payload={"phase": "building", "adapter": "deepagents"})
        backend = LocalShellBackend(root_dir=request.project_path, virtual_mode=True, inherit_env=False)
        try:
            checkpoint_path = self.runtime_dir / "langgraph.sqlite3"
            loop = asyncio.get_running_loop()
            chunks: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

            def publish(kind: str, payload: Any = None) -> None:
                loop.call_soon_threadsafe(chunks.put_nowait, (kind, payload))

            def run_sync_agent() -> None:
                try:
                    with model_http_client(
                        request.profile.transport_mode,
                        request.profile.proxy_url,
                        timeout=120.0,
                    ) as http_client:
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
                        with SqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
                            agent = create_deep_agent(
                                model=model,
                                backend=backend,
                                checkpointer=checkpointer,
                                system_prompt=(
                                    "You are HyperAgent working in the selected local project. "
                                    "Explain what you inspect and keep changes small. Do not write files or execute commands "
                                    "unless a product approval adapter has allowed that action."
                                ),
                            )
                            for chunk in agent.stream(
                                {"messages": [{"role": "user", "content": request.prompt}]},
                                config={"configurable": {"thread_id": request.thread_id}},
                                stream_mode="messages",
                            ):
                                publish("chunk", chunk)
                except Exception as exc:
                    publish("error", exc)
                finally:
                    publish("done")

            worker = asyncio.create_task(asyncio.to_thread(run_sync_agent))
            try:
                while True:
                    kind, payload = await chunks.get()
                    if kind == "chunk":
                        message, metadata = payload
                        text = assistant_text(message)
                        if text:
                            yield RuntimeEvent(kind="assistant_delta", payload={"text": text, "metadata": metadata})
                    elif kind == "error":
                        await worker
                        raise payload
                    else:
                        await worker
                        break
            finally:
                if not worker.done():
                    worker.cancel()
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
