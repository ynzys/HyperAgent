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

# File content has a different grammar from a shell command: configuration files write
# `KEY=value` or `key: value`, and models paste bare tokens into code. These patterns are
# deliberately precise so ordinary prose and paths stay readable.
_SENSITIVE_CONTENT_ASSIGNMENT = re.compile(
    r"(?i)\b([a-z0-9_-]*?(?:api[_-]?key|token|secret|password|passwd|credential|authorization|database[_-]?url|db[_-]?url|connection[_-]?string|cookie|sessionid))"
    r"(\s*[:=]\s*)([\"']?)((?:bearer|basic|digest)\s+)?([^\s\"',;]+)"
)
_KNOWN_TOKEN_SHAPES = re.compile(
    r"(?i)\b(?:sk-[a-z0-9_-]{8,}|gh[pousr]_[a-z0-9]{10,}|github_pat_[a-z0-9_]{10,}"
    r"|AKIA[0-9A-Z]{12,}|xox[baprs]-[a-z0-9-]{8,}|eyJ[a-zA-Z0-9_-]{8,}\.eyJ[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]+)"
)

# Bounded tool detail: file-class tools may carry their own file content so the
# Chat surface can draw a real card. The caps keep a single event small, and the
# truncation flag lets the UI say so honestly.
DETAIL_MAX_CHARS = 4000
DETAIL_MAX_LINES = 40
DETAIL_PREVIEW_LINES = 12

FILE_WRITE_TOOLS = {"write", "create", "write_file"}
FILE_EDIT_TOOLS = {"edit", "str_replace", "str_replace_editor", "apply_patch"}
FILE_READ_TOOLS = {"read_file", "read", "read_image"}
SHELL_TOOLS = {"execute", "bash", "pwsh", "shell", "terminal_send"}
SEARCH_TOOLS = {"grep", "glob", "ls", "fs_search"}


def _text_lines(value: Any) -> list[str]:
    """Split file content into lines without a trailing empty element."""

    if not isinstance(value, str) or not value:
        return []
    return value.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _bounded_lines(lines: list[str], *, limit: int) -> tuple[list[str], bool]:
    if len(lines) <= limit:
        return lines, False
    return lines[:limit], True


def _bounded_text(lines: list[str], *, char_budget: int) -> tuple[list[str], bool]:
    """Keep lines up to the character budget, clipping a single oversized line."""

    kept: list[str] = []
    used = 0
    for line in lines:
        remaining = char_budget - used
        if len(line) > remaining:
            if remaining > 0:
                kept.append(line[:remaining])
            return kept, True
        kept.append(line)
        used += len(line) + 1
    return kept, False


def redact_detail_lines(lines: list[str]) -> list[str]:
    """Mask credential forms in file content carried by a card.

    Tool arguments are redacted into ``input.summary`` before they are stored, so the
    file content a card shows must not re-introduce what that summary hides: reading
    or writing a ``.env`` would otherwise persist its secrets verbatim.

    The key must *end* with the sensitive word, not merely contain it, so ordinary code
    such as ``tokenCount = 3`` stays readable in a diff card.
    """

    return [
        _SENSITIVE_CONTENT_ASSIGNMENT.sub(
            r"\1\2\3\4[REDACTED]",
            _KNOWN_TOKEN_SHAPES.sub("[REDACTED]", line),
        )
        for line in lines
    ]


