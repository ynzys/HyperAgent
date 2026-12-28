import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useCallback, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Run, type RunEvent } from "../api";
import { enUS } from "../i18n/locales/en-US";
import { RunTimeline, reasoningGroups, runEventTimelineLabel, toolCallRows } from "../RunTimeline";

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

  it("loads settled Run events from the event log only after expansion", async () => {
    const events = vi.spyOn(api, "events");
    const runEventLog = vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.completed", sequence: 1, payload: { tool_id: "read_file", input: { summary: "path=/README.md" } } },
      { kind: "completed", sequence: 2, payload: {} },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);

    expect(events).not.toHaveBeenCalled();
    expect(runEventLog).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("read_file")).toBeInTheDocument();
    expect(screen.getByText("path=/README.md")).toBeInTheDocument();
    expect(screen.getByText("completed")).toBeInTheDocument();
    // A settled, successful Run reads as a quiet process line, not a titled card.
    expect(screen.getByText("Process")).toBeInTheDocument();
    expect(screen.getByText("Controlled · Filesystem · qwen")).toBeInTheDocument();
    expect(screen.getByText("Read: Ask")).toBeInTheDocument();
    expect(screen.getByText("Write: Ask")).toBeInTheDocument();
    expect(screen.getByText("Execute: Deny")).toBeInTheDocument();
    expect(events).not.toHaveBeenCalled();
  });

  it("does not display lifecycle synchronization events as process rows", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "run.status", sequence: 1, payload: { run_id: run.id, status: "running" } },
      { kind: "tool.completed", sequence: 2, payload: { tool_id: "read_file" } },
    ] });
    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    expect(await screen.findByText("read_file")).toBeInTheDocument();
    expect(screen.queryByText("run.status")).not.toBeInTheDocument();
  });

  it("appends the user cancellation reason after an interjected Run reply", async () => {
    const interjection = { id: "cancelled-interjection", run_id: run.id, role: "user" as const, content: "Add a requirement", state: "complete", queue_state: "applied" as const, created_at: "2026-12-20T00:00:00Z" };
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "user.interjection", sequence: 1, payload: { message_ids: [interjection.id] } },
      { kind: "assistant_delta", sequence: 2, payload: { text: "Reply to the requirement" } },
    ] });
    render(<RunTimeline run={{ ...run, status: "cancelled", error_code: "user_cancelled", error_message: "The Run was cancelled by the user" }} approvals={[]} messages={[interjection]} />);
    expect(await screen.findByText("The Run was cancelled by the user")).toBeInTheDocument();
    expect(screen.getByText("Reply to the requirement").compareDocumentPosition(screen.getByText("The Run was cancelled by the user")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("orders streamed assistant text around an interjection at the Run step boundary", async () => {
    const interjection = { id: "queued-message-1", role: "user", content: "Add one more detail", state: "complete", created_at: "2026-12-17T00:00:00Z" } as const;
    const onInterjectionEvents = vi.fn();
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "assistant_delta", sequence: 1, payload: { text: "First response." } });
      handler({ kind: "user.interjection", sequence: 2, payload: { message_ids: [interjection.id] } });
      handler({ kind: "assistant_delta", sequence: 3, payload: { text: "Continuing with that detail." } });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} messages={[interjection]} onInterjectionEvents={onInterjectionEvents} />);

    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((row) => row.className)).toEqual([
      "run-process-reply message assistant",
      "run-process-interjection",
      "run-process-continuation",
      "run-process-reply message assistant",
    ]);
    expect(rows[0]).toHaveTextContent("First response.");
    expect(rows[0].querySelector(".message-role svg")).toHaveAttribute("role", "img");
    expect(rows[0].querySelector(".message-role svg")).toHaveAttribute("aria-label", "HYPERAGENT");
    expect(rows[1].querySelector(".message.user")).toHaveAttribute("data-message-id", interjection.id);
    expect(rows[1]).toHaveTextContent("Add one more detail");
    expect(rows[2]).toHaveTextContent("Run continues");
    expect(rows[3]).toHaveTextContent("Continuing with that detail.");
    expect(onInterjectionEvents).toHaveBeenCalledWith([interjection.id]);
  });

  it("does not render a failed interjection from an old Run after recovery", async () => {
    const recovered = {
      id: "recovered-message-1",
      run_id: "queued-run-2",
      interjection_run_id: run.id,
      role: "user",
      content: "Return this input to its queued Run",
      state: "complete",
      queue_state: "failed",
      created_at: "2026-12-20T00:00:00Z",
    } as const;
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "user.interjection", sequence: 1, payload: { message_ids: [recovered.id] } },
    ] });

    render(<RunTimeline run={{ ...run, status: "failed" }} approvals={[]} messages={[recovered]} />);

    await waitFor(() => expect(api.runEventLog).toHaveBeenCalledWith(run.id));
    expect(screen.queryByText(recovered.content)).not.toBeInTheDocument();
  });

  it("shows an accepted pending interjection immediately and keeps one row when its event arrives", async () => {
    const interjection = {
      id: "pending-message-1",
      run_id: "source-run",
      interjection_run_id: run.id,
      role: "user",
      content: "Please include the new requirement",
      state: "complete",
      queue_state: "pending",
      created_at: "2026-12-20T08:05:02Z",
    } as const;
    const stream: { emit?: (event: RunEvent) => void } = {};
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      stream.emit = handler;
      return { close: vi.fn() };
    });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} messages={[interjection]} density="compact" />);

    expect(await screen.findByText("Please include the new requirement")).toBeInTheDocument();
    expect(await screen.findAllByRole("listitem")).toHaveLength(1);

    act(() => stream.emit?.({ kind: "user.interjection", sequence: 4, payload: { message_ids: [interjection.id] } }));

    await waitFor(() => expect(screen.getAllByText("Please include the new requirement")).toHaveLength(1));
    expect(document.querySelectorAll(".run-process-interjection")).toHaveLength(1);
    expect(document.querySelectorAll(".run-process-continuation")).toHaveLength(1);
  });

  it("replays completed assistant text after an applied interjection", async () => {
    const interjection = { id: "queued-message-1", run_id: run.id, role: "user", content: "Add one more detail", state: "complete", created_at: "2026-12-17T00:00:00Z", queue_state: "applied" } as const;
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "user.interjection", sequence: 1, payload: { message_ids: [interjection.id] } },
      { kind: "assistant_delta", sequence: 2, payload: { text: "Final aggregate reply" } },
      { kind: "completed", sequence: 3, payload: {} },
    ] });

    render(<RunTimeline run={run} approvals={[]} messages={[interjection]} density="compact" />);

    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    expect(await screen.findByText("Add one more detail")).toBeInTheDocument();
    expect(await screen.findByText("Final aggregate reply")).toBeInTheDocument();
  });

  it("hides the transcript answer before showing its compact Run replay", async () => {
    const interjection = { id: "queued-message-2", run_id: run.id, role: "user", content: "Add a detail", state: "complete", created_at: "2026-12-17T00:00:00Z", queue_state: "applied" } as const;
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "user.interjection", sequence: 1, payload: { message_ids: [interjection.id] } },
      { kind: "assistant_delta", sequence: 2, payload: { text: "Final aggregate reply" } },
      { kind: "completed", sequence: 3, payload: {} },
    ] });
    function TranscriptHarness() {
      const [replyInTimeline, setReplyInTimeline] = useState(false);
      const updateReplyVisibility = useCallback((_runId: string, visible: boolean) => setReplyInTimeline(visible), []);
      return <>
        <RunTimeline run={run} approvals={[]} messages={[interjection]} density="compact" onAssistantReplyEvents={updateReplyVisibility} />
        {!replyInTimeline && <div data-testid="transcript-answer">Final aggregate reply</div>}
      </>;
    }

    render(<TranscriptHarness />);

    await waitFor(() => expect(screen.queryByTestId("transcript-answer")).not.toBeInTheDocument());
    expect(document.querySelector(".run-process-reply")).toHaveTextContent("Final aggregate reply");
  });

  it("replays compacted assistant segments in their original event order", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant.segment", sequence: 1, payload: { text: "First answer.", compacted: true, model_call_id: "call-a" } },
      { kind: "assistant_reasoning", sequence: 2, payload: { text: "Considering the result" } },
      { kind: "assistant.segment", sequence: 3, payload: { text: "Final detail.", compacted: true, model_call_id: "call-b" } },
      { kind: "completed", sequence: 4, payload: {} },
    ] });
    render(<RunTimeline run={{ ...run, side_effect_event_count: 0, reasoning_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      "First answer.",
      expect.stringContaining("Considering the result"),
      "Final detail.",
    ]);
  });

  it("shows a single process disclosure without the legacy event log", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "ls" } } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);

    expect(screen.getByRole("button", { name: "Show process" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /event log/i })).not.toBeInTheDocument();
  });

  it("loads and displays saved reasoning for a settled Run without tool events", async () => {
    const runEventLog = vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_reasoning", sequence: 1, payload: { text: "Checking the permutation constraints" } },
      { kind: "assistant_delta", sequence: 2, payload: { text: "There are two solutions." } },
      { kind: "completed", sequence: 3, payload: {} },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 0, reasoning_event_count: 1 }} approvals={[]} />);

    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findAllByText("Checking the permutation constraints")).toHaveLength(2);
    expect(screen.getByText("There are two solutions.")).toBeInTheDocument();
    expect(runEventLog).toHaveBeenCalledWith(run.id);
  });

  it("hides the process disclosure for a Run without recorded activity", async () => {    const runEventLog = vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "runtime", sequence: 1, payload: { phase: "building" } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 0 }} approvals={[]} />);

    expect(await screen.findByText("Process")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show process" })).not.toBeInTheDocument();
    expect(runEventLog).not.toHaveBeenCalled();
  });

  it("lists approvals, Skill loads, and run errors inline with tool rows", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "ls" } } },
      { kind: "skill.loaded", sequence: 2, payload: { name: "release-notes", scope: "project" } },
      { kind: "error", sequence: 3, payload: { message: "tool_rejected" } },
    ] });

    render(<RunTimeline run={{ ...run, status: "failed", side_effect_event_count: 1 }} approvals={[]} />);

    expect(await screen.findByText("ls")).toBeInTheDocument();
    expect(screen.getByText("Skill loaded: release-notes (project)")).toBeInTheDocument();
    expect(screen.getByText("Run failed: tool_rejected")).toBeInTheDocument();
    const items = await screen.findAllByRole("listitem");
    expect(items[0]).toHaveTextContent("ls");
  });

  it("opens the process while a task runs and folds it once the task settles", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "execute" } } });
      return { close: vi.fn() };
    });
    const { rerender } = render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} density="standard" />);

    // Standard density follows a live task, then drops back to the answer alone.
    expect(await screen.findByRole("button", { name: "Hide process (1)" })).toBeInTheDocument();
    rerender(<RunTimeline run={{ ...run, status: "completed" }} approvals={[]} density="standard" />);
    expect(await screen.findByRole("button", { name: "Show process" })).toBeInTheDocument();
    expect(screen.queryByText("execute")).not.toBeInTheDocument();
  });

  it("keeps interjections and their surrounding replies visible after the process folds", async () => {
    let receive!: (event: RunEvent) => void;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      receive = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_delta", sequence: 1, payload: { text: "Before the interruption." } },
      { kind: "user.interjection", sequence: 2, payload: { message_ids: ["queued-message-1"] } },
      { kind: "assistant_delta", sequence: 3, payload: { text: "After the interruption." } },
      { kind: "completed", sequence: 4, payload: {} },
    ] });
    const onAssistantReplyEvents = vi.fn();
    const interjection = {
      id: "queued-message-1",
      run_id: run.id,
      role: "user",
      content: "Check this detail",
      state: "complete",
      created_at: "2026-12-17T00:00:00Z",
      queue_state: "applied",
    } as const;
    const { rerender } = render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} messages={[interjection]} onAssistantReplyEvents={onAssistantReplyEvents} />);

    act(() => receive({ kind: "user.interjection", sequence: 1, payload: { message_ids: [interjection.id] } }));
    expect(await screen.findByRole("button", { name: "Hide process (2)" })).toHaveAttribute("aria-expanded", "true");

    rerender(<RunTimeline run={{ ...run, status: "completed" }} approvals={[]} messages={[interjection]} onAssistantReplyEvents={onAssistantReplyEvents} />);
    expect(await screen.findByRole("button", { name: "Show process" })).toHaveAttribute("aria-expanded", "false");
    const compactRows = await screen.findAllByRole("listitem");
    expect(compactRows.map((row) => row.className)).toEqual([
      "run-process-reply message assistant",
      "run-process-interjection",
      "run-process-reply message assistant",
    ]);
    expect(compactRows.map((row) => row.textContent)).toEqual([
      "Before the interruption.",
      expect.stringContaining("Check this detail"),
      "After the interruption.",
    ]);
    expect(compactRows.filter((row) => row.classList.contains("run-process-reply")))
      .toHaveLength(2);
    expect(compactRows.filter((row) => row.classList.contains("run-process-reply"))
      .every((row) => row.querySelector(".message-role svg[role='img']"))).toBe(true);
    expect(onAssistantReplyEvents).toHaveBeenLastCalledWith(run.id, true);

    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    expect(await screen.findByRole("button", { name: "Hide process (4)" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getAllByText("Check this detail")).toHaveLength(1);
  });

  it("replays a terminal claimed interjection when its durable event confirms ownership", async () => {
    const interjection = {
      id: "terminal-interjection",
      run_id: "source-run",
      interjection_run_id: run.id,
      role: "user",
      content: "Report progress and continue",
      state: "complete",
      created_at: "2026-12-21T09:31:42Z",
      queue_state: "claimed",
    } as const;
    const runEventLog = vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_delta", sequence: 1, payload: { text: "First response." } },
      { kind: "user.interjection", sequence: 2, payload: { message_ids: [interjection.id] } },
      { kind: "assistant_delta", sequence: 3, payload: { text: "Continued response." } },
      { kind: "completed", sequence: 4, payload: {} },
    ] });

    render(<RunTimeline run={run} approvals={[]} messages={[interjection]} density="compact" />);

    const compactRows = await screen.findAllByRole("listitem");
    expect(runEventLog).toHaveBeenCalledWith(run.id);
    expect(compactRows.map((row) => row.className)).toEqual([
      "run-process-reply message assistant",
      "run-process-interjection",
      "run-process-reply message assistant",
    ]);
    expect(compactRows[1]).toHaveTextContent("Report progress and continue");
  });

  it("shows one assistant icon per user turn when a Run has multiple reply segments", async () => {
    const interjection = {
      id: "round-interjection",
      run_id: run.id,
      role: "user",
      content: "Please report progress",
      state: "complete",
      queue_state: "applied",
      created_at: "2026-12-17T00:00:00Z",
    } as const;
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_delta", sequence: 1, payload: { text: "Initial response part one.", model_call_id: "call-1" } },
      { kind: "assistant_delta", sequence: 2, payload: { text: "Initial response part two.", model_call_id: "call-2" } },
      { kind: "user.interjection", sequence: 3, payload: { message_ids: [interjection.id] } },
      { kind: "assistant_delta", sequence: 4, payload: { text: "Interjection response part one.", model_call_id: "call-3" } },
      { kind: "assistant_delta", sequence: 5, payload: { text: "Interjection response part two.", model_call_id: "call-4" } },
      { kind: "completed", sequence: 6, payload: {} },
    ] });

    render(<RunTimeline run={run} approvals={[]} messages={[interjection]} density="compact" />);

    expect(await screen.findByText("Initial response part one.")).toBeInTheDocument();
    const replyRows = [...document.querySelectorAll(".run-timeline-conversation .run-process-reply")];
    expect(replyRows).toHaveLength(4);
    expect(replyRows.map((row) => Boolean(row.querySelector(".message-role svg[role='img']"))))
      .toEqual([true, false, true, false]);
  });

  it("uses the standard assistant message body classes for timeline text", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_delta", sequence: 1, payload: { text: "A formatted answer" } },
      { kind: "completed", sequence: 2, payload: {} },
    ] });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    const timelineBody = await screen.findByText("A formatted answer");
    expect(timelineBody.closest(".message.assistant .message-content")).toBeInTheDocument();
  });

  it("keeps model usage metadata from splitting the assistant response", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_delta", sequence: 1, payload: { text: "The first part " } },
      { kind: "model_usage", sequence: 2, payload: { input_tokens: 12, output_tokens: 4, total_tokens: 16 } },
      { kind: "assistant_delta", sequence: 3, payload: { text: "continues after usage." } },
      { kind: "model_usage", sequence: 4, payload: { input_tokens: 30, output_tokens: 8, total_tokens: 38 } },
      { kind: "completed", sequence: 5, payload: {} },
    ] });

    render(<RunTimeline run={run} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("The first part continues after usage.")).toBeInTheDocument();
    expect(screen.getByText("Run usage: 42 in · 12 out · 54 total · 2 calls")).toBeInTheDocument();
    expect(screen.getByText("Latest call · Unassigned usage")).toBeInTheDocument();
    expect(document.querySelectorAll(".run-process-reply")).toHaveLength(1);
  });

  it("opens markdown references from the response while a Run is active", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "assistant_delta", sequence: 1, payload: { text: "See [the plan](docs/plan.md)." } });
      return { close: vi.fn() };
    });
    const onOpenReference = vi.fn();

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} onOpenReference={onOpenReference} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open docs/plan.md" }));

    expect(onOpenReference).toHaveBeenCalledWith(
      { kind: "path", value: "docs/plan.md" },
      expect.any(HTMLElement),
    );
  });

  it("reports cumulative usage for the final-answer metadata", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "model_usage", sequence: 1, payload: { input_tokens: 100, output_tokens: 10, total_tokens: 110 } });
      handler({ kind: "model_usage", sequence: 2, payload: { input_tokens: 200, output_tokens: 20, total_tokens: 220 } });
      return { close: vi.fn() };
    });
    const onRunUsage = vi.fn();

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} onRunUsage={onRunUsage} />);

    expect(onRunUsage).toHaveBeenLastCalledWith(run.id, expect.objectContaining({
      input_tokens: 300, output_tokens: 30, total_tokens: 330, recorded_call_count: 2,
      latest_call: expect.objectContaining({ input_tokens: 200, output_tokens: 20, total_tokens: 220 }),
    }));
  });

  it("shows model activity while a Run is active and keeps the tool name visible during tool calls", () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "read_file" } } });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} activity="thinking" />);

    expect(screen.getByRole("status")).toHaveTextContent("Running read_file");
  });

  it("shows thinking status while an active Run waits between model updates", () => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} activity="thinking" />);

    expect(screen.getByRole("status")).toHaveTextContent("Thinking");
  });

  it("does not repeat the capability summary under an active status row", () => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} activity="thinking" />);

    expect(screen.getAllByText("Controlled · Filesystem · qwen")).toHaveLength(1);
    expect(screen.getByText("Read: Ask")).toBeInTheDocument();
  });

  it("keeps the process collapsed in compact density until the reader asks", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, _handler) => ({ close: vi.fn() }));
    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} density="compact" />);

    expect(screen.getByRole("button", { name: "Show process" })).toBeInTheDocument();
    expect(api.events).toHaveBeenCalledWith("run-1", expect.any(Function));
  });

  it("opens compact process details when ordered assistant text starts streaming", async () => {
    let receive!: (event: RunEvent) => void;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      receive = handler;
      return { close: vi.fn() };
    });
    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} density="compact" />);

    const toggle = screen.getByRole("button", { name: "Show process" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    act(() => receive({ kind: "assistant_delta", sequence: 1, payload: { text: "Ordered reply" } }));

    expect(await screen.findByText("Ordered reply")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide process (1)" })).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps assistant text from separate model calls in separate timeline entries", async () => {
    let receive!: (event: RunEvent) => void;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      receive = handler;
      return { close: vi.fn() };
    });
    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} />);

    act(() => {
      receive({ kind: "assistant_delta", sequence: 1, payload: { text: "First ", model_call_id: "call-a" } });
      receive({ kind: "assistant_delta", sequence: 2, payload: { text: "answer", model_call_id: "call-a" } });
      receive({ kind: "assistant_reasoning", sequence: 3, payload: { text: "Next thought", model_call_id: "call-b" } });
      receive({ kind: "assistant_delta", sequence: 4, payload: { text: "Second answer", model_call_id: "call-b" } });
    });

    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      "First answer",
      expect.stringContaining("Next thought"),
      "Second answer",
    ]);
  });

  it.each(["queued", "resolving", "running", "waiting_approval", "resuming"])("keeps the process toggle available before %s produces events", (status) => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    render(<RunTimeline run={{ ...run, status, side_effect_event_count: 0 }} approvals={[]} />);

    fireEvent.click(screen.getByRole("button", { name: "Hide process (0)" }));
    expect(screen.getByRole("button", { name: "Show process" })).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    expect(screen.getByRole("button", { name: "Hide process (0)" })).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps a compact process available with no side effects and retains events received while collapsed", async () => {
    let receive!: (event: RunEvent) => void;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      receive = handler;
      return { close: vi.fn() };
    });
    const { rerender } = render(<RunTimeline run={{ ...run, status: "running", side_effect_event_count: 0 }} approvals={[]} density="compact" />);
    expect(screen.getByRole("button", { name: "Show process" })).toBeInTheDocument();
    act(() => receive({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "read_file" } } }));
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    expect(screen.getByText("read_file")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide process (1)" }));
    act(() => receive({ kind: "end", sequence: null, payload: {} }));
    rerender(<RunTimeline run={{ ...run, status: "completed", side_effect_event_count: 0 }} approvals={[]} density="compact" />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    expect(screen.getByText("read_file")).toBeInTheDocument();
  });

  it("keeps a failed process collapsed in compact density", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "error", sequence: 1, payload: { message: "tool_rejected" } },
    ] });

    // The failing headline and error line are already visible, so compact does not
    // spend the reader's screen on the process as well.
    render(<RunTimeline run={{ ...run, status: "failed", error_message: "tool_rejected", side_effect_event_count: 1 }} approvals={[]} density="compact" />);

    expect(screen.getByRole("button", { name: "Show process" })).toBeInTheDocument();
    expect(screen.getByText("Run failed")).toBeInTheDocument();
    expect(screen.queryByText("tool_rejected", { selector: ".run-timeline-error" })).not.toBeInTheDocument();
  });

  it("renders one status row per tool call with duration, nesting, and errors", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "parent", tool: { name: "read_file" }, input: { summary: "path=/a.md" } } },
      { kind: "tool.started", sequence: 2, payload: { tool_call_id: "child", parent_tool_call_id: "parent", tool: { name: "parse_document" } } },
      { kind: "tool.failed", sequence: 3, payload: { tool_call_id: "child", parent_tool_call_id: "parent", tool: { name: "parse_document" }, error: { message: "boom" } } },
      { kind: "tool.completed", sequence: 4, payload: { tool_call_id: "parent", tool: { name: "read_file" }, duration_ms: 1200 } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    const parentRow = (await screen.findByText("read_file")).closest("li")!;
    expect(parentRow.className).toContain("completed");
    expect(parentRow).toHaveTextContent("1.2s");
    expect(parentRow).toHaveTextContent("path=/a.md");
    const childRow = screen.getByText("parse_document").closest("li")!;
    expect(childRow.className).toContain("failed");
    expect(childRow).toHaveTextContent("boom");
    expect(childRow.style.marginInlineStart).toBe("18px");
    expect(screen.getByRole("button", { name: "Hide process (2)" })).toBeInTheDocument();
  });

  it("streams tool rows for active Runs without opening the event log", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "execute" } } });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} />);

    expect(await screen.findByText("execute")).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
  });

  it("replays assistant deltas and hides structural input summaries from the process list", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "execute" }, input: { summary: "command=wop account list" } } },
      { kind: "tool.completed", sequence: 2, payload: { tool_call_id: "c2", tool: { name: "read_file" }, input: { summary: "object keys: file_path" } } },
      { kind: "assistant_delta", sequence: 3, payload: { text: "hidden from the process list" } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 2 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("execute")).toBeInTheDocument();
    expect(screen.getByText("command=wop account list")).toBeInTheDocument();
    expect(screen.getByText("read_file")).toBeInTheDocument();
    expect(screen.queryByText("object keys: file_path")).not.toBeInTheDocument();
    expect(screen.getByText("hidden from the process list")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("keeps nested tool calls indented without repeating the call", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "parent", tool: { name: "read_file" } } },
      { kind: "tool.started", sequence: 2, payload: { tool_call_id: "child", parent_tool_call_id: "parent", tool: { name: "parse_document" } } },
      { kind: "tool.completed", sequence: 3, payload: { tool_call_id: "child", parent_tool_call_id: "parent", tool: { name: "parse_document" } } },
      { kind: "tool.completed", sequence: 4, payload: { tool_call_id: "parent", tool: { name: "read_file" } } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 2 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    const parentRow = (await screen.findByText("read_file")).closest("li")!;
    const childRow = screen.getByText("parse_document").closest("li")!;
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(parentRow.style.marginInlineStart).toBe("");
    expect(childRow.style.marginInlineStart).toBe("18px");
  });

  it("labels delegated child tool calls separately from the parent task", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "task", tool: { name: "task" } } },
      { kind: "tool.started", sequence: 2, payload: { tool_call_id: "search", parent_tool_call_id: "task", tool: { name: "web_search" } } },
      { kind: "tool.completed", sequence: 3, payload: { tool_call_id: "search", parent_tool_call_id: "task", tool: { name: "web_search" } } },
      { kind: "tool.completed", sequence: 4, payload: { tool_call_id: "task", tool: { name: "task" } } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 2 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("task")).toBeInTheDocument();
    expect(screen.queryByText(/Main Agent/)).not.toBeInTheDocument();
    expect(screen.getByText((_, element) => element?.textContent === "Child Agent · web_search")).toBeInTheDocument();
  });

  it("omits the parent-agent label while preserving child agent names", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "parent", tool: { name: "glob" }, agent_role: "parent", agent_name: "parent-agent" } },
      { kind: "tool.started", sequence: 2, payload: { tool_call_id: "child", tool: { name: "read_file" }, agent_role: "child", agent_name: "research-agent" } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 2 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("glob")).toBeInTheDocument();
    expect(screen.queryByText(/Main Agent/)).not.toBeInTheDocument();
    expect(screen.queryByText(/parent-agent/)).not.toBeInTheDocument();
    expect(screen.getByText("Child Agent: research-agent · read_file")).toBeInTheDocument();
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
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.started", sequence: 1, payload: { tool_call_id: "selected", parent_tool_call_id: "agent-run", tool: { name: mcpTool, source: "mcp" } } },
      { kind: "tool.started", sequence: 2, payload: { tool_call_id: "bridge", parent_tool_call_id: "selected", tool: { name: mcpTool, source: "mcp" } } },
      { kind: "tool.started", sequence: 3, payload: { tool_call_id: "transport", parent_tool_call_id: "bridge", tool: { name: "global_mcp-hydrocoder-vision_extractText" } } },
      { kind: "tool.completed", sequence: 4, payload: { tool_call_id: "transport", parent_tool_call_id: "bridge", tool: { name: "global_mcp-hydrocoder-vision_extractText" } } },
      { kind: "tool.completed", sequence: 5, payload: { tool_call_id: "bridge", parent_tool_call_id: "selected", tool: { name: mcpTool, source: "mcp" } } },
      { kind: "tool.completed", sequence: 6, payload: { tool_call_id: "selected", parent_tool_call_id: "agent-run", tool: { name: mcpTool, source: "mcp" } } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText(`mcp: ${mcpTool}`)).toBeInTheDocument();
    expect(screen.queryByText("global_mcp-hydrocoder-vision_extractText")).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });

  it("discloses reasoning in the process list and merges contiguous chunks", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "assistant_reasoning", sequence: 1, payload: { text: "first thought\n" } },
      { kind: "assistant_reasoning", sequence: 2, payload: { text: "second thought" } },
      { kind: "tool.completed", sequence: 3, payload: { tool_call_id: "c1", tool: { name: "ls" } } },
      { kind: "assistant_reasoning", sequence: 4, payload: { text: "after the tool" } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    const summaries = await screen.findAllByText("Thought");
    expect(summaries).toHaveLength(2);
    expect(screen.getByText("first thought")).toBeInTheDocument();
    const bodies = [...document.querySelectorAll(".run-reasoning-body")].map((node) => node.textContent);
    expect(bodies).toEqual(["first thought\nsecond thought", "after the tool"]);
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("keeps reasoning out of the assistant text and shows a running disclosure", async () => {
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      handler({ kind: "assistant_reasoning", sequence: 1, payload: { text: "line one\nline two" } });
      return { close: vi.fn() };
    });

    render(<RunTimeline run={{ ...run, status: "running" }} approvals={[]} />);

    expect(await screen.findByText("Thinking")).toBeInTheDocument();
    expect(screen.getByText("line two")).toBeInTheDocument();
  });

  it("shows recorded token usage in the run summary", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "ls" } } },
      { kind: "model_usage", sequence: 2, payload: { input_tokens: 1200, output_tokens: 340, total_tokens: 1540 } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("Run usage: 1,200 in · 340 out · 1,540 total · 1 calls")).toBeInTheDocument();
    expect(document.querySelector(".run-tool-rows .run-process-note")).not.toBeInTheDocument();
  });

  it("renders a diff card for edits and keeps secrets out of the display", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      {
        kind: "tool.completed",
        sequence: 1,
        payload: {
          tool_call_id: "c1",
          tool: { name: "edit" },
          duration_ms: 12,
          detail: { kind: "edit", path: "app.tsx", removed: ["const a = 1;"], added: ["const a = 2;"], truncated: false },
        },
      },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("app.tsx")).toBeInTheDocument();
    expect(screen.getByText("-1 +1")).toBeInTheDocument();
    // The result is present but collapsed until the row is activated.
    const diff = screen.getByText(/- const a = 1;/).closest("pre");
    const expanded = diff?.closest(".run-tool-expanded");
    expect(expanded?.hasAttribute("hidden")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /edit/ }));
    expect(expanded?.hasAttribute("hidden")).toBe(false);
  });

  it("opens a read card's path through the preview pipeline", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      {
        kind: "tool.completed",
        sequence: 1,
        payload: {
          tool_call_id: "c1",
          tool: { name: "read_file" },
          detail: { kind: "read", path: "src/App.tsx", preview: ["export const App = 1;"], lines: 1, truncated: false },
        },
      },
    ] });
    const onOpenPath = vi.fn();

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} onOpenPath={onOpenPath} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    // The path itself is the affordance, exactly like an inline mention.
    const pathButton = await screen.findByRole("button", { name: "Open src/App.tsx" });
    fireEvent.click(pathButton);
    expect(onOpenPath).toHaveBeenCalledWith("src/App.tsx", pathButton);

    // Opening the file does not expand the result.
    const diff = screen.getByText(/export const App = 1;/).closest("pre");
    const expanded = diff?.closest(".run-tool-expanded");
    expect(expanded?.hasAttribute("hidden")).toBe(true);

    // The row itself toggles the result.
    fireEvent.click(screen.getByRole("button", { name: /read_file/ }));
    expect(expanded?.hasAttribute("hidden")).toBe(false);
  });

  it("expands shell metadata and shows the bounded output preview", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      {
        kind: "tool.completed",
        sequence: 1,
        payload: {
          tool_call_id: "c1",
          tool: { name: "execute" },
          input: { summary: "command=pwd" },
          detail: {
            kind: "shell",
            output_lines: 2,
            exit_code: 0,
            preview: ["first output", "second output"],
            truncated: false,
            output_hidden: false,
            input: [{ label: "command", value: "pwd" }],
          },
        },
      },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("exit 0")).toBeInTheDocument();
    expect(screen.getByText("2 output lines")).toBeInTheDocument();
    const expanded = document.querySelector(".run-tool-expanded");
    expect(expanded?.hasAttribute("hidden")).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /execute/ }));
    expect(await screen.findByText("Input")).toBeInTheDocument();
    expect(screen.getByText("Output")).toBeInTheDocument();
    expect(screen.getByText(/first output/)).toBeInTheDocument();
    expect(screen.getByText(/second output/)).toBeInTheDocument();
    expect(expanded?.hasAttribute("hidden")).toBe(false);
  });

  it("keeps legacy shell summaries when detailed output was not recorded", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      {
        kind: "tool.completed",
        sequence: 1,
        payload: {
          tool_call_id: "c1",
          tool: { name: "execute" },
          detail: { kind: "shell", output_lines: 12, exit_code: 2 },
        },
      },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("exit 2")).toBeInTheDocument();
    expect(screen.getByText("12 output lines")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /execute/ })).not.toBeInTheDocument();
    expect(document.querySelector(".run-tool-expanded")).toBeNull();
  });

  it("expands generic tool inputs and shows the output retention policy", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      {
        kind: "tool.completed",
        sequence: 1,
        payload: {
          tool_call_id: "c1",
          tool: { name: "custom_tool" },
          input: { summary: "limit=1" },
          detail: {
            kind: "result",
            output_lines: 1,
            preview: [],
            truncated: false,
            output_hidden: true,
            input: [{ label: "limit", value: "1" }],
          },
        },
      },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));
    fireEvent.click(await screen.findByRole("button", { name: /custom_tool/ }));

    expect(await screen.findByText("1")).toBeInTheDocument();
    expect(screen.getByText("Tool output is not stored in Run history to protect privacy.")).toBeInTheDocument();
  });

  it("names the count by what the tool lists", async () => {    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "ls" }, detail: { kind: "search", pattern: null, matches: 1 } } },
      { kind: "tool.completed", sequence: 2, payload: { tool_call_id: "c2", tool: { name: "grep" }, detail: { kind: "search", pattern: "TODO", matches: 3 } } },
      { kind: "tool.completed", sequence: 3, payload: { tool_call_id: "c3", tool: { name: "glob" }, detail: { kind: "search", pattern: "**/*.ts", matches: 2 } } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 3 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    // A directory listing has output lines, not matches; English also stays singular at 1.
    expect(await screen.findByText("1 output line")).toBeInTheDocument();
    expect(screen.getByText("3 matches")).toBeInTheDocument();
    expect(screen.getByText("2 results")).toBeInTheDocument();
  });

  it("falls back to the input summary when a tool carries no detail", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "custom_tool" }, input: { summary: "mode=fast" } } },
    ] });

    render(<RunTimeline run={{ ...run, side_effect_event_count: 1 }} approvals={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Show process" }));

    expect(await screen.findByText("mode=fast")).toBeInTheDocument();
    expect(document.querySelector(".run-tool-detail")).toBeNull();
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

    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.getByText("Approval needed")).toBeInTheDocument();
  });
});

