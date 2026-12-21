import { describe, expect, it } from "vitest";
import type { Message } from "../api";
import { hasRunInterjectionCandidate, loadedInterjectionMessageIds, runTimelineOwnedInterjectionIds } from "../run-interjection-handoff";

describe("loaded interjection message handoff", () => {
  it("moves a claimed message to the Run timeline as soon as its event arrives", () => {
    const message = {
      id: "interjection-1",
      role: "user",
      content: "Continue with the new detail",
      state: "complete",
      queue_state: "claimed",
      created_at: "2026-12-20T08:05:02Z",
    } satisfies Message;

    expect(loadedInterjectionMessageIds([message.id], [message])).toEqual([message.id]);
  });

  it("leaves an unloaded message in the transcript until the timeline can render it", () => {
    expect(loadedInterjectionMessageIds(["interjection-1"], [])).toEqual([]);
  });

  it("assigns pending and claimed messages to their active Run immediately", () => {
    const messages = (["pending", "claimed", "queued", "applied"] as const).map((queue_state, index) => ({
      id: `interjection-${index}`,
      run_id: index === 1 ? "run-source" : index === 3 ? "run-2" : "run-1",
      interjection_run_id: index === 1 ? "run-1" : undefined,
      role: "user",
      content: "Continue with the new detail",
      state: "complete",
      queue_state,
      created_at: "2026-12-20T08:05:02Z",
    } satisfies Message));

    expect(runTimelineOwnedInterjectionIds(messages, [], new Set(["run-1"]))).toEqual(new Set([
      "interjection-0",
      "interjection-1",
      "interjection-3",
    ]));
  });

  it("keeps a message in the ordinary transcript when it has no active Run owner", () => {
    const message = {
      id: "interjection-1",
      run_id: "run-1",
      role: "user",
      content: "Continue with the new detail",
      state: "complete",
      queue_state: "pending",
      created_at: "2026-12-20T08:05:02Z",
    } satisfies Message;

    expect(runTimelineOwnedInterjectionIds([message], [], new Set())).toEqual(new Set());
  });

  it("returns a recovered failed interjection to its queued Run transcript", () => {
    const message = {
      id: "interjection-1",
      run_id: "queued-run",
      interjection_run_id: "failed-run",
      role: "user",
      content: "Continue with the new detail",
      state: "complete",
      queue_state: "failed",
      created_at: "2026-12-20T08:05:02Z",
    } satisfies Message;

    expect(runTimelineOwnedInterjectionIds([message], [message.id], new Set(["queued-run"]))).toEqual(new Set());
  });

  it("uses a durable interjection event to recover a terminal claimed message", () => {
    const message = {
      id: "interjection-1",
      run_id: "source-run",
      interjection_run_id: "target-run",
      role: "user",
      content: "Continue with the new detail",
      state: "complete",
      queue_state: "claimed",
      created_at: "2026-12-20T08:05:02Z",
    } satisfies Message;

    expect(hasRunInterjectionCandidate([message], "target-run")).toBe(true);
    expect(runTimelineOwnedInterjectionIds([message], [message.id], new Set())).toEqual(new Set([message.id]));
    expect(runTimelineOwnedInterjectionIds([message], [], new Set())).toEqual(new Set());
  });

  it("does not treat another Run's pending interjection as an owner", () => {
    const message = {
      id: "interjection-1",
      run_id: "source-run",
      interjection_run_id: "target-run",
      role: "user",
      content: "Continue with the new detail",
      state: "complete",
      queue_state: "pending",
      created_at: "2026-12-20T08:05:02Z",
    } satisfies Message;

    expect(runTimelineOwnedInterjectionIds([message], [], new Set(["source-run"]))).toEqual(new Set());
  });
});
