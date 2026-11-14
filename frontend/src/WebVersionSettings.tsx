import { useEffect, useState } from "react";
import { version } from "../package.json";
import { useI18n } from "./i18n";
import { DEFAULT_UPDATE_URL } from "./product";

const WEB_DOWNLOAD_URL = new URL("web/download.html", DEFAULT_UPDATE_URL).href;
const MOBILE_DOWNLOAD_URL = new URL("app/android/download.html", DEFAULT_UPDATE_URL).href;
const MOBILE_VERSION_URL = new URL("app/android/latest.json", DEFAULT_UPDATE_URL).href;

export function WebVersionSettings({ admin = false }: { admin?: boolean }) {
  const { t } = useI18n();
  const [mobileVersion, setMobileVersion] = useState<string | null>(null);
  const [loadingMobileVersion, setLoadingMobileVersion] = useState(true);

  useEffect(() => {
    let active = true;
    void fetch(MOBILE_VERSION_URL, { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error("Android release manifest request failed");
        const manifest: unknown = await response.json();
        if (!manifest || typeof manifest !== "object" || !("artifact" in manifest)) return null;
        const artifact = manifest.artifact;
        if (!artifact || typeof artifact !== "object" || !("version" in artifact)) return null;
        const candidate = artifact.version;
        return typeof candidate === "string" && /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/.test(candidate)
          ? candidate
          : null;
      })
      .catch(() => null)
      .then((latestVersion) => {
        if (!active) return;
        setMobileVersion(latestVersion);
        setLoadingMobileVersion(false);
      });
    return () => { active = false; };
  }, []);

  return <section className="settings-page context-settings-page">
    <header className="settings-page-header">
      <div>
        <span className="eyebrow">{t("settings.runtime")}</span>
        <h1>{t("settings.versionInfo")}</h1>
        <p>{t("settings.webVersionDescription")}</p>
      </div>
    </header>
    <div className="context-settings-form">
      <div className="settings-status">
        <strong>{t("settings.webUiVersion")}</strong>
        <p>{version}</p>
      </div>
      <div className="settings-status">
        <strong>{t("settings.mobileAppVersion")}</strong>
        <p>{mobileVersion ?? t(loadingMobileVersion ? "settings.mobileVersionLoading" : "settings.mobileVersionUnavailable")}</p>
      </div>
      {admin && <div className="settings-status">
        <strong>{t("settings.webUpgradeManagement")}</strong>
        <p>{t("settings.webUpgradeInstructions")}</p>
        <p>{t("settings.webUpgradeRefreshHint")}</p>
      </div>}
      {admin && <div className="settings-status">
        <strong>{t("settings.webPackageDownload")}</strong>
        <p><a className="web-provider-link" href={WEB_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer">{t("settings.webPackageDownloadLink")}</a></p>
        <p>{t("settings.webPackageDownloadHint")}</p>
      </div>}
      <div className="settings-status">
        <strong>{t("settings.mobilePackageDownload")}</strong>
        <p><a className="web-provider-link" href={MOBILE_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer">{t("settings.mobilePackageDownloadLink")}</a></p>
        <p>{t("settings.mobilePackageDownloadHint")}</p>
      </div>
    </div>
  </section>;
}
