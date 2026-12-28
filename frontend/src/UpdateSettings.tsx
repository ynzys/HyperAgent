import { useEffect, useRef, useState } from "react";
import { Download, ExternalLink, RefreshCw, Save } from "lucide-react";
import { getVersion } from "@tauri-apps/api/app";
import { useI18n } from "./i18n";
import { api } from "./api";
import { IS_DEVELOPMENT_BUILD, UPDATES_ENABLED } from "./product";
import {
  checkUpdate,
  clearUpdateProgress,
  downloadUpdate,
  DEFAULT_UPDATE_URL,
  getStoredUpdateProgress,
  getConfiguredUpdateUrl,
  getPendingUpdate,
  getStoredUpdateUrl,
  onUpdateDownloadProgress,
  setConfiguredUpdateUrl,
  storeUpdateProgress,
  type UpdateCheckInfo,
  type UpdateDownloadProgress,
} from "./useStartupUpdateCheck";

import { clearUpdateInstalling, UPDATE_INSTALLING_KEY } from "./useStartupUpdateCheck";
import { useUpdateReadyReload, type UpdateReadyController } from "./useUpdateReadyReload";

type UpdateSettingsProps = {
  initialUpdate?: UpdateCheckInfo | null;
  updateReady?: UpdateReadyController;
};

function updateErrorMessage(reason: unknown, fallback: string): string {
  if (reason instanceof Error && reason.message.trim()) return reason.message;
  if (typeof reason === "string" && reason.trim()) return reason;
  if (typeof reason === "object" && reason !== null && "message" in reason
    && typeof reason.message === "string" && reason.message.trim()) {
    return reason.message;
  }
  return fallback;
}

export function UpdateSettings(props: UpdateSettingsProps) {
  if (props.updateReady) {
    return <UpdateSettingsContent initialUpdate={props.initialUpdate} updateReady={props.updateReady} />;
  }
  return <StandaloneUpdateSettings initialUpdate={props.initialUpdate} />;
}

function StandaloneUpdateSettings({ initialUpdate }: Pick<UpdateSettingsProps, "initialUpdate">) {
  const updateReady = useUpdateReadyReload();
  return <UpdateSettingsContent initialUpdate={initialUpdate} updateReady={updateReady} />;
}

