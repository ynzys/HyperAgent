import { FormEvent, useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, Copy, Eye, EyeOff, Gauge, Globe, Grid2X2Plus, Monitor, Moon, Palette, Settings2, ShieldCheck, Sun, Zap } from "lucide-react";
import { api, ModelCatalog, ModelProvider, PermissionPolicy, Profile, Project, ProjectPermissionPreset, RequestProtocol, TransportMode } from "./api";
import type { AccentPreference, ThemePreference } from "./appearance-types";
import { ModelCapabilityEditor } from "./ModelCapabilityEditor";
import { PERMISSION_PRESETS, presetForPolicy } from "./permissionPresets";
import { SkillSettings } from "./SkillSettings";
import { McpSettings } from "./McpSettings";
import "./Settings.css";

const API_KEY_MASK_LENGTH_FALLBACK = 8;
const DEFAULT_PROVIDER: ModelProvider = "openai_compatible";
const PROVIDER_OPTIONS: Array<{ value: ModelProvider; label: string; eyebrow: string; description: string; defaultName: string; apiKeyPlaceholder: string; modelPlaceholder: string; defaultBaseUrl: string; endpointPlaceholder: string; endpointHelp: string }> = [
  {
    value: "openai_compatible",
    label: "OpenAI-compatible",
    eyebrow: "OPENAI COMPATIBLE",
    description: "Use OpenAI, OpenRouter, LiteLLM, local gateways, or any /v1-compatible endpoint.",
    defaultName: "OpenAI-compatible",
    apiKeyPlaceholder: "Paste API key",
    modelPlaceholder: "Fetch or add a model before saving",
    defaultBaseUrl: "",
    endpointPlaceholder: "https://api.example.com/v1",
    endpointHelp: "Required for OpenAI-compatible profiles. Use the provider's /v1-compatible API URL.",
  },
  {
    value: "anthropic",
    label: "Anthropic",
    eyebrow: "ANTHROPIC",
    description: "Use Anthropic's native Claude message format through Deep Agents/LangChain. Leave API URL empty for the official Anthropic endpoint.",
    defaultName: "Anthropic",
    apiKeyPlaceholder: "Paste Anthropic API key",
    modelPlaceholder: "Enter a Claude model ID, e.g. claude-sonnet-4-5",
    defaultBaseUrl: "https://api.anthropic.com",
    endpointPlaceholder: "https://api.anthropic.com",
    endpointHelp: "Official Anthropic endpoint by default. Replace this only for an Anthropic-native gateway.",
  },
  {
    value: "google_genai",
    label: "Gemini",
    eyebrow: "GEMINI",
    description: "Use Google's official Gemini endpoint through Deep Agents/LangChain by default. Set API URL only for a Gemini-native gateway.",
    defaultName: "Gemini",
    apiKeyPlaceholder: "Paste Gemini API key",
    modelPlaceholder: "Enter a Gemini model ID, e.g. gemini-2.5-pro",
    defaultBaseUrl: "https://generativelanguage.googleapis.com",
    endpointPlaceholder: "https://generativelanguage.googleapis.com",
    endpointHelp: "Official Google Gemini endpoint by default. Replace this only for a Gemini-native gateway.",
  },
];

function providerOption(provider: ModelProvider) {
  return PROVIDER_OPTIONS.find((option) => option.value === provider) || PROVIDER_OPTIONS[0];
}

function isOpenAICompatible(provider: ModelProvider) {
  return provider === "openai_compatible";
}

function defaultBaseUrl(provider: ModelProvider) {
  return providerOption(provider).defaultBaseUrl;
}

function apiKeyMask(length?: number) {
  return "*".repeat(Math.max(length || API_KEY_MASK_LENGTH_FALLBACK, 1));
}

function modelDiscoveryError(reason: unknown) {
  const message = reason instanceof Error ? reason.message : String(reason);
  if (message === "Failed to fetch") {
    return "Cannot reach the local HyperAgent Runtime. Wait for it to finish starting, then try again.";
  }
  return message;
}

