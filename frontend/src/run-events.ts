function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export const RUN_EVENT_SOURCE_KINDS = [
  "runtime",
  "assistant_delta",
  "context_compacted",
  "context_summary",
  "approval_required",
  "approval_resolved",
  "completed",
  "error",
  "cancelled",
  "end",
] as const;

export type RunEventKind = typeof RUN_EVENT_SOURCE_KINDS[number];
export type SequencedRunEventKind = Exclude<RunEventKind, "end">;

type SequencedRunEvent<K extends SequencedRunEventKind, P> = {
  kind: K;
  sequence: number | null;
  payload: P;
};

export type RunEvent =
  | SequencedRunEvent<"runtime", Record<string, unknown>>
  | SequencedRunEvent<"assistant_delta", { text?: string; metadata?: unknown }>
  | SequencedRunEvent<"context_compacted", Record<string, unknown>>
  | SequencedRunEvent<"context_summary", { summary?: string }>
  | SequencedRunEvent<"approval_required", { approval?: unknown } & Record<string, unknown>>
  | SequencedRunEvent<"approval_resolved", { approval?: unknown } & Record<string, unknown>>
  | SequencedRunEvent<"completed", Record<string, unknown>>
  | SequencedRunEvent<"error", { code?: string; message?: string } & Record<string, unknown>>
  | SequencedRunEvent<"cancelled", Record<string, unknown>>
  | { kind: "end"; sequence: null; payload: Record<string, never> };

const RUN_EVENT_KIND_SET = new Set<string>(RUN_EVENT_SOURCE_KINDS);

export function isRunEventKind(kind: string): kind is RunEventKind {
  return RUN_EVENT_KIND_SET.has(kind);
}

export function parseRunEventFrame(sourceKind: string, body: unknown): RunEvent | null {
  if (sourceKind === "end") return { kind: "end", sequence: null, payload: {} };
  if (!isRunEventKind(sourceKind) || !isRecord(body)) return null;
  const sequence = typeof body.sequence === "number" ? body.sequence : null;
  const payload = isRecord(body.payload) ? body.payload : {};
  return { kind: sourceKind, sequence, payload } as RunEvent;
}
