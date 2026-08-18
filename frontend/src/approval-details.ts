import { enUS } from "./i18n/locales/en-US";

type ToolDetail = { label: string; value: string };
type ToolActionSummary = { index?: number; name?: string; summary?: string; details?: ToolDetail[] } & Record<string, unknown>;

const SAFE_ARG_LABELS: Array<[string, string]> = [
  ["file_path", "path"],
  ["path", "path"],
  ["pattern", "pattern"],
  ["glob", "glob"],
  ["offset", "offset"],
  ["limit", "limit"],
  ["command", "command"],
];

const DEFAULT_TOOL_CALL_LABEL: string = enUS["chat.toolCall"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function safeValue(value: unknown) {
  let text: string | null = null;
  if (typeof value === "string") text = value.trim();
  if (typeof value === "number" || typeof value === "boolean") text = String(value);
  if (!text) return null;
  return text.length <= 120 ? text : `${text.slice(0, 117)}...`;
}

export function approvalToolActions(actionPayload: Record<string, unknown>) {
  const actions = Array.isArray(actionPayload.tool_summaries) && actionPayload.tool_summaries.length
    ? actionPayload.tool_summaries
    : Array.isArray(actionPayload.tools)
      ? actionPayload.tools
      : actionPayload.tool ? [actionPayload.tool] : [];
  if (!Array.isArray(actionPayload.review_summaries)) return actions;

  const reviewDetails = new Map(
    actionPayload.review_summaries
      .filter((item): item is ToolActionSummary => isRecord(item) && typeof item.index === "number" && Array.isArray(item.details))
      .map((item) => [item.index, item.details]),
  );
  return actions.map((action, position) => {
    if (!isRecord(action)) return action;
    const index = typeof action.index === "number" ? action.index : position + 1;
    const details = reviewDetails.get(index);
    return details ? { ...action, details } : action;
  });
}

export function approvalToolName(action: unknown, fallbackLabel = DEFAULT_TOOL_CALL_LABEL) {
  if (!isRecord(action) || typeof action.name !== "string" || !action.name.trim()) return fallbackLabel;
  return action.name.trim();
}

export function approvalToolDetails(action: unknown): ToolDetail[] {
  if (!isRecord(action)) return [];
  if (Array.isArray(action.details)) {
    const details = action.details
      .filter((item): item is ToolDetail => isRecord(item) && typeof item.label === "string" && typeof item.value === "string")
      .map((item) => ({ label: item.label.trim(), value: item.value.trim() }))
      .filter((item) => item.label && item.value);
    if (details.length) return details;
  }
  const args = isRecord(action.args) ? action.args : {};
  const details: ToolDetail[] = [];
  const seen = new Set<string>();
  for (const [key, label] of SAFE_ARG_LABELS) {
    if (!(key in args)) continue;
    const value = safeValue(args[key]);
    if (!value) continue;
    const safeLabel = seen.has(label) ? key : label;
    seen.add(safeLabel);
    details.push({ label: safeLabel, value });
  }
  return details;
}

export function approvalToolSummary(action: unknown, fallbackLabel = DEFAULT_TOOL_CALL_LABEL) {
  if (isRecord(action) && typeof action.summary === "string" && action.summary.trim()) return action.summary.trim();
  const name = approvalToolName(action, fallbackLabel);
  const details = approvalToolDetails(action);
  return [name, ...details.map((detail) => `${detail.label}=${detail.value}`)].join(" ");
}

export function approvalToolListSummary(actions: unknown[], fallbackLabel = DEFAULT_TOOL_CALL_LABEL) {
  const summaries = actions.map((action) => approvalToolSummary(action, fallbackLabel)).filter(Boolean);
  return summaries.length ? summaries.join(", ") : fallbackLabel;
}
