"""Desktop UI actions that the model can request through built-in tools."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, model_validator

from .models import PermissionDecision, PermissionPolicy
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle


DESKTOP_UI_CAPABILITY = "builtin:desktop-ui"


class ManageTerminalInput(BaseModel):
    action: Literal["open", "close", "switch", "run"] = Field(
        description="Open a terminal, close one, switch the preview to one, or run a command.",
    )
    terminal_index: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Stable terminal number displayed on its tab. Optional for close or run, where omission means the current terminal. "
            "Required for switch."
        ),
    )
    command: str | None = Field(
        default=None,
        description="Shell command to enter and execute in the selected terminal. Required for run.",
    )

    @model_validator(mode="after")
    def validate_action_arguments(self):
        if self.action == "switch" and self.terminal_index is None:
            raise ValueError("terminal_index is required when switching terminals")
        if self.action == "run" and not (self.command or "").strip():
            raise ValueError("command is required when running a terminal command")
        if self.action != "run" and self.command is not None:
            raise ValueError("command is only accepted when action is run")
        return self


class ManageTerminalNavigationInput(BaseModel):
    action: Literal["open", "close", "switch"] = Field(
        description="Open a terminal, close one, or switch the preview to one.",
    )
    terminal_index: int | None = Field(
        default=None,
        ge=1,
        description="Stable terminal number shown on its tab. Required for switch.",
    )

    @model_validator(mode="after")
    def require_switch_target(self):
        if self.action == "switch" and self.terminal_index is None:
            raise ValueError("terminal_index is required when switching terminals")
        return self


def create_desktop_ui_bundle(
    *,
    web_runtime: bool = False,
    permission_policy: PermissionPolicy | None = None,
    allow_terminal_commands: bool | None = None,
    request_terminal_command: Callable[[str, int | None], str] | None = None,
    **_kwargs,
) -> ToolBundle:
    if web_runtime:
        return ToolBundle()

    policy_allows_terminal_commands = (
        allow_terminal_commands
        if allow_terminal_commands is not None
        else permission_policy is None or permission_policy.execute is not PermissionDecision.DENY
    )
    command_execution_allowed = policy_allows_terminal_commands and request_terminal_command is not None

    def manage_terminal(
        action: Literal["open", "close", "switch", "run"],
        terminal_index: int | None = None,
        command: str | None = None,
    ) -> str:
        """Open, close, switch, or run a command in a desktop terminal tab."""

        if action == "switch" and terminal_index is None:
            raise ValueError("terminal_index is required when switching terminals")
        if terminal_index is not None and terminal_index < 1:
            raise ValueError("terminal_index must be greater than zero")
        if action == "run":
            if not command_execution_allowed:
                raise PermissionError("Terminal command execution is denied by the current project permission policy")
            if not (command or "").strip():
                raise ValueError("command is required when running a terminal command")
            if request_terminal_command is None:
                raise RuntimeError("Desktop terminal command delivery is unavailable")
            return request_terminal_command(command, terminal_index)
        elif command is not None:
            raise ValueError("command is only accepted when action is run")
        return f"Terminal {action} request sent to the desktop preview."

    tool = StructuredTool.from_function(
        func=manage_terminal,
        name="manage_terminal",
        args_schema=ManageTerminalInput if command_execution_allowed else ManageTerminalNavigationInput,
        description=(
            "Manage terminal tabs in the HyperAgent desktop preview area. Use action=open to create a terminal, "
            "action=close to close the current terminal or the one-based terminal_index, and action=switch with a "
            "terminal_index to select a terminal. Use the stable number shown in each terminal tab."
            + (
                " Use action=run with command to enter and execute a command."
                if command_execution_allowed
                else " Command execution is unavailable under the current project permission policy."
            )
        ),
    )
    return ToolBundle.from_tools(
        (tool,),
        source=BUILTIN_TOOL_SOURCE,
        requires_approval=False,
        base_chat_tool_names=("manage_terminal",),
        capability_ref=DESKTOP_UI_CAPABILITY,
        system_prompt_instructions=(
            "Use manage_terminal only when the user explicitly asks to manage a terminal tab or run a terminal command. "
            "Never use it to open or close project files, canvas tabs, or other preview content. "
            "Use open_canvas, close_canvas, or close_all_canvases for canvas tabs. "
            "For switching, pass the stable terminal number shown on the tab. For closing without a specified number, use the current terminal."
            + (
                " Use action=run only for commands the user requested. For running without a specified number, use the current terminal. "
                "The tool succeeds only after the desktop confirms the command was written to the PTY."
                if command_execution_allowed
                else " Shell command execution is unavailable under the current permission policy."
            ),
        ),
    )
