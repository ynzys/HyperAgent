import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Conversation, type Detail, type RunEvent, type SendResult } from "../api";
import { useConversationChat } from "../useConversationChat";

vi.mock("../product", async (original) => ({ ...await original<object>(), IS_WEB_MODE: true }));

const chat = { id: "c1", project_id: "p1", title: "Chat", lifecycle_state: "active", updated_at: "now" } as Conversation;
const other = { ...chat, id: "c2" };
const user = { id: "u1", role: "user", run_id: "r1", content: "Question", state: "complete", created_at: "now" } as const;
const run = { id: "r1", trigger_message_id: "u1", sequence: 1, status: "running", capability_summary: null, side_effect_event_count: 0 };
const detail = (conversation = chat): Detail => ({ conversation, messages: [], runs: [], approvals: [], artifacts: [] });
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); vi.restoreAllMocks(); });

describe("shared conversation lifecycle on mobile", () => {
  it("recovers waiting approvals through HTTP while SSE remains silent and recovers a remote decision", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    const read = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const send = vi.spyOn(api, "send");
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    const approval = { id: "lost-approval", run_id: run.id, status: "pending", action_kind: "tool", action_payload: {}, requested_at: "now" } as const;
    read.mockResolvedValue({ ...detail(), messages: [user], runs: [{ ...run, status: "waiting_approval" }], approvals: [approval] });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.detail?.approvals).toEqual([approval]);
    expect(result.current.detail?.runs[0].status).toBe("waiting_approval");
    expect(result.current.detail?.conversation.active_run_status).toBe("waiting_approval");
    expect(result.current.running).toBe(true);
    read.mockResolvedValue({ ...detail(), messages: [user], runs: [{ ...run, status: "resuming" }], approvals: [{ ...approval, status: "approved", decision: "approve" }] });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.detail?.approvals[0].status).toBe("approved");
    expect(result.current.detail?.runs[0].status).toBe("resuming");
    expect(send).not.toHaveBeenCalled();
  });

  it("does not let a recovery snapshot roll back a newer approval decision or streamed text", async () => {
    vi.useFakeTimers();
    let emit!: (event: RunEvent) => void;
    vi.spyOn(api, "events").mockImplementation((_id, handler) => { emit = handler; return { close: vi.fn() }; });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    const approval = { id: "approval1", run_id: run.id, status: "pending", action_kind: "tool", action_payload: {}, requested_at: "now" } as const;
    const initial = { ...detail(), messages: [user], runs: [{ ...run, status: "waiting_approval" }], approvals: [approval] };
    const read = vi.spyOn(api, "conversation").mockResolvedValue(initial);
    vi.spyOn(api, "decideApproval").mockResolvedValue({ approval: { ...approval, status: "approved", decision: "approve" }, run: { ...run, status: "resuming" } });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    const stale = deferred<Detail>();
    read.mockReturnValueOnce(stale.promise).mockResolvedValue({ ...initial, runs: [{ ...run, status: "resuming" }], approvals: [{ ...approval, status: "approved" }] });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    await act(async () => { await result.current.decideApproval(approval.id, "approve"); });
    act(() => emit({ kind: "assistant_delta", sequence: 10, payload: { text: "New live reply" } }));
    await act(async () => { stale.resolve(initial); });
    expect(result.current.detail?.approvals[0].status).toBe("approved");
    expect(result.current.detail?.runs[0].status).toBe("running");
    expect(result.current.detail?.messages.at(-1)?.content).toBe("New live reply");
  });

  it("never reopens an approved action when a later recovery read still reports it pending", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    const approval = { id: "approval1", run_id: run.id, status: "pending", action_kind: "tool", action_payload: {}, requested_at: "now" } as const;
    const initial = { ...detail(), messages: [user], runs: [{ ...run, status: "waiting_approval" }], approvals: [approval] };
    vi.spyOn(api, "conversation").mockResolvedValue(initial);
    vi.spyOn(api, "decideApproval").mockResolvedValue({ approval: { ...approval, status: "approved", decision: "approve" }, run: { ...run, status: "resuming" } });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    await act(async () => { await result.current.decideApproval(approval.id, "approve"); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(result.current.detail?.approvals[0].status).toBe("approved");
    expect(result.current.detail?.runs[0].status).toBe("resuming");
    expect(result.current.detail?.conversation.active_run_status).toBe("resuming");
  });

  it("applies an approval decision once and resumes the shared run state", async () => {
    const approval = { id: "approval1", run_id: "r1", status: "pending", action_payload: {} } as Detail["approvals"][number];
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), runs: [{ ...run, status: "waiting_approval" }], approvals: [approval] });
    const pending = deferred<Awaited<ReturnType<typeof api.decideApproval>>>();
    const decide = vi.spyOn(api, "decideApproval").mockReturnValue(pending.promise);
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    let deciding!: Promise<void>;
    act(() => { deciding = result.current.decideApproval("approval1", "approve"); });
    expect(result.current.decidingApprovalId).toBe("approval1");
    await act(async () => { await result.current.decideApproval("approval1", "approve"); });
    await act(async () => { pending.resolve({ approval: { ...approval, status: "approved" }, run: { ...run, status: "resuming" } }); await deciding; });
    expect(decide).toHaveBeenCalledOnce();
    expect(result.current.detail?.approvals[0].status).toBe("approved");
    expect(result.current.detail?.runs[0].status).toBe("resuming");
    expect(result.current.decidingApprovalId).toBeNull();
  });

  it("ignores an approval result after the account changes", async () => {
    const approval = { id: "approval1", run_id: "r1", status: "pending", action_payload: {} } as Detail["approvals"][number];
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), runs: [{ ...run, status: "waiting_approval" }], approvals: [approval] });
    const pending = deferred<Awaited<ReturnType<typeof api.decideApproval>>>();
    vi.spyOn(api, "decideApproval").mockReturnValue(pending.promise);
    const { result, rerender } = renderHook(({ account }) => useConversationChat(account, "p1"), { initialProps: { account: "a1" } });
    await act(async () => { await result.current.selectConversation(chat); });
    let deciding!: Promise<void>;
    act(() => { deciding = result.current.decideApproval("approval1", "approve"); });
    rerender({ account: "a2" });
    await act(async () => { pending.resolve({ approval: { ...approval, status: "approved" }, run }); await deciding; });
    expect(result.current.detail).toBeNull();
    expect(result.current.decidingApprovalId).toBeNull();
    expect(result.current.running).toBe(false);
  });

  it("detects a hanging LAN request while cellular keeps the phone online and recovers without resending", async () => {
    vi.useFakeTimers();
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const send = vi.spyOn(api, "send");
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    let aborted = false;
    conversation.mockImplementation((_id, signal) => new Promise((_resolve, reject) => {
      signal?.addEventListener("abort", () => { aborted = true; reject(new DOMException("Aborted", "AbortError")); }, { once: true });
    }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5_750); });
    expect(aborted).toBe(true);
    expect(result.current.connectionStatus).toBe("offline");
    expect(result.current.running).toBe(true);
    expect(result.current.detail?.messages).toEqual([user]);
    conversation.mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.connectionStatus).toBeNull();
    expect(send).not.toHaveBeenCalled();
  });

  it("reports disconnection, waits for synchronization, and never resends the message", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const send = vi.spyOn(api, "send");
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    act(() => window.dispatchEvent(new Event("offline")));
    expect(result.current.connectionStatus).toBe("offline");
    expect(result.current.detail?.messages).toEqual([user]);
    const sync = deferred<Detail>();
    conversation.mockReturnValue(sync.promise);
    act(() => window.dispatchEvent(new Event("online")));
    expect(result.current.connectionStatus).toBe("syncing");
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.connectionStatus).toBe("syncing");
    await act(async () => { sync.resolve({ ...detail(), messages: [user], runs: [run] }); });
    expect(result.current.connectionStatus).toBeNull();
    expect(send).not.toHaveBeenCalled();
  });

  it("reports backend connectivity failures even when the system claims to be online", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    conversation.mockRejectedValue(new TypeError("Failed to fetch"));
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.connectionStatus).toBe("offline");
    expect(result.current.running).toBe(true);
    conversation.mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.connectionStatus).toBeNull();
  });

  it("continues watching after a transport end and failed refresh during an outage", async () => {
    vi.useFakeTimers();
    let emit!: (event: RunEvent) => void;
    const events = vi.spyOn(api, "events").mockImplementation((_id, handler) => { emit = handler; return { close: vi.fn() }; });
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    conversation.mockRejectedValue(new TypeError("Failed to fetch"));
    await act(async () => { emit({ kind: "end", sequence: null, payload: {} }); });
    expect(result.current.running).toBe(true);
    expect(result.current.connectionStatus).toBe("offline");
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(events).toHaveBeenCalledTimes(2);
  });

  it("ignores an obsolete selection failure after the next chat has loaded", async () => {
    const first = deferred<Detail>();
    vi.spyOn(api, "conversation").mockImplementation((id) => id === chat.id ? first.promise : Promise.resolve(detail(other)));
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    let pending!: ReturnType<typeof result.current.selectConversation>;
    act(() => { pending = result.current.selectConversation(chat); });
    await act(async () => { await result.current.selectConversation(other); });
    await act(async () => { first.reject(new Error("Old failure")); await pending; });
    expect(result.current.detail?.conversation.id).toBe(other.id);
    expect(result.current.error).toBe("");
    expect(result.current.loading).toBe(false);
  });

  it("does not append replayed history to an already persisted assistant reply", async () => {
    let emit!: (event: RunEvent) => void;
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), runs: [run], messages: [user, { ...user, id: "a1", role: "assistant", content: "Hello", state: "streaming" }] });
    const events = vi.spyOn(api, "events").mockImplementation((_id, handler) => { emit = handler; return { close: vi.fn() }; });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    act(() => {
      emit({ kind: "assistant_delta", sequence: 1, payload: { text: "Hello" } });
      emit({ kind: "assistant_delta", sequence: 2, payload: { text: " world" } });
    });
    expect(result.current.detail?.messages.at(-1)?.content).toBe("Hello world");
    act(() => result.current.leaveConversation());
    await act(async () => { await result.current.selectConversation(chat); });
    expect(events).toHaveBeenCalledTimes(1);
  });

  it("invalidates a pending send when the account changes", async () => {
    const pending = deferred<SendResult>();
    vi.spyOn(api, "conversation").mockResolvedValue(detail());
    vi.spyOn(api, "send").mockReturnValue(pending.promise);
    const events = vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const { result, rerender } = renderHook(({ account }) => useConversationChat(account, "p1"), { initialProps: { account: "account-1" } });
    await act(async () => { await result.current.selectConversation(chat); });
    let sending!: ReturnType<typeof result.current.send>;
    act(() => { sending = result.current.send("Question"); });
    expect(result.current.running).toBe(true);
    rerender({ account: "account-2" });
    await act(async () => { pending.resolve({ message: user, run, queued: false }); await sending; });
    expect(result.current.detail).toBeNull();
    expect(result.current.running).toBe(false);
    expect(events).not.toHaveBeenCalled();
  });

  it("closes account streams and ignores their late frames after logout", async () => {
    let emit!: (event: RunEvent) => void;
    const close = vi.fn();
    vi.spyOn(api, "events").mockImplementation((_id, handler) => { emit = handler; return { close }; });
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const { result, rerender } = renderHook(({ account }: { account: string | null }) => useConversationChat(account, "p1"), { initialProps: { account: "account" as string | null } });
    await act(async () => { await result.current.selectConversation(chat); });
    rerender({ account: null });
    act(() => emit({ kind: "assistant_delta", sequence: 1, payload: { text: "Old account reply" } }));
    expect(close).toHaveBeenCalledOnce();
    expect(result.current.detail).toBeNull();
    expect(result.current.running).toBe(false);
  });

  it("prevents a double tap from starting two pending sends", async () => {
    const pending = deferred<SendResult>();
    vi.spyOn(api, "conversation").mockResolvedValue(detail());
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const send = vi.spyOn(api, "send").mockReturnValue(pending.promise);
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    let first!: ReturnType<typeof result.current.send>;
    await act(async () => { first = result.current.send("Question"); expect(await result.current.send("Question")).toBe(false); });
    await act(async () => { pending.resolve({ message: user, run, queued: false }); await first; });
    expect(send).toHaveBeenCalledOnce();
  });

  it("reconnects after a transport end while the server still reports an active run", async () => {
    vi.useFakeTimers();
    let emit!: (event: RunEvent) => void;
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    const events = vi.spyOn(api, "events").mockImplementation((_id, handler) => { emit = handler; return { close: vi.fn() }; });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    await act(async () => { emit({ kind: "end", sequence: null, payload: {} }); });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(events).toHaveBeenCalledTimes(2);
    expect(result.current.running).toBe(true);
  });

  it("recovers a completed reply through polling when the SSE stream is silent", async () => {
    vi.useFakeTimers();
    const close = vi.fn();
    vi.spyOn(api, "events").mockReturnValue({ close });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    conversation.mockResolvedValue({ ...detail(), messages: [user, { ...user, id: "a1", role: "assistant", content: "Recovered reply" }], runs: [{ ...run, status: "succeeded" }] });
    await act(async () => { await vi.advanceTimersByTimeAsync(750); });
    expect(result.current.detail?.messages.at(-1)?.content).toBe("Recovered reply");
    expect(result.current.running).toBe(false);
    expect(close).toHaveBeenCalledOnce();
  });

  it("refreshes cancelled run state without requiring an SSE end event", async () => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    vi.spyOn(api, "cancel").mockResolvedValue({ ok: true } as never);
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    conversation.mockResolvedValue({ ...detail(), messages: [user], runs: [{ ...run, status: "cancelled" }] });
    await act(async () => { await result.current.cancel(); });
    expect(result.current.running).toBe(false);
    expect(api.cancel).toHaveBeenCalledWith(run.id);
  });

  it("does not let the previous run's final refresh erase a newer send", async () => {
    const refresh = deferred<Detail>();
    const listeners = new Map<string, (event: RunEvent) => void>();
    vi.spyOn(api, "events").mockImplementation((id, handler) => { listeners.set(id, handler); return { close: vi.fn() }; });
    const conversation = vi.spyOn(api, "conversation").mockResolvedValue({ ...detail(), messages: [user], runs: [run] });
    vi.spyOn(api, "conversations").mockResolvedValue([chat]);
    const nextUser = { ...user, id: "u2", run_id: "r2", content: "Next question" };
    vi.spyOn(api, "send").mockResolvedValue({ message: nextUser, run: { ...run, id: "r2", trigger_message_id: "u2", sequence: 2 }, queued: false });
    const { result } = renderHook(() => useConversationChat("account", "p1"));
    await act(async () => { await result.current.selectConversation(chat); });
    conversation.mockReturnValue(refresh.promise);
    act(() => listeners.get("r1")!({ kind: "completed", sequence: 1, payload: {} }));
    await act(async () => { await result.current.send("Next question"); });
    await act(async () => { refresh.resolve({ ...detail(), messages: [user], runs: [{ ...run, status: "succeeded" }] }); });
    expect(result.current.detail?.messages).toContainEqual(expect.objectContaining({ id: "u2" }));
    expect(result.current.running).toBe(true);
  });
});
