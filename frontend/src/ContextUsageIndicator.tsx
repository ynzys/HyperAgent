import { useEffect, useState, type CSSProperties } from "react";
import { Gauge, LoaderCircle } from "lucide-react";
import { api, type ContextUsage } from "./api";
import { useI18n } from "./i18n";

type ContextUsageIndicatorProps = {
  conversationId: string;
  draft: string;
  conversationRevision: string;
  modelSelectionKey: string;
  canCompact: boolean;
  compacting: boolean;
  onCompact: () => void;
};

function tokenCount(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function tokenWindow(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

function formatTokens(value: number | null | undefined, unavailableLabel: string) {
  const count = tokenCount(value);
  if (count === null) return unavailableLabel;
  if (count < 1_000) return `${Math.round(count)}`;
  return `${(count / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
}

function usageRatio(usage: ContextUsage, contextWindow: number | null, promptTokens: number | null) {
  if (!contextWindow) return null;
  if (typeof usage.usage_ratio === "number" && Number.isFinite(usage.usage_ratio) && usage.usage_ratio >= 0) {
    return usage.usage_ratio;
  }
  return promptTokens === null ? null : Math.max(0, promptTokens / contextWindow);
}

function compactThreshold(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) && value > 0 && value < 1 ? value : null;
}

export function ContextUsageIndicator({ conversationId, draft, conversationRevision, modelSelectionKey, canCompact, compacting, onCompact }: ContextUsageIndicatorProps) {
  const { t } = useI18n();
  const [usage, setUsage] = useState<ContextUsage | null>(null);
  const [loading, setLoading] = useState(true);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    setUsage(null);
    setUnavailable(false);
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

  const promptTokens = tokenCount(usage?.estimated_prompt_tokens);
  const contextWindow = tokenWindow(usage?.context_window);
  const ratio = usage ? usageRatio(usage, contextWindow, promptTokens) : null;
  const normalizedRatio = ratio === null ? null : Math.min(1, Math.max(0, ratio));
  const progressStyle = normalizedRatio === null ? undefined : ({ "--context-usage-progress": `${normalizedRatio * 100}%` } as CSSProperties);
  const threshold = compactThreshold(usage?.auto_compact_threshold);
  const thresholdReached = ratio !== null && threshold !== null && ratio >= threshold;
  const ratioText = ratio === null ? null : `${Math.round(ratio * 100)}%`;
  const usageMeasured = usage?.is_estimate === false;
  const compactLabel = contextWindow
    ? t(usageMeasured ? "chat.contextMeasured" : "chat.contextEstimate", { prompt: formatTokens(promptTokens, t("common.unavailable")), limit: formatTokens(contextWindow, t("common.unavailable")), ratio: ratioText ? ` | ${ratioText}` : "" })
    : t(usageMeasured ? "chat.contextMeasuredUnknown" : "chat.contextEstimateUnknown", { prompt: formatTokens(promptTokens, t("common.unavailable")) });
  const status = usage
    ? `${compactLabel}${threshold ? `\n${t("chat.autoCompact", { threshold: Math.round(threshold * 100) })}` : ""}`
    : unavailable
      ? t("chat.contextEstimateUnavailable")
      : loading
        ? t("chat.estimatingContext")
        : t("chat.contextEstimateUnavailable");
  const actionHint = compacting
    ? t("chat.compactingContext")
    : canCompact
      ? t("chat.clickCompactContext")
      : t("chat.manualCompactionUnavailable");

  return <div className={`context-usage${thresholdReached ? " threshold-reached" : ""}`} data-tooltip={`${status}\n${actionHint}`}>
    <button
      type="button"
      className="context-usage-trigger"
      onClick={onCompact}
      disabled={!canCompact || compacting}
      aria-label={compacting ? t("chat.compactingContext") : t("chat.compactContext")}
      aria-busy={compacting || undefined}
    >
      <span className={`context-usage-glyph${normalizedRatio === null ? "" : " has-progress"}`} style={progressStyle} aria-hidden="true">
        {compacting ? <LoaderCircle className="icon-spin" size={16} strokeWidth={1.8} /> : normalizedRatio === null ? <Gauge size={16} strokeWidth={1.8} /> : null}
      </span>
    </button>
  </div>;
}
