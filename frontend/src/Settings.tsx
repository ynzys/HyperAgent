import { FormEvent, useEffect, useState } from "react";
import { api, Profile, RequestProtocol, TransportMode } from "./api";
import "./Settings.css";

const API_KEY_MASK = "********";

type SettingsProps = {
  profiles: Profile[];
  onClose: () => void;
  onSaved: () => Promise<void>;
};

export function Settings({ profiles, onClose, onSaved }: SettingsProps) {
  const [selectedId, setSelectedId] = useState<string | null>(
    profiles.find((profile) => profile.is_default)?.id || profiles[0]?.id || null,
  );
  const selected = profiles.find((profile) => profile.id === selectedId);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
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
    setApiKey(hasSavedApiKey ? API_KEY_MASK : "");
    setApiKeyMasked(hasSavedApiKey);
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
    setRequestProtocol("chat_completions");
    setTransportMode("system");
    setProxyUrl("");
    setError(null);
  }

  async function refreshModels(profileId: string, syncParentCatalog = true) {
    setRefreshing(true);
    setError(null);
    try {
      const result = await api.refreshProfileModels(profileId);
      setCatalog(result.models);
      if (!model && result.models[0]) setModel(result.models[0]);
      if (syncParentCatalog) await onSaved();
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
      let saved = await api.saveProfile({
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
      setApiKey(saved.api_key_configured ? API_KEY_MASK : "");
      setApiKeyMasked(Boolean(saved.api_key_configured));
      if (saved.api_key_configured && saved.base_url) {
        const models = await refreshModels(saved.id, false);
        if (!saved.model && models[0]) {
          saved = await api.saveProfile({
            id: saved.id,
            name: saved.name,
            model: models[0],
            base_url: saved.base_url,
            api_key_env: saved.api_key_env,
            temperature: saved.temperature,
            request_protocol: requestProtocol,
            transport_mode: transportMode,
            proxy_url: savedProxyUrl,
            is_default: saved.is_default,
          });
          setModel(saved.model);
        }
      }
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
    }
  }

  function restoreApiKeyMask() {
    if (!apiKey && selected?.api_key_configured) {
      setApiKey(API_KEY_MASK);
      setApiKeyMasked(true);
    }
  }

  const modelControl = catalog.length
    ? <select value={model} onChange={(event) => setModel(event.target.value)}><option value="" disabled>Select a model</option>{!catalog.includes(model) && model && <option value={model}>{model}</option>}{catalog.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select>
    : <input value={model} onChange={(event) => setModel(event.target.value)} placeholder="Save the connection, then refresh models" />;

  return (
    <div className="modal-backdrop">
      <section className="settings profile-settings" aria-label="Model settings">
        <header>
          <div><span className="eyebrow">RUNTIME</span><h2>Model configurations</h2></div>
          <button onClick={onClose}>Close</button>
        </header>
        <div className="profile-layout">
          <aside className="profile-list">
            <div className="profile-list-head">
              <span>CONNECTIONS</span>
              <button type="button" onClick={createProfile} title="Add model configuration">+</button>
            </div>
            {profiles.length
              ? profiles.map((profile) => (
                  <button
                    type="button"
                    key={profile.id}
                    className={`profile-item ${selectedId === profile.id ? "selected" : ""}`}
                    onClick={() => setSelectedId(profile.id)}
                  >
                    <span className="profile-item-name">{profile.name}</span>
                    <span className="profile-item-meta">
                      {profile.api_key_configured ? "Key saved" : "Key needed"}
                      {profile.is_default ? " / Default" : ""}
                    </span>
                  </button>
                ))
              : <div className="profile-empty">Add an OpenAI-compatible endpoint.</div>}
          </aside>
          <form className="profile-form" onSubmit={save}>
            <div className="form-heading">
              <div>
                <span className="eyebrow">OPENAI COMPATIBLE</span>
                <h3>{selected ? "Edit connection" : "New connection"}</h3>
              </div>
              {selected && (
                <div className="profile-actions">
                  <button type="button" onClick={() => void setDefault(selected)} disabled={selected.is_default}>Set default</button>
                  <button type="button" className="danger-text" onClick={() => void removeProfile(selected)}>Remove</button>
                </div>
              )}
            </div>
            <label>Connection name<input required value={name} onChange={(event) => setName(event.target.value)} placeholder="DeepSeek" /></label>
            <label>API URL<input required type="url" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="https://api.example.com/v1" /></label>
            <label>API key<input type={apiKeyMasked ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={selected?.api_key_configured ? "Enter a replacement to change it." : "Paste API key"} /></label>
            <label>Request protocol<select value={requestProtocol} onChange={(event) => setRequestProtocol(event.target.value as RequestProtocol)}><option value="chat_completions">Chat Completions</option><option value="responses">Responses</option></select></label>
            <label>Connection route<select value={transportMode} onChange={(event) => setTransportMode(event.target.value as TransportMode)}><option value="system">System proxy</option><option value="direct">Direct connection</option><option value="proxy">Custom proxy</option></select></label>
            {transportMode === "proxy" && <label>Proxy URL<input required type="url" value={proxyUrl} onChange={(event) => setProxyUrl(event.target.value)} placeholder="http://127.0.0.1:7890" /></label>}
            <div className="model-field">
              <label>Model{modelControl}</label>
              <button type="button" onClick={() => selected && void refreshModels(selected.id)} disabled={!selected || refreshing || !selected.api_key_configured}>{refreshing ? "Loading..." : "Refresh models"}</button>
            </div>
            {catalog.length > 0 && <div className="catalog-count">{catalog.length} models cached for this API URL</div>}
            {error && <div className="form-error" role="alert">{error}</div>}
            <p className="secret-note">The API key is written only to the local Runtime `.env` file. It is never saved in SQLite or returned to this page.</p>
            <footer>
              <button type="button" onClick={onClose}>Close</button>
              <button className="primary" disabled={saving}>{saving ? "Saving..." : "Save configuration"}</button>
            </footer>
          </form>
        </div>
      </section>
    </div>
  );
}
