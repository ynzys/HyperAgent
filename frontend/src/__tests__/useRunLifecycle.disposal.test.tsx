import { act, render } from "@testing-library/react";
import { createElement, useReducer, useRef } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { appReducer, createInitialState } from "../app-state";
import { useRunLifecycle } from "../useRunLifecycle";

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