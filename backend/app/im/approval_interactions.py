"""Short-lived, single-use approval interactions for IM transports."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovalInteraction:
    approval_id: str
    endpoint_key: str
    generation: int
    instance_id: str
    expires_at: float


class ApprovalInteractionRegistry:
    def __init__(self, secret: bytes | None = None, *, ttl_seconds: int = 900) -> None:
        if ttl_seconds < 1:
            raise ValueError("Approval interaction TTL must be positive")
        self._secret = secret or secrets.token_bytes(32)
        self._ttl_seconds = ttl_seconds
        self._pending: dict[str, ApprovalInteraction] = {}
        self._consumed: set[str] = set()

    def issue(
        self, approval_id: str, endpoint_key: str, generation: int, instance_id: str,
    ) -> str:
        self._expire()
        nonce = secrets.token_urlsafe(24)
        value = ApprovalInteraction(
            approval_id=approval_id,
            endpoint_key=endpoint_key,
            generation=generation,
            instance_id=instance_id,
            expires_at=time.time() + self._ttl_seconds,
        )
        self._pending[nonce] = value
        signature = hmac.new(self._secret, nonce.encode(), hashlib.sha256).hexdigest()
        return f"{nonce}.{signature}"

    def consume(self, token: str) -> ApprovalInteraction | None:
        try:
            nonce, signature = token.rsplit(".", 1)
        except ValueError:
            return None
        expected = hmac.new(self._secret, nonce.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        self._expire()
        item = self._pending.pop(nonce, None)
        if item is None or nonce in self._consumed:
            return None
        self._consumed.add(nonce)
        return item

    def invalidate_endpoint(self, endpoint_key: str) -> None:
        self._pending = {
            nonce: item for nonce, item in self._pending.items()
            if item.endpoint_key != endpoint_key
        }

    def _expire(self) -> None:
        now = time.time()
        self._pending = {
            nonce: item for nonce, item in self._pending.items()
            if item.expires_at > now
        }
        if len(self._consumed) > 10_000:
            self._consumed.clear()


def approval_card_payload(
    *, card_correlation_id: str, action_kind: str, tools: list[dict],
    approve_token: str, reject_token: str,
) -> dict:
    elements: list[dict] = []
    for item in tools[:8]:
        summary = str(item.get("summary") or item.get("name") or "需要审批的操作")[:500]
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": f"• {summary}"}})
    if not elements:
        elements.append({
            "tag": "div",
            "text": {"tag": "plain_text", "content": f"操作类型：{action_kind[:120]}"},
        })
    elements.append({
        "tag": "action",
        "actions": [
            {
                "tag": "button", "text": {"tag": "plain_text", "content": "批准"},
                "type": "primary", "value": {"token": approve_token, "decision": "approve"},
            },
            {
                "tag": "button", "text": {"tag": "plain_text", "content": "拒绝"},
                "type": "danger", "value": {"token": reject_token, "decision": "reject"},
            },
        ],
    })
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "HyperAgent 操作审批"},
        },
        "elements": elements,
        "metadata": {"card_id": card_correlation_id},
    }


def approval_resolved_card_payload(decision: str) -> dict:
    """Render the terminal, non-actionable card returned after a decision."""

    label = "已批准" if decision == "approve" else "已拒绝"
    template = "green" if decision == "approve" else "red"
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": template,
            "title": {"tag": "plain_text", "content": f"HyperAgent 操作审批 · {label}"},
        },
        "elements": [{
            "tag": "div",
            "text": {"tag": "plain_text", "content": f"审批{label}，此卡片已失效。"},
        }],
    }


def parse_feishu_card_callback(event: dict) -> tuple[str, str, str] | None:
    """Extract a verified callback shape; cryptographic verification is done by Feishu SDK."""

    if not isinstance(event, dict):
        return None
    action = event.get("action") if isinstance(event.get("action"), dict) else {}
    value = action.get("value") if isinstance(action.get("value"), dict) else {}
    token = value.get("token")
    decision = value.get("decision")
    operator = event.get("operator") if isinstance(event.get("operator"), dict) else {}
    actor_id = operator.get("open_id") or operator.get("user_id")
    if not all(isinstance(item, str) and item for item in (token, actor_id)):
        return None
    if decision not in {"approve", "reject"}:
        return None
    return token, actor_id, decision
