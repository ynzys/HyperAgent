import { FormEvent, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff } from "lucide-react";
import { api, OcrProfile, OcrProfileInput } from "./api";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

const EMPTY_PROFILE: OcrProfileInput = {
  name: "Qwen3.5 OCR",
  base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1",
  model: "qwen3.5-ocr",
  api_key_env: "DASHSCOPE_API_KEY",
  is_active: false,
};

function apiKeyMask(length?: number) { return "*".repeat(Math.max(length || 8, 1)); }

export function OcrSettings() {
  const { t } = useI18n();
  const [profiles, setProfiles] = useState<OcrProfile[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<OcrProfileInput>({ ...EMPTY_PROFILE });
  const [keyConfigured, setKeyConfigured] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function applyProfile(profile: OcrProfile) {
    setSelectedId(profile.id);
    setDraft({ id: profile.id, name: profile.name, base_url: profile.base_url, model: profile.model, api_key_env: profile.api_key_env, is_active: profile.is_active });
    setApiKey(profile.api_key_configured ? apiKeyMask(profile.api_key_length) : "");
    setApiKeyMasked(profile.api_key_configured);
    setApiKeyVisible(false);
    setApiKeyCopied(false);
    setKeyConfigured(profile.api_key_configured);
  }

  function createProfile() {
    setSelectedId(null);
    setDraft({ ...EMPTY_PROFILE });
    setApiKey("");
    setApiKeyMasked(false);
    setApiKeyVisible(false);
    setApiKeyCopied(false);
    setKeyConfigured(false);
    setError(null);
  }

  function loadProfiles() {
    setLoading(true);
    void api.ocrProfiles().then((items) => {
      setProfiles(items);
      const next = items.find((item) => item.id === selectedId) || items[0];
      if (next) applyProfile(next); else createProfile();
      setError(null);
    }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }

  useEffect(() => { loadProfiles(); }, []);
  function updateDraft<K extends keyof OcrProfileInput>(key: K, value: OcrProfileInput[K]) { setDraft((current) => ({ ...current, [key]: value })); }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const saved = await api.saveOcrProfile({ ...draft, api_key: apiKeyMasked ? undefined : apiKey || undefined });
      setProfiles((items) => items.some((item) => item.id === saved.id)
        ? items.map((item) => item.id === saved.id || saved.is_active ? { ...item, ...(item.id === saved.id ? saved : {}), is_active: item.id === saved.id ? saved.is_active : false } : item)
        : [...items, saved]);
      applyProfile(saved);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function activate() {
    if (!draft.id) return;
    setSaving(true);
    setError(null);
    try {
      const active = await api.activateOcrProfile(draft.id);
      setProfiles((items) => items.map((item) => ({ ...item, is_active: item.id === active.id })));
      applyProfile(active);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function removeProfile() {
    if (!draft.id) return;
    setSaving(true);
    setError(null);
    try {
      await api.deleteOcrProfile(draft.id);
      createProfile();
      loadProfiles();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  function beginApiKeyEdit() {
    if (apiKeyMasked) {
      setApiKey("");
      setApiKeyMasked(false);
      setApiKeyVisible(false);
    }
  }

  function restoreApiKeyMask() {
    if (!apiKey && keyConfigured) {
      setApiKey(apiKeyMask(draft.id ? profiles.find((item) => item.id === draft.id)?.api_key_length : undefined));
      setApiKeyMasked(true);
    }
  }

  async function copyApiKey() {
    if (!apiKey) return;
    try {
      const value = apiKeyMasked && draft.id ? (await api.ocrProfileApiKey(draft.id)).api_key : apiKey;
      await navigator.clipboard.writeText(value);
      setApiKeyCopied(true);
      window.setTimeout(() => setApiKeyCopied(false), 2000);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function toggleApiKeyVisible() {
    if (apiKeyVisible) {
      setApiKeyVisible(false);
      return;
    }
    if (apiKeyMasked && draft.id) {
      try { setApiKey((await api.ocrProfileApiKey(draft.id)).api_key); }
      catch (reason) { setError((reason as Error).message); return; }
    }
    setApiKeyVisible(true);
  }

  return <section className="settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.ocr")}</h1><p>{t("settings.ocrDescription")}</p></div></header>
    <div className="profile-layout">
      <aside className="profile-list"><div className="profile-list-head"><span>{t("settings.ocrProfiles")}</span><button type="button" onClick={createProfile} title={t("settings.newOcrProfile")} aria-label={t("settings.newOcrProfile")}>+</button></div>
        {profiles.length ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => applyProfile(profile)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.model} / {profile.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{profile.is_active ? ` / ${t("settings.active")}` : ""}</span></button>) : <div className="profile-empty">{t("settings.newOcrProfile")}</div>}
      </aside>
      <form className="profile-form" onSubmit={save}>
        <div className="form-heading"><div><span className="eyebrow">QWEN OCR</span><h2>{selectedId ? t("settings.editOcrProfile") : t("settings.newOcrProfile")}</h2></div>{selectedId && <div className="profile-actions"><button type="button" onClick={() => void activate()} disabled={saving || draft.is_active || !keyConfigured}>{t("settings.activate")}</button><button type="button" className="danger-text" onClick={() => void removeProfile()} disabled={saving}>{t("common.remove")}</button></div>}</div>
        <label>{t("settings.ocrName")}<input required value={draft.name} onChange={(event) => updateDraft("name", event.target.value)} /></label>
        <label>{t("settings.ocrEndpoint")}<input required type="url" value={draft.base_url} onChange={(event) => updateDraft("base_url", event.target.value)} placeholder="https://maas.qianwenaiapi.com/compatible-mode/v1" /></label>
        <label>{t("settings.ocrModel")}<input required value={draft.model} onChange={(event) => updateDraft("model", event.target.value)} placeholder="qwen3.5-ocr" /></label>
        <label>{t("settings.ocrKeyEnv")}<input required value={draft.api_key_env} onChange={(event) => updateDraft("api_key_env", event.target.value)} placeholder="DASHSCOPE_API_KEY" /></label>
        <label><span className="profile-field-label"><span>{t("settings.ocrApiKey")}</span>{!IS_WEB_MODE && <button type="button" className="settings-inline-link" onClick={() => void api.openExternalUrl("https://platform.qianwenai.com/home/api-keys").catch((reason) => setError((reason as Error).message))}>{t("settings.applyApiKey")}</button>}</span><div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={keyConfigured ? t("settings.enterReplacementKey") : t("settings.pasteApiKey")} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={!apiKey}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
        <p className="secret-note">{t("settings.ocrApiKeyHint")}</p>
        {error && <div className="form-error" role="alert">{error}</div>}
        <p className="secret-note">{draft.is_active ? t("settings.ocrActiveHint") : t("settings.ocrInactiveHint")}</p>
        <footer className="settings-save-footer"><button className="primary" disabled={saving || loading}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
      </form>
    </div>
  </section>;
}
