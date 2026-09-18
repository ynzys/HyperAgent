"""Tool detail payloads: bounded, structural, and silent about shell output."""

from __future__ import annotations

from app.run_event_payloads import (
    DETAIL_MAX_CHARS,
    DETAIL_MAX_LINES,
    file_tool_detail,
    file_tool_read_result,
    search_tool_detail,
    shell_tool_detail,
    tool_event_payload,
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


def test_shell_detail_never_carries_output_text():
    secret_output = "API_KEY=super-secret\nline two\n\nexit code: 0"

    detail = shell_tool_detail("execute", secret_output)

    assert detail == {"kind": "shell", "output_lines": 4, "exit_code": 0}
    assert "super-secret" not in str(detail)


def test_shell_detail_extracts_exit_status_variants():
    assert shell_tool_detail("bash", "done\nexit status: 2") == {"kind": "shell", "output_lines": 2, "exit_code": 2}
    assert shell_tool_detail("pwsh", "plain output") == {"kind": "shell", "output_lines": 1, "exit_code": None}
    assert shell_tool_detail("write", "not a shell tool") is None


def test_search_detail_is_structural():
    detail = search_tool_detail("grep", {"pattern": "needle"}, "a.md:1: needle\nb.md:9: needle")

    assert detail == {"kind": "search", "pattern": "needle", "matches": 2}
    assert search_tool_detail("read_file", {}, "text") is None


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
