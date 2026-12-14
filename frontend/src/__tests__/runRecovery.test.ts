import { act, render, screen, waitFor } from "@testing-library/react";
import { createElement, useReducer, useRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, CANCEL_REQUEST_TIMEOUT_MS, EVENT_STREAM_STALL_MS, type Detail, type Message, type Run, type RunEvent } from "../api";
import { appReducer, createInitialState } from "../app-state";
import { useRunLifecycle } from "../useRunLifecycle";

const runId = "run-1";
const conversationId = "conversation-1";

class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  static instances: FakeEventSource[] = [];
  readyState = FakeEventSource.OPEN;
  onerror: (() => void) | null = null;
  close = vi.fn();
  private listeners = new Map<string, ((event: { data: string }) => void)[]>();

  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }

  addEventListener(kind: string, listener: (event: { data: string }) => void) {
    this.listeners.set(kind, [...(this.listeners.get(kind) || []), listener]);
  }

  emit(kind: string, data: string) {
    for (const listener of this.listeners.get(kind) || []) listener({ data });
  }
}

describe("SSE stream robustness", () => {
  it("ignores malformed frames, keeps reconnecting on transient errors, ends only when closed", () => {
    (globalThis as unknown as { EventSource: unknown }).EventSource = FakeEventSource;
    FakeEventSource.instances = [];
    const kinds: string[] = [];
    api.events(runId, (event) => { kinds.push(event.kind); });
    const source = FakeEventSource.instances.at(-1)!;

    source.emit("assistant_delta", "not-json");
    expect(kinds).toEqual([]);

    source.readyState = FakeEventSource.CONNECTING;
    source.onerror?.();
    expect(kinds).toEqual([]);

    source.readyState = FakeEventSource.CLOSED;
    source.onerror?.();
    expect(kinds).toEqual(["end"]);
  });

  it("ends a stream that stays reconnecting after an error", () => {
    vi.useFakeTimers();
    try {
      (globalThis as unknown as { EventSource: unknown }).EventSource = FakeEventSource;
      FakeEventSource.instances = [];
      const kinds: string[] = [];
      api.events(runId, (event) => { kinds.push(event.kind); });
      const source = FakeEventSource.instances.at(-1)!;

      source.readyState = FakeEventSource.CONNECTING;
      source.onerror?.();
      expect(kinds).toEqual([]);

      vi.advanceTimersByTime(EVENT_STREAM_STALL_MS);
      expect(kinds).toEqual(["end"]);
      expect(source.close).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

const userMessage: Message = { id: "user-1", run_id: runId, role: "user", content: "Continue", state: "complete", created_at: "2026-07-29T00:00:00Z" };
const runningRun: Run = { id: runId, trigger_message_id: "user-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 };

function detail(runs: Run[]): Detail {
  return {
    conversation: { id: conversationId, project_id: "project-1", title: "Test", lifecycle_state: "active", updated_at: "2026-07-29T00:00:00Z" },
    messages: [userMessage],
    runs,
    approvals: [],
    artifacts: [],
  };
}

function Harness({ hooksRef, onToolCompleted }: { hooksRef: { current: ReturnType<typeof useRunLifecycle> | null }; onToolCompleted?: (conversationId: string, event: Extract<RunEvent, { kind: "tool.completed" }>) => void }) {
  const [state, dispatch] = useReducer(appReducer, {
    ...createInitialState(),
    selectedConversationId: conversationId,
    conversation: detail([runningRun]),
  });
  const selectedConversationIdRef = useRef<string | null>(conversationId);
  const watchedRunIdsRef = useRef(new Set<string>());
  const shouldFollowTranscriptRef = useRef(false);
  const lifecycle = useRunLifecycle({
    state,
    dispatch,
    selectedConversationIdRef,
    watchedRunIdsRef,
    shouldFollowTranscriptRef,
    refreshConversationList: vi.fn().mockResolvedValue(undefined),
    isArchivedConversation: false,
    selectedConversationActiveRunId: null,
    isCancellingSelectedRun: false,
    onToolCompleted,
  });
  hooksRef.current = lifecycle;

  return createElement(
    "div",
    null,
    createElement("span", { "data-testid": "transcript" }, state.conversation?.messages.map((message) => message.content).join("|") || ""),
    createElement("span", { "data-testid": "active" }, String(Boolean(state.activeRunIdsByConversation[conversationId]))),
    createElement("span", { "data-testid": "active-run-status" }, state.conversation?.conversation.active_run_status || ""),
    createElement("span", { "data-testid": "workspace-revision" }, String(state.workspaceRevision)),
    state.notice && createElement("span", { role: "alert" }, state.notice),
  );
}

describe("run recovery", () => {
  it("subscribes to an active run and skips replayed event sequences", async () => {
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockResolvedValue(detail([runningRun]));

    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(Harness, { hooksRef }));
    await act(async () => { hooksRef.current!.ensureRunWatched(conversationId, [runningRun]); });
    expect(eventHandler).not.toBeNull();
    expect(screen.getByTestId("active")).toHaveTextContent("true");

    await act(async () => { eventHandler!({ kind: "assistant_delta", sequence: 1, payload: { text: "Hello" } }); });
    await act(async () => { eventHandler!({ kind: "assistant_delta", sequence: 1, payload: { text: "Hello" } }); });
    expect(screen.getByTestId("transcript")).toHaveTextContent("Continue|Hello");
  });

  it("tells the preview when a finished tool call may have changed files", async () => {
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockResolvedValue(detail([runningRun]));

    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(Harness, { hooksRef }));
    await act(async () => { hooksRef.current!.ensureRunWatched(conversationId, [runningRun]); });
    expect(screen.getByTestId("workspace-revision")).toHaveTextContent("0");

    await act(async () => {
      eventHandler!({ kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "write_file" }, detail: { kind: "write", path: "a.md" } } });
    });
    expect(screen.getByTestId("workspace-revision")).toHaveTextContent("1");

    // A read cannot have moved the ground under the explorer.
    await act(async () => {
      eventHandler!({ kind: "tool.completed", sequence: 2, payload: { tool_call_id: "c2", tool: { name: "read_file" }, detail: { kind: "read", path: "a.md" } } });
    });
    expect(screen.getByTestId("workspace-revision")).toHaveTextContent("1");

    // Unclassified tools (MCP, custom) may still write, so they count.
    await act(async () => {
      eventHandler!({ kind: "tool.completed", sequence: 3, payload: { tool_call_id: "c3", tool: { name: "publish_site" } } });
    });
    expect(screen.getByTestId("workspace-revision")).toHaveTextContent("2");
  });

  it("forwards completed tool events to the desktop UI bridge", async () => {
    let eventHandler: ((event: RunEvent) => void) | null = null;
    const onToolCompleted = vi.fn();
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockResolvedValue(detail([runningRun]));

    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(Harness, { hooksRef, onToolCompleted }));
    await act(async () => { hooksRef.current!.ensureRunWatched(conversationId, [runningRun]); });
    await act(async () => {
      eventHandler!({ kind: "tool.completed", sequence: 1, payload: { tool_call_id: "call-terminal", tool: { name: "manage_terminal", source: "builtin" }, ui_action: { target: "terminal", action: "open" } } });
    });

    expect(onToolCompleted).toHaveBeenCalledWith(conversationId, expect.objectContaining({ kind: "tool.completed" }));
  });

  it("clears the active marker and notifies when the finish refresh fails", async () => {    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockRejectedValue(new Error("offline"));

    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(Harness, { hooksRef }));
    await act(async () => { hooksRef.current!.ensureRunWatched(conversationId, [runningRun]); });
    expect(screen.getByTestId("active")).toHaveTextContent("true");

    await act(async () => { eventHandler!({ kind: "end", sequence: null, payload: {} }); });
    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("false"));
    expect(screen.getByRole("alert")).toHaveTextContent("could not be refreshed");
  });

  it("clears the active status when a failed run cannot refresh its final detail", async () => {
    let eventHandler: ((event: RunEvent) => void) | null = null;
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandler = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "conversation").mockRejectedValue(new Error("offline"));

    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(Harness, { hooksRef }));
    await act(async () => { hooksRef.current!.ensureRunWatched(conversationId, [runningRun]); });

    await act(async () => {
      eventHandler!({ kind: "error", sequence: 1, payload: { code: "service_error", message: "missing executable" } });
    });

    await waitFor(() => expect(screen.getByTestId("active")).toHaveTextContent("false"));
    expect(screen.getByTestId("active-run-status")).toBeEmptyDOMElement();
    expect(screen.getByRole("alert")).toHaveTextContent("could not be refreshed");
  });

  it("keeps a completed reply and retries when the final conversation request times out", async () => {
    vi.restoreAllMocks();
    vi.useFakeTimers();
    try {
      let eventHandler: ((event: RunEvent) => void) | undefined;
      vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
        eventHandler = handler;
        return { close: vi.fn() };
      });
      const persisted = detail([{ ...runningRun, status: "succeeded" }]);
      persisted.messages.push({
        ...userMessage, id: "assistant-1", role: "assistant", content: "Complete Skill list",
      });
      const read = vi.spyOn(api, "conversation")
        .mockImplementationOnce((_id, signal) => new Promise((_resolve, reject) => {
          signal!.addEventListener("abort", () => reject(signal!.reason), { once: true });
        }))
        .mockResolvedValueOnce(persisted);

      const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
      render(createElement(Harness, { hooksRef }));
      await act(async () => { hooksRef.current!.ensureRunWatched(conversationId, [runningRun]); });
      await act(async () => {
        eventHandler!({ kind: "assistant_delta", sequence: 1, payload: { text: "Complete Skill" } });
        eventHandler!({ kind: "completed", sequence: 2, payload: {} });
      });

      expect(screen.getByTestId("active")).toHaveTextContent("false");
      expect(screen.getByTestId("active-run-status")).toBeEmptyDOMElement();
      expect(screen.getByTestId("transcript")).toHaveTextContent("Continue|Complete Skill");
      expect(read).toHaveBeenCalledTimes(1);

      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      expect(read).toHaveBeenCalledTimes(2);
      expect(screen.getByTestId("transcript")).toHaveTextContent("Continue|Complete Skill list");
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });
});

