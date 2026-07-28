import { FormEvent, useEffect, useState } from "react";
import { ArrowLeft, Eye, EyeOff, Monitor, Moon, Palette, Settings2, Sun } from "lucide-react";
import { api, Profile, RequestProtocol, TransportMode } from "./api";
import "./Settings.css";

const API_KEY_MASK_LENGTH_FALLBACK = 8;

function apiKeyMask(length?: number) {
  return "*".repeat(Math.max(length || API_KEY_MASK_LENGTH_FALLBACK, 1));
}

type SettingsProps = {
  profiles: Profile[];
  theme: ThemePreference;
  resolvedTheme: Exclude<ThemePreference, "system">;
  onClose: () => void;
  onThemeChange: (theme: ThemePreference) => void;
  onSaved: () => Promise<void>;
};

export type ThemePreference = "dark" | "light" | "system";

export function Settings({ profiles, theme, resolvedTheme, onClose, onThemeChange, onSaved }: SettingsProps) {
  const [section, setSection] = useState<"models" | "appearance">("models");
  const [selectedId, setSelectedId] = useState<string | null>(
    profiles.find((profile) => profile.is_default)?.id || profiles[0]?.id || null,
  );
  const selected = profiles.find((profile) => profile.id === selectedId);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [requestProtocol, setRequestProtocol] = useState<RequestProtocol>("chat_completions");
  const [transportMode, setTransportMode] = useState<TransportMode>("system");
  const [proxyUrl, setProxyUrl] = useState("");
  const [catalog, setCatalog] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setName(selected?.name || "OpenAI-compatible");
    setBaseUrl(selected?.base_url || "");
    setModel(selected?.model || "");
    const hasSavedApiKey = Boolean(selected?.api_key_configured);
    setApiKey(hasSavedApiKey ? apiKeyMask(selected?.api_key_length) : "");
    setApiKeyMasked(hasSavedApiKey);
    setApiKeyVisible(false);
    setRequestProtocol(selected?.request_protocol || "chat_completions");
    setTransportMode(selected?.transport_mode || "system");
    setProxyUrl(selected?.proxy_url || "");
    setError(null);
    if (selected) void api.profileModels(selected.id).then((result) => setCatalog(result.models)).catch(() => setCatalog([]));
    else setCatalog([]);
  }, [selectedId, selected?.api_key_configured]);

  function createProfile() {
    setSelectedId(null);
    setCatalog([]);
    setName("OpenAI-compatible");
    setBaseUrl("");
    setModel("");
    setApiKey("");
    setApiKeyMasked(false);
    setApiKeyVisible(false);
    setRequestProtocol("chat_completions");
    setTransportMode("system");
    setProxyUrl("");
    setError(null);
  }

  function clearNewProfileDiscovery() {
    if (!selected) {
      setCatalog([]);
      setModel("");
    }
  }

  async function refreshModels() {
    setRefreshing(true);
    setError(null);
    try {
      const result = selected
        ? await api.refreshProfileModels(selected.id)
        : await api.previewProfileModels({
            name: name.trim() || "OpenAI-compatible",
            model: model.trim(),
            base_url: baseUrl.trim(),
            api_key: apiKey || undefined,
            temperature: 0.2,
            request_protocol: requestProtocol,
            transport_mode: transportMode,
            proxy_url: transportMode === "proxy" ? proxyUrl.trim() : "",
          });
      setCatalog(result.models);
      if (!model && result.models[0]) setModel(result.models[0]);
      if (selected) await onSaved();
      return result.models;
    } catch (reason) {
      setError((reason as Error).message);
      return [];
    } finally {
      setRefreshing(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const savedProxyUrl = transportMode === "proxy" ? proxyUrl.trim() : "";
      const replacementApiKey = apiKeyMasked ? undefined : apiKey || undefined;
      const saved = await api.saveProfile({
        id: selected?.id,
        name: name.trim() || "OpenAI-compatible",
        model: model.trim(),
        base_url: baseUrl.trim(),
        api_key: replacementApiKey,
        temperature: 0.2,
        request_protocol: requestProtocol,
        transport_mode: transportMode,
        proxy_url: savedProxyUrl,
        is_default: selected?.is_default || profiles.length === 0,
      });
      setSelectedId(saved.id);
      setApiKey(saved.api_key_configured ? apiKeyMask(saved.api_key_length) : "");
      setApiKeyMasked(Boolean(saved.api_key_configured));
      setApiKeyVisible(false);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function setDefault(profile: Profile) {
    try {
      await api.setDefaultProfile(profile.id);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function removeProfile(profile: Profile) {
    try {
      await api.deleteProfile(profile.id);
      const remaining = profiles.filter((item) => item.id !== profile.id);
      setSelectedId(remaining[0]?.id || null);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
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
    if (!apiKey && selected?.api_key_configured) {
      setApiKey(apiKeyMask(selected.api_key_length));
      setApiKeyMasked(true);
    }
  }

  async function toggleApiKeyVisible() {
    if (apiKeyVisible) {
      setApiKeyVisible(false);
      return;
    }
    if (apiKeyMasked && selected) {
      setError(null);
      try {
        const result = await api.profileApiKey(selected.id);
        setApiKey(result.api_key);
      } catch (reason) {
        setError((reason as Error).message);
        return;
      }
    }
    setApiKeyVisible(true);
  }

  const modelControl = catalog.length
    ? <select value={model} onChange={(event) => setModel(event.target.value)}><option value="" disabled>Select a model</option>{!catalog.includes(model) && model && <option value={model}>{model}</option>}{catalog.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select>
    : <input value={model} onChange={(event) => setModel(event.target.value)} placeholder={selected ? "Enter a model ID" : "Refresh models before saving"} readOnly={!selected} />;

  return <main className="shell settings-shell" data-theme={resolvedTheme}>
    <aside className="settings-navigation">
      <button type="button" className="settings-back" onClick={onClose}><ArrowLeft size={16} /> Back to app</button>
      <span className="settings-navigation-label">SETTINGS</span>
      <nav className="settings-navigation-list" aria-label="Settings sections">
        <button type="button" className={section === "models" ? "selected" : ""} onClick={() => setSection("models")} aria-current={section === "models" ? "page" : undefined}><Settings2 size={16} /><span>Model configurations</span></button>
        <button type="button" className={section === "appearance" ? "selected" : ""} onClick={() => setSection("appearance")} aria-current={section === "appearance" ? "page" : undefined}><Palette size={16} /><span>Appearance</span></button>
      </nav>
      <span className="settings-navigation-foot">LOCAL PREFERENCES</span>
    </aside>
    <section className="settings-content" aria-label="Settings">
      {section === "models" ? <section className="settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">RUNTIME</span><h1>Model configurations</h1><p>Manage local API profiles and their default model.</p></div></header>
        <div className="profile-layout">
          <aside className="profile-list">
            <div className="profile-list-head"><span>CONNECTIONS</span><button type="button" onClick={createProfile} title="Add model configuration" aria-label="Add model configuration">+</button></div>
            {profiles.length
              ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => setSelectedId(profile.id)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.api_key_configured ? "Key saved" : "Key needed"}{profile.is_default ? " / Default" : ""}</span></button>)
              : <div className="profile-empty">Add an OpenAI-compatible endpoint.</div>}
          </aside>
          <form className="profile-form" onSubmit={save}>
            <div className="form-heading"><div><span className="eyebrow">OPENAI COMPATIBLE</span><h2>{selected ? "Edit connection" : "New connection"}</h2></div>{selected && <div className="profile-actions"><button type="button" onClick={() => void setDefault(selected)} disabled={selected.is_default}>Set default</button><button type="button" className="danger-text" onClick={() => void removeProfile(selected)}>Remove</button></div>}</div>
            <label>Connection name<input required value={name} onChange={(event) => setName(event.target.value)} placeholder="DeepSeek" /></label>
            <label>API URL<input required type="url" value={baseUrl} onChange={(event) => { setBaseUrl(event.target.value); clearNewProfileDiscovery(); }} placeholder="https://api.example.com/v1" /></label>
            <label>API key<div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); clearNewProfileDiscovery(); }} placeholder={selected?.api_key_configured ? "Enter a replacement to change it." : "Paste API key"} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? "Hide API key" : "Show API key"} aria-label={apiKeyVisible ? "Hide API key" : "Show API key"}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
            <label>Request protocol<select value={requestProtocol} onChange={(event) => setRequestProtocol(event.target.value as RequestProtocol)}><option value="chat_completions">Chat Completions</option><option value="responses">Responses</option></select></label>
            <label>Connection route<select value={transportMode} onChange={(event) => { setTransportMode(event.target.value as TransportMode); clearNewProfileDiscovery(); }}><option value="system">System proxy</option><option value="direct">Direct connection</option><option value="proxy">Custom proxy</option></select></label>
            {transportMode === "proxy" && <label>Proxy URL<input required type="url" value={proxyUrl} onChange={(event) => { setProxyUrl(event.target.value); clearNewProfileDiscovery(); }} placeholder="http://127.0.0.1:7890" /></label>}
            <div className="model-field"><label>Model list (selected is default){modelControl}</label><button type="button" onClick={() => void refreshModels()} disabled={refreshing || (selected ? !selected.api_key_configured : (!baseUrl.trim() || !apiKey.trim()))}>{refreshing ? "Loading..." : "Refresh models"}</button></div>
            {catalog.length > 0 && <div className="catalog-count">{catalog.length} models cached for this API URL</div>}
            {error && <div className="form-error" role="alert">{error}</div>}
            <p className="secret-note">The API key is written only to the local Runtime `.env` file and never saved in SQLite.</p>
            <footer><button type="button" onClick={onClose}>Back to app</button><button className="primary" disabled={saving || (!selected && (!catalog.length || !model.trim()))}>{saving ? "Saving..." : "Save configuration"}</button></footer>
          </form>
        </div>
      </section> : <section className="settings-page appearance-page">
        <header className="settings-page-header"><div><span className="eyebrow">PREFERENCES</span><h1>Appearance</h1><p>Choose how HyperAgent appears on this device.</p></div></header>
        <section className="appearance-section" aria-labelledby="theme-heading"><h2 id="theme-heading">Theme</h2><div className="appearance-options" role="radiogroup" aria-label="Theme preference">
          <button type="button" className={theme === "system" ? "selected" : ""} onClick={() => onThemeChange("system")} role="radio" aria-checked={theme === "system"}><Monitor size={18} /><span>Follow system<small>Currently {resolvedTheme}</small></span></button>
          <button type="button" className={theme === "dark" ? "selected" : ""} onClick={() => onThemeChange("dark")} role="radio" aria-checked={theme === "dark"}><Moon size={18} /><span>Dark<small>Use the dark workspace</small></span></button>
          <button type="button" className={theme === "light" ? "selected" : ""} onClick={() => onThemeChange("light")} role="radio" aria-checked={theme === "light"}><Sun size={18} /><span>Light<small>Use the light workspace</small></span></button>
        </div></section>
      </section>}
    </section>
  </main>;
}
