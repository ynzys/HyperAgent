import { act, render } from "@testing-library/react";
import { createElement, useReducer, useRef } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { appReducer, createInitialState } from "../app-state";
import { useRunLifecycle } from "../useRunLifecycle";
import type { Detail } from "../api";

vi.mock("../product", async (original) => ({ ...await original<object>(), IS_WEB_MODE: true }));
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); });

it("does not open a stream when send resolves after unmount", async () => {
  vi.useFakeTimers();
  let resolveSend!: (value: unknown) => void;
  vi.spyOn(api, "send").mockReturnValue(new Promise((resolve) => { resolveSend = resolve; }) as never);
  const close = vi.fn();
  const events = vi.spyOn(api, "events").mockReturnValue({ close });
  let send!: (content: string) => Promise<void>;
  function Harness() {
    const [state, dispatch] = useReducer(appReducer, {
      ...createInitialState(), selectedConversationId: "c1",
      conversation: { conversation: { id: "c1", project_id: "p1", title: "Audit", lifecycle_state: "active", updated_at: "now" }, messages: [], runs: [], approvals: [], artifacts: [] },
    });
    const hook = useRunLifecycle({ state, dispatch, selectedConversationIdRef: useRef<string | null>("c1"), watchedRunIdsRef: useRef(new Set<string>()), shouldFollowTranscriptRef: useRef(false), refreshConversationList: async () => {}, isArchivedConversation: false, selectedConversationActiveRunId: null, isCancellingSelectedRun: false });
    send = hook.send;
    return null;
  }
  const view = render(createElement(Harness));
  let pending!: Promise<void>;
  act(() => { pending = send("audit"); });
  view.unmount();
  await act(async () => {
    resolveSend({ message: { id: "m1", role: "user", content: "audit", state: "complete", created_at: "now" }, run: { id: "r1", status: "running" }, queued: false });
    await pending;
  });
  expect(events).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
});

it("does a fresh Web detail read when polling discovers a terminal Run", async () => {
  vi.useFakeTimers();
  const run = { id: "r1", trigger_message_id: "m1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 } as const;
  const user = { id: "m1", run_id: run.id, role: "user", content: "write", state: "complete", created_at: "now" } as const;
  const interjection = { id: "i1", run_id: "source-run", interjection_run_id: run.id, role: "user", content: "report", state: "complete", created_at: "later", queue_state: "claimed" } as const;
  const makeDetail = (queueState: "claimed" | "applied"): Detail => ({
    conversation: { id: "c1", project_id: "p1", title: "Audit", lifecycle_state: "active", updated_at: "now" },
    messages: [user, { ...interjection, run_id: queueState === "applied" ? run.id : interjection.run_id, queue_state: queueState }],
    runs: [{ ...run, status: "succeeded" }],
    approvals: [], artifacts: [],
  });
  const conversation = vi.spyOn(api, "conversation")
    .mockResolvedValueOnce(makeDetail("claimed"))
    .mockResolvedValueOnce(makeDetail("applied"));
  vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
  const latestState = { current: createInitialState() };
  let ensureRunWatched!: (conversationId: string, runs: typeof run[]) => void;
  function Harness() {
    const [state, dispatch] = useReducer(appReducer, {
      ...createInitialState(), selectedConversationId: "c1",
      conversation: makeDetail("claimed"),
    });
    latestState.current = state;
    const hook = useRunLifecycle({ state, dispatch, selectedConversationIdRef: useRef<string | null>("c1"), watchedRunIdsRef: useRef(new Set<string>()), shouldFollowTranscriptRef: useRef(false), refreshConversationList: async () => {}, isArchivedConversation: false, selectedConversationActiveRunId: null, isCancellingSelectedRun: false });
    ensureRunWatched = hook.ensureRunWatched;
    return null;
  }

  render(createElement(Harness));
  act(() => ensureRunWatched("c1", [run]));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(750);
  });

  expect(conversation).toHaveBeenCalledTimes(2);
  expect(latestState.current.conversation?.messages.find((message) => message.id === interjection.id)).toMatchObject({
    run_id: run.id,
    queue_state: "applied",
  });
});
