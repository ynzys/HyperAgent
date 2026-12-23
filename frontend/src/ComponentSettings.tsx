import { useEffect, useState } from "react";
import { api, type ComponentStatus } from "./api";
import { ConfirmDialog } from "./DeleteDialog";
import { useI18n } from "./i18n";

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
    const timer = window.setInterval(refresh, state?.installing ? 1200 : 8000);
    return () => { current = false; window.clearInterval(timer); };
  }, [busy, state?.installing]);

  async function perform(action: () => Promise<ComponentStatus>) {
    setBusy(true);
    setError("");
    try { setState(await action()); }
    catch (reason) { setError(String(reason)); }
    finally { setBusy(false); setRemoving(undefined); }
  }

  const disabled = busy || Boolean(state?.installing);
  const visible = state?.default_mode !== "headless";
  return <section className="settings-page web-settings-page">
    <header className="settings-page-header">
      <div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("components.title")}</h1><p>{t("components.intro")}</p></div>
    </header>
    <div className="web-settings-form">
      {error && <div className="form-error" role="alert">{error}</div>}
      <section className="appearance-section web-settings-section">
        <h2>{t("chat.networkModeBrowser")} {state?.ready && ' · ' + t("components.ready")}</h2>
        <div className="web-default-row">
          <div><strong>{t("components.showWindow")}</strong><small id="browser-window-hint">{t("components.windowHint")}</small></div>
          <button type="button" role="switch" className={visible ? "settings-toggle enabled" : "settings-toggle"}
            aria-checked={visible} aria-label={t("components.showWindow")} aria-describedby="browser-window-hint"
            disabled={disabled || !state} onClick={() => {
              setSavingMode(true);
              void perform(() => api.setBrowserWindow(!visible)).finally(() => setSavingMode(false));
            }}><span /></button>
        </div>
        <p className="web-settings-section-description">{t("components.hint")}</p>
        <p className="web-settings-section-description" style={{ overflowWrap: "anywhere" }}>{state?.root}<br />{state?.browser}</p>
        <footer className="settings-save-footer">
          <button type="button" className="primary" disabled={disabled || !state} onClick={() => void perform(api.installBrowser)}>
            {disabled && !removing && !savingMode ? t("components.busy") : t("components.install")} {state?.installing}
          </button>
        </footer>
      </section>
      {state?.items.map(item => <section key={item.id} className="appearance-section web-settings-section">
        <h2>{item.name} · {item.resolved_version ?? item.version}</h2>
        <p className="web-settings-section-description" style={{ overflowWrap: "anywhere" }}>
          {item.issue ? t(item.issue === "repair" ? "components.repair" : "components.incompatible") : item.source === "system" ? t("components.system") : item.installed ? t("components.managed") + " · " + (item.size / 1048576).toFixed(1) + " MiB" : item.name === "chromium" && state.browser ? t("components.optional") : t("components.missing")} · {item.source === "system" ? item.resolved_version : state.target} · {consumers(item.consumers)}
          {item.active > 0 && " · " + t("components.used")}<br />{item.resolved_path ?? item.path}
          {item.required_by.length > 0 && <><br />{t("components.required")} {item.required_by.join(", ")}</>}
        </p>
        {item.owned && <footer className="settings-save-footer"><button type="button" className="danger" disabled={disabled || item.active > 0 || item.required_by.length > 0} onClick={() => setRemoving(item)}>{t("components.remove")} {item.name}</button></footer>}
      </section>)}
    </div>
    {removing && <ConfirmDialog title={t("components.remove") + " " + removing.id} description={t("components.confirm") + " " + consumers(removing.consumers)} confirmLabel={t("components.remove")} confirming={busy} onCancel={() => setRemoving(undefined)} onConfirm={() => void perform(() => api.removeComponent(removing.id))} />}
  </section>;
}
