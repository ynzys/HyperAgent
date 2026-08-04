import { FormEvent, useEffect, useState } from "react";
import { ArrowLeft, Eye, EyeOff, Gauge, Globe, Monitor, Moon, Palette, Settings2, ShieldCheck, Sun } from "lucide-react";
import { api, ModelCatalog, PermissionDecision, PermissionPolicy, Profile, Project, ProjectPermissionPreset, RequestProtocol, TransportMode, WorkspaceScope } from "./api";
import { ModelCapabilityEditor } from "./ModelCapabilityEditor";
import "./Settings.css";

const API_KEY_MASK_LENGTH_FALLBACK = 8;

function apiKeyMask(length?: number) {
  return "*".repeat(Math.max(length || API_KEY_MASK_LENGTH_FALLBACK, 1));
}

type SettingsProps = {
  profiles: Profile[];
  project?: Project | null;
  theme: ThemePreference;
  resolvedTheme: Exclude<ThemePreference, "system">;
  accent: AccentPreference;
  onClose: () => void;
  onThemeChange: (theme: ThemePreference) => void;
  onAccentChange: (accent: AccentPreference) => void;
  onSaved: () => Promise<void>;
};

export type ThemePreference = "dark" | "light" | "system";
export type AccentPreference = "mono" | "neutral" | "teal" | "green" | "rose" | "purple" | "coral" | "warm";

const PERMISSION_PRESETS: Array<{ id: ProjectPermissionPreset; title: string; detail: string }> = [
  { id: "controlled", title: "Controlled access", detail: "Ask before project changes and external access." },
  { id: "project_full", title: "Project full access", detail: "Allow reads and writes inside this project." },
  { id: "full_access", title: "Full access", detail: "Allow host files, shell, and network. High risk." },
];