function UpdateSettingsContent({ initialUpdate = null, updateReady }: UpdateSettingsProps & { updateReady: UpdateReadyController }) {
  const { t } = useI18n();
  const [currentVersion, setCurrentVersion] = useState<string | null>(null);
  const [updateUrl, setUpdateUrl] = useState<string>(getStoredUpdateUrl() || "");
  const [updateUrlReady, setUpdateUrlReady] = useState(false);
  const [saved, setSaved] = useState(false);
  const [checking, setChecking] = useState(false);
  // Persisted so returning to this panel after switching away still shows the
  // installing state instead of resetting to a fresh check.
  const [installing, setInstalling] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(UPDATE_INSTALLING_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [update, setUpdate] = useState<UpdateCheckInfo | null>(initialUpdate);
  const [message, setMessage] = useState<string | null>(initialUpdate?.available ? t("settings.updateAvailable") : null);
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState<UpdateDownloadProgress | null>(() => getStoredUpdateProgress());
  const autoCheckedRef = useRef(false);
  const updateUrlEditedRef = useRef(false);

  const [urlError, setUrlError] = useState<string | null>(null);

  useEffect(() => {
    if (!UPDATES_ENABLED) return;
    void getVersion().then(setCurrentVersion).catch(() => {});
  }, []);

  useEffect(() => {
    if (!UPDATES_ENABLED) {
      setUpdateUrlReady(true);
      return;
    }
    let disposed = false;
    void getConfiguredUpdateUrl().then((url) => {
      if (disposed) return;
      if (!updateUrlEditedRef.current) setUpdateUrl(url);
      setUpdateUrlReady(true);
    });
    return () => { disposed = true; };
  }, []);

  async function saveUrl() {
    const trimmed = updateUrl.trim();
    try {
      const parsed = new URL(trimmed);
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
        setUrlError(t("settings.updateUrlInvalid"));
        return;
      }
    } catch {
      setUrlError(t("settings.updateUrlInvalid"));
      return;
    }
    setConfiguredUpdateUrl(trimmed);
    setUrlError(null);
    setSaved(true);
    window.setTimeout(() => setSaved(false), 2000);
  }

  function downloadPageUrl(): string | null {
    if (!updateUrl) return null;
    try {
      const parsed = new URL(updateUrl);
      const defaultUpdate = new URL(DEFAULT_UPDATE_URL);
      const officialUpdateRoot = defaultUpdate.pathname.replace(/\/latest\.json$/i, "");
      const isOfficialUpdateSource = parsed.origin === defaultUpdate.origin
        && parsed.pathname.startsWith(`${officialUpdateRoot}/`);
      if (isOfficialUpdateSource && /\/latest-darwin-(?:aarch64|x86_64)\.json$/i.test(parsed.pathname)) {
        parsed.pathname = parsed.pathname.replace(/\/latest-darwin-(?:aarch64|x86_64)\.json$/i, "/website/desktop/macos-download.html");
      } else if (isOfficialUpdateSource && /\/latest-windows-x86_64\.json$/i.test(parsed.pathname)) {
        parsed.pathname = parsed.pathname.replace(/\/latest-windows-x86_64\.json$/i, "/website/desktop/windows-download.html");
      } else {
        parsed.pathname = parsed.pathname.replace(/\/[^/]*$/, "/download.html");
      }
      return parsed.toString();
    } catch {
      return null;
    }
  }

  useEffect(() => {
    if (!UPDATES_ENABLED || initialUpdate || autoCheckedRef.current) return;
    autoCheckedRef.current = true;
    void (async () => {
      const url = await getConfiguredUpdateUrl();
      if (!url) return;
      try {
        const nextUpdate = await checkUpdate(url);
        setUpdate(nextUpdate);
        setMessage(nextUpdate?.available ? t("settings.updateAvailable") : t("settings.upToDate"));
        if (!nextUpdate?.available) {
          clearUpdateInstalling();
          setInstalling(false);
        }
      } catch {
        // Automatic checks are best-effort; manual checking remains available.
      }
    })();
  }, []);

  useEffect(() => {
    if (!UPDATES_ENABLED) return;
    let disposed = false;
    const unlisteners: Array<() => void> = [];
    void onUpdateDownloadProgress((nextProgress) => {
      if (disposed) return;
      setProgress(nextProgress);
      storeUpdateProgress(nextProgress);
    }).then((unlisten) => { if (!disposed) unlisteners.push(unlisten); });
    return () => { disposed = true; unlisteners.forEach((unlisten) => unlisten()); };
  }, []);

  async function checkForUpdates() {
    if (!UPDATES_ENABLED) return;
    setChecking(true);
    setError(null);
    setMessage(null);
    try {
      const nextUpdate = await checkUpdate(updateUrl);
      setUpdate(nextUpdate);
      setMessage(nextUpdate?.available ? t("settings.updateAvailable") : t("settings.upToDate"));
    } catch (reason) {
      setError(updateErrorMessage(reason, t("settings.updateFailed")));
    } finally {
      setChecking(false);
    }
  }

  async function installUpdateAndRelaunch() {
    if (!update) return;
    // The completed-download event updates the ready state. Re-read the
    // persisted pending update after the command too, so a missed event cannot
    // leave the page showing a completed download without a restart action.
    setInstalling(true);
    setError(null);
    setProgress(null);
    try {
      const pendingUpdate = await getPendingUpdate();
      if (pendingUpdate) {
        await updateReady.restart();
        return;
      }
      try {
        window.localStorage.setItem(UPDATE_INSTALLING_KEY, "1");
      } catch {
        // Storage is best-effort.
      }
      await downloadUpdate(updateUrl);
      await updateReady.refresh();
    } catch (reason) {
      clearUpdateInstalling();
      clearUpdateProgress();
      setError(updateErrorMessage(reason, t("settings.updateFailed")));
      setInstalling(false);
    }
  }

  const pending = updateReady.ready.update;
  const available = update?.available ? update : null;
  const targetVersion = pending?.version ?? available?.version;
  const summary = pending?.body?.trim() || (available?.version === targetVersion ? available?.body?.trim() : "");
  const lines = summary?.split(/\r?\n/).filter((line) => line.trim());

  return <section className="settings-page context-settings-page">
    <header className="settings-page-header">
      <div>
        <span className="eyebrow">{t("settings.runtime")}</span>
        <h1>{t("settings.updates")}</h1>
        <p>{t("settings.updatesDescription")}</p>
      </div>
    </header>
    {!UPDATES_ENABLED && <p className="settings-status">{t(IS_DEVELOPMENT_BUILD ? "settings.updatesDevelopmentDisabled" : "settings.updatesDesktopOnly")}</p>}
    {UPDATES_ENABLED && <div className="context-settings-form">
      <div className="settings-status">
        <strong>{t("settings.currentVersion")}</strong>
        <p>{currentVersion ?? "…"}</p>
      </div>
      <label>
        {t("settings.updateUrl")}
        <input
          type="url"
          value={updateUrl}
          placeholder={t("settings.updateUrlPlaceholder")}
          onChange={(event) => { updateUrlEditedRef.current = true; setUpdateUrl(event.target.value); }}
          disabled={!updateUrlReady || checking || (installing && update?.available === true)}
        />
        <small>{t("settings.updateUrlHint")}</small>
      </label>
      {downloadPageUrl() && <p className="settings-status">
        <button type="button" onClick={() => void api.openExternalUrl(downloadPageUrl()!)} className="web-provider-link">
          <ExternalLink size={15} aria-hidden="true" /> {t("settings.downloadPage")}
        </button>
      </p>}
      <footer className="settings-save-footer">
        <button type="button" className="primary" onClick={() => void saveUrl()} disabled={!updateUrlReady || checking || (installing && update?.available === true)}>
          <Save size={16} /> {saved ? t("settings.saved") : t("settings.saveUpdateUrl")}
        </button>
      </footer>
      {urlError && <div className="form-error" role="alert">{urlError}</div>}
      {targetVersion && (!pending || summary) && <div className="settings-status">
        {!pending && <strong>{t("settings.updateVersion", { version: targetVersion })}</strong>}
        {summary && <details key={targetVersion} open className="settings-update-details">
          <summary>{t("settings.updateDetails")}</summary>
          {lines?.every((line) => line.startsWith("- "))
            ? <ul>{lines.map((line, index) => <li key={index}>{line.slice(2)}</li>)}</ul>
            : <p>{summary}</p>}
        </details>}
      </div>}
      {message && !targetVersion && <div className="settings-status" role="status">{message}</div>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {installing && progress?.total && progress.total > 0 && <div className="settings-status" role="status">
        <p>{t("settings.downloadingUpdate", { percent: Math.round((progress.downloaded / progress.total) * 100) })}</p>
        <progress className="update-progress" value={progress.downloaded} max={progress.total} />
      </div>}
      {updateReady.ready.ready && <div className="settings-update-ready" role="alert">
        <div>
          <strong>{t("settings.updateReadyRestart")}{updateReady.ready.update?.version ? ` (${updateReady.ready.update.version})` : ""}</strong>
          <p>{t("settings.updateCloseToInstall")}</p>
        </div>
        <button type="button" className="primary" onClick={() => {
          void updateReady.restart().catch((reason: Error) => setError(reason.message));
        }}>{t("settings.restartNow")}</button>
      </div>}
      {installing && !updateReady.ready.ready && !progress?.total && <div className="settings-status" role="status">{t("settings.installingUpdate")}</div>}
      <footer className="settings-save-footer">
        <button type="button" className="primary" onClick={() => void checkForUpdates()} disabled={!updateUrlReady || checking || (installing && update?.available === true)}>
          <RefreshCw size={16} /> {checking ? t("settings.checkingUpdates") : t("settings.checkForUpdates")}
        </button>
        {update?.available && !updateReady.ready.ready && <button type="button" className="primary" onClick={() => void installUpdateAndRelaunch()} disabled={!updateUrlReady || checking || installing}>
          <Download size={16} /> {installing ? t("settings.installingUpdate") : t("settings.installUpdate")}
        </button>}
      </footer>
    </div>}
  </section>;
}
