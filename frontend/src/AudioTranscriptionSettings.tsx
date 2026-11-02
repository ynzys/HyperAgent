import { FormEvent, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff } from "lucide-react";
import { api, AudioTranscriptionProfile, AudioTranscriptionProfileInput } from "./api";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

const EMPTY_PROFILE: AudioTranscriptionProfileInput = { name: "", base_url: "", model: "", api_key_env: "HYDROAGENT_ASR_API_KEY", language: "", protocol: "auto", is_active: false };
const AUDIO_PROFILE_APPLY_URLS = {
  openai_compatible: "https://cloud.siliconflow.cn/account/ak",
  qianwen_filetrans: "https://platform.qianwenai.com/home/api-keys",
} as const;
function apiKeyMask(length?: number) { return "*".repeat(Math.max(length || 8, 1)); }

export function AudioTranscriptionSettings() {
  const { t } = useI18n();
  const [profiles, setProfiles] = useState<AudioTranscriptionProfile[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<AudioTranscriptionProfileInput>({ ...EMPTY_PROFILE });
  const [keyConfigured, setKeyConfigured] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function applyProfile(profile: AudioTranscriptionProfile) {
    setSelectedId(profile.id);
    setDraft({ id: profile.id, name: profile.name, base_url: profile.base_url, model: profile.model, api_key_env: profile.api_key_env, language: profile.language, protocol: profile.protocol || "auto", is_active: profile.is_active });
    setApiKey(profile.api_key_configured ? apiKeyMask(profile.api_key_length) : "");
    setApiKeyMasked(profile.api_key_configured);
    setApiKeyVisible(false);
    setApiKeyCopied(false);
    setKeyConfigured(profile.api_key_configured);
  }
  function createProfile() { setSelectedId(null); setDraft({ ...EMPTY_PROFILE }); setApiKey(""); setApiKeyMasked(false); setApiKeyVisible(false); setApiKeyCopied(false); setKeyConfigured(false); setError(null); }
  function loadProfiles() {
    setLoading(true);
    void api.audioTranscriptionProfiles().then((items) => { setProfiles(items); const next = items.find((item) => item.id === selectedId) || items[0]; if (next) applyProfile(next); else createProfile(); setError(null); }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }
  useEffect(() => { loadProfiles(); }, []);
  function updateDraft<K extends keyof AudioTranscriptionProfileInput>(key: K, value: AudioTranscriptionProfileInput[K]) { setDraft((current) => ({ ...current, [key]: value })); }
  async function save(event: FormEvent) {
    event.preventDefault(); setSaving(true); setError(null);
    try { const saved = await api.saveAudioTranscriptionProfile({ ...draft, api_key: apiKeyMasked ? undefined : apiKey || undefined }); setProfiles((items) => items.some((item) => item.id === saved.id) ? items.map((item) => item.id === saved.id || saved.is_active ? { ...item, ...(item.id === saved.id ? saved : {}), is_active: item.id === saved.id ? saved.is_active : false } : item) : [...items, saved]); applyProfile(saved); }
    catch (reason) { setError((reason as Error).message); } finally { setSaving(false); }
  }
  async function activate() { if (!draft.id) return; setSaving(true); setError(null); try { const active = await api.activateAudioTranscriptionProfile(draft.id); setProfiles((items) => items.map((item) => ({ ...item, is_active: item.id === active.id }))); applyProfile(active); } catch (reason) { setError((reason as Error).message); } finally { setSaving(false); } }
  async function removeProfile() { if (!draft.id) return; setSaving(true); setError(null); try { await api.deleteAudioTranscriptionProfile(draft.id); createProfile(); loadProfiles(); } catch (reason) { setError((reason as Error).message); } finally { setSaving(false); } }
  function beginApiKeyEdit() { if (apiKeyMasked) { setApiKey(""); setApiKeyMasked(false); setApiKeyVisible(false); } }
  function restoreApiKeyMask() { if (!apiKey && keyConfigured) { setApiKey(apiKeyMask(draft.id ? profiles.find((item) => item.id === draft.id)?.api_key_length : undefined)); setApiKeyMasked(true); } }
  async function copyApiKey() {
    if (!apiKey) return;
    if (IS_WEB_MODE && apiKeyMasked) return;
    try { const value = apiKeyMasked && draft.id ? (await api.audioTranscriptionProfileApiKey(draft.id)).api_key : apiKey; await navigator.clipboard.writeText(value); setApiKeyCopied(true); window.setTimeout(() => setApiKeyCopied(false), 2000); } catch { /* Clipboard is optional. */ }
  }
  async function toggleApiKeyVisible() {
    if (IS_WEB_MODE && apiKeyMasked) return;
    if (apiKeyVisible) { setApiKeyVisible(false); return; }
    if (apiKeyMasked && draft.id) { try { setApiKey((await api.audioTranscriptionProfileApiKey(draft.id)).api_key); } catch (reason) { setError((reason as Error).message); return; } }
    setApiKeyVisible(true);
  }

  return <section className="settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.audioTranscription")}</h1><p>{t("settings.audioTranscriptionDescription")}</p></div></header>
    <div className="profile-layout">
      <aside className="profile-list"><div className="profile-list-head"><span>{t("settings.audioTranscriptionProfiles")}</span><button type="button" onClick={createProfile} title={t("settings.newAudioTranscription")} aria-label={t("settings.newAudioTranscription")}>+</button></div>
        {profiles.length ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => applyProfile(profile)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.model} / {profile.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{profile.is_active ? ` / ${t("settings.active")}` : ""}</span></button>) : <div className="profile-empty">{t("settings.newAudioTranscription")}</div>}
      </aside>
      <form className="profile-form" onSubmit={save}>
        <div className="form-heading"><div><span className="eyebrow">REMOTE ASR</span><h2>{selectedId ? t("settings.editAudioTranscription") : t("settings.newAudioTranscription")}</h2></div>{selectedId && <div className="profile-actions"><button type="button" onClick={() => void activate()} disabled={saving || draft.is_active || !keyConfigured}>{t("settings.activate")}</button><button type="button" className="danger-text" onClick={() => void removeProfile()} disabled={saving}>{t("common.remove")}</button></div>}</div>
        <label>{t("settings.audioTranscriptionName")}<input required value={draft.name} onChange={(event) => updateDraft("name", event.target.value)} placeholder="Paraformer" /></label>
        <label>{t("settings.audioTranscriptionEndpoint")}<input required type="url" value={draft.base_url} onChange={(event) => updateDraft("base_url", event.target.value)} placeholder="https://api.example.com/v1" /></label>
        <label>{t("settings.audioTranscriptionModel")}<input required value={draft.model} onChange={(event) => updateDraft("model", event.target.value)} placeholder="whisper-1" /></label>
        <label>{t("settings.audioTranscriptionProtocol")}<select className="settings-select" value={draft.protocol || "auto"} onChange={(event) => updateDraft("protocol", event.target.value as AudioTranscriptionProfileInput["protocol"])}><option value="auto">{t("settings.audioTranscriptionProtocolAuto")}</option><option value="openai_compatible">{t("settings.audioTranscriptionProtocolOpenAI")}</option><option value="qianwen_filetrans">{t("settings.audioTranscriptionProtocolQianwen")}</option></select></label>
        <label>{t("settings.audioTranscriptionKeyEnv")}<input required value={draft.api_key_env} onChange={(event) => updateDraft("api_key_env", event.target.value)} placeholder="HYDROAGENT_ASR_API_KEY" /></label>
        <label><span className="profile-field-label"><span>{t("settings.audioTranscriptionApiKey")}</span>{!IS_WEB_MODE && <button type="button" className="settings-inline-link" onClick={() => { const url = AUDIO_PROFILE_APPLY_URLS[draft.protocol as keyof typeof AUDIO_PROFILE_APPLY_URLS] || AUDIO_PROFILE_APPLY_URLS.openai_compatible; void api.openExternalUrl(url).catch((reason) => setError((reason as Error).message)); }}>{t("settings.applyApiKey")}</button>}</span><div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={keyConfigured ? t("settings.enterReplacementKey") : t("settings.pasteApiKey")} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={!apiKey || (IS_WEB_MODE && apiKeyMasked)}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} disabled={IS_WEB_MODE && apiKeyMasked}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
        <p className="secret-note">{t("settings.audioTranscriptionApiKeyHint")}</p>
        <label>{t("settings.audioTranscriptionLanguage")}<input value={draft.language || ""} onChange={(event) => updateDraft("language", event.target.value)} placeholder="zh" /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <p className="secret-note">{draft.is_active ? t("settings.audioTranscriptionActiveHint") : t("settings.audioTranscriptionInactiveHint")}</p>
        <footer className="settings-save-footer"><button className="primary" disabled={saving || loading}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
      </form>
    </div>
  </section>;
}
