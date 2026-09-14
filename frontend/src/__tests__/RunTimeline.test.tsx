import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Run } from "../api";
import { RunTimeline, runEventTimelineLabel } from "../RunTimeline";

const run: Run = {
  id: "run-1",
  trigger_message_id: "message-1",
  status: "completed",
  sequence: 3,
  side_effect_event_count: 1,
  capability_summary: {
    version: "run_capability_summary.v1",
    snapshot_version: "capability_snapshot.v1",
    snapshot_revision: 1,
    tool_runtime_version: "native-v1",
    execution_backend: "filesystem",
    model_id: "qwen",
    model_context_window: 32768,
    model_capability_source: "manual",
    permission_preset: "controlled",
    approval_required: true,
    tool_permissions: [
      { id: "workspace.read", decision: "interrupt" },
      { id: "workspace.write", decision: "interrupt" },
      { id: "shell.execute", decision: "deny" },
    ],
  },
};

describe("RunTimeline", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("replays stable Run events only after expansion", async () => {
    const close = vi.fn();
    const events = vi.spyOn(api, "events").mockImplementation((runId, handler) => {
      expect(runId).toBe("run-1");
      handler({ kind: "tool.completed", sequence: 1, payload: { tool_id: "read_file", input: { summary: "path=/README.md" } } });
      handler({ kind: "completed", sequence: 2, payload: {} });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close };
    });

    render(<RunTimeline run={run} approvals={[]} />);

    expect(events).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect(await screen.findByText("Tool completed: read_file")).toBeInTheDocument();
    expect(screen.getByText("path=/README.md")).toBeInTheDocument();
    expect(screen.getByText("Run completed")).toBeInTheDocument();
    expect(screen.getByText("1")).toHaveAttribute("title", "Runtime event sequence 1");
    expect(screen.getByText("2")).toHaveAttribute("title", "Runtime event sequence 2");
    expect(screen.getByText("Run #3 · Completed")).toBeInTheDocument();
    expect(screen.getByText("Controlled · Filesystem · qwen")).toBeInTheDocument();
    expect(screen.getByText("Permissions")).toBeInTheDocument();
    expect(screen.getByText("Read: Ask")).toBeInTheDocument();
    expect(screen.getByText("Write: Ask")).toBeInTheDocument();
    expect(screen.getByText("Execute: Deny")).toBeInTheDocument();
    await waitFor(() => expect(close).toHaveBeenCalled());
  });

  it("shows contiguous visible numbering even when hidden assistant deltas create event sequence gaps", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "runtime", sequence: 1, payload: { phase: "building" } });
      handler({ kind: "assistant_delta", sequence: 2, payload: { text: "hidden from timeline" } });
      handler({ kind: "completed", sequence: 3, payload: {} });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect(await screen.findByText("Runtime: building")).toBeInTheDocument();
    expect(screen.getByText("Run completed")).toBeInTheDocument();
    expect(screen.getByText("1")).toHaveAttribute("title", "Runtime event sequence 1");
    expect(screen.getByText("2")).toHaveAttribute("title", "Runtime event sequence 3");
    expect(screen.queryByText("3")).not.toBeInTheDocument();
    expect(screen.getByText("No tool calls or Skill loads were recorded for this Run.")).toBeInTheDocument();
  });

  it("shows safe execute command summaries while hiding legacy structural summaries", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool: { name: "execute" }, input: { summary: "command=wop account list" } } });
      handler({ kind: "tool.completed", sequence: 2, payload: { tool: { name: "read_file" }, input: { summary: "object keys: file_path" } } });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect(await screen.findByText("Tool started: execute")).toBeInTheDocument();
    expect(screen.getByText("command=wop account list")).toBeInTheDocument();
    expect(screen.queryByText("object keys: file_path")).not.toBeInTheDocument();
  });

  it("keeps meaningful nested tool calls indented", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "parent", tool: { name: "read_file" } } });
      handler({ kind: "tool.started", sequence: 2, payload: { tool_call_id: "child", parent_tool_call_id: "parent", tool: { name: "parse_document" } } });
      handler({ kind: "tool.completed", sequence: 3, payload: { tool_call_id: "child", parent_tool_call_id: "parent", tool: { name: "parse_document" } } });
      handler({ kind: "tool.completed", sequence: 4, payload: { tool_call_id: "parent", tool: { name: "read_file" } } });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect((await screen.findByText("Tool started: read_file")).closest("li")).toHaveAttribute("data-depth", "0");
    expect(screen.getByText("Tool started: parse_document").closest("li")).toHaveAttribute("data-depth", "1");
    expect(screen.getByText("Tool completed: parse_document").closest("li")).toHaveAttribute("data-depth", "1");
    expect(screen.getByText("Tool completed: read_file").closest("li")).toHaveAttribute("data-depth", "0");
  });

  it("labels delegated child tool calls separately from the parent task", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "task", tool: { name: "task" } } });
      handler({ kind: "tool.started", sequence: 2, payload: { tool_call_id: "search", parent_tool_call_id: "task", tool: { name: "web_search" } } });
      handler({ kind: "tool.completed", sequence: 3, payload: { tool_call_id: "search", parent_tool_call_id: "task", tool: { name: "web_search" } } });
      handler({ kind: "tool.completed", sequence: 4, payload: { tool_call_id: "task", tool: { name: "task" } } });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect((await screen.findAllByText((_, element) => element?.textContent === "Main Agent · Tool started: task"))[0]).toBeInTheDocument();
    expect(screen.getAllByText((_, element) => element?.textContent === "Child Agent · Tool started: web_search")[0]).toBeInTheDocument();
  });

  it("hides the default parent-agent name while preserving child agent names", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "parent", tool: { name: "glob" }, agent_role: "parent", agent_name: "parent-agent" } });
      handler({ kind: "tool.started", sequence: 2, payload: { tool_call_id: "child", tool: { name: "read_file" }, agent_role: "child", agent_name: "research-agent" } });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect(await screen.findByText("Main Agent · Tool started: glob")).toBeInTheDocument();
    expect(screen.queryByText("Main Agent: parent-agent · Tool started: glob")).not.toBeInTheDocument();
    expect(screen.getByText("Child Agent: research-agent · Tool started: read_file")).toBeInTheDocument();
  });

  it("uses explicit agent identity from tool events", () => {
    expect(runEventTimelineLabel({
      kind: "tool.completed",
      sequence: 1,
      payload: {
        tool: { name: "web_search" },
        agent_role: "child",
        agent_name: "industry-intelligence",
      },
    })).toBe("Tool completed: web_search");
  });

  it("collapses the attachment MCP wrapper and transport events into one MCP call", async () => {
    const mcpTool = "mcp__global__mcp-hydrocoder-vision__extractText";
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "selected", parent_tool_call_id: "agent-run", tool: { name: mcpTool, source: "mcp" } } });
      handler({ kind: "tool.started", sequence: 2, payload: { tool_call_id: "bridge", parent_tool_call_id: "selected", tool: { name: mcpTool, source: "mcp" } } });
      handler({ kind: "tool.started", sequence: 3, payload: { tool_call_id: "transport", parent_tool_call_id: "bridge", tool: { name: "global_mcp-hydrocoder-vision_extractText" } } });
      handler({ kind: "tool.completed", sequence: 4, payload: { tool_call_id: "transport", parent_tool_call_id: "bridge", tool: { name: "global_mcp-hydrocoder-vision_extractText" } } });
      handler({ kind: "tool.completed", sequence: 5, payload: { tool_call_id: "bridge", parent_tool_call_id: "selected", tool: { name: mcpTool, source: "mcp" } } });
      handler({ kind: "tool.completed", sequence: 6, payload: { tool_call_id: "selected", parent_tool_call_id: "agent-run", tool: { name: mcpTool, source: "mcp" } } });
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show event log" }));

    expect(await screen.findByText(`Tool started: mcp: ${mcpTool}`)).toBeInTheDocument();
    expect(screen.getByText(`Tool completed: mcp: ${mcpTool}`)).toBeInTheDocument();
    expect(screen.queryByText("Tool started: global_mcp-hydrocoder-vision_extractText")).not.toBeInTheDocument();
    expect(screen.queryByText("Tool completed: global_mcp-hydrocoder-vision_extractText")).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("surfaces pending approval state from the public approval list", () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "end", sequence: null, payload: {} });
      return { close: vi.fn() };
    });

    render(<RunTimeline
      run={{ ...run, status: "waiting_approval" }}
      approvals={[{
        id: "approval-1",
        run_id: "run-1",
        status: "pending",
        action_kind: "deepagents.tool-interrupt",
        action_payload: { tools: [{ name: "read_file" }] },
        requested_at: "2026-08-10T00:00:00Z",
      }]}
    />);

    expect(screen.getByText("Run #3 · Waiting for approval")).toBeInTheDocument();
    expect(screen.getByText("Approval needed")).toBeInTheDocument();
  });
});

