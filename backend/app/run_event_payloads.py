from __future__ import annotations

import re
from typing import Any, Mapping

RUN_EVENT_PAYLOAD_VERSION = "run_event.v1"
DEFAULT_TOOL_SOURCE = "deepagents.native"

_SAFE_TOOL_ARG_LABELS = {
    "file_path": "path",
    "path": "path",
    "pattern": "pattern",
    "glob": "glob",
    "offset": "offset",
    "limit": "limit",
    "command": "command",
}

_SENSITIVE_SHELL_ASSIGNMENT = re.compile(
    r"(?i)\b((?=[a-z_0-9]*(?:api[_-]?key|token|secret|password|passwd|credential))[a-z_][a-z0-9_]*)=([^\s;&|]+)"
)
_SENSITIVE_SHELL_OPTION = re.compile(
    r"(?i)(--?(?:api[-_]?key|token|secret|password|passwd|credential)\s+)([^\s;&|]+)"
)
_SENSITIVE_BEARER_TOKEN = re.compile(r"(?i)(authorization\s*:\s*bearer\s+)([^\s'\";&|]+)")
_SENSITIVE_HEADER_NAME = r"[a-z0-9_-]*(?:api[_-]?key|token|secret|password|passwd|credential)[a-z0-9_-]*"
_SENSITIVE_SHELL_HEADER = re.compile(
    rf"""(?ix)
    (
        (?:--header|-H)(?:\s+|=)[\"']?
        (?:{_SENSITIVE_HEADER_NAME}|authorization)\s*:\s*
        (?:(?:basic|bearer)\s+)?
    )
    ([^'\"\s;&|]+)
    """
)
_SENSITIVE_POWERSHELL_HEADER = re.compile(
    rf"""(?ix)
    (
        [\"']?(?:{_SENSITIVE_HEADER_NAME}|authorization)[\"']?\s*=\s*
        [\"']?(?:(?:basic|bearer)\s+)?
    )
    ([^'\"\s;}}&]+)
    """
)
_MCP_TOOL_NAME = re.compile(r"^mcp__(?:global|project)__")


def redact_shell_command(value: str) -> str:
    """Keep commands auditable without persisting common credential forms."""

    redacted = _SENSITIVE_SHELL_ASSIGNMENT.sub(r"\1=[REDACTED]", value)
    redacted = _SENSITIVE_SHELL_OPTION.sub(r"\1[REDACTED]", redacted)
    redacted = _SENSITIVE_SHELL_HEADER.sub(r"\1[REDACTED]", redacted)
    redacted = _SENSITIVE_POWERSHELL_HEADER.sub(r"\1[REDACTED]", redacted)
    return _SENSITIVE_BEARER_TOKEN.sub(r"\1[REDACTED]", redacted)


def safe_tool_arg_value(value: Any, *, redact_shell: bool = False, truncate: bool = True) -> str | None:
    if isinstance(value, str):
        text = value.strip()
    elif isinstance(value, (int, float, bool)):
        text = str(value)
    else:
        return None
    if not text:
        return None
    if redact_shell:
        text = redact_shell_command(text)
    if not truncate or len(text) <= 120:
        return text
    return f"{text[:117]}..."


def tool_action_details(action: Any, *, truncate: bool = True) -> list[dict[str, str]]:
    args = action.get("args") if isinstance(action, dict) else None
    if not isinstance(args, dict):
        return []
    details: list[dict[str, str]] = []
    seen_labels: set[str] = set()
    for key, label in _SAFE_TOOL_ARG_LABELS.items():
        if key not in args:
            continue
        value = safe_tool_arg_value(args[key], redact_shell=key == "command", truncate=truncate)
        if value is None:
            continue
        disambiguated_label = label
        if disambiguated_label in seen_labels:
            disambiguated_label = key
        seen_labels.add(disambiguated_label)
        details.append({"label": disambiguated_label, "value": value})
    return details


def tool_input_summary(inputs: Any) -> str | None:
    details = tool_action_details({"args": inputs})
    if not details:
        return None
    return " ".join(f"{item['label']}={item['value']}" for item in details)