def file_tool_detail(tool_name: str, inputs: Any) -> dict[str, Any] | None:
    """Describe a file-class tool call from its arguments alone.

    Only the file content the model itself supplied (a write payload or an edit
    replacement) is carried; nothing is read from disk here.
    """

    if not isinstance(inputs, dict):
        return None
    path = safe_tool_arg_value(inputs.get("file_path") or inputs.get("path"), truncate=False)
    if not path:
        return None
    command = inputs.get("command") if tool_name == "str_replace_editor" else None
    if tool_name in FILE_WRITE_TOOLS or command == "create":
        content = inputs.get("content") if "content" in inputs else inputs.get("file_text")
        if not isinstance(content, str):
            return None
        lines = _text_lines(content)
        added, truncated = _bounded_text(redact_detail_lines(lines), char_budget=DETAIL_MAX_CHARS)
        added, line_truncated = _bounded_lines(added, limit=DETAIL_MAX_LINES)
        return {
            "kind": "write",
            "path": path,
            "added": added,
            "added_lines": len(lines),
            "truncated": truncated or line_truncated,
        }
    if tool_name in FILE_EDIT_TOOLS:
        removed_source = inputs.get("old_string") if "old_string" in inputs else inputs.get("old_str")
        added_source = inputs.get("new_string") if "new_string" in inputs else inputs.get("new_str")
        if not isinstance(removed_source, str) or not isinstance(added_source, str):
            return None
        removed, removed_truncated = _bounded_text(redact_detail_lines(_text_lines(removed_source)), char_budget=DETAIL_MAX_CHARS // 2)
        added, added_truncated = _bounded_text(redact_detail_lines(_text_lines(added_source)), char_budget=DETAIL_MAX_CHARS // 2)
        removed, removed_line_truncated = _bounded_lines(removed, limit=DETAIL_MAX_LINES // 2)
        added, added_line_truncated = _bounded_lines(added, limit=DETAIL_MAX_LINES // 2)
        return {
            "kind": "edit",
            "path": path,
            "removed": removed,
            "added": added,
            "truncated": removed_truncated or added_truncated or removed_line_truncated or added_line_truncated,
        }
    if tool_name in FILE_READ_TOOLS:
        return {"kind": "read", "path": path}
    return None


def _output_text(output: Any) -> str | None:
    """Read result text from the shapes LangChain callbacks actually deliver."""

    if isinstance(output, str):
        return output
    if isinstance(output, dict):
        content = output.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                block.get("text")
                for block in content
                if isinstance(block, dict) and isinstance(block.get("text"), str)
            ]
            return "".join(parts) if parts else None
        return None
    content = getattr(output, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            block.get("text")
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        ]
        return "".join(parts) if parts else None
    return None


def _output_text_parts(output: Any):
    if isinstance(output, str):
        yield output
        return
    if isinstance(output, dict):
        content = output.get("content")
    else:
        content = getattr(output, "content", None)
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                yield block["text"]


def _output_line_count(output: Any) -> int | None:
    """Count textual result lines without copying or serializing the result."""

    found = False
    has_content = False
    line_breaks = 0
    for part in _output_text_parts(output):
        found = True
        has_content = has_content or bool(part)
        line_breaks += part.count("\n")
    if not found:
        return None
    return line_breaks + 1 if has_content else 0


def _bounded_output_preview(output: Any) -> tuple[list[str], bool]:
    content = _output_text(output)
    if content is None:
        return [], False
    lines = redact_detail_lines(_text_lines(content))
    lines, line_truncated = _bounded_lines(lines, limit=DETAIL_PREVIEW_LINES)
    preview, char_truncated = _bounded_text(lines, char_budget=DETAIL_MAX_CHARS)
    return preview, line_truncated or char_truncated


def _safe_tool_input_details(inputs: Any) -> tuple[list[dict[str, str]], bool]:
    if not isinstance(inputs, dict):
        return [], False
    details = tool_action_details({"args": inputs})
    safe_details: list[dict[str, str]] = []
    remaining_chars = DETAIL_MAX_CHARS
    truncated = any(
        isinstance(inputs.get(key), str) and len(inputs[key]) > 120
        for key in _SAFE_TOOL_ARG_LABELS
    )
    for item in details:
        if remaining_chars <= 0:
            truncated = True
            break
        value = item["value"]
        if len(value) > remaining_chars:
            value = f"{value[:max(0, remaining_chars - 1)]}…"
            truncated = True
        safe_details.append({"label": item["label"], "value": value})
        remaining_chars -= len(value)
    return safe_details, truncated


def file_tool_read_result(detail: dict[str, Any] | None, output: Any) -> dict[str, Any] | None:
    """Attach the file content a read returned, bounded and truncated visibly."""

    if not isinstance(detail, dict) or detail.get("kind") != "read":
        return detail
    content = _output_text(output)
    if content is None:
        return detail
    lines = _text_lines(content)
    preview, char_truncated = _bounded_text(redact_detail_lines(lines), char_budget=DETAIL_MAX_CHARS)
    preview, line_truncated = _bounded_lines(preview, limit=DETAIL_PREVIEW_LINES)
    return {
        **detail,
        "preview": preview,
        "lines": len(lines),
        "truncated": char_truncated or line_truncated,
    }


def shell_tool_detail(tool_name: str, output: Any, inputs: Any = None) -> dict[str, Any] | None:
    """Carry bounded, redacted shell output with safe command metadata."""

    if tool_name not in SHELL_TOOLS:
        return None
    output_lines = _output_line_count(output)
    preview, output_truncated = _bounded_output_preview(output)
    input_details, input_truncated = _safe_tool_input_details(inputs)
    exit_code = None
    for text in _output_text_parts(output):
        match = re.search(r"(?im)^\s*(?:exit code|exit status|exitcode)\s*[:=]\s*(-?\d+)\s*$", text)
        if match:
            exit_code = int(match.group(1))
            break
    return {
        "kind": "shell",
        "output_lines": output_lines,
        "exit_code": exit_code,
        "preview": preview,
        "truncated": input_truncated or output_truncated,
        "output_hidden": not any(line.strip() for line in preview) and output_lines != 0,
        "input": input_details,
    }


def search_tool_detail(tool_name: str, inputs: Any, output: Any) -> dict[str, Any] | None:
    """Carry bounded, redacted search output with safe search metadata."""

    if tool_name not in SEARCH_TOOLS:
        return None
    pattern = safe_tool_arg_value(
        inputs.get("pattern") if isinstance(inputs, dict) else None,
        truncate=True,
    )
    matches = _output_line_count(output)
    preview, output_truncated = _bounded_output_preview(output)
    input_details, input_truncated = _safe_tool_input_details(inputs)
    return {
        "kind": "search",
        "pattern": pattern,
        "matches": matches,
        "preview": preview,
        "truncated": input_truncated or output_truncated,
        "output_hidden": not any(line.strip() for line in preview) and matches != 0,
        "input": input_details,
    }


def tool_result_detail(tool_name: str, inputs: Any, output: Any) -> dict[str, Any] | None:
    """Return bounded, redacted previews for results without specialized file cards."""

    if tool_name in SHELL_TOOLS:
        return shell_tool_detail(tool_name, output, inputs)
    if tool_name in SEARCH_TOOLS:
        return search_tool_detail(tool_name, inputs, output)
    output_lines = _output_line_count(output)
    preview, output_truncated = _bounded_output_preview(output)
    input_details, input_truncated = _safe_tool_input_details(inputs)
    if output is None and not input_details:
        return None
    return {
        "kind": "result",
        "preview": preview,
        "output_lines": output_lines,
        "truncated": input_truncated or output_truncated,
        "output_hidden": not any(line.strip() for line in preview) and output_lines != 0,
        "input": input_details,
    }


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
    if args.get("scope") in ("global", "project"):
        details.append({"label": "scope", "value": args["scope"]})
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
    detail: dict[str, Any] | None = None,
    ui_action: dict[str, Any] | None = None,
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
    if detail is not None:
        payload["detail"] = detail
    if ui_action is not None:
        payload["ui_action"] = ui_action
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