function catalogWithProfileDefault(profile: Profile | undefined, catalog: ModelCatalog | null | undefined): ModelCatalog | null {
  if (!profile) return catalog || null;
  const modelId = profile.model.trim();
  if (!modelId) return catalog || null;
  const base = catalog || { base_url: profile.base_url, models: [], capabilities: [] };
  return {
    ...base,
    models: base.models.includes(modelId) ? base.models : [modelId, ...base.models],
  };
}

type SettingsProps = {
  profiles: Profile[];
  catalogs?: Record<string, ModelCatalog>;
  project?: Project | null;
  theme: ThemePreference;
  resolvedTheme: Exclude<ThemePreference, "system">;
  accent: AccentPreference;
  onClose: () => void;
  onThemeChange: (theme: ThemePreference) => void;
  onAccentChange: (accent: AccentPreference) => void;
  onSaved: () => Promise<void>;
  onPermissionSaved: () => void;
};

export function Settings({ profiles, catalogs = {}, project = null, theme, resolvedTheme, accent, onClose, onThemeChange, onAccentChange, onSaved, onPermissionSaved }: SettingsProps) {
  const [section, setSection] = useState<"models" | "context" | "web" | "permissions" | "skills" | "mcp" | "appearance">("models");
  const [selectedId, setSelectedId] = useState<string | null>(
    profiles.find((profile) => profile.is_default)?.id || profiles[0]?.id || null,
  );
  const selected = profiles.find((profile) => profile.id === selectedId);
  const [provider, setProvider] = useState<ModelProvider>(DEFAULT_PROVIDER);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [requestProtocol, setRequestProtocol] = useState<RequestProtocol>("chat_completions");
  const [transportMode, setTransportMode] = useState<TransportMode>("system");
  const [proxyUrl, setProxyUrl] = useState("");
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [catalogFromCurrentForm, setCatalogFromCurrentForm] = useState(false);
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
  const draftProfileRef = useRef(false);
  const formEditedRef = useRef(false);

  function markFormEdited() {
    formEditedRef.current = true;
  }

  useEffect(() => {
    const profileId = selected?.id || null;
    if (!profileId && draftProfileRef.current) return;
    if (formEditedRef.current) return;
    draftProfileRef.current = false;
    const nextProvider = selected?.provider || DEFAULT_PROVIDER;
    setProvider(nextProvider);
    setName(selected?.name || providerOption(nextProvider).defaultName);
    setBaseUrl(selected ? (selected.base_url || defaultBaseUrl(nextProvider)) : defaultBaseUrl(nextProvider));
    setModel(selected?.model || "");
    const hasSavedApiKey = Boolean(selected?.api_key_configured);
    setApiKey(hasSavedApiKey ? apiKeyMask(selected?.api_key_length) : "");
    setApiKeyMasked(hasSavedApiKey);
    setApiKeyVisible(false);
    setRequestProtocol(selected?.request_protocol || "chat_completions");
    setTransportMode(selected?.transport_mode || "system");
    setProxyUrl(selected?.proxy_url || "");
    setNewModelId("");
    setCatalogFromCurrentForm(false);
    setError(null);
    let disposed = false;
    if (selected) {
      const initialCatalog = catalogWithProfileDefault(selected, catalogs[selected.id]);
      setCatalog(initialCatalog);
      setCatalogLoading(true);
      const selectedProfile = selected;
      void api.profileModels(selected.id)
        .then((result) => { if (!disposed) setCatalog(catalogWithProfileDefault(selectedProfile, result)); })
        .catch(() => { if (!disposed && !initialCatalog) setCatalog(null); })
        .finally(() => { if (!disposed) setCatalogLoading(false); });
    } else {
      setCatalog(null);
      setCatalogLoading(false);
    }
    formEditedRef.current = false;
    return () => { disposed = true; };
  }, [selected?.id, selected?.provider, selected?.name, selected?.base_url, selected?.model, selected?.api_key_configured, selected?.api_key_length, selected?.request_protocol, selected?.transport_mode, selected?.proxy_url, selected ? catalogs[selected.id] : null]);

  useEffect(() => {
    if (selectedId || draftProfileRef.current || !profiles.length) return;
    const nextSelectedId = profiles.find((profile) => profile.is_default)?.id || profiles[0]?.id || null;
    if (nextSelectedId) setSelectedId(nextSelectedId);
  }, [profiles, selectedId]);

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
    draftProfileRef.current = true;
    formEditedRef.current = false;
    setProvider(DEFAULT_PROVIDER);
    setCatalog(null);
    setCatalogFromCurrentForm(false);
    setCatalogLoading(false);
    setName(providerOption(DEFAULT_PROVIDER).defaultName);
    setBaseUrl(defaultBaseUrl(DEFAULT_PROVIDER));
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

  function changeProvider(nextProvider: ModelProvider) {
    markFormEdited();
    setProvider(nextProvider);
    setCatalog(null);
    setCatalogFromCurrentForm(false);
    setCatalogLoading(false);
    setBaseUrl(defaultBaseUrl(nextProvider));
    setModel("");
    setRequestProtocol(isOpenAICompatible(nextProvider) ? "chat_completions" : "provider_native");
    setTransportMode("system");
    setProxyUrl("");
    const currentDefaultNames = new Set(PROVIDER_OPTIONS.map((option) => option.defaultName));
    if (!name.trim() || currentDefaultNames.has(name.trim())) {
      setName(providerOption(nextProvider).defaultName);
    }
    setError(null);
  }

  function selectProfile(profileId: string) {
    if (profileId === selectedId) return;
    draftProfileRef.current = false;
    formEditedRef.current = false;
    setCatalog(null);
    setCatalogLoading(true);
    setSelectedId(profileId);
  }

  function invalidateModelDiscovery() {
    setCatalogFromCurrentForm(false);
    if (!selected) {
      setCatalog(null);
      setModel("");
    }
  }

  async function refreshModels() {
    setRefreshing(true);
    setError(null);
    try {
      const result = await api.previewProfileModels({
        id: selected?.id,
        name: name.trim() || providerOption(provider).defaultName,
        provider,
        model: model.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKeyMasked ? undefined : apiKey || undefined,
        temperature: 0.2,
        request_protocol: isOpenAICompatible(provider) ? requestProtocol : "provider_native",
        transport_mode: transportMode,
        proxy_url: transportMode === "proxy" ? proxyUrl.trim() : "",
      });
      setCatalog(result);
      setCatalogFromCurrentForm(true);
      if (result.models[0] && (!model || !result.models.includes(model))) setModel(result.models[0]);
      return result.models;
    } catch (reason) {
      setError(modelDiscoveryError(reason));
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
      const discoveredModels = !catalogFromCurrentForm || !catalog?.models.length
        ? undefined
        : catalog.models.map((modelId) => ({
            model_id: modelId,
            context_window: catalog.capabilities.find((capability) => capability.model_id === modelId)?.context_window ?? null,
          }));
      const saved = await api.saveProfile({
        id: selected?.id,
        name: name.trim() || providerOption(provider).defaultName,
        provider,
        model: model.trim(),
        base_url: baseUrl.trim(),
        api_key: replacementApiKey,
        temperature: 0.2,
        request_protocol: isOpenAICompatible(provider) ? requestProtocol : "provider_native",
        transport_mode: transportMode,
        proxy_url: savedProxyUrl,
        is_default: selected?.is_default || profiles.length === 0,
        ...(discoveredModels ? { discovered_models: discoveredModels } : {}),
      });
      draftProfileRef.current = false;
      formEditedRef.current = false;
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
      draftProfileRef.current = false;
      formEditedRef.current = false;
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

  async function copyApiKey() {
    if (!apiKey) return;
    try {
      let keyToCopy = apiKey;
      if (apiKeyMasked && selected) {
        try {
          const result = await api.profileApiKey(selected.id);
          keyToCopy = result.api_key;
        } catch {
          // Silently ignore fetch errors, fall back to current value
        }
      }
      await navigator.clipboard.writeText(keyToCopy);
      setApiKeyCopied(true);
      setTimeout(() => setApiKeyCopied(false), 2000);
    } catch {
      // Silently ignore clipboard errors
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
        default_project_permission_preset: defaultPermissionPreset,
      });
      setDefaultPermissionPreset(saved.default_project_permission_preset || defaultPermissionPreset);
    } catch (reason) {
      setApplicationSettingsError((reason as Error).message);
    } finally {
      setApplicationSettingsSaving(false);
    }
  }

  async function saveProjectPermissionPreset(preset: ProjectPermissionPreset) {
    if (!project) return;
    setPermissionPolicySaving(true);
    setPermissionPolicyError(null);
    try {
      setPermissionPolicy(await api.saveProjectPermissionPreset(project.id, preset));
      onPermissionSaved();
    } catch (reason) {
      setPermissionPolicyError((reason as Error).message);
    } finally {
      setPermissionPolicySaving(false);
    }
  }

  const catalogModelIds = catalog?.models || [];
  const providerConfig = providerOption(provider);
  const openAICompatible = isOpenAICompatible(provider);
  const canRefreshModels = Boolean(baseUrl.trim()) && (apiKeyMasked ? Boolean(selected?.api_key_configured) : Boolean(apiKey.trim()));
  const capabilityModelIds = [...new Set([...catalogModelIds, ...(catalog?.capabilities || []).map((capability) => capability.model_id)].filter(Boolean))];
  const currentProjectPermissionPreset = permissionPolicy ? presetForPolicy(permissionPolicy) : null;
  function applyCapability(savedCapability: NonNullable<ModelCatalog["capabilities"]>[number]) {
    setCatalog((current) => {
      const base = current || {
        base_url: baseUrl.trim(),
        models: [selected?.model, model].map((modelId) => modelId?.trim()).filter(Boolean) as string[],
        capabilities: [],
      };
      return {
        ...base,
        models: base.models.includes(savedCapability.model_id) ? base.models : [...base.models, savedCapability.model_id],
        capabilities: [...base.capabilities.filter((capability) => capability.model_id !== savedCapability.model_id), savedCapability],
      };
    });
  }
  async function addModelId() {
    const modelId = newModelId.trim();
    setError(null);
    if (!modelId) {
      setError("Enter the model ID to add.");
      return;
    }
    if (catalogModelIds.includes(modelId)) {
      setError("This model ID is already in the list.");
      setNewModelId("");
      setModel(modelId);
      return;
    }
    if (selected) {
      try {
        const saved = await api.saveModelCapability(selected.id, { model_id: modelId, context_window: null, vision_input: false });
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
        return { ...base, models: [...base.models, modelId], capabilities: [...base.capabilities, { model_id: modelId, context_window: null, vision_input: false, source: "manual" }] };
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
  const useModelSelect = Boolean(selected) || catalogModelIds.length > 0;
  const modelControl = useModelSelect
    ? <select value={model} onChange={(event) => { markFormEdited(); setModel(event.target.value); }} disabled={selected ? catalogLoading && !catalogModelIds.length : false}><option value="" disabled>{catalogLoading && !catalogModelIds.length ? "Loading models..." : "Select a model"}</option>{catalogModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select>
    : <input value={model} onChange={(event) => { markFormEdited(); setModel(event.target.value); }} placeholder={selected ? "Enter a model ID" : providerConfig.modelPlaceholder} readOnly={!selected && openAICompatible} />;
  const canSaveConfiguration = Boolean(model.trim()) && (selected || !openAICompatible || catalogModelIds.length > 0);

  return <main className="shell settings-shell" data-theme={resolvedTheme} data-accent={accent}>
    <aside className="settings-navigation">
      <button type="button" className="settings-back" onClick={onClose}><ArrowLeft size={16} /> Back to app</button>
        <span className="settings-navigation-label">SETTINGS</span>
        <nav className="settings-navigation-list" aria-label="Settings sections">
          <button type="button" className={section === "models" ? "selected" : ""} onClick={() => setSection("models")} aria-current={section === "models" ? "page" : undefined}><Settings2 size={16} /><span>Model configurations</span></button>
          <button type="button" className={section === "context" ? "selected" : ""} onClick={() => setSection("context")} aria-current={section === "context" ? "page" : undefined}><Gauge size={16} /><span>Context</span></button>
          <button type="button" className={section === "web" ? "selected" : ""} onClick={() => setSection("web")} aria-current={section === "web" ? "page" : undefined}><Globe size={16} /><span>Web browser</span></button>
          <button type="button" className={section === "permissions" ? "selected" : ""} onClick={() => setSection("permissions")} aria-current={section === "permissions" ? "page" : undefined}><ShieldCheck size={16} /><span>Permissions</span></button>
          <button type="button" className={section === "skills" ? "selected" : ""} onClick={() => setSection("skills")} aria-current={section === "skills" ? "page" : undefined}><Zap size={16} /><span>Skills</span></button>
          <button type="button" className={section === "mcp" ? "selected" : ""} onClick={() => setSection("mcp")} aria-current={section === "mcp" ? "page" : undefined}><Grid2X2Plus size={16} /><span>MCP servers</span></button>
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
              ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => selectProfile(profile.id)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{providerOption(profile.provider).label} / {profile.api_key_configured ? "Key saved" : "Key needed"}{profile.is_default ? " / Default" : ""}</span></button>)
              : <div className="profile-empty">Add a model provider.</div>}
          </aside>
          <form className="profile-form" onSubmit={save}>
            <div className="form-heading"><div><span className="eyebrow">{providerConfig.eyebrow}</span><h2>{selected ? "Edit connection" : "New connection"}</h2></div>{selected && <div className="profile-actions"><button type="button" onClick={() => void setDefault(selected)} disabled={selected.is_default}>Set default</button><button type="button" className="danger-text" onClick={() => void removeProfile(selected)}>Remove</button></div>}</div>
            <label>Provider protocol<select aria-label="Provider protocol" value={provider} onChange={(event) => changeProvider(event.target.value as ModelProvider)}>{PROVIDER_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select><small>{providerConfig.description}</small></label>
            <label>Connection name<input required value={name} onChange={(event) => { markFormEdited(); setName(event.target.value); }} placeholder="DeepSeek" /></label>
            <label>API URL<input aria-label="API URL" required={openAICompatible} type="url" value={baseUrl} onChange={(event) => { markFormEdited(); setBaseUrl(event.target.value); invalidateModelDiscovery(); }} placeholder={providerConfig.endpointPlaceholder} /><small>{providerConfig.endpointHelp}</small></label>
            <label>API key<div className="api-key-control"><input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { markFormEdited(); setApiKey(event.target.value); setApiKeyMasked(false); invalidateModelDiscovery(); }} placeholder={selected?.api_key_configured ? "Enter a replacement to change it." : providerConfig.apiKeyPlaceholder} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title="Copy API key" aria-label="Copy API key" disabled={!apiKey}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? "Hide API key" : "Show API key"} aria-label={apiKeyVisible ? "Hide API key" : "Show API key"}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>
            {openAICompatible && <label>Request protocol<select value={requestProtocol} onChange={(event) => { markFormEdited(); setRequestProtocol(event.target.value as RequestProtocol); }}><option value="chat_completions">Chat Completions</option><option value="responses">Responses</option></select></label>}
            <label>Connection route<select value={transportMode} onChange={(event) => { markFormEdited(); setTransportMode(event.target.value as TransportMode); invalidateModelDiscovery(); }}><option value="system">System proxy</option><option value="direct">Direct connection</option><option value="proxy">Custom proxy</option></select></label>
            {transportMode === "proxy" && <label>Proxy URL<input required type="url" value={proxyUrl} onChange={(event) => { markFormEdited(); setProxyUrl(event.target.value); invalidateModelDiscovery(); }} placeholder="http://127.0.0.1:7890" /></label>}
            <div className="model-field"><label>Model list (selected model is the default){modelControl}</label>{catalogModelIds.includes(model) && <button type="button" className="model-remove" onClick={() => void removeModelId(model)} title="Remove this model from the list" aria-label="Remove this model">Remove</button>}<button type="button" onClick={() => void refreshModels()} disabled={refreshing || !canRefreshModels}>{refreshing ? "Loading..." : "Refresh"}</button></div>
            <div className="model-add-field"><label>Add model manually<input value={newModelId} onChange={(event) => setNewModelId(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void addModelId(); } }} placeholder="Enter model ID, e.g. gpt-4o" /></label><button type="button" onClick={() => void addModelId()} disabled={!newModelId.trim()}>Add</button></div>
            {catalogModelIds.length > 0 && <div className="catalog-count">This configuration has {catalogModelIds.length} cached models</div>}
            {selected && (!catalogLoading || catalogModelIds.length > 0) && <ModelCapabilityEditor profileId={selected.id} profileName={selected.name} defaultModelId={model} modelIds={capabilityModelIds} capabilities={catalog?.capabilities || []} onCapabilitySaved={applyCapability} onSaved={onSaved} />}
            {error && <div className="form-error" role="alert">{error}</div>}
            <p className="secret-note">The API key is written only to the local Runtime `.env` file and never saved in SQLite.</p>
            <footer className="settings-save-footer"><button className="primary" disabled={saving || !canSaveConfiguration}>{saving ? "Saving..." : "Save configuration"}</button></footer>
          </form>
        </div>
      </section> : section === "skills" ? <SkillSettings project={project} /> : section === "mcp" ? <McpSettings project={project} /> : section === "context" ? <section className="settings-page context-settings-page">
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
        <header className="settings-page-header"><div><span className="eyebrow">ACCESS CONTROL</span><h1>Permissions</h1><p>Choose one product-level access mode for each directory. The app maps the level to DeepAgents allow, interrupt, and deny rules.</p></div></header>
        <section className="permission-section" aria-labelledby="permission-default-heading">
          <div className="permission-section-heading"><div><h2 id="permission-default-heading">Default for future directories</h2><p>Used only when a folder is registered for the first time. It does not change existing directories.</p></div></div>
          <div className="permission-presets" role="radiogroup" aria-label="Default project permission">
            {PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`permission-preset${defaultPermissionPreset === preset.id ? " selected" : ""}`} onClick={() => setDefaultPermissionPreset(preset.id)} role="radio" aria-checked={defaultPermissionPreset === preset.id}>
              <span className="permission-preset-title">{preset.title}</span><small>{preset.detail}</small>
            </button>)}
          </div>
          {applicationSettingsError && <div className="form-error" role="alert">{applicationSettingsError}</div>}
          <footer className="settings-save-footer"><button className="primary" type="button" onClick={(event) => void saveDefaultPermissionSettings(event)} disabled={applicationSettingsLoading || applicationSettingsSaving}>{applicationSettingsSaving ? "Saving..." : "Save default policy"}</button></footer>
        </section>
        <section className="permission-section" aria-labelledby="permission-project-heading">
          <div className="permission-section-heading"><div><h2 id="permission-project-heading">Current directory policy</h2><p>{project ? <><strong>{project.display_name}</strong><span className="permission-project-path">{project.canonical_path}</span><small className="permission-project-note">Shared by every chat in this directory. The composer menu updates this same policy.</small></> : "Open a project to configure its permissions."}</p></div></div>
          {permissionPolicyLoading && <p className="permission-status">Loading project policy...</p>}
          {!permissionPolicyLoading && project && permissionPolicy && <div className="permission-policy-form">
            <div className="permission-presets" role="radiogroup" aria-label="Current directory permission">
              {PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`permission-preset${currentProjectPermissionPreset === preset.id ? " selected" : ""}`} onClick={() => void saveProjectPermissionPreset(preset.id)} role="radio" aria-checked={currentProjectPermissionPreset === preset.id} disabled={permissionPolicySaving}>
                <span className="permission-preset-title">{preset.title}</span><small>{preset.detail}</small>
              </button>)}
            </div>
            {!currentProjectPermissionPreset && <p className="permission-status">This directory uses a custom policy. Choose a level above to replace it.</p>}
            <p className="permission-warning">Project file tools stay rooted at this directory. Only Full access enables commands and subagent tasks; they run as your Windows user and can reach outside the project.</p>
            {permissionPolicyError && <div className="form-error" role="alert">{permissionPolicyError}</div>}
          </div>}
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