def tool_identity(tool_name: str, *, source: str = DEFAULT_TOOL_SOURCE) -> dict[str, str]:
    resolved_name = tool_name or "unknown_tool"
    resolved_source = "mcp" if source == DEFAULT_TOOL_SOURCE and _MCP_TOOL_NAME.match(resolved_name) else source
    return {"name": resolved_name, "source": resolved_source}


def approval_tool_call_id(approval_id: str, index: int) -> str:
    return f"{approval_id}:{index}"


def tool_action_summaries(
    actions: list[Any],
    *,
    approval_id: str | None = None,
    source: str = DEFAULT_TOOL_SOURCE,
    tool_sources: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Return the stable public tool summary used by approval Run events."""

    summaries: list[dict[str, Any]] = []
    for index, action in enumerate(actions, start=1):
        name = action.get("name") if isinstance(action, dict) else None
        tool_name = name if isinstance(name, str) and name else "unknown_tool"
        mapped_source = tool_sources.get(tool_name) if tool_sources is not None else None
        resolved_source = mapped_source if isinstance(mapped_source, str) and mapped_source else source
        details = tool_action_details(action)
        summary_parts = [tool_name, *(f"{item['label']}={item['value']}" for item in details)]
        summary = " ".join(summary_parts)
        item: dict[str, Any] = {
            "index": index,
            "name": tool_name,
            "summary": summary,
            "details": details,
            "tool": tool_identity(tool_name, source=resolved_source),
            "input": {"summary": summary},
        }
        if approval_id:
            item["tool_call_id"] = approval_tool_call_id(approval_id, index)
        summaries.append(item)
    return summaries


def approval_tool_review_summaries(actions: list[Any]) -> list[dict[str, Any]]:
    """Keep complete, redacted tool inputs for the approval card only."""

    return [
        {
            "index": index,
            "details": tool_action_details(action, truncate=False),
        }
        for index, action in enumerate(actions, start=1)
    ]


def tool_event_payload(
    *,
    run_id: str | None,
    tool_call_id: str,
    parent_tool_call_id: str | None = None,
    tool_name: str,
    index: int | None,
    input_summary: str | None = None,
    output_summary: str | None = None,
    error: dict[str, str] | None = None,
    duration_ms: float | None = None,
    source: str = DEFAULT_TOOL_SOURCE,
    agent_name: str | None = None,
    agent_role: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": RUN_EVENT_PAYLOAD_VERSION,
        "run_id": run_id,
        "tool_call_id": tool_call_id,
        "tool": tool_identity(tool_name, source=source),
        "call": {"id": tool_call_id, "index": index},
    }
    if parent_tool_call_id:
        payload["parent_tool_call_id"] = parent_tool_call_id
    if agent_name:
        payload["agent_name"] = agent_name
    if agent_role:
        payload["agent_role"] = agent_role
    if input_summary is not None:
        payload["input"] = {"summary": input_summary}
    if output_summary is not None:
        payload["output"] = {"summary": output_summary}
    if error is not None:
        payload["error"] = error
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    return payload


def approval_event_payload(
    approval: Any,
    actions: list[Any] | None = None,
    *,
    tool_sources: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    source_actions = actions
    if source_actions is None:
        payload_tools = approval.action_payload.get("tools") if isinstance(approval.action_payload, dict) else None
        source_actions = payload_tools if isinstance(payload_tools, list) else []
    tools = tool_action_summaries(source_actions, approval_id=approval.id, tool_sources=tool_sources)
    payload: dict[str, Any] = {
        "version": RUN_EVENT_PAYLOAD_VERSION,
        "run_id": approval.run_id,
        "approval_id": approval.id,
        "action_kind": approval.action_kind,
        "status": approval.status.value,
        "decision": approval.decision,
        "approval": approval.model_dump(mode="json"),
        "tools": tools,
    }
    if len(tools) == 1:
        first_tool = tools[0]
        payload["tool_call_id"] = first_tool.get("tool_call_id")
        payload["tool"] = first_tool.get("tool")
        payload["input"] = first_tool.get("input")
    return payload
