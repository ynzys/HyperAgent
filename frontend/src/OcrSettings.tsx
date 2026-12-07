import { FormEvent, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff } from "lucide-react";
import { api, OcrProfile, OcrProfileInput } from "./api";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";
import { writeClipboardText } from "./clipboard";

const EMPTY_PROFILE: OcrProfileInput = {
  name: "Qwen3.5 OCR",
  base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1",
  model: "qwen3.5-ocr",
  api_key_env: "DASHSCOPE_API_KEY",
  is_active: false,
};
const PROVIDED_PROFILE_IDS = new Set(["ocr-qwen-35"]);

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

  function loadProfiles() {
    setLoading(true);
    void api.ocrProfiles().then((items) => {
      const providedItems = items.filter((item) => PROVIDED_PROFILE_IDS.has(item.id));
      setProfiles(providedItems);
      const next = providedItems.find((item) => item.id === selectedId) || providedItems[0];
      if (next) applyProfile(next);
      else { setSelectedId(null); setDraft({ ...EMPTY_PROFILE }); }
      setError(null);
    }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }

  useEffect(() => { loadProfiles(); }, []);
  function updateDraft<K extends keyof OcrProfileInput>(key: K, value: OcrProfileInput[K]) { setDraft((current) => ({ ...current, [key]: value })); }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft.id || !PROVIDED_PROFILE_IDS.has(draft.id)) return;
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
      await writeClipboardText(value);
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
      <aside className="profile-list"><div className="profile-list-head"><span>{t("settings.ocrProfiles")}</span></div>
        {profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => applyProfile(profile)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.model} / {profile.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{profile.is_active ? ` / ${t("settings.defaultProfile")}` : ""}</span></button>)}
      </aside>
      {selectedId ? <form className="profile-form" onSubmit={save}>
        <div className="form-heading"><div><span className="eyebrow">QWEN OCR</span><h2>{t("settings.ocrProfiles")}</h2></div>{selectedId && profiles.length > 1 && <div className="profile-actions"><button type="button" onClick={() => void activate()} disabled={saving || draft.is_active || !keyConfigured}>{t("settings.setAsDefault")}</button></div>}</div>
        <label>{t("settings.ocrName")}<input required value={draft.name} readOnly /></label>
        <label>{t("settings.ocrEndpoint")}<input required type="url" value={draft.base_url} readOnly /></label>
        <label>{t("settings.ocrModel")}<input required value={draft.model} readOnly /></label>
        <label>{t("settings.ocrKeyEnv")}<input required value={draft.api_key_env} readOnly /></label>
        <label><span className="profile-field-label"><span>{t("settings.ocrApiKey")}</span>{!IS_WEB_MODE && <button type="button" className="settings-inline-link" onClick={() => void api.openExternalUrl("https://platform.qianwenai.com/home/api-keys").catch((reason) => setError((reason as Error).message))}>{t("settings.applyApiKey")}</button>}</span><div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={keyConfigured ? t("settings.enterReplacementKey") : t("settings.pasteApiKey")} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={!apiKey}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
        <p className="secret-note">{t("settings.ocrApiKeyHint")}</p>
        {error && <div className="form-error" role="alert">{error}</div>}
        <p className="secret-note">{draft.is_active ? t("settings.ocrDefaultHint") : t("settings.ocrNotDefaultHint")}</p>
        <footer className="settings-save-footer"><button className="primary" disabled={saving || loading || !selectedId}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
      </form> : <div className="profile-form profile-empty">{t("settings.noSupportedModels")}</div>}
    </div>
  </section>;
}
