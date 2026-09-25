"""Feishu text adapter over the platform-neutral HydroAgent IM contract.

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
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from .contracts import ImEndpoint

logger = logging.getLogger(__name__)

InboundHandler = Callable[..., Awaitable[dict[str, Any]]]
_SUBJECT_NAME_CACHE_TTL_SECONDS = 3600.0
_SUBJECT_NAME_REQUEST_TIMEOUT_SECONDS = 2.0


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
        self._binding_registry: Any | None = None

    async def start(
        self,
        configurations: list[dict[str, Any]],
        inbound_handler: InboundHandler,
        binding_registry: Any | None = None,
    ) -> None:
        """Replace the live channel set with persisted enabled configurations."""

        async with self._lifecycle_lock:
            await self._stop_locked()
            self._inbound_handler = inbound_handler
            self._binding_registry = binding_registry
            self._known_configurations = {
                str(item["channel_id"]): item for item in configurations
            }
            self._runtime_states = {}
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
                from harness_gateway.models import ChannelSubject, InboundMessage, MessageEvent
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

            class ObservedFeishuChannel(FeishuChannel):
                def __init__(self, *args: Any, hydro_channel_id: str, **kwargs: Any) -> None:
                    super().__init__(*args, **kwargs)
                    self.hydro_channel_id = hydro_channel_id
                    self.hydro_status = "starting"

                async def start(self) -> None:
                    self.hydro_status = "connecting"
                    try:
                        await super().start()
                    except Exception:
                        self.hydro_status = "error"
                        raise
                    self.hydro_status = "running"

                def _on_ws_reconnecting(self) -> None:
                    self.hydro_status = "reconnecting"
                    super()._on_ws_reconnecting()

                def _on_ws_reconnected(self) -> None:
                    self.hydro_status = "running"
                    super()._on_ws_reconnected()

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
                        raise RuntimeError(f"Feishu rejected text delivery (code={code})")
                    return result

            async def process_inbound(message: InboundMessage):
                endpoint: ImEndpoint | None = None
                try:
                    raw_endpoint = owner._endpoint_for_message(message)
                    endpoint = owner._discovered.get(raw_endpoint.key, raw_endpoint)
                    endpoint = owner._with_configured_channel_name(endpoint)
                    owner._discovered[endpoint.key] = endpoint
                    owner._schedule_endpoint_enrichment(raw_endpoint)
                    text = extract_text(message.content).strip()
                    message_id = str((message.metadata or {}).get("message_id") or "").strip()
                    if not text:
                        await owner.send(endpoint, {
                            "kind": "message.rejected",
                            "payload": {"text": "S2 当前仅支持文本消息，请发送文字继续。"},
                        })
                    elif owner._inbound_handler is None:
                        raise RuntimeError("Feishu inbound handler is unavailable")
                    else:
                        if owner._contains_media(message):
                            await owner.send(endpoint, {
                                "kind": "message.rejected",
                                "payload": {"text": "S2 仅支持纯文本消息，请移除图片或文件后重试。"},
                            })
                        else:
                            # Endpoint enrichment already runs in the background.
                            # Keep the inbound path on platform-provided metadata;
                            # a cold name lookup must not delay message acceptance.
                            source_metadata = owner._source_metadata_for_endpoint(message, endpoint)
                            sender_id = source_metadata.get("sender_id")
                            if sender_id and not source_metadata.get("sender_name"):
                                owner._schedule_subject_name_lookup(
                                    endpoint.channel_id, "user", sender_id,
                                )
                            await owner._inbound_handler(
                                endpoint,
                                message_id,
                                text,
                                source_metadata=source_metadata,
                            )
                except Exception:
                    logger.exception("Unable to process an inbound Feishu message")
                    if endpoint is not None:
                        try:
                            await owner.send(endpoint, {
                                "kind": "message.rejected",
                                "payload": {"text": "消息暂时无法处理，请检查 HydroAgent 桌面端状态后重试。"},
                            })
                        except Exception:
                            logger.debug("Unable to send Feishu inbound failure notice", exc_info=True)
                # The HydroAgent Gateway owns the Run and its fan-out. Returning a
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
                channel = ObservedFeishuChannel(
                    process_inbound,
                    config,
                    channel_id=channel_id,
                    hydro_channel_id=channel_id,
                )
                channels[channel_id] = channel

            self._channels = channels
            self._manager = ChannelManager(
                channels=channels,
                workers_per_channel=1,
            )
            await self._manager.start()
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

    async def stop(self) -> None:
        async with self._lifecycle_lock:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        manager, self._manager = self._manager, None
        self._channels = {}
        self._subject_name_cache.clear()
        metadata_tasks, self._metadata_tasks = self._metadata_tasks, set()
        for task in metadata_tasks:
            task.cancel()
        if metadata_tasks:
            await asyncio.gather(*metadata_tasks, return_exceptions=True)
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
        state.setdefault("status", "disabled")
        state.setdefault("error", None)
        return state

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
        from harness_gateway.models import ChannelSubject

        text = self._render_text(payload)
        if text is None:
            return
        subject = ChannelSubject(
            subject_id=endpoint.subject_id,
            chat_type=endpoint.subject_type,
            metadata={
                "chat_type": endpoint.subject_type,
                "chat_id": endpoint.subject_id if endpoint.subject_type == "group" else "",
                "to_handle": endpoint.subject_id,
            },
        )
        await self._manager.push_text(endpoint.channel_id, subject, text)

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
            return f"【{name}】\n{text}" if text else None
        if kind in {"assistant.message", "assistant_delta"}:
            text = payload.get("text", payload.get("delta", ""))
            return f"【HydroAgent】\n{text}" if isinstance(text, str) and text else None
        if kind == "proactive.message":
            text = payload.get("text", "")
            return f"【HydroAgent】\n{text}" if isinstance(text, str) and text else None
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
                role = "用户" if message.get("role") == "user" else "HydroAgent"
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
            return "此 Run 需要人工审批，请在 HydroAgent 桌面端处理。"
        if kind == "approval_resolved":
            return "审批已在 HydroAgent 桌面端处理。"
        if kind == "error":
            return "HydroAgent 运行遇到错误，请查看桌面端运行详情。"
        if kind == "cancelled":
            return "HydroAgent 运行已取消。"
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
