import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronDown } from "lucide-react";
import { api, type ContextUsage } from "./api";

type ContextUsageIndicatorProps = {
  conversationId: string;
  draft: string;
  conversationRevision: string;
  modelSelectionKey: string;
};

type WarningLevel = "warning" | "high" | "critical";

function tokenCount(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function tokenWindow(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

function formatTokens(value?: number | null) {
  const count = tokenCount(value);
  if (count === null) return "Unavailable";
  if (count < 1_000) return `${Math.round(count)}`;
  return `${(count / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
}

function usageRatio(usage: ContextUsage, contextWindow: number | null, promptTokens: number | null) {
  if (!contextWindow) return null;
  if (typeof usage.usage_ratio === "number" && Number.isFinite(usage.usage_ratio) && usage.usage_ratio >= 0) {
    return Math.min(usage.usage_ratio, 1);
  }
  return promptTokens === null ? null : Math.max(0, Math.min(promptTokens / contextWindow, 1));
}

function warningFor(ratio: number | null): { level: WarningLevel; label: string } | null {
  if (ratio === null) return null;
  if (ratio >= 0.95) return { level: "critical", label: "Context is almost full" };
  if (ratio >= 0.85) return { level: "high", label: "Context is nearly full" };
  if (ratio >= 0.7) return { level: "warning", label: "Context limit approaching" };
  return null;
}

export function ContextUsageIndicator({ conversationId, draft, conversationRevision, modelSelectionKey }: ContextUsageIndicatorProps) {
  const [usage, setUsage] = useState<ContextUsage | null>(null);
  const [loading, setLoading] = useState(true);
  const [unavailable, setUnavailable] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setUsage(null);
    setUnavailable(false);
    setExpanded(false);
  }, [conversationId]);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void api.contextUsage(conversationId, draft, controller.signal)
        .then((nextUsage) => {
          if (controller.signal.aborted) return;
          setUsage(nextUsage || {});
          setUnavailable(false);
        })
        .catch(() => {
          if (controller.signal.aborted) return;
          setUnavailable(true);
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 300);

    setLoading(true);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [conversationId, conversationRevision, draft, modelSelectionKey]);

  useEffect(() => {
    if (!expanded) return;
    const close = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setExpanded(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setExpanded(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [expanded]);

  const promptTokens = tokenCount(usage?.estimated_prompt_tokens);
  const contextWindow = tokenWindow(usage?.context_window);
  const ratio = usage ? usageRatio(usage, contextWindow, promptTokens) : null;
  const warning = warningFor(ratio);
  const ratioText = ratio === null ? null : `${Math.round(ratio * 100)}%`;
  const compactLabel = contextWindow
    ? `Est. ${formatTokens(promptTokens)} / ${formatTokens(contextWindow)} context${ratioText ? ` | ${ratioText}` : ""}`
    : `Est. ${formatTokens(promptTokens)} | Context limit unknown`;
  const detailId = `context-usage-${conversationId}`;

  if (!usage && unavailable) {
    return <div className="context-usage unavailable" role="status" title="The local Runtime could not calculate this chat's estimated context usage.">Context estimate unavailable</div>;
  }

  if (!usage) {
    return <div className="context-usage loading" role="status" aria-live="polite">{loading ? "Estimating context..." : "Context estimate unavailable"}</div>;
  }

  return <div className={`context-usage${warning ? ` ${warning.level}` : ""}`} ref={rootRef}>
    <button
      type="button"
      className="context-usage-trigger"
      onClick={() => setExpanded((open) => !open)}
      aria-expanded={expanded}
      aria-controls={detailId}
      title="Estimated prompt context for this chat"
    >
      {warning && <AlertTriangle size={14} aria-hidden="true" />}
      <span>{compactLabel}</span>
      <ChevronDown size={14} aria-hidden="true" />
    </button>
    {expanded && <section className="context-usage-popover" id={detailId} aria-label="Estimated context usage">
      <header><strong>Estimated context</strong><span>Estimate</span></header>
      {warning && <p className={`context-usage-warning ${warning.level}`}><AlertTriangle size={14} aria-hidden="true" />{warning.label}</p>}
      <dl>
        <div><dt>Prompt</dt><dd>{formatTokens(promptTokens)}</dd></div>
        <div><dt>History</dt><dd>{formatTokens(usage.history_tokens)}</dd></div>
        <div><dt>System</dt><dd>{formatTokens(usage.system_tokens)}</dd></div>
        <div><dt>Current draft</dt><dd>{formatTokens(usage.draft_tokens)}</dd></div>
        <div><dt>Context limit</dt><dd>{contextWindow ? formatTokens(contextWindow) : "Unknown"}</dd></div>
        {contextWindow && <div><dt>Remaining</dt><dd>{formatTokens(usage.remaining_tokens)}</dd></div>}
      </dl>
      <p className="context-usage-note">Calculated by the local Runtime from this chat's prompt inputs.</p>
    </section>}
  </div>;
}