describe("runEventTimelineLabel", () => {
  it("formats approval and error events without exposing raw payload JSON", () => {
    expect(runEventTimelineLabel({
      kind: "approval_required",
      sequence: 4,
      payload: {
        version: "run_event.v1",
        tools: [{ index: 1, name: "read_file", summary: "read_file path=/图片展示.html offset=100 limit=200" }],
        status: "pending",
      },
    })).toBe("Approval requested: read_file path=/图片展示.html offset=100 limit=200");
    expect(runEventTimelineLabel({
      kind: "approval_required",
      sequence: 5,
      payload: { approval: { action_payload: { tools: [{ name: "read_file" }] } } },
    })).toBe("Approval requested: read_file");
    expect(runEventTimelineLabel({
      kind: "approval_resolved",
      sequence: 6,
      payload: {
        version: "run_event.v1",
        run_id: "run-1",
        approval_id: "approval-1",
        action_kind: "deepagents.tool-interrupt",
        status: "approved",
        decision: "approve",
      },
    })).toBe("Approval resolved: approve");
    expect(runEventTimelineLabel({
      kind: "skill.loaded",
      sequence: 7,
      payload: { version: "skill_event.v1", name: "release-notes", scope: "project" },
    })).toBe("Skill loaded: release-notes (project)");
    expect(runEventTimelineLabel({
      kind: "runtime",
      sequence: 8,
      payload: {
        phase: "mcp_loaded",
        tool_count: 42,
        servers: [{ server_id: "hydro-publisher", tool_count: 22, transport: "stdio" }, { server_id: "weixin-publisher", tool_count: 20, transport: "streamable_http" }],
      },
    })).toBe("MCP loaded: hydro-publisher (22, stdio), weixin-publisher (20, streamable_http) - 42 tools");
    expect(runEventTimelineLabel({
      kind: "runtime",
      sequence: 9,
      payload: {
        phase: "mcp_loaded",
        tool_count: 1,
        agent_name: "industry-intelligence",
        agent_role: "child",
        servers: [{ server_id: "industry-context", tool_count: 1, transport: "stdio" }],
      },
    })).toBe("Child Agent industry-intelligence · MCP mounted: industry-context (1, stdio) - 1 tools");
    expect(runEventTimelineLabel({
      kind: "skill.loaded",
      sequence: 10,
      payload: {
        name: "industry-research-method",
        scope: "bundled",
        agent_name: "industry-intelligence",
        agent_role: "child",
      },
    })).toBe("Child Agent industry-intelligence · bundled Skill mounted: industry-research-method");
    expect(runEventTimelineLabel({
      kind: "error",
      sequence: 10,
      payload: { code: "tool_rejected", message: "The tool request was rejected." },
    })).toBe("Run failed: The tool request was rejected.");
    expect(runEventTimelineLabel({
      kind: "tool.completed",
      sequence: 11,
      payload: {
        version: "run_event.v1",
        run_id: "run-1",
        tool_call_id: "tool-call-1",
        tool: { name: "read_file", source: "deepagents.native" },
        output: { summary: "object keys: path" },
      },
    })).toBe("Tool completed: read_file");
    expect(runEventTimelineLabel({
      kind: "tool.started",
      sequence: 12,
      payload: {
        tool: { name: "mcp__global__publisher__list_accounts", source: "mcp" },
      },
    })).toBe("Tool started: mcp: mcp__global__publisher__list_accounts");
    expect(runEventTimelineLabel({
      kind: "tool.failed",
      sequence: 13,
      payload: {
        version: "run_event.v1",
        tool_call_id: "tool-call-2",
        tool: { name: "execute" },
        error: { code: "RuntimeError", message: "permission denied" },
      },
    })).toBe("Tool failed: execute — permission denied");
    expect(runEventTimelineLabel({
      kind: "vision_input_rejected",
      sequence: 14,
      payload: { code: "vision_input_rejected", message: "The selected model endpoint rejected image input, so HyperAgent continued once with text-only image details." },
    })).toBe("The selected model endpoint rejected image input, so HyperAgent continued once with text-only image details.");
    expect(runEventTimelineLabel({
      kind: "assistant.segment",
      sequence: 15,
      payload: { text: "concatenated reply", compacted: true },
    })).toBe("Assistant reply (compacted)");
    expect(runEventTimelineLabel({
      kind: "assistant.segment",
      sequence: 16,
      payload: { text: "concatenated reply" },
    })).toBe("Assistant reply");
  });
});
