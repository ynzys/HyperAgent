"""Feishu text adapter over the platform-neutral HyperAgent IM contract.

The third-party gateway and Feishu SDK stay behind this App-layer boundary.
Importing this module does not import either package; the SDK is loaded only
when at least one configured Feishu channel is enabled.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
import json
import base64
from datetime import UTC, datetime
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .contracts import ImEndpoint
from .delivery_errors import ImDeliveryError, classify_feishu_failure
from .approval_interactions import approval_resolved_card_payload, parse_feishu_card_callback
from ..attachments.file_validation import MAX_VIDEO_FILE_BYTES, MAX_GLOBAL_ATTACHMENT_BYTES
from ..attachments.image_validation import normalize_image

logger = logging.getLogger(__name__)

InboundHandler = Callable[..., Awaitable[dict[str, Any]]]
_SUBJECT_NAME_CACHE_TTL_SECONDS = 3600.0
_SUBJECT_NAME_REQUEST_TIMEOUT_SECONDS = 2.0
_GATEWAY_MEDIA_MAX_AGE_SECONDS = 3600.0
_GATEWAY_MEDIA_CLEANUP_INTERVAL_SECONDS = 15 * 60
_MAX_INBOUND_MEDIA_BYTES = MAX_VIDEO_FILE_BYTES


class _LarkWebSocketLoopProxy:
    """Route lark-oapi's module-global loop calls to the calling WS thread.

    The installed lark-oapi version stores its event loop in a module-global
    variable. Multiple Feishu bots therefore overwrite each other's loop when
    they connect in separate threads. This proxy preserves the SDK API while
    selecting the running loop or the loop registered for the current thread.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loops: dict[int, asyncio.AbstractEventLoop] = {}

    def register(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._loops[threading.get_ident()] = loop

    def unregister(self) -> None:
        with self._lock:
            self._loops.pop(threading.get_ident(), None)

    def _current(self) -> asyncio.AbstractEventLoop:
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            with self._lock:
                loop = self._loops.get(threading.get_ident())
            if loop is None:
                raise RuntimeError("No lark-oapi WebSocket loop is registered for this thread")
            return loop

    def create_task(self, coroutine: Any) -> asyncio.Task[Any]:
        return self._current().create_task(coroutine)

    def run_until_complete(self, awaitable: Any) -> Any:
        return self._current().run_until_complete(awaitable)


_lark_loop_proxy: _LarkWebSocketLoopProxy | None = None
_lark_loop_proxy_lock = threading.Lock()


def _ensure_lark_loop_proxy() -> _LarkWebSocketLoopProxy:
    global _lark_loop_proxy
    with _lark_loop_proxy_lock:
        if _lark_loop_proxy is None:
            import lark_oapi.ws.client as ws_client_module

            current = getattr(ws_client_module, "loop", None)
            if isinstance(current, _LarkWebSocketLoopProxy):
                _lark_loop_proxy = current
            else:
                _lark_loop_proxy = _LarkWebSocketLoopProxy()
                ws_client_module.loop = _lark_loop_proxy
        return _lark_loop_proxy


class FeishuGatewayTransport:
    """Own configured Feishu channels and translate them to IM contracts."""

    aggregate_assistant_deltas = True
    _SEND_CONCURRENCY = 2
    _SEND_MIN_INTERVAL_SECONDS = 0.08

    def __init__(self) -> None:
        self._manager: Any | None = None
        self._channels: dict[str, Any] = {}
        self._known_configurations: dict[str, dict[str, Any]] = {}
        self._runtime_states: dict[str, dict[str, Any]] = {}
        self._discovered: dict[str, ImEndpoint] = {}
        self._inbound_handler: InboundHandler | None = None
        self._lifecycle_lock = asyncio.Lock()
        self._subject_name_cache: dict[tuple[str, str, str], tuple[float, str | None]] = {}
        self._shared_subject_name_cache: dict[tuple[str, str], tuple[float, str]] = {}
        self._metadata_tasks: set[asyncio.Task[Any]] = set()
        self._media_cleanup_task: asyncio.Task[Any] | None = None
        self._binding_registry: Any | None = None
        self._approval_callback: Callable[[str, str, str], Awaitable[tuple[Any, Any]]] | None = None
        self._main_loop: asyncio.AbstractEventLoop | None = None
        self._approval_messages: dict[str, set[tuple[str, str]]] = {}
        self._approval_update_tasks: set[asyncio.Task[Any]] = set()
        self._approval_update_inflight: set[str] = set()
        self._approval_retry_counts: dict[str, int] = {}
        self._approval_failure_notified: set[tuple[str, str, str]] = set()
        self._store: Any | None = None
        self._media_root: Path | None = None
        self._media_cache_lock = threading.Lock()
        self._attachment_reader: Callable[[str], bytes] | None = None
        self._send_limits: dict[str, asyncio.Semaphore] = {}
        self._send_last_at: dict[str, float] = {}
        self._metrics: dict[str, int] = {
            "inbound_messages": 0, "inbound_duplicates": 0,
            "inbound_errors": 0, "outbound_messages": 0,
            "outbound_failures": 0, "rate_limited": 0, "reconnects": 0,
            "delivery_unavailable": 0, "delivery_auth": 0,
            "delivery_invalid_request": 0, "delivery_unknown": 0,
        }

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(UTC).isoformat()

    def set_store(self, store: Any) -> None:
        self._store = store

    def set_media_root(self, root: Path) -> None:
        """Keep harness-gateway's raw media cache inside HyperAgent state."""

        self._media_root = root

    def set_attachment_reader(self, reader: Callable[[str], bytes]) -> None:
        self._attachment_reader = reader

    @staticmethod
    def _cleanup_stale_gateway_media(root: Path) -> None:
        """Remove expired raw gateway media left by interrupted/passive messages."""

        if not root.is_dir():
            return
        cutoff = time.time() - _GATEWAY_MEDIA_MAX_AGE_SECONDS
        for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
            try:
                if path.is_symlink():
                    continue
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            except OSError:
                logger.debug("Unable to clean stale Feishu gateway media: %s", path, exc_info=True)

    @staticmethod
    async def _gateway_media_cleanup_loop(root: Path) -> None:
        while True:
            await asyncio.sleep(_GATEWAY_MEDIA_CLEANUP_INTERVAL_SECONDS)
            await asyncio.to_thread(FeishuGatewayTransport._cleanup_stale_gateway_media, root)

    def _discard_gateway_media(self, message: Any) -> None:
        """Delete raw media files once an inbound message has been handled."""

        root = (self._media_root or (Path.home() / ".hyperagent" / "runtime" / "gateway-media")).resolve()
        groups = [getattr(message, "content", ())]
        group_context = getattr(message, "group_context", None)
        if group_context is not None:
            groups.extend(item.content for item in group_context.messages)
        for parts in groups:
            for part in parts:
                key = str(getattr(part, "local_path", "") or "").strip()
                if not key:
                    continue
                try:
                    path = (root / key).resolve()
                    path.relative_to(root)
                    path.unlink(missing_ok=True)
                except (OSError, ValueError):
                    logger.debug("Unable to remove Feishu gateway media key=%s", key[:120], exc_info=True)

    def set_approval_callback(
        self, callback: Callable[[str, str, str], Awaitable[tuple[Any, Any]]],
    ) -> None:
        self._approval_callback = callback

    async def start(
        self,
        configurations: list[dict[str, Any]],
        inbound_handler: InboundHandler,
        binding_registry: Any | None = None,
    ) -> None:
        """Replace the live channel set with persisted enabled configurations."""

        async with self._lifecycle_lock:
            await self._stop_locked()
            media_root = self._media_root or (Path.home() / ".hyperagent" / "runtime" / "gateway-media")
            self._cleanup_stale_gateway_media(media_root)
            self._approval_messages.clear()
            self._main_loop = asyncio.get_running_loop()
            self._inbound_handler = inbound_handler
            self._binding_registry = binding_registry
            self._known_configurations = {
                str(item["channel_id"]): item for item in configurations
            }
            self._runtime_states = {}
            self._send_limits = {}
            self._send_last_at = {}
            enabled: list[dict[str, Any]] = []
            for item in configurations:
                channel_id = str(item["channel_id"])
                if not item.get("enabled"):
                    self._runtime_states[channel_id] = {"status": "disabled", "error": None}
                    continue
                configuration = item.get("configuration") or {}
                if not configuration.get("app_id") or not configuration.get("app_secret"):
                    self._runtime_states[channel_id] = {
                        "status": "missing_credentials",
                        "error": "请补全飞书 App ID 和 App Secret 后再启用。",
                    }
                    continue
                self._runtime_states[channel_id] = {"status": "starting", "error": None}
                enabled.append(item)

            if not enabled:
                self._discovered = {
                    key: endpoint for key, endpoint in self._discovered.items()
                    if endpoint.channel_id in self._known_configurations
                    and self._runtime_states.get(endpoint.channel_id, {}).get("status") != "disabled"
                }
                return

            try:
                from harness_gateway.channels.feishu import FeishuChannel, FeishuConfig
                from harness_gateway.manager import ChannelManager
                from harness_gateway.media import FileSystemMediaBackend
                from harness_gateway.models import ChannelSubject, FileContent, InboundMessage, MessageEvent
                from harness_gateway.utils import extract_text
            except ImportError as exc:
                logger.exception("The configured Feishu channel dependencies are unavailable")
                for item in enabled:
                    self._runtime_states[str(item["channel_id"])] = {
                        "status": "error",
                        "error": "飞书渠道依赖不可用，请检查 Runtime 安装。",
                    }
                return

            owner = self

            approval_callback = self._approval_callback

            class ObservedFeishuChannel(FeishuChannel):
                def __init__(self, *args: Any, hydro_channel_id: str, **kwargs: Any) -> None:
                    super().__init__(*args, **kwargs)
                    self.hydro_channel_id = hydro_channel_id
                    self.hydro_status = "starting"
                    self.hydro_last_connected_at: str | None = None
                    self.hydro_last_inbound_at: str | None = None
                    self.hydro_last_outbound_at: str | None = None
                    self.hydro_consecutive_failures = 0
                    self.hydro_reconnect_count = 0
                    self.hydro_next_reconnect_at: str | None = None
                    self._hydro_card_action_handler: Callable[[Any], Any] | None = None
                    self._hydro_oversized_media_urls: set[str] = set()

                def parse_inbound(self, raw_payload: Any) -> Any:
                    # Feishu uses the native ``media`` message type for video
                    # messages. harness-gateway versions before video support
                    # treat it as unknown, so normalize it to a file with a
                    # safe video fallback name before the shared parser runs.
                    return super().parse_inbound(
                        owner._normalize_feishu_media_payload(raw_payload),
                    )

                @staticmethod
                def _guess_feishu_file_type(filename: str, mime: str) -> str:
                    # Only actual MP4 files use Feishu's native mp4/media
                    # contract. These containers and audio formats stay
                    # generic files so their upload and message types agree.
                    suffix = Path(filename).suffix.casefold()
                    if suffix in {".avi", ".mkv", ".mov", ".ogg", ".opus"}:
                        return "stream"
                    return FeishuChannel._guess_feishu_file_type(filename, mime)

                def _mark_oversized_media(self, url: str) -> None:
                    if len(self._hydro_oversized_media_urls) >= 128:
                        self._hydro_oversized_media_urls.clear()
                    self._hydro_oversized_media_urls.add(url)

                async def fetch_remote_media(self, url: str) -> tuple[bytes, str]:
                    """Bound downloads before remote media reaches the cache."""
                    if url in self._hydro_oversized_media_urls:
                        raise ValueError("Files must be 500 MiB or smaller")
                    http = await self._ensure_http()
                    headers: dict[str, str] = {}
                    if "open.feishu.cn" in url or "open-apis" in url:
                        headers["Authorization"] = f"Bearer {await self._refresh_token()}"
                    async with http.get(url, headers=headers) as response:
                        response.raise_for_status()
                        content_length = getattr(response, "content_length", None)
                        if content_length is not None and content_length > _MAX_INBOUND_MEDIA_BYTES:
                            self._mark_oversized_media(url)
                            raise ValueError("Files must be 500 MiB or smaller")
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in response.content.iter_chunked(1024 * 1024):
                            total += len(chunk)
                            if total > _MAX_INBOUND_MEDIA_BYTES:
                                self._mark_oversized_media(url)
                                raise ValueError("Files must be 500 MiB or smaller")
                            chunks.append(chunk)
                        return b"".join(chunks), response.content_type or "application/octet-stream"

                async def _send_media(self, subject: Any, media: Any) -> None:
                    """Propagate file upload errors so Gateway records a failed receipt."""
                    from harness_gateway.models import AudioContent
                    if not isinstance(media, (FileContent, AudioContent)):
                        await super()._send_media(subject, media)
                        return
                    file_key = await self._upload_file_to_feishu(media)
                    filename = (media.filename or "file") if isinstance(media, FileContent) else "audio"
                    # Feishu validates the uploaded file type against the
                    # outgoing message type. An upload declared as ``mp4``
                    # must be sent as ``media``; sending it as ``file``
                    # returns error 230055 and leaves peers with text only.
                    if isinstance(media, FileContent) and Path(filename).suffix.casefold() == ".mp4":
                        content = json.dumps({"file_key": file_key})
                        await self._deliver(subject, msg_type="media", content=content)
                        return
                    content = json.dumps({"file_key": file_key, "file_name": filename})
                    await self._deliver(subject, msg_type="file", content=content)

                async def start(self) -> None:
                    self.hydro_status = "connecting"
                    try:
                        await super().start()
                    except Exception:
                        self.hydro_status = "error"
                        raise
                    self.hydro_status = "running"
                    self.hydro_last_connected_at = owner._now_iso()
                    self.hydro_consecutive_failures = 0

                def _on_ws_reconnecting(self) -> None:
                    self.hydro_status = "reconnecting"
                    self.hydro_reconnect_count += 1
                    # The SDK callback does not expose its backoff deadline;
                    # leave this unset rather than presenting the callback
                    # time as a predicted future reconnect.
                    self.hydro_next_reconnect_at = None
                    owner._metrics["reconnects"] += 1
                    super()._on_ws_reconnecting()

                def _on_ws_reconnected(self) -> None:
                    self.hydro_status = "running"
                    self.hydro_last_connected_at = owner._now_iso()
                    self.hydro_next_reconnect_at = None
                    self.hydro_consecutive_failures = 0
                    super()._on_ws_reconnected()

                async def _start_ws_client(self) -> None:
                    import lark_oapi as lark
                    from harness_gateway.channels.feishu import _API_BASE
                    self._ws_session_id = str(__import__("uuid").uuid4())
                    self._ws_reconnecting_since = None
                    self._mark_ws_activity()
                    handler = (
                        lark.EventDispatcherHandler.builder(
                            self._config.encrypt_key or "",
                            self._config.verification_token or "",
                        )
                        .register_p2_im_message_receive_v1(self._on_message_event)
                        .register_p2_card_action_trigger(self._hydro_card_action_handler or (lambda _data: None))
                        .build()
                    )
                    self._ws_client = lark.ws.Client(
                        self._config.app_id, self._config.app_secret,
                        event_handler=handler, log_level=lark.LogLevel.INFO,
                    )
                    self._ws_client.on_reconnecting = self._on_ws_reconnecting
                    self._ws_client.on_reconnected = self._on_ws_reconnected
                    self._ws_thread = threading.Thread(
                        target=self._run_ws_thread, daemon=True,
                        name=f"feishu-ws-{self.channel_id[:8]}",
                    )
                    self._ws_thread.start()

                def _run_ws_thread(self) -> None:
                    loop = asyncio.new_event_loop()
                    self._ws_loop = loop
                    asyncio.set_event_loop(loop)
                    proxy = _ensure_lark_loop_proxy()
                    proxy.register(loop)
                    try:
                        if self._ws_client:
                            self._ws_client.start()
                    except Exception:
                        logger.exception("Feishu WebSocket thread failed")
                    finally:
                        proxy.unregister()
                        self._ws_loop = None
                        with contextlib.suppress(Exception):
                            loop.close()

                async def _send_message(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                    result = await super()._send_message(*args, **kwargs)
                    if result.get("code") != 0:
                        code = result.get("code", "unknown")
                        raise classify_feishu_failure(
                            code=code,
                            message=result.get("msg"),
                            http_status=result.get("status") or result.get("http_status"),
                            retry_after_seconds=result.get("retry_after") or result.get("retry_after_seconds"),
                        )
                    return result

            async def process_inbound(message: InboundMessage):
                endpoint: ImEndpoint | None = None
                file_message = False
                try:
                    raw_endpoint = owner._endpoint_for_message(message)
                    endpoint = owner._discovered.get(raw_endpoint.key, raw_endpoint)
                    endpoint = owner._with_configured_channel_name(endpoint)
                    owner._discovered[endpoint.key] = endpoint
                    channel = owner._channels.get(endpoint.channel_id)
                    if channel is not None:
                        channel.hydro_last_inbound_at = owner._now_iso()
                    owner._metrics["inbound_messages"] += 1
                    owner._schedule_endpoint_enrichment(raw_endpoint)
                    text = extract_text(message.content).strip()
                    message_id = str((message.metadata or {}).get("message_id") or "").strip()
                    media_parts = [
                        part for part in getattr(message, "content", ())
                        if getattr(part, "type", "") != "text"
                    ]
                    image_parts = [part for part in media_parts if getattr(part, "type", "") == "image"]
                    file_parts = [part for part in media_parts if getattr(part, "type", "") in {"file", "audio", "video"}]
                    file_message = bool(file_parts)
                    unsupported_media = [
                        part for part in media_parts
                        if getattr(part, "type", "") not in {"image", "file", "audio", "video"}
                    ]
                    if unsupported_media or len(image_parts) > 1 or len(file_parts) > 1 or (image_parts and file_parts):
                        await owner.send(endpoint, {
                            "kind": "message.rejected",
                            "payload": {"text": "当前支持一张图片、一个普通文件或一个音视频，可附带文字；多附件暂不支持。"},
                        })
                    elif not text and not image_parts and not file_parts:
                        await owner.send(endpoint, {
                            "kind": "message.rejected",
                            "payload": {"text": "请发送文字、图片、普通文件或一个音视频后重试。"},
                        })
                    elif owner._inbound_handler is None:
                        raise RuntimeError("Feishu inbound handler is unavailable")
                    else:
                        image_part = None
                        file_part = None
                        if image_parts:
                            channel = owner._channels.get(endpoint.channel_id)
                            if channel is None:
                                raise RuntimeError("Feishu channel is not running")
                            try:
                                raw, _mime = await channel.load_media_bytes(image_parts[0])
                                normalized = normalize_image(raw)
                            except ValueError as exc:
                                await owner.send(endpoint, {
                                    "kind": "message.rejected",
                                    "payload": {"text": f"图片无法安全处理：{str(exc)[:180]}"},
                                })
                                yield MessageEvent.completed()
                                return
                            image_part = (getattr(image_parts[0], "alt_text", "") or "image", normalized.content)
                        elif file_parts:
                            file = file_parts[0]
                            filename = str(getattr(file, "filename", "") or "").strip()
                            channel = owner._channels.get(endpoint.channel_id)
                            if channel is None:
                                raise RuntimeError("Feishu channel is not running")
                            file_url = str(getattr(file, "url", "") or "")
                            if file_url and file_url in channel._hydro_oversized_media_urls:
                                await owner.send(endpoint, {
                                    "kind": "message.rejected",
                                    "payload": {"text": "文件超过 500 MiB 限制，未加入共享会话。"},
                                })
                                yield MessageEvent.completed()
                                return
                            backend = channel.media_backend
                            local_path = str(getattr(file, "local_path", "") or "").strip()
                            source_path: Path | None = None
                            temporary_path: Path | None = None
                            if local_path and backend is not None:
                                candidate = backend.get_local_path(local_path)
                                if candidate is not None:
                                    candidate = Path(candidate)
                                    root = getattr(backend, "root_path", None)
                                    try:
                                        if root is None or candidate.resolve().is_relative_to(Path(root).resolve()):
                                            if candidate.is_file():
                                                source_path = candidate
                                    except (OSError, ValueError):
                                        source_path = None
                            if not filename and source_path is not None:
                                filename = source_path.name
                            if not filename:
                                media_kind = str(getattr(file, "type", ""))
                                filename = "attachment.mp3" if media_kind == "audio" else "attachment.mp4" if media_kind == "video" else ""
                            if not filename:
                                await owner.send(endpoint, {
                                    "kind": "message.rejected",
                                    "payload": {"text": "文件缺少文件名，无法安全处理。"},
                                })
                                yield MessageEvent.completed()
                                return
                            if source_path is None:
                                await owner.send(endpoint, {
                                    "kind": "message.rejected",
                                    "payload": {"text": "文件未能安全保存到临时区，未加入共享会话，请稍后重试。"},
                                })
                                yield MessageEvent.completed()
                                return
                            file_part = (filename, source_path)
                        source_metadata = owner._source_metadata_for_endpoint(message, endpoint)
                        sender_id = source_metadata.get("sender_id")
                        if sender_id and not source_metadata.get("sender_name"):
                            owner._schedule_subject_name_lookup(endpoint.channel_id, "user", sender_id)
                        handler_kwargs = {"source_metadata": source_metadata}
                        if image_part is not None:
                            handler_kwargs["image_part"] = image_part
                        if file_part is not None:
                            handler_kwargs["file_part"] = file_part
                        try:
                            await owner._inbound_handler(endpoint, message_id, text, **handler_kwargs)
                        finally:
                            if file_part is not None and source_path is not None and temporary_path is not None:
                                with contextlib.suppress(OSError):
                                    temporary_path.unlink(missing_ok=True)
                except ValueError as exc:
                    owner._metrics["inbound_errors"] += 1
                    if not file_message:
                        logger.exception("Unable to process an inbound Feishu message")
                        if endpoint is not None:
                            try:
                                await owner.send(endpoint, {
                                    "kind": "message.rejected",
                                    "payload": {"text": "消息暂时无法处理，请检查 HyperAgent 桌面端状态后重试。"},
                                })
                            except Exception:
                                logger.debug("Unable to send Feishu inbound failure notice", exc_info=True)
                        return
                    logger.info("Rejected inbound Feishu attachment: %s", exc)
                    if endpoint is not None:
                        try:
                            await owner.send(endpoint, {
                                "kind": "message.rejected",
                                "payload": {"text": f"文件无法安全处理：{str(exc)[:180]}"},
                            })
                        except Exception:
                            logger.debug("Unable to send Feishu attachment rejection", exc_info=True)
                except Exception:
                    owner._metrics["inbound_errors"] += 1
                    logger.exception("Unable to process an inbound Feishu message")
                    if endpoint is not None:
                        try:
                            await owner.send(endpoint, {
                                "kind": "message.rejected",
                                "payload": {"text": "消息暂时无法处理，请检查 HyperAgent 桌面端状态后重试。"},
                            })
                        except Exception:
                            logger.debug("Unable to send Feishu inbound failure notice", exc_info=True)
                finally:
                    owner._discard_gateway_media(message)
                # The HyperAgent Gateway owns the Run and its fan-out. Returning a
                # content-free completion prevents harness-gateway from replying
                # a second time to the inbound chat.
                yield MessageEvent.completed()

            channels: dict[str, Any] = {}
            for item in enabled:
                channel_id = str(item["channel_id"])
                configuration = item["configuration"]
                config = FeishuConfig(
                    app_id=str(configuration["app_id"]),
                    app_secret=str(configuration["app_secret"]),
                )
                def card_action_handler(data: Any):
                    if approval_callback is None:
                        return self._card_toast_response("审批回调暂未就绪。", "warning")
                    event = self._card_callback_to_dict(data)
                    parsed = parse_feishu_card_callback(event)
                    if parsed is None:
                        return self._card_toast_response("审批卡片无效或已过期。", "warning")
                    token, actor_id, decision = parsed
                    if owner._main_loop is None:
                        return self._card_toast_response("审批回调暂未就绪。", "warning")
                    future = asyncio.run_coroutine_threadsafe(
                        approval_callback(token, actor_id, decision),
                        owner._main_loop,
                    )
                    try:
                        future.result(timeout=8)
                    except Exception as exc:
                        logger.warning("Feishu approval callback rejected: %s", exc)
                        return self._card_toast_response("审批未处理：卡片已失效或审批已完成。", "warning")
                    label = "已批准" if decision == "approve" else "已拒绝"
                    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
                    return P2CardActionTriggerResponse({
                        "toast": {"type": "success", "content": f"审批{label}。"},
                        "card": {"type": "raw", "data": approval_resolved_card_payload(decision)},
                    })

                config = FeishuConfig(
                    app_id=str(configuration["app_id"]),
                    app_secret=str(configuration["app_secret"]),
                    verification_token=str(configuration.get("verification_token") or ""),
                    encrypt_key=str(configuration.get("encrypt_key") or ""),
                )
                channel = ObservedFeishuChannel(
                    process_inbound,
                    config,
                    channel_id=channel_id,
                    hydro_channel_id=channel_id,
                )
                channel._approval_callback = card_action_handler
                channel._hydro_card_action_handler = card_action_handler
                channels[channel_id] = channel

            self._channels = channels
            class ExpiringFileSystemMediaBackend(FileSystemMediaBackend):
                async def save(self, data: bytes, key: str) -> None:
                    owner._cleanup_stale_gateway_media(media_root)
                    with owner._media_cache_lock:
                        cached_bytes = sum(
                            path.stat().st_size
                            for path in media_root.rglob("*")
                            if path.is_file() and not path.is_symlink()
                        )
                        stored_bytes = (
                            owner._store.total_attachment_bytes()
                            if owner._store is not None else 0
                        )
                        if cached_bytes + stored_bytes + len(data) > MAX_GLOBAL_ATTACHMENT_BYTES:
                            raise ValueError("HyperAgent attachment storage has reached its 10 GiB limit")
                        await super().save(data, key)

            self._manager = ChannelManager(
                channels=channels,
                workers_per_channel=1,
                media_backend=ExpiringFileSystemMediaBackend(media_root),
            )
            await self._manager.start()
            self._media_cleanup_task = asyncio.create_task(self._gateway_media_cleanup_loop(media_root))
            for channel_id, channel in channels.items():
                status = getattr(channel, "hydro_status", "error")
                self._runtime_states[channel_id] = {
                    "status": status,
                    "error": "飞书连接失败，请检查 App ID、App Secret 和应用权限。" if status == "error" else None,
                }
            enabled_ids = set(channels)
            self._discovered = {
                key: endpoint for key, endpoint in self._discovered.items()
                if endpoint.channel_id in enabled_ids
            }
            if self._store is not None:
                for approval_id, decision in await asyncio.to_thread(self._store.resolved_im_approval_syncs):
                    task = asyncio.create_task(self._update_approval_cards(approval_id, decision))
                    self._approval_update_tasks.add(task)
                    task.add_done_callback(self._approval_update_tasks.discard)

    async def stop(self) -> None:
        async with self._lifecycle_lock:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        media_cleanup_task, self._media_cleanup_task = self._media_cleanup_task, None
        if media_cleanup_task is not None:
            media_cleanup_task.cancel()
            await asyncio.gather(media_cleanup_task, return_exceptions=True)
        manager, self._manager = self._manager, None
        self._channels = {}
        self._subject_name_cache.clear()
        metadata_tasks, self._metadata_tasks = self._metadata_tasks, set()
        for task in metadata_tasks:
            task.cancel()
        if metadata_tasks:
            await asyncio.gather(*metadata_tasks, return_exceptions=True)
        update_tasks, self._approval_update_tasks = self._approval_update_tasks, set()
        for task in update_tasks:
            task.cancel()
        await asyncio.gather(*update_tasks, return_exceptions=True)
        if manager is not None:
            await manager.stop()

    def configured(self, channel_id: str) -> bool:
        return channel_id in self._known_configurations

    def aggregate_assistant_deltas_for(self, bindings: list[Any]) -> bool:
        active = [binding for binding in bindings if binding.state == "active"]
        return bool(active) and all(
            binding.endpoint.provider == "feishu"
            and self.configured(binding.endpoint.channel_id)
            for binding in active
        )

    def status(self, channel_id: str) -> dict[str, Any]:
        state = dict(self._runtime_states.get(channel_id, {}))
        channel = self._channels.get(channel_id)
        if channel is not None:
            state["status"] = getattr(channel, "hydro_status", state.get("status", "error"))
            if state["status"] == "error":
                state["error"] = "飞书连接失败，请检查 App ID、App Secret 和应用权限。"
            for field in (
                "last_connected_at",
                "last_inbound_at",
                "last_outbound_at",
                "consecutive_failures",
                "reconnect_count",
                "next_reconnect_at",
            ):
                attribute = f"hydro_{field}"
                if hasattr(channel, attribute):
                    state[field] = getattr(channel, attribute)
        state.setdefault("last_connected_at", None)
        state.setdefault("last_inbound_at", None)
        state.setdefault("last_outbound_at", None)
        state.setdefault("consecutive_failures", 0)
        state.setdefault("reconnect_count", 0)
        state.setdefault("next_reconnect_at", None)
        state.setdefault("status", "disabled")
        state.setdefault("error", None)
        return state

    def metrics(self) -> dict[str, int]:
        return dict(self._metrics)

    def discover(self) -> list[ImEndpoint]:
        available = {
            "running", "reconnecting", "connecting", "starting",
        }
        return sorted(
            (
                endpoint for endpoint in self._discovered.values()
                if self.status(endpoint.channel_id)["status"] in available
            ),
            key=lambda item: item.key,
        )

    def resolve_endpoint(self, endpoint_key: str) -> ImEndpoint | None:
        return self._discovered.get(endpoint_key)

    def _with_configured_channel_name(self, endpoint: ImEndpoint) -> ImEndpoint:
        """Attach the local bot name before the first background enrichment completes."""

        configuration = self._known_configurations.get(endpoint.channel_id, {}).get("configuration")
        channel_name = self._clean_subject_name(
            configuration.get("name") if isinstance(configuration, dict) else None,
        )
        if not channel_name or endpoint.channel_name == channel_name:
            return endpoint
        return endpoint.model_copy(update={"channel_name": channel_name})

    def _schedule_endpoint_enrichment(self, endpoint: ImEndpoint) -> None:
        task = asyncio.create_task(self._enrich_discovered_endpoint(endpoint))
        self._metadata_tasks.add(task)
        task.add_done_callback(self._metadata_tasks.discard)

    def _schedule_subject_name_lookup(
        self, channel_id: str, subject_kind: str, subject_id: str,
    ) -> None:
        task = asyncio.create_task(
            self._lookup_subject_name(channel_id, subject_kind, subject_id),
        )
        self._metadata_tasks.add(task)
        task.add_done_callback(self._metadata_tasks.discard)

    async def _enrich_discovered_endpoint(self, endpoint: ImEndpoint) -> None:
        try:
            enriched = await self._enrich_endpoint(endpoint)
            current = self._discovered.get(endpoint.key)
            # The endpoint may have been enriched by an earlier inbound event
            # while this task was waiting on the platform API. Identity is
            # stable by key; display metadata can safely be refreshed on the
            # active binding even when the discovered copy has moved ahead.
            if current is None or current.key == endpoint.key:
                self._discovered[endpoint.key] = enriched
            # Endpoint names are resolved off the inbound path. Refresh any
            # active binding so the desktop immediately shows the same name.
            if self._binding_registry is not None:
                await self._binding_registry.refresh_endpoint(enriched)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Unable to enrich discovered Feishu endpoint", exc_info=True)

    async def list_recipients(
        self, channel_id: str, *, query: str = "", limit: int = 100,
        subject_type: str = "all",
    ) -> list[dict[str, Any]]:
        """List users and/or group chats visible to one Feishu bot."""

        if channel_id not in self._channels:
            raise RuntimeError("The Feishu channel is not running")
        if subject_type not in {"all", "direct", "group"}:
            raise ValueError("subject_type must be all, direct, or group")
        normalized_limit = min(max(int(limit), 1), 100)
        recipients: list[dict[str, Any]] = []
        per_kind_limit = normalized_limit if subject_type != "all" else max(1, (normalized_limit + 1) // 2)
        if subject_type in {"all", "direct"}:
            recipients.extend(await self._list_direct_recipients(channel_id, query, per_kind_limit))
        if subject_type in {"all", "group"}:
            recipients.extend(await self._list_group_recipients(channel_id, query, per_kind_limit))
        return recipients[:normalized_limit]

    async def _list_direct_recipients(
        self, channel_id: str, query: str, limit: int,
    ) -> list[dict[str, Any]]:
        page_token = ""
        recipients: list[dict[str, Any]] = []
        seen: set[str] = set()
        while len(recipients) < limit:
            params = {
                "department_id": "0",
                "department_id_type": "open_department_id",
                "user_id_type": "open_id",
                "page_size": str(min(50, limit - len(recipients))),
            }
            if page_token:
                params["page_token"] = page_token
            payload = await self._feishu_get(channel_id, "/contact/v3/users/find_by_department", params=params)
            if not isinstance(payload, dict):
                break
            for item in payload.get("items", []):
                if not isinstance(item, dict):
                    continue
                subject_id = str(item.get("open_id") or item.get("user_id") or "").strip()
                name = self._clean_subject_name(item.get("name") or item.get("nickname"))
                if not subject_id or subject_id in seen:
                    continue
                if query and query.casefold() not in f"{name or ''} {subject_id}".casefold():
                    continue
                seen.add(subject_id)
                recipients.append({
                    "subject_id": subject_id,
                    "subject_type": "direct",
                    "display_name": name or subject_id,
                    "email": self._clean_subject_name(item.get("email")),
                    "department_ids": item.get("department_ids") if isinstance(item.get("department_ids"), list) else [],
                })
                if len(recipients) >= limit:
                    break
            page_token = str(payload.get("page_token") or "").strip()
            if not page_token or not payload.get("has_more"):
                break
        return recipients

    async def _list_group_recipients(
        self, channel_id: str, query: str, limit: int,
    ) -> list[dict[str, Any]]:
        page_token = ""
        recipients: list[dict[str, Any]] = []
        seen: set[str] = set()
        while len(recipients) < limit:
            params = {
                "page_size": str(min(100, limit - len(recipients))),
            }
            if page_token:
                params["page_token"] = page_token
            payload = await self._feishu_get(channel_id, "/im/v1/chats", params=params)
            if not isinstance(payload, dict):
                break
            for item in payload.get("items", []):
                if not isinstance(item, dict):
                    continue
                chat_id = str(item.get("chat_id") or item.get("id") or "").strip()
                chat_type = str(item.get("chat_type") or item.get("chat_mode") or "").strip().casefold()
                if not chat_id or chat_id in seen or chat_type in {"p2p", "private", "direct", "user"}:
                    continue
                name = self._clean_subject_name(item.get("name") or item.get("chat_name"))
                description = self._clean_subject_name(item.get("description"))
                if query and query.casefold() not in f"{name or ''} {description or ''} {chat_id}".casefold():
                    continue
                seen.add(chat_id)
                recipients.append({
                    "subject_id": chat_id,
                    "subject_type": "group",
                    "display_name": name or chat_id,
                    "description": description,
                    "email": None,
                    "department_ids": [],
                })
                if len(recipients) >= limit:
                    break
            page_token = str(payload.get("page_token") or "").strip()
            if not page_token or not payload.get("has_more"):
                break
        return recipients

    async def send(self, endpoint: ImEndpoint, payload: dict[str, Any]) -> None:
        if endpoint.provider != "feishu" or endpoint.channel_id not in self._known_configurations:
            raise ValueError("This endpoint is not owned by a configured Feishu channel")
        if self._manager is None or endpoint.channel_id not in self._channels:
            raise RuntimeError("The Feishu channel is not running")
        limiter = self._send_limits.setdefault(endpoint.channel_id, asyncio.Semaphore(self._SEND_CONCURRENCY))
        async with limiter:
            previous = self._send_last_at.get(endpoint.channel_id, 0.0)
            delay = self._SEND_MIN_INTERVAL_SECONDS - (time.monotonic() - previous)
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                await self._send_unlimited(endpoint, payload)
            except Exception as exc:
                self._metrics["outbound_failures"] += 1
                channel = self._channels.get(endpoint.channel_id)
                if channel is not None and hasattr(channel, "hydro_consecutive_failures"):
                    channel.hydro_consecutive_failures += 1
                if isinstance(exc, ImDeliveryError) and exc.category == "rate_limited":
                    self._metrics["rate_limited"] += 1
                if isinstance(exc, ImDeliveryError) and exc.category != "rate_limited":
                    key = f"delivery_{exc.category}"
                    if key in self._metrics:
                        self._metrics[key] += 1
                elif not isinstance(exc, ImDeliveryError) and self._is_rate_limited(exc):
                    self._metrics["rate_limited"] += 1
                raise
            self._send_last_at[endpoint.channel_id] = time.monotonic()
            self._metrics["outbound_messages"] += 1
            channel = self._channels.get(endpoint.channel_id)
            if channel is not None and hasattr(channel, "hydro_last_outbound_at"):
                channel.hydro_last_outbound_at = self._now_iso()
                channel.hydro_consecutive_failures = 0

    @staticmethod
    def _is_rate_limited(exc: BaseException) -> bool:
        text = str(exc).casefold()
        return "429" in text or "rate limit" in text or "too many" in text

    async def _send_unlimited(self, endpoint: ImEndpoint, payload: dict[str, Any]) -> None:
        from harness_gateway.models import ChannelSubject

        subject = ChannelSubject(
            subject_id=endpoint.subject_id,
            chat_type=endpoint.subject_type,
            metadata={
                "chat_type": endpoint.subject_type,
                "chat_id": endpoint.subject_id if endpoint.subject_type == "group" else "",
                "to_handle": endpoint.subject_id,
            },
        )
        interaction = payload.get("payload", {}).get("interaction") if isinstance(payload.get("payload"), dict) else None
        if payload.get("kind") == "approval_required" and isinstance(interaction, dict):
            await self._send_interactive(endpoint, subject, interaction)
            return
        attachment_ids = payload.get("payload", {}).get("attachment_ids", []) if isinstance(payload.get("payload"), dict) else []
        if payload.get("kind") == "message.accepted" and isinstance(attachment_ids, list):
            from harness_gateway.models import TextContent
            parts = []
            text = self._render_text(payload)
            if text:
                parts.append(TextContent(text=text))
            for attachment_id in attachment_ids:
                media = self._media_content({"id": attachment_id})
                if media is not None:
                    parts.append(media)
            if parts:
                await self._manager.push_content(endpoint.channel_id, subject, parts)
                return
        text = self._render_text(payload)
        if text is None:
            return
        await self._manager.push_text(endpoint.channel_id, subject, text)

    async def _send_interactive(self, endpoint: ImEndpoint, subject: Any, interaction: dict[str, Any]) -> None:
        channel_id = endpoint.channel_id
        channel = self._channels.get(channel_id)
        if channel is None:
            raise RuntimeError("The Feishu channel is not running")
        card = interaction.get("card")
        if not isinstance(card, dict):
            raise ValueError("Approval card payload is invalid")
        content = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
        result = await channel._send_message(
            receive_id=subject.metadata.get("to_handle") or subject.subject_id,
            receive_id_type="chat_id" if subject.chat_type == "group" else "open_id",
            msg_type="interactive", content=content,
        )
        if result.get("code") != 0:
            raise classify_feishu_failure(
                code=result.get("code", "unknown"), message=result.get("msg"),
                http_status=result.get("status") or result.get("http_status"),
                retry_after_seconds=result.get("retry_after") or result.get("retry_after_seconds"),
            )
        approval_id = str(interaction.get("approval_id") or "").strip()
        card_id = str(card.get("metadata", {}).get("card_id") or "").strip()
        message_id = str(
            result.get("message_id")
            or (result.get("data") or {}).get("message_id")
            or "",
        ).strip()
        if not message_id:
            raise RuntimeError("Feishu accepted approval card without a message_id")
        if not approval_id or not card_id:
            raise RuntimeError("Approval card correlation metadata is missing")
        self._approval_messages.setdefault(approval_id, set()).add((channel_id, message_id))
        if self._store is not None:
            await asyncio.to_thread(
                self._store.record_im_approval_card,
                approval_id, "feishu", channel_id, endpoint.key, endpoint.subject_type,
                endpoint.subject_id, message_id, card_id,
            )
            approval = await asyncio.to_thread(self._store.approval, approval_id)
            if approval.status.value != "pending":
                resolved_decision = "approve" if approval.status.value == "approved" else "reject"
                task = asyncio.create_task(self._update_approval_cards(approval_id, resolved_decision))
                self._approval_update_tasks.add(task)
                task.add_done_callback(self._approval_update_tasks.discard)

    async def update_approval_cards(self, approval_id: str, decision: str) -> None:
        """Schedule best-effort terminal updates without blocking the decision callback."""

        if approval_id in self._approval_update_inflight:
            return
        self._approval_update_inflight.add(approval_id)
        task = asyncio.create_task(self._update_approval_cards(approval_id, decision))
        self._approval_update_tasks.add(task)
        def done(completed: asyncio.Task[Any]) -> None:
            self._approval_update_tasks.discard(completed)
            self._approval_update_inflight.discard(approval_id)
        task.add_done_callback(done)

    async def _update_approval_cards(self, approval_id: str, decision: str) -> None:
        targets = set(self._approval_messages.get(approval_id, set()))
        cards = []
        if self._store is not None:
            cards = await asyncio.to_thread(self._store.im_approval_cards, approval_id)
            targets.update((str(card["channel_id"]), str(card["message_id"])) for card in cards)
        if not targets:
            return
        from .approval_interactions import approval_resolved_card_payload
        from harness_gateway.channels.feishu import _API_BASE

        content = json.dumps(
            approval_resolved_card_payload(decision),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        async def update_one(channel_id: str, message_id: str) -> tuple[str, str, Exception | None]:
            channel = self._channels.get(channel_id)
            if channel is None:
                return channel_id, message_id, RuntimeError("Feishu channel is not running")
            try:
                http = await channel._ensure_http()
                headers = await channel._get_auth_headers()
                url = f"{_API_BASE}/im/v1/messages/{quote(message_id, safe='')}"
                async with asyncio.timeout(3):
                    async with http.patch(url, headers=headers, json={"content": content}) as response:
                        result = await response.json()
                if result.get("code") != 0:
                    raise classify_feishu_failure(
                        code=result.get("code", "unknown"), message=result.get("msg"),
                        http_status=response.status,
                        retry_after_seconds=response.headers.get("Retry-After"),
                    )
                return channel_id, message_id, None
            except Exception as exc:
                return channel_id, message_id, exc

        results = await asyncio.gather(*(update_one(*target) for target in targets))
        failed = []
        for channel_id, message_id, error in results:
            card_rows = [card for card in cards if card["channel_id"] == channel_id and card["message_id"] == message_id]
            if error is None:
                self._approval_messages.get(approval_id, set()).discard((channel_id, message_id))
                for card in card_rows:
                    self._approval_failure_notified.discard((approval_id, channel_id, card["subject_id"]))
                for card in card_rows:
                    await asyncio.to_thread(self._store.update_im_approval_card, card["id"], "resolved", decision=decision)
            else:
                failed.append((channel_id, message_id, error, card_rows))
                for card in card_rows:
                    await asyncio.to_thread(self._store.update_im_approval_card, card["id"], "failed", decision=decision, error=str(error)[:500])
                logger.warning(
                    "Unable to update Feishu approval card approval_id=%s message_id=%s error=%s",
                    approval_id, message_id[:24], error,
                )
        if approval_id in self._approval_messages and not self._approval_messages[approval_id]:
            self._approval_messages.pop(approval_id, None)
        if failed:
            attempt = self._approval_retry_counts.get(approval_id, 0) + 1
            self._approval_retry_counts[approval_id] = attempt
            if attempt < 3:
                await asyncio.sleep(2 ** (attempt - 1))
                await self._update_approval_cards(approval_id, decision)
            else:
                await self._notify_card_update_failures(approval_id, failed, decision)
                self._approval_retry_counts.pop(approval_id, None)

    async def _notify_card_update_failures(
        self, approval_id: str,
        failed: list[tuple[str, str, Exception, list[dict[str, Any]]]],
        decision: str,
    ) -> None:
        notified: set[tuple[str, str, str]] = set()
        for channel_id, _message_id, _error, cards in failed:
            for card in cards:
                key = (approval_id, channel_id, card["subject_id"])
                if key in notified or self._manager is None:
                    continue
                notified.add(key)
                if key in self._approval_failure_notified:
                    continue
                self._approval_failure_notified.add(key)
                try:
                    from harness_gateway.models import ChannelSubject
                    subject = ChannelSubject(
                        subject_id=card["subject_id"], chat_type=card["subject_type"],
                        metadata={"to_handle": card["subject_id"]},
                    )
                    label = "已批准" if decision == "approve" else "已拒绝"
                    await self._manager.push_text(
                        channel_id, subject,
                        f"审批{label}，但卡片状态更新失败，请以桌面端结果为准。",
                    )
                except Exception:
                    logger.warning("Unable to send Feishu approval update failure notice", exc_info=True)

    @staticmethod
    def _card_callback_to_dict(data: Any) -> dict[str, Any]:
        event = getattr(data, "event", None)
        action = getattr(event, "action", None)
        operator = getattr(event, "operator", None)
        value = getattr(action, "value", None) or {}
        return {
            "action": {"value": value},
            "operator": {"open_id": getattr(operator, "open_id", None), "user_id": getattr(operator, "user_id", None)},
        }

    @staticmethod
    def _card_toast_response(content: str, toast_type: str) -> Any:
        from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
        return P2CardActionTriggerResponse({"toast": {"type": toast_type, "content": content}})

    async def _enrich_endpoint(self, endpoint: ImEndpoint) -> ImEndpoint:
        configuration = self._known_configurations.get(endpoint.channel_id, {}).get("configuration")
        channel_name = self._clean_subject_name(
            configuration.get("name") if isinstance(configuration, dict) else None,
        )
        subject_kind = "chat" if endpoint.subject_type == "group" else "user"
        subject_name = await self._lookup_subject_name(
            endpoint.channel_id, subject_kind, endpoint.subject_id,
        )
        updates: dict[str, str] = {}
        if channel_name:
            updates["channel_name"] = channel_name
        if subject_name:
            prefix = "飞书群 · " if endpoint.subject_type == "group" else "飞书 · "
            updates["display_name"] = f"{prefix}{subject_name}"[:256]
        if not updates:
            return endpoint
        return endpoint.model_copy(update=updates)

    async def _enriched_source_metadata(
        self, message: Any, channel_id: str,
    ) -> dict[str, str]:
        source = self._source_metadata(message)
        sender_id = source.get("sender_id")
        if sender_id and not source.get("sender_name"):
            sender_name = await self._lookup_subject_name(channel_id, "user", sender_id)
            if sender_name:
                source["sender_name"] = sender_name
                source["display_name"] = f"飞书 · {sender_name}"[:256]
        return source

    async def _lookup_subject_name(
        self, channel_id: str, subject_kind: str, subject_id: str,
    ) -> str | None:
        cache_key = (channel_id, subject_kind, subject_id)
        now = time.monotonic()
        cached = self._subject_name_cache.get(cache_key)
        if cached is not None and now - cached[0] < _SUBJECT_NAME_CACHE_TTL_SECONDS:
            return cached[1]
        shared_key = (subject_kind, subject_id)
        shared = self._shared_subject_name_cache.get(shared_key)
        if shared is not None and now - shared[0] < _SUBJECT_NAME_CACHE_TTL_SECONDS:
            self._subject_name_cache[cache_key] = (now, shared[1])
            return shared[1]

        name: str | None = None
        try:
            if subject_kind == "chat":
                payload = await self._feishu_get(
                    channel_id, f"/im/v1/chats/{quote(subject_id, safe='')}",
                )
                item = payload.get("chat") if isinstance(payload, dict) and isinstance(payload.get("chat"), dict) else payload
                name = self._clean_subject_name(
                    (item.get("name") or item.get("chat_name")) if isinstance(item, dict) else None,
                )
                if not name:
                    for recipient in await self._list_group_recipients(channel_id, "", 100):
                        if recipient.get("subject_id") == subject_id:
                            name = self._clean_subject_name(recipient.get("display_name"))
                            break
            else:
                payload = await self._feishu_get(
                    channel_id,
                    f"/contact/v3/users/{quote(subject_id, safe='')}",
                    params={"user_id_type": "open_id"},
                )
                item = payload.get("user") if isinstance(payload, dict) else None
                if isinstance(item, dict):
                    name = self._clean_subject_name(item.get("name") or item.get("nickname"))
        except Exception:
            logger.info(
                "Unable to resolve Feishu %s name for %s",
                subject_kind,
                subject_id[:24],
                exc_info=True,
            )
        self._subject_name_cache[cache_key] = (now, name)
        if name:
            self._shared_subject_name_cache[shared_key] = (now, name)
        return name

    async def _feishu_get(
        self, channel_id: str, path: str, *, params: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        channel = self._channels.get(channel_id)
        if channel is None:
            return None
        async with asyncio.timeout(_SUBJECT_NAME_REQUEST_TIMEOUT_SECONDS):
            http = await channel._ensure_http()
            headers = await channel._get_auth_headers()
            async with http.get(
                f"https://open.feishu.cn/open-apis{path}",
                headers=headers,
                params=params,
            ) as response:
                payload = await response.json(content_type=None)
        if response.status >= 400 or not isinstance(payload, dict) or payload.get("code") != 0:
            logger.warning(
                "Feishu metadata lookup failed channel=%s path=%s status=%s code=%s",
                channel_id,
                path,
                response.status,
                payload.get("code") if isinstance(payload, dict) else "invalid",
            )
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) else None

    @staticmethod
    def _clean_subject_name(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = " ".join(value.split())[:120]
        return normalized or None

    @staticmethod
    def _endpoint_for_message(message: Any) -> ImEndpoint:
        metadata = message.metadata or {}
        chat_type = "group" if metadata.get("chat_type") == "group" else "direct"
        subject_id = (
            str(metadata.get("chat_id") or "").strip()
            if chat_type == "group"
            else str(metadata.get("sender_id") or "").strip()
        )
        if not subject_id:
            subject_id = str(getattr(message.channel_subject, "subject_id", "") or "").strip()
        if not subject_id:
            raise ValueError("The Feishu message did not contain a chat or sender ID")
        label = "群聊" if chat_type == "group" else "私聊"
        return ImEndpoint(
            provider="feishu",
            channel_id=str(message.channel_id),
            subject_type=chat_type,
            subject_id=subject_id,
            display_name=f"飞书{label} {subject_id[-12:]}",
        )

    @staticmethod
    def _source_metadata(message: Any) -> dict[str, str]:
        metadata = message.metadata or {}
        sender_id = str(metadata.get("sender_id") or "").strip()
        sender_name = str(metadata.get("sender_name") or "").strip()
        source: dict[str, str] = {}
        if sender_id:
            source["sender_id"] = sender_id
        if sender_name:
            source["sender_name"] = sender_name
        participant = sender_name or sender_id
        if participant:
            source["display_name"] = f"飞书 · {participant}"
        return source

    @classmethod
    def _source_metadata_for_endpoint(
        cls, message: Any, endpoint: ImEndpoint,
    ) -> dict[str, str]:
        """Reuse an already enriched direct endpoint name without an API wait."""

        source = cls._source_metadata(message)
        if endpoint.subject_type != "direct" or source.get("sender_name"):
            return source
        display_name = cls._clean_subject_name(endpoint.display_name)
        if not display_name:
            return source
        for prefix in ("飞书 · ", "飞书私聊 "):
            if display_name.startswith(prefix):
                display_name = display_name[len(prefix):].strip()
                break
        if display_name and display_name != endpoint.subject_id:
            source["sender_name"] = display_name
            source["display_name"] = f"飞书 · {display_name}"[:256]
        return source

    @staticmethod
    def _contains_media(message: Any) -> bool:
        return any(
            getattr(part, "type", "") in {"image", "file", "audio", "video"}
            for part in getattr(message, "content", ())
        )

    @staticmethod
    def _normalize_feishu_media_payload(raw_payload: Any) -> Any:
        """Map Feishu's video ``media`` event to the gateway file contract."""
        if not isinstance(raw_payload, dict) or raw_payload.get("message_type") != "media":
            return raw_payload
        payload = dict(raw_payload)
        content = payload.get("content")
        try:
            content_data = json.loads(content) if isinstance(content, str) else dict(content or {})
        except (TypeError, ValueError, json.JSONDecodeError):
            content_data = {}
        if not isinstance(content_data, dict):
            content_data = {}
        filename = str(content_data.get("file_name") or "").strip()
        if not Path(filename).suffix:
            content_data["file_name"] = f"{filename or 'attachment'}.mp4"
        payload["message_type"] = "file"
        payload["content"] = json.dumps(content_data, ensure_ascii=False)
        return payload

    def _media_content(self, attachment: dict[str, Any]) -> Any | None:
        if self._store is None or self._attachment_reader is None:
            raise RuntimeError("Attachment storage is unavailable for Feishu delivery")
        try:
            stored = self._store.attachment(str(attachment.get("id") or ""))
            content = self._attachment_reader(stored.storage_key)
        except (KeyError, OSError, ValueError) as exc:
            raise RuntimeError("The attachment is unavailable for Feishu delivery") from exc
        encoded = base64.b64encode(content).decode("ascii")
        if stored.media_type.startswith("image/"):
            from harness_gateway.models import ImageContent
            return ImageContent(data=encoded, mime_type=stored.media_type, alt_text=stored.original_name)
        if stored.media_type.startswith("audio/"):
            # Keep the original name so Feishu can upload MP3/WAV/etc. with
            # the correct file name and generic stream type. AudioContent
            # has no filename field and would otherwise be forced to opus.
            from harness_gateway.models import FileContent
            return FileContent(
                data=encoded,
                filename=stored.original_name,
                size=stored.byte_size,
                mime_type=stored.media_type,
            )
        from harness_gateway.models import FileContent
        return FileContent(
            data=encoded,
            filename=stored.original_name,
            size=stored.byte_size,
            mime_type=stored.media_type,
        )

    @staticmethod
    def _render_source_label(source: dict[str, Any]) -> str:
        """Build the same human-readable endpoint label used by the desktop UI."""

        provider_names = {"feishu": "飞书", "dingtalk": "钉钉", "wecom": "企业微信"}
        provider = provider_names.get(str(source.get("provider") or "").strip().casefold())
        subject_type = str(source.get("subject_type") or "").strip().casefold()
        if subject_type == "group":
            subject = str(
                source.get("subject_name")
                or source.get("display_name")
                or source.get("subject_id")
                or "共享会话成员",
            ).strip()
            subject_label = "群聊"
        else:
            subject = str(
                source.get("sender_name")
                or source.get("sender_id")
                or source.get("display_name")
                or source.get("subject_id")
                or "共享会话成员",
            ).strip()
            subject_label = "私聊" if subject_type == "direct" else ""

        if provider:
            for prefix in (f"{provider}群 · ", f"{provider}群聊 ", f"{provider} · "):
                if subject.startswith(prefix):
                    subject = subject[len(prefix):].strip()
                    break
        parts = [part for part in (provider, subject, subject_label, source.get("channel_name")) if part]
        return " · ".join(str(part).strip() for part in parts if str(part).strip()) or "共享会话成员"

    @staticmethod
    def _render_text(event: dict[str, Any]) -> str | None:
        kind = str(event.get("kind") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if kind == "message.accepted":
            source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
            name = FeishuGatewayTransport._render_source_label(source)
            text = str(payload.get("text") or "")
            return f"【{name}】\n{text}" if text else f"【{name}】"
        if kind in {"assistant.message", "assistant_delta"}:
            text = payload.get("text", payload.get("delta", ""))
            return f"【HyperAgent】\n{text}" if isinstance(text, str) and text else None
        if kind == "proactive.message":
            text = payload.get("text", "")
            return f"【HyperAgent】\n{text}" if isinstance(text, str) and text else None
        if kind == "binding.joined":
            return str(payload.get("text") or "已加入共享会话。")
        if kind == "binding.context_snapshot":
            lines = ["【加入时上下文摘要】"]
            count = payload.get("message_count")
            if isinstance(count, int):
                lines.append(f"共 {count} 条用户与助手历史消息。")
            for message in payload.get("recent_messages", []):
                if not isinstance(message, dict):
                    continue
                role = "用户" if message.get("role") == "user" else "HyperAgent"
                content = str(message.get("content") or "").strip()
                if content:
                    lines.append(f"{role}：{content}")
            if payload.get("unavailable"):
                lines.append(str(payload.get("notice") or "上下文摘要暂不可用。"))
            return "\n".join(lines)
        if kind == "binding.context_snapshot_failed":
            return str(payload.get("text") or "加入时上下文摘要投递失败，请在桌面端查看。")
        if kind == "binding.wizard.message":
            return str(payload.get("text") or "") or None
        if kind == "message.rejected":
            return str(payload.get("text") or "消息暂时无法处理。")
        if kind == "approval_required":
            interaction = payload.get("interaction")
            if isinstance(interaction, dict):
                return str(interaction.get("fallback_text") or "此 Run 需要人工审批，请点击审批卡片。")
            return "此 Run 需要人工审批，请在 HyperAgent 桌面端处理。"
        if kind == "approval_resolved":
            return "审批已在 HyperAgent 桌面端处理。"
        if kind == "error":
            return "HyperAgent 运行遇到错误，请查看桌面端运行详情。"
        if kind == "cancelled":
            return "HyperAgent 运行已取消。"
        # Completion is represented by the final aggregated assistant text.
        if kind == "completed":
            return None
        return None


class CompositeImTransport:
    """Keep the S1 fake transport available beside configured real channels."""

    def __init__(self, fake_transport: Any, feishu_transport: FeishuGatewayTransport) -> None:
        self.fake_transport = fake_transport
        self.feishu_transport = feishu_transport

    async def send(self, endpoint: ImEndpoint, payload: dict[str, Any]) -> None:
        if endpoint.provider == "feishu" and self.feishu_transport.configured(endpoint.channel_id):
            await self.feishu_transport.send(endpoint, payload)
            return
        await self.fake_transport.send(endpoint, payload)

    def configured(self, channel_id: str) -> bool:
        """Report whether a real Feishu channel is available for recovery."""

        return self.feishu_transport.configured(channel_id)

    async def update_approval_cards(self, approval_id: str, decision: str) -> None:
        await self.feishu_transport.update_approval_cards(approval_id, decision)

    def discover(self) -> list[ImEndpoint]:
        endpoints = {endpoint.key: endpoint for endpoint in self.fake_transport.discover()}
        endpoints.update({endpoint.key: endpoint for endpoint in self.feishu_transport.discover()})
        return sorted(endpoints.values(), key=lambda item: item.key)

    def resolve_endpoint(self, endpoint_key: str) -> ImEndpoint | None:
        endpoint = self.feishu_transport.resolve_endpoint(endpoint_key)
        if endpoint is not None:
            return endpoint
        return next(
            (item for item in self.fake_transport.discover() if item.key == endpoint_key),
            None,
        )

    def aggregate_assistant_deltas_for(self, bindings: list[Any]) -> bool:
        return self.feishu_transport.aggregate_assistant_deltas_for(bindings)
