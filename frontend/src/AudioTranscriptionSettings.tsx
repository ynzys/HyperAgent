import { FormEvent, useEffect, useRef, useState } from "react";
import { Check, Copy, Eye, EyeOff } from "lucide-react";
import { api, AudioTranscriptionProfile, AudioTranscriptionProfileInput, RealtimeSpeechProfile, RealtimeSpeechProfileInput } from "./api";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";
import { writeClipboardText } from "./clipboard";

const EMPTY_PROFILE: AudioTranscriptionProfileInput = { name: "", base_url: "", model: "", api_key_env: "HYPERAGENT_ASR_API_KEY", language: "", protocol: "auto", is_active: false };
const PROVIDED_PROFILE_IDS = new Set(["audio-siliconflow", "audio-qianwen"]);
const PROVIDED_PROFILE_IDENTITIES = [
  { base_url: "https://api.siliconflow.cn/v1", model: "FunAudioLLM/SenseVoiceSmall", protocol: "openai_compatible" },
  { base_url: "https://maas.qianwenaiapi.com", model: "qwen-audio-3.1-asr-flash-filetrans", protocol: "qianwen_filetrans" },
  { base_url: "https://cn-beijing.maas.qianwenaiapi.com/api/v1", model: "qwen-audio-3.1-asr-flash-filetrans", protocol: "qianwen_filetrans" },
] as const;
const AUDIO_PROFILE_APPLY_URLS = {
  openai_compatible: "https://cloud.siliconflow.cn/account/ak",
  qianwen_filetrans: "https://platform.qianwenai.com/home/api-keys",
} as const;
const REALTIME_SPEECH_API_KEY_ENV = "HYPERAGENT_REALTIME_ASR_API_KEY";
function apiKeyMask(length?: number) { return "*".repeat(Math.max(length || 8, 1)); }
function isProvidedAudioProfile(profile: Pick<AudioTranscriptionProfile, "id" | "base_url" | "model" | "protocol"> | AudioTranscriptionProfileInput) {
  if (profile.id && PROVIDED_PROFILE_IDS.has(profile.id)) return true;
  const baseUrl = profile.base_url.trim().replace(/\/+$/, "");
  return PROVIDED_PROFILE_IDENTITIES.some((provided) =>
    profile.protocol === provided.protocol && profile.model === provided.model && baseUrl === provided.base_url,
  );
}

