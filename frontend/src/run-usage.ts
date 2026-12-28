import type { RunEvent } from "./api";
import type { RunUsageCall, RunUsageGroup, RunUsageSummary } from "./api";

type UsageValues = Pick<RunUsageSummary, "input_tokens" | "output_tokens" | "total_tokens">;
const TOKEN_KEYS = ["input_tokens", "output_tokens", "total_tokens"] as const;

function safeToken(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function safeName(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function safeRole(value: unknown): RunUsageCall["agent_role"] {
  return value === "parent" || value === "child" || value === "other" ? value : "unknown";
}

function tokenValues(value: Record<string, unknown>): UsageValues {
  const input = safeToken(value.input_tokens);
  const output = safeToken(value.output_tokens);
  const suppliedTotal = safeToken(value.total_tokens);
  return {
    input_tokens: input,
    output_tokens: output,
    total_tokens: suppliedTotal ?? (input !== null && output !== null ? input + output : null),
  };
}

function summarizeCalls(calls: RunUsageCall[], throughSequence: number | null): RunUsageSummary | null {
  if (!calls.length) return null;
  const sum = (items: RunUsageCall[], key: typeof TOKEN_KEYS[number]) => {
    const complete = items.every((item) => item[key] !== null);
    return {
      value: complete ? items.reduce((total, item) => total + item[key]!, 0) : null,
      complete,
    };
  };
  const grouped = new Map<string, RunUsageCall[]>();
  for (const call of calls) {
    const name = call.agent_role === "child" || call.agent_role === "other" ? call.agent_name : null;
    const key = `${call.agent_role}\u0000${name || ""}`;
    grouped.set(key, [...(grouped.get(key) || []), call]);
  }
  const groups: RunUsageGroup[] = [...grouped.values()].map((items) => {
    const first = items[0];
    const input = sum(items, "input_tokens");
    const output = sum(items, "output_tokens");
    const total = sum(items, "total_tokens");
    const agentCallIds = [...new Set(items.flatMap((item) => item.agent_call_id ? [item.agent_call_id] : []))].sort();
    return {
      agent_role: first.agent_role,
      agent_name: first.agent_role === "child" || first.agent_role === "other" ? first.agent_name : null,
      agent_call_ids: agentCallIds,
      delegation_count: first.agent_role === "child" ? agentCallIds.length : 0,
      call_count: items.length,
      input_tokens: input.value,
      output_tokens: output.value,
      total_tokens: total.value,
      input_complete: input.complete,
      output_complete: output.complete,
      total_complete: total.complete,
    };
  });
  const input = sum(calls, "input_tokens");
  const output = sum(calls, "output_tokens");
  const total = sum(calls, "total_tokens");
  return {
    input_tokens: input.value,
    output_tokens: output.value,
    total_tokens: total.value,
    recorded_call_count: calls.length,
    through_sequence: throughSequence,
    input_complete: input.complete,
    output_complete: output.complete,
    total_complete: total.complete,
    groups,
    latest_call: calls.at(-1) || null,
  };
}

function eventCall(event: Extract<RunEvent, { kind: "model_usage" }>, fallbackSequence: number): RunUsageCall | null {
  const payload = event.payload;
  const values = tokenValues(payload);
  if (values.input_tokens === null && values.output_tokens === null && values.total_tokens === null) return null;
  return {
    ...values,
    sequence: event.sequence ?? fallbackSequence,
    model_call_id: safeName(payload.model_call_id),
    agent_role: safeRole(payload.agent_role),
    agent_name: safeName(payload.agent_name),
    agent_call_id: safeName(payload.agent_call_id),
  };
}

function combineDimension(
  previousValue: number | null,
  previousComplete: boolean,
  additionValue: number | null,
  additionComplete: boolean,
): { value: number | null; complete: boolean } {
  const complete = previousComplete && additionComplete;
  return {
    value: complete && previousValue !== null && additionValue !== null ? previousValue + additionValue : null,
    complete,
  };
}

function mergeSummaries(previous: RunUsageSummary, addition: RunUsageSummary): RunUsageSummary {
  const groups = new Map<string, RunUsageGroup>();
  for (const group of [...previous.groups, ...addition.groups]) {
    const key = `${group.agent_role}\u0000${group.agent_name || ""}`;
    const existing = groups.get(key);
    if (!existing) {
      groups.set(key, group);
      continue;
    }
    const input = combineDimension(existing.input_tokens, existing.input_complete, group.input_tokens, group.input_complete);
    const output = combineDimension(existing.output_tokens, existing.output_complete, group.output_tokens, group.output_complete);
    const total = combineDimension(existing.total_tokens, existing.total_complete, group.total_tokens, group.total_complete);
    const agentCallIds = [...new Set([...existing.agent_call_ids, ...group.agent_call_ids])].sort();
    groups.set(key, {
      ...existing,
      agent_call_ids: agentCallIds,
      delegation_count: existing.agent_role === "child" ? agentCallIds.length : 0,
      call_count: existing.call_count + group.call_count,
      input_tokens: input.value,
      output_tokens: output.value,
      total_tokens: total.value,
      input_complete: input.complete,
      output_complete: output.complete,
      total_complete: total.complete,
    });
  }
  const input = combineDimension(previous.input_tokens, previous.input_complete, addition.input_tokens, addition.input_complete);
  const output = combineDimension(previous.output_tokens, previous.output_complete, addition.output_tokens, addition.output_complete);
  const total = combineDimension(previous.total_tokens, previous.total_complete, addition.total_tokens, addition.total_complete);
  return {
    input_tokens: input.value,
    output_tokens: output.value,
    total_tokens: total.value,
    recorded_call_count: previous.recorded_call_count + addition.recorded_call_count,
    through_sequence: addition.through_sequence ?? previous.through_sequence,
    input_complete: input.complete,
    output_complete: output.complete,
    total_complete: total.complete,
    groups: [...groups.values()],
    latest_call: addition.latest_call || previous.latest_call,
  };
}

export function summarizeRunUsageEvents(
  events: RunEvent[],
  snapshot: RunUsageSummary | null = null,
): RunUsageSummary | null {
  const usedCalls = new Set<string>();
  let throughSequence: number | null = null;
  const calls = events.flatMap((event, index) => {
    if (event.kind !== "model_usage") return [];
    const sequence = event.sequence;
    if (snapshot?.through_sequence !== null && snapshot?.through_sequence !== undefined
      && sequence !== null && sequence <= snapshot.through_sequence) return [];
    if (sequence !== null) throughSequence = throughSequence === null ? sequence : Math.max(throughSequence, sequence);
    const call = eventCall(event, index + 1);
    if (!call) return [];
    const dedupeKey = call.model_call_id ? `call:${call.model_call_id}` : `sequence:${sequence ?? index}`;
    if (usedCalls.has(dedupeKey)) return [];
    usedCalls.add(dedupeKey);
    return [call];
  });
  const addition = summarizeCalls(calls, throughSequence);
  if (!snapshot) return addition;
  return addition ? mergeSummaries(snapshot, addition) : snapshot;
}

export function runUsageFromLatest(latest: UsageValues | null | undefined): RunUsageSummary | null {
  if (!latest || TOKEN_KEYS.every((key) => latest[key] === null)) return null;
  return {
    ...latest,
    recorded_call_count: 0,
    through_sequence: null,
    input_complete: latest.input_tokens !== null,
    output_complete: latest.output_tokens !== null,
    total_complete: latest.total_tokens !== null,
    groups: [],
    latest_call: null,
  };
}
