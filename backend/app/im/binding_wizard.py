"""Short-lived text-driven setup and control for Feishu chats."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Literal

from .bindings import KeyedAsyncLockPool
from .contracts import ImEndpoint

_TTL = timedelta(minutes=15)
_MAX_CHOICES = 20
_UNBIND_CONFIRM_TTL = timedelta(minutes=2)
_UNBIND_COMMANDS = frozenset({"解绑", "/hydro unbind"})
_UNBIND_CONFIRM_COMMANDS = frozenset({"确认解绑", "/hydro confirm-unbind"})
_UNBIND_CANCEL_COMMANDS = frozenset({"取消", "/hydro cancel"})


@dataclass
class _WizardState:
    endpoint: ImEndpoint
    expires_at: datetime
    step: Literal["project", "project_name", "conversation", "confirm"] = "project"
    projects: list[Any] = field(default_factory=list)
    conversations: list[Any] = field(default_factory=list)
    project_tokens: dict[str, str] = field(default_factory=dict)
    conversation_tokens: dict[str, str] = field(default_factory=dict)
    project_id: str | None = None
    conversation_id: str | None = None


@dataclass
class _UnbindConfirmation:
    generation: int
    expires_at: datetime


class ImBindingWizard:
    """Guide unbound endpoints and handle exact controls for active bindings."""

    def __init__(
        self,
        store: Any,
        gateway: Any,
        transport: Any,
        state_root: Path,
        event_publisher: Callable[..., None] | None = None,
    ) -> None:
        self.store = store
        self.gateway = gateway
        self.transport = transport
        self.state_root = state_root
        self.event_publisher = event_publisher
        self._states: dict[str, _WizardState] = {}
        self._locks = KeyedAsyncLockPool()
        self._unbind_confirmations: dict[str, _UnbindConfirmation] = {}
        self._signing_key = secrets.token_bytes(32)

    async def handle(self, endpoint: ImEndpoint, text: str) -> dict[str, Any]:
        async with self._locks.hold(endpoint.key):
            state = self._states.get(endpoint.key)
            if state is None or state.expires_at <= datetime.now(UTC):
                return await self._begin(endpoint)
            normalized = text.strip()
            if self._is_cancel(normalized):
                self._states.pop(endpoint.key, None)
                await self._reply(endpoint, "已取消绑定。再次发送消息即可重新开始。")
                return {"wizard": "cancelled"}
            if state.step == "project":
                return await self._select_project(state, normalized)
            if state.step == "project_name":
                return await self._create_project(state, normalized)
            if state.step == "conversation":
                return await self._select_conversation(state, normalized)
            return await self._confirm(state, normalized)

    async def handle_active(
        self, endpoint: ImEndpoint, generation: int, text: str,
    ) -> dict[str, Any] | None:
        """Handle exact unbind controls for an already active endpoint.

        Returning ``None`` tells the caller that the text is ordinary conversation
        content. A confirmation is tied to the binding generation so a stale reply
        cannot remove a later rebind.
        """

        async with self._locks.hold(endpoint.key):
            normalized = self._normalize_control_text(text)
            pending = self._unbind_confirmations.get(endpoint.key)
            if pending is not None and pending.expires_at <= datetime.now(UTC):
                self._unbind_confirmations.pop(endpoint.key, None)
                pending = None

            if pending is not None:
                if normalized in _UNBIND_CANCEL_COMMANDS:
                    self._unbind_confirmations.pop(endpoint.key, None)
                    await self._reply(endpoint, "已取消解绑，当前绑定保持不变。")
                    return {"unbind": "cancelled"}
                if normalized in _UNBIND_CONFIRM_COMMANDS:
                    self._unbind_confirmations.pop(endpoint.key, None)
                    removed = await self.gateway.registry.unbind(
                        endpoint.key, pending.generation,
                    )
                    if removed:
                        await self._reply(
                            endpoint,
                            "已解除绑定。会话和历史消息不会删除；请重新发送任意消息以绑定其他会话。",
                        )
                        return {"unbind": "completed"}
                    await self._reply(
                        endpoint,
                        "绑定已发生变化，本次解绑未执行。请重新发送“解绑”开始新的解绑流程。",
                    )
                    return {"unbind": "stale"}
                await self._reply(
                    endpoint,
                    "请回复“确认解绑”或 /hydro confirm-unbind 继续，回复“取消”放弃。",
                )
                return {"unbind": "confirmation_required", "invalid_choice": True}

            if normalized not in _UNBIND_COMMANDS:
                return None
            self._unbind_confirmations[endpoint.key] = _UnbindConfirmation(
                generation=generation,
                expires_at=datetime.now(UTC) + _UNBIND_CONFIRM_TTL,
            )
            await self._reply(
                endpoint,
                "确认解除本聊天与当前会话的绑定吗？回复“确认解绑”或 /hydro confirm-unbind 继续，回复“取消”放弃。",
            )
            return {"unbind": "confirmation_required"}

    async def _begin(self, endpoint: ImEndpoint) -> dict[str, Any]:
        active_projects = self.store.projects("active")
        projects = active_projects[:_MAX_CHOICES]
        state = _WizardState(
            endpoint=endpoint,
            expires_at=datetime.now(UTC) + _TTL,
            projects=projects,
        )
        state.project_tokens = {
            self._issue_token(state, "project", project.id): project.id
            for project in projects
        }
        self._states[endpoint.key] = state
        lines = ["此飞书聊天尚未绑定 HydroAgent 会话。请选择一个活动项目："]
        lines.append("")
        lines.extend(
            self._choice_line(index, item.display_name)
            for index, item in enumerate(projects, 1)
        )
        lines.append("")
        lines.append("回复序号（如 1），或回复 NEW、新建或 n 新建 IM 专用项目；输入取消、cancel 或 c 退出。此流程 15 分钟后失效。")
        if len(active_projects) > _MAX_CHOICES:
            lines.append(f"当前仅显示前 {_MAX_CHOICES} 个活动项目。")
        await self._reply(endpoint, "\n".join(lines))
        return {"wizard": "project"}

    async def _select_project(self, state: _WizardState, text: str) -> dict[str, Any]:
        if text.casefold() in {"new", "n", "新建", "新建项目"}:
            state.step = "project_name"
            await self._reply(
                state.endpoint,
                "请输入新项目的目录名称（最多 80 个字符）。目录会创建在本机 HydroAgent 数据目录的 "
                "im-projects 下；不能输入路径。名称不能包含 \\/:*?\"<>| 等特殊字符，输入取消、cancel 或 c 可退出。",
            )
            return {"wizard": "project_name"}

        project_id = self._resolve_index(text, state.projects)
        if project_id is None:
            project_id = self._resolve_token(state, "project", text, state.project_tokens)
        project = next((item for item in state.projects if item.id == project_id), None)
        if project is None:
            await self._reply(state.endpoint, "项目序号无效或已过期，请回复列表中的序号、NEW 或“取消”。")
            return {"wizard": "project", "invalid_choice": True}
        state.project_id = project.id
        return await self._show_conversations(state)

    async def _create_project(self, state: _WizardState, text: str) -> dict[str, Any]:
        name = text.strip()
        reserved_names = {"con", "prn", "aux", "nul", "conin$", "conout$"}
        reserved_names.update(f"com{index}" for index in range(1, 10))
        reserved_names.update(f"lpt{index}" for index in range(1, 10))
        windows_name = name.rstrip(" .")
        device_name = windows_name.split(".", 1)[0].rstrip(" .").casefold()
        invalid_name = (
            not name
            or len(name) > 80
            or name in {".", ".."}
            or name != windows_name
            or any(character in '<>:"/\\|?*' or ord(character) < 32 or ord(character) == 127 for character in name)
            or device_name in reserved_names
        )
        if invalid_name:
            await self._reply(
                state.endpoint,
                "目录名称无效。请输入 1–80 个字符的单级目录名称，不要包含路径、盘符、Windows 保留名或特殊字符。",
            )
            return {"wizard": "project_name", "invalid_choice": True}

        try:
            state_root = self.state_root.expanduser().resolve()
            project_root = state_root / "im-projects"
            project_root.mkdir(parents=True, exist_ok=True)
            resolved_project_root = project_root.resolve(strict=True)
            if resolved_project_root.parent != state_root or resolved_project_root.name != "im-projects":
                await self._reply(
                    state.endpoint,
                    "IM 项目目录指向了数据目录之外的位置，出于安全原因无法创建。请检查本机 HydroAgent 数据目录。",
                )
                return {"wizard": "project_name", "invalid_choice": True}
            project_path = resolved_project_root / name
            project_path.mkdir(exist_ok=False)
        except FileExistsError:
            await self._reply(
                state.endpoint,
                "这个目录名称已存在，请换一个名称。输入取消、cancel 或 c 可退出。",
            )
            return {"wizard": "project_name", "invalid_choice": True}
        except OSError:
            await self._reply(
                state.endpoint,
                "无法在 IM 专用目录中创建项目，请稍后重试或检查本机目录权限。",
            )
            return {"wizard": "project_name", "creation_failed": True}

        project = self.store.open_project(str(project_path))
        self._publish_workspace_event("workspace.project.created", project_id=project.id)
        state.project_id = project.id
        state.projects = [project]
        return await self._show_conversations(state, created_project=True)

    async def _show_conversations(
        self, state: _WizardState, *, created_project: bool = False,
    ) -> dict[str, Any]:
        assert state.project_id is not None
        state.conversations = self.store.conversations(state.project_id)[:_MAX_CHOICES]
        state.step = "conversation"
        state.conversation_tokens = {
            self._issue_token(state, "conversation", conversation.id): conversation.id
            for conversation in state.conversations
        }
        project = self.store.project(state.project_id)
        lines = [f"项目：{self._label(project.display_name)}。请选择活动会话："]
        lines.append("")
        lines.extend(
            self._choice_line(index, item.title)
            for index, item in enumerate(state.conversations, 1)
        )
        lines.append("")
        lines.append("回复序号（如 1），或回复 NEW、新建或 n 新建会话；输入取消、cancel 或 c 退出。")
        if not state.conversations:
            lines.insert(0, "该项目还没有活动会话。")
        if created_project:
            lines.insert(0, "已在本机创建 IM 专用项目。")
        await self._reply(state.endpoint, "\n".join(lines))
        return {"wizard": "conversation", "project_id": state.project_id}

    async def _select_conversation(self, state: _WizardState, text: str) -> dict[str, Any]:
        assert state.project_id is not None
        if text.casefold() in {"new", "n", "新建", "新建会话"}:
            conversation = self.store.create_conversation(state.project_id)
            self._publish_workspace_event(
                "workspace.conversation.created",
                project_id=state.project_id,
                conversation_id=conversation.id,
            )
        else:
            conversation_id = self._resolve_index(text, state.conversations)
            if conversation_id is None:
                conversation_id = self._resolve_token(
                    state, "conversation", text, state.conversation_tokens,
                )
            conversation = next(
                (item for item in state.conversations if item.id == conversation_id), None,
            )
            if conversation is None:
                await self._reply(state.endpoint, "会话序号无效或已过期，请回复列表中的序号、NEW 或“取消”。")
                return {"wizard": "conversation", "invalid_choice": True}
        state.conversation_id = conversation.id
        state.step = "confirm"
        project = self.store.project(state.project_id)
        warning = (
            "绑定后，任何能与此飞书机器人互动的身份都可能在该 IM 聊天中浏览并参与所选会话；"
            "绑定会向该聊天发送一条明确标记的历史上下文摘要。"
        )
        await self._reply(
            state.endpoint,
            f"请确认绑定：{self._label(project.display_name)} / {self._label(conversation.title)}。\n"
            f"{warning}\n回复确认、OK 或 o 完成绑定，或输入取消、cancel 或 c。",
        )
        return {"wizard": "confirm", "conversation_id": conversation.id}

    async def _confirm(self, state: _WizardState, text: str) -> dict[str, Any]:
        if text.casefold() not in {"yes", "y", "confirm", "确认", "绑定", "ok", "o"}:
            await self._reply(
                state.endpoint,
                "请回复确认、OK 或 o 完成绑定，或输入取消、cancel 或 c。",
            )
            return {"wizard": "confirm", "invalid_choice": True}
        assert state.project_id is not None and state.conversation_id is not None
        try:
            project = self.store.project(state.project_id)
            conversation = self.store.conversation_summary(state.conversation_id)
            if (project.archived or project.removed or conversation.project_id != project.id
                    or getattr(conversation.lifecycle_state, "value", conversation.lifecycle_state) != "active"):
                raise ValueError("项目或会话已不可用，请重新开始绑定。")
            result = await self.gateway.bind_endpoint(state.endpoint, state.conversation_id)
        except (KeyError, ValueError) as exc:
            self._states.pop(state.endpoint.key, None)
            await self._reply(state.endpoint, f"绑定未完成：{str(exc)[:180]}。请重新发送消息开始。")
            return {"wizard": "failed"}
        self._states.pop(state.endpoint.key, None)
        if result.get("join_status") == "failed":
            text = "绑定已完成，但加入时上下文摘要未能投递。请在 HydroAgent 桌面端查看并重试。"
        else:
            text = "绑定已完成。此 IM 聊天与所选 HydroAgent 会话现在共享消息和 Agent 回复。"
        await self._reply(state.endpoint, text)
        return {"wizard": "bound", "conversation_id": state.conversation_id}

    async def _reply(self, endpoint: ImEndpoint, text: str) -> None:
        await self.transport.send(endpoint, {
            "kind": "binding.wizard.message",
            "payload": {"text": text},
        })

    def _publish_workspace_event(self, kind: str, *, project_id: str, conversation_id: str | None = None) -> None:
        if self.event_publisher is None:
            return
        self.event_publisher(
            kind,
            project_id=project_id,
            conversation_id=conversation_id,
            source="im",
        )

    def _issue_token(self, state: _WizardState, step: str, item_id: str) -> str:
        nonce = secrets.token_urlsafe(8)
        signed_payload = f"{state.endpoint.key}\n{state.expires_at.isoformat()}\n{step}\n{nonce}".encode()
        digest = hmac.new(self._signing_key, signed_payload, hashlib.sha256).digest()[:9]
        signature = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        return f"{nonce}.{signature}"

    def _resolve_token(
        self,
        state: _WizardState,
        step: str,
        value: str,
        choices: dict[str, str],
    ) -> str | None:
        item_id = choices.get(value.strip())
        if item_id is None or "." not in value:
            return None
        nonce, signature = value.strip().rsplit(".", 1)
        signed_payload = f"{state.endpoint.key}\n{state.expires_at.isoformat()}\n{step}\n{nonce}".encode()
        digest = hmac.new(self._signing_key, signed_payload, hashlib.sha256).digest()[:9]
        expected = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        return item_id if hmac.compare_digest(signature, expected) else None

    @staticmethod
    def _resolve_index(value: str, choices: list[Any]) -> str | None:
        if not value.isdecimal():
            return None
        index = int(value) - 1
        if 0 <= index < len(choices):
            return str(choices[index].id)
        return None

    @staticmethod
    def _is_cancel(text: str) -> bool:
        return text.casefold() in {"cancel", "c", "stop", "取消", "退出"}

    @staticmethod
    def _normalize_control_text(text: str) -> str:
        return " ".join(text.strip().casefold().split())

    @staticmethod
    def _label(value: Any) -> str:
        return " ".join(str(value or "").split())[:80] or "未命名"

    @classmethod
    def _choice_line(cls, index: int, value: Any) -> str:
        label = cls._label(value)
        # Feishu clips a two-digit ordered-list marker to its last digit. Keep
        # 1-9 as the blue ordered list and render later numbers as explicit text
        # under a bullet so the displayed number remains unambiguous.
        return f"- 【{index}】 {label}"
