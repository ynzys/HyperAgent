import { FormEvent, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff, ExternalLink } from "lucide-react";
import { api, type TransportMode, type VideoGenerationSettings, type VideoGenerationSettingsInput } from "./api";
import { writeClipboardText } from "./clipboard";
import { useI18n } from "./i18n";

type VideoProvider = VideoGenerationSettingsInput["provider"];
const BUILTIN_PROFILE_IDS = ["video-google", "video-qianwen-cloud", "video-bytedance"] as const;
const PROVIDER_SIGNUP_URLS: Record<VideoProvider, string> = {
  google: "https://aistudio.google.com/apikey",
  qianwen_cloud: "https://platform.qianwenai.com/home/api-keys",
  bytedance: "https://console.volcengine.com/ark/region:cn-beijing/openManagement",
};

function providerName(provider: VideoProvider, t: ReturnType<typeof useI18n>["t"]) {
  if (provider === "google") return "Google Gemini Omni Flash";
  return provider === "qianwen_cloud" ? t("settings.videoGenerationQianwenCloud") : t("settings.videoGenerationByteDance");
}

function apiKeyMask(length?: number) { return "*".repeat(Math.max(length || 8, 1)); }

export function VideoGenerationSettings() {
  const { t } = useI18n();
  const [profiles, setProfiles] = useState<VideoGenerationSettings[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<VideoGenerationSettingsInput | null>(null);
  const [newModelId, setNewModelId] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [keyConfigured, setKeyConfigured] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function applyProfile(profile: VideoGenerationSettings) {
    setSelectedId(profile.id);
    setDraft({
      id: profile.id,
      provider: profile.provider,
      name: profile.name,
      base_url: profile.base_url,
      model: profile.model,
      model_ids: profile.model_ids,
      transport_mode: profile.transport_mode,
      proxy_url: profile.proxy_url,
      is_active: profile.is_active,
    });
    setNewModelId("");
    setApiKey(profile.api_key_configured ? apiKeyMask(profile.api_key_length) : "");
    setApiKeyMasked(profile.api_key_configured);
    setApiKeyVisible(false);
    setApiKeyCopied(false);
    setKeyConfigured(profile.api_key_configured);
  }

  function loadProfiles() {
    setLoading(true);
    void api.videoGenerationSettings().then((items) => {
      const builtins = BUILTIN_PROFILE_IDS.flatMap((id) => {
        const profile = items.find((item) => item.id === id);
        return profile ? [profile] : [];
      });
      setProfiles(builtins);
      const next = builtins.find((item) => item.id === selectedId) || builtins.find((item) => item.is_active) || builtins[0];
      if (next) applyProfile(next);
      else { setSelectedId(null); setDraft(null); }
      setError(null);
    }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }

  useEffect(() => { loadProfiles(); }, []);

  function updateDraft<K extends keyof VideoGenerationSettingsInput>(key: K, value: VideoGenerationSettingsInput[K]) {
    setDraft((current) => current ? { ...current, [key]: value } : current);
  }

  function addModelId() {
    if (!draft) return;
    const modelId = newModelId.trim();
    if (!modelId || modelId.length > 512 || draft.model_ids.includes(modelId) || draft.model_ids.length >= 100) return;
    updateDraft("model_ids", [...draft.model_ids, modelId]);
    setNewModelId("");
  }

  function removeSelectedModelId() {
    if (!draft || draft.model_ids.length <= 1) return;
    const remaining = draft.model_ids.filter((modelId) => modelId !== draft.model);
    updateDraft("model_ids", remaining);
    updateDraft("model", remaining[0]);
  }

  function beginApiKeyEdit() {
    if (apiKeyMasked) { setApiKey(""); setApiKeyMasked(false); setApiKeyVisible(false); }
  }

  function restoreApiKeyMask() {
    if (!apiKey && keyConfigured) { setApiKey(apiKeyMask()); setApiKeyMasked(true); }
  }

  async function copyApiKey() {
    if (!draft || (!apiKey && !keyConfigured)) return;
    try {
      const value = apiKey && !apiKeyMasked ? apiKey : (await api.videoGenerationApiKey(draft.id)).api_key;
      await writeClipboardText(value);
      setApiKeyCopied(true);
      window.setTimeout(() => setApiKeyCopied(false), 2000);
    } catch (reason) { setError((reason as Error).message); }
  }

  async function toggleApiKeyVisible() {
    if (apiKeyVisible) { setApiKeyVisible(false); return; }
    if ((apiKeyMasked || !apiKey) && keyConfigured && draft) {
      try { setApiKey((await api.videoGenerationApiKey(draft.id)).api_key); setApiKeyMasked(false); }
      catch (reason) { setError((reason as Error).message); return; }
    }
    setApiKeyVisible(true);
  }

  async function openProviderConsole() {
    if (!draft) return;
    try { await api.openExternalUrl(PROVIDER_SIGNUP_URLS[draft.provider]); }
    catch (reason) { setError((reason as Error).message); }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await api.saveVideoGenerationSettings({
        ...draft,
        api_key: apiKeyMasked ? undefined : apiKey.trim() || undefined,
      });
      setProfiles((items) => [
        ...items.filter((item) => item.id !== saved.id).map((item) => saved.is_active ? { ...item, is_active: false } : item),
        saved,
      ].sort((left, right) => Number(right.is_active) - Number(left.is_active) || left.name.localeCompare(right.name)));
      applyProfile(saved);
    } catch (reason) { setError((reason as Error).message); }
    finally { setSaving(false); }
  }

  async function activate() {
    if (!draft || !keyConfigured) return;
    setSaving(true);
    setError(null);
    try {
      const active = await api.activateVideoGenerationProfile(draft.id);
      setProfiles((items) => items.map((item) => ({ ...item, is_active: item.id === active.id })));
      applyProfile(active);
    } catch (reason) { setError((reason as Error).message); }
    finally { setSaving(false); }
  }

  return <section className="settings-page">
    <header className="settings-page-header">
      <div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.videoGeneration")}</h1><p>{t("settings.videoGenerationDescription")}</p></div>
    </header>
    <div className="profile-layout">
      <aside className="profile-list">
        <div className="profile-list-head"><span>{t("settings.videoGenerationProfiles")}</span></div>
        {profiles.map((profile) => <button
          type="button"
          key={profile.id}
          className={`profile-item ${selectedId === profile.id ? "selected" : ""}`}
          onClick={() => applyProfile(profile)}
        >
          <span className="profile-item-name">{profile.name}</span>
          <span className="profile-item-meta">{profile.model} / {profile.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{profile.is_active ? ` / ${t("settings.defaultProfile")}` : ""}</span>
        </button>)}
      </aside>
      {draft ? <form className="profile-form" onSubmit={(event) => void save(event)}>
        <div className="form-heading">
          <div><span className="eyebrow">{providerName(draft.provider, t).toUpperCase()}</span><h2>{t("settings.videoGenerationProfile")}</h2></div>
          <div className="profile-actions">{selectedId && profiles.length > 1 && profiles.some((item) => item.id === selectedId) && <button type="button" onClick={() => void activate()} disabled={saving || loading || draft.is_active || !keyConfigured}>{t("settings.setAsDefault")}</button>}</div>
        </div>
        <label>{t("settings.videoGenerationProvider")}<input value={providerName(draft.provider, t)} readOnly /></label>
        <label>{t("settings.videoGenerationName")}<input required maxLength={120} value={draft.name} onChange={(event) => updateDraft("name", event.target.value)} disabled={loading || saving} /></label>
        <label>{t("settings.videoGenerationEndpoint")}<input required type="url" value={draft.base_url} onChange={(event) => updateDraft("base_url", event.target.value)} disabled={loading || saving} /><small>{t("settings.videoGenerationEndpointHint")}</small></label>
        <div className="model-field">
          <label>{t("settings.videoGenerationModel")}<select className="settings-select" value={draft.model} onChange={(event) => updateDraft("model", event.target.value)} disabled={loading || saving}>
            {draft.model_ids.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}
          </select></label>
          <button type="button" className="model-remove" onClick={removeSelectedModelId} disabled={loading || saving || draft.model_ids.length <= 1} title={t("settings.removeModelFromList")} aria-label={t("settings.removeModel")}>{t("settings.removeModel")}</button>
        </div>
        <div className="model-add-field">
          <label>{t("settings.addModelManually")}<input maxLength={512} value={newModelId} onChange={(event) => setNewModelId(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addModelId(); } }} placeholder={t("settings.enterModelIdExample")} disabled={loading || saving} /></label>
          <button type="button" onClick={addModelId} disabled={loading || saving || draft.model_ids.length >= 100 || !newModelId.trim()}>{t("settings.add")}</button>
        </div>
        <small className="model-add-field-note">{t("settings.videoGenerationModelListHint")}</small>
        <label>{t("settings.videoGenerationApiKey")}
          <div className="api-key-control">
            <input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={keyConfigured ? t("settings.videoGenerationKeySaved") : t("settings.videoGenerationKeyRequired")} disabled={loading || saving} />
            <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={loading || saving || (!apiKey && !keyConfigured)}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button>
            <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} disabled={loading || saving || (!apiKey && !keyConfigured)}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
          </div>
          <div className="video-generation-key-actions"><small>{t("settings.videoGenerationApiKeyHint")}</small><button type="button" className="settings-inline-link" onClick={() => void openProviderConsole()} aria-label={t(draft.provider === "bytedance" ? "settings.imageGenerationByteDanceActivation" : "settings.applyApiKey")} disabled={loading || saving}>{t(draft.provider === "bytedance" ? "settings.imageGenerationByteDanceActivation" : "settings.applyApiKey")}<ExternalLink size={14} aria-hidden="true" /></button></div>
          {draft.provider === "bytedance" && <small>{t("settings.videoGenerationByteDanceBillingHint")}</small>}
        </label>
        <label>{t("settings.videoGenerationTransport")}<select className="settings-select" value={draft.transport_mode} onChange={(event) => updateDraft("transport_mode", event.target.value as TransportMode)} disabled={loading || saving}>
          <option value="system">{t("settings.imageGenerationTransportSystem")}</option>
          <option value="direct">{t("settings.imageGenerationTransportDirect")}</option>
          <option value="proxy">{t("settings.imageGenerationTransportProxy")}</option>
        </select><small>{t("settings.imageGenerationTransportHint")}</small></label>
        {draft.transport_mode === "proxy" && <label>{t("settings.imageGenerationProxyUrl")}<input required type="url" value={draft.proxy_url} onChange={(event) => updateDraft("proxy_url", event.target.value)} placeholder="http://127.0.0.1:7890" disabled={loading || saving} /></label>}
        {error && <div className="form-error" role="alert">{error}</div>}
        <footer className="settings-save-footer"><button type="submit" className="primary" disabled={loading || saving}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
      </form> : <div className="profile-form profile-empty">{error ? <div className="form-error" role="alert">{error}</div> : t("settings.noSupportedModels")}</div>}
    </div>
  </section>;
}
