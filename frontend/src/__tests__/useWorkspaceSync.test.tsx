import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError, type Project, type RuntimeRunEvent } from "../api";
import { readWorkspaceSnapshot, useWorkspaceSync } from "../useWorkspaceSync";

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

it("coalesces workspace events and foreground signals without reacting to run deltas", async () => {
  vi.useFakeTimers();
  let push!: (event: RuntimeRunEvent) => void;
  const close = vi.fn();
  vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close }; });
  const refresh = vi.fn().mockResolvedValue(undefined);
  const view = renderHook(() => useWorkspaceSync("alice", "project-a", refresh));
  act(() => { push({ kind: "run.started", conversation_id: "chat" }); });
  await act(() => vi.advanceTimersByTimeAsync(300));
  expect(refresh).not.toHaveBeenCalled();
  act(() => {
    push({ kind: "workspace.catalog.changed", project_id: "a" });
    push({ kind: "workspace.sync" });
    window.dispatchEvent(new Event("focus"));
  });
  await act(() => vi.advanceTimersByTimeAsync(250));
  expect(refresh).toHaveBeenCalledTimes(1);
  act(() => window.dispatchEvent(new Event("online")));
  await act(() => vi.advanceTimersByTimeAsync(250));
  expect(refresh).toHaveBeenCalledTimes(2);
  view.unmount();
  expect(close).toHaveBeenCalledOnce();
});

it("invalidates an in-flight read on another event and retries once without overlapping reads", async () => {
  vi.useFakeTimers();
  let push!: (event: RuntimeRunEvent) => void;
  vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close: vi.fn() }; });
  let finish!: () => void;
  const refresh = vi.fn().mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; })).mockResolvedValue(undefined);
  renderHook(() => useWorkspaceSync("alice", "a", refresh));
  act(() => push({ kind: "workspace.sync" }));
  await act(() => vi.advanceTimersByTimeAsync(250));
  const stillCurrent = refresh.mock.calls[0][0];
  expect(stillCurrent()).toBe(true);
  act(() => push({ kind: "workspace.catalog.changed", project_id: "a" }));
  expect(stillCurrent()).toBe(false);
  await act(() => vi.advanceTimersByTimeAsync(500));
  expect(refresh).toHaveBeenCalledTimes(1);
  await act(async () => finish());
  await act(() => vi.advanceTimersByTimeAsync(250));
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("rejects old account/navigation responses and cleans up foreground listeners", async () => {
  vi.useFakeTimers();
  let push!: (event: RuntimeRunEvent) => void;
  vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close: vi.fn() }; });
  const refresh = vi.fn().mockResolvedValue(undefined);
  const view = renderHook(({ account, context }) => useWorkspaceSync(account, context, refresh), { initialProps: { account: "alice", context: "a" } });
  act(() => push({ kind: "workspace.sync" }));
  await act(() => vi.advanceTimersByTimeAsync(250));
  const first = refresh.mock.calls[0][0];
  view.rerender({ account: "bob", context: "b" });
  expect(first()).toBe(false);
  view.unmount();
  act(() => window.dispatchEvent(new Event("focus")));
  await act(() => vi.advanceTimersByTimeAsync(61_000));
  expect(refresh).toHaveBeenCalledTimes(1);
});

it("keeps data on a transient error and retries on visibility/periodic fallback", async () => {
  vi.useFakeTimers();
  vi.spyOn(api, "runtimeEvents").mockReturnValue({ close: vi.fn() });
  const refresh = vi.fn().mockRejectedValueOnce(new TypeError("Network unavailable")).mockResolvedValue(undefined);
  renderHook(() => useWorkspaceSync("alice", "a", refresh));
  act(() => document.dispatchEvent(new Event("visibilitychange")));
  await act(() => vi.advanceTimersByTimeAsync(250));
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("treats confirmed 404 as absence, and does not treat a network failure as deletion", async () => {
  const project = { id: "a" } as Project;
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  vi.spyOn(api, "conversations").mockResolvedValue([]);
  const detail = vi.spyOn(api, "conversation").mockRejectedValue(new ApiError("Gone", null, 404));
  expect((await readWorkspaceSnapshot("active", "active", ["a"], "a", "deleted")).conversation).toBeNull();
  detail.mockRejectedValue(new TypeError("Offline"));
  await expect(readWorkspaceSnapshot("active", "active", ["a"], "a", "deleted")).rejects.toThrow("Offline");
});

it("expires a hanging read so a later foreground signal can recover, rejecting its late result", async () => {
  vi.useFakeTimers();
  vi.spyOn(api, "runtimeEvents").mockReturnValue({ close: vi.fn() });
  const refresh = vi.fn().mockImplementationOnce(() => new Promise(() => {})).mockResolvedValue(undefined);
  renderHook(() => useWorkspaceSync("alice", "a", refresh));
  act(() => window.dispatchEvent(new Event("focus")));
  await act(() => vi.advanceTimersByTimeAsync(250));
  const current = refresh.mock.calls[0][0];
  expect(current()).toBe(true);
  await act(() => vi.advanceTimersByTimeAsync(15_000));
  expect(current()).toBe(false);
  act(() => window.dispatchEvent(new Event("focus")));
  await act(() => vi.advanceTimersByTimeAsync(250));
  expect(refresh).toHaveBeenCalledTimes(2);
});
