import { act, render, screen, waitFor } from "@testing-library/react";
import { createElement, useReducer, useRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { api, type Detail, type Message, type Run, type RunEvent } from "../api";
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

function Harness({ hooksRef }: { hooksRef: { current: ReturnType<typeof useRunLifecycle> | null } }) {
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
  });
  hooksRef.current = lifecycle;

  return createElement(
    "div",
    null,
    createElement("span", { "data-testid": "transcript" }, state.conversation?.messages.map((message) => message.content).join("|") || ""),
    createElement("span", { "data-testid": "active" }, String(Boolean(state.activeRunIdsByConversation[conversationId]))),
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

  it("clears the active marker and notifies when the finish refresh fails", async () => {
    let eventHandler: ((event: RunEvent) => void) | null = null;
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
});
