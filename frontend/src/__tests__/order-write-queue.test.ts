import { describe, expect, it, vi } from "vitest";
import { LatestOrderWriteQueue } from "../order-write-queue";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

describe("LatestOrderWriteQueue", () => {
  it("serializes writes and commits only the latest order", async () => {
    const first = deferred<string>();
    const second = deferred<string>();
    const commits: string[] = [];
    const firstWrite = vi.fn(() => first.promise);
    const secondWrite = vi.fn(() => second.promise);
    const queue = new LatestOrderWriteQueue<string>();

    const firstSave = queue.submit({ write: firstWrite, reconcile: vi.fn(), onCommit: (value) => commits.push(value), onError: vi.fn() });
    const secondSave = queue.submit({ write: secondWrite, reconcile: vi.fn(), onCommit: (value) => commits.push(value), onError: vi.fn() });

    await Promise.resolve();
    expect(firstWrite).toHaveBeenCalledOnce();
    expect(secondWrite).not.toHaveBeenCalled();

    first.resolve("first");
    await firstSave;
    expect(secondWrite).toHaveBeenCalledOnce();

    second.resolve("second");
    await secondSave;
    expect(commits).toEqual(["second"]);
  });

  it("reconciles the latest list after its write fails without reporting a recovered error", async () => {
    const error = new Error("offline");
    const commits: string[] = [];
    const onError = vi.fn();
    const queue = new LatestOrderWriteQueue<string>();

    await queue.submit({
      write: () => Promise.reject(error),
      reconcile: () => Promise.resolve("server-order"),
      onCommit: (value) => commits.push(value),
      onError,
    });

    expect(commits).toEqual(["server-order"]);
    expect(onError).not.toHaveBeenCalled();
  });

  it("reports the recovery error when reconciliation also fails", async () => {
    const originalError = new Error("offline");
    const reconcileError = new Error("refresh failed");
    const commits: string[] = [];
    const onError = vi.fn();
    const queue = new LatestOrderWriteQueue<string>();

    await queue.submit({
      write: () => Promise.reject(originalError),
      reconcile: () => Promise.reject(reconcileError),
      onCommit: (value) => commits.push(value),
      onError,
    });

    expect(commits).toEqual([]);
    expect(onError).toHaveBeenCalledWith(reconcileError);
  });

  it("does not apply a stale recovery after a newer order is queued", async () => {
    const recovery = deferred<string>();
    const commits: string[] = [];
    const queue = new LatestOrderWriteQueue<string>();

    const failedSave = queue.submit({
      write: () => Promise.reject(new Error("offline")),
      reconcile: () => recovery.promise,
      onCommit: (value) => commits.push(value),
      onError: vi.fn(),
    });
    await Promise.resolve();

    const latestSave = queue.submit({
      write: () => Promise.resolve("latest-order"),
      reconcile: vi.fn(),
      onCommit: (value) => commits.push(value),
      onError: vi.fn(),
    });
    recovery.resolve("stale-server-order");

    await failedSave;
    await latestSave;
    expect(commits).toEqual(["latest-order"]);
  });
});