function RealtimeSpeechSettings() {
  const { t } = useI18n();
  const [profile, setProfile] = useState<RealtimeSpeechProfile | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [region, setRegion] = useState("cn-beijing");
  const [vadSilenceDurationMs, setVadSilenceDurationMs] = useState(800);
  const [audioChunkSizeSamples, setAudioChunkSizeSamples] = useState(4096);
  const [isActive, setIsActive] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedFeedback, setSavedFeedback] = useState(false);
  const savedFeedbackTimer = useRef<number | null>(null);

  useEffect(() => {
    void api.realtimeSpeechProfile().then((saved) => {
      setProfile(saved);
      setApiKey(saved.api_key_configured ? apiKeyMask(saved.api_key_length) : "");
      setApiKeyMasked(saved.api_key_configured);
      setRegion(saved.region);
      setVadSilenceDurationMs(saved.vad_silence_duration_ms ?? 800);
      setAudioChunkSizeSamples(saved.audio_chunk_size_samples ?? 4096);
      setIsActive(saved.is_active);
    }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }, []);

  useEffect(() => () => {
    if (savedFeedbackTimer.current !== null) window.clearTimeout(savedFeedbackTimer.current);
  }, []);

  function beginRealtimeApiKeyEdit() {
    if (apiKeyMasked) {
      setApiKey("");
      setApiKeyMasked(false);
      setApiKeyVisible(false);
    }
  }

  function restoreRealtimeApiKeyMask() {
    if (!apiKey && profile?.api_key_configured) {
      setApiKey(apiKeyMask(profile.api_key_length));
      setApiKeyMasked(true);
    }
  }

  async function copyRealtimeApiKey() {
    if (!apiKey) return;
    try {
      const value = apiKeyMasked ? (await api.realtimeSpeechApiKey()).api_key : apiKey;
      await writeClipboardText(value);
      setApiKeyCopied(true);
      window.setTimeout(() => setApiKeyCopied(false), 2000);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function toggleRealtimeApiKeyVisible() {
    if (apiKeyVisible) {
      setApiKeyVisible(false);
      return;
    }
    if (apiKeyMasked) {
      try {
        setApiKey((await api.realtimeSpeechApiKey()).api_key);
      } catch (reason) {
        setError((reason as Error).message);
        return;
      }
    }
    setApiKeyVisible(true);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    setSavedFeedback(false);
    if (savedFeedbackTimer.current !== null) window.clearTimeout(savedFeedbackTimer.current);
    const input: RealtimeSpeechProfileInput = {
      provider: "qianwen_cloud", model: "qwen3-asr-flash-realtime", region, is_active: isActive,
      vad_silence_duration_ms: vadSilenceDurationMs,
      audio_chunk_size_samples: audioChunkSizeSamples,
      ...(!apiKeyMasked && apiKey.trim() ? { api_key: apiKey.trim() } : {}),
    };
    try {
      const saved = await api.saveRealtimeSpeechProfile(input);
      setProfile(saved);
      setApiKey(saved.api_key_configured ? apiKeyMask(saved.api_key_length) : "");
      setApiKeyMasked(saved.api_key_configured);
      setApiKeyVisible(false);
      setVadSilenceDurationMs(saved.vad_silence_duration_ms ?? 800);
      setAudioChunkSizeSamples(saved.audio_chunk_size_samples ?? 4096);
      setSavedFeedback(true);
      savedFeedbackTimer.current = window.setTimeout(() => {
        setSavedFeedback(false);
        savedFeedbackTimer.current = null;
      }, 3000);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return <form className="profile-form realtime-speech-form" onSubmit={(event) => void save(event)}>
      <div className="form-heading"><div><span className="eyebrow">REAL-TIME ASR</span><h2>{t("settings.realtimeSpeechTitle")}</h2><p>{t("settings.realtimeSpeechDescription")}</p></div></div>
      <label>{t("settings.audioTranscriptionName")}<input value={t("settings.realtimeSpeechTitle")} readOnly /></label>
      <label>{t("settings.audioTranscriptionEndpoint")}<input value={`wss://${region}.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime`} readOnly /></label>
      <label>{t("settings.realtimeSpeechModel")}<input value="qwen3-asr-flash-realtime" readOnly /></label>
      <label>{t("settings.audioTranscriptionProtocol")}<select className="settings-select" value="qianwen_realtime" disabled><option value="qianwen_realtime">{t("settings.realtimeSpeechProtocol")}</option></select></label>
      <label>{t("settings.realtimeSpeechRegion")}<select className="settings-select" value={region} onChange={(event) => setRegion(event.target.value)}>
        <option value="cn-beijing">{t("settings.realtimeSpeechRegionBeijing")}</option><option value="ap-southeast-1">{t("settings.realtimeSpeechRegionSingapore")}</option>
      </select></label>
      <label>{t("settings.audioTranscriptionKeyEnv")}<input value={REALTIME_SPEECH_API_KEY_ENV} readOnly /></label>
      <label className="realtime-api-key-field"><span className="profile-field-label"><span>{t("settings.realtimeSpeechApiKey")}</span>{!IS_WEB_MODE && <button type="button" className="settings-inline-link" onClick={() => void api.openExternalUrl(AUDIO_PROFILE_APPLY_URLS.qianwen_filetrans).catch((reason) => setError((reason as Error).message))}>{t("settings.applyApiKey")}</button>}</span><div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} value={apiKey} onFocus={beginRealtimeApiKeyEdit} onBlur={restoreRealtimeApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); setApiKeyCopied(false); }} placeholder={profile?.api_key_configured ? t("settings.realtimeSpeechApiKeySaved") : t("settings.realtimeSpeechApiKeyRequired")} autoComplete="new-password" /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyRealtimeApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={!apiKey}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleRealtimeApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
      <p className="secret-note">{profile?.api_key_configured ? t("settings.realtimeSpeechKeyConfigured") : t("settings.realtimeSpeechKeyMissing")}</p>
      <label>{t("settings.audioTranscriptionLanguage")}<input value="zh" readOnly /></label>
      <label>{t("settings.realtimeSpeechVadSilenceDuration")}<input type="number" min={200} max={6000} step={100} required value={vadSilenceDurationMs} onChange={(event) => setVadSilenceDurationMs(event.currentTarget.valueAsNumber || 800)} /></label>
      <p className="secret-note">{t("settings.realtimeSpeechVadSilenceHelp")}</p>
      <label>{t("settings.realtimeSpeechAudioChunkSize")}<select className="settings-select" value={audioChunkSizeSamples} onChange={(event) => setAudioChunkSizeSamples(Number(event.target.value))}>
        {[1024, 2048, 4096, 8192].map((size) => <option key={size} value={size}>{size.toLocaleString()}</option>)}
      </select></label>
      <p className="secret-note">{t("settings.realtimeSpeechAudioChunkSizeHelp")}</p>
      <label className="realtime-speech-active"><input type="checkbox" checked={isActive} onChange={(event) => setIsActive(event.target.checked)} />{t("settings.realtimeSpeechEnable")}</label>
      {profile?.is_active && <p className="secret-note">{t("settings.realtimeSpeechEnabled")}</p>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {savedFeedback && <div className="settings-action-feedback" role="status" aria-live="polite"><Check size={16} aria-hidden="true" /><span>{t("settings.saved")}</span></div>}
      <footer className="settings-save-footer"><button className="primary" disabled={saving || loading || (isActive && !profile?.api_key_configured && !apiKey.trim())}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
    </form>;
}

export function AudioTranscriptionSettings() {
  const { t } = useI18n();
  const [profiles, setProfiles] = useState<AudioTranscriptionProfile[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [realtimeSelected, setRealtimeSelected] = useState(false);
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
    setRealtimeSelected(false);
    setSelectedId(profile.id);
    setDraft({ id: profile.id, name: profile.name, base_url: profile.base_url, model: profile.model, api_key_env: profile.api_key_env, language: profile.language, protocol: profile.protocol || "auto", is_active: profile.is_active });
    setApiKey(profile.api_key_configured ? apiKeyMask(profile.api_key_length) : "");
    setApiKeyMasked(profile.api_key_configured);
    setApiKeyVisible(false);
    setApiKeyCopied(false);
    setKeyConfigured(profile.api_key_configured);
  }
  function loadProfiles() {
    setLoading(true);
    void api.audioTranscriptionProfiles().then((items) => { const providedItems = items.filter(isProvidedAudioProfile); setProfiles(providedItems); const next = providedItems.find((item) => item.id === selectedId) || providedItems[0]; if (next) applyProfile(next); else { setSelectedId(null); setDraft({ ...EMPTY_PROFILE }); } setError(null); }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }
  useEffect(() => { loadProfiles(); }, []);
  function updateDraft<K extends keyof AudioTranscriptionProfileInput>(key: K, value: AudioTranscriptionProfileInput[K]) { setDraft((current) => ({ ...current, [key]: value })); }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft.id || !isProvidedAudioProfile(draft)) return;
    setSaving(true); setError(null);
    try { const saved = await api.saveAudioTranscriptionProfile({ ...draft, api_key: apiKeyMasked ? undefined : apiKey || undefined }); setProfiles((items) => items.map((item) => item.id === saved.id || saved.is_active ? { ...item, ...(item.id === saved.id ? saved : {}), is_active: item.id === saved.id ? saved.is_active : false } : item)); applyProfile(saved); }
    catch (reason) { setError((reason as Error).message); } finally { setSaving(false); }
  }
  async function activate() { if (!draft.id) return; setSaving(true); setError(null); try { const active = await api.activateAudioTranscriptionProfile(draft.id); setProfiles((items) => items.map((item) => ({ ...item, is_active: item.id === active.id }))); applyProfile(active); } catch (reason) { setError((reason as Error).message); } finally { setSaving(false); } }
  function beginApiKeyEdit() { if (apiKeyMasked) { setApiKey(""); setApiKeyMasked(false); setApiKeyVisible(false); } }
  function restoreApiKeyMask() { if (!apiKey && keyConfigured) { setApiKey(apiKeyMask(draft.id ? profiles.find((item) => item.id === draft.id)?.api_key_length : undefined)); setApiKeyMasked(true); } }
  async function copyApiKey() {
    if (!apiKey) return;
    try { const value = apiKeyMasked && draft.id ? (await api.audioTranscriptionProfileApiKey(draft.id)).api_key : apiKey; await writeClipboardText(value); setApiKeyCopied(true); window.setTimeout(() => setApiKeyCopied(false), 2000); } catch (reason) { setError((reason as Error).message); }
  }
  async function toggleApiKeyVisible() {
    if (apiKeyVisible) { setApiKeyVisible(false); return; }
    if (apiKeyMasked && draft.id) { try { setApiKey((await api.audioTranscriptionProfileApiKey(draft.id)).api_key); } catch (reason) { setError((reason as Error).message); return; } }
    setApiKeyVisible(true);
  }

  return <section className="settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.audioTranscription")}</h1><p>{t("settings.audioTranscriptionDescription")}</p></div></header>
    <div className="profile-layout">
      <aside className="profile-list"><div className="profile-list-head"><span>{t("settings.audioTranscriptionProfiles")}</span></div>
        {profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => applyProfile(profile)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.model} / {profile.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{profile.is_active ? ` / ${t("settings.active")}` : ""}</span></button>)}
        {profiles.length > 0 && <div className="profile-list-divider" role="separator" aria-orientation="horizontal" />}
        <button type="button" className={`profile-item ${realtimeSelected ? "selected" : ""}`} onClick={() => { setSelectedId(null); setRealtimeSelected(true); }}><span className="profile-item-name">{t("settings.realtimeSpeechTitle")}</span><span className="profile-item-meta">qwen3-asr-flash-realtime</span></button>
      </aside>
      {realtimeSelected ? <RealtimeSpeechSettings /> : selectedId ? <form className="profile-form" onSubmit={save}>
        <div className="form-heading"><div><span className="eyebrow">REMOTE ASR</span><h2>{t("settings.audioTranscriptionProfiles")}</h2></div>{selectedId && <div className="profile-actions"><button type="button" onClick={() => void activate()} disabled={saving || draft.is_active || !keyConfigured}>{t("settings.activate")}</button></div>}</div>
        <label>{t("settings.audioTranscriptionName")}<input required value={draft.name} readOnly /></label>
        <label>{t("settings.audioTranscriptionEndpoint")}<input required type="url" value={draft.base_url} readOnly /></label>
        <label>{t("settings.audioTranscriptionModel")}<input required value={draft.model} readOnly /></label>
        <label>{t("settings.audioTranscriptionProtocol")}<select className="settings-select" value={draft.protocol || "auto"} disabled><option value="auto">{t("settings.audioTranscriptionProtocolAuto")}</option><option value="openai_compatible">{t("settings.audioTranscriptionProtocolOpenAI")}</option><option value="qianwen_filetrans">{t("settings.audioTranscriptionProtocolQianwen")}</option></select></label>
        <label>{t("settings.audioTranscriptionKeyEnv")}<input required value={draft.api_key_env} readOnly /></label>
        <label><span className="profile-field-label"><span>{t("settings.audioTranscriptionApiKey")}</span>{!IS_WEB_MODE && <button type="button" className="settings-inline-link" onClick={() => { const url = AUDIO_PROFILE_APPLY_URLS[draft.protocol as keyof typeof AUDIO_PROFILE_APPLY_URLS] || AUDIO_PROFILE_APPLY_URLS.openai_compatible; void api.openExternalUrl(url).catch((reason) => setError((reason as Error).message)); }}>{t("settings.applyApiKey")}</button>}</span><div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={keyConfigured ? t("settings.enterReplacementKey") : t("settings.pasteApiKey")} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={!apiKey}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
        <p className="secret-note">{t("settings.audioTranscriptionApiKeyHint")}</p>
        <label>{t("settings.audioTranscriptionLanguage")}<input value={draft.language || ""} onChange={(event) => updateDraft("language", event.target.value)} placeholder="zh" /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <p className="secret-note">{draft.is_active ? t("settings.audioTranscriptionActiveHint") : t("settings.audioTranscriptionInactiveHint")}</p>
        <footer className="settings-save-footer"><button className="primary" disabled={saving || loading || !selectedId}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
      </form> : <div className="profile-form profile-empty">{t("settings.noSupportedModels")}</div>}
    </div>
  </section>;
}
