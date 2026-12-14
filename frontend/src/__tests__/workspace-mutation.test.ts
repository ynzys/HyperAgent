import { describe, expect, it } from "vitest";
import type { RunEvent } from "../api";
import { toolMayChangeWorkspace } from "../workspace-mutation";

function completed(name: string, detail?: unknown, source?: string): RunEvent {
  return { kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name, source }, detail } };
}

describe("workspace mutation detection", () => {
  it("counts the tools that can create, rewrite, or remove files", () => {
    expect(toolMayChangeWorkspace(completed("write_file", { kind: "write", path: "a.md" }))).toBe(true);
    expect(toolMayChangeWorkspace(completed("edit_file", { kind: "edit", path: "a.md" }))).toBe(true);
    expect(toolMayChangeWorkspace(completed("execute", { kind: "shell", exit_code: 0, output_lines: 2 }))).toBe(true);
  });

  it("ignores tools that only read", () => {
    expect(toolMayChangeWorkspace(completed("read_file", { kind: "read", path: "a.md" }))).toBe(false);
    expect(toolMayChangeWorkspace(completed("ls", { kind: "search", pattern: null, matches: 1 }))).toBe(false);
    expect(toolMayChangeWorkspace(completed("grep", { kind: "search", pattern: "x", matches: 2 }))).toBe(false);
  });

  it("does not refresh project resources for a terminal interface action", () => {
    const event: RunEvent = {
      kind: "tool.completed",
      sequence: 2,
      payload: { tool_call_id: "c2", tool: { name: "manage_terminal", source: "builtin" }, ui_action: { target: "terminal", action: "close" } },
    };
    expect(toolMayChangeWorkspace(event)).toBe(false);
  });

  it("assumes an unclassified tool may have written", () => {
    expect(toolMayChangeWorkspace(completed("publish_site"))).toBe(true);
    expect(toolMayChangeWorkspace(completed("task", "not-an-object"))).toBe(true);
  });

  it("only reacts to finished calls", () => {
    expect(toolMayChangeWorkspace({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1" } })).toBe(false);
    expect(toolMayChangeWorkspace({ kind: "assistant_delta", sequence: 2, payload: { text: "hi" } })).toBe(false);
  });
});
