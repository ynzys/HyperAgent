"""Tool detail payloads: bounded, structural, and redacted."""

from __future__ import annotations

import pytest

from app.run_event_payloads import (
    DETAIL_MAX_CHARS,
    DETAIL_MAX_LINES,
    file_tool_detail,
    file_tool_read_result,
    redact_detail_lines,
    search_tool_detail,
    shell_tool_detail,
    tool_result_detail,
    tool_event_payload,
    tool_input_summary,
)


def test_write_tool_detail_carries_the_written_lines_only():
    detail = file_tool_detail("write", {"file_path": "/notes.md", "content": "one\ntwo\nthree"})

    assert detail == {
        "kind": "write",
        "path": "/notes.md",
        "added": ["one", "two", "three"],
        "added_lines": 3,
        "truncated": False,
    }


def test_edit_tool_detail_splits_removed_and_added_lines():
    detail = file_tool_detail("edit", {"file_path": "app.tsx", "old_string": "const a = 1;", "new_string": "const a = 2;\nconst b = 3;"})

    assert detail == {
        "kind": "edit",
        "path": "app.tsx",
        "removed": ["const a = 1;"],
        "added": ["const a = 2;", "const b = 3;"],
        "truncated": False,
    }


def test_editor_create_and_str_replace_shapes():
    created = file_tool_detail("str_replace_editor", {"command": "create", "path": "a.py", "file_text": "print(1)"})
    assert created == {"kind": "write", "path": "a.py", "added": ["print(1)"], "added_lines": 1, "truncated": False}

    replaced = file_tool_detail("str_replace_editor", {"command": "str_replace", "path": "a.py", "old_str": "x", "new_str": "y"})
    assert replaced == {"kind": "edit", "path": "a.py", "removed": ["x"], "added": ["y"], "truncated": False}

    # An unsupported editor command keeps the tool generic.
    assert file_tool_detail("str_replace_editor", {"command": "view", "path": "a.py"}) is None


def test_write_detail_is_bounded_and_flags_truncation():
    content = "\n".join(f"line {index}" for index in range(DETAIL_MAX_LINES * 3))

    detail = file_tool_detail("write", {"file_path": "big.txt", "content": content})

    assert detail is not None
    assert len(detail["added"]) == DETAIL_MAX_LINES
    assert detail["added_lines"] == DETAIL_MAX_LINES * 3
    assert detail["truncated"] is True


def test_write_detail_respects_the_character_budget():
    content = "\n".join("x" * 500 for _ in range(DETAIL_MAX_LINES))

    detail = file_tool_detail("write", {"file_path": "wide.txt", "content": content})

    assert detail is not None
    assert sum(len(line) for line in detail["added"]) <= DETAIL_MAX_CHARS
    assert detail["truncated"] is True


def test_read_detail_gains_a_bounded_preview_from_the_result():
    base = file_tool_detail("read_file", {"file_path": "/README.md"})
    assert base == {"kind": "read", "path": "/README.md"}

    content = "\n".join(f"line {index}" for index in range(DETAIL_MAX_LINES * 2))
    detail = file_tool_read_result(base, content)

    assert detail is not None
    assert len(detail["preview"]) <= 12
    assert detail["lines"] == DETAIL_MAX_LINES * 2
    assert detail["truncated"] is True
    assert detail["path"] == "/README.md"


def test_read_detail_accepts_a_message_like_result():
    class Message:
        content = "alpha\nbeta"

    detail = file_tool_read_result({"kind": "read", "path": "x.md"}, Message())

    assert detail is not None
    assert detail["preview"] == ["alpha", "beta"]
    assert detail["truncated"] is False


def test_shell_detail_never_persists_raw_output():
    secret_output = "API_KEY=super-secret\nline two\n\nexit code: 0"

    detail = shell_tool_detail("execute", secret_output)

    assert detail == {
        "kind": "shell",
        "output_lines": 4,
        "exit_code": 0,
        "preview": ["API_KEY=[REDACTED]", "line two", "", "exit code: 0"],
        "truncated": False,
        "output_hidden": False,
        "input": [],
    }
    assert "super-secret" not in str(detail)


def test_shell_detail_extracts_exit_status_variants():
    assert shell_tool_detail("bash", "done\nexit status: 2") == {
        "kind": "shell",
        "output_lines": 2,
        "exit_code": 2,
        "preview": ["done", "exit status: 2"],
        "truncated": False,
        "output_hidden": False,
        "input": [],
    }
    assert shell_tool_detail("pwsh", "plain output") == {
        "kind": "shell",
        "output_lines": 1,
        "exit_code": None,
        "preview": ["plain output"],
        "truncated": False,
        "output_hidden": False,
        "input": [],
    }
    assert shell_tool_detail("write", "not a shell tool") is None


def test_search_detail_is_structural():
    detail = search_tool_detail("grep", {"pattern": "needle"}, "a.md:1: needle\nb.md:9: needle")

    assert detail == {
        "kind": "search",
        "pattern": "needle",
        "matches": 2,
        "preview": ["a.md:1: needle", "b.md:9: needle"],
        "truncated": False,
        "output_hidden": False,
        "input": [{"label": "pattern", "value": "needle"}],
    }
    assert search_tool_detail("read_file", {}, "text") is None


