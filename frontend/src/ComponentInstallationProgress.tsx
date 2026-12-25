import { AlertTriangle, CheckCircle2, Download, LoaderCircle, X } from "lucide-react";
import type { ComponentInstallation } from "./api";
import { useI18n, type MessageKey } from "./i18n";
import "./ComponentInstallationProgress.css";

const ACTIVE_STATES = new Set<ComponentInstallation["state"]>(["preparing", "downloading", "verifying", "extracting", "probing"]);

export function formatComponentBytes(bytes: number) {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${Math.round(bytes)} B`;
}

function formatEta(seconds: number, t: (key: MessageKey, values?: Record<string, string | number>) => string) {
  const rounded = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(rounded / 60);
  const remaining = rounded % 60;
  return minutes > 0
    ? t("components.downloadEtaMinutes", { minutes, seconds: remaining })
    : t("components.downloadEtaSeconds", { seconds: remaining });
}

function mirrorHost(mirror: string) {
  try {
    return new URL(mirror).host;
  } catch {
    return mirror;
  }
}

type ComponentInstallationProgressProps = {
  installation: ComponentInstallation;
  onCancel?: () => void;
  onRetry?: () => void;
  onDismiss?: () => void;
  busy?: boolean;
  compact?: boolean;
  hint?: string;
};

export function ComponentInstallationProgress({ installation, onCancel, onRetry, onDismiss, busy = false, compact = false, hint }: ComponentInstallationProgressProps) {
  const { t } = useI18n();
  const state = installation.state;
  const active = ACTIVE_STATES.has(state);
  const failed = state === "failed";
  const cancelled = state === "cancelled";
  const done = state === "done";
  const renderer = installation.name === "code-video-renderer";
  const title = renderer ? t("components.rendererTitle") : t("components.downloadTitle");
  const name = installation.name ? `${installation.name}${installation.version ? ` ${installation.version}` : ""}` : installation.component;
  const percent = installation.percent == null || (renderer && active && installation.percent >= 99.5)
    ? null : Math.max(0, Math.min(100, installation.percent));
  const status = renderer && state === "downloading" ? t("components.rendererBootstrap")
    : renderer && state === "extracting" ? t("components.rendererDependencies")
    : renderer && state === "probing" ? t("components.rendererProbe")
    : renderer && failed ? t("components.rendererFailed")
    : renderer && cancelled ? t("components.rendererCancelled")
    : state === "preparing" ? t("components.downloadPreparing")
    : state === "downloading" ? t("components.downloadDownloading", { name: name || t("components.title") })
    : state === "verifying" ? t("components.downloadVerifying")
    : state === "extracting" ? t("components.downloadExtracting")
    : state === "probing" ? t("components.downloadProbing")
    : state === "failed" ? t("components.downloadFailed")
    : state === "cancelled" ? t("components.downloadCancelled")
    : t("components.downloadDone");
  const speed = state === "downloading" && installation.bytes_per_second && installation.bytes_per_second > 0
    ? t("components.downloadSpeed", { speed: formatComponentBytes(installation.bytes_per_second) })
    : null;
  const eta = state === "downloading" && installation.eta_seconds !== null && installation.eta_seconds !== undefined && installation.bytes_per_second
    ? t("components.downloadEta", { time: formatEta(installation.eta_seconds, t) })
    : null;
  const source = installation.mirror
    ? (installation.attempt && installation.mirrors_total
      ? t("components.downloadSourceAttempt", { attempt: installation.attempt, total: installation.mirrors_total, source: mirrorHost(installation.mirror) })
      : t("components.downloadSource", { source: mirrorHost(installation.mirror) }))
    : null;
  const showBar = active || done;
  const showMeta = Boolean(
    (active && (installation.downloaded_bytes > 0 || installation.total_bytes !== null))
    || speed || eta || source,
  );

  return <section
    className={`component-installation${failed ? " is-failed" : ""}${compact ? " is-compact" : ""}`}
    aria-label={title}
    role={failed ? "alert" : "status"}
    aria-live="polite"
  >
    <div className="component-installation-heading">
      <span className="component-installation-icon" aria-hidden="true">
        {failed || cancelled ? <AlertTriangle size={16} /> : done ? <CheckCircle2 size={16} /> : <LoaderCircle size={16} className="component-installation-spin" />}
      </span>
      <div className="component-installation-copy">
        <strong>{title}{name ? <span className="component-installation-name"> · {name}</span> : null}</strong>
        <span className="component-installation-status">{status}</span>
      </div>
      <div className="component-installation-actions">
        {active && installation.can_cancel && onCancel && <button type="button" onClick={onCancel} disabled={busy}>
          <X size={14} aria-hidden="true" />{t("components.cancel")}
        </button>}
        {(failed || cancelled) && !renderer && onRetry && <button type="button" className="primary" onClick={onRetry} disabled={busy}>
          <Download size={14} aria-hidden="true" />{t("components.retry")}
        </button>}
        {(failed || cancelled) && onDismiss && <button type="button" onClick={onDismiss} disabled={busy}>{t("components.dismiss")}</button>}
      </div>
    </div>
    {showBar && <div
      className={`component-installation-bar${percent === null ? " is-indeterminate" : ""}`}
      role="progressbar"
      aria-label={title}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent === null ? undefined : Math.round(percent)}
    ><span style={percent === null ? undefined : { width: `${percent}%` }} /></div>}
    {hint && <p className="component-installation-hint">{renderer ? t("components.rendererHint") : hint}</p>}
    {showMeta && <div className="component-installation-meta">
      {active && installation.downloaded_bytes > 0 && <span>
        {formatComponentBytes(installation.downloaded_bytes)}
        {installation.total_bytes !== null ? ` / ${formatComponentBytes(installation.total_bytes)}` : ""}
      </span>}
      {active && percent !== null && <span>{t("components.downloadPercent", { percent: Math.round(percent) })}</span>}
      {speed && <span>{speed}</span>}
      {eta && <span>{eta}</span>}
      {source && <span title={installation.mirror || undefined}>{source}</span>}
    </div>}
    {failed && installation.error && <p className="component-installation-error">{installation.error}</p>}
  </section>;
}
