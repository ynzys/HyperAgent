import type { RunEvent } from "./api";

/**
 * Whether a finished tool call may have changed files under the project.
 *
 * The preview rail keeps directory listings and open file contents cached, so it has to be
 * told when a Run could have moved the ground under it. The backend already classifies
 * results by shape (`write` / `edit` / `read` / `shell` / `search`); anything it cannot
 * classify may still be an MCP or custom tool that writes, so those count as well.
 */
const MUTATING_TOOL_KINDS = new Set(["write", "edit", "shell"]);

export function toolMayChangeWorkspace(event: RunEvent): boolean {
  if (event.kind !== "tool.completed") return false;
  const payload = event.payload;
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return false;
  const record = payload as Record<string, unknown>;
  if (record.ui_action && typeof record.ui_action === "object" && !Array.isArray(record.ui_action)) return false;
  const detail = record.detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) return true;
  return MUTATING_TOOL_KINDS.has(String((detail as Record<string, unknown>).kind));
}
