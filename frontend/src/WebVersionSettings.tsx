import { version } from "../package.json";
import { useI18n } from "./i18n";
import { DEFAULT_UPDATE_URL } from "./product";

const WEB_DOWNLOAD_URL = new URL("web/download.html", DEFAULT_UPDATE_URL).href;
const MOBILE_DOWNLOAD_URL = new URL("app/android/download.html", DEFAULT_UPDATE_URL).href;

export function WebVersionSettings() {
  const { t } = useI18n();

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
        <strong>{t("settings.webUpgradeManagement")}</strong>
        <p>{t("settings.webUpgradeInstructions")}</p>
        <p>{t("settings.webUpgradeRefreshHint")}</p>
      </div>
      <div className="settings-status">
        <strong>{t("settings.webPackageDownload")}</strong>
        <p><a className="web-provider-link" href={WEB_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer">{t("settings.webPackageDownloadLink")}</a></p>
        <p>{t("settings.webPackageDownloadHint")}</p>
      </div>
      <div className="settings-status">
        <strong>{t("settings.mobilePackageDownload")}</strong>
        <p><a className="web-provider-link" href={MOBILE_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer">{t("settings.mobilePackageDownloadLink")}</a></p>
        <p>{t("settings.mobilePackageDownloadHint")}</p>
      </div>
    </div>
  </section>;
}