function CancelHarness({ hooksRef }: { hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } }) {
  const [state, dispatch] = useReducer(appReducer, {
    ...createInitialState(),
    selectedConversationId: conversationId,
    conversation: detail([runningRun]),
  });
  const selectedConversationIdRef = useRef<string | null>(conversationId);
  const watchedRunIdsRef = useRef(new Set<string>());
  const shouldFollowTranscriptRef = useRef(false);
  const lifecycle = useRunLifecycle({
    state,
    dispatch,
    selectedConversationIdRef,
    watchedRunIdsRef,
    shouldFollowTranscriptRef,
    refreshConversationList: vi.fn().mockResolvedValue(undefined),
    isArchivedConversation: false,
    selectedConversationActiveRunId: runId,
    isCancellingSelectedRun: state.cancellingRunIds.has(runId),
  });
  hooksRef.current = lifecycle;

  return createElement(
    "div",
    null,
    createElement("span", { "data-testid": "cancelling" }, String(state.cancellingRunIds.has(runId))),
    createElement("span", { "data-testid": "active" }, String(Boolean(state.activeRunIdsByConversation[conversationId]))),
    createElement("span", { "data-testid": "run-status" }, state.conversation?.runs[0]?.status || ""),
    createElement("span", { "data-testid": "assistant-state" }, state.conversation?.messages.find((message) => message.role === "assistant")?.state || "none"),
    state.notice && createElement("span", { role: "alert" }, state.notice),
  );
}

describe("run cancellation recovery", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("clears stopping state after a successful cancel even without an SSE end event", async () => {
    vi.spyOn(api, "cancel").mockResolvedValue(undefined);
    vi.spyOn(api, "conversation").mockResolvedValue(detail([{ ...runningRun, status: "cancelled" }]));
    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(CancelHarness, { hooksRef }));

    await act(async () => { await hooksRef.current!.cancel(); });
    expect(screen.getByTestId("cancelling")).toHaveTextContent("false");
    expect(screen.getByTestId("active")).toHaveTextContent("false");
    expect(screen.getByTestId("run-status")).toHaveTextContent("cancelled");
  });

  it("restores the stop button if cancel never returns", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "cancel").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "conversation").mockResolvedValue(detail([runningRun]));
    const hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } = { current: null };
    render(createElement(CancelHarness, { hooksRef }));

    const pending = hooksRef.current!.cancel();
    await act(async () => { vi.advanceTimersByTime(CANCEL_REQUEST_TIMEOUT_MS); await pending; });
    expect(screen.getByTestId("cancelling")).toHaveTextContent("false");
    expect(screen.getByRole("alert")).toHaveTextContent("Stop did not finish");
    vi.useRealTimers();
  });
});
