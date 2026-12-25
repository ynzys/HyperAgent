import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Bot, ChevronRight } from "lucide-react";
import { api, type Approval, type Message, type MessageAttachment, type Run, type RunEvent } from "./api";
import { hasRunInterjectionCandidate } from "./run-interjection-handoff";
import type { ChatDensity } from "./appearance-types";
import { approvalToolActions, approvalToolListSummary } from "./approval-details";
import { type MessageKey, useI18n } from "./i18n";
import { enUS } from "./i18n/locales/en-US";
import type { OpenChatReference } from "./ChatLinkedText";
import { AssistantMessageMarkdown, MessageView, type RunUsageSummary } from "./MessageView";
import "./RunTimeline.css";

type Translate = (key: MessageKey, values?: Record<string, string | number>) => string;

const defaultTranslate: Translate = (key, values) => enUS[key].replace(/\{([A-Za-z0-9_]+)\}/g, (token, name: string) => values && name in values ? String(values[name]) : token);

const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const MAX_TOOL_EVENT_DEPTH = 5;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function titleCase(value: string) {
  return value.replace(/_/g, " ").replace(/\b\w/g, (char) => char.toUpperCase());
}

function payloadString(payload: Record<string, unknown>, keys: string[]) {
  for (const key of keys) {
    const value = payload[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return null;
}

function toolNamesFromList(tools: unknown, fallbackLabel: string) {
  if (!Array.isArray(tools) || !tools.length) return null;
  return approvalToolListSummary(tools, fallbackLabel);
}

function approvalToolName(payload: Record<string, unknown>, fallbackLabel: string) {
  const stableTool = eventToolName(payload);
  if (stableTool) return stableTool;
  const publicTools = toolNamesFromList(payload.tools, fallbackLabel);
  if (publicTools) return publicTools;
  const approval = payload.approval;
  if (!isRecord(approval) || !isRecord(approval.action_payload)) return null;
  return toolNamesFromList(approvalToolActions(approval.action_payload), fallbackLabel);
}

function eventToolName(payload: Record<string, unknown>) {
  if (isRecord(payload.tool) && typeof payload.tool.name === "string" && payload.tool.name.trim()) {
    return payload.tool.name.trim();
  }
  return payloadString(payload, ["tool_id", "tool", "name", "action"]);
}

function eventToolLabel(payload: Record<string, unknown>) {
  const name = eventToolName(payload);
  if (!name) return null;
  const source = isRecord(payload.tool) && typeof payload.tool.source === "string" ? payload.tool.source.trim() : "";
  return source && source !== "deepagents.native" ? `${source}: ${name}` : name;
}

function eventErrorMessage(payload: Record<string, unknown>) {
  if (isRecord(payload.error)) {
    const message = payloadString(payload.error, ["message", "code"]);
    if (message) return message;
  }
  return payloadString(payload, ["message", "code"]);
}

function eventToolInputSummary(payload: Record<string, unknown>) {
  if (!isRecord(payload.input)) return null;
  const summary = payloadString(payload.input, ["summary"]);
  if (!summary || /^(object keys:|empty object|text \(|bytes \(|(?:list|tuple|set) \()/i.test(summary)) return null;
  return summary;
}

function eventAgentLabel(payload: Record<string, unknown>, translate: Translate) {
  const role = payloadString(payload, ["agent_role"]);
  const name = payloadString(payload, ["agent_name"]);
  if (!role && !name) return null;
  if (role !== "child") return null;
  return `${translate("chat.childAgent")}${name ? `: ${name}` : ""}`;
}

function resourceAgentLabel(payload: Record<string, unknown>, translate: Translate) {
  const role = payloadString(payload, ["agent_role"]);
  const name = payloadString(payload, ["agent_name"]);
  if (!role && !name) return null;
  if (role === "child") return `${translate("chat.childAgent")}${name ? ` ${name}` : ""}`;
  if (name && name.toLowerCase() !== "parent-agent") return `${translate("chat.agent")} ${name}`;
  return translate("chat.parentAgent");
}

function userVisibleTimelineEvents(events: RunEvent[]) {
  const calls = new Map<string, { name: string | null; parentCallId: string | null }>();
  for (const event of events) {
    if (!event.kind.startsWith("tool.")) continue;
    const payload = (isRecord(event.payload) ? event.payload : {}) as Record<string, unknown>;
    const callId = payloadString(payload, ["tool_call_id"]);
    if (!callId) continue;
    const previous = calls.get(callId);
    calls.set(callId, {
      name: eventToolName(payload) || previous?.name || null,
      parentCallId: payloadString(payload, ["parent_tool_call_id"]) || previous?.parentCallId || null,
    });
  }

  const internalCallIds = new Set<string>();
  for (const [callId, call] of calls) {
    const parent = call.parentCallId ? calls.get(call.parentCallId) : undefined;
    if (!parent?.name || !call.name || !parent.name.startsWith("mcp__")) continue;
    if (call.name === parent.name || /^(?:global|project)_/.test(call.name)) {
      internalCallIds.add(callId);
    }
  }

  return events.filter((event) => {
    if (event.kind === "run.status") return false;
    if (!event.kind.startsWith("tool.")) return true;
    const payload = (isRecord(event.payload) ? event.payload : {}) as Record<string, unknown>;
    const callId = payloadString(payload, ["tool_call_id"]);
    return !callId || !internalCallIds.has(callId);
  });
}

function assistantReplyText(event: RunEvent) {
  if (event.kind !== "assistant_delta" && event.kind !== "assistant.segment") return "";
  return typeof event.payload.text === "string" ? event.payload.text : "";
}

function mcpLoadedLabel(payload: Record<string, unknown>, translate: Translate) {
  const toolCount = typeof payload.tool_count === "number" ? payload.tool_count : null;
  const servers = Array.isArray(payload.servers) ? payload.servers : [];
  const serverLabels = servers
    .filter(isRecord)
    .map((server) => {
      if (typeof server.server_id !== "string") return null;
      const details = [
        typeof server.tool_count === "number" ? String(server.tool_count) : null,
        typeof server.transport === "string" ? server.transport : null,
      ].filter((value): value is string => Boolean(value));
      return `${server.server_id}${details.length ? ` (${details.join(", ")})` : ""}`;
    })
    .filter((server): server is string => Boolean(server));
  const label = serverLabels.length ? serverLabels.join(", ") : translate("chat.mcpServers");
  const values = { servers: label, count: toolCount === null ? "" : ` - ${toolCount} tools` };
  const agent = resourceAgentLabel(payload, translate);
  return agent
    ? translate("chat.agentMcpLoaded", { agent, ...values })
    : translate("chat.mcpLoaded", values);
}

export function runEventTimelineLabel(event: RunEvent, translate: Translate = defaultTranslate) {
  const payload = (isRecord(event.payload) ? event.payload : {}) as Record<string, unknown>;
  switch (event.kind) {
    case "runtime": {
      const phase = payloadString(payload, ["phase", "status"]);
      if (phase === "mcp_loaded") return mcpLoadedLabel(payload, translate);
      if (phase === "agent_loaded") {
        const name = payloadString(payload, ["name"]);
        const mode = payloadString(payload, ["mode"]);
        return `${translate("chat.agentLoaded")}${name ? `: ${name}` : ""}${mode ? ` (${mode})` : ""}`;
      }
      return phase ? translate("chat.runtime", { phase }) : translate("chat.runtimeEvent");
    }
    case "context_compacted":
      return translate("chat.contextCompacted");
    case "context_summary":
      return translate("chat.contextSummary");
    case "model_usage": {
      const input = typeof payload.input_tokens === "number" ? payload.input_tokens : null;
      const output = typeof payload.output_tokens === "number" ? payload.output_tokens : null;
      const total = typeof payload.total_tokens === "number" ? payload.total_tokens : null;
      if (input === null && output === null && total === null) return translate("chat.usageRecorded");
      const values = {
        input: input === null ? "-" : input.toLocaleString(),
        output: output === null ? "-" : output.toLocaleString(),
        total: total === null ? "-" : total.toLocaleString(),
      };
      const agent = payload.agent_role === "child"
        ? translate("chat.usageChildAgent")
        : payload.agent_role === "parent" ? translate("chat.usageMainAgent") : null;
      return agent
        ? translate("chat.usageLineByAgent", { ...values, agent })
        : translate("chat.usageLine", values);
    }
    case "tool.started": {
      const tool = eventToolLabel(payload);
      return translate("chat.toolStarted", { tool: tool ? `: ${tool}` : "" });
    }
    case "tool.completed": {
      const tool = eventToolLabel(payload);
      return translate("chat.toolCompleted", { tool: tool ? `: ${tool}` : "" });
    }
    case "tool.failed": {
      const tool = eventToolLabel(payload);
      const message = eventErrorMessage(payload);
      return translate("chat.toolFailed", { tool: tool ? `: ${tool}` : "", message: message ? ` — ${message}` : "" });
    }
    case "approval_required": {
      const tool = approvalToolName(payload, translate("chat.toolCall"));
      return translate("chat.approvalRequested", { tool: tool ? `: ${tool}` : "" });
    }
    case "approval_resolved": {
      const stableDecision = typeof payload.decision === "string" ? payload.decision : typeof payload.status === "string" ? payload.status : null;
      if (stableDecision) return translate("chat.approvalResolved", { decision: `: ${stableDecision}` });
      const approval = isRecord(payload.approval) ? payload.approval : {};
      const decision = typeof approval.decision === "string" ? approval.decision : typeof approval.status === "string" ? approval.status : null;
      return translate("chat.approvalResolved", { decision: decision ? `: ${decision}` : "" });
    }
    case "skill.loaded": {
      const name = payloadString(payload, ["name"]);
      const scope = payloadString(payload, ["scope"]);
      const agent = resourceAgentLabel(payload, translate);
      if (name && agent) {
        return translate("chat.agentSkillLoaded", {
          agent,
          name,
          scope: scope ? `${scope} ` : "",
        });
      }
      return name ? translate("chat.skillLoaded", { name, scope: scope ? ` (${scope})` : "" }) : translate("chat.skillLoaded", { name: "", scope: "" });
    }
    case "capability.snapshot.updated":
      return translate("chat.capabilitySnapshot");
    case "vision_input_rejected": {
      const message = payloadString(payload, ["message"]);
      return message || translate("chat.imageInputRejected");
    }
    case "completed":
      return translate("chat.runCompleted");
    case "cancelled":
      return translate("chat.runCancelled");
    case "error": {
      const message = payloadString(payload, ["message", "code"]);
      return translate("chat.runFailedDetail", { message: message ? `: ${message}` : "" });
    }
    case "assistant_delta":
      return translate("chat.assistantStreamed");
    case "assistant.segment": {
      const compacted = payload.compacted === true;
      return `${translate("chat.assistantSegment")}${compacted ? translate("chat.assistantSegmentCompacted") : ""}`;
    }
    case "end":
      return translate("chat.eventReplayEnded");
    default:
      return translate("chat.unknownEvent");
  }
}

function statusTone(status: string) {
  if (status === "failed" || status === "interrupted") return "failed";
  if (status === "cancelled") return "cancelled";
  if (status === "completed" || status === "succeeded") return "completed";
  if (ACTIVE_RUN_STATUSES.has(status)) return "active";
  return "neutral";
}

/** Collapsed turn-process label: quiet for a normal answer, explicit when abnormal. */
function runStatusHeadline(run: Run, translate: Translate) {
  if (ACTIVE_RUN_STATUSES.has(run.status)) return translate("chat.turnProcessActive");
  if (run.status === "failed") return translate("chat.turnProcessFailed");
  if (run.status === "cancelled") return translate("chat.turnProcessStopped");
  if (run.status === "interrupted") return translate("chat.turnProcessInterrupted");
  return translate("chat.turnProcess");
}

function capabilitySummary(run: Run, translate: Translate) {
  const summary = run.capability_summary;
  if (!summary) return translate("chat.baseChat");
  const parts = [
    summary.permission_preset ? titleCase(summary.permission_preset) : null,
    summary.execution_backend ? titleCase(summary.execution_backend) : null,
    summary.model_id || null,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : translate("chat.capabilityCaptured");
}

function permissionDecisionLabel(decision: string, translate: Translate) {
  if (decision === "allow") return translate("chat.allow");
  if (decision === "interrupt") return translate("chat.ask");
  if (decision === "deny") return translate("chat.deny");
  return titleCase(decision);
}

function toolPermissionName(id: string, translate: Translate) {
  if (id === "workspace.read") return translate("chat.read");
  if (id === "workspace.write") return translate("chat.write");
  if (id === "shell.execute") return translate("chat.execute");
  if (id === "agent.task") return translate("chat.agentTask");
  if (id === "agent.script") return translate("chat.agentScript");
  return id;
}

function capabilityPermissions(run: Run) {
  return run.capability_summary?.tool_permissions || [];
}

export type ToolCallRowStatus = "running" | "completed" | "failed";

type ToolInputDetail = { label: string; value: string };
type ToolOutputDetail = { input: ToolInputDetail[]; preview: string[]; truncated: boolean; outputHidden: boolean };

/** Bounded tool detail carried by file-class and structural tool events. */
export type ToolDetail =
  | { kind: "write"; path: string; added: string[]; added_lines: number; truncated: boolean }
  | { kind: "edit"; path: string; removed: string[]; added: string[]; truncated: boolean }
  | { kind: "read"; path: string; preview?: string[]; lines?: number; truncated?: boolean }
  | ({ kind: "shell"; output_lines: number | null; exit_code: number | null } & Partial<ToolOutputDetail>)
  | ({ kind: "search"; pattern: string | null; matches: number | null } & Partial<ToolOutputDetail>)
  | ({ kind: "result"; output_lines: number | null } & ToolOutputDetail);

function toolInputDetails(value: unknown): ToolInputDetail[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is Record<string, unknown> => (
    isRecord(item) && typeof item.label === "string" && typeof item.value === "string"
  )).map((item) => ({ label: item.label as string, value: item.value as string }));
}

function toolOutputLines(value: unknown) {
  return Array.isArray(value) ? value.filter((line): line is string => typeof line === "string") : [];
}

function readToolDetail(payload: Record<string, unknown>): ToolDetail | null {
  const detail = payload.detail;
  if (!isRecord(detail)) return null;
  const kind = detail.kind;
  if (kind === "write" && typeof detail.path === "string" && Array.isArray(detail.added)) {
    return {
      kind: "write",
      path: detail.path,
      added: detail.added.filter((line): line is string => typeof line === "string"),
      added_lines: typeof detail.added_lines === "number" ? detail.added_lines : 0,
      truncated: detail.truncated === true,
    };
  }
  if (kind === "edit" && typeof detail.path === "string") {
    return {
      kind: "edit",
      path: detail.path,
      removed: Array.isArray(detail.removed) ? detail.removed.filter((line): line is string => typeof line === "string") : [],
      added: Array.isArray(detail.added) ? detail.added.filter((line): line is string => typeof line === "string") : [],
      truncated: detail.truncated === true,
    };
  }
  if (kind === "read" && typeof detail.path === "string") {
    return {
      kind: "read",
      path: detail.path,
      preview: Array.isArray(detail.preview) ? detail.preview.filter((line): line is string => typeof line === "string") : undefined,
      lines: typeof detail.lines === "number" ? detail.lines : undefined,
      truncated: detail.truncated === true,
    };
  }
  if (kind === "shell") {
    return {
      kind: "shell",
      output_lines: typeof detail.output_lines === "number" ? detail.output_lines : null,
      exit_code: typeof detail.exit_code === "number" ? detail.exit_code : null,
      preview: toolOutputLines(detail.preview),
      truncated: detail.truncated === true,
      outputHidden: detail.output_hidden === true,
      input: toolInputDetails(detail.input),
    };
  }
  if (kind === "search") {
    return {
      kind: "search",
      pattern: typeof detail.pattern === "string" ? detail.pattern : null,
      matches: typeof detail.matches === "number" ? detail.matches : null,
      preview: toolOutputLines(detail.preview),
      truncated: detail.truncated === true,
      outputHidden: detail.output_hidden === true,
      input: toolInputDetails(detail.input),
    };
  }
  if (kind === "result") {
    return {
      kind: "result",
      output_lines: typeof detail.output_lines === "number" ? detail.output_lines : null,
      preview: toolOutputLines(detail.preview),
      truncated: detail.truncated === true,
      outputHidden: detail.output_hidden === true,
      input: toolInputDetails(detail.input),
    };
  }
  return null;
}

export interface ToolCallRow {
  callId: string;
  /** Sequence of the call's first event, used to order the process list. */
  seq: number;
  name: string | null;
  detail: ToolDetail | null;
  agent: string | null;
  status: ToolCallRowStatus;
  durationMs: number | null;
  inputSummary: string | null;
  error: string | null;
  depth: number;
}

interface ToolCallDraft extends ToolCallRow {
  parent: string | null;
}
function formatDuration(milliseconds: number) {
  return milliseconds < 1000 ? `${Math.round(milliseconds)}ms` : `${(milliseconds / 1000).toFixed(1)}s`;
}

/** Explicit identity of one tool call, or null when the payload carries none. */
function explicitToolCallKey(payload: Record<string, unknown>): string | null {
  const explicit = payloadString(payload, ["tool_call_id"]);
  if (explicit) return explicit;
  if (isRecord(payload.call)) {
    const callId = payloadString(payload.call, ["id"]);
    if (callId) return callId;
  }
  return payloadString(payload, ["tool_id"]);
}

/**
 * Identity for one tool event. Legacy payloads carry no call id at all, so a
 * started event opens a name-scoped slot and the following completion or failure
 * closes it; otherwise the two halves of one call would become two rows.
 */
function toolCallKey(
  payload: Record<string, unknown>,
  event: RunEvent,
  fallback: { open(name: string): string; close(name: string): string },
): string | null {
  const explicit = explicitToolCallKey(payload);
  if (explicit) return explicit;
  const name = eventToolLabel(payload) || eventToolName(payload) || "tool";
  return event.kind === "tool.started" ? fallback.open(name) : fallback.close(name);
}

export interface ReasoningGroup {
  seq: number;
  key: string;
  text: string;
  modelCallId?: string;
}

/** Merge each contiguous run of reasoning chunks into one disclosure. */
export function reasoningGroups(events: RunEvent[]): ReasoningGroup[] {
  const groups: ReasoningGroup[] = [];
  let previous: RunEvent | null = null;
  for (const event of events) {
    if (event.kind !== "assistant_reasoning") {
      previous = event;
      continue;
    }
    const text = typeof event.payload.text === "string" ? event.payload.text : "";
    const modelCallId = typeof event.payload.model_call_id === "string" ? event.payload.model_call_id : undefined;
    const previousGroup = groups.at(-1);
    const contiguous = previous?.kind === "assistant_reasoning"
      && previousGroup !== undefined
      && previousGroup?.modelCallId === modelCallId;
    previous = event;
    if (!text) continue;
    if (contiguous) {
      const current = groups[groups.length - 1]!;
      groups[groups.length - 1] = { ...current, text: current.text + text };
      continue;
    }
    groups.push({ seq: event.sequence ?? Number.MAX_SAFE_INTEGER, key: `reasoning:${event.sequence ?? groups.length}`, text, modelCallId });
  }
  return groups;
}

function lastLine(text: string) {
  const visible = text.trimEnd();
  const newline = visible.lastIndexOf("\n");
  return newline === -1 ? visible : visible.slice(newline + 1);
}

function firstLine(text: string) {
  const newline = text.indexOf("\n");
  return newline === -1 ? text : text.slice(0, newline);
}

/** Pair id-less legacy events by tool name and arrival order. */
function toolCallFallback() {
  const counters = new Map<string, number>();
  const open = new Map<string, string[]>();
  return {
    open(name: string): string {
      const next = (counters.get(name) ?? 0) + 1;
      counters.set(name, next);
      const key = `${name}#${next}`;
      open.set(name, [...(open.get(name) ?? []), key]);
      return key;
    },
    close(name: string): string {
      const pending = open.get(name) ?? [];
      if (pending.length === 0) return this.open(name);
      open.set(name, pending.slice(1));
      return pending[0]!;
    },
  };
}

export interface ToolCardParts {
  path: string | null;
  meta: string;
  truncated: boolean;
  input: ToolInputDetail[];
  outputHidden: boolean;
  lines: { sign: string; line: string }[];
}

/** Path, size label, and content lines for a card; `lines` empty means not collapsible. */
export function toolCardParts(detail: ToolDetail): ToolCardParts {
  if (detail.kind === "shell" || detail.kind === "search" || detail.kind === "result") {
    return {
      path: null,
      meta: "",
      truncated: detail.truncated === true,
      input: detail.input ?? [],
      outputHidden: detail.outputHidden === true,
      lines: (detail.preview ?? []).map((line) => ({ sign: " ", line })),
    };
  }
  if (detail.kind === "read") {
    return {
      path: detail.path,
      meta: detail.lines === undefined ? "" : `${detail.lines} lines`,
      truncated: detail.truncated === true,
      input: [],
      outputHidden: false,
      lines: (detail.preview ?? []).map((line) => ({ sign: " ", line })),
    };
  }
  if (detail.kind === "write") {
    return {
      path: detail.path,
      meta: `+${detail.added_lines || detail.added.length}`,
      truncated: detail.truncated,
      input: [],
      outputHidden: false,
      lines: detail.added.map((line) => ({ sign: "+", line })),
    };
  }
  return {
    path: detail.path,
    meta: `-${detail.removed.length} +${detail.added.length}`,
    truncated: detail.truncated,
    input: [],
    outputHidden: false,
    lines: [
      ...detail.removed.map((line) => ({ sign: "-", line })),
      ...detail.added.map((line) => ({ sign: "+", line })),
    ],
  };
}

/** `matches` is a count of output lines; the noun depends on what the tool lists. */
const SEARCH_COUNT_UNITS: Record<string, CountUnit> = {
  grep: "matches",
  glob: "results",
  fs_search: "results",
  ls: "outputLines",
};

type CountUnit = "matches" | "results" | "outputLines";

const COUNT_UNIT_KEYS: Record<CountUnit, { one: MessageKey; other: MessageKey }> = {
  matches: { one: "chat.toolCountMatchesOne", other: "chat.toolCountMatches" },
  results: { one: "chat.toolCountResultsOne", other: "chat.toolCountResults" },
  outputLines: { one: "chat.toolCountOutputLinesOne", other: "chat.toolCountOutputLines" },
};

function countLabel(t: Translate, unit: CountUnit, count: number): string {
  return t(count === 1 ? COUNT_UNIT_KEYS[unit].one : COUNT_UNIT_KEYS[unit].other, { count });
}

/** Structural facts for tools whose result carries no file content. */
function ToolDetailBody({ detail, toolName, t }: { detail: ToolDetail; toolName: string | null; t: Translate }) {
  if (detail.kind === "shell") {
    return (
      <div className="run-tool-detail run-tool-shell">
        {detail.exit_code !== null && <span className={`run-tool-exit ${detail.exit_code === 0 ? "ok" : "failed"}`}>exit {detail.exit_code}</span>}
        {detail.output_lines !== null && <span className="run-tool-meta">{countLabel(t, "outputLines", detail.output_lines)}</span>}
      </div>
    );
  }
  if (detail.kind === "search") {
    const unit = (toolName && SEARCH_COUNT_UNITS[toolName]) || "results";
    return (
      <div className="run-tool-detail run-tool-search">
        {detail.pattern && <code className="run-tool-pattern">{detail.pattern}</code>}
        {detail.matches !== null && <span className="run-tool-meta">{countLabel(t, unit, detail.matches)}</span>}
      </div>
    );
  }
  return null;
}

/** One tool row: the row toggles its result, the path opens the file. */
const ToolRow = memo(function ToolRow({ row, parts, onOpenPath, t }: {
  row: ToolCallRow;
  parts: ToolCardParts | null;
  onOpenPath?: ((path: string, anchor?: HTMLElement) => void) | undefined;
  t: Translate;
}) {
  const [open, setOpen] = useState(false);
  const collapsible = parts !== null && (parts.lines.length > 0 || parts.input.length > 0 || parts.outputHidden);
  const contentId = `tool-result-${row.callId}`;
  const stateLabel = row.status === "running" ? t("chat.toolStateRunning") : row.status === "failed" ? t("chat.toolStateFailed") : t("chat.toolStateCompleted");
  const head = (
    <>
      <span className="run-tool-chevron-slot" aria-hidden="true">
        {collapsible && <ChevronRight className="run-tool-chevron" size={14} strokeWidth={2} data-open={open || undefined} />}
      </span>
      <span className={`run-tool-dot ${row.status}`} aria-hidden="true" />
      <strong>{row.agent ? `${row.agent} · ` : ""}{row.name || t("chat.toolCall")}</strong>
      <span className={`run-tool-state ${row.status}`}>{stateLabel}</span>
      {row.durationMs !== null && <span className="run-tool-duration">{formatDuration(row.durationMs)}</span>}
    </>
  );
  const path = parts?.path ?? null;
  return (
    <li className={`run-tool-row ${row.status}`} style={row.depth ? { marginInlineStart: `${row.depth * 18}px` } : undefined}>
      <div className="run-tool-summary">
        {collapsible ? (
          <button
            type="button"
            className="run-tool-toggle"
            aria-expanded={open}
            aria-controls={contentId}
            onClick={() => setOpen((value) => !value)}
          >
            {head}
          </button>
        ) : head}
        {path && onOpenPath && (
          <button
            type="button"
            className="run-tool-path"
            onClick={(event) => onOpenPath(path, event.currentTarget)}
            title={t("chat.openReference", { value: path })}
            aria-label={t("chat.openReference", { value: path })}
          >
            {path}
          </button>
        )}
        {path && !onOpenPath && <span className="run-tool-path-static">{path}</span>}
        {parts?.meta && <span className="run-tool-meta">{parts.meta}</span>}
        {collapsible && parts.truncated && <span className="run-tool-meta">{t("chat.toolDetailsTruncated")}</span>}
        {row.inputSummary && (!row.detail || row.detail.kind === "shell" || row.detail.kind === "result") && <code className="run-timeline-tool-input">{row.inputSummary}</code>}
        {row.error && <span className="run-timeline-error">{row.error}</span>}
      </div>
      {row.detail && (row.detail.kind === "shell" || row.detail.kind === "search") && <ToolDetailBody detail={row.detail} toolName={row.name} t={t} />}
      {collapsible && parts && (
        <div id={contentId} className="run-tool-expanded" hidden={!open}>
          {parts.input.length > 0 && <section className="run-tool-expanded-section">
            <strong>{t("chat.toolInputDetails")}</strong>
            <dl>{parts.input.map((input) => <div key={input.label}>
              <dt>{input.label}</dt>
              <dd><code>{input.value}</code></dd>
            </div>)}</dl>
          </section>}
          {(parts.lines.length > 0 || parts.outputHidden) && <section className="run-tool-expanded-section">
            <strong>{t("chat.toolOutputDetails")}</strong>
            {parts.outputHidden
              ? <p className="run-tool-output-hidden">{t("chat.toolOutputNotRetained")}</p>
              : <pre className="run-tool-diff">{parts.lines.map((entry, index) => (
              <span key={index} className={entry.sign === "+" ? "added" : entry.sign === "-" ? "removed" : "context"}>{entry.sign} {entry.line}{"\n"}</span>
              ))}</pre>}
          </section>}
        </div>
      )}
    </li>
  );
});

/** Collapse tool.started/completed/failed events into one row per call. */
export function toolCallRows(events: RunEvent[], translate: Translate): ToolCallRow[] {
  const order: string[] = [];
  const drafts = new Map<string, ToolCallDraft>();
  const fallback = toolCallFallback();
  for (const event of events) {
    if (!event.kind.startsWith("tool.")) continue;
    const payload = (isRecord(event.payload) ? event.payload : {}) as Record<string, unknown>;
    const callId = toolCallKey(payload, event, fallback);
    if (!callId) continue;
    let draft = drafts.get(callId);
    if (!draft) {
      draft = { callId, seq: event.sequence ?? Number.MAX_SAFE_INTEGER, name: null, detail: null, agent: null, status: "running", durationMs: null, inputSummary: null, error: null, depth: 0, parent: null };
      drafts.set(callId, draft);
      order.push(callId);
    }
    const detail = readToolDetail(payload);
    if (detail) draft.detail = detail;
    const parent = payloadString(payload, ["parent_tool_call_id"]);
    if (parent) draft.parent = parent;
    const label = eventToolLabel(payload);
    if (label && !draft.name) draft.name = label;
    const agent = eventAgentLabel(payload, translate);
    if (agent && !draft.agent) draft.agent = agent;
    if (!draft.inputSummary) draft.inputSummary = eventToolInputSummary(payload);
    if (event.kind === "tool.completed") {
      draft.status = "completed";
      const duration = payload.duration_ms;
      if (typeof duration === "number" && duration >= 0) draft.durationMs = duration;
    }
    if (event.kind === "tool.failed") {
      draft.status = "failed";
      draft.error = eventErrorMessage(payload);
    }
  }

  const delegateIds = new Set(order.filter((callId) => drafts.get(callId)?.name === "task"));  const depthOf = (callId: string): number => {
    let depth = 0;
    let current = drafts.get(callId)?.parent ?? null;
    const seen = new Set([callId]);
    while (current && drafts.has(current) && !seen.has(current) && depth < MAX_TOOL_EVENT_DEPTH) {
      seen.add(current);
      depth += 1;
      current = drafts.get(current)?.parent ?? null;
    }
    return depth;
  };

  return order.map((callId) => {
    const draft = drafts.get(callId)!;
    if (!draft.agent) {
      let ancestor = draft.parent;
      const seen = new Set([callId]);
      let delegated = false;
      while (ancestor && drafts.has(ancestor) && !seen.has(ancestor)) {
        seen.add(ancestor);
        if (delegateIds.has(ancestor)) { delegated = true; break; }
        ancestor = drafts.get(ancestor)?.parent ?? null;
      }
      draft.agent = delegated ? translate("chat.childAgent") : null;
    }
    return { ...draft, depth: depthOf(callId) };
  });
}

export const RunTimeline = memo(function RunTimeline({ run, approvals, messages = [], onInterjectionEvents, onAssistantReplyEvents, onRunUsage, onOpenPath, onOpenReference, onPreviewAttachment, density = "standard", showCapabilitySummary = true, activity, showReasoning = true }: { run: Run; approvals: Approval[]; messages?: Message[]; onInterjectionEvents?: (messageIds: string[]) => void; onAssistantReplyEvents?: (runId: string, visible: boolean) => void; onRunUsage?: (runId: string, usage: RunUsageSummary | null) => void; onOpenPath?: (path: string, anchor?: HTMLElement) => void; onOpenReference?: OpenChatReference; onPreviewAttachment?: (attachment: MessageAttachment) => void; density?: ChatDensity; showCapabilitySummary?: boolean; activity?: "thinking" | "responding"; showReasoning?: boolean }) {
  const { t } = useI18n();
  const active = ACTIVE_RUN_STATUSES.has(run.status);
  const hasRunInterjectionCandidateForRun = messages.some((message) => (
    message.role === "user"
    && message.queue_state === "applied"
    && (message.run_id === run.id || message.interjection_run_id === run.id)
  )) || hasRunInterjectionCandidate(messages, run.id);
  /** Compact shows the answer and leaves the process one click away; failures stay
   *  collapsed there too, because the headline and error line already say why. */
  const defaultProcessOpen = density === "compact"
    ? false
    : ACTIVE_RUN_STATUSES.has(run.status) || run.status === "failed" || run.status === "interrupted";
  const [processOpen, setProcessOpen] = useState(defaultProcessOpen);
  const manuallyCollapsedRef = useRef(false);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const approvalsForRun = approvals.filter((approval) => approval.run_id === run.id);
  const pendingApproval = approvalsForRun.find((approval) => approval.status === "pending");
  const tone = statusTone(run.status);
  const permissions = capabilityPermissions(run);

  useEffect(() => {
    setProcessOpen(defaultProcessOpen);
    manuallyCollapsedRef.current = false;
  }, [run.id, run.status, defaultProcessOpen]);

  useEffect(() => {
    const active = ACTIVE_RUN_STATUSES.has(run.status);
    if (!active) return;
    setLoading(true);
    setError(null);
    const stream = api.events(run.id, (event) => {
      if (event.kind === "end") {
        setLoaded(true);
        setLoading(false);
        return;
      }
      setEvents((current) => {
        if (event.sequence !== null && current.some((item) => item.sequence === event.sequence)) return current;
        return [...current, event];
      });
    });
    return () => {
      stream.close();
      setLoading(false);
    };
  }, [run.id, run.status]);

  useEffect(() => {
    if (ACTIVE_RUN_STATUSES.has(run.status) || (!processOpen && !hasRunInterjectionCandidateForRun)) return;
    if (loaded) return;
    setLoading(true);
    setError(null);
    {
      let cancelled = false;
      api.runEventLog(run.id)
        .then((log) => {
          if (cancelled) return;
          setEvents(log.events);
          setLoaded(true);
          setLoading(false);
        })
        .catch((loadError: Error) => {
          if (cancelled) return;
          setError(loadError.message);
          setLoaded(true);
          setLoading(false);
        });
      return () => {
        cancelled = true;
        setLoading(false);
      };
    }
  }, [processOpen, hasRunInterjectionCandidateForRun, loaded, run.id, run.status]);

  const visibleEvents = useMemo(() => userVisibleTimelineEvents(events), [events]);
  const messageById = useMemo(() => new Map(messages.map((message) => [message.id, message])), [messages]);
  const eventInterjectionMessageIds = useMemo(() => new Set(
    visibleEvents.flatMap((event) => event.kind === "user.interjection" ? event.payload.message_ids || [] : [])
      .filter((id) => {
        const message = messageById.get(id);
        if (!message || message.role !== "user" || message.queue_state === "failed") return false;
        if (message.queue_state === "applied") return message.run_id === run.id || message.interjection_run_id === run.id;
        return ["pending", "claimed"].includes(message.queue_state || "")
          && message.interjection_run_id === run.id;
      }),
  ), [messageById, run.id, visibleEvents]);
  const hasAppliedInterjection = eventInterjectionMessageIds.size > 0 || messages.some((message) => (
    message.role === "user"
    && message.queue_state === "applied"
    && (message.run_id === run.id || message.interjection_run_id === run.id)
  ));
  const isOwnedInterjection = useCallback((message: Message | undefined) => {
    if (!message || message.role !== "user") return false;
    if (message.queue_state === "failed") return false;
    if (message.queue_state === "applied") {
      return message.run_id === run.id || message.interjection_run_id === run.id;
    }
    return ["pending", "claimed"].includes(message.queue_state || "")
      && (message.interjection_run_id || message.run_id) === run.id
      && (active || eventInterjectionMessageIds.has(message.id));
  }, [active, eventInterjectionMessageIds, run.id]);
  const unrepresentedInterjections = useMemo(() => messages.filter((message) => (
    isOwnedInterjection(message)
    && !eventInterjectionMessageIds.has(message.id)
  )), [eventInterjectionMessageIds, isOwnedInterjection, messages]);
  const latestUsage = useMemo<RunUsageSummary | null>(() => {
    const event = visibleEvents
      .filter((item) => item.kind === "model_usage")
      .reduce<Extract<RunEvent, { kind: "model_usage" }> | null>((latest, item) => (
        item.kind === "model_usage" && (!latest || (item.sequence ?? -1) > (latest.sequence ?? -1)) ? item : latest
      ), null);
    if (!event) return null;
    const value = (key: "input_tokens" | "output_tokens" | "total_tokens") => (
      typeof event.payload[key] === "number" && Number.isFinite(event.payload[key]) ? event.payload[key]! : null
    );
    return { input_tokens: value("input_tokens"), output_tokens: value("output_tokens"), total_tokens: value("total_tokens") };
  }, [visibleEvents]);
  useLayoutEffect(() => {
    const ids = events.flatMap((event) => event.kind === "user.interjection" ? event.payload.message_ids || [] : [])
      .filter((id) => {
        const message = messageById.get(id);
        return message?.role === "user"
          && message.queue_state !== "failed"
          && (message.run_id === run.id
            || message.interjection_run_id === run.id
            || (!message.run_id && !message.interjection_run_id));
      });
    if (ids.length) onInterjectionEvents?.(ids);
  }, [events, messageById, onInterjectionEvents, run.id]);
  useEffect(() => onRunUsage?.(run.id, latestUsage), [latestUsage, onRunUsage, run.id]);
  useEffect(() => () => onAssistantReplyEvents?.(run.id, false), [onAssistantReplyEvents, run.id]);
  useEffect(() => {
    if (density === "compact" && active && !manuallyCollapsedRef.current
      && (unrepresentedInterjections.length > 0 || events.some((event) => event.kind === "assistant_delta" || event.kind === "user.interjection"))) {
      setProcessOpen(true);
    }
  }, [active, density, events, hasAppliedInterjection, unrepresentedInterjections.length]);
  const toolRows = useMemo(() => toolCallRows(visibleEvents, t), [visibleEvents, t, run.status]);
  const reasoningList = useMemo(() => showReasoning ? reasoningGroups(visibleEvents) : [], [visibleEvents, showReasoning]);
  const noteEvents = useMemo(() => visibleEvents.filter((event) => (
    event.kind === "approval_required"
    || event.kind === "approval_resolved"
    || event.kind === "skill.loaded"
    || event.kind === "context_compacted"
    || event.kind === "vision_input_rejected"
    || event.kind === "model_usage"
    || event.kind === "error"
    || (event.kind === "runtime" && isRecord(event.payload) && (event.payload.phase === "mcp_loaded" || event.payload.phase === "agent_loaded"))
  )), [visibleEvents]);
  const processItems = useMemo(() => {
    const items: { seq: number; key: string; row: ToolCallRow | null; event: RunEvent | null; reasoning: ReasoningGroup | null; replyText?: string; replyStartsTurn?: boolean; interjection?: Message; continuation?: true }[] = [];
    const latestUsageEvent = noteEvents
      .filter((event) => event.kind === "model_usage")
      .sort((left, right) => (left.sequence ?? -1) - (right.sequence ?? -1))
      .at(-1);
    for (const row of toolRows) {
      items.push({ seq: row.seq, key: `call:${row.callId}`, row, event: null, reasoning: null });
    }
    for (const event of noteEvents) {
      if (event.kind !== "model_usage") items.push({ seq: event.sequence ?? Number.MAX_SAFE_INTEGER, key: `note:${event.sequence ?? event.kind}`, row: null, event, reasoning: null });
    }
    for (const group of reasoningList) items.push({ seq: group.seq, key: group.key, row: null, event: null, reasoning: group });
    const hasAssistantReplyEvents = visibleEvents.some((event) => assistantReplyText(event));
    if (active || hasAppliedInterjection || hasAssistantReplyEvents) {
      let replyText = "";
      let replyStart = 0;
      let replyModelCallId: string | undefined;
      let assistantTurnHasReply = false;
      const flushReply = () => {
        if (!replyText) return;
        items.push({
          seq: replyStart,
          key: `reply:${replyStart}`,
          row: null,
          event: null,
          reasoning: null,
          replyText,
          replyStartsTurn: !assistantTurnHasReply,
        });
        assistantTurnHasReply = true;
        replyText = "";
        replyModelCallId = undefined;
      };
      for (const event of visibleEvents) {
        if (event.kind === "assistant_delta" || event.kind === "assistant.segment") {
          const text = assistantReplyText(event);
          if (text) {
            const modelCallId = typeof event.payload.model_call_id === "string" ? event.payload.model_call_id : undefined;
            if (replyText && modelCallId !== replyModelCallId) flushReply();
            if (!replyText) replyStart = event.sequence ?? Number.MAX_SAFE_INTEGER;
            if (!replyText) replyModelCallId = modelCallId;
            replyText += text;
          }
          continue;
        }
        if (event.kind === "model_usage") continue;
        flushReply();
        if (event.kind === "user.interjection") {
          assistantTurnHasReply = false;
          for (const messageId of event.payload.message_ids || []) {
            const message = messageById.get(messageId);
            if (message) items.push({ seq: event.sequence ?? Number.MAX_SAFE_INTEGER, key: `interjection:${messageId}`, row: null, event, reasoning: null, interjection: message });
          }
          if ((event.payload.message_ids || []).some((messageId) => messageById.has(messageId))) {
            items.push({ seq: event.sequence ?? Number.MAX_SAFE_INTEGER, key: `continuation:${event.sequence ?? event.kind}`, row: null, event, reasoning: null, continuation: true });
          }
        }
      }
      flushReply();
    }
    for (const message of unrepresentedInterjections) {
      items.push({ seq: Number.MAX_SAFE_INTEGER, key: `interjection:${message.id}`, row: null, event: null, reasoning: null, interjection: message });
    }
    const orderedItems = items.sort((a, b) => a.seq - b.seq);
    if (latestUsageEvent) orderedItems.push({ seq: latestUsageEvent.sequence ?? Number.MAX_SAFE_INTEGER, key: `usage:${latestUsageEvent.sequence ?? latestUsageEvent.kind}`, row: null, event: latestUsageEvent, reasoning: null });
    return orderedItems;
  }, [active, hasAppliedInterjection, toolRows, noteEvents, unrepresentedInterjections, reasoningList, visibleEvents, messageById]);
  const compactConversationItems = useMemo(() => processItems.filter((item) => item.replyText || item.interjection), [processItems]);
  const showCompactConversation = !active && hasAppliedInterjection && loaded && (compactConversationItems.length > 0 || run.error_code === "user_cancelled");
  useLayoutEffect(() => {
    const hasReply = events.some((event) => assistantReplyText(event));
    onAssistantReplyEvents?.(run.id, hasReply && (processOpen || showCompactConversation));
  }, [events, onAssistantReplyEvents, processOpen, run.id, showCompactConversation]);
  const hasProcessContent = toolRows.length > 0 || noteEvents.length > 0 || reasoningList.length > 0 || processItems.some((item) => item.replyText || item.interjection) || (hasAppliedInterjection && run.error_code === "user_cancelled");
  const streamingReasoningKey = active ? reasoningList.at(-1)?.key ?? null : null;
  const mayHaveProcess = active || hasProcessContent || processOpen || (!loaded && (run.side_effect_event_count > 0 || (run.reasoning_event_count ?? 0) > 0));
  const runningTool = toolRows.filter((row) => row.status === "running").at(-1);
  const completedToolCount = toolRows.filter((row) => row.status === "completed").length;
  const activityLabel = !active || !activity ? null
    : pendingApproval || run.status === "waiting_approval" ? t("chat.waitingApproval")
    : run.status === "queued" ? t("chat.waitingExecution")
    : run.status === "resolving" ? t("chat.preparingReply")
    : run.status === "resuming" ? t("chat.resumingApproval")
    : runningTool ? t("chat.executingTool", { tool: runningTool.name || t("chat.toolCall") })
    : t(activity === "thinking" ? "chat.thinking" : "chat.modelResponding");

  return <section className={`run-timeline ${tone}`} aria-label={t("chat.runTimeline", { sequence: run.sequence })}>
    <div className="run-timeline-summary">
      <div className="run-timeline-title">
        {ACTIVE_RUN_STATUSES.has(run.status) && <span className="pulse" aria-hidden="true" />}
        <strong role={activityLabel ? "status" : undefined} aria-live={activityLabel ? "polite" : undefined}>{activityLabel || runStatusHeadline(run, t)}</strong>
        {pendingApproval && <span className="run-timeline-badge">{t("chat.approvalNeeded")}</span>}
      </div>
      {run.status === "cancelled" && <span className="run-timeline-detail-line">{t("chat.runCancelledBeforeComplete")}</span>}
      {activity && completedToolCount > 0 && <span className="run-timeline-detail-line">{t("chat.completedTools", { count: completedToolCount })}</span>}
      {(showCapabilitySummary || (run.error_message && run.error_code !== "user_cancelled")) && <span className="run-timeline-detail-line">{showCapabilitySummary && capabilitySummary(run, t)}{run.error_message && run.error_code !== "user_cancelled" ? `${showCapabilitySummary ? " · " : ""}${run.error_message}` : ""}</span>}
    </div>
    {mayHaveProcess && <button type="button" className="run-timeline-toggle" aria-expanded={processOpen} onClick={() => setProcessOpen((value) => { const next = !value; if (!next) manuallyCollapsedRef.current = true; return next; })}>
      {processOpen ? t("chat.hideProcess", { count: processItems.length }) : t("chat.showProcess")}
    </button>}
    {!processOpen && showCompactConversation && <ol className="run-tool-rows run-timeline-conversation">
      {compactConversationItems.map((item) => item.replyText
        ? <li key={item.key} className="run-process-reply message assistant">
          {item.replyStartsTurn && <div className="message-role"><Bot size={15} strokeWidth={1.8} role="img" aria-label={t("chat.assistant")} /></div>}
          <div className="message-content">
            <AssistantMessageMarkdown content={item.replyText} streaming={false} onOpenReference={onOpenReference} />
          </div>
        </li>
        : item.interjection
          ? <li key={item.key} className="run-process-interjection">
            <MessageView message={item.interjection} onPreviewImage={onPreviewAttachment} onOpenReference={onOpenReference} />
          </li>
          : null)}
      {run.status === "cancelled" && hasAppliedInterjection && run.error_code === "user_cancelled" && <li className="run-process-cancelled-note">{run.error_message || "The Run was cancelled by the user"}</li>}
    </ol>}
    {processOpen && <div className="run-timeline-process">
      {(permissions.length > 0 || (run.error_message && run.error_code !== "user_cancelled")) && <div className="run-timeline-process-meta">
        {permissions.length > 0 && <span className="run-timeline-permissions" aria-label={t("chat.permissions")}>
          {permissions.map((permission) => <span key={permission.id} className={`run-timeline-permission ${permission.decision}`}>
            {toolPermissionName(permission.id, t)}: {permissionDecisionLabel(permission.decision, t)}
          </span>)}
        </span>}
        {run.error_message && run.error_code !== "user_cancelled" && <span className="run-timeline-error">{run.error_message}</span>}
      </div>}
      {loading && !processItems.length && <p>{t("chat.loadingEventLog")}</p>}
      {!loading && loaded && !processItems.length && <p>{t("chat.noToolEvents")}</p>}
      {processItems.length > 0 && <ol className="run-tool-rows">
        {processItems.map((item) => {
          if (item.row) {
            const row = item.row;
            const parts = row.detail ? toolCardParts(row.detail) : null;
            return <ToolRow key={item.key} row={row} parts={parts} onOpenPath={onOpenPath} t={t} />;
          }
          if (item.replyText) {
            return <li key={item.key} className="run-process-reply message assistant">
              {item.replyStartsTurn && <div className="message-role"><Bot size={15} strokeWidth={1.8} role="img" aria-label={t("chat.assistant")} /></div>}
              <div className="message-content">
                <AssistantMessageMarkdown content={item.replyText} streaming={active} onOpenReference={onOpenReference} />
              </div>
            </li>;
          }
          if (item.interjection) {
            return <li key={item.key} className="run-process-interjection">
              <MessageView message={item.interjection} onPreviewImage={onPreviewAttachment} onOpenReference={onOpenReference} />
            </li>;
          }
          if (item.continuation) {
            return <li key={item.key} className="run-process-continuation">{t("chat.runContinues")}</li>;
          }
          if (item.reasoning) {
            const group = item.reasoning;
            const streaming = group.key === streamingReasoningKey;
            return <li key={item.key} className="run-process-reasoning">
              <details className="run-reasoning">
                <summary>
                  <span className="run-tool-chevron-slot" aria-hidden="true" />
                  <span className="run-tool-dot note" aria-hidden="true" />
                  <strong>{streaming ? t("chat.reasoningRunning") : t("chat.reasoningTitle")}</strong>
                  <span className="run-reasoning-summary">{streaming ? lastLine(group.text) : firstLine(group.text)}</span>
                </summary>
                <div className="run-reasoning-body">{group.text}</div>
              </details>
            </li>;
          }
          const event = item.event!;
          const dot = event.kind === "error" || event.kind === "vision_input_rejected" ? "failed" : event.kind === "approval_required" ? "running" : "note";
          return <li key={item.key} className="run-process-note">
            <span className="run-tool-chevron-slot" aria-hidden="true" />
            <span className={`run-tool-dot ${dot}`} aria-hidden="true" />
            <span>{runEventTimelineLabel(event, t)}</span>
          </li>;
        })}
        {run.status === "cancelled" && hasAppliedInterjection && run.error_code === "user_cancelled" && <li className="run-process-cancelled-note">{run.error_message || "The Run was cancelled by the user"}</li>}
      </ol>}
      {error && <p className="run-timeline-error">{error}</p>}
    </div>}
  </section>;
});
