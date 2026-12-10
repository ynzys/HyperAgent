import { FormEvent, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff, ExternalLink } from "lucide-react";
import { api, type PodcastGenerationSettings, type PodcastGenerationSettingsInput, type TransportMode } from "./api";
import { writeClipboardText } from "./clipboard";
import { useI18n } from "./i18n";

const VOLCENGINE_SIGNUP_URL = "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey";
const TOS_BUCKETS_URL = "https://console.volcengine.com/tos/bucket";
const ARK_TOS_AUTHORIZATION_URL = "https://console.volcengine.com/ark/region:cn-beijing/docs/project-configuration#4eb1b277";

function apiKeyMask(length?: number) { return "*".repeat(Math.max(length || 8, 1)); }

export function PodcastGenerationSettings() {
  const { t } = useI18n();
  const [profiles, setProfiles] = useState<PodcastGenerationSettings[]>([]);
  const [profile, setProfile] = useState<PodcastGenerationSettings | null>(null);
  const [draft, setDraft] = useState<PodcastGenerationSettingsInput | null>(null);
  const [newModelId, setNewModelId] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [keyConfigured, setKeyConfigured] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function applyProfile(value: PodcastGenerationSettings) {
    setProfile(value);
    setDraft({
      id: value.id,
      provider: value.provider,
      name: value.name,
      base_url: value.base_url,
      model: value.model,
      model_ids: value.model_ids,
      transport_mode: value.transport_mode,
      proxy_url: value.proxy_url,
      tos_bucket: value.tos_bucket || "",
      tos_prefix: value.tos_prefix || (value.provider === "bytedance" ? "hyperagent/podcasts/" : ""),
      is_active: value.is_active,
    });
    setNewModelId("");
    setApiKey(value.api_key_configured ? apiKeyMask(value.api_key_length) : "");
    setApiKeyMasked(value.api_key_configured);
    setApiKeyVisible(false);
    setApiKeyCopied(false);
    setKeyConfigured(value.api_key_configured);
  }

  function loadProfile() {
    setLoading(true);
    void api.podcastGenerationSettings().then((items) => {
      setProfiles(items);
      const found = items.find((item) => item.is_active) || items[0];
      if (found) applyProfile(found);
      else { setProfile(null); setDraft(null); }
      setError(null);
    }).catch((reason) => setError((reason as Error).message)).finally(() => setLoading(false));
  }

  useEffect(() => { loadProfile(); }, []);

  function updateDraft<K extends keyof PodcastGenerationSettingsInput>(key: K, value: PodcastGenerationSettingsInput[K]) {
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
      const value = apiKey && !apiKeyMasked ? apiKey : (await api.podcastGenerationApiKey(draft.id)).api_key;
      await writeClipboardText(value);
      setApiKeyCopied(true);
      window.setTimeout(() => setApiKeyCopied(false), 2000);
    } catch (reason) { setError((reason as Error).message); }
  }

  async function toggleApiKeyVisible() {
    if (apiKeyVisible) { setApiKeyVisible(false); return; }
    if ((apiKeyMasked || !apiKey) && keyConfigured && draft) {
      try { setApiKey((await api.podcastGenerationApiKey(draft.id)).api_key); setApiKeyMasked(false); }
      catch (reason) { setError((reason as Error).message); return; }
    }
    setApiKeyVisible(true);
  }

  async function openExternalPage(url: string) {
    try { await api.openExternalUrl(url); }
    catch (reason) { setError((reason as Error).message); }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await api.savePodcastGenerationSettings({
        ...draft,
        api_key: apiKeyMasked ? undefined : apiKey.trim() || undefined,
      });
      setProfiles((current) => current.map((item) => item.id === saved.id ? saved : item));
      applyProfile(saved);
    } catch (reason) { setError((reason as Error).message); }
    finally { setSaving(false); }
  }

  async function activate() {
    if (!draft || (draft.provider === "bytedance" && !keyConfigured)) return;
    setSaving(true);
    setError(null);
    try {
      const activated = await api.activatePodcastGenerationProfile(draft.id);
      setProfiles((current) => current.map((item) => ({ ...item, is_active: item.id === activated.id })));
      applyProfile(activated);
    }
    catch (reason) { setError((reason as Error).message); }
    finally { setSaving(false); }
  }

  return <section className="settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.podcastGeneration")}</h1><p>{t("settings.podcastGenerationDescription")}</p></div></header>
    <div className="profile-layout">
      <aside className="profile-list">
        <div className="profile-list-head"><span>{t("settings.podcastGenerationProfiles")}</span></div>
        {profiles.map((item) => <button key={item.id} type="button" className={`profile-item ${draft?.id === item.id ? "selected" : ""}`} onClick={() => applyProfile(item)}>
          <span className="profile-item-name">{item.name}</span>
          <span className="profile-item-meta">{item.model} / {item.provider === "qwen3_tts" ? t("settings.podcastGenerationKeyOptional") : item.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{item.is_active ? ` / ${t("settings.defaultProfile")}` : ""}</span>
        </button>)}
      </aside>
      {draft ? <form className="profile-form" onSubmit={(event) => void save(event)}>
        <div className="form-heading">
          <div><span className="eyebrow">{(draft.provider === "qwen3_tts" ? t("settings.podcastGenerationQwen") : t("settings.podcastGenerationVolcengine")).toUpperCase()}</span><h2>{t("settings.podcastGenerationProfile")}</h2></div>
          <div className="profile-actions">{profiles.length > 1 && <button type="button" onClick={() => void activate()} disabled={saving || loading || draft.is_active || (draft.provider === "bytedance" && !keyConfigured)}>{t("settings.setAsDefault")}</button>}</div>
        </div>
        <label>{t("settings.podcastGenerationProvider")}<input value={draft.provider === "qwen3_tts" ? t("settings.podcastGenerationQwen") : t("settings.podcastGenerationVolcengine")} readOnly /></label>
        <label>{t("settings.podcastGenerationName")}<input required maxLength={120} value={draft.name} onChange={(event) => updateDraft("name", event.target.value)} disabled={loading || saving} /></label>
        <label>{t("settings.podcastGenerationEndpoint")}<input required type="url" value={draft.base_url} onChange={(event) => updateDraft("base_url", event.target.value)} disabled={loading || saving} /><small>{draft.provider === "qwen3_tts" ? t("settings.podcastGenerationQwenEndpointHint") : t("settings.podcastGenerationVolcengineEndpointHint")}</small></label>
        <div className="model-field">
          <label>{t("settings.podcastGenerationModel")}<select className="settings-select" value={draft.model} onChange={(event) => updateDraft("model", event.target.value)} disabled={loading || saving}>
            {draft.model_ids.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}
          </select></label>
          <button type="button" className="model-remove" onClick={removeSelectedModelId} disabled={loading || saving || draft.model_ids.length <= 1} title={t("settings.removeModelFromList")} aria-label={t("settings.removeModel")}>{t("settings.removeModel")}</button>
        </div>
        <div className="model-add-field">
          <label>{t("settings.addModelManually")}<input maxLength={512} value={newModelId} onChange={(event) => setNewModelId(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addModelId(); } }} placeholder={t("settings.podcastGenerationVolcengineModelIdExample")} disabled={loading || saving} /></label>
          <button type="button" onClick={addModelId} disabled={loading || saving || draft.model_ids.length >= 100 || !newModelId.trim()}>{t("settings.add")}</button>
        </div>
        <small className="model-add-field-note">{draft.provider === "qwen3_tts" ? t("settings.podcastGenerationQwenModelListHint") : t("settings.podcastGenerationVolcengineModelListHint")}</small>
        <label>{t("settings.podcastGenerationApiKey")}
          <div className="api-key-control">
            <input aria-label={t("settings.podcastGenerationApiKey")} type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={keyConfigured ? t("settings.podcastGenerationKeySaved") : draft.provider === "qwen3_tts" ? t("settings.podcastGenerationQwenKeyOptional") : t("settings.podcastGenerationVolcengineKeyRequired")} disabled={loading || saving} />
            <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={loading || saving || (!apiKey && !keyConfigured)}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button>
            <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} disabled={loading || saving || (!apiKey && !keyConfigured)}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
          </div>
          <div className="video-generation-key-actions"><small>{draft.provider === "qwen3_tts" ? t("settings.podcastGenerationQwenKeyHint") : t("settings.podcastGenerationApiKeyHint")}</small>{draft.provider === "bytedance" && <button type="button" className="settings-inline-link" onClick={() => void openExternalPage(VOLCENGINE_SIGNUP_URL)} aria-label={t("settings.applyApiKey")} disabled={loading || saving}>{t("settings.applyApiKey")}<ExternalLink size={14} aria-hidden="true" /></button>}</div>
        </label>
        {draft.provider === "bytedance" && <>
        <label>{t("settings.podcastGenerationTosBucket")}<input maxLength={63} value={draft.tos_bucket} onChange={(event) => updateDraft("tos_bucket", event.target.value)} placeholder={t("settings.podcastGenerationTosBucketPlaceholder")} disabled={loading || saving} />
          <small>{t("settings.podcastGenerationTosHint")}</small>
          <div className="video-generation-key-actions">
            <button type="button" className="settings-inline-link" onClick={() => void openExternalPage(TOS_BUCKETS_URL)} disabled={loading || saving}>{t("settings.podcastGenerationCreateTosBucket")}<ExternalLink size={14} aria-hidden="true" /></button>
            <button type="button" className="settings-inline-link" onClick={() => void openExternalPage(ARK_TOS_AUTHORIZATION_URL)} disabled={loading || saving}>{t("settings.podcastGenerationTosAuthorizationGuide")}<ExternalLink size={14} aria-hidden="true" /></button>
          </div>
        </label>
        <label>{t("settings.podcastGenerationTosPrefix")}<input maxLength={512} value={draft.tos_prefix} onChange={(event) => updateDraft("tos_prefix", event.target.value)} placeholder="hyperagent/podcasts/" disabled={loading || saving} /><small>{t("settings.podcastGenerationTosPrefixHint")}</small></label>
        </>}
        <label>{t("settings.podcastGenerationTransport")}<select className="settings-select" value={draft.transport_mode} onChange={(event) => updateDraft("transport_mode", event.target.value as TransportMode)} disabled={loading || saving}>
          <option value="system">{t("settings.imageGenerationTransportSystem")}</option>
          <option value="direct">{t("settings.imageGenerationTransportDirect")}</option>
          <option value="proxy">{t("settings.imageGenerationTransportProxy")}</option>
        </select><small>{t("settings.imageGenerationTransportHint")}</small></label>
        {draft.transport_mode === "proxy" && <label>{t("settings.imageGenerationProxyUrl")}<input required type="url" value={draft.proxy_url} onChange={(event) => updateDraft("proxy_url", event.target.value)} placeholder="http://127.0.0.1:7890" disabled={loading || saving} /></label>}
        {error && <div className="form-error" role="alert">{error}</div>}
        <footer className="settings-save-footer"><button type="submit" className="primary" disabled={loading || saving}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
      </form> : <div className="profile-form profile-empty">{loading ? t("common.loading") : error ? <div className="form-error" role="alert">{error}</div> : t("settings.noSupportedModels")}</div>}
    </div>
  </section>;
}
