import { describe, expect, it } from "vitest";
import type { RunEvent, RunUsageSummary } from "../api";
import { summarizeRunUsageEvents } from "../run-usage";

function usage(sequence: number, callId: string, role: string, input: number, output: number, name?: string, delegationId?: string): RunEvent {
  return {
    kind: "model_usage",
    sequence,
    payload: {
      model_call_id: callId,
      agent_role: role,
      input_tokens: input,
      output_tokens: output,
      total_tokens: input + output,
      ...(name ? { agent_name: name } : {}),
      ...(delegationId ? { agent_call_id: delegationId } : {}),
    },
  } as RunEvent;
}

describe("run usage aggregation", () => {
  it("sums unique model calls and separates parent and child agents", () => {
    const events = [
      usage(1, "p1", "parent", 233170, 100, "parent-agent"),
      usage(2, "c1", "child", 13781, 100, "openmotion", "delegate-1"),
      usage(3, "p2", "parent", 233444, 100, "parent-agent"),
      usage(4, "c2", "child", 14227, 100, "openmotion", "delegate-1"),
      usage(5, "p3", "parent", 236250, 100, "parent-agent"),
      usage(6, "c3", "child", 23411, 100, "openmotion", "delegate-1"),
      usage(7, "p4", "parent", 237424, 100, "parent-agent"),
      usage(8, "p4", "parent", 237424, 100, "parent-agent"),
    ];

    const summary = summarizeRunUsageEvents(events);

    expect(summary?.recorded_call_count).toBe(7);
    expect(summary?.total_tokens).toBe(992407);
    expect(summary?.latest_call?.total_tokens).toBe(237524);
    expect(summary?.through_sequence).toBe(8);
    expect(summary?.groups.find((group) => group.agent_role === "parent")?.total_tokens).toBe(940688);
    expect(summary?.groups.find((group) => group.agent_role === "child")?.total_tokens).toBe(51719);
  });

  it("merges only events newer than the server snapshot", () => {
    const snapshot: RunUsageSummary = {
      input_tokens: 10,
      output_tokens: 5,
      total_tokens: 15,
      recorded_call_count: 1,
      through_sequence: 2,
      input_complete: true,
      output_complete: true,
      total_complete: true,
      groups: [{
        agent_role: "parent", agent_name: null, agent_call_ids: [], delegation_count: 0, call_count: 1,
        input_tokens: 10, output_tokens: 5, total_tokens: 15,
        input_complete: true, output_complete: true, total_complete: true,
      }],
      latest_call: {
        input_tokens: 10, output_tokens: 5, total_tokens: 15, sequence: 2,
        model_call_id: "p1", agent_role: "parent", agent_name: null, agent_call_id: null,
      },
    };

    const summary = summarizeRunUsageEvents([
      usage(2, "p1", "parent", 10, 5),
      usage(3, "p2", "parent", 20, 7),
    ], snapshot);

    expect(summary?.recorded_call_count).toBe(2);
    expect(summary?.total_tokens).toBe(42);
    expect(summary?.latest_call?.model_call_id).toBe("p2");
  });

  it("leaves a missing dimension and its aggregate total unknown", () => {
    const summary = summarizeRunUsageEvents([
      usage(1, "p1", "parent", 10, 5),
      { kind: "model_usage", sequence: 2, payload: { model_call_id: "p2", agent_role: "parent", input_tokens: 9 } },
    ]);

    expect(summary?.input_tokens).toBe(19);
    expect(summary?.input_complete).toBe(true);
    expect(summary?.output_tokens).toBeNull();
    expect(summary?.output_complete).toBe(false);
    expect(summary?.total_tokens).toBeNull();
    expect(summary?.total_complete).toBe(false);
  });
});
