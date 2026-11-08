import { act, renderHook } from "@testing-library/react";
import { useReducer, useRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { api, type Detail, type RunEvent } from "../api";
import { appReducer, createInitialState, type AppState } from "../app-state";
import { useRunLifecycle } from "../useRunLifecycle";

function progressState(status = "resolving") {
  const conversation = { id: "c1", project_id: "p1", title: "Chat", lifecycle_state: "active" as const, updated_at: "now", active_run_status: status };
  return {
    ...createInitialState(), selectedConversationId: "c1", activeRunIdsByConversation: { c1: "r1" },
    conversations: [conversation], conversationLists: { p1: { active: [conversation] } },
    conversation: { conversation, messages: [], approvals: [], artifacts: [], runs: [{ id: "r1", status, trigger_message_id: "m1", sequence: 1, capability_summary: null, side_effect_event_count: 0 }] } satisfies Detail,
  };
}

function useProgressHarness(initial: ReturnType<typeof progressState>) {
  const [state, dispatch] = useReducer(appReducer, initial);
  const lifecycle = useRunLifecycle({ state, dispatch, selectedConversationIdRef: useRef<string | null>("c1"), watchedRunIdsRef: useRef(new Set<string>()), shouldFollowTranscriptRef: useRef(false), refreshConversationList: vi.fn().mockResolvedValue(undefined), isArchivedConversation: false, selectedConversationActiveRunId: "r1", isCancellingSelectedRun: false });
  return { state, dispatch, ...lifecycle };
}

function setup(initial = progressState()) {
  let emit!: (event: RunEvent) => void;
  vi.spyOn(api, "events").mockImplementation((_id, handler) => { emit = handler; return { close: vi.fn() }; });
  const hook = renderHook(() => useProgressHarness(initial));
  act(() => hook.result.current.ensureRunWatched("c1", initial.conversation.runs));
  return { ...hook, emit: (event: RunEvent) => act(() => emit(event)) };
}

function expectRunning(state: AppState) {
  expect(state.conversation?.runs[0].status).toBe("running");
  expect(state.conversation?.conversation.active_run_status).toBe("running");
  expect(state.conversations[0].active_run_status).toBe("running");
  expect(state.conversationLists.p1.active?.[0].active_run_status).toBe("running");
}

describe("live run progress", () => {
  it.each(["run.status", "assistant_delta", "assistant_reasoning"] as const)("advances startup from %s without waiting for end", (kind) => {
    const { result, emit } = setup();
    emit({ kind, sequence: 1, payload: kind === "run.status" ? { run_id: "r1", status: "running" } : { text: "hello" } } as RunEvent);
    expectRunning(result.current.state);
    expect(result.current.state.conversation?.messages.length).toBe(kind === "assistant_delta" ? 1 : 0);
  });

  it("does not rebuild state for repeated running progress", () => {
    const { result, emit } = setup(progressState("running"));
    const previous = result.current.state;
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "more" } });
    expect(result.current.state).toBe(previous);
  });

  it.each(["waiting_approval", "succeeded", "failed", "cancelled", "interrupted"])("does not resurrect %s", (status) => {
    const { result, emit } = setup();
    act(() => result.current.dispatch({ type: "SET_CONVERSATION", value: progressState(status).conversation }));
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "late" } });
    expect(result.current.state.conversation?.runs[0].status).toBe(status);
    expect(result.current.state.conversations[0].active_run_status).toBe("resolving");
  });

  it("ignores old run events after another run takes ownership", () => {
    const { result, emit } = setup();
    act(() => result.current.dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: "c1", runId: "r2", active: true }));
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "late" } });
    expect(result.current.state.conversation?.runs[0].status).toBe("resolving");
    expect(result.current.state.conversations[0].active_run_status).toBe("resolving");
  });

  it("ignores mismatched status payloads and replayed sequence numbers", () => {
    const { result, emit } = setup();
    emit({ kind: "run.status", sequence: 2, payload: { run_id: "r2", status: "running" } } as RunEvent);
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "replay" } });
    expect(result.current.state.conversation?.runs[0].status).toBe("resolving");
    emit({ kind: "assistant_reasoning", sequence: 3, payload: { text: "new" } });
    expectRunning(result.current.state);
  });

  it.each(["queued", "resuming"])("advances %s before tool execution", (status) => {
    const { result, emit } = setup(progressState(status));
    emit({ kind: "run.status", sequence: 1, payload: { run_id: "r1", status: "running" } });
    emit({ kind: "tool.started", sequence: 2, payload: { tool: { name: "read_file" } } });
    expectRunning(result.current.state);
    expect(result.current.state.conversation?.runs[0].side_effect_event_count).toBe(1);
  });

  it("updates background list caches without changing the selected conversation", () => {
    const { result, emit } = setup();
    act(() => result.current.dispatch({ type: "SET_CONVERSATION", value: {
      ...progressState().conversation, conversation: { ...progressState().conversation.conversation, id: "c2" },
    } }));
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "thinking" } });
    expect(result.current.state.conversation?.conversation.id).toBe("c2");
    expect(result.current.state.conversation?.runs[0].status).toBe("resolving");
    expect(result.current.state.conversations[0].active_run_status).toBe("running");
    expect(result.current.state.conversationLists.p1.active?.[0].active_run_status).toBe("running");
  });

  it("does not advance after a terminal event while the final refresh is pending", () => {
    vi.spyOn(api, "conversation").mockReturnValue(new Promise(() => {}));
    const { result, emit } = setup();
    emit({ kind: "completed", sequence: 1, payload: {} });
    emit({ kind: "assistant_reasoning", sequence: 2, payload: { text: "late" } });
    expect(result.current.state.conversation?.runs[0].status).toBe("succeeded");
  });

  it("respects a pending approval even before the run status catches up", () => {
    const { result, emit } = setup();
    act(() => result.current.dispatch({ type: "SET_CONVERSATION", value: {
      ...progressState().conversation, approvals: [{ id: "a1", run_id: "r1", status: "pending", action_kind: "tool", action_payload: {}, requested_at: "now" }],
    } }));
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "late" } });
    expect(result.current.state.conversation?.runs[0].status).toBe("resolving");
  });

  it("ignores empty fallback deltas", () => {
    const { result, emit } = setup();
    emit({ kind: "assistant_reasoning", sequence: 1, payload: { text: "" } });
    expect(result.current.state.conversation?.runs[0].status).toBe("resolving");
  });

  it("preserves waiting approval after reconnect replay", () => {
    const { result, emit } = setup(progressState("waiting_approval"));
    emit({ kind: "run.status", sequence: 1, payload: { run_id: "r1", status: "running" } } as RunEvent);
    emit({ kind: "assistant_delta", sequence: 2, payload: { text: "old" } });
    expect(result.current.state.conversation?.runs[0].status).toBe("waiting_approval");
    expect(result.current.state.conversations[0].active_run_status).toBe("waiting_approval");
  });
});
