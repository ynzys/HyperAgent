import { useEffect, useMemo, useState } from "react";
import { api, type Approval, type Run, type RunEvent } from "./api";
import { approvalToolActions, approvalToolListSummary } from "./approval-details";

const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);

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

function toolNamesFromList(tools: unknown) {
  if (!Array.isArray(tools) || !tools.length) return null;
  return approvalToolListSummary(tools);
}

function approvalToolName(payload: Record<string, unknown>) {
  const stableTool = eventToolName(payload);
  if (stableTool) return stableTool;
  const publicTools = toolNamesFromList(payload.tools);
  if (publicTools) return publicTools;
  const approval = payload.approval;
  if (!isRecord(approval) || !isRecord(approval.action_payload)) return null;
  return toolNamesFromList(approvalToolActions(approval.action_payload));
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

function mcpLoadedLabel(payload: Record<string, unknown>) {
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
  const label = serverLabels.length ? serverLabels.join(", ") : "MCP servers";
  return `MCP loaded: ${label}${toolCount === null ? "" : ` - ${toolCount} tools`}`;
}

export function runEventTimelineLabel(event: RunEvent) {
  const payload = (isRecord(event.payload) ? event.payload : {}) as Record<string, unknown>;
  switch (event.kind) {
    case "runtime": {
      const phase = payloadString(payload, ["phase", "status"]);
      if (phase === "mcp_loaded") return mcpLoadedLabel(payload);
      return phase ? `Runtime: ${phase}` : "Runtime event";
    }
    case "context_compacted":
      return "Context compacted";
    case "context_summary":
      return "Context summary recorded";
    case "tool.started": {
      const tool = eventToolLabel(payload);
      return tool ? `Tool started: ${tool}` : "Tool started";
    }
    case "tool.completed": {
      const tool = eventToolLabel(payload);
      return tool ? `Tool completed: ${tool}` : "Tool completed";
    }
    case "tool.failed": {
      const tool = eventToolLabel(payload);
      const message = eventErrorMessage(payload);
      return `${tool ? `Tool failed: ${tool}` : "Tool failed"}${message ? ` — ${message}` : ""}`;
    }
    case "approval_required": {
      const tool = approvalToolName(payload);
      return tool ? `Approval requested: ${tool}` : "Approval requested";
    }
    case "approval_resolved": {
      const stableDecision = typeof payload.decision === "string" ? payload.decision : typeof payload.status === "string" ? payload.status : null;
      if (stableDecision) return `Approval resolved: ${stableDecision}`;
      const approval = isRecord(payload.approval) ? payload.approval : {};
      const decision = typeof approval.decision === "string" ? approval.decision : typeof approval.status === "string" ? approval.status : null;
      return decision ? `Approval resolved: ${decision}` : "Approval resolved";
    }
    case "skill.loaded": {
      const name = payloadString(payload, ["name"]);
      const scope = payloadString(payload, ["scope"]);
      return name ? `Skill loaded: ${name}${scope ? ` (${scope})` : ""}` : "Skill loaded";
    }
    case "capability.snapshot.updated":
      return "Capability snapshot updated";
    case "vision_input_rejected": {
      const message = payloadString(payload, ["message"]);
      return message || "Image input was rejected; continued with text-only image details";
    }
    case "completed":
      return "Run completed";
    case "cancelled":
      return "Run cancelled";
    case "error": {
      const message = payloadString(payload, ["message", "code"]);
      return message ? `Run failed: ${message}` : "Run failed";
    }
    case "assistant_delta":
      return "Assistant text streamed";
    case "end":
      return "Event replay ended";
    default:
      return "Unknown event";
  }
}

function runStatusLabel(status: string) {
  if (status === "waiting_approval") return "Waiting for approval";
  if (status === "resuming") return "Resuming";
  if (status === "interrupted") return "Stopped";
  return titleCase(status);
}

function statusTone(status: string) {
  if (status === "failed" || status === "interrupted") return "failed";
  if (status === "cancelled") return "cancelled";
  if (status === "completed" || status === "succeeded") return "completed";
  if (ACTIVE_RUN_STATUSES.has(status)) return "active";
  return "neutral";
}

function capabilitySummary(run: Run) {
  const summary = run.capability_summary;
  if (!summary) return "Base chat";
  const parts = [
    summary.permission_preset ? titleCase(summary.permission_preset) : null,
    summary.execution_backend ? titleCase(summary.execution_backend) : null,
    summary.model_id || null,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Capability summary captured";
}

function permissionDecisionLabel(decision: string) {
  if (decision === "allow") return "Allow";
  if (decision === "interrupt") return "Ask";
  if (decision === "deny") return "Deny";
  return titleCase(decision);
}

function toolPermissionName(id: string) {
  if (id === "workspace.read") return "Read";
  if (id === "workspace.write") return "Write";
  if (id === "shell.execute") return "Execute";
  return id;
}

function capabilityPermissions(run: Run) {
  return run.capability_summary?.tool_permissions || [];
}

export function RunTimeline({ run, approvals }: { run: Run; approvals: Approval[] }) {
  const [expanded, setExpanded] = useState(ACTIVE_RUN_STATUSES.has(run.status) || run.status === "failed" || run.status === "interrupted");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const approvalsForRun = approvals.filter((approval) => approval.run_id === run.id);
  const pendingApproval = approvalsForRun.find((approval) => approval.status === "pending");
  const tone = statusTone(run.status);
  const permissions = capabilityPermissions(run);

  useEffect(() => {
    setExpanded(ACTIVE_RUN_STATUSES.has(run.status) || run.status === "failed" || run.status === "interrupted");
  }, [run.id, run.status]);

  useEffect(() => {
    if (!expanded) return;
    if (loaded && !ACTIVE_RUN_STATUSES.has(run.status)) return;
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
  }, [expanded, loaded, run.id, run.status]);

  const visibleEvents = useMemo(() => events.filter((event) => event.kind !== "assistant_delta"), [events]);
  const hasToolTrace = visibleEvents.some((event) => event.kind.startsWith("tool.") || event.kind === "approval_required" || event.kind === "approval_resolved" || event.kind === "skill.loaded");

  return <section className={`run-timeline ${tone}`} aria-label={`Run ${run.sequence} timeline`}>
    <div className="run-timeline-summary">
      <div className="run-timeline-title">
        {ACTIVE_RUN_STATUSES.has(run.status) && <span className="pulse" aria-hidden="true" />}
        <strong>Run #{run.sequence} · {runStatusLabel(run.status)}</strong>
        {pendingApproval && <span className="run-timeline-badge">Approval needed</span>}
      </div>
      <span>{capabilitySummary(run)}</span>
      {permissions.length > 0 && <div className="run-timeline-permissions" aria-label="Run tool permissions">
        <span className="run-timeline-permissions-label">Permissions</span>
        {permissions.map((permission) => <span key={permission.id} className={`run-timeline-permission ${permission.decision}`}>
          {toolPermissionName(permission.id)}: {permissionDecisionLabel(permission.decision)}
        </span>)}
      </div>}
      {run.error_message && <span className="run-timeline-error">{run.error_message}</span>}
    </div>
    <button type="button" className="run-timeline-toggle" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
      {expanded ? "Hide event log" : "Show event log"}
    </button>
    {expanded && <div className="run-timeline-events">
      {visibleEvents.length > 0 && <ol>
        {visibleEvents.map((event, index) => {
          const payload = (isRecord(event.payload) ? event.payload : {}) as Record<string, unknown>;
          const inputSummary = event.kind.startsWith("tool.") ? eventToolInputSummary(payload) : null;
          return <li key={`${event.sequence ?? "live"}-${event.kind}-${index}`}>
            <span title={event.sequence === null ? undefined : `Runtime event sequence ${event.sequence}`}>{index + 1}</span>
            <div><strong>{runEventTimelineLabel(event)}</strong>{inputSummary && <code className="run-timeline-tool-input">{inputSummary}</code>}</div>
          </li>;
        })}
      </ol>}
      {!loading && loaded && visibleEvents.length > 0 && !hasToolTrace && <p>No tool calls or Skill loads were recorded for this Run.</p>}
      {loading && !visibleEvents.length && <p>Loading event log...</p>}
      {!loading && loaded && !visibleEvents.length && <p>No tool, approval, error, or capability events were recorded for this Run.</p>}
      {error && <p className="run-timeline-error">{error}</p>}
    </div>}
  </section>;
}