export function Settings({ profiles, project = null, theme, resolvedTheme, accent, onClose, onThemeChange, onAccentChange, onSaved }: SettingsProps) {
  const [section, setSection] = useState<"models" | "context" | "web" | "permissions" | "appearance">("models");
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
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [newModelId, setNewModelId] = useState("");
  const [addingModel, setAddingModel] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [autoCompactThreshold, setAutoCompactThreshold] = useState("85");
  const [contextSettingsLoading, setContextSettingsLoading] = useState(false);
  const [contextSettingsSaving, setContextSettingsSaving] = useState(false);
  const [contextSettingsError, setContextSettingsError] = useState<string | null>(null);
  const [defaultWebUrl, setDefaultWebUrl] = useState("https://www.baidu.com");
  const [applicationSettingsLoading, setApplicationSettingsLoading] = useState(false);
  const [applicationSettingsSaving, setApplicationSettingsSaving] = useState(false);
  const [applicationSettingsError, setApplicationSettingsError] = useState<string | null>(null);
  const [defaultPermissionPreset, setDefaultPermissionPreset] = useState<ProjectPermissionPreset>("controlled");
  const [permissionPolicy, setPermissionPolicy] = useState<PermissionPolicy | null>(null);
  const [permissionPolicyLoading, setPermissionPolicyLoading] = useState(false);
  const [permissionPolicySaving, setPermissionPolicySaving] = useState(false);
  const [permissionPolicyError, setPermissionPolicyError] = useState<string | null>(null);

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
    setNewModelId("");
    setError(null);
    let disposed = false;
    if (selected) {
      setCatalogLoading(true);
      void api.profileModels(selected.id)
        .then((result) => { if (!disposed) setCatalog(result); })
        .catch(() => { if (!disposed) setCatalog(null); })
        .finally(() => { if (!disposed) setCatalogLoading(false); });
    } else {
      setCatalog(null);
      setCatalogLoading(false);
    }
    return () => { disposed = true; };
  }, [selectedId, selected?.api_key_configured, selected?.api_key_length, selected?.base_url, selected?.model, selected?.name, selected?.proxy_url, selected?.request_protocol, selected?.transport_mode]);

  useEffect(() => {
    if (section !== "context") return;
    let disposed = false;
    setContextSettingsLoading(true);
    void api.contextSettings()
      .then((settings) => {
        if (disposed) return;
        setAutoCompactThreshold(String(Math.round(settings.auto_compact_threshold * 100)));
        setContextSettingsError(null);
      })
      .catch((reason) => {
        if (!disposed) setContextSettingsError((reason as Error).message);
      })
      .finally(() => {
        if (!disposed) setContextSettingsLoading(false);
      });
    return () => { disposed = true; };
  }, [section]);

  useEffect(() => {
    if (section !== "web" && section !== "permissions") return;
    let disposed = false;
    setApplicationSettingsLoading(true);
    void api.applicationSettings()
      .then((settings) => {
        if (disposed) return;
        setDefaultWebUrl(settings.default_web_url);
        setDefaultPermissionPreset(settings.default_project_permission_preset || "controlled");
        setApplicationSettingsError(null);
      })
      .catch((reason) => { if (!disposed) setApplicationSettingsError((reason as Error).message); })
      .finally(() => { if (!disposed) setApplicationSettingsLoading(false); });
    return () => { disposed = true; };
  }, [section]);

  useEffect(() => {
    if (section !== "permissions" || !project) {
      setPermissionPolicy(null);
      setPermissionPolicyError(null);
      return;
    }
    let disposed = false;
    setPermissionPolicyLoading(true);
    void api.projectPermissionPolicy(project.id)
      .then((policy) => { if (!disposed) { setPermissionPolicy(policy); setPermissionPolicyError(null); } })
      .catch((reason) => { if (!disposed) setPermissionPolicyError((reason as Error).message); })
      .finally(() => { if (!disposed) setPermissionPolicyLoading(false); });
    return () => { disposed = true; };
  }, [project?.id, section]);

  function createProfile() {
    setSelectedId(null);
    setCatalog(null);
    setCatalogLoading(false);
    setName("OpenAI-compatible");
    setBaseUrl("");
    setModel("");
    setApiKey("");
    setApiKeyMasked(false);
    setApiKeyVisible(false);
    setRequestProtocol("chat_completions");
    setTransportMode("system");
    setProxyUrl("");
    setNewModelId("");
    setError(null);
  }

  function selectProfile(profileId: string) {
    if (profileId === selectedId) return;
    setCatalog(null);
    setCatalogLoading(true);
    setSelectedId(profileId);
  }

  function clearNewProfileDiscovery() {
    if (!selected) {
      setCatalog(null);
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
      setCatalog(result);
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
    setError(null);
    setSaving(true);
    try {
      const savedProxyUrl = transportMode === "proxy" ? proxyUrl.trim() : "";
      const replacementApiKey = apiKeyMasked ? undefined : apiKey || undefined;
      const discoveredModels = selected || !catalog?.models.length
        ? undefined
        : catalog.models.map((modelId) => ({
            model_id: modelId,
            context_window: catalog.capabilities.find((capability) => capability.model_id === modelId)?.context_window ?? null,
          }));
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
        ...(discoveredModels ? { discovered_models: discoveredModels } : {}),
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

  async function saveContextSettings(event: FormEvent) {
    event.preventDefault();
    const percentage = Number(autoCompactThreshold.trim());
    if (!Number.isFinite(percentage) || percentage <= 0 || percentage >= 100) {
      setContextSettingsError("Enter a threshold greater than 0% and less than 100%.");
      return;
    }

    setContextSettingsSaving(true);
    setContextSettingsError(null);
    try {
      const saved = await api.saveContextSettings({ auto_compact_threshold: percentage / 100 });
      setAutoCompactThreshold(String(Math.round(saved.auto_compact_threshold * 100)));
    } catch (reason) {
      setContextSettingsError((reason as Error).message);
    } finally {
      setContextSettingsSaving(false);
    }
  }

  async function saveApplicationSettings(event: FormEvent) {
    event.preventDefault();
    setApplicationSettingsSaving(true);
    setApplicationSettingsError(null);
    try {
      const saved = await api.saveApplicationSettings({ default_web_url: defaultWebUrl.trim() });
      setDefaultWebUrl(saved.default_web_url);
    } catch (reason) {
      setApplicationSettingsError((reason as Error).message);
    } finally {
      setApplicationSettingsSaving(false);
    }
  }

  async function saveDefaultPermissionSettings(event: FormEvent) {
    event.preventDefault();
    setApplicationSettingsSaving(true);
    setApplicationSettingsError(null);
    try {
      const saved = await api.saveApplicationSettings({
        default_web_url: defaultWebUrl.trim(),
        default_project_permission_preset: defaultPermissionPreset,
      });
      setDefaultPermissionPreset(saved.default_project_permission_preset || defaultPermissionPreset);
    } catch (reason) {
      setApplicationSettingsError((reason as Error).message);
    } finally {
      setApplicationSettingsSaving(false);
    }
  }

  async function savePermissionPolicy(event: FormEvent) {
    event.preventDefault();
    if (!project || !permissionPolicy) return;
    setPermissionPolicySaving(true);
    setPermissionPolicyError(null);
    try {
      setPermissionPolicy(await api.saveProjectPermissionPolicy(project.id, permissionPolicy));
    } catch (reason) {
      setPermissionPolicyError((reason as Error).message);
    } finally {
      setPermissionPolicySaving(false);
    }
  }

  function updatePermissionPolicy<K extends keyof PermissionPolicy>(key: K, value: PermissionPolicy[K]) {
    setPermissionPolicy((current) => current ? { ...current, [key]: value } : current);
  }

  const catalogModelIds = catalog?.models || [];
  const capabilityModelIds = [...new Set([model, ...catalogModelIds, ...(catalog?.capabilities || []).map((capability) => capability.model_id)].filter(Boolean))];
  function applyCapability(savedCapability: NonNullable<ModelCatalog["capabilities"]>[number]) {
    setCatalog((current) => {
      if (!current) return current;
      return {
        ...current,
        models: current.models.includes(savedCapability.model_id) ? current.models : [...current.models, savedCapability.model_id],
        capabilities: [...current.capabilities.filter((capability) => capability.model_id !== savedCapability.model_id), savedCapability],
      };
    });
  }
  async function addModelId() {
    const modelId = newModelId.trim();
    setError(null);
    if (!modelId) {
      setError("请先填写要添加的模型 ID。");
      return;
    }
    if (catalogModelIds.includes(modelId)) {
      setError("该模型 ID 已在列表中。");
      setNewModelId("");
      setModel(modelId);
      return;
    }
    if (selected) {
      try {
        const saved = await api.saveModelCapability(selected.id, { model_id: modelId, context_window: null });
        applyCapability(saved);
        await onSaved();
      } catch (reason) {
        setError((reason as Error).message);
        return;
      }
    } else {
      setCatalog((current) => {
        const base = current || { base_url: baseUrl.trim(), models: [], capabilities: [] };
        if (base.models.includes(modelId)) return base;
        return { ...base, models: [...base.models, modelId], capabilities: [...base.capabilities, { model_id: modelId, context_window: null, source: "manual" }] };
      });
    }
    setNewModelId("");
    setModel(modelId);
  }
  async function removeModelId(modelId: string) {
    if (!modelId) return;
    setError(null);
    const nextModel = catalogModelIds.find((id) => id !== modelId) || "";
    if (selected) {
      try {
        const updated = await api.deleteModelCapability(selected.id, modelId);
        setCatalog(updated);
        await onSaved();
      } catch (reason) {
        setError((reason as Error).message);
        return;
      }
    } else {
      setCatalog((current) => {
        if (!current) return current;
        return { ...current, models: current.models.filter((id) => id !== modelId), capabilities: current.capabilities.filter((capability) => capability.model_id !== modelId) };
      });
    }
    if (model === modelId) setModel(nextModel);
  }
  const modelControl = catalogModelIds.length
    ? <select value={model} onChange={(event) => setModel(event.target.value)}><option value="" disabled>Select a model</option>{!catalogModelIds.includes(model) && model && <option value={model}>{model}</option>}{catalogModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select>
    : <input value={model} onChange={(event) => setModel(event.target.value)} placeholder={selected ? "输入模型 ID" : "拉取或手动添加模型后再保存"} readOnly={!selected} />;

  return <main className="shell settings-shell" data-theme={resolvedTheme} data-accent={accent}>
    <aside className="settings-navigation">
      <button type="button" className="settings-back" onClick={onClose}><ArrowLeft size={16} /> Back to app</button>
        <span className="settings-navigation-label">SETTINGS</span>
        <nav className="settings-navigation-list" aria-label="Settings sections">
          <button type="button" className={section === "models" ? "selected" : ""} onClick={() => setSection("models")} aria-current={section === "models" ? "page" : undefined}><Settings2 size={16} /><span>Model configurations</span></button>
          <button type="button" className={section === "context" ? "selected" : ""} onClick={() => setSection("context")} aria-current={section === "context" ? "page" : undefined}><Gauge size={16} /><span>Context</span></button>
          <button type="button" className={section === "web" ? "selected" : ""} onClick={() => setSection("web")} aria-current={section === "web" ? "page" : undefined}><Globe size={16} /><span>Web browser</span></button>
          <button type="button" className={section === "permissions" ? "selected" : ""} onClick={() => setSection("permissions")} aria-current={section === "permissions" ? "page" : undefined}><ShieldCheck size={16} /><span>Permissions</span></button>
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
              ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => selectProfile(profile.id)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.api_key_configured ? "Key saved" : "Key needed"}{profile.is_default ? " / Default" : ""}</span></button>)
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
            <div className="model-field"><label>模型列表（选中项为默认）{modelControl}</label>{catalogModelIds.includes(model) && <button type="button" className="model-remove" onClick={() => void removeModelId(model)} title="从列表中删除此模型" aria-label="删除此模型">删除</button>}<button type="button" onClick={() => void refreshModels()} disabled={refreshing || (selected ? !selected.api_key_configured : (!baseUrl.trim() || !apiKey.trim()))}>{refreshing ? "拉取中…" : "刷新拉取"}</button></div>
            <div className="model-add-field"><label>手动添加模型<input value={newModelId} onChange={(event) => setNewModelId(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void addModelId(); } }} placeholder="输入模型 ID，例如 gpt-4o" /></label><button type="button" onClick={() => void addModelId()} disabled={!newModelId.trim()}>添加</button></div>
            {catalogModelIds.length > 0 && <div className="catalog-count">该配置已缓存 {catalogModelIds.length} 个模型</div>}
            {selected && !catalogLoading && <ModelCapabilityEditor profileId={selected.id} profileName={selected.name} defaultModelId={model} modelIds={capabilityModelIds} capabilities={catalog?.capabilities || []} onCapabilitySaved={applyCapability} onSaved={onSaved} />}
            {error && <div className="form-error" role="alert">{error}</div>}
            <p className="secret-note">The API key is written only to the local Runtime `.env` file and never saved in SQLite.</p>
            <footer className="settings-save-footer"><button className="primary" disabled={saving || (!selected && (!catalogModelIds.length || !model.trim()))}>{saving ? "Saving..." : "Save configuration"}</button></footer>
          </form>
        </div>
      </section> : section === "context" ? <section className="settings-page context-settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">RUNTIME</span><h1>Context</h1><p>Configure automatic compaction for every model with a known context window.</p></div></header>
        <form className="context-settings-form" onSubmit={saveContextSettings}>
          <label>Auto compact threshold (%)<input type="number" min="1" max="99" step="1" inputMode="numeric" value={autoCompactThreshold} onChange={(event) => setAutoCompactThreshold(event.target.value)} disabled={contextSettingsLoading} /><small>Default: 85%. Compaction is calculated from each model's own context window.</small></label>
          {contextSettingsError && <div className="form-error" role="alert">{contextSettingsError}</div>}
          <footer className="settings-save-footer"><button className="primary" disabled={contextSettingsLoading || contextSettingsSaving}>{contextSettingsSaving ? "Saving..." : "Save context settings"}</button></footer>
        </form>
      </section> : section === "web" ? <section className="settings-page context-settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">PREFERENCES</span><h1>Web browser</h1><p>Choose the address opened by each new Web tab.</p></div></header>
        <form className="context-settings-form" onSubmit={saveApplicationSettings}>
          <label>Default web address<input aria-label="Default web address" required type="url" value={defaultWebUrl} onChange={(event) => setDefaultWebUrl(event.target.value)} disabled={applicationSettingsLoading} placeholder="https://www.baidu.com" /><small>Default: https://www.baidu.com. Only HTTP and HTTPS addresses are supported.</small></label>
          {applicationSettingsError && <div className="form-error" role="alert">{applicationSettingsError}</div>}
          <footer className="settings-save-footer"><button className="primary" disabled={applicationSettingsLoading || applicationSettingsSaving}>{applicationSettingsSaving ? "Saving..." : "Save web settings"}</button></footer>
        </form>
      </section> : section === "permissions" ? <section className="settings-page permissions-page">
        <header className="settings-page-header"><div><span className="eyebrow">ACCESS CONTROL</span><h1>Permissions</h1><p>Control what each project may expose to Agent runs. Changes apply to new runs.</p></div></header>
        <section className="permission-section" aria-labelledby="permission-default-heading">
          <div className="permission-section-heading"><div><h2 id="permission-default-heading">Default for new projects</h2><p>Choose the starting policy when a folder is opened for the first time.</p></div></div>
          <div className="permission-presets" role="radiogroup" aria-label="Default project permission">
            {PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`permission-preset${defaultPermissionPreset === preset.id ? " selected" : ""}`} onClick={() => setDefaultPermissionPreset(preset.id)} role="radio" aria-checked={defaultPermissionPreset === preset.id}>
              <span className="permission-preset-title">{preset.title}</span><small>{preset.detail}</small>
            </button>)}
          </div>
          {applicationSettingsError && <div className="form-error" role="alert">{applicationSettingsError}</div>}
          <footer className="settings-save-footer"><button className="primary" type="button" onClick={(event) => void saveDefaultPermissionSettings(event)} disabled={applicationSettingsLoading || applicationSettingsSaving}>{applicationSettingsSaving ? "Saving..." : "Save default policy"}</button></footer>
        </section>
        <section className="permission-section" aria-labelledby="permission-project-heading">
          <div className="permission-section-heading"><div><h2 id="permission-project-heading">Current project</h2><p>{project ? <><strong>{project.display_name}</strong><span className="permission-project-path">{project.canonical_path}</span></> : "Open a project to configure its permissions."}</p></div></div>
          {permissionPolicyLoading && <p className="permission-status">Loading project policy...</p>}
          {!permissionPolicyLoading && project && permissionPolicy && <form className="permission-policy-form" onSubmit={savePermissionPolicy}>
            <div className="permission-policy-row"><label htmlFor="permission-scope">File access scope</label><select id="permission-scope" value={permissionPolicy.workspace_scope} onChange={(event) => updatePermissionPolicy("workspace_scope", event.target.value as WorkspaceScope)}><option value="project">Current project only</option><option value="host">All local files</option></select></div>
            <div className="permission-policy-row"><label htmlFor="permission-read">Read project files</label><select id="permission-read" value={permissionPolicy.workspace_read} onChange={(event) => updatePermissionPolicy("workspace_read", event.target.value as PermissionDecision)}><option value="allow">Allow</option><option value="approval">Ask for approval</option><option value="deny">Block</option></select></div>
            <div className="permission-policy-row"><label htmlFor="permission-write">Modify project files</label><select id="permission-write" value={permissionPolicy.workspace_write} onChange={(event) => updatePermissionPolicy("workspace_write", event.target.value as PermissionDecision)}><option value="allow">Allow</option><option value="approval">Ask for approval</option><option value="deny">Block</option></select></div>
            <div className="permission-policy-row"><label htmlFor="permission-shell">Shell commands</label><select id="permission-shell" value={permissionPolicy.shell_execute} onChange={(event) => updatePermissionPolicy("shell_execute", event.target.value as PermissionDecision)}><option value="allow">Allow</option><option value="approval">Ask for approval</option><option value="deny">Block</option></select></div>
            <div className="permission-policy-row"><label htmlFor="permission-network">Network requests</label><select id="permission-network" value={permissionPolicy.network_request} onChange={(event) => updatePermissionPolicy("network_request", event.target.value as PermissionDecision)}><option value="allow">Allow</option><option value="approval">Ask for approval</option><option value="deny">Block</option></select></div>
            <div className="permission-policy-row"><label htmlFor="permission-mcp">MCP tools</label><select id="permission-mcp" value={permissionPolicy.mcp_invoke} onChange={(event) => updatePermissionPolicy("mcp_invoke", event.target.value as PermissionDecision)}><option value="allow">Allow</option><option value="approval">Ask for approval</option><option value="deny">Block</option></select></div>
            <p className="permission-warning">Full local access includes files outside the project. Shell access may execute commands with your Windows account.</p>
            {permissionPolicyError && <div className="form-error" role="alert">{permissionPolicyError}</div>}
            <footer className="settings-save-footer"><button className="primary" disabled={permissionPolicySaving}>{permissionPolicySaving ? "Saving..." : "Save project policy"}</button></footer>
          </form>}
          {!permissionPolicyLoading && !project && <p className="permission-status">Project permissions become available after opening a project.</p>}
        </section>
      </section> : <section className="settings-page appearance-page">
        <header className="settings-page-header"><div><span className="eyebrow">PREFERENCES</span><h1>Appearance</h1><p>Choose how HyperAgent appears on this device.</p></div></header>
        <section className="appearance-section" aria-labelledby="theme-heading"><h2 id="theme-heading">Theme</h2><div className="appearance-options" role="radiogroup" aria-label="Theme preference">
          <button type="button" className={theme === "system" ? "selected" : ""} onClick={() => onThemeChange("system")} role="radio" aria-checked={theme === "system"}><Monitor size={18} /><span>Follow system<small>Currently {resolvedTheme}</small></span></button>
          <button type="button" className={theme === "dark" ? "selected" : ""} onClick={() => onThemeChange("dark")} role="radio" aria-checked={theme === "dark"}><Moon size={18} /><span>Dark<small>Use the dark workspace</small></span></button>
          <button type="button" className={theme === "light" ? "selected" : ""} onClick={() => onThemeChange("light")} role="radio" aria-checked={theme === "light"}><Sun size={18} /><span>Light<small>Use the light workspace</small></span></button>
        </div></section>
        <section className="appearance-section accent-section" aria-labelledby="accent-heading">
          <h2 id="accent-heading">Accent color</h2>
          <div className="accent-swatches" role="radiogroup" aria-label="Accent color">
            <button type="button" className={`accent-swatch${accent === "mono" ? " selected" : ""}`} onClick={() => onAccentChange("mono")} role="radio" aria-checked={accent === "mono"}>
              <span className="accent-dot" style={{ background: "#9ca3af" }} />
              <span className="accent-swatch-label">Mono<small>Grayscale · Default</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "neutral" ? " selected" : ""}`} onClick={() => onAccentChange("neutral")} role="radio" aria-checked={accent === "neutral"}>
              <span className="accent-dot" style={{ background: "#5b8de8" }} />
              <span className="accent-swatch-label">Neutral<small>Blue</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "teal" ? " selected" : ""}`} onClick={() => onAccentChange("teal")} role="radio" aria-checked={accent === "teal"}>
              <span className="accent-dot" style={{ background: "#2dd4bf" }} />
              <span className="accent-swatch-label">Teal<small>Cyan</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "green" ? " selected" : ""}`} onClick={() => onAccentChange("green")} role="radio" aria-checked={accent === "green"}>
              <span className="accent-dot" style={{ background: "#b6e85b" }} />
              <span className="accent-swatch-label">Green<small>Original</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "rose" ? " selected" : ""}`} onClick={() => onAccentChange("rose")} role="radio" aria-checked={accent === "rose"}>
              <span className="accent-dot" style={{ background: "#fb7185" }} />
              <span className="accent-swatch-label">Rose<small>Pink</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "purple" ? " selected" : ""}`} onClick={() => onAccentChange("purple")} role="radio" aria-checked={accent === "purple"}>
              <span className="accent-dot" style={{ background: "#a78bfa" }} />
              <span className="accent-swatch-label">Purple<small>Violet</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "coral" ? " selected" : ""}`} onClick={() => onAccentChange("coral")} role="radio" aria-checked={accent === "coral"}>
              <span className="accent-dot" style={{ background: "#f97316" }} />
              <span className="accent-swatch-label">Coral<small>Orange</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "warm" ? " selected" : ""}`} onClick={() => onAccentChange("warm")} role="radio" aria-checked={accent === "warm"}>
              <span className="accent-dot" style={{ background: "#f59e0b" }} />
              <span className="accent-swatch-label">Warm<small>Amber</small></span>
            </button>
          </div>
        </section>
      </section>}
    </section>
  </main>;
}
