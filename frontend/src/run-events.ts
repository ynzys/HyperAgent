function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export const RUN_EVENT_SOURCE_KINDS = [
  "runtime",
  "run.status",
  "assistant_delta",
  "user.interjection",
  "assistant_reasoning",
  "assistant.segment",
  "context_compacted",
  "context_summary",
  "tool.started",
  "tool.completed",
  "tool.failed",
  "approval_required",
  "approval_resolved",
  "skill.loaded",
  "capability.snapshot.updated",
  "vision_input_rejected",
  "model_usage",
  "completed",
  "error",
  "cancelled",
  "end",
] as const;

export type RunEventKind = typeof RUN_EVENT_SOURCE_KINDS[number];
export type SequencedRunEventKind = Exclude<RunEventKind, "end">;

export const SIDE_EFFECT_RUN_EVENT_KINDS = [
  "tool.started",
  "tool.completed",
  "tool.failed",
  "approval_required",
  "approval_resolved",
  "vision_input_rejected",
] as const satisfies readonly RunEventKind[];

type SequencedRunEvent<K extends SequencedRunEventKind, P> = {
  kind: K;
  sequence: number | null;
  payload: P;
};

type ToolSummary = {
  index?: number;
  name?: string;
  summary?: string;
  tool_call_id?: string;
  tool?: { name?: string; source?: string } & Record<string, unknown>;
  input?: { summary?: string } & Record<string, unknown>;
  details?: Array<{ label?: string; value?: string } & Record<string, unknown>>;
} & Record<string, unknown>;
type ApprovalRunEventPayload = {
  version?: string;
  run_id?: string | null;
  approval_id?: string;
  action_kind?: string;
  approval?: unknown;
  tools?: ToolSummary[];
  status?: string;
  decision?: string | null;
  tool_call_id?: string;
  tool?: { name?: string; source?: string } & Record<string, unknown>;
  input?: { summary?: string } & Record<string, unknown>;
} & Record<string, unknown>;
type ToolRunEventPayload = {
  version?: string;
  run_id?: string | null;
  tool_call_id?: string;
  parent_tool_call_id?: string;
  tool?: { name?: string; source?: string } & Record<string, unknown>;
  call?: { id?: string; index?: number | null } & Record<string, unknown>;
  input?: { summary?: string } & Record<string, unknown>;
  output?: { summary?: string } & Record<string, unknown>;
  duration_ms?: number | null;
  agent_name?: string;
  agent_role?: "parent" | "child" | string;
  error?: { code?: string; message?: string } & Record<string, unknown>;
  ui_action?: { target: "terminal"; action: "open" | "close" | "switch" | "run"; terminal_index?: number };
} & Record<string, unknown>;
type SkillLoadedEventPayload = {
  version?: string;
  name?: string;
  scope?: "global" | "project" | "bundled";
  agent_name?: string;
  agent_role?: "parent" | "child" | string;
} & Record<string, unknown>;

export type RunEvent =
  | SequencedRunEvent<"runtime", Record<string, unknown>>
  | SequencedRunEvent<"run.status", { version?: string; run_id?: string; status?: string }>
  | SequencedRunEvent<"assistant_delta", { text?: string; metadata?: unknown; model_call_id?: string }>
  | SequencedRunEvent<"user.interjection", { message_ids?: string[] }>
  | SequencedRunEvent<"assistant_reasoning", { text?: string; model_call_id?: string }>
  | SequencedRunEvent<"assistant.segment", { text?: string; compacted?: boolean; model_call_id?: string }>
  | SequencedRunEvent<"context_compacted", Record<string, unknown>>
  | SequencedRunEvent<"context_summary", { summary?: string }>
  | SequencedRunEvent<"tool.started", ToolRunEventPayload>
  | SequencedRunEvent<"tool.completed", ToolRunEventPayload>
  | SequencedRunEvent<"tool.failed", ToolRunEventPayload>
  | SequencedRunEvent<"approval_required", ApprovalRunEventPayload>
  | SequencedRunEvent<"approval_resolved", ApprovalRunEventPayload>
  | SequencedRunEvent<"skill.loaded", SkillLoadedEventPayload>
  | SequencedRunEvent<"capability.snapshot.updated", Record<string, unknown>>
  | SequencedRunEvent<"vision_input_rejected", { code?: string; message?: string } & Record<string, unknown>>
  | SequencedRunEvent<"model_usage", { total_tokens?: number; input_tokens?: number; output_tokens?: number } & Record<string, unknown>>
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
