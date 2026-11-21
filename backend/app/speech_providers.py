"""Provider adapters for real-time speech recognition."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import quote, urlsplit

import websockets
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect


logger = logging.getLogger(__name__)
QWEN_REALTIME_MODEL = "qwen3-asr-flash-realtime"
QWEN_REALTIME_REGIONS = frozenset({"cn-beijing", "ap-southeast-1"})
QWEN_REALTIME_API_KEY_ENV = "HYDROAGENT_REALTIME_ASR_API_KEY"


def qwencloud_realtime_websocket_url(*, base_url: str, region: str, model: str = QWEN_REALTIME_MODEL) -> str:
    if region not in QWEN_REALTIME_REGIONS:
        raise ValueError("Unsupported QwenCloud real-time region")
    if model != QWEN_REALTIME_MODEL:
        raise ValueError("Unsupported QwenCloud real-time model")
    parsed = urlsplit(base_url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname != "qianwenaiapi.com" and not hostname.endswith(".qianwenaiapi.com"):
        raise ValueError("Real-time speech requires a QwenCloud endpoint")
    if hostname == "maas.qianwenaiapi.com":
        hostname = f"{region}.{hostname}"
    return f"wss://{hostname}/api-ws/v1/realtime?model={quote(model, safe='')}"


async def proxy_qwencloud_realtime(
    websocket: WebSocket,
    *,
    upstream_url: str,
    api_key: str,
    on_audio_bytes: Callable[[int], Awaitable[None]] | None = None,
) -> None:
    """Keep the QwenCloud API key on Runtime while relaying the JSON WebSocket protocol."""
    await websocket.accept()
    try:
        async with websockets.connect(
            upstream_url,
            additional_headers={"Authorization": f"Bearer {api_key}", "OpenAI-Beta": "realtime=v1"},
            open_timeout=15,
            max_size=16 * 1024 * 1024,
        ) as upstream:
            session_finished = False

            async def forward_client_events() -> None:
                while True:
                    event = await websocket.receive_text()
                    try:
                        payload = json.loads(event)
                    except json.JSONDecodeError:
                        payload = None
                    if isinstance(payload, dict) and payload.get("type") == "session.update":
                        session = payload.get("session") if isinstance(payload.get("session"), dict) else {}
                        turn_detection = session.get("turn_detection") if isinstance(session, dict) else None
                        silence_duration = turn_detection.get("silence_duration_ms") if isinstance(turn_detection, dict) else None
                        logger.info("Qwen realtime session.update (VAD silence_duration_ms=%s)", silence_duration)
                    elif isinstance(payload, dict) and payload.get("type") == "session.finish":
                        logger.info("Qwen realtime session.finish received")
                    elif (isinstance(payload, dict) and payload.get("type") == "input_audio_buffer.append"
                            and isinstance(payload.get("audio"), str) and on_audio_bytes is not None):
                        try:
                            audio_bytes = len(base64.b64decode(payload["audio"], validate=True))
                        except ValueError:
                            audio_bytes = 0
                        if audio_bytes:
                            await on_audio_bytes(audio_bytes)
                    await upstream.send(event)

            async def forward_provider_events() -> None:
                nonlocal session_finished
                async for event in upstream:
                    if isinstance(event, str):
                        try:
                            payload = json.loads(event)
                        except json.JSONDecodeError:
                            payload = None
                        if isinstance(payload, dict):
                            event_type = payload.get("type")
                            if event_type == "session.finished":
                                session_finished = True
                                logger.info("Qwen realtime session.finished received")
                            elif event_type == "error":
                                logger.warning("Qwen realtime provider error event received")
                        await websocket.send_text(event)
                    else:
                        await websocket.send_bytes(event)
                close_code = upstream.close_code
                if session_finished:
                    logger.info("Qwen realtime upstream closed after session completion (code=%s)", close_code)
                else:
                    logger.warning("Qwen realtime upstream closed before session completion (code=%s)", close_code)

            tasks = {
                asyncio.create_task(forward_client_events()),
                asyncio.create_task(forward_provider_events()),
            }
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                error = task.exception()
                if error is not None and not isinstance(error, WebSocketDisconnect):
                    raise error
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        logger.warning(
            "Qwen realtime upstream failed (%s, status=%s)",
            type(exc).__name__, status_code,
        )
        try:
            await websocket.send_json({"type": "error", "error": {"message": "千问云实时语音连接失败"}})
            await websocket.close(code=1011)
        except Exception:
            pass
