from app.models import PermissionPolicy
from app.runtime import _delegated_agent_prompt, _direct_agent_prompt, _system_prompt_for_run


def test_project_prompts_consolidate_related_edits_without_changing_read_rules():
    for prompt in (
        _system_prompt_for_run(PermissionPolicy()),
        _direct_agent_prompt("Follow project rules."),
        _delegated_agent_prompt("Review files.", scripts_available=False, project_access=True),
    ):
        assert prompt.count("complete related changes to the same section in a single coherent edit") == 1
        assert "file_path, old_string, and new_string" in prompt
        assert "Understand the relevant context before editing" in prompt
        assert "Preserve correctness and unrelated content" in prompt
        assert "earlier read in this run counts" not in prompt
        assert "instead of re-reading" not in prompt


def test_non_project_prompts_do_not_instruct_file_edits():
    assert "edit_file" not in _system_prompt_for_run(None)
    assert "edit_file" not in _delegated_agent_prompt("Summarize.", scripts_available=False)
