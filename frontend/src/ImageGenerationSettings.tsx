import { FormEvent, useEffect, useState } from "react";
import { Check, Copy, Eye, EyeOff } from "lucide-react";
import { api, ImageGenerationSettings as ImageGenerationSettingsData, ImageGenerationSettingsInput, TransportMode } from "./api";
import { writeClipboardText } from "./clipboard";
import { useI18n } from "./i18n";

const DEFAULT_SETTINGS: ImageGenerationSettingsInput = {
  id: "image-google",
  provider: "google",
  name: "Google Gemini Image",
  base_url: "https://generativelanguage.googleapis.com",
  model: "gemini-3-pro-image-preview",
  transport_mode: "system",
  proxy_url: "",
  is_active: false,
};

function apiKeyMask(length?: number) {
  return "*".repeat(Math.max(length || 8, 1));
}

export function ImageGenerationSettings() {
  const { t } = useI18n();
  const [draft, setDraft] = useState<ImageGenerationSettingsInput>({ ...DEFAULT_SETTINGS });
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [keyConfigured, setKeyConfigured] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let disposed = false;
    void api.imageGenerationSettings().then((profile) => {
      if (disposed) return;
      setDraft({
        id: profile.id,
        provider: profile.provider,
        name: profile.name,
        base_url: profile.base_url,
        model: profile.model,
        transport_mode: profile.transport_mode,
        proxy_url: profile.proxy_url,
        is_active: profile.is_active,
      });
      setApiKey(profile.api_key_configured ? apiKeyMask(profile.api_key_length) : "");
      setApiKeyMasked(profile.api_key_configured);
      setApiKeyVisible(false);
      setApiKeyCopied(false);
      setKeyConfigured(profile.api_key_configured);
      setError(null);
    }).catch((reason) => {
      if (!disposed) setError((reason as Error).message);
    }).finally(() => {
      if (!disposed) setLoading(false);
    });
    return () => { disposed = true; };
  }, []);

  function updateDraft<K extends keyof ImageGenerationSettingsInput>(key: K, value: ImageGenerationSettingsInput[K]) {
    setDraft((current) => ({ ...current, [key]: value }));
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
      setApiKey(apiKeyMask());
      setApiKeyMasked(true);
    }
  }

  async function copyApiKey() {
    if (!apiKey && !keyConfigured) return;
    setError(null);
    try {
      const value = apiKey && !apiKeyMasked
        ? apiKey
        : (await api.imageGenerationApiKey()).api_key;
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
    if ((apiKeyMasked || !apiKey) && keyConfigured) {
      try {
        setApiKey((await api.imageGenerationApiKey()).api_key);
        setApiKeyMasked(false);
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
    try {
      const saved: ImageGenerationSettingsData = await api.saveImageGenerationSettings({
        ...draft,
        api_key: apiKeyMasked ? undefined : apiKey.trim() || undefined,
      });
      setDraft({
        id: saved.id,
        provider: saved.provider,
        name: saved.name,
        base_url: saved.base_url,
        model: saved.model,
        transport_mode: saved.transport_mode,
        proxy_url: saved.proxy_url,
        is_active: saved.is_active,
      });
      setApiKey(saved.api_key_configured ? apiKeyMask(saved.api_key_length) : "");
      setApiKeyMasked(saved.api_key_configured);
      setApiKeyVisible(false);
      setApiKeyCopied(false);
      setKeyConfigured(saved.api_key_configured);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return <section className="settings-page">
    <header className="settings-page-header">
      <div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.imageGeneration")}</h1><p>{t("settings.imageGenerationDescription")}</p></div>
    </header>
    <form className="profile-form image-generation-form" onSubmit={(event) => void save(event)}>
      <div className="form-heading">
        <div><span className="eyebrow">GOOGLE GEMINI</span><h2>{t("settings.imageGenerationProfile")}</h2></div>
        <button
          type="button"
          className={`settings-toggle${draft.is_active ? " enabled" : ""}`}
          role="switch"
          aria-checked={draft.is_active}
          aria-label={t("settings.imageGenerationEnabled")}
          disabled={saving || loading}
          onClick={() => updateDraft("is_active", !draft.is_active)}
        ><span /></button>
      </div>
      <label>{t("settings.imageGenerationName")}<input required maxLength={120} value={draft.name} onChange={(event) => updateDraft("name", event.target.value)} disabled={loading || saving} /></label>
      <label>{t("settings.imageGenerationEndpoint")}<input required type="url" value={draft.base_url} onChange={(event) => updateDraft("base_url", event.target.value)} disabled={loading || saving} /><small>{t("settings.imageGenerationEndpointHint")}</small></label>
      <label>{t("settings.imageGenerationModel")}<input required value={draft.model} onChange={(event) => updateDraft("model", event.target.value)} disabled={loading || saving} /><small>{t("settings.imageGenerationModelHint")}</small></label>
      <label>
        {t("settings.imageGenerationApiKey")}
        <div className="api-key-control">
          <input
            type={apiKeyVisible ? "text" : "password"}
            autoComplete="new-password"
            value={apiKey}
            onFocus={beginApiKeyEdit}
            onBlur={restoreApiKeyMask}
            onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }}
            placeholder={keyConfigured ? t("settings.imageGenerationKeySaved") : t("settings.imageGenerationKeyRequired")}
            disabled={loading || saving}
          />
          <button
            type="button"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => void copyApiKey()}
            title={t("settings.copyApiKey")}
            aria-label={t("settings.copyApiKey")}
            disabled={loading || saving || (!apiKey && !keyConfigured)}
          >{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button>
          <button
            type="button"
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => void toggleApiKeyVisible()}
            title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}
            aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}
            disabled={loading || saving || (!apiKey && !keyConfigured)}
          >{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
        </div>
        <small>{t("settings.imageGenerationApiKeyHint")}</small>
      </label>
      <label>{t("settings.imageGenerationTransport")}<select className="settings-select" value={draft.transport_mode} onChange={(event) => updateDraft("transport_mode", event.target.value as TransportMode)} disabled={loading || saving}>
        <option value="system">{t("settings.imageGenerationTransportSystem")}</option>
        <option value="direct">{t("settings.imageGenerationTransportDirect")}</option>
        <option value="proxy">{t("settings.imageGenerationTransportProxy")}</option>
      </select><small>{t("settings.imageGenerationTransportHint")}</small></label>
      {draft.transport_mode === "proxy" && <label>{t("settings.imageGenerationProxyUrl")}<input required type="url" value={draft.proxy_url} onChange={(event) => updateDraft("proxy_url", event.target.value)} placeholder="http://127.0.0.1:7890" disabled={loading || saving} /></label>}
      {error && <div className="form-error" role="alert">{error}</div>}
      <footer className="settings-save-footer"><button type="submit" className="primary" disabled={loading || saving}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
    </form>
  </section>;
}
