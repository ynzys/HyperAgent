"""S1 application ingress, per-Run relay, and test transport contracts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Protocol

from ..resource_limits import join_thread
from .bindings import BindingRegistry, KeyedAsyncLockPool
from .contracts import ImEndpoint
from .approval_interactions import ApprovalInteractionRegistry, approval_card_payload
from .delivery_errors import ImDeliveryError
from ..models import ApprovalDecision
from ..attachments.vision import attachment_marker

logger = logging.getLogger("hyperagent.im.gateway")


class ImTransport(Protocol):
    async def send(self, endpoint: ImEndpoint, payload: dict[str, Any]) -> None: ...


class FakeImTransport:
    """In-memory transport used by tests; no platform SDK or network access."""

    def __init__(self) -> None:
        self.deliveries: list[tuple[ImEndpoint, dict[str, Any]]] = []
        self.endpoints: dict[str, ImEndpoint] = {}
        self._inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._inbound_task: asyncio.Task[None] | None = None

    def discover(self) -> list[ImEndpoint]:
        return sorted(self.endpoints.values(), key=lambda item: item.key)

    def register(self, endpoint: ImEndpoint) -> ImEndpoint:
        self.endpoints[endpoint.key] = endpoint
        return endpoint

    async def send(self, endpoint: ImEndpoint, payload: dict[str, Any]) -> None:
        self.deliveries.append((endpoint, dict(payload)))

    async def receive(self) -> dict[str, Any]:
        return await self._inbound.get()

    async def start(self, handler: Callable[[ImEndpoint, str, str], Awaitable[dict[str, Any]]]) -> None:
        if self._inbound_task and not self._inbound_task.done():
            return
        self._inbound_task = asyncio.create_task(self._consume(handler))

    async def stop(self) -> None:
        task, self._inbound_task = self._inbound_task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        while not self._inbound.empty():
            queued = self._inbound.get_nowait()
            reply = queued.get("_reply")
            if reply is not None and not reply.done():
                reply.set_exception(RuntimeError("The Fake IM transport stopped before processing this message"))

    async def submit(self, endpoint: ImEndpoint, platform_message_id: str, text: str) -> dict[str, Any]:
        if self._inbound_task is None or self._inbound_task.done():
            raise RuntimeError("The Fake IM transport inbound worker is not running")
        reply = asyncio.get_running_loop().create_future()
        await self._inbound.put({
            "endpoint": endpoint,
            "platform_message_id": platform_message_id,
            "text": text,
            "_reply": reply,
        })
        return await reply

    async def _consume(self, handler: Callable[[ImEndpoint, str, str], Awaitable[dict[str, Any]]]) -> None:
        while True:
            queued = await self.receive()
            reply = queued["_reply"]
            try:
                result = await handler(queued["endpoint"], queued["platform_message_id"], queued["text"])
            except Exception as exc:
                if not reply.done():
                    reply.set_exception(exc)
            else:
                if not reply.done():
                    reply.set_result(result)


class ProactiveBindPendingError(RuntimeError):
    """A proactive message was sent, but its in-memory binding needs retry."""


class ConversationIngress:
    """Validate endpoint ownership and persist one idempotent IM input."""

    def __init__(self, registry: BindingRegistry, store, service, gateway: "ImGateway") -> None:
        self.registry = registry
        self.store = store
        self.service = service
        self.gateway = gateway
        self._endpoint_locks = KeyedAsyncLockPool()

    async def start_desktop(
        self,
        conversation_id: str,
        content: str,
        capability_refs: tuple[str, ...] = (),
        attachment_ids: tuple[str, ...] = (),
        *,
        source: str = "desktop",
        **kwargs,
    ):
        if source == "desktop":
            kwargs["auto_interject"] = True
        if not capability_refs and not attachment_ids and not kwargs:
            # Preserve the two-argument seam used by older integrations and
            # test doubles for ordinary desktop messages.
            message, run, queued = await self.service.start(conversation_id, content)
        else:
            message, run, queued = await self.service.start(
                conversation_id, content, capability_refs, attachment_ids, **kwargs,
            )
        await self.gateway.publish_input(
            run.id, conversation_id, message.id, content,
            {"kind": source, "display_name": "本机操作员" if source == "desktop" else source},
            attachment_ids=attachment_ids,
        )
        bindings = await self.gateway.registry.snapshot(conversation_id)
        if bindings.bindings:
            self.gateway.attach_run(run.id)
        return message, run, queued

    async def accept(
        self,
        endpoint: ImEndpoint,
        platform_message_id: str,
        text: str,
        *,
        source_metadata: dict[str, str] | None = None,
        attachment_ids: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        if not platform_message_id.strip():
            raise ValueError("A platform message ID is required")
        if not text.strip() and not attachment_ids:
            raise ValueError("Message text or an attachment is required")
        async with self._endpoint_locks.hold(endpoint.key):
            binding = await self.registry.binding_for_endpoint(endpoint.key)
            if binding is None or binding.endpoint.key != endpoint.key or binding.state != "active":
                raise ValueError("The IM endpoint is not actively bound")
            existing = await join_thread(self.store.im_inbound_result, endpoint.key, platform_message_id)
            if existing is not None:
                return {"duplicate": True, "conversation_id": binding.conversation_id}
            safe_source_metadata = {
                key: " ".join(value.split())[:256]
                for key, value in (source_metadata or {}).items()
                if key in {"display_name", "sender_id", "sender_name", "channel_name", "subject_name"}
                and isinstance(value, str)
                and value.strip()
            }
            safe_source_metadata.setdefault(
                "display_name", endpoint.display_name or "IM participant",
            )
            if endpoint.channel_name:
                safe_source_metadata.setdefault("channel_name", endpoint.channel_name)
            if endpoint.subject_type == "group":
                safe_source_metadata.setdefault(
                    "subject_name",
                    (endpoint.display_name or endpoint.subject_id)
                    .replace("飞书群 · ", "", 1)
                    .replace("飞书群聊 ", "", 1),
                )
            source = {
                "endpoint_key": endpoint.key,
                "platform_message_id": platform_message_id,
                **endpoint.model_dump(),
                "metadata": safe_source_metadata,
            }
            run_content = text.strip()
            if attachment_ids:
                markers = "\n".join(attachment_marker(item) for item in attachment_ids)
                run_content = f"{run_content}\n{markers}".strip()
            message, run, queued = await self.service.start(
                binding.conversation_id, run_content, attachment_ids=attachment_ids, im_source=source,
            )
            await self.gateway.publish_input(
                run.id, binding.conversation_id, message.id, text,
                {"provider": endpoint.provider, "subject_type": endpoint.subject_type,
                 "subject_id": endpoint.subject_id, "channel_name": endpoint.channel_name,
                 "subject_name": endpoint.display_name if endpoint.subject_type == "group" else None,
                 **safe_source_metadata},
                attachment_ids=attachment_ids,
                exclude_endpoint_key=endpoint.key,
            )
            self.gateway.attach_run(run.id)
            return {"duplicate": False, "message_id": message.id, "run_id": run.id, "queued": queued}


class ImGateway:
    """Own one relay task per Run and fan visible events to current generations."""

    _VISIBLE_RUN_KINDS = {"assistant_delta", "approval_required", "approval_resolved", "completed", "error", "cancelled"}

    def __init__(self, registry: BindingRegistry, store, service, transport: ImTransport) -> None:
        self.registry = registry
        self.store = store
        self.service = service
        self.transport = transport
        self.ingress = ConversationIngress(registry, store, service, self)
        self._relay_tasks: dict[str, asyncio.Task[None]] = {}
        self._conversation_locks = KeyedAsyncLockPool()
        self._binding_locks = KeyedAsyncLockPool()
        self._join_errors: dict[str, str] = {}
        self._pending_proactive_binds: dict[str, tuple[ImEndpoint, str, str]] = {}
        self._delivery_worker: asyncio.Task[None] | None = None
        self._delivery_wakeup = asyncio.Event()
        self.approval_interactions = ApprovalInteractionRegistry()

    def join_error(self, endpoint_key: str) -> str | None:
        return self._join_errors.get(endpoint_key)

    @asynccontextmanager
    async def _conversation_lifecycle_guard(self, conversation_id: str):
        guard = getattr(self.service, "conversation_lifecycle_guard", None)
        if guard is None:
            yield
            return
        async with guard(conversation_id):
            yield

    async def bind_endpoint(self, endpoint: ImEndpoint, conversation_id: str) -> dict[str, Any]:
        """Bind an endpoint and deliver its join notice and marked context snapshot first."""

        async with self._conversation_lifecycle_guard(conversation_id):
            async with self._binding_locks.hold(endpoint.key):
                existing = await self.registry.binding_for_endpoint(endpoint.key)
                if existing is not None and existing.conversation_id == conversation_id and existing.state == "active":
                    return {
                        "snapshot": await self.registry.snapshot(conversation_id),
                        "join_status": "already_active",
                        "error": self.join_error(endpoint.key),
                    }
                active_run = await join_thread(self.store.active_run_for_conversation, conversation_id)
                if active_run is not None:
                    raise ValueError("Wait for the active Run to finish before binding an IM endpoint")

                binding = await self.registry.bind(endpoint, conversation_id)
                if binding.state == "active":
                    return {
                        "snapshot": await self.registry.snapshot(conversation_id),
                        "join_status": "already_active",
                        "error": self.join_error(endpoint.key),
                    }

                status, error = await self._send_join_context(binding, allow_joining=True)
                activated = await self.registry.activate(endpoint.key, binding.generation)
                if not activated and status != "skipped_unbound":
                    status, error = "skipped_unbound", None
                if status == "failed" and error:
                    self._join_errors[endpoint.key] = error
                else:
                    self._join_errors.pop(endpoint.key, None)
                return {
                    "snapshot": await self.registry.snapshot(conversation_id),
                    "join_status": status,
                    "error": error,
                }

    async def proactive_bind(
        self, endpoint: ImEndpoint, conversation_id: str, text: str,
    ) -> dict[str, Any]:
        """Send a desktop initiated message, then activate or transfer its endpoint."""

        async with self._conversation_lifecycle_guard(conversation_id):
            active_run = await join_thread(self.store.active_run_for_conversation, conversation_id)
            if active_run is not None:
                raise ValueError("Wait for the active Run to finish before binding an IM endpoint")
            async with self._binding_locks.hold(endpoint.key):
                pending = self._pending_proactive_binds.get(endpoint.key)
                resent = True
                if pending is not None:
                    pending_endpoint, pending_conversation_id, pending_text = pending
                    if (pending_endpoint != endpoint
                            or pending_conversation_id != conversation_id
                            or pending_text != text):
                        raise ProactiveBindPendingError(
                            "A previous proactive message was sent but its binding is pending; retry that same request first",
                        )
                    resent = False
                else:
                    await self.transport.send(endpoint, {
                        "kind": "proactive.message",
                        "payload": {"text": text},
                    })
                try:
                    binding, previous_conversation_id = await self.registry.bind_or_transfer(
                        endpoint, conversation_id,
                    )
                except Exception as exc:
                    if resent:
                        self._pending_proactive_binds[endpoint.key] = (endpoint, conversation_id, text)
                    raise ProactiveBindPendingError(
                        "The proactive message was sent, but the endpoint binding was not committed; retry the same request",
                    ) from exc
                self._pending_proactive_binds.pop(endpoint.key, None)
                return {
                    "binding": binding,
                    "transferred": previous_conversation_id is not None,
                    "previous_conversation_id": previous_conversation_id,
                }

    async def retry_join_context(self, conversation_id: str, endpoint_key: str) -> dict[str, str | None]:
        async with self._binding_locks.hold(endpoint_key):
            binding = await self.registry.binding_for_endpoint(endpoint_key)
            if binding is None or binding.conversation_id != conversation_id or binding.state != "active":
                raise ValueError("The endpoint is no longer actively bound to this Conversation")
            status, error = await self._send_join_context(binding, allow_joining=False)
            if status == "failed" and error:
                self._join_errors[endpoint_key] = error
            else:
                self._join_errors.pop(endpoint_key, None)
            return {"join_status": status, "error": error}

    async def _send_join_context(self, binding, *, allow_joining: bool) -> tuple[str, str | None]:
        summary_error: str | None = None
        try:
            messages = await join_thread(
                self.store.conversation_user_assistant_messages, binding.conversation_id,
            )
            recent_messages = [
                {
                    "role": getattr(message.role, "value", str(message.role)),
                    "content": message.content[-800:],
                }
                for message in messages[-8:]
            ]
            snapshot = {
                "label": "加入时上下文摘要",
                "is_snapshot": True,
                "message_count": len(messages),
                "recent_messages": recent_messages,
            }
        except Exception as exc:
            summary_error = f"Unable to prepare join context: {str(exc)[:300]}"
            snapshot = {
                "label": "加入时上下文摘要",
                "is_snapshot": True,
                "unavailable": True,
                "notice": "加入时上下文摘要暂不可用，请在桌面端重试。",
            }

        errors: list[str] = [summary_error] if summary_error else []

        async def deliver_join_context() -> None:
            for event in (
                {
                    "kind": "binding.joined",
                    "payload": {"text": "已由本机操作员加入共享会话。"},
                },
                {"kind": "binding.context_snapshot", "payload": snapshot},
            ):
                try:
                    await self.transport.send(binding.endpoint, event)
                except Exception as exc:
                    errors.append(str(exc)[:300] or exc.__class__.__name__)
            if errors:
                try:
                    await self.transport.send(binding.endpoint, {
                        "kind": "binding.context_snapshot_failed",
                        "payload": {"text": "加入时上下文摘要投递失败，请在桌面端查看并重试。"},
                    })
                except Exception as exc:
                    errors.append(str(exc)[:300] or exc.__class__.__name__)

        async with self._conversation_locks.hold(binding.conversation_id):
            current = await self.registry.if_current(
                binding.endpoint.key, binding.conversation_id, binding.generation,
                deliver_join_context, allow_joining=allow_joining,
            )
        if not current:
            return "skipped_unbound", None
        if errors:
            return "failed", "; ".join(error for error in errors if error)[:500]
        return "delivered", None

    def attach_run(self, run_id: str) -> None:
        task = self._relay_tasks.get(run_id)
        if task is None or task.done():
            task = asyncio.create_task(self._relay_run(run_id))
            self._relay_tasks[run_id] = task
            task.add_done_callback(lambda completed: self._relay_tasks.pop(run_id, None) if self._relay_tasks.get(run_id) is completed else None)

    def start_delivery_worker(self) -> None:
        if self._delivery_worker is None or self._delivery_worker.done():
            self._delivery_worker = asyncio.create_task(self._run_delivery_worker())

    async def stop_delivery_worker(self) -> None:
        task, self._delivery_worker = self._delivery_worker, None
        tasks = tuple(self._relay_tasks.values()) + ((task,) if task else ())
        for pending in tasks:
            pending.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._relay_tasks.clear()

    def wake_delivery_worker(self) -> None:
        self._delivery_wakeup.set()

    async def _run_delivery_worker(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._delivery_wakeup.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass
            self._delivery_wakeup.clear()
            try:
                await self.recover_pending_deliveries()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("IM delivery recovery cycle failed")

    async def _finish_delivery(self, delivery_key: str, status: str, error: str | ImDeliveryError | None) -> None:
        delivery_error = error if isinstance(error, ImDeliveryError) else None
        if delivery_error is not None:
            error = delivery_error.as_text()
        await join_thread(self.store.finalize_im_delivery, delivery_key, status, error)
        if status != "failed":
            return
        if delivery_error is not None:
            if not delivery_error.retryable:
                logger.error(
                    "IM delivery permanently failed delivery_key=%s category=%s error=%s",
                    delivery_key, delivery_error.category, error,
                )
                return
        attempts = await join_thread(self.store.im_delivery_attempts, delivery_key)
        if attempts >= 5:
            logger.error("IM delivery permanently failed delivery_key=%s attempts=%d error=%s", delivery_key, attempts, error)
            return
        retry_after = delivery_error.retry_after_seconds if delivery_error else None
        if error:
            match = re.search(r"retry[- _]?after\s*[:=]\s*(\d+)", error, re.IGNORECASE)
            if match:
                retry_after = int(match.group(1))
        delay = min(300, retry_after if retry_after is not None else 5 * (2 ** max(0, attempts - 1)))
        await join_thread(self.store.schedule_im_delivery_retry, delivery_key, error, delay)
        logger.warning(
            "IM delivery scheduled for retry delivery_key=%s attempt=%d delay=%ss retry_after=%s error=%s",
            delivery_key, attempts, delay, retry_after, error,
        )

    async def recover_pending_deliveries(self) -> int:
        """Resume durable IM deliveries without recreating long-lived bindings."""

        rows = await join_thread(self.store.pending_im_deliveries)
        recovered = 0
        for row in rows:
            try:
                endpoint = ImEndpoint.model_validate(json.loads(row["endpoint_json"]))
                payload = json.loads(row["payload_json"])
                if not isinstance(payload, dict):
                    raise ValueError("The persisted IM delivery payload is not an object")
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                await join_thread(
                    self.store.finalize_im_delivery,
                    row["delivery_key"], "failed", f"Invalid persisted IM delivery: {str(exc)[:300]}",
                )
                continue

            binding = await self.registry.binding_for_endpoint(row["endpoint_key"])
            if binding is not None and (
                binding.conversation_id != row["conversation_id"]
                or binding.generation != row["generation"]
            ):
                await join_thread(
                    self.store.finalize_im_delivery,
                    row["delivery_key"], "skipped_unbound", "The endpoint binding changed before delivery recovery",
                )
                continue

            configured = getattr(self.transport, "configured", None)
            if endpoint.provider == "feishu" and callable(configured) and not configured(endpoint.channel_id):
                # Leave the row pending. A later channel reconnect can retry it.
                continue

            async def deliver() -> None:
                await self.transport.send(endpoint, payload)

            started = await join_thread(self.store.start_im_delivery, row["delivery_key"])
            if not started:
                continue
            status, error = "delivered", None
            try:
                if binding is None:
                    await deliver()
                else:
                    current = await self.registry.if_current(
                        endpoint.key, row["conversation_id"], row["generation"], deliver,
                    )
                    if not current:
                        status = "skipped_unbound"
            except Exception as exc:
                status, error = "failed", exc if isinstance(exc, ImDeliveryError) else str(exc)[:500]
            await self._finish_delivery(row["delivery_key"], status, error)
            recovered += 1
        return recovered

    async def publish_input(
        self, run_id: str, conversation_id: str, message_id: str, text: str, source: dict[str, Any],
        *, attachment_ids: tuple[str, ...] = (), exclude_endpoint_key: str | None = None,
    ) -> None:
        await self._fanout(run_id, conversation_id, 0, "message.accepted", {
            "message_id": message_id, "text": text, "source": source,
            "attachment_ids": list(attachment_ids),
        }, exclude_endpoint_key=exclude_endpoint_key)

    async def _relay_run(self, run_id: str) -> None:
        run = await join_thread(self.store.run, run_id)
        cursor = 0
        terminal = {"succeeded", "failed", "cancelled", "interrupted"}
        initial_snapshot = await self.registry.snapshot(run.conversation_id)
        aggregate_deltas = bool(
            getattr(self.transport, "aggregate_assistant_deltas_for", lambda _bindings: False)(
                initial_snapshot.bindings,
            )
        )
        assistant_parts: list[str] = []

        async def flush_assistant(sequence: int) -> None:
            if not assistant_parts:
                return
            text = "".join(assistant_parts)
            assistant_parts.clear()
            if text:
                await self._fanout(
                    run_id, run.conversation_id, sequence, "assistant.message", {"text": text},
                )

        while run.status.value not in terminal:
            async for event in self.service.events(run_id, after_sequence=cursor):
                cursor = event.sequence or cursor
                if aggregate_deltas and event.kind == "assistant_delta":
                    payload = event.payload if isinstance(event.payload, dict) else {}
                    delta = payload.get("delta", payload.get("text", ""))
                    if isinstance(delta, str) and delta:
                        assistant_parts.append(delta)
                    continue
                if event.kind in self._VISIBLE_RUN_KINDS:
                    if aggregate_deltas:
                        await flush_assistant(cursor)
                    await self._fanout(run_id, run.conversation_id, cursor, event.kind, event.payload)
            run = await join_thread(self.store.run, run_id)
            if run.status.value not in terminal:
                await asyncio.sleep(0.05)
        if aggregate_deltas:
            await flush_assistant(cursor)

    async def _fanout(
        self, run_id: str, conversation_id: str, sequence: int, kind: str, payload: dict[str, Any],
        *, exclude_endpoint_key: str | None = None,
    ) -> None:
        # Feishu renders no text for the terminal marker; do not create a
        # misleading delivered receipt for an event that is never sent.
        if kind == "completed":
            return
        # Capture generations before waiting for the Conversation's ordered stream lock.
        # If an endpoint is unbound/rebound while queued, if_current rejects that old generation.
        snapshot = await self.registry.snapshot(conversation_id)
        async with self._conversation_locks.hold(conversation_id):
            for binding in snapshot.bindings:
                if binding.state != "active":
                    continue
                if exclude_endpoint_key and binding.endpoint.key == exclude_endpoint_key:
                    continue
                event_payload = payload
                if kind == "approval_required":
                    event_payload = await self._approval_event_payload(payload, binding)
                event = {"sequence": sequence, "kind": kind, "payload": event_payload}
                serialized = json.dumps(event, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
                delivery_key = hashlib.sha256(
                    f"{run_id}:{sequence}:{binding.endpoint.key}:{binding.generation}:{kind}:{serialized}".encode(),
                ).hexdigest()
                claimed = await join_thread(
                    self.store.claim_im_delivery,
                    delivery_key=delivery_key, run_id=run_id, conversation_id=conversation_id,
                    endpoint_key=binding.endpoint.key, generation=binding.generation, kind=kind,
                    endpoint=binding.endpoint.model_dump(mode="json"), payload=event,
                )
                if not claimed:
                    continue
                started = await join_thread(self.store.start_im_delivery, delivery_key)
                if not started:
                    continue
                status, error = "delivered", None

                async def deliver() -> None:
                    nonlocal status, error
                    try:
                        await self.transport.send(binding.endpoint, event)
                    except Exception as exc:
                        status, error = "failed", exc if isinstance(exc, ImDeliveryError) else str(exc)[:500]

                current = await self.registry.if_current(
                    binding.endpoint.key, conversation_id, binding.generation, deliver,
                )
                if not current:
                    status = "skipped_unbound"
                await self._finish_delivery(delivery_key, status, error)

    async def drain(self) -> None:
        tasks = tuple(self._relay_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def decide_approval(
        self, approval_id: str, endpoint_key: str, actor_id: str, decision,
    ):
        approval = await join_thread(self.store.approval, approval_id)
        run = await join_thread(self.store.run, approval.run_id)
        binding = await self.registry.binding_for_endpoint(endpoint_key)
        if binding is None or binding.state != "active" or binding.conversation_id != run.conversation_id:
            raise ValueError("The approving endpoint is not bound to this Conversation")
        decided = await self.service.decide_approval(approval_id, decision)
        await join_thread(
            self.store.record_im_approval_decision,
            approval_id, endpoint_key, actor_id, decision.value,
        )
        await self.update_approval_cards(approval_id, decision.value)
        return decided

    async def update_approval_cards(self, approval_id: str, decision: str) -> None:
        update_cards = getattr(self.transport, "update_approval_cards", None)
        if update_cards is None:
            return
        try:
            await update_cards(approval_id, decision)
        except Exception:
            # The Runtime decision is authoritative; platform synchronization retries in the transport.
            logger.exception("Unable to synchronize approval cards approval_id=%s", approval_id)

    async def handle_approval_interaction(
        self, token: str, actor_id: str, decision: str,
    ) -> tuple[Any, Any]:
        interaction = self.approval_interactions.consume(token)
        if interaction is None:
            raise ValueError("The approval interaction is invalid, expired, or already used")
        if interaction.instance_id != self.registry.instance_id:
            raise ValueError("The approval interaction belongs to an expired Runtime instance")
        binding = await self.registry.binding_for_endpoint(interaction.endpoint_key)
        if (binding is None or binding.state != "active"
                or binding.generation != interaction.generation):
            raise ValueError("The approving endpoint is no longer actively bound")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise ValueError("The approving actor is missing")
        approval_decision = ApprovalDecision(decision)
        return await self.decide_approval(
            interaction.approval_id, binding.endpoint.key, actor_id.strip(), approval_decision,
        )

    async def _approval_event_payload(self, payload: dict[str, Any], binding) -> dict[str, Any]:
        approval = payload.get("approval") if isinstance(payload.get("approval"), dict) else {}
        approval_id = str(payload.get("approval_id") or approval.get("id") or "")
        tools = payload.get("tools") if isinstance(payload.get("tools"), list) else []
        approve_token = self.approval_interactions.issue(
            approval_id, binding.endpoint.key, binding.generation, self.registry.instance_id,
        )
        reject_token = self.approval_interactions.issue(
            approval_id, binding.endpoint.key, binding.generation, self.registry.instance_id,
        )
        return {
            **payload,
            "interaction": {
                "provider": "feishu",
                "approval_id": approval_id,
                "card": approval_card_payload(
                    card_correlation_id=secrets.token_urlsafe(18),
                    action_kind=str(payload.get("action_kind") or "tool"),
                    tools=tools,
                    approve_token=approve_token,
                    reject_token=reject_token,
                ),
                "fallback_text": "此 Run 需要人工审批，请点击卡片中的批准或拒绝。",
            },
        }
