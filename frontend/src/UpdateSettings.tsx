import { useEffect, useRef, useState } from "react";
import { Download, ExternalLink, RefreshCw, Save } from "lucide-react";
import { getVersion } from "@tauri-apps/api/app";
import { isTauri } from "@tauri-apps/api/core";
import { useI18n } from "./i18n";
import { api } from "./api";
import {
  checkUpdate,
  clearUpdateProgress,
  downloadUpdate,
  getPendingUpdate,
  getStoredUpdateProgress,
  getConfiguredUpdateUrl,
  onUpdateDownloadProgress,
  onUpdateDownloaded,
  setConfiguredUpdateUrl,
  storeUpdateProgress,
  type UpdateCheckInfo,
  type UpdateDownloadProgress,
  type UpdateDownloadedEvent,
} from "./useStartupUpdateCheck";

import { clearUpdateInstalling, UPDATE_INSTALLING_KEY } from "./useStartupUpdateCheck";

export function UpdateSettings({ initialUpdate = null }: { initialUpdate?: UpdateCheckInfo | null }) {
  const { t } = useI18n();
  const [currentVersion, setCurrentVersion] = useState<string | null>(null);
  const [updateUrl, setUpdateUrl] = useState<string>(getConfiguredUpdateUrl());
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
  const [ready, setReady] = useState<UpdateDownloadedEvent | null>(null);
  const autoCheckedRef = useRef(false);

  const [urlError, setUrlError] = useState<string | null>(null);

  useEffect(() => {
    if (!isTauri()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void getPendingUpdate().then((pending) => {
      if (disposed) return;
      setReady(pending);
      if (pending) {
        clearUpdateProgress();
        setInstalling(true);
      }
    }).catch((reason) => {
      if (!disposed) setError((reason as Error).message);
    });
    void onUpdateDownloaded((pending) => {
      if (disposed) return;
      clearUpdateProgress();
      setReady(pending);
      setInstalling(true);
    }).then((callback) => {
      if (!disposed) unlisten = callback;
    });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    if (!isTauri()) return;
    void getVersion().then(setCurrentVersion).catch(() => {});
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
      parsed.pathname = parsed.pathname.replace(/\/[^/]*$/, "/download.html");
      return parsed.toString();
    } catch {
      return null;
    }
  }

  useEffect(() => {
    if (!isTauri() || initialUpdate || autoCheckedRef.current) return;
    autoCheckedRef.current = true;
    void (async () => {
      const url = getConfiguredUpdateUrl();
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
    if (!isTauri()) return;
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
    if (!isTauri()) return;
    setChecking(true);
    setError(null);
    setMessage(null);
    try {
      const nextUpdate = await checkUpdate(updateUrl);
      setUpdate(nextUpdate);
      setMessage(nextUpdate?.available ? t("settings.updateAvailable") : t("settings.upToDate"));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setChecking(false);
    }
  }

  async function installUpdateAndRelaunch() {
    if (!update) return;
    // Start the download in the background. It keeps running even if the user
    // leaves this page; completion is surfaced via the update-downloaded event
    // which App.tsx listens for to install and relaunch.
    setInstalling(true);
    setError(null);
    setProgress(null);
    try {
      try {
        window.localStorage.setItem(UPDATE_INSTALLING_KEY, "1");
      } catch {
        // Storage is best-effort.
      }
      await downloadUpdate(updateUrl);
    } catch (reason) {
      try {
        window.localStorage.removeItem(UPDATE_INSTALLING_KEY);
      } catch {
        // Storage is best-effort.
      }
      setError((reason as Error).message);
      setInstalling(false);
    }
  }

  return <section className="settings-page context-settings-page">
    <header className="settings-page-header">
      <div>
        <span className="eyebrow">{t("settings.runtime")}</span>
        <h1>{t("settings.updates")}</h1>
        <p>{t("settings.updatesDescription")}</p>
      </div>
    </header>
    {!isTauri() && <p className="settings-status">{t("settings.updatesDesktopOnly")}</p>}
    {isTauri() && <div className="context-settings-form">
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
          onChange={(event) => setUpdateUrl(event.target.value)}
          disabled={checking || (installing && update?.available === true)}
        />
        <small>{t("settings.updateUrlHint")}</small>
      </label>
      {downloadPageUrl() && <p className="settings-status">
        <button type="button" onClick={() => void api.openExternalUrl(downloadPageUrl()!)} className="web-provider-link">
          <ExternalLink size={15} aria-hidden="true" /> {t("settings.downloadPage")}
        </button>
      </p>}
      <footer className="settings-save-footer">
        <button type="button" className="primary" onClick={() => void saveUrl()} disabled={checking || (installing && update?.available === true)}>
          <Save size={16} /> {saved ? t("settings.saved") : t("settings.saveUpdateUrl")}
        </button>
      </footer>
      {urlError && <div className="form-error" role="alert">{urlError}</div>}
      {update?.available && update.version && <div className="settings-status">
        <strong>{t("settings.updateVersion", { version: update.version })}</strong>
        {update.body && <p>{update.body}</p>}
      </div>}
      {message && <div className="settings-status" role="status">{message}</div>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {installing && progress?.total && progress.total > 0 && <div className="settings-status" role="status">
        <p>{t("settings.downloadingUpdate", { percent: Math.round((progress.downloaded / progress.total) * 100) })}</p>
        <progress className="update-progress" value={progress.downloaded} max={progress.total} />
      </div>}
      {ready && <div className="settings-status" role="status">{t("settings.updateReadyRestart")}</div>}
      {installing && !ready && !progress?.total && <div className="settings-status" role="status">{t("settings.installingUpdate")}</div>}
      <footer className="settings-save-footer">
        <button type="button" className="primary" onClick={() => void checkForUpdates()} disabled={checking || (installing && update?.available === true)}>
          <RefreshCw size={16} /> {checking ? t("settings.checkingUpdates") : t("settings.checkForUpdates")}
        </button>
        {update?.available && !ready && <button type="button" className="primary" onClick={() => void installUpdateAndRelaunch()} disabled={checking || installing}>
          <Download size={16} /> {installing ? t("settings.installingUpdate") : t("settings.installUpdate")}
        </button>}
      </footer>
    </div>}
  </section>;
}
