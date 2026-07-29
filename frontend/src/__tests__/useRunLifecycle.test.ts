import { describe, expect, it } from "vitest";
import type { Message } from "../api";
import { streamAssistantInsertionIndex } from "../useRunLifecycle";

const runId = "run-1";
const user: Message = { id: "user-1", run_id: runId, role: "user", content: "Continue", state: "complete", created_at: "2026-07-29T00:00:00Z" };

describe("streamAssistantInsertionIndex", () => {
  it("keeps an automatic-compaction summary above the streaming reply", () => {
    const messages: Message[] = [
      user,
      { id: `context-compacted-${runId}`, run_id: runId, role: "system", content: "Context compacted automatically.", state: "complete", created_at: "2026-07-29T00:00:01Z" },
      { id: `context-summary-${runId}`, role: "assistant", content: "Conversation summary\n\nEarlier context.", state: "complete", created_at: "2026-07-29T00:00:02Z" },
    ];

    expect(streamAssistantInsertionIndex(messages, runId, 0)).toBe(2);
  });

  it("keeps a normal streaming reply directly after its user message", () => {
    expect(streamAssistantInsertionIndex([user], runId, 0)).toBe(0);
  });
});
