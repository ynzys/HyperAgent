import { useEffect, useState } from "react";
import { api, type ComponentInstallationState, type ComponentStatus } from "./api";
import { ComponentInstallationProgress } from "./ComponentInstallationProgress";
import { subscribeComponentInstallation } from "./component-events";
import { ConfirmDialog } from "./DeleteDialog";
import { useI18n } from "./i18n";

const ACTIVE_INSTALL_STATES = new Set<ComponentInstallationState>(["preparing", "downloading", "verifying", "extracting", "probing"]);

export function ComponentSettings() {
  const { t } = useI18n();
  const [state, setState] = useState<ComponentStatus>();
  const [busy, setBusy] = useState(false);
  const [savingMode, setSavingMode] = useState(false);
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState<ComponentStatus["items"][number]>();
  const consumers = (refs: string[]) => refs.map(ref => ref === "builtin:browser" ? t("chat.networkModeBrowser") : ref).join(", ");

  useEffect(() => {
    if (busy) return;
    let current = true;
    let loading = false;
    async function refresh() {
      if (loading) return;
      loading = true;
      try {
        const result = await api.components();
        if (current) setState(result);
      } catch (reason) {
        if (current) setError(String(reason));
      } finally { loading = false; }
    }
    void refresh();
    const timer = window.setInterval(refresh, state?.installing ? 1000 : 8000);
    return () => { current = false; window.clearInterval(timer); };
  }, [busy, state?.installing]);

  useEffect(() => subscribeComponentInstallation((installation) => {
    setState((current) => {
      if (!current) return current;
      return {
        ...current,
        installation,
        installing: ACTIVE_INSTALL_STATES.has(installation.state) ? installation.component : "",
      };
    });
  }), []);

  async function perform(action: () => Promise<ComponentStatus>) {
    setBusy(true);
    setError("");
    try { setState(await action()); }
    catch (reason) { setError(String(reason)); }
    finally { setBusy(false); setRemoving(undefined); }
  }

  const disabled = busy || Boolean(state?.installing);
  const installation = state?.installation;
  const visibleInstallation = installation && installation.state !== "done" ? installation : null;
  const daily = state?.daily ?? false;
  const browser = state?.daily_browser ?? "msedge";
  const background = state?.background ?? false;
  const checked = daily ? background : state?.default_mode !== "headless";
  const toggleLabel = t(daily ? "components.background" : "components.showWindow");
  function saveMode(action: () => Promise<ComponentStatus>) {
    setSavingMode(true);
    void perform(action).finally(() => setSavingMode(false));
  }
  return <section className="settings-page web-settings-page">
    <header className="settings-page-header">
      <div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("components.title")}</h1><p>{t("components.intro")}</p></div>
    </header>
    <div className="web-settings-form">
      {error && <div className="form-error" role="alert">{error}</div>}
      <section className="appearance-section web-settings-section">
        <h2>{t("chat.networkModeBrowser")} {state?.ready && ' · ' + t(daily ? "components.dependenciesReady" : "components.ready")}</h2>
        <label htmlFor="browser-environment">{t("components.environment")}</label>
        <select id="browser-environment" className="settings-select" disabled={disabled || !state}
          value={daily ? "daily" : "isolated"} onChange={event => {
            const useDaily = event.target.value === "daily";
            saveMode(() => api.setBrowserPreferences(useDaily, browser, background));
          }}>
          <option value="isolated">{t("components.isolated")}</option>
          <option value="daily">{t("components.daily")}</option>
        </select>
        <p className="web-settings-section-description">{t("components.scope")}</p>
        {daily && <>
          <label htmlFor="daily-browser">{t("components.channel")}</label>
          <select id="daily-browser" className="settings-select" value={browser} disabled={disabled}
            onChange={event => {
              const channel = event.target.value === "chrome" ? "chrome" : "msedge";
              saveMode(() => api.setBrowserPreferences(true, channel, background));
            }}>
            <option value="msedge">Microsoft Edge</option><option value="chrome">Google Chrome</option>
          </select>
          {!state?.browser && <p className="form-error" role="alert">{t("components.channelMissing")}</p>}
          <p className="web-settings-section-description">{t("components.extensionHint")}</p>
          <footer className="settings-save-footer">
            <button type="button" className="primary" disabled={disabled} onClick={() => void api.openExternalUrl(
              "https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm"
            ).catch(reason => setError(String(reason)))}>{t("components.extension")}</button>
          </footer>
        </>}
        <div className="web-default-row">
          <div><strong>{toggleLabel}</strong><small id="browser-window-hint">{t(daily ? "components.backgroundHint" : "components.windowHint")}</small></div>
          <button type="button" role="switch" className={checked ? "settings-toggle enabled" : "settings-toggle"}
            aria-checked={checked} aria-label={toggleLabel} aria-describedby="browser-window-hint"
            disabled={disabled || !state} onClick={() => saveMode(() => daily
              ? api.setBrowserPreferences(true, browser, !background) : api.setBrowserWindow(!checked))}><span /></button>
        </div>
        <p className="web-settings-section-description">{t("components.hint")}</p>
        <p className="web-settings-section-description" style={{ overflowWrap: "anywhere" }}>{state?.root}<br />{state?.browser}</p>
        {visibleInstallation && <ComponentInstallationProgress
          installation={visibleInstallation}
          busy={busy}
          onCancel={() => void perform(api.cancelComponentInstall)}
          onRetry={() => void perform(api.installBrowser)}
        />}
        <footer className="settings-save-footer">
          <button type="button" className="primary" disabled={disabled || !state} onClick={() => void perform(api.installBrowser)}>
            {disabled && !removing && !savingMode ? t("components.busy") : t("components.install")} {state?.installing}
          </button>
        </footer>
      </section>
      {state?.items.map(item => <section key={item.id} className="appearance-section web-settings-section">
        <h2>{item.name} · {item.resolved_version ?? item.version}{item.retired && ' · ' + t("components.retired")}</h2>
        <p className="web-settings-section-description" style={{ overflowWrap: "anywhere" }}>
          {item.issue ? t(item.issue === "repair" ? "components.repair" : "components.incompatible") : item.source === "system" ? t("components.system") : item.installed ? t("components.managed") + " · " + (item.size / 1048576).toFixed(1) + " MiB" : item.name === "chromium" && (daily || state.browser) ? t("components.optional") : t("components.missing")} · {item.source === "system" ? item.resolved_version : state.target} · {consumers(item.consumers)}
          {item.active > 0 && " · " + t("components.used")}<br />{item.resolved_path ?? item.path}
          {item.required_by.length > 0 && <><br />{t("components.required")} {item.required_by.join(", ")}</>}
        </p>
        {item.owned && <footer className="settings-save-footer"><button type="button" className="danger" disabled={disabled || item.active > 0 || item.required_by.length > 0} onClick={() => setRemoving(item)}>{t("components.remove")} {item.name}</button></footer>}
      </section>)}
    </div>
    {removing && <ConfirmDialog title={t("components.remove") + " " + removing.id} description={t("components.confirm") + " " + consumers(removing.consumers)} confirmLabel={t("components.remove")} confirming={busy} onCancel={() => setRemoving(undefined)} onConfirm={() => void perform(() => api.removeComponent(removing.id))} />}
  </section>;
}
