import { useState } from "react";
import { ComponentInstallationProgress } from "./ComponentInstallationProgress";
import { IS_WEB_MODE } from "./product";
import { useI18n } from "./i18n";
import { useComponentInstallation } from "./useComponentInstallation";

const ACTIVE_STATES = new Set(["preparing", "downloading", "verifying", "extracting", "probing"]);
const DISMISSED_STORAGE_KEY = "hyperagent.component-installation.dismissed";

function readDismissedId() {
  try {
    return window.sessionStorage.getItem(DISMISSED_STORAGE_KEY);
  } catch {
    return null;
  }
}

function rememberDismissedId(id: string) {
  try {
    window.sessionStorage.setItem(DISMISSED_STORAGE_KEY, id);
  } catch {
    // Storage is optional; dismissal still applies to this mounted card.
  }
}

export function ComponentDownloadCard() {
  const { t } = useI18n();
  const { installation, install, cancel } = useComponentInstallation();
  const [dismissedId, setDismissedId] = useState<string | null>(readDismissedId);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  if (IS_WEB_MODE || !installation || installation.id === dismissedId) return null;
  const state = installation.state;
  if (state === "done" || (!ACTIVE_STATES.has(state) && state !== "failed" && state !== "cancelled")) return null;

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setActionError(null);
    try {
      await action();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }

  const terminal = state === "failed" || state === "cancelled";
  return <div className="component-download-card">
    <ComponentInstallationProgress
      installation={installation}
      busy={busy}
      compact
      hint={terminal ? undefined : t("components.downloadInChatHint")}
      onCancel={() => void run(cancel)}
      onRetry={() => void run(install)}
      onDismiss={() => { rememberDismissedId(installation.id); setDismissedId(installation.id); }}
    />
    {actionError && <p className="component-installation-error" role="alert">{actionError}</p>}
  </div>;
}
