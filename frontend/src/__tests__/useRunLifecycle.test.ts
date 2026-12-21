import { act, render, screen, waitFor } from "@testing-library/react";
import { createElement, useReducer, useRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { api, type Approval, type Detail, type Message, type Run, type RunEvent } from "../api";
import { appReducer, createInitialState } from "../app-state";
import { approvalFromEventPayload, mergeRefreshedConversationMessages, runAnchorMessageId, syncPersistedAssistantRun, upsertApproval, useRunLifecycle } from "../useRunLifecycle";

const runId = "run-1";
const user: Message = { id: "user-1", run_id: runId, role: "user", content: "Continue", state: "complete", created_at: "2026-07-29T00:00:00Z" };

describe("runAnchorMessageId", () => {
  it("keeps interjection messages from moving the Run away from its trigger", () => {
    const interjection: Message = {
      id: "interjection-1",
      run_id: runId,
      role: "user",
      content: "One more detail",
      state: "complete",
      created_at: "2026-07-29T00:00:01Z",
      queue_state: "pending",
    };
    const run: Run = {
      id: runId,
      status: "running",
      trigger_message_id: user.id,
      sequence: 1,
      capability_summary: null,
      side_effect_event_count: 0,
    };

    expect(runAnchorMessageId(run, [user, interjection])).toBe(user.id);
  });

  it("keeps legacy multi-message Runs anchored to their last ordinary input", () => {
    const continuation: Message = {
      id: "user-2",
      run_id: runId,
      role: "user",
      content: "A queued clarification",
      state: "complete",
      created_at: "2026-07-29T00:00:01Z",
    };
    const interjection: Message = {
      id: "interjection-1",
      run_id: runId,
      role: "user",
      content: "One more detail",
      state: "complete",
      created_at: "2026-07-29T00:00:02Z",
      queue_state: "pending",
    };
    const run: Run = {
      id: runId,
      status: "running",
      trigger_message_id: user.id,
      sequence: 1,
      capability_summary: null,
      side_effect_event_count: 0,
    };

    expect(runAnchorMessageId(run, [user, continuation, interjection])).toBe(continuation.id);
  });
});

describe("Web live reply recovery", () => {
  it("merges newly received user messages without removing the local stream", () => {
    const current: Detail = {
      conversation: { id: "c1", project_id: "p1", title: "Chat", lifecycle_state: "active", updated_at: "now" },
      messages: [user, { id: "stream", run_id: runId, role: "assistant", content: "Reply in progress", state: "streaming", created_at: "now" }],
      approvals: [], artifacts: [], runs: [],
    };
    const received: Message = {
      id: "remote-interjection",
      run_id: runId,
      interjection_run_id: runId,
      role: "user",
      content: "Please add this detail",
      state: "complete",
      created_at: "later",
      queue_state: "pending",
    };
    const refreshed: Detail = { ...current, messages: [user, received] };

    const merged = mergeRefreshedConversationMessages(current, refreshed);

    expect(merged.messages).toEqual([user, current.messages[1], received]);
  });

  it("merges persisted assistant deltas into the active transcript without losing newer text", () => {
    const interjection: Message = {
      id: "interjection-1",
      run_id: runId,
      interjection_run_id: runId,
      role: "user",
      content: "One more detail",
      state: "complete",
      created_at: "now",
      queue_state: "pending",
    };
    const current: Detail = {
      conversation: { id: "c1", project_id: "p1", title: "Chat", lifecycle_state: "active", updated_at: "now" },
      messages: [user, interjection, { id: `stream-${runId}`, run_id: runId, role: "assistant", content: "Hello, newer", state: "streaming", created_at: "now" }],
      approvals: [], artifacts: [], runs: [{ id: runId, status: "running", trigger_message_id: user.id, sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
    };
    const refreshed: Detail = {
      ...current,
      messages: [
        user,
        { ...interjection, run_id: "next-run", interjection_run_id: "failed-run", queue_state: "failed" },
        { id: "assistant-1", run_id: runId, role: "assistant", content: "Hello", state: "streaming", created_at: "now" },
      ],
    };

    const merged = syncPersistedAssistantRun(current, refreshed, runId);
    expect(merged?.messages.filter((message) => message.role === "assistant")).toEqual([
      expect.objectContaining({ id: "assistant-1", content: "Hello, newer", state: "streaming" }),
    ]);
    expect(merged?.messages[1]).toMatchObject({ run_id: "next-run", interjection_run_id: "failed-run", queue_state: "failed" });
  });

  it("reconciles the final applied state by message ID when the live run owner was stale", () => {
    const interjection: Message = {
      id: "interjection-1",
      run_id: "source-run",
      interjection_run_id: runId,
      role: "user",
      content: "Please include the update",
      state: "complete",
      created_at: "now",
      queue_state: "claimed",
    };
    const current: Detail = {
      conversation: { id: "c1", project_id: "p1", title: "Chat", lifecycle_state: "active", updated_at: "now" },
      messages: [user, interjection],
      approvals: [], artifacts: [], runs: [{ id: runId, status: "running", trigger_message_id: user.id, sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
    };
    const refreshed: Detail = {
      ...current,
      messages: [user, { ...interjection, run_id: runId, queue_state: "applied" }],
    };

    expect(syncPersistedAssistantRun(current, refreshed, runId).messages[1]).toMatchObject({
      run_id: runId,
      interjection_run_id: runId,
      queue_state: "applied",
    });
  });

  it("does not pull a failed or independent queued message into a finished Run", () => {
    const failed: Message = { id: "failed", run_id: "next-run", interjection_run_id: "old-run", role: "user", content: "Failed", state: "complete", created_at: "now", queue_state: "failed" };
    const queued: Message = { id: "queued", run_id: "next-run", role: "user", content: "Next task", state: "complete", created_at: "later", queue_state: "queued" };
    const current: Detail = {
      conversation: { id: "c1", project_id: "p1", title: "Chat", lifecycle_state: "active", updated_at: "now" },
      messages: [user, failed], approvals: [], artifacts: [],
      runs: [{ id: runId, status: "running", trigger_message_id: user.id, sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
    };
    const refreshed: Detail = { ...current, messages: [user, failed, queued] };

    const merged = syncPersistedAssistantRun(current, refreshed, runId);

    expect(merged.messages).not.toContainEqual(expect.objectContaining({ id: "queued" }));
    expect(merged.messages[1]).toMatchObject({ id: "failed", queue_state: "failed" });
  });
});

describe("approval SSE events", () => {
  const approval: Approval = {
    id: "approval-1",
    run_id: runId,
    status: "pending",
    action_kind: "deepagents.tool-interrupt",
    action_payload: { tools: [{ name: "read_file" }] },
    requested_at: "2026-07-29T00:00:01Z",
  };

  it("accepts a complete approval record from the event payload", () => {
    expect(approvalFromEventPayload({ approval })).toEqual({ ...approval, decision: null, decided_at: null });
  });

  it("rejects incomplete approval event payloads", () => {
    expect(approvalFromEventPayload({ approval: { id: approval.id } })).toBeNull();
  });

  it("accepts the legacy approval-required event payload", () => {
    const legacy = approvalFromEventPayload(
      { approval_id: approval.id, action: approval.action_kind, tools: approval.action_payload.tools },
      runId,
      "approval_required",
    );

    expect(legacy).toMatchObject({
      id: approval.id,
      run_id: runId,
      status: "pending",
      action_kind: approval.action_kind,
      action_payload: approval.action_payload,
    });
  });

  it("accepts the stable approval event contract without a nested approval record", () => {
    const stable = approvalFromEventPayload({
      version: "run_event.v1",
      run_id: runId,
      approval_id: approval.id,
      action_kind: approval.action_kind,
      status: "approved",
      decision: "approve",
      tools: [{ index: 1, name: "read_file", summary: "read_file path=/README.md" }],
    });

    expect(stable).toMatchObject({
      id: approval.id,
      run_id: runId,
      status: "approved",
      action_kind: approval.action_kind,
      decision: "approve",
      action_payload: {
        tool_summaries: [{ index: 1, name: "read_file", summary: "read_file path=/README.md" }],
      },
    });
  });

  it("upserts replayed and resolved approval events", () => {
    const replayed = upsertApproval([approval], approval);
    expect(replayed).toEqual([approval]);

    const resolved: Approval = { ...approval, status: "approved", decision: "approve", decided_at: "2026-07-29T00:00:02Z" };
    expect(upsertApproval(replayed, resolved)).toEqual([resolved]);
  });
});

function ApprovalLifecycleHarness({ sendRef }: { sendRef: { current: ((content: string) => Promise<void>) | null } }) {
  const [state, dispatch] = useReducer(appReducer, {
    ...createInitialState(),
    selectedConversationId: "conversation-1",
    conversation: {
      conversation: { id: "conversation-1", project_id: "project-1", title: "Test", lifecycle_state: "active", updated_at: "2026-07-29T00:00:00Z" },
      messages: [],
      runs: [],
      approvals: [],
      artifacts: [],
    } satisfies Detail,
  });
  const selectedConversationIdRef = useRef<string | null>("conversation-1");
  const watchedRunIdsRef = useRef(new Set<string>());
  const shouldFollowTranscriptRef = useRef(false);
  const { send } = useRunLifecycle({
    state,
    dispatch,
    selectedConversationIdRef,
    watchedRunIdsRef,
    shouldFollowTranscriptRef,
    refreshConversationList: vi.fn().mockResolvedValue(undefined),
    isArchivedConversation: false,
    selectedConversationActiveRunId: null,
    isCancellingSelectedRun: false,
  });
  sendRef.current = send;

  return createElement(
    "div",
    null,
    ...(state.conversation?.runs.map((item) => createElement("span", { key: item.id }, `${item.id}:side-effects:${item.side_effect_event_count}`)) || []),
    ...(state.conversation?.runs.map((item) => createElement("span", { key: `${item.id}-status` }, `${item.id}:${item.status}`)) || []),
    ...(state.conversation?.messages.filter((item) => item.role === "assistant").map((item) => createElement("span", { key: item.id }, `${item.id}:${item.state}`)) || []),
    ...(state.conversation?.approvals.map((item) => createElement("span", { key: item.id }, `${item.id}:${item.status}`)) || []),
    state.notice && createElement("span", { role: "alert" }, state.notice),
  );
}

describe("approval lifecycle recovery", () => {
  it("localizes application-owned run errors by stable code and preserves unknown details", async () => {
    const sendRef: { current: ((content: string) => Promise<void>) | null } = { current: null };
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-1", run_id: runId, role: "user", content: "Run", state: "complete", created_at: "2026-07-29T00:00:00Z" },
      run: { id: runId, trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    });
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockResolvedValue({
      conversation: { id: "conversation-1", project_id: "project-1", title: "Test", lifecycle_state: "active", updated_at: "2026-07-29T00:00:00Z" },
      messages: [], runs: [], approvals: [], artifacts: [],
    });

    render(createElement(ApprovalLifecycleHarness, { sendRef }));
    await act(async () => { await sendRef.current!("Run"); });

    await act(async () => {
      eventHandler!({ kind: "error", sequence: 1, payload: { code: "model_not_configured", message: "Set OPENAI_API_KEY to run GPT." } });
    });
    expect(screen.getByRole("alert")).toHaveTextContent("The model is not configured. Set OPENAI_API_KEY to run GPT.");

  });

  it("marks an active run as side-effectful when a tool event arrives", async () => {
    const sendRef: { current: ((content: string) => Promise<void>) | null } = { current: null };
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-1", run_id: runId, role: "user", content: "Read the file", state: "complete", created_at: "2026-07-29T00:00:00Z" },
      run: { id: runId, trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    });
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });

    render(createElement(ApprovalLifecycleHarness, { sendRef }));
    await act(async () => { await sendRef.current!("Read the file"); });
    expect(await screen.findByText("run-1:side-effects:0")).toBeInTheDocument();

    await act(async () => {
      eventHandler!({
        kind: "tool.started",
        sequence: 1,
        payload: { run_id: runId, tool_call_id: "tool-call-1", tool: { name: "read_file" }, input: { summary: "path=README.md" } },
      });
    });

    expect(await screen.findByText("run-1:side-effects:1")).toBeInTheDocument();
  });

  it("keeps the approval available when the detail refresh fails", async () => {
    const approval: Approval = {
      id: "approval-1",
      run_id: runId,
      status: "pending",
      action_kind: "deepagents.tool-interrupt",
      action_payload: { tools: [{ name: "read_file" }] },
      requested_at: "2026-07-29T00:00:01Z",
    };
    const sendRef: { current: ((content: string) => Promise<void>) | null } = { current: null };
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-1", run_id: runId, role: "user", content: "Read the file", state: "complete", created_at: "2026-07-29T00:00:00Z" },
      run: { id: runId, trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    });
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockRejectedValue(new Error("offline"));

    render(createElement(ApprovalLifecycleHarness, { sendRef }));
    await act(async () => { await sendRef.current!("Read the file"); });
    await waitFor(() => expect(eventHandler).not.toBeNull());
    await act(async () => { eventHandler!({ kind: "approval_required", sequence: 1, payload: { approval } }); });

    expect(await screen.findByText("approval-1:pending")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("You can still approve or reject it.");
  });

  it("reconciles a missed approval resolution from persisted state on native clients", async () => {
    vi.useFakeTimers();
    const approval: Approval = {
      id: "approval-1",
      run_id: runId,
      status: "pending",
      action_kind: "deepagents.tool-interrupt",
      action_payload: { tools: [{ name: "read_file" }] },
      requested_at: "2026-07-29T00:00:01Z",
    };
    const resolved: Approval = { ...approval, status: "approved", decision: "approve", decided_at: "2026-07-29T00:00:02Z" };
    const currentRun = { id: runId, trigger_message_id: user.id, status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 };
    const detail = (item: Approval): Detail => ({
      conversation: { id: "conversation-1", project_id: "project-1", title: "Test", lifecycle_state: "active", updated_at: "2026-07-29T00:00:00Z", active_run_status: "running" },
      messages: [user],
      runs: [currentRun],
      approvals: [item],
      artifacts: [],
    });
    const sendRef: { current: ((content: string) => Promise<void>) | null } = { current: null };
    let eventHandler: ((event: RunEvent) => void) | null = null;
    try {
      vi.spyOn(api, "send").mockResolvedValue({ message: user, run: currentRun, queued: false });
      vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
        eventHandler = handler;
        return { close: vi.fn() };
      });
      let conversationReads = 0;
      const conversationSpy = vi.spyOn(api, "conversation").mockImplementation(async () => {
        conversationReads++;
        return conversationReads <= 2 ? detail(approval) : detail(resolved);
      });

      render(createElement(ApprovalLifecycleHarness, { sendRef }));
      await act(async () => { await sendRef.current!("Read the file"); });
      await act(async () => {
        eventHandler!({ kind: "approval_required", sequence: 1, payload: { approval } });
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(conversationSpy.mock.calls.length).toBeGreaterThanOrEqual(2);
      expect(screen.getByText("approval-1:pending")).toBeInTheDocument();

      await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
      expect(screen.getByText("approval-1:approved")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not let an older detail refresh overwrite a resolved approval", async () => {
    const approval: Approval = {
      id: "approval-1",
      run_id: runId,
      status: "pending",
      action_kind: "deepagents.tool-interrupt",
      action_payload: { tools: [{ name: "read_file" }] },
      requested_at: "2026-07-29T00:00:01Z",
    };
    const resolved: Approval = { ...approval, status: "approved", decision: "approve", decided_at: "2026-07-29T00:00:02Z" };
    const sendRef: { current: ((content: string) => Promise<void>) | null } = { current: null };
    let eventHandler: ((event: RunEvent) => void) | null = null;
    let resolveFirstRefresh: ((detail: Detail) => void) | null = null;
    let resolveSecondRefresh: ((detail: Detail) => void) | null = null;
    const detail = (item: Approval): Detail => ({
      conversation: { id: "conversation-1", project_id: "project-1", title: "Test", lifecycle_state: "active", updated_at: "2026-07-29T00:00:00Z" },
      messages: [],
      runs: [],
      approvals: [item],
      artifacts: [],
    });
    vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-1", run_id: runId, role: "user", content: "Read the file", state: "complete", created_at: "2026-07-29T00:00:00Z" },
      run: { id: runId, trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    });
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation")
      .mockImplementationOnce(() => new Promise<Detail>((resolve) => { resolveFirstRefresh = resolve; }))
      .mockImplementationOnce(() => new Promise<Detail>((resolve) => { resolveSecondRefresh = resolve; }));

    render(createElement(ApprovalLifecycleHarness, { sendRef }));
    await act(async () => { await sendRef.current!("Read the file"); });
    await waitFor(() => expect(eventHandler).not.toBeNull());
    await act(async () => { eventHandler!({ kind: "approval_required", sequence: 1, payload: { approval } }); });
    await act(async () => { eventHandler!({ kind: "approval_resolved", sequence: 2, payload: { approval: resolved } }); });
    await act(async () => { resolveSecondRefresh!(detail(resolved)); });
    expect(await screen.findByText("approval-1:approved")).toBeInTheDocument();

    await act(async () => { resolveFirstRefresh!(detail(approval)); });
    expect(screen.getByText("approval-1:approved")).toBeInTheDocument();
  });

  it("stops the thinking placeholder when approval is required even if refresh fails", async () => {
    const approval: Approval = {
      id: "approval-1",
      run_id: runId,
      status: "pending",
      action_kind: "deepagents.tool-interrupt",
      action_payload: { tools: [{ name: "read_file" }] },
      requested_at: "2026-07-29T00:00:01Z",
    };
    const sendRef: { current: ((content: string) => Promise<void>) | null } = { current: null };
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-1", run_id: runId, role: "user", content: "Read the file", state: "complete", created_at: "2026-07-29T00:00:00Z" },
      run: { id: runId, trigger_message_id: "message-1", status: "resolving", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    });
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockRejectedValue(new Error("offline"));

    render(createElement(ApprovalLifecycleHarness, { sendRef }));
    await act(async () => { await sendRef.current!("Read the file"); });
    await waitFor(() => expect(eventHandler).not.toBeNull());
    await act(async () => { eventHandler!({ kind: "assistant_delta", sequence: 1, payload: { text: "\n\n" } }); });
    expect(await screen.findByText("stream-run-1:streaming")).toBeInTheDocument();
    await act(async () => { eventHandler!({ kind: "approval_required", sequence: 2, payload: { approval } }); });

    expect(await screen.findByText("stream-run-1:complete")).toBeInTheDocument();
    expect(screen.getByText("run-1:waiting_approval")).toBeInTheDocument();
    expect(screen.getByText("approval-1:pending")).toBeInTheDocument();
  });
});