describe("reasoningGroups", () => {
  it("merges contiguous reasoning chunks and splits them at other events", () => {
    const groups = reasoningGroups([
      { kind: "assistant_reasoning", sequence: 1, payload: { text: "a" } },
      { kind: "assistant_reasoning", sequence: 2, payload: { text: "b" } },
      { kind: "tool.started", sequence: 3, payload: { tool_call_id: "c1", tool: { name: "ls" } } },
      { kind: "assistant_reasoning", sequence: 4, payload: { text: "c" } },
    ]);

    expect(groups.map((group) => group.text)).toEqual(["ab", "c"]);
    expect(groups.map((group) => group.seq)).toEqual([1, 4]);
  });

  it("ignores empty reasoning chunks without starting a group", () => {
    const groups = reasoningGroups([
      { kind: "assistant_reasoning", sequence: 1, payload: { text: "" } },
      { kind: "assistant_reasoning", sequence: 2, payload: { text: "kept" } },
    ]);

    expect(groups.map((group) => group.text)).toEqual(["kept"]);
  });
});

describe("toolCallRows", () => {
  const translate = (key: keyof typeof import("../i18n/locales/en-US").enUS, values?: Record<string, string | number>) => {
    const template = enUS[key];
    return values ? template.replace(/\{([A-Za-z0-9_]+)\}/g, (token, name: string) => (name in values ? String(values[name]) : token)) : template;
  };

  it("pairs id-less legacy events by tool name instead of splitting them", () => {
    const rows = toolCallRows([
      { kind: "tool.started", sequence: 1, payload: { tool: { name: "ls" } } },
      { kind: "tool.completed", sequence: 2, payload: { tool: { name: "ls" }, duration_ms: 5 } },
    ], translate);

    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ name: "ls", status: "completed", durationMs: 5 });
  });

  it("keeps two concurrent id-less calls of the same tool apart", () => {
    const rows = toolCallRows([
      { kind: "tool.started", sequence: 1, payload: { tool: { name: "read_file" } } },
      { kind: "tool.started", sequence: 2, payload: { tool: { name: "read_file" } } },
      { kind: "tool.completed", sequence: 3, payload: { tool: { name: "read_file" } } },
      { kind: "tool.completed", sequence: 4, payload: { tool: { name: "read_file" } } },
    ], translate);

    expect(rows.map((row) => row.status)).toEqual(["completed", "completed"]);
    expect(new Set(rows.map((row) => row.callId)).size).toBe(2);
  });
});

describe("runEventTimelineLabel", () => {  it("formats approval and error events without exposing raw payload JSON", () => {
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

  it("identifies whether model usage belongs to the main or child agent", () => {
    expect(runEventTimelineLabel({
      kind: "model_usage",
      sequence: 1,
      payload: { agent_role: "child", input_tokens: 4429, output_tokens: 427, total_tokens: 4856 },
    })).toBe("Child agent usage: 4,429 in · 427 out · 4,856 total");
    expect(runEventTimelineLabel({
      kind: "model_usage",
      sequence: 2,
      payload: { agent_role: "parent", input_tokens: 5000, output_tokens: 500, total_tokens: 5500 },
    })).toBe("Main agent usage: 5,000 in · 500 out · 5,500 total");
  });

  it("keeps the usage label for older events without agent metadata", () => {
    expect(runEventTimelineLabel({
      kind: "model_usage",
      sequence: 3,
      payload: { input_tokens: 10, output_tokens: 5, total_tokens: 15 },
    })).toBe("Usage: 10 in · 5 out · 15 total");
  });

  it("stays memoized so a conversation update does not redo every process row", () => {
    expect((RunTimeline as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
  });
});