def test_generic_tool_detail_keeps_safe_inputs_and_bounded_result_preview():
    detail = tool_result_detail(
        "web.open",
        {"url": "https://example.test", "limit": 3},
        {"title": "Example", "content": "first line\nsecond line"},
    )

    assert detail == {
        "kind": "result",
        "preview": ["first line", "second line"],
        "output_lines": 2,
        "truncated": False,
        "output_hidden": False,
        "input": [{"label": "limit", "value": "3"}],
    }


def test_generic_tool_detail_extracts_text_blocks_from_mcp_results():
    detail = tool_result_detail(
        "mcp__global__docs__search",
        {},
        {"content": [{"type": "text", "text": "first result\n"}, {"type": "text", "text": "second result"}]},
    )

    assert detail is not None
    assert detail["preview"] == ["first result", "second result"]
    assert detail["output_lines"] == 2
    assert detail["output_hidden"] is False


def test_tool_result_detail_redacts_credentials_and_bounds_large_outputs():
    secret = "postgres://app:correct-horse-battery-staple@db.internal/prod"
    output = f"DATABASE_URL={secret}\n" + "x" * (DETAIL_MAX_CHARS + 100)

    detail = tool_result_detail("execute", {"pattern": "**/*"}, output)

    assert detail is not None
    assert detail["preview"][0] == "DATABASE_URL=[REDACTED]"
    assert sum(len(line) for line in detail["preview"]) <= DETAIL_MAX_CHARS
    assert detail["output_hidden"] is False
    assert detail["truncated"] is True
    assert detail["output_lines"] == 2
    assert secret not in str(detail)


@pytest.mark.parametrize("tool_name", ["execute", "grep", "mcp__global__docs__search", "custom_tool"])
def test_tool_result_previews_redact_common_session_credentials(tool_name: str):
    secret = "sessionid=unrecognized-private-value"
    output = {"content": f"Set-Cookie: {secret}", "metadata": {"private": secret}}

    detail = tool_result_detail(tool_name, {"limit": 1}, output)

    assert detail is not None
    assert detail["output_hidden"] is False
    assert "[REDACTED]" in "\n".join(detail["preview"])
    assert secret not in str(detail)


def test_tool_result_preview_is_bounded_by_line_and_character_limits():
    output = "\n".join(["x" * (DETAIL_MAX_CHARS + 100), *[f"line {index}" for index in range(DETAIL_MAX_LINES)]])

    detail = tool_result_detail("custom_tool", {}, output)

    assert detail is not None
    assert len(detail["preview"]) <= 12
    assert sum(len(line) for line in detail["preview"]) <= DETAIL_MAX_CHARS
    assert detail["truncated"] is True


def test_file_detail_masks_credentials_that_the_argument_summary_hides():
    """A card must not re-introduce what ``input.summary`` redacts."""

    inputs = {"path": ".env", "content": "OPENAI_API_KEY=sk-live-2f9a8b7c6d5e4f3a\nDB_PASSWORD=hunter2\n"}
    detail = file_tool_detail("write_file", inputs)

    assert "sk-live-2f9a8b7c6d5e4f3a" not in str(detail)
    assert "hunter2" not in str(detail)
    assert detail["added"][:2] == ["OPENAI_API_KEY=[REDACTED]", "DB_PASSWORD=[REDACTED]"]
    # The argument summary already hid these; the card now hides them too.
    assert "sk-live-2f9a8b7c6d5e4f3a" not in str(tool_input_summary(inputs))

    read_detail = file_tool_read_result(file_tool_detail("read_file", {"path": ".env"}), inputs["content"])
    assert "sk-live-2f9a8b7c6d5e4f3a" not in str(read_detail)

    edit_detail = file_tool_detail("str_replace", {"path": "a.yaml", "old_string": "token: old", "new_string": "token: ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"})
    assert "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345" not in str(edit_detail)


@pytest.mark.parametrize("line", [
    "const tokenCount = 3;",
    "def tokenize(text):",
    "- 环境变量: PATH",
    "path = /notes/file-1.md",
    "| 字段 | 说明 |",
    "timeout: 30",
    "# 每日模板",
])
def test_file_detail_keeps_ordinary_lines_readable(line: str):
    """Redaction must not turn normal code or prose into noise in a diff card."""

    assert redact_detail_lines([line]) == [line]


@pytest.mark.parametrize("line,secret", [
    ("OPENAI_API_KEY=sk-live-2f9a8b7c6d5e4f3a", "sk-live-2f9a8b7c6d5e4f3a"),
    ("token: ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345", "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"),
    ('api_key: "abc123def456"', "abc123def456"),
    ("DB_PASSWORD = hunter2", "hunter2"),
    ("password: plainword", "plainword"),
    ("client_secret = s3cr3t", "s3cr3t"),
    # The auth scheme must be consumed, not treated as the value: otherwise the token
    # behind it survives no matter which rule runs first.
    ("Authorization: Bearer sometokenvalue", "sometokenvalue"),
    ("authorization=Bearer anothertoken", "anothertoken"),
    ("curl -H 'Authorization: Bearer headertoken'", "headertoken"),
])
def test_redact_detail_lines_removes_the_secret_itself(line: str, secret: str):
    assert secret not in redact_detail_lines([line])[0]


def test_tool_event_payload_includes_detail_only_when_present():
    without = tool_event_payload(run_id="run", tool_call_id="c1", tool_name="ls", index=1)
    assert "detail" not in without

    with_detail = tool_event_payload(
        run_id="run",
        tool_call_id="c1",
        tool_name="write",
        index=1,
        detail={"kind": "write", "path": "a.md"},
    )
    assert with_detail["detail"] == {"kind": "write", "path": "a.md"}
