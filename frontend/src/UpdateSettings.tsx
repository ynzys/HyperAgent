import { useEffect, useRef, useState } from "react";
import { Download, RefreshCw } from "lucide-react";
import { isTauri } from "@tauri-apps/api/core";
import { check, type Update } from "@tauri-apps/plugin-updater";
import { relaunch } from "@tauri-apps/plugin-process";
import { useI18n } from "./i18n";

export function UpdateSettings({ initialUpdate = null }: { initialUpdate?: Update | null }) {
  const { t } = useI18n();
  const [checking, setChecking] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [update, setUpdate] = useState<Update | null>(initialUpdate);
  const [message, setMessage] = useState<string | null>(initialUpdate ? t("settings.updateAvailable") : null);
  const [error, setError] = useState<string | null>(null);
  const autoCheckedRef = useRef(false);

  useEffect(() => {
    if (!isTauri() || initialUpdate || autoCheckedRef.current) return;
    autoCheckedRef.current = true;
    void (async () => {
      try {
        const nextUpdate = await check();
        setUpdate(nextUpdate);
        setMessage(nextUpdate ? t("settings.updateAvailable") : t("settings.upToDate"));
      } catch {
        // Automatic checks are best-effort; manual checking remains available.
      }
    })();
  }, []);

  async function checkForUpdates() {
    if (!isTauri()) return;
    setChecking(true);
    setError(null);
    setMessage(null);
    try {
      const nextUpdate = await check();
      setUpdate(nextUpdate);
      setMessage(nextUpdate ? t("settings.updateAvailable") : t("settings.upToDate"));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setChecking(false);
    }
  }

  async function installUpdate() {
    if (!update) return;
    setInstalling(true);
    setError(null);
    try {
      await update.downloadAndInstall();
      await relaunch();
    } catch (reason) {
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
      {update && <div className="settings-status">
        <strong>{t("settings.updateVersion", { version: update.version })}</strong>
        {update.body && <p>{update.body}</p>}
      </div>}
      {message && <div className="settings-status" role="status">{message}</div>}
      {error && <div className="form-error" role="alert">{error}</div>}
      <footer className="settings-save-footer">
        <button type="button" onClick={() => void checkForUpdates()} disabled={checking || installing}>
          <RefreshCw size={16} /> {checking ? t("settings.checkingUpdates") : t("settings.checkForUpdates")}
        </button>
        {update && <button type="button" className="primary" onClick={() => void installUpdate()} disabled={checking || installing}>
          <Download size={16} /> {installing ? t("settings.installingUpdate") : t("settings.installUpdate")}
        </button>}
      </footer>
    </div>}
  </section>;
}
