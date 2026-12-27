import { FormEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Package, Bot, Check, ChevronDown, ChevronRight, Clock, Copy, CornerDownLeft, ExternalLink, Eye, EyeOff, FileCode2, Gauge, Globe, Grid2X2Plus, Info, KeyRound, ListCollapse, LockKeyhole, LogOut, MessageSquare, Mic, Monitor, Moon, Palette, PanelRightOpen, Plus, Rows3, ScanText, Settings2, ShieldCheck, Sun, TicketCheck, Trash2, Undo2, Zap, Download, Video, UserRound, WalletCards, Image, Music2 } from "lucide-react";
import { ADMIN_ACTION_FEEDBACK_EVENT, api, DEFAULT_MODEL_PARAMETER_CONFIG, type AdminActionFeedbackKind, type ModelConfigurationTemplateRecord, ModelCatalog, ModelParameterConfig, ModelProvider, PermissionPolicy, Profile, Project, ProjectPermissionPreset, ProtocolProbeOutcome, RequestProtocol, TransportMode, WebSearchProvider, WebAccount, WebPublicationSettings, PublisherServiceStatus } from "./api";
import type { AccentPreference, ChatDensity, ImagePreviewMode, ThemePreference } from "./appearance-types";
import type { WebCapabilityDefaults } from "./web-defaults";
import { ModelCapabilityEditor } from "./ModelCapabilityEditor";
import { PERMISSION_PRESETS, presetForPolicy } from "./permissionPresets";
import { SkillSettings } from "./SkillSettings";
import { McpSettings } from "./McpSettings";
import { AgentSettings } from "./AgentSettings";
import { ComponentSettings } from "./ComponentSettings";
import { ToolSettings } from "./ToolSettings";
import { UpdateSettings } from "./UpdateSettings";
import type { UpdateReadyController } from "./useUpdateReadyReload";
import { WebVersionSettings } from "./WebVersionSettings";
import { ScheduleSettings } from "./ScheduleSettings";
import { ImSettings } from "./ImSettings";
import { AudioTranscriptionSettings } from "./AudioTranscriptionSettings";
import { VideoUnderstandingSettings } from "./VideoUnderstandingSettings";
import { OcrSettings } from "./OcrSettings";
import { ImageGenerationSettings } from "./ImageGenerationSettings";
import { VideoGenerationSettings as VideoGenerationAdminSettings } from "./VideoGenerationSettings";
import { PodcastGenerationSettings } from "./PodcastGenerationSettings";
import { CodeVideoSettings } from "./CodeVideoSettings";
import { WebAuthGate } from "./WebAuthGate";
import { WebAccountManagement } from "./WebAccountManagement";
import { WebInvitationManagement } from "./WebInvitationManagement";
import { WebBillingSettings } from "./WebBillingSettings";
import { ReasoningLevelEditor } from "./ReasoningLevelEditor";
import { ModelConfigurationTemplateManager } from "./ModelConfigurationTemplateManager";
import { isValidReasoningLevels, loadReasoningTemplates, ReasoningTemplateManager, type ReasoningTemplate } from "./ReasoningTemplateManager";
import { toModelConfigurationTemplate, toModelConfigurationTemplateRecord, type ModelConfigurationTemplate } from "./model-templates";
import { IS_WEB_MODE } from "./product";
import { writeClipboardText } from "./clipboard";
import { localeLabels, type LocalePreference, type MessageKey, SUPPORTED_LOCALES, useI18n } from "./i18n";
import { DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN, DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH } from "./run-completion-speech";
import type { UpdateCheckInfo } from "./useStartupUpdateCheck";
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

function withDefaultPublicParameters(provider: ModelProvider, config: ModelParameterConfig): ModelParameterConfig {
  if (provider === "google_genai") {
    const sharedParameters = config.shared_parameters || {};
    if (Object.hasOwn(sharedParameters, "include_thoughts")) return config;
    return { ...config, shared_parameters: { ...sharedParameters, include_thoughts: true } };
  }
  if (provider === "anthropic") {
    const sharedParameters = config.anthropic_shared_parameters || {};
    if (Object.hasOwn(sharedParameters, "thinking")) return config;
    return {
      ...config,
      anthropic_shared_parameters: {
        ...sharedParameters,
        thinking: { type: "adaptive", display: "summarized" },
      },
    };
  }
  return config;
}

function defaultBaseUrl(provider: ModelProvider) {
  return providerOption(provider).defaultBaseUrl;
}

function apiKeyMask(length?: number) {
  return "*".repeat(Math.max(length || API_KEY_MASK_LENGTH_FALLBACK, 1));
}

function modelDiscoveryError(reason: unknown, translate: (key: MessageKey) => string) {
  const message = reason instanceof Error ? reason.message : String(reason);
  if (message === translate("settings.failedToFetch")) {
    return translate("settings.runtimeUnavailable");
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

export type SettingsSection = "models" | "context" | "web" | "im" | "audio" | "video" | "ocr" | "imageGeneration" | "videoGeneration" | "podcastGeneration" | "codeVideo" | "environment" | "permissions" | "skills" | "agents" | "tools" | "components" | "mcp" | "schedules" | "appearance" | "updates" | "account" | "accessKeys" | "password" | "users" | "invitations" | "configManagement" | "billing" | "myBilling";

type SettingsProps = {
  profiles: Profile[];
  catalogs?: Record<string, ModelCatalog>;
  project?: Project | null;
  theme: ThemePreference;
  resolvedTheme: Exclude<ThemePreference, "system">;
  accent: AccentPreference;
  chatDensity: ChatDensity;
  imagePreviewMode?: ImagePreviewMode;
  webCapabilityDefaults: WebCapabilityDefaults;
  unreadRunReminderCount?: number;
  onClearUnreadRunReminders?: () => void;
  initialSection?: SettingsSection;
  onSectionChange?: (section: SettingsSection) => void;
  startupUpdate?: UpdateCheckInfo | null;
  updateReady?: UpdateReadyController;
  onClose: () => void;
  onLogout?: () => void;
  onThemeChange: (theme: ThemePreference) => void;
  onAccentChange: (accent: AccentPreference) => void;
  onChatDensityChange: (density: ChatDensity) => void;
  onImagePreviewModeChange?: (mode: ImagePreviewMode) => void;
  onWebCapabilityDefaultsChange: (value: WebCapabilityDefaults) => void;
  onSaved: () => Promise<void>;
  onModelCapabilitySaved?: (profileId: string, capability: ModelCatalog["capabilities"][number]) => void;
  onPermissionSaved: () => void;
  onOpenConversation?: (projectId: string, conversationId: string) => void;
  webAccount?: WebAccount | null;
  onWebAccountChange?: (account: WebAccount | null) => void;
};

export function Settings({ profiles, catalogs = {}, project = null, theme, resolvedTheme, accent, chatDensity, imagePreviewMode = "modal", webCapabilityDefaults, unreadRunReminderCount = 0, onClearUnreadRunReminders = () => undefined, initialSection, onSectionChange, startupUpdate = null, updateReady, onClose, onLogout, onThemeChange, onAccentChange, onChatDensityChange, onImagePreviewModeChange = () => undefined, onWebCapabilityDefaultsChange, onSaved, onModelCapabilitySaved, onPermissionSaved, onOpenConversation, webAccount = null, onWebAccountChange }: SettingsProps) {
  const { preference, setPreference, t } = useI18n();
  const permissionTitle = (preset: ProjectPermissionPreset) => preset === "controlled" ? t("settings.permissionControlled") : t("settings.permissionFullAccess");
  const permissionDetail = (preset: ProjectPermissionPreset) => IS_WEB_MODE
    ? t(preset === "controlled" ? "settings.permissionControlledDetailWeb" : "settings.permissionFullAccessDetailWeb")
    : t(preset === "controlled" ? "settings.permissionControlledDetail" : "settings.permissionFullAccessDetail");
  const initialSettingsSection = initialSection === "environment"
    ? (IS_WEB_MODE ? "account" : "models")
    : initialSection ?? (IS_WEB_MODE ? "account" : "models");
  const [section, setSectionState] = useState<SettingsSection>(initialSettingsSection);
  const [expandedAdminNavGroups, setExpandedAdminNavGroups] = useState(() => ({
    account: ["account", "myBilling", "accessKeys"].includes(initialSettingsSection),
    administration: ["users", "invitations", "billing", "configManagement"].includes(initialSettingsSection),
    service: ["models", "context", "permissions", "web", "im", "audio", "video", "ocr", "imageGeneration", "videoGeneration", "podcastGeneration", "codeVideo"].includes(initialSettingsSection),
    extensions: ["skills", "agents", "tools", "components", "mcp", "schedules", "appearance", "updates"].includes(initialSettingsSection),
  }));
  const [managedAccountId, setManagedAccountId] = useState("");
  const [actionFeedback, setActionFeedback] = useState<AdminActionFeedbackKind | null>(null);
  const actionFeedbackTimer = useRef<number | null>(null);
  const settingsContentRef = useRef<HTMLElement | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(
    profiles.find((profile) => profile.is_default)?.id || profiles[0]?.id || null,
  );
  const selected = profiles.find((profile) => profile.id === selectedId);
  const isWebAdmin = IS_WEB_MODE && webAccount?.role === "admin";
  const canManageServiceSettings = !IS_WEB_MODE || isWebAdmin;
  const canManageModels = canManageServiceSettings;
  const canViewAccountSettings = IS_WEB_MODE;
  // Web users only receive settings that are meaningful for their own account
  // and projects. Keep the desktop surface unchanged and let administrators
  // retain the full service-level settings surface.
  const userVisibleSections = new Set(["permissions", "appearance", "account", "accessKeys", "password", "schedules", "myBilling", "updates", "skills", "agents", "mcp"]);

  function setSection(nextSection: SettingsSection) {
    const visibleSection = nextSection === "environment"
      ? (IS_WEB_MODE ? "account" : "models")
      : nextSection;
    setSectionState(visibleSection);
    onSectionChange?.(visibleSection);
  }

  useEffect(() => {
    const showFeedback = (event: Event) => {
      setActionFeedback((event as CustomEvent<AdminActionFeedbackKind>).detail);
      if (actionFeedbackTimer.current !== null) window.clearTimeout(actionFeedbackTimer.current);
      actionFeedbackTimer.current = window.setTimeout(() => {
        setActionFeedback(null);
        actionFeedbackTimer.current = null;
      }, 3000);
    };
    window.addEventListener(ADMIN_ACTION_FEEDBACK_EVENT, showFeedback);
    return () => {
      window.removeEventListener(ADMIN_ACTION_FEEDBACK_EVENT, showFeedback);
      if (actionFeedbackTimer.current !== null) window.clearTimeout(actionFeedbackTimer.current);
    };
  }, []);

  useEffect(() => {
    if (!IS_WEB_MODE || canManageServiceSettings || userVisibleSections.has(section)) return;
    setSection("permissions");
  }, [canManageServiceSettings, onSectionChange, section]);

  useEffect(() => {
    let active = true;
    setReasoningTemplatesLoaded(false);
    setModelConfigurationTemplatesLoaded(false);
    void loadReasoningTemplates().then((templates) => {
      if (active) {
        setReasoningTemplates(templates);
      }
    }).catch(() => {
      if (active) setReasoningTemplates([]);
    }).finally(() => {
      if (active) setReasoningTemplatesLoaded(true);
    });
    void api.modelConfigurationTemplates().then((response) => {
      if (active) setModelConfigurationTemplates(response.templates.map(toModelConfigurationTemplate));
    }).catch(() => {
      if (active) setModelConfigurationTemplates([]);
    }).finally(() => {
      if (active) setModelConfigurationTemplatesLoaded(true);
    });
    return () => { active = false; };
  }, [isWebAdmin, webAccount?.id]);

  useLayoutEffect(() => {
    if (settingsContentRef.current) settingsContentRef.current.scrollTop = 0;
  }, [section]);

  const [provider, setProvider] = useState<ModelProvider>(DEFAULT_PROVIDER);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [apiKeyVisible, setApiKeyVisible] = useState(false);
  const [apiKeyCopied, setApiKeyCopied] = useState(false);
  const [profileTemperature, setProfileTemperature] = useState("0.2");
  const [modelParameterConfig, setModelParameterConfig] = useState<ModelParameterConfig>(DEFAULT_MODEL_PARAMETER_CONFIG);
  const [reasoningParametersValid, setReasoningParametersValid] = useState(true);
  const [profileConfigTab, setProfileConfigTab] = useState<"basic" | "provider" | "models">("basic");
  const [reasoningTemplateManagerOpen, setReasoningTemplateManagerOpen] = useState(false);
  const [reasoningTemplateSeedLevels, setReasoningTemplateSeedLevels] = useState<ModelParameterConfig["reasoning_levels"]>();
  const [reasoningTemplates, setReasoningTemplates] = useState<ReasoningTemplate[]>([]);
  const [reasoningTemplatesLoaded, setReasoningTemplatesLoaded] = useState(false);
  const [modelConfigurationTemplates, setModelConfigurationTemplates] = useState<ModelConfigurationTemplate[]>([]);
  const [modelConfigurationTemplatesLoaded, setModelConfigurationTemplatesLoaded] = useState(false);
  const [modelConfigurationTemplateManagerOpen, setModelConfigurationTemplateManagerOpen] = useState(false);
  const [modelTemplateId, setModelTemplateId] = useState("");
  const [requestProtocol, setRequestProtocol] = useState<RequestProtocol>("chat_completions");
  const [protocolProbe, setProtocolProbe] = useState<{ protocol: RequestProtocol; outcome: ProtocolProbeOutcome } | null>(null);
  const [detectingProtocol, setDetectingProtocol] = useState(false);
  const [transportMode, setTransportMode] = useState<TransportMode>("direct");
  const [proxyUrl, setProxyUrl] = useState("");
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [catalogSyncToken, setCatalogSyncToken] = useState(0);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savingRequestProtocol, setSavingRequestProtocol] = useState(false);
  const [savingProviderParameters, setSavingProviderParameters] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [newModelId, setNewModelId] = useState("");
  const [addingModel, setAddingModel] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [autoCompactThreshold, setAutoCompactThreshold] = useState("85");
  const [officeDocumentMaxSize, setOfficeDocumentMaxSize] = useState("100");
  const [contextSettingsLoading, setContextSettingsLoading] = useState(false);
  const [contextSettingsSaving, setContextSettingsSaving] = useState(false);
  const [contextSettingsError, setContextSettingsError] = useState<string | null>(null);
  const [defaultWebUrl, setDefaultWebUrl] = useState("https://www.deepseek.com/");
  const [enableRunCompletionVoiceReminder, setEnableRunCompletionVoiceReminder] = useState(true);
  const [runCompletionVoiceReminderTextZh, setRunCompletionVoiceReminderTextZh] = useState(DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH);
  const [runCompletionVoiceReminderTextEn, setRunCompletionVoiceReminderTextEn] = useState(DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN);
  const [applicationSettingsLoading, setApplicationSettingsLoading] = useState(false);
  const [applicationSettingsSaving, setApplicationSettingsSaving] = useState(false);
  const [applicationSettingsError, setApplicationSettingsError] = useState<string | null>(null);
  const [webSearchMaxCalls, setWebSearchMaxCalls] = useState("8");
  const [webSettingsLoading, setWebSettingsLoading] = useState(false);
  const [webSettingsSaving, setWebSettingsSaving] = useState(false);
  const [webSettingsError, setWebSettingsError] = useState<string | null>(null);
  const [publicationSettings, setPublicationSettings] = useState<WebPublicationSettings>({ mode: "local", base_url: "" });
  const [publicationSettingsLoading, setPublicationSettingsLoading] = useState(false);
  const [publicationSettingsSaving, setPublicationSettingsSaving] = useState(false);
  const [publicationSettingsError, setPublicationSettingsError] = useState<string | null>(null);
  const [publisherStatus, setPublisherStatus] = useState<PublisherServiceStatus | null>(null);
  const [publisherRestarting, setPublisherRestarting] = useState(false);
  const [publisherError, setPublisherError] = useState<string | null>(null);
  const [publicationAddresses, setPublicationAddresses] = useState<Array<{ interface: string; address: string }>>([]);
  const [publicationAddressesError, setPublicationAddressesError] = useState<string | null>(null);
  const [webSearchProvider, setWebSearchProvider] = useState<WebSearchProvider>("deepseek");
  const [savedWebSearchProvider, setSavedWebSearchProvider] = useState<WebSearchProvider>("deepseek");
  const [savedWebSearchMaxCalls, setSavedWebSearchMaxCalls] = useState(8);
  const [tavilyApiKey, setTavilyApiKey] = useState("");
  const [tavilyApiKeyConfigured, setTavilyApiKeyConfigured] = useState(false);
  const [tavilyApiKeyLength, setTavilyApiKeyLength] = useState(0);
  const [tavilyApiKeyMasked, setTavilyApiKeyMasked] = useState(false);
  const [tavilyApiKeyVisible, setTavilyApiKeyVisible] = useState(false);
  const [tavilyApiKeyCopied, setTavilyApiKeyCopied] = useState(false);
  const [clearTavilyApiKey, setClearTavilyApiKey] = useState(false);
  const [deepseekApiKey, setDeepseekApiKey] = useState("");
  const [deepseekApiKeyConfigured, setDeepseekApiKeyConfigured] = useState(false);
  const [deepseekApiKeyLength, setDeepseekApiKeyLength] = useState(0);
  const [deepseekApiKeyMasked, setDeepseekApiKeyMasked] = useState(false);
  const [deepseekApiKeyVisible, setDeepseekApiKeyVisible] = useState(false);
  const [deepseekApiKeyCopied, setDeepseekApiKeyCopied] = useState(false);
  const [clearDeepseekApiKey, setClearDeepseekApiKey] = useState(false);
  const [environmentVariables, setEnvironmentVariables] = useState<Array<{ name: string; configured: boolean; value_length: number }>>([]);
  const [revealedEnvironmentValues, setRevealedEnvironmentValues] = useState<Record<string, string>>({});
  const [environmentValueLoading, setEnvironmentValueLoading] = useState<Record<string, boolean>>({});
  const [environmentValueCopied, setEnvironmentValueCopied] = useState<string | null>(null);
  const [environmentName, setEnvironmentName] = useState("");
  const [environmentValue, setEnvironmentValue] = useState("");
  const [environmentSettingsLoading, setEnvironmentSettingsLoading] = useState(false);
  const [environmentSettingsSaving, setEnvironmentSettingsSaving] = useState(false);
  const [environmentSettingsError, setEnvironmentSettingsError] = useState<string | null>(null);
  const [permissionPolicy, setPermissionPolicy] = useState<PermissionPolicy | null>(null);
  const [permissionPolicyLoading, setPermissionPolicyLoading] = useState(false);
  const [permissionPolicySaving, setPermissionPolicySaving] = useState(false);
  const [permissionPolicyError, setPermissionPolicyError] = useState<string | null>(null);
  const draftProfileRef = useRef(false);
  const formEditedRef = useRef(false);
  const supplierParametersEditedRef = useRef(false);
  const modelCatalogDraftNeedsSaveRef = useRef(false);
  const protocolRequestGeneration = useRef(0);
  const protocolSaveGeneration = useRef(0);

  useLayoutEffect(() => {
    setDetectingProtocol(false);
    // A probe belongs to one connection draft, including its manual protocol choice.
    return () => { protocolRequestGeneration.current += 1; };
  }, [selectedId, provider, baseUrl, model, apiKey, apiKeyMasked, requestProtocol, transportMode, proxyUrl]);

  function markFormEdited() {
    formEditedRef.current = true;
  }

  function changeModelParameterConfig<K extends keyof ModelParameterConfig>(key: K, value: ModelParameterConfig[K]) {
    supplierParametersEditedRef.current = true;
    setModelParameterConfig((current) => ({ ...current, [key]: value }));
  }

  function changeReasoningLevels(reasoningLevels: ModelParameterConfig["reasoning_levels"]) {
    supplierParametersEditedRef.current = true;
    setModelParameterConfig((current) => {
      if (!isOpenAICompatible(provider)) return { ...current, reasoning_levels: reasoningLevels };
      return {
        ...current,
        reasoning_levels_by_protocol: {
          ...current.reasoning_levels_by_protocol,
          [requestProtocol === "responses" ? "responses" : "chat_completions"]: reasoningLevels,
        },
      };
    });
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
    if (!supplierParametersEditedRef.current) {
      setProfileTemperature(String(selected?.temperature ?? 0.2));
      const nextParameterConfig = withDefaultPublicParameters(
        nextProvider,
        selected?.model_parameter_config || DEFAULT_MODEL_PARAMETER_CONFIG,
      );
      setModelParameterConfig(nextParameterConfig);
    }
    setRequestProtocol(selected?.request_protocol || "chat_completions");
    setProtocolProbe(null);
    setTransportMode(selected?.transport_mode || "system");
    setProxyUrl(selected?.proxy_url || "");
    setNewModelId("");
    setError(null);
    let disposed = false;
    if (selected) {
      if (modelCatalogDraftNeedsSaveRef.current) {
        setCatalogLoading(false);
        return () => { disposed = true; };
      }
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
  }, [selected?.id, selected?.provider, selected?.name, selected?.base_url, selected?.model, selected?.api_key_configured, selected?.api_key_length, selected?.temperature, selected?.model_parameter_config, selected?.request_protocol, selected?.transport_mode, selected?.proxy_url, selected ? catalogs[selected.id] : null]);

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
        setOfficeDocumentMaxSize(String(settings.office_document_max_size_mib));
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
    if (section !== "web" || (IS_WEB_MODE && !isWebAdmin)) return;
    let disposed = false;
    setPublicationSettingsLoading(true);
    void api.webPublicationSettings()
      .then((settings) => { if (!disposed) { setPublicationSettings(settings); setPublicationSettingsError(null); } })
      .catch((reason) => { if (!disposed) setPublicationSettingsError((reason as Error).message); })
      .finally(() => { if (!disposed) setPublicationSettingsLoading(false); });
    void api.webPublicationAddresses()
      .then((result) => { if (!disposed) { setPublicationAddresses(result.addresses); setPublicationAddressesError(null); } })
      .catch((reason) => { if (!disposed) setPublicationAddressesError((reason as Error).message); });
    void api.publisherServiceStatus()
      .then((status) => { if (!disposed) { setPublisherStatus(status); setPublisherError(null); } })
      .catch((reason) => { if (!disposed) setPublisherError((reason as Error).message); });
    return () => { disposed = true; };
  }, [section, isWebAdmin]);

  useEffect(() => {
    if (section !== "environment") return;
    let disposed = false;
    setEnvironmentSettingsLoading(true);
    void api.environmentSettings()
      .then((settings) => { if (!disposed) { setEnvironmentVariables(settings.variables); setRevealedEnvironmentValues({}); setEnvironmentValueLoading({}); setEnvironmentValueCopied(null); setEnvironmentSettingsError(null); } })
      .catch((reason) => { if (!disposed) setEnvironmentSettingsError((reason as Error).message); })
      .finally(() => { if (!disposed) setEnvironmentSettingsLoading(false); });
    return () => { disposed = true; };
  }, [section]);

  useEffect(() => {
    if (section !== "web") return;
    let disposed = false;
    setWebSettingsLoading(true);
    void api.webSettings()
      .then((settings) => {
        if (disposed) return;
        setWebSearchProvider(settings.provider);
        setWebSearchMaxCalls(String(settings.max_search_calls_per_run));
        setSavedWebSearchProvider(settings.provider);
        setSavedWebSearchMaxCalls(settings.max_search_calls_per_run);
        setTavilyApiKeyConfigured(settings.tavily_api_key_configured);
        setTavilyApiKeyLength(settings.tavily_api_key_length);
        setTavilyApiKey(settings.tavily_api_key_configured ? apiKeyMask(settings.tavily_api_key_length) : "");
        setTavilyApiKeyMasked(settings.tavily_api_key_configured);
        setTavilyApiKeyVisible(false);
        setTavilyApiKeyCopied(false);
        setClearTavilyApiKey(false);
        const deepseekConfigured = settings.deepseek_api_key_configured ?? false;
        const deepseekLength = settings.deepseek_api_key_length ?? 0;
        setDeepseekApiKeyConfigured(deepseekConfigured);
        setDeepseekApiKeyLength(deepseekLength);
        setDeepseekApiKey(deepseekConfigured ? apiKeyMask(deepseekLength) : "");
        setDeepseekApiKeyMasked(deepseekConfigured);
        setDeepseekApiKeyVisible(false);
        setDeepseekApiKeyCopied(false);
        setClearDeepseekApiKey(false);
        setWebSettingsError(null);
      })
      .catch((reason) => { if (!disposed) setWebSettingsError((reason as Error).message); })
      .finally(() => { if (!disposed) setWebSettingsLoading(false); });
    return () => { disposed = true; };
  }, [section]);

  useEffect(() => {
    if (!canManageServiceSettings || (section !== "web" && section !== "permissions" && section !== "appearance")) return;
    let disposed = false;
    setApplicationSettingsLoading(true);
    void api.applicationSettings()
      .then((settings) => {
        if (disposed) return;
        setDefaultWebUrl(settings.default_web_url);
        setEnableRunCompletionVoiceReminder(settings.enable_run_completion_voice_reminder ?? true);
        setRunCompletionVoiceReminderTextZh(settings.run_completion_voice_reminder_text_zh || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH);
        setRunCompletionVoiceReminderTextEn(settings.run_completion_voice_reminder_text_en || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN);
        setWebSearchMaxCalls(String(settings.web_search_max_calls_per_run || 8));
        setApplicationSettingsError(null);
      })
      .catch((reason) => { if (!disposed) setApplicationSettingsError((reason as Error).message); })
      .finally(() => { if (!disposed) setApplicationSettingsLoading(false); });
    return () => { disposed = true; };
  }, [canManageServiceSettings, section]);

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
    protocolSaveGeneration.current += 1;
    setSavingRequestProtocol(false);
    setSelectedId(null);
    setProfileConfigTab("basic");
    supplierParametersEditedRef.current = false;
    modelCatalogDraftNeedsSaveRef.current = false;
    draftProfileRef.current = true;
    formEditedRef.current = false;
    setProvider(DEFAULT_PROVIDER);
    setCatalog(null);
    setCatalogLoading(false);
    setName(providerOption(DEFAULT_PROVIDER).defaultName);
    setBaseUrl(defaultBaseUrl(DEFAULT_PROVIDER));
    setModel("");
    setApiKey("");
    setApiKeyMasked(false);
    setApiKeyVisible(false);
    setProfileTemperature("0.2");
    setModelParameterConfig(DEFAULT_MODEL_PARAMETER_CONFIG);
    setModelTemplateId("");
    setRequestProtocol("chat_completions");
    setTransportMode("direct");
    setProxyUrl("");
    setNewModelId("");
    setError(null);
  }

  function applyModelConfigurationTemplate(template: ModelConfigurationTemplate) {
    const reasoningTemplate = template.reasoningTemplateId
      ? reasoningTemplates.find((item) => item.id === template.reasoningTemplateId)
      : undefined;
    const reasoningTemplateMatchesProfile = reasoningTemplate
      && reasoningTemplate.provider === template.provider
      && reasoningTemplate.request_protocol === template.requestProtocol;
    if (template.reasoningTemplateId && !reasoningTemplateMatchesProfile) {
      setError(t("settings.modelTemplateReasoningUnavailable"));
      return;
    }

    const nextParameterConfig: ModelParameterConfig = {
      ...DEFAULT_MODEL_PARAMETER_CONFIG,
      reasoning_levels: [],
      reasoning_levels_by_protocol: {},
    };
    if (reasoningTemplate) {
      if (template.provider === "openai_compatible") {
        const protocolKey = template.requestProtocol === "responses" ? "responses" : "chat_completions";
        nextParameterConfig.reasoning_levels_by_protocol = {
          [protocolKey]: reasoningTemplate.levels,
        };
      } else {
        nextParameterConfig.reasoning_levels = reasoningTemplate.levels;
      }
      if (template.provider === "google_genai") {
        nextParameterConfig.shared_parameters = reasoningTemplate.shared_parameters || {};
      } else if (template.provider === "anthropic") {
        nextParameterConfig.anthropic_shared_parameters = reasoningTemplate.shared_parameters || {};
      }
    } else if (template.reasoningEffort) {
      const protocolKey = template.requestProtocol === "responses" ? "responses" : "chat_completions";
      nextParameterConfig.reasoning_levels_by_protocol = {
        [protocolKey]: ["low", "medium", "high"].map((effort) => ({
          id: effort,
          label: effort,
          parameters: template.requestProtocol === "responses"
            ? { reasoning: { effort } }
            : { reasoning_effort: effort },
        })),
      };
    }

    protocolSaveGeneration.current += 1;
    setSavingRequestProtocol(false);
    setSelectedId(null);
    setProfileConfigTab("basic");
    supplierParametersEditedRef.current = false;
    modelCatalogDraftNeedsSaveRef.current = true;
    draftProfileRef.current = true;
    formEditedRef.current = true;
    setModelTemplateId(template.id);
    setProvider(template.provider);
    setName(preference === "en-US" ? template.nameEn : template.name);
    setBaseUrl(template.baseUrl);
    setModel(template.defaultModel);
    setApiKey("");
    setApiKeyMasked(false);
    setApiKeyVisible(false);
    setProfileTemperature("0.2");
    setModelParameterConfig(nextParameterConfig);
    setRequestProtocol(template.requestProtocol);
    setTransportMode("direct");
    setProxyUrl("");
    setCatalog({ base_url: template.baseUrl, models: [...template.models], capabilities: template.capabilities });
    setCatalogLoading(false);
    setNewModelId("");
    setError(null);
  }

  function changeProvider(nextProvider: ModelProvider) {
    protocolSaveGeneration.current += 1;
    setSavingRequestProtocol(false);
    markFormEdited();
    setProvider(nextProvider);
    if (!selected && modelTemplateId) {
      setModelTemplateId("");
      setModelParameterConfig(withDefaultPublicParameters(nextProvider, DEFAULT_MODEL_PARAMETER_CONFIG));
    } else {
      setModelParameterConfig((current) => withDefaultPublicParameters(nextProvider, current));
    }
    setCatalog(null);
    setCatalogLoading(false);
    setBaseUrl(defaultBaseUrl(nextProvider));
    setModel("");
    setRequestProtocol(isOpenAICompatible(nextProvider) ? "chat_completions" : "provider_native");
    setTransportMode(selected ? "system" : "direct");
    setProxyUrl("");
    const currentDefaultNames = new Set(PROVIDER_OPTIONS.map((option) => option.defaultName));
    if (!name.trim() || currentDefaultNames.has(name.trim())) {
      setName(providerOption(nextProvider).defaultName);
    }
    setError(null);
  }

  function selectProfile(profileId: string) {
    if (profileId === selectedId) return;
    protocolSaveGeneration.current += 1;
    setSavingRequestProtocol(false);
    setProfileConfigTab("basic");
    supplierParametersEditedRef.current = false;
    modelCatalogDraftNeedsSaveRef.current = false;
    draftProfileRef.current = false;
    formEditedRef.current = false;
    setCatalog(null);
    setCatalogLoading(true);
    setSelectedId(profileId);
  }

  function invalidateModelDiscovery() {
    setProtocolProbe(null);
    if (!selected && !modelTemplateId) {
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
        temperature: Number(profileTemperature),
        request_protocol: isOpenAICompatible(provider) ? requestProtocol : "provider_native",
        transport_mode: transportMode,
        proxy_url: transportMode === "proxy" ? proxyUrl.trim() : "",
      });
      if (!result.models.length) {
        setError(t("settings.emptyModelList"));
        return [];
      }
      const catalogForForm = selected
        ? await api.saveProfileModelCatalog(selected.id, result.models.map((modelId) => {
          const capability = result.capabilities.find((item) => item.model_id === modelId);
          return {
            model_id: modelId,
            context_window: capability?.context_window ?? null,
            provider_output_limit: capability?.provider_output_limit,
            vision_input: capability && capability.vision_state !== "unknown" ? capability.vision_state === "supported" : null,
          };
        }))
        : result;
      setCatalog(catalogForForm);
      modelCatalogDraftNeedsSaveRef.current = !selected;
      // A refresh replaces the catalog with what the endpoint just reported, so
      // the editor re-aligns to it even when the values look unchanged.
      setCatalogSyncToken((current) => current + 1);
      if (catalogForForm.models[0] && (!model || !catalogForForm.models.includes(model))) {
        setModel(catalogForForm.models[0]);
        if (selected) formEditedRef.current = true;
      }
      if (selected) await onSaved();
      return catalogForForm.models;
    } catch (reason) {
      setError(modelDiscoveryError(reason, t));
      return [];
    } finally {
      setRefreshing(false);
    }
  }

  async function detectProtocol() {
    if (!canDetectProtocol) return;
    const generation = ++protocolRequestGeneration.current;
    setDetectingProtocol(true);
    setError(null);
    try {
      const result = await api.detectProfileProtocol({
        id: selected?.id,
        name: name.trim() || providerOption(provider).defaultName,
        provider,
        model: model.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKeyMasked ? undefined : apiKey || undefined,
        temperature: Number(profileTemperature),
        request_protocol: requestProtocol,
        transport_mode: transportMode,
        proxy_url: transportMode === "proxy" ? proxyUrl.trim() : "",
      });
      if (generation !== protocolRequestGeneration.current) return;
      if (result.request_protocol) {
        if (result.request_protocol !== requestProtocol && !await changeRequestProtocol(result.request_protocol)) return;
        setProtocolProbe({ protocol: result.request_protocol, outcome: result.outcome });
      } else {
        setProtocolProbe(null);
        setError(t("settings.protocolUndetermined"));
      }
    } catch (reason) {
      if (generation !== protocolRequestGeneration.current) return;
      setProtocolProbe(null);
      setError((reason as Error).message);
    } finally {
      if (generation === protocolRequestGeneration.current) setDetectingProtocol(false);
    }
  }

  async function changeRequestProtocol(nextProtocol: RequestProtocol): Promise<boolean> {
    setProtocolProbe(null);
    if (nextProtocol === requestProtocol) return true;
    setRequestProtocol(nextProtocol);
    markFormEdited();
    if (!selected || provider !== selected.provider || !isOpenAICompatible(selected.provider)) return true;

    const previousProtocol = selected.request_protocol || "chat_completions";
    const generation = ++protocolSaveGeneration.current;
    setSavingRequestProtocol(true);
    setError(null);
    try {
      await api.saveProfile({
        id: selected.id,
        name: selected.name,
        provider: selected.provider,
        model: selected.model,
        base_url: selected.base_url,
        request_protocol: nextProtocol,
        transport_mode: selected.transport_mode || "system",
        proxy_url: selected.proxy_url || "",
        is_default: selected.is_default,
      });
      await onSaved();
      return true;
    } catch (reason) {
      if (generation === protocolSaveGeneration.current) {
        setRequestProtocol(previousProtocol);
        setError((reason as Error).message);
      }
      return false;
    } finally {
      if (generation === protocolSaveGeneration.current) setSavingRequestProtocol(false);
    }
  }

  async function saveProviderParameters() {
    if (!selected) return;
    setError(null);
    if (!reasoningParametersValid) {
      setError(t("settings.reasoningParameterJsonInvalid"));
      return;
    }
    const temperatureValue = Number(profileTemperature);
    if (modelParameterConfig.temperature_supported && (!Number.isFinite(temperatureValue)
      || temperatureValue < modelParameterConfig.temperature_min
      || temperatureValue > modelParameterConfig.temperature_max)) {
      setError(t("settings.temperatureOutOfRange", { min: modelParameterConfig.temperature_min, max: modelParameterConfig.temperature_max }));
      return;
    }
    const reasoningLevelSets = isOpenAICompatible(provider)
      ? Object.values(modelParameterConfig.reasoning_levels_by_protocol || {})
      : [modelParameterConfig.reasoning_levels];
    if (reasoningLevelSets.some((levels) => levels.some((level) => !level.id.trim() || !level.label.trim() || !Object.keys(level.parameters).length
      || Object.keys(level.parameters).some((parameter) => !parameter.trim())))) {
      setError(t("settings.reasoningLevelIncomplete"));
      return;
    }
    if (reasoningLevelSets.some((levels) => new Set(levels.map((level) => level.id.trim())).size !== levels.length)) {
      setError(t("settings.reasoningLevelDuplicateId"));
      return;
    }
    if (reasoningLevelSets.some((levels) => !isValidReasoningLevels(levels))) {
      setError(t("settings.reasoningLevelDefinitionInvalid"));
      return;
    }

    setSavingProviderParameters(true);
    try {
      const saved = await api.saveProfileModelParameters(selected.id, {
        temperature: temperatureValue,
        model_parameter_config: modelParameterConfig,
      });
      setProfileTemperature(String(saved.temperature));
      setModelParameterConfig(saved.model_parameter_config || DEFAULT_MODEL_PARAMETER_CONFIG);
      supplierParametersEditedRef.current = false;
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSavingProviderParameters(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const savedProxyUrl = transportMode === "proxy" ? proxyUrl.trim() : "";
      const replacementApiKey = apiKeyMasked ? undefined : apiKey || undefined;
      const saved = await api.saveProfile({
        id: selected?.id,
        name: name.trim() || providerOption(provider).defaultName,
        provider,
        model: model.trim(),
        base_url: baseUrl.trim(),
        api_key: replacementApiKey,
        request_protocol: isOpenAICompatible(provider) ? requestProtocol : "provider_native",
        transport_mode: transportMode,
        proxy_url: savedProxyUrl,
        is_default: selected?.is_default || profiles.length === 0,
        ...(modelTemplateId ? {
          temperature: Number(profileTemperature),
          model_parameter_config: modelParameterConfig,
        } : {}),
        ...(modelCatalogDraftNeedsSaveRef.current && catalog ? {
          discovered_models: catalog.models.map((modelId) => {
            const capability = catalog.capabilities.find((item) => item.model_id === modelId);
            return {
              model_id: modelId,
              context_window: capability?.context_window ?? null,
              provider_output_limit: capability?.provider_output_limit,
              vision_input: capability && capability.vision_state !== "unknown" ? capability.vision_state === "supported" : null,
            };
          }),
        } : {}),
      });
      modelCatalogDraftNeedsSaveRef.current = false;
      draftProfileRef.current = false;
      setModelTemplateId("");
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
        const result = await api.profileApiKey(selected.id);
        keyToCopy = result.api_key;
      }
      await writeClipboardText(keyToCopy);
      setApiKeyCopied(true);
      setTimeout(() => setApiKeyCopied(false), 2000);
    } catch (reason) {
      setError((reason as Error).message);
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
      setContextSettingsError(t("settings.thresholdError"));
      return;
    }
    const officeDocumentMaxSizeMiB = Number(officeDocumentMaxSize.trim());
    if (!Number.isInteger(officeDocumentMaxSizeMiB) || officeDocumentMaxSizeMiB < 20 || officeDocumentMaxSizeMiB > 100) {
      setContextSettingsError(t("settings.officeDocumentMaxSizeError"));
      return;
    }

    setContextSettingsSaving(true);
    setContextSettingsError(null);
    try {
      const saved = await api.saveContextSettings({
        auto_compact_threshold: percentage / 100,
        office_document_max_size_mib: officeDocumentMaxSizeMiB,
      });
      setAutoCompactThreshold(String(Math.round(saved.auto_compact_threshold * 100)));
      setOfficeDocumentMaxSize(String(saved.office_document_max_size_mib));
    } catch (reason) {
      setContextSettingsError((reason as Error).message);
    } finally {
      setContextSettingsSaving(false);
    }
  }

  async function saveWebPreviewSettings(event: FormEvent) {
    event.preventDefault();
    setApplicationSettingsSaving(true);
    setApplicationSettingsError(null);
    try {
      const saved = await api.saveApplicationSettings({
        default_web_url: defaultWebUrl.trim(),
      });
      setDefaultWebUrl(saved.default_web_url);
    } catch (reason) {
      setApplicationSettingsError((reason as Error).message);
    } finally {
      setApplicationSettingsSaving(false);
    }
  }

  async function saveRunCompletionVoiceReminder(event: FormEvent) {
    event.preventDefault();
    if (!runCompletionVoiceReminderTextZh.trim() || !runCompletionVoiceReminderTextEn.trim()) {
      setApplicationSettingsError(t("settings.runCompletionVoiceReminderTextRequired"));
      return;
    }
    setApplicationSettingsSaving(true);
    setApplicationSettingsError(null);
    try {
      const saved = await api.saveApplicationSettings({
        enable_run_completion_voice_reminder: enableRunCompletionVoiceReminder,
        run_completion_voice_reminder_text_zh: runCompletionVoiceReminderTextZh.trim(),
        run_completion_voice_reminder_text_en: runCompletionVoiceReminderTextEn.trim(),
      });
      setEnableRunCompletionVoiceReminder(saved.enable_run_completion_voice_reminder ?? true);
      setRunCompletionVoiceReminderTextZh(saved.run_completion_voice_reminder_text_zh || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH);
      setRunCompletionVoiceReminderTextEn(saved.run_completion_voice_reminder_text_en || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN);
      window.dispatchEvent(new CustomEvent("application-settings-updated", {
        detail: {
          enable_run_completion_voice_reminder: saved.enable_run_completion_voice_reminder ?? true,
          run_completion_voice_reminder_text_zh: saved.run_completion_voice_reminder_text_zh || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH,
          run_completion_voice_reminder_text_en: saved.run_completion_voice_reminder_text_en || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN,
        },
      }));
    } catch (reason) {
      setApplicationSettingsError((reason as Error).message);
    } finally {
      setApplicationSettingsSaving(false);
    }
  }

  function beginTavilyApiKeyEdit() {
    if (tavilyApiKeyMasked) {
      setTavilyApiKey("");
      setTavilyApiKeyMasked(false);
      setTavilyApiKeyVisible(false);
    }
  }

  function restoreTavilyApiKeyMask() {
    if (!tavilyApiKey && tavilyApiKeyConfigured) {
      setTavilyApiKey(apiKeyMask(tavilyApiKeyLength));
      setTavilyApiKeyMasked(true);
      setTavilyApiKeyVisible(false);
    }
  }

  async function copyTavilyApiKey() {
    if (!tavilyApiKey) return;
    try {
      let keyToCopy = tavilyApiKey;
      if (tavilyApiKeyMasked) {
        keyToCopy = (await api.tavilyApiKey()).api_key;
      }
      await writeClipboardText(keyToCopy);
      setTavilyApiKeyCopied(true);
      setTimeout(() => setTavilyApiKeyCopied(false), 2000);
    } catch (reason) {
      setWebSettingsError((reason as Error).message);
    }
  }

  async function toggleTavilyApiKeyVisible() {
    if (tavilyApiKeyVisible) {
      setTavilyApiKeyVisible(false);
      return;
    }
    if (tavilyApiKeyMasked) {
      try {
        setTavilyApiKey((await api.tavilyApiKey()).api_key);
      } catch (reason) {
        setWebSettingsError((reason as Error).message);
        return;
      }
    }
    setTavilyApiKeyVisible(true);
  }

  function beginDeepseekApiKeyEdit() {
    if (deepseekApiKeyMasked) {
      setDeepseekApiKey("");
      setDeepseekApiKeyMasked(false);
      setDeepseekApiKeyVisible(false);
    }
  }

  function restoreDeepseekApiKeyMask() {
    if (!deepseekApiKey && deepseekApiKeyConfigured) {
      setDeepseekApiKey(apiKeyMask(deepseekApiKeyLength));
      setDeepseekApiKeyMasked(true);
      setDeepseekApiKeyVisible(false);
    }
  }

  async function copyDeepseekApiKey() {
    if (!deepseekApiKey) return;
    try {
      const keyToCopy = deepseekApiKeyMasked ? (await api.deepseekApiKey()).api_key : deepseekApiKey;
      await writeClipboardText(keyToCopy);
      setDeepseekApiKeyCopied(true);
      setTimeout(() => setDeepseekApiKeyCopied(false), 2000);
    } catch (reason) {
      setWebSettingsError((reason as Error).message);
    }
  }

  async function toggleDeepseekApiKeyVisible() {
    if (deepseekApiKeyVisible) {
      setDeepseekApiKeyVisible(false);
      return;
    }
    if (deepseekApiKeyMasked) {
      try {
        setDeepseekApiKey((await api.deepseekApiKey()).api_key);
      } catch (reason) {
        setWebSettingsError((reason as Error).message);
        return;
      }
    }
    setDeepseekApiKeyVisible(true);
  }

  function applySavedWebCredentials(savedWeb: Awaited<ReturnType<typeof api.saveWebSettings>>) {
    setTavilyApiKeyConfigured(savedWeb.tavily_api_key_configured);
    setTavilyApiKeyLength(savedWeb.tavily_api_key_length);
    setTavilyApiKey(savedWeb.tavily_api_key_configured ? apiKeyMask(savedWeb.tavily_api_key_length) : "");
    setTavilyApiKeyMasked(savedWeb.tavily_api_key_configured);
    setTavilyApiKeyVisible(false);
    setTavilyApiKeyCopied(false);
    setClearTavilyApiKey(false);
    const deepseekConfigured = savedWeb.deepseek_api_key_configured ?? false;
    const deepseekLength = savedWeb.deepseek_api_key_length ?? 0;
    setDeepseekApiKeyConfigured(deepseekConfigured);
    setDeepseekApiKeyLength(deepseekLength);
    setDeepseekApiKey(deepseekConfigured ? apiKeyMask(deepseekLength) : "");
    setDeepseekApiKeyMasked(deepseekConfigured);
    setDeepseekApiKeyVisible(false);
    setDeepseekApiKeyCopied(false);
    setClearDeepseekApiKey(false);
  }

  async function saveWebApiSettings() {
    setWebSettingsSaving(true);
    setWebSettingsError(null);
    try {
      const savedWeb = await api.saveWebSettings({
        provider: savedWebSearchProvider,
        max_search_calls_per_run: savedWebSearchMaxCalls,
        ...(!tavilyApiKeyMasked && tavilyApiKey.trim() ? { tavily_api_key: tavilyApiKey.trim() } : {}),
        ...(clearTavilyApiKey ? { clear_tavily_api_key: true } : {}),
        ...(!deepseekApiKeyMasked && deepseekApiKey.trim() ? { deepseek_api_key: deepseekApiKey.trim() } : {}),
        ...(clearDeepseekApiKey ? { clear_deepseek_api_key: true } : {}),
      });
      applySavedWebCredentials(savedWeb);
    } catch (reason) {
      setWebSettingsError((reason as Error).message);
    } finally {
      setWebSettingsSaving(false);
    }
  }

  async function saveWebAccessSettings(event: FormEvent) {
    event.preventDefault();
    const maxSearchCalls = Number(webSearchMaxCalls.trim());
    if (!Number.isInteger(maxSearchCalls) || maxSearchCalls < 1 || maxSearchCalls > 50) {
      setWebSettingsError(t("settings.webSearchLimitError"));
      return;
    }
    setWebSettingsSaving(true);
    setWebSettingsError(null);
    try {
      const savedWeb = await api.saveWebSettings({
        provider: webSearchProvider,
        max_search_calls_per_run: maxSearchCalls,
      });
      setSavedWebSearchProvider(savedWeb.provider);
      setSavedWebSearchMaxCalls(savedWeb.max_search_calls_per_run);
      setWebSearchMaxCalls(String(savedWeb.max_search_calls_per_run));
      applySavedWebCredentials(savedWeb);
    } catch (reason) {
      setWebSettingsError((reason as Error).message);
    } finally {
      setWebSettingsSaving(false);
    }
  }

  async function savePublicationSettings(event: FormEvent) {
    event.preventDefault();
    setPublicationSettingsSaving(true);
    setPublicationSettingsError(null);
    try {
      setPublicationSettings(await api.saveWebPublicationSettings(publicationSettings));
    } catch (reason) {
      setPublicationSettingsError((reason as Error).message);
    } finally {
      setPublicationSettingsSaving(false);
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
  const providerPresentation = provider === "openai_compatible"
    ? { label: t("settings.openAiCompatible"), eyebrow: t("settings.openAiEyebrow"), description: t("settings.openAiDescription"), apiKeyPlaceholder: t("settings.pasteApiKey"), modelPlaceholder: t("settings.fetchOrAddModel"), endpointHelp: t("settings.openAiEndpointHelp") }
    : provider === "anthropic"
      ? { label: t("settings.anthropic"), eyebrow: t("settings.anthropic"), description: t("settings.anthropicDescription"), apiKeyPlaceholder: t("settings.pasteAnthropicKey"), modelPlaceholder: t("settings.enterClaudeModel"), endpointHelp: t("settings.anthropicEndpointHelp") }
      : { label: t("settings.gemini"), eyebrow: t("settings.gemini"), description: t("settings.geminiDescription"), apiKeyPlaceholder: t("settings.pasteGeminiKey"), modelPlaceholder: t("settings.enterGeminiModel"), endpointHelp: t("settings.geminiEndpointHelp") };
  const reasoningTemplateProtocolName = provider === "openai_compatible"
    ? t(requestProtocol === "responses" ? "settings.responses" : "settings.chatCompletions")
    : t("settings.providerNativeProtocol");
  const reasoningTemplateDefaultName = `${name.trim() || providerPresentation.label}-${reasoningTemplateProtocolName}`;
  const openAICompatible = isOpenAICompatible(provider);
  const selectedModelTemplate = modelConfigurationTemplates.find((template) => template.id === modelTemplateId);
  const lockedModelTemplateForEndpoint = modelConfigurationTemplates.find((template) => template.provider === provider
    && template.requestProtocolLocked
    && template.baseUrl.trim().replace(/\/+$/, "") === baseUrl.trim().replace(/\/+$/, ""));
  const requestProtocolLocked = Boolean(
    (!selected && selectedModelTemplate?.requestProtocolLocked)
    || (selected && lockedModelTemplateForEndpoint?.requestProtocol === requestProtocol),
  );
  const hasApiKey = apiKeyMasked ? Boolean(selected?.api_key_configured) : Boolean(apiKey.trim());
  const canDetectProtocol = Boolean(baseUrl.trim()) && hasApiKey;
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

  async function saveEnvironmentSettings(event: FormEvent) {
    event.preventDefault();
    const name = environmentName.trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
      setEnvironmentSettingsError(t("settings.environmentNameError"));
      return;
    }
    setEnvironmentSettingsSaving(true);
    setEnvironmentSettingsError(null);
    try {
      const saved = await api.saveEnvironmentVariable(name, environmentValue);
      setEnvironmentVariables(saved.variables);
      setRevealedEnvironmentValues((current) => {
        const { [name]: _hidden, ...remaining } = current;
        return remaining;
      });
      setEnvironmentValueCopied((current) => current === name ? null : current);
      setEnvironmentName("");
      setEnvironmentValue("");
    } catch (reason) {
      setEnvironmentSettingsError((reason as Error).message);
    } finally {
      setEnvironmentSettingsSaving(false);
    }
  }

  async function openSearchProviderSite(url: string) {
    setWebSettingsError(null);
    try {
      await api.openExternalUrl(url);
    } catch (reason) {
      setWebSettingsError((reason as Error).message);
    }
  }

  async function openApiKeySignup(url: string) {
    try {
      await api.openExternalUrl(url);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function saveModelConfigurationTemplates(templates: ModelConfigurationTemplateRecord[]) {
    const saved = await api.saveModelConfigurationTemplates(templates);
    setModelConfigurationTemplates(saved.templates.map(toModelConfigurationTemplate));
    setModelConfigurationTemplatesLoaded(true);
  }

  async function clearEnvironmentVariable(name: string) {
    setEnvironmentSettingsSaving(true);
    setEnvironmentSettingsError(null);
    try {
      const saved = await api.deleteEnvironmentVariable(name);
      setEnvironmentVariables(saved.variables);
      setRevealedEnvironmentValues((current) => {
        const { [name]: _hidden, ...remaining } = current;
        return remaining;
      });
      setEnvironmentValueCopied((current) => current === name ? null : current);
    } catch (reason) {
      setEnvironmentSettingsError((reason as Error).message);
    } finally {
      setEnvironmentSettingsSaving(false);
    }
  }

  async function toggleEnvironmentVariableVisible(name: string) {
    if (Object.hasOwn(revealedEnvironmentValues, name)) {
      setRevealedEnvironmentValues((current) => {
        const { [name]: _hidden, ...remaining } = current;
        return remaining;
      });
      return;
    }
    setEnvironmentValueLoading((current) => ({ ...current, [name]: true }));
    setEnvironmentSettingsError(null);
    try {
      const result = await api.environmentVariableValue(name);
      setRevealedEnvironmentValues((current) => ({ ...current, [name]: result.value }));
    } catch (reason) {
      setEnvironmentSettingsError((reason as Error).message);
    } finally {
      setEnvironmentValueLoading((current) => {
        const { [name]: _loading, ...remaining } = current;
        return remaining;
      });
    }
  }

  async function copyEnvironmentVariableValue(name: string) {
    try {
      const value = Object.hasOwn(revealedEnvironmentValues, name)
        ? revealedEnvironmentValues[name]
        : (await api.environmentVariableValue(name)).value;
      await writeClipboardText(value);
      setEnvironmentValueCopied(name);
      setTimeout(() => setEnvironmentValueCopied((current) => current === name ? null : current), 2000);
    } catch {
      // Silently ignore local-value and clipboard errors.
    }
  }
  async function addModelId() {
    const modelId = newModelId.trim();
    setError(null);
    if (!modelId) {
      setError(t("settings.enterModelError"));
      return;
    }
    if (catalogModelIds.includes(modelId)) {
      setError(t("settings.duplicateModelError"));
      setNewModelId("");
      setModel(modelId);
      return;
    }
    if (selected) {
      try {
        // A hand-typed model ID states no image capability, so it stays unverified.
        const saved = await api.saveModelCapability(selected.id, { model_id: modelId, context_window: null, vision_state: "unknown" });
        applyCapability(saved);
        await onSaved();
      } catch (reason) {
        setError((reason as Error).message);
        return;
      }
    } else {
      modelCatalogDraftNeedsSaveRef.current = true;
      setCatalog((current) => {
        const base = current || { base_url: baseUrl.trim(), models: [], capabilities: [] };
        if (base.models.includes(modelId)) return base;
        return { ...base, models: [...base.models, modelId], capabilities: [...base.capabilities, { model_id: modelId, context_window: null, vision_input: false, source: "manual" as const, vision_state: "unknown" as const }] };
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
    ? <select className="settings-select" value={model} onChange={(event) => { markFormEdited(); setModel(event.target.value); }} disabled={selected ? catalogLoading && !catalogModelIds.length : false}><option value="" disabled>{catalogLoading && !catalogModelIds.length ? t("settings.loadingModels") : t("settings.selectModel")}</option>{catalogModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select>
    : <input value={model} onChange={(event) => { markFormEdited(); setModel(event.target.value); }} placeholder={selected ? t("settings.enterModelId") : providerPresentation.modelPlaceholder} readOnly={!selected && openAICompatible} />;
  const currentReasoningLevels = openAICompatible
    ? modelParameterConfig.reasoning_levels_by_protocol?.[requestProtocol === "responses" ? "responses" : "chat_completions"] || []
    : modelParameterConfig.reasoning_levels;
  const canSaveConfiguration = Boolean(model.trim()) && (selected || !openAICompatible || catalogModelIds.length > 0);

  return <main className="shell settings-shell" data-theme={resolvedTheme} data-accent={accent}>
    {actionFeedback && <div className="settings-action-feedback" role="status" aria-live="polite"><Check size={16} aria-hidden="true" /><span>{actionFeedback === "saved" ? t("settings.saved") : actionFeedback === "deleted" ? t("settings.deleted") : t("settings.actionCompleted")}</span></div>}
    <aside className="settings-navigation">
        <span className="settings-navigation-label">{t("settings.title")}</span>
        <nav className="settings-navigation-list" aria-label={t("settings.sections")}>
          {isWebAdmin ? <>
            <div className="settings-navigation-group">
              <button type="button" className="settings-navigation-group-toggle" aria-expanded={expandedAdminNavGroups.account} aria-controls="settings-nav-account" onClick={() => setExpandedAdminNavGroups((current) => ({ ...current, account: !current.account }))}><span>账号与用量</span>{expandedAdminNavGroups.account ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}</button>
              <div hidden={!expandedAdminNavGroups.account} className="settings-navigation-group-items" id="settings-nav-account">
                <button type="button" className={section === "account" ? "selected" : ""} onClick={() => setSection("account")} aria-current={section === "account" ? "page" : undefined}><UserRound size={16} /><span>账号</span></button>
                <button type="button" className={section === "myBilling" ? "selected" : ""} onClick={() => setSection("myBilling")} aria-current={section === "myBilling" ? "page" : undefined}><WalletCards size={16} /><span>用量与余额</span></button>
                <button type="button" className={section === "accessKeys" ? "selected" : ""} onClick={() => setSection("accessKeys")} aria-current={section === "accessKeys" ? "page" : undefined}><KeyRound size={16} /><span>API Key</span></button>
              </div>
            </div>
            <div className="settings-navigation-group">
              <button type="button" className="settings-navigation-group-toggle" aria-expanded={expandedAdminNavGroups.administration} aria-controls="settings-nav-administration" onClick={() => setExpandedAdminNavGroups((current) => ({ ...current, administration: !current.administration }))}><span>用户与计费</span>{expandedAdminNavGroups.administration ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}</button>
              <div hidden={!expandedAdminNavGroups.administration} className="settings-navigation-group-items" id="settings-nav-administration">
                <button type="button" className={section === "users" ? "selected" : ""} onClick={() => setSection("users")} aria-current={section === "users" ? "page" : undefined}><UserRound size={16} /><span>用户管理</span></button>
                <button type="button" className={section === "billing" ? "selected" : ""} onClick={() => setSection("billing")} aria-current={section === "billing" ? "page" : undefined}><WalletCards size={16} /><span>订阅管理</span></button>
                <button type="button" className={section === "invitations" ? "selected" : ""} onClick={() => setSection("invitations")} aria-current={section === "invitations" ? "page" : undefined}><TicketCheck size={16} /><span>邀请码管理</span></button>
                <button type="button" className={section === "configManagement" ? "selected" : ""} onClick={() => setSection("configManagement")} aria-current={section === "configManagement" ? "page" : undefined}><Settings2 size={16} /><span>SMTP服务管理</span></button>
              </div>
            </div>
            <div className="settings-navigation-group">
              <button type="button" className="settings-navigation-group-toggle" aria-expanded={expandedAdminNavGroups.service} aria-controls="settings-nav-service" onClick={() => setExpandedAdminNavGroups((current) => ({ ...current, service: !current.service }))}><span>服务设置</span>{expandedAdminNavGroups.service ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}</button>
              <div hidden={!expandedAdminNavGroups.service} className="settings-navigation-group-items" id="settings-nav-service">
                <button type="button" className={section === "models" ? "selected" : ""} onClick={() => setSection("models")} aria-current={section === "models" ? "page" : undefined}><Settings2 size={16} /><span>{t("settings.models")}</span></button>
                <button type="button" className={section === "context" ? "selected" : ""} onClick={() => setSection("context")} aria-current={section === "context" ? "page" : undefined}><Gauge size={16} /><span>{t("settings.context")}</span></button>
                <button type="button" className={section === "permissions" ? "selected" : ""} onClick={() => setSection("permissions")} aria-current={section === "permissions" ? "page" : undefined}><ShieldCheck size={16} /><span>{t("settings.permissions")}</span></button>
                <button type="button" className={section === "web" ? "selected" : ""} onClick={() => setSection("web")} aria-current={section === "web" ? "page" : undefined}><Globe size={16} /><span>{t("settings.web")}</span></button>
                <button type="button" className={section === "audio" ? "selected" : ""} onClick={() => setSection("audio")} aria-current={section === "audio" ? "page" : undefined}><Mic size={16} /><span>{t("settings.audioTranscription")}</span></button>
                <button type="button" className={section === "video" ? "selected" : ""} onClick={() => setSection("video")} aria-current={section === "video" ? "page" : undefined}><Video size={16} /><span>{t("settings.videoUnderstanding")}</span></button>
                <button type="button" className={section === "ocr" ? "selected" : ""} onClick={() => setSection("ocr")} aria-current={section === "ocr" ? "page" : undefined}><ScanText size={16} /><span>{t("settings.ocr")}</span></button>
                <button type="button" className={section === "imageGeneration" ? "selected" : ""} onClick={() => setSection("imageGeneration")} aria-current={section === "imageGeneration" ? "page" : undefined}><Image size={16} /><span>{t("settings.imageGeneration")}</span></button>
                <button type="button" className={section === "videoGeneration" ? "selected" : ""} onClick={() => setSection("videoGeneration")} aria-current={section === "videoGeneration" ? "page" : undefined}><Video size={16} /><span>{t("settings.videoGeneration")}</span></button>
                <button type="button" className={section === "podcastGeneration" ? "selected" : ""} onClick={() => setSection("podcastGeneration")} aria-current={section === "podcastGeneration" ? "page" : undefined}><Mic size={16} /><span>{t("settings.podcastGeneration")}</span></button>
                {!IS_WEB_MODE && <button type="button" className={section === "codeVideo" ? "selected" : ""} onClick={() => setSection("codeVideo")} aria-current={section === "codeVideo" ? "page" : undefined}><Music2 size={16} /><span>{t("settings.codeVideo")}</span></button>}
              </div>
            </div>
            <div className="settings-navigation-group">
              <button type="button" className="settings-navigation-group-toggle" aria-expanded={expandedAdminNavGroups.extensions} aria-controls="settings-nav-extensions" onClick={() => setExpandedAdminNavGroups((current) => ({ ...current, extensions: !current.extensions }))}><span>扩展与工作区</span>{expandedAdminNavGroups.extensions ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}</button>
              <div hidden={!expandedAdminNavGroups.extensions} className="settings-navigation-group-items" id="settings-nav-extensions">
                <button type="button" className={section === "skills" ? "selected" : ""} onClick={() => setSection("skills")} aria-current={section === "skills" ? "page" : undefined}><Zap size={16} /><span>{t("settings.skills")}</span></button>
                <button type="button" className={section === "agents" ? "selected" : ""} onClick={() => setSection("agents")} aria-current={section === "agents" ? "page" : undefined}><Bot size={16} /><span>{t("settings.agents")}</span></button>
                {!IS_WEB_MODE && <button type="button" className={section === "tools" ? "selected" : ""} onClick={() => setSection("tools")} aria-current={section === "tools" ? "page" : undefined}><FileCode2 size={16} /><span>{t("settings.tools")}</span></button>}
                {!IS_WEB_MODE && <button type="button" className={section === "components" ? "selected" : ""} onClick={() => setSection("components")} aria-current={section === "components" ? "page" : undefined}><Package size={16} /><span>{t("components.title")}</span></button>}
                <button type="button" className={section === "mcp" ? "selected" : ""} onClick={() => setSection("mcp")} aria-current={section === "mcp" ? "page" : undefined}><Grid2X2Plus size={16} /><span>{t("settings.mcp")}</span></button>
                <button type="button" className={section === "schedules" ? "selected" : ""} onClick={() => setSection("schedules")} aria-current={section === "schedules" ? "page" : undefined}><Clock size={16} /><span>{t("settings.schedules")}</span></button>
                {!IS_WEB_MODE && <button type="button" className={section === "im" ? "selected" : ""} onClick={() => setSection("im")} aria-current={section === "im" ? "page" : undefined}><MessageSquare size={16} /><span>{t("settings.im")}</span></button>}
                <button type="button" className={section === "appearance" ? "selected" : ""} onClick={() => setSection("appearance")} aria-current={section === "appearance" ? "page" : undefined}><Palette size={16} /><span>{t("settings.appearance")}</span></button>
                <button type="button" className={section === "updates" ? "selected" : ""} onClick={() => setSection("updates")} aria-current={section === "updates" ? "page" : undefined}><Info size={16} /><span>{t("settings.versionInfo")}</span></button>
              </div>
            </div>
          </> : <>
            {canViewAccountSettings && <button type="button" className={section === "account" ? "selected" : ""} onClick={() => setSection("account")} aria-current={section === "account" ? "page" : undefined}><UserRound size={16} /><span>账号</span></button>}
            {canViewAccountSettings && <button type="button" className={section === "myBilling" ? "selected" : ""} onClick={() => setSection("myBilling")} aria-current={section === "myBilling" ? "page" : undefined}><WalletCards size={16} /><span>用量与余额</span></button>}
            {canViewAccountSettings && <button type="button" className={section === "accessKeys" ? "selected" : ""} onClick={() => setSection("accessKeys")} aria-current={section === "accessKeys" ? "page" : undefined}><KeyRound size={16} /><span>API Key</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "models" ? "selected" : ""} onClick={() => setSection("models")} aria-current={section === "models" ? "page" : undefined}><Settings2 size={16} /><span>{t("settings.models")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "context" ? "selected" : ""} onClick={() => setSection("context")} aria-current={section === "context" ? "page" : undefined}><Gauge size={16} /><span>{t("settings.context")}</span></button>}
            <button type="button" className={section === "permissions" ? "selected" : ""} onClick={() => setSection("permissions")} aria-current={section === "permissions" ? "page" : undefined}><ShieldCheck size={16} /><span>{t("settings.permissions")}</span></button>
            {canManageServiceSettings && <button type="button" className={section === "web" ? "selected" : ""} onClick={() => setSection("web")} aria-current={section === "web" ? "page" : undefined}><Globe size={16} /><span>{t("settings.web")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "audio" ? "selected" : ""} onClick={() => setSection("audio")} aria-current={section === "audio" ? "page" : undefined}><Mic size={16} /><span>{t("settings.audioTranscription")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "video" ? "selected" : ""} onClick={() => setSection("video")} aria-current={section === "video" ? "page" : undefined}><Video size={16} /><span>{t("settings.videoUnderstanding")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "ocr" ? "selected" : ""} onClick={() => setSection("ocr")} aria-current={section === "ocr" ? "page" : undefined}><ScanText size={16} /><span>{t("settings.ocr")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "imageGeneration" ? "selected" : ""} onClick={() => setSection("imageGeneration")} aria-current={section === "imageGeneration" ? "page" : undefined}><Image size={16} /><span>{t("settings.imageGeneration")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "videoGeneration" ? "selected" : ""} onClick={() => setSection("videoGeneration")} aria-current={section === "videoGeneration" ? "page" : undefined}><Video size={16} /><span>{t("settings.videoGeneration")}</span></button>}
            {canManageServiceSettings && <button type="button" className={section === "podcastGeneration" ? "selected" : ""} onClick={() => setSection("podcastGeneration")} aria-current={section === "podcastGeneration" ? "page" : undefined}><Mic size={16} /><span>{t("settings.podcastGeneration")}</span></button>}
            {!IS_WEB_MODE && <button type="button" className={section === "codeVideo" ? "selected" : ""} onClick={() => setSection("codeVideo")} aria-current={section === "codeVideo" ? "page" : undefined}><Music2 size={16} /><span>{t("settings.codeVideo")}</span></button>}
            <button type="button" className={section === "skills" ? "selected" : ""} onClick={() => setSection("skills")} aria-current={section === "skills" ? "page" : undefined}><Zap size={16} /><span>{t("settings.skills")}</span></button>
            <button type="button" className={section === "agents" ? "selected" : ""} onClick={() => setSection("agents")} aria-current={section === "agents" ? "page" : undefined}><Bot size={16} /><span>{t("settings.agents")}</span></button>
            {!IS_WEB_MODE && <button type="button" className={section === "tools" ? "selected" : ""} onClick={() => setSection("tools")} aria-current={section === "tools" ? "page" : undefined}><FileCode2 size={16} /><span>{t("settings.tools")}</span></button>}
            {!IS_WEB_MODE && <button type="button" className={section === "components" ? "selected" : ""} onClick={() => setSection("components")} aria-current={section === "components" ? "page" : undefined}><Package size={16} /><span>{t("components.title")}</span></button>}
            <button type="button" className={section === "mcp" ? "selected" : ""} onClick={() => setSection("mcp")} aria-current={section === "mcp" ? "page" : undefined}><Grid2X2Plus size={16} /><span>{t("settings.mcp")}</span></button>
            <button type="button" className={section === "schedules" ? "selected" : ""} onClick={() => setSection("schedules")} aria-current={section === "schedules" ? "page" : undefined}><Clock size={16} /><span>{t("settings.schedules")}</span></button>
            {canManageServiceSettings && !IS_WEB_MODE && <button type="button" className={section === "im" ? "selected" : ""} onClick={() => setSection("im")} aria-current={section === "im" ? "page" : undefined}><MessageSquare size={16} /><span>{t("settings.im")}</span></button>}
            <button type="button" className={section === "appearance" ? "selected" : ""} onClick={() => setSection("appearance")} aria-current={section === "appearance" ? "page" : undefined}><Palette size={16} /><span>{t("settings.appearance")}</span></button>
            {IS_WEB_MODE && <button type="button" className={section === "updates" ? "selected" : ""} onClick={() => setSection("updates")} aria-current={section === "updates" ? "page" : undefined}><Info size={16} /><span>{t("settings.versionInfo")}</span></button>}
            {canManageServiceSettings && (!IS_WEB_MODE || isWebAdmin) && <button type="button" className={section === "updates" ? "selected" : ""} onClick={() => setSection("updates")} aria-current={section === "updates" ? "page" : undefined}>{IS_WEB_MODE ? <Info size={16} /> : <Download size={16} />}<span>{t(IS_WEB_MODE ? "settings.versionInfo" : "settings.updates")}</span>{!IS_WEB_MODE && startupUpdate?.available && <span className="settings-nav-update-dot" role="status" title={t("settings.updateAvailable")} aria-label={t("settings.updateAvailable")} />}</button>}
          </>}
      </nav>
      <div className={`settings-navigation-foot${IS_WEB_MODE && onLogout ? " settings-navigation-foot-logout" : ""}`}>
        <button type="button" className="settings-back settings-back-footer" onClick={onClose}><CornerDownLeft size={16} /> <span>{t("settings.backToApp")}</span></button>
        {IS_WEB_MODE && onLogout && <button type="button" className="settings-logout-icon" onClick={onLogout} title={t("workspace.logout")} aria-label={t("workspace.logout")}><LogOut size={16} aria-hidden="true" /></button>}
      </div>
    </aside>
    <section ref={settingsContentRef} className="settings-content" aria-label={t("settings.title")}>
      {section === "users" && isWebAdmin ? <section className="settings-page account-admin-page">
        <WebAccountManagement embeddedInSettingsPage actorId={webAccount.id} selectedAccountId={managedAccountId} onSelectedAccountChange={setManagedAccountId} onChanged={onSaved} />
        <WebAuthGate embedded authorizationOnly hideEmbeddedHeader selectedManagedAccountId={managedAccountId} embeddedAccount={webAccount} onAuthenticated={(account) => { onWebAccountChange?.(account); if (!account) onClose(); }} />
      </section> : section === "invitations" && isWebAdmin ? <section className="settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">管理员</span><h1>邀请码管理</h1><p>生成并管理用于注册的单次邀请码。</p></div></header>
        <WebInvitationManagement />
      </section> : section === "configManagement" && isWebAdmin ? <section className="settings-page">
        <WebAuthGate embedded configManagementOnly embeddedAccount={webAccount} onAuthenticated={(account) => { onWebAccountChange?.(account); if (!account) onClose(); }} />
      </section> : section === "billing" && isWebAdmin ? <WebBillingSettings admin /> : section === "myBilling" && canViewAccountSettings ? <WebBillingSettings /> : section === "account" ? <section className="settings-page">
        <WebAuthGate embedded embeddedAccount={webAccount} onAuthenticated={(account) => { onWebAccountChange?.(account); if (!account) onClose(); }} />
      </section> : section === "accessKeys" ? <section className="settings-page">
        <WebAuthGate embedded accessKeysOnly embeddedAccount={webAccount} onAuthenticated={(account) => { onWebAccountChange?.(account); if (!account) onClose(); }} />
      </section> : section === "models" ? <section className="settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{canManageServiceSettings ? t("settings.models") : t("settings.availableModels")}</h1><p>{canManageServiceSettings ? t("settings.manageProfiles") : t("settings.availableModelsDescription")}</p></div></header>
        <div className="profile-layout">
          <aside className="profile-list">
            <div className="profile-list-head"><span>{t("settings.connections")}</span>{canManageModels && <button type="button" className="settings-icon-add" onClick={createProfile} title={t("settings.addModelConfiguration")} aria-label={t("settings.addModelConfiguration")}><Plus size={15} /></button>}</div>
            {profiles.length
              ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => selectProfile(profile.id)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.provider === "openai_compatible" ? t("settings.openAiCompatible") : profile.provider === "anthropic" ? t("settings.anthropic") : t("settings.gemini")} / {profile.api_key_configured ? t("settings.keySaved") : t("settings.keyNeeded")}{profile.is_default ? ` / ${t("settings.default")}` : ""}</span></button>)
              : <div className="profile-empty">{t("settings.addProvider")}</div>}
          </aside>
          {canManageModels ? <form className="profile-form" onSubmit={save}>
            <div className="form-heading"><div><span className="eyebrow">{providerPresentation.eyebrow}</span><h2>{selected ? t("settings.editConnection") : t("settings.newConnection")}</h2></div>{selected && <div className="profile-actions"><button type="button" onClick={() => void setDefault(selected)} disabled={selected.is_default}>{t("settings.setDefault")}</button><button type="button" className="danger-text" onClick={() => void removeProfile(selected)}>{t("common.remove")}</button></div>}</div>
            <div className="profile-config-tabs" role="tablist" aria-label={t("settings.profileConfigurationTabs")}>
              <button type="button" role="tab" aria-selected={profileConfigTab === "basic"} className={profileConfigTab === "basic" ? "selected" : ""} onClick={() => setProfileConfigTab("basic")}>{t("settings.profileBasicTab")}</button>
              <button type="button" role="tab" aria-selected={profileConfigTab === "provider"} className={profileConfigTab === "provider" ? "selected" : ""} onClick={() => setProfileConfigTab("provider")}>{t("settings.profileProviderParametersTab")}</button>
              <button type="button" role="tab" aria-selected={profileConfigTab === "models"} className={profileConfigTab === "models" ? "selected" : ""} onClick={() => setProfileConfigTab("models")}>{t("settings.profileModelCapabilitiesTab")}</button>
            </div>
            {profileConfigTab === "basic" && <div className="profile-config-panel" role="tabpanel">
              {!selected && canManageModels && <label>{t("settings.modelConfigurationTemplate")}<span className="model-configuration-template-select-row"><select className="settings-select" aria-label={t("settings.modelConfigurationTemplate")} value={modelTemplateId} disabled={!modelConfigurationTemplatesLoaded || !reasoningTemplatesLoaded} onChange={(event) => {
                const template = modelConfigurationTemplates.find((item) => item.id === event.target.value);
                if (template) applyModelConfigurationTemplate(template);
                else createProfile();
              }}>
                <option value="">{t("settings.chooseModelConfigurationTemplate")}</option>
                {modelConfigurationTemplates.map((template) => <option key={template.id} value={template.id}>{preference === "en-US" ? template.nameEn : template.name}</option>)}
              </select>{canManageServiceSettings && <button type="button" className="model-configuration-template-manage" onClick={() => setModelConfigurationTemplateManagerOpen(true)}>{t("settings.manageModelTemplates")}</button>}</span><small>{t("settings.modelConfigurationTemplateHint")}</small></label>}
              {modelConfigurationTemplateManagerOpen && <ModelConfigurationTemplateManager
                templates={modelConfigurationTemplates.map(toModelConfigurationTemplateRecord)}
                reasoningTemplates={reasoningTemplates}
                onSave={saveModelConfigurationTemplates}
                onClose={() => setModelConfigurationTemplateManagerOpen(false)}
              />}
              <label>{t("settings.providerProtocol")}<select className="settings-select" aria-label={t("settings.providerProtocol")} value={provider} onChange={(event) => changeProvider(event.target.value as ModelProvider)}>{PROVIDER_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.value === "openai_compatible" ? t("settings.openAiCompatible") : option.value === "anthropic" ? t("settings.anthropic") : t("settings.gemini")}</option>)}</select><small>{providerPresentation.description}</small></label>
              <label>{t("settings.connectionName")}<input required value={name} onChange={(event) => { markFormEdited(); setName(event.target.value); }} placeholder="DeepSeek" /></label>
              <label>{t("settings.apiUrl")}<input aria-label={t("settings.apiUrl")} required={openAICompatible} type="url" value={baseUrl} onChange={(event) => { markFormEdited(); setBaseUrl(event.target.value); invalidateModelDiscovery(); }} placeholder={providerConfig.endpointPlaceholder} /><small>{providerPresentation.endpointHelp}</small></label>
              <label>{t("settings.apiKey")}<div className="api-key-control">
                <input type={apiKeyVisible ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { markFormEdited(); setApiKey(event.target.value); setApiKeyMasked(false); invalidateModelDiscovery(); }} placeholder={selected?.api_key_configured ? t("settings.enterReplacementKey") : providerPresentation.apiKeyPlaceholder} />
                <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyApiKey()} title={t("settings.copyApiKey")} aria-label={t("settings.copyApiKey")} disabled={!apiKey}>{apiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button>
                <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleApiKeyVisible()} title={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")} aria-label={apiKeyVisible ? t("settings.hideApiKey") : t("settings.showApiKey")}>{apiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
              </div></label>
              {modelConfigurationTemplates.find((item) => item.id === modelTemplateId)?.apiKeySignupUrl && <button type="button" className="model-api-key-signup" onClick={() => {
                const template = modelConfigurationTemplates.find((item) => item.id === modelTemplateId);
                if (template?.apiKeySignupUrl) void openApiKeySignup(template.apiKeySignupUrl);
              }}>{t("settings.applyApiKey")}<ExternalLink size={14} aria-hidden="true" /></button>}
              <label>{t("settings.connectionRoute")}<select className="settings-select" value={transportMode} onChange={(event) => { markFormEdited(); setTransportMode(event.target.value as TransportMode); invalidateModelDiscovery(); }}><option value="system">{t("settings.systemProxy")}</option><option value="direct">{t("settings.directConnection")}</option><option value="proxy">{t("settings.customProxy")}</option></select></label>
              {transportMode === "proxy" && <label>{t("settings.proxyUrl")}<input required type="url" value={proxyUrl} onChange={(event) => { markFormEdited(); setProxyUrl(event.target.value); invalidateModelDiscovery(); }} placeholder="http://127.0.0.1:7890" /></label>}
              {openAICompatible && <div className="model-field"><label>{t("settings.requestProtocol")}<select className="settings-select" aria-label={t("settings.requestProtocol")} value={requestProtocol} disabled={savingRequestProtocol || requestProtocolLocked} onChange={(event) => void changeRequestProtocol(event.target.value as RequestProtocol)}><option value="chat_completions">{t("settings.chatCompletions")}</option><option value="responses">{t("settings.responses")}</option></select></label><button type="button" onClick={() => void detectProtocol()} disabled={detectingProtocol || !canDetectProtocol || savingRequestProtocol || requestProtocolLocked} title={!hasApiKey ? t("settings.protocolProbeNeedsKey") : undefined}>{detectingProtocol ? t("settings.detectingProtocol") : t("settings.detectProtocol")}</button></div>}
              {openAICompatible && protocolProbe && <small className="model-field-note">{protocolProbe.outcome === "both" ? t("settings.protocolBoth") : t("settings.protocolSingle", { protocol: protocolProbe.protocol === "responses" ? t("settings.responses") : t("settings.chatCompletions") })}</small>}
              <div className="model-field"><label><span>{t("settings.modelList")}{catalogModelIds.length > 0 && <><span> </span><small className="model-list-count">{t("settings.cachedModels", { count: catalogModelIds.length })}</small></>}</span><span>{modelControl}</span></label>{catalogModelIds.includes(model) && <button type="button" className="model-remove" onClick={() => void removeModelId(model)} title={t("settings.removeModelFromList")} aria-label={t("settings.removeModel")}>{t("settings.removeModel")}</button>}<button type="button" onClick={() => void refreshModels()} disabled={refreshing || !canRefreshModels} title={t("settings.refreshHint")}>{refreshing ? t("settings.loadingModels") : t("settings.refresh")}</button></div>
              <div className="model-add-field"><label>{t("settings.addModelManually")}<input value={newModelId} onChange={(event) => setNewModelId(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void addModelId(); } }} placeholder={t("settings.enterModelIdExample")} /></label><button type="button" onClick={() => void addModelId()} disabled={!newModelId.trim()}>{t("settings.add")}</button></div>
              <small className="model-add-field-note">{t("settings.addModelManuallyHint")}</small>
              {error && <div className="form-error" role="alert">{error}</div>}
              <footer className="settings-save-footer"><button className="primary" disabled={saving || !canSaveConfiguration}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button></footer>
            </div>}
            {profileConfigTab === "provider" && <div className="profile-config-panel" role="tabpanel">
              <section className="supplier-model-parameter-config" aria-label={t("settings.profileProviderParametersTab")}>
                {provider === "anthropic" ? <>
                  <label className="supplier-temperature-support"><input type="checkbox" checked={false} disabled /><span>{t("settings.temperatureSupported")}</span></label>
                  <small className="temperature-range-hint">{t("settings.anthropicTemperatureUnavailable")}</small>
                </> : <>
                  <label className="supplier-temperature-support"><input type="checkbox" checked={modelParameterConfig.temperature_supported} onChange={(event) => changeModelParameterConfig("temperature_supported", event.target.checked)} /><span>{t("settings.temperatureSupported")}</span></label>
                  <div className="supplier-temperature-fields">
                    <label><span className="reasoning-levels-label">{t("settings.supplierDefaultTemperature")}</span><input type="number" min={modelParameterConfig.temperature_min} max={modelParameterConfig.temperature_max} step={modelParameterConfig.temperature_step} inputMode="decimal" value={profileTemperature} disabled={!modelParameterConfig.temperature_supported} onChange={(event) => setProfileTemperature(event.target.value)} /></label>
                    <label><span className="reasoning-levels-label">{t("settings.temperatureMinimum")}</span><input type="number" min="0" max="2" step="any" value={modelParameterConfig.temperature_min} onChange={(event) => changeModelParameterConfig("temperature_min", Number(event.target.value))} /></label>
                    <label><span className="reasoning-levels-label">{t("settings.temperatureMaximum")}</span><input type="number" min="0" max="2" step="any" value={modelParameterConfig.temperature_max} onChange={(event) => changeModelParameterConfig("temperature_max", Number(event.target.value))} /></label>
                    <label><span className="reasoning-levels-label">{t("settings.temperatureStep")}</span><input type="number" min="0.001" max="2" step="any" value={modelParameterConfig.temperature_step} onChange={(event) => changeModelParameterConfig("temperature_step", Number(event.target.value))} /></label>
                  </div>
                  <small className="temperature-range-hint">{t("settings.temperatureRangeHint")}</small>
                </>}
                <div className="reasoning-levels-field"><ReasoningLevelEditor
                  levels={currentReasoningLevels}
                  onChange={changeReasoningLevels}
                  sharedParameters={provider === "google_genai"
                    ? modelParameterConfig.shared_parameters || {}
                    : provider === "anthropic"
                      ? modelParameterConfig.anthropic_shared_parameters || {}
                      : undefined}
                  onSharedParametersChange={provider === "google_genai"
                    ? (sharedParameters) => changeModelParameterConfig("shared_parameters", sharedParameters)
                    : provider === "anthropic"
                      ? (sharedParameters) => changeModelParameterConfig("anthropic_shared_parameters", sharedParameters)
                      : undefined}
                  sharedParametersLabel={provider === "google_genai"
                    ? t("settings.sharedProviderParameters")
                    : provider === "anthropic"
                      ? t("settings.anthropicSharedParameters")
                      : undefined}
                  sharedParametersHint={provider === "google_genai"
                    ? t("settings.sharedProviderParametersHint")
                    : provider === "anthropic"
                      ? t("settings.anthropicSharedParametersHint")
                      : undefined}
                  onParameterValidityChange={setReasoningParametersValid}
                  templateActions={{
                    provider,
                    requestProtocol: provider === "openai_compatible" ? requestProtocol : "provider_native",
                    templates: reasoningTemplates,
                    canManageTemplates: canManageModels,
                    onImportTemplate: (template) => {
                      changeReasoningLevels(template.levels);
                      if (template.shared_parameters && template.provider === "google_genai") {
                        changeModelParameterConfig("shared_parameters", template.shared_parameters);
                      } else if (template.shared_parameters && template.provider === "anthropic") {
                        changeModelParameterConfig("anthropic_shared_parameters", template.shared_parameters);
                      }
                    },
                    onImportLevels: changeReasoningLevels,
                    onManageTemplates: () => { setReasoningTemplateSeedLevels(undefined); setReasoningTemplateManagerOpen(true); },
                    onSaveAsTemplate: () => { setReasoningTemplateSeedLevels(currentReasoningLevels); setReasoningTemplateManagerOpen(true); },
                  }}
                /></div>
                {reasoningTemplateManagerOpen && <ReasoningTemplateManager
                  provider={provider}
                  requestProtocol={requestProtocol}
                  initialLevels={reasoningTemplateSeedLevels}
                  initialName={reasoningTemplateSeedLevels !== undefined ? reasoningTemplateDefaultName : undefined}
                  onClose={() => {
                    setReasoningTemplateManagerOpen(false);
                    setReasoningTemplateSeedLevels(undefined);
                    void loadReasoningTemplates().then(setReasoningTemplates).catch(() => setReasoningTemplates([]));
                  }}
                />}
              </section>
              {!selected && <p className="model-field-note">{t("settings.saveBasicBeforeProviderParameters")}</p>}
              {error && <div className="form-error" role="alert">{error}</div>}
              <footer className="settings-save-footer"><button type="button" className="primary" disabled={!selected || savingProviderParameters || !reasoningParametersValid} onClick={() => void saveProviderParameters()}>{savingProviderParameters ? t("common.saving") : t("settings.saveProviderParameters")}</button></footer>
            </div>}
            {profileConfigTab === "models" && <div className="profile-config-panel" role="tabpanel">
              {error && <div className="form-error" role="alert">{error}</div>}
              {selected && (!catalogLoading || catalogModelIds.length > 0) && <ModelCapabilityEditor profileId={selected.id} defaultModelId={model} modelIds={capabilityModelIds} capabilities={catalog?.capabilities || []} parameterConfig={modelParameterConfig} requestProtocol={selected.provider === "openai_compatible" ? requestProtocol : "provider_native"} profileTemperature={Number(profileTemperature) || 0} syncToken={catalogSyncToken} onCapabilitySaved={(capability) => { applyCapability(capability); onModelCapabilitySaved?.(selected.id, capability); }} onSaved={onSaved} />}
            </div>}
          </form> : <section className="profile-form" aria-label={t("settings.availableModels")}>
            <div className="form-heading"><div><span className="eyebrow">{t("settings.models")}</span><h2>{selected?.name || t("settings.models")}</h2></div></div>
            <p>{t("settings.availableModelsDescription")}</p>
            {selected && <><label>{t("settings.connectionName")}<input value={selected.name} readOnly /></label><label>{t("settings.modelList")}<select className="settings-select" value={model} disabled={!catalogModelIds.length} onChange={(event) => setModel(event.target.value)}>{catalogModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label></>}
          </section>}
        </div>
      </section> : section === "codeVideo" && !IS_WEB_MODE ? <CodeVideoSettings project={project} /> : section === "skills" ? <SkillSettings project={project} canManageGlobal={canManageServiceSettings} /> : section === "agents" ? <AgentSettings project={project} canManageGlobal={canManageServiceSettings} /> : section === "components" && !IS_WEB_MODE ? <ComponentSettings /> : section === "tools" && !IS_WEB_MODE ? <ToolSettings project={project} canManageGlobal={canManageServiceSettings} /> : section === "schedules" ? <ScheduleSettings project={project} onOpenConversation={onOpenConversation} /> : section === "mcp" ? <McpSettings project={project} canManageGlobal={canManageServiceSettings} /> : section === "updates" ? (IS_WEB_MODE ? <WebVersionSettings admin={isWebAdmin} /> : <UpdateSettings initialUpdate={startupUpdate} updateReady={updateReady} />) : section === "audio" ? <AudioTranscriptionSettings /> : section === "video" ? <VideoUnderstandingSettings /> : section === "ocr" ? <OcrSettings /> : section === "imageGeneration" ? <ImageGenerationSettings /> : section === "videoGeneration" ? <VideoGenerationAdminSettings /> : section === "podcastGeneration" ? <PodcastGenerationSettings /> : section === "context" ? <section className="settings-page context-settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.context")}</h1><p>{t("settings.contextDescription")}</p></div></header>
        <form className="context-settings-form" onSubmit={saveContextSettings}>
          <label>{t("settings.autoCompactThreshold")}<input type="number" min="1" max="99" step="1" inputMode="numeric" value={autoCompactThreshold} onChange={(event) => setAutoCompactThreshold(event.target.value)} disabled={contextSettingsLoading} /><small>{t("settings.compactThresholdHint")}</small></label>
          <label>{t("settings.officeDocumentMaxSize")}<input type="number" min="20" max="100" step="1" inputMode="numeric" value={officeDocumentMaxSize} onChange={(event) => setOfficeDocumentMaxSize(event.target.value)} disabled={contextSettingsLoading} /><small>{t("settings.officeDocumentMaxSizeHint")}</small></label>
          {contextSettingsError && <div className="form-error" role="alert">{contextSettingsError}</div>}
          <footer className="settings-save-footer"><button className="primary" disabled={contextSettingsLoading || contextSettingsSaving}>{contextSettingsSaving ? t("common.saving") : t("settings.saveContext")}</button></footer>
        </form>
      </section> : section === "web" ? <section className="settings-page web-settings-page">
        <header className="settings-page-header"><div><span className="eyebrow">{t("settings.preferences")}</span><h1>{t("settings.web")}</h1><p>{t("settings.webDescription")}</p></div></header>
        <div className="web-settings-form">
          {(!IS_WEB_MODE || isWebAdmin) && <section className="appearance-section web-settings-section" aria-labelledby="publication-origin-heading">
            <h2 id="publication-origin-heading">{t("settings.publishingOrigin")}</h2>
            <p className="web-settings-section-description">{t("settings.publishingOriginDescription")}</p>
            <form noValidate onSubmit={savePublicationSettings}>
              <label>{t("settings.publishingMode")}<select className="settings-select" value={publicationSettings.mode} onChange={(event) => setPublicationSettings((current) => ({ ...current, mode: event.target.value as WebPublicationSettings["mode"], base_url: event.target.value === "local" ? "" : current.base_url }))} disabled={publicationSettingsLoading || publicationSettingsSaving}><option value="local">{t("settings.publishingModeLocal")}</option><option value="ip">{t("settings.publishingModeIp")}</option><option value="domain">{t("settings.publishingModeDomain")}</option></select></label>
              {publicationSettings.mode === "ip" && <label>{t("settings.publishingDetectedIp")}<select className="settings-select" value="" onChange={(event) => { const address = event.target.value; if (address) setPublicationSettings((current) => ({ ...current, base_url: `http://${address}` })); }} disabled={publicationSettingsLoading || publicationSettingsSaving || publicationAddresses.length === 0}><option value="">{publicationAddresses.length ? t("settings.publishingChooseIp") : t("settings.publishingNoDetectedIp")}</option>{publicationAddresses.map((item) => <option key={`${item.interface}-${item.address}`} value={item.address}>{item.address} ({item.interface})</option>)}</select>{publicationAddressesError && <small role="status">{t("settings.publishingIpDetectionFailed")}</small>}</label>}
              {publicationSettings.mode !== "local" && <label>{t(publicationSettings.mode === "ip" ? "settings.publishingIpOrigin" : "settings.publishingDomainOrigin")}{publicationSettings.mode === "ip" ? <span className="web-publication-ip-control"><input aria-label={t("settings.publishingIpOrigin")} value={publicationSettings.base_url} onChange={(event) => setPublicationSettings((current) => ({ ...current, base_url: event.target.value }))} placeholder="http://192.168.1.3" disabled={publicationSettingsLoading || publicationSettingsSaving} /><span>{t("settings.publishingDefaultPort")}</span></span> : <input aria-label={t("settings.publishingDomainOrigin")} value={publicationSettings.base_url} onChange={(event) => setPublicationSettings((current) => ({ ...current, base_url: event.target.value }))} placeholder="https://pages.example.com" disabled={publicationSettingsLoading || publicationSettingsSaving} />}<small>{t(publicationSettings.mode === "ip" ? "settings.publishingIpHint" : "settings.publishingDomainHint")}</small></label>}
              {publicationSettingsError && <div className="form-error" role="alert">{publicationSettingsError}</div>}
              <footer className="settings-save-footer"><button className="primary" disabled={publicationSettingsLoading || publicationSettingsSaving}>{publicationSettingsSaving ? t("common.saving") : t("settings.savePublishingOrigin")}</button></footer>
            </form>
            <div className="publisher-service-status" aria-live="polite">
              <h3>{t("settings.publisherService")}</h3>
              {publisherStatus && <p>{t(publisherStatus.state === "running" ? "settings.publisherStateRunning" : publisherStatus.state === "stopped" ? "settings.publisherStateStopped" : "settings.publisherStateError")}{publisherStatus.pid ? ` · PID ${publisherStatus.pid}` : ""} · {t("settings.publisherPort", { port: publisherStatus.port })}{publisherStatus.public_listener ? ` · ${publisherStatus.public_listener}` : ""}</p>}
              {publisherError && <div className="form-error" role="alert">{publisherError}</div>}
              <button type="button" className="primary" disabled={publisherRestarting} onClick={() => { setPublisherRestarting(true); setPublisherError(null); void api.restartPublisherService().then((status) => setPublisherStatus(status)).catch((reason) => setPublisherError((reason as Error).message)).finally(() => setPublisherRestarting(false)); }}>{publisherRestarting ? t("settings.publisherRestarting") : t("settings.publisherRestart")}</button>
            </div>
          </section>}
          <section className="appearance-section web-settings-section" aria-labelledby="web-preview-heading">
            <h2 id="web-preview-heading">{t("settings.webPreview")}</h2>
            <p className="web-settings-section-description">{t("settings.webPreviewDescription")}</p>
            <form noValidate onSubmit={saveWebPreviewSettings}>
              <label>{t("settings.defaultWebAddress")}<input aria-label={t("settings.defaultWebAddress")} required type="url" value={defaultWebUrl} onChange={(event) => setDefaultWebUrl(event.target.value)} disabled={applicationSettingsLoading} placeholder="https://www.deepseek.com/" /><small>{t("settings.webAddressHint")}</small></label>
              {applicationSettingsError && <div className="form-error" role="alert">{applicationSettingsError}</div>}
              <footer className="settings-save-footer"><button className="primary" disabled={applicationSettingsLoading || applicationSettingsSaving}>{applicationSettingsSaving ? t("common.saving") : t("settings.saveWebPreview")}</button></footer>
            </form>
          </section>
          <section className="appearance-section web-settings-section" aria-labelledby="web-access-heading">
            <h2 id="web-access-heading">{t("settings.webAccess")}</h2>
            <p className="web-settings-section-description">{t("settings.webAccessDescription")}</p>
            <form noValidate onSubmit={saveWebAccessSettings}>
             <div className="web-access-group">
              <h3>{t("settings.webProviderCredentials")}</h3>
              <p className="web-access-group-hint">{t("settings.webProviderCredentialsHint")}</p>
              <div className="web-provider-key-row web-provider-duckduckgo-row">
               <strong>DuckDuckGo</strong>
               <small>{t("settings.webProviderNoApi")}</small>
               <button type="button" className="web-provider-link" onClick={() => void openSearchProviderSite("https://duckduckgo.com/")}><ExternalLink size={16} aria-hidden="true" />{t("settings.duckduckgoHomepage")}</button>
              </div>
              <div className="web-provider-credential">
               <span>{t("settings.tavilyApiKey")}</span>
               <div className="web-provider-api-row">
                <div className={`api-key-control${tavilyApiKeyConfigured ? " has-clear-action" : ""}`}>
                 <input type={tavilyApiKeyVisible ? "text" : "password"} autoComplete="new-password" aria-label={t("settings.tavilyApiKey")} value={tavilyApiKey} onFocus={beginTavilyApiKeyEdit} onBlur={restoreTavilyApiKeyMask} onChange={(event) => { setTavilyApiKey(event.target.value); setTavilyApiKeyMasked(false); setClearTavilyApiKey(false); }} placeholder={t("settings.tavilyApiKeyPlaceholder")} disabled={webSettingsLoading || webSettingsSaving} />
                 <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyTavilyApiKey()} title={t("settings.copyTavilyApiKey")} aria-label={t("settings.copyTavilyApiKey")} disabled={!tavilyApiKey || webSettingsLoading || webSettingsSaving}>{tavilyApiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button>
                 <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleTavilyApiKeyVisible()} title={tavilyApiKeyVisible ? t("settings.hideTavilyApiKey") : t("settings.showTavilyApiKey")} aria-label={t(tavilyApiKeyVisible ? "settings.hideTavilyApiKey" : "settings.showTavilyApiKey")} disabled={webSettingsLoading || webSettingsSaving}>{tavilyApiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
                 {tavilyApiKeyConfigured && <button type="button" className="api-key-clear" onMouseDown={(event) => event.preventDefault()} onClick={() => setClearTavilyApiKey((current) => { const next = !current; if (next) { setTavilyApiKey(""); setTavilyApiKeyMasked(false); setTavilyApiKeyVisible(false); } else { setTavilyApiKey(apiKeyMask(tavilyApiKeyLength)); setTavilyApiKeyMasked(true); } return next; })} title={clearTavilyApiKey ? t("settings.undoClearTavilyKey") : t("settings.clearTavilyKey")} aria-label={clearTavilyApiKey ? t("settings.undoClearTavilyKey") : t("settings.clearTavilyKey")} disabled={webSettingsLoading || webSettingsSaving}>{clearTavilyApiKey ? <Undo2 size={16} aria-hidden="true" /> : <Trash2 size={16} aria-hidden="true" />}</button>}
                </div>
                <button type="button" className="web-provider-link" onClick={() => void openSearchProviderSite("https://app.tavily.com/sign-in")}><ExternalLink size={16} aria-hidden="true" />{t("settings.tavilySignup")}</button>
               </div>
               <small>{t("settings.tavilyApiKeyHint")}</small>
              </div>
              <div className="web-provider-credential">
               <span>{t("settings.deepseekApiKey")}</span>
               <div className="web-provider-api-row">
                <div className={`api-key-control${deepseekApiKeyConfigured ? " has-clear-action" : ""}`}>
                 <input type={deepseekApiKeyVisible ? "text" : "password"} autoComplete="new-password" aria-label={t("settings.deepseekApiKey")} value={deepseekApiKey} onFocus={beginDeepseekApiKeyEdit} onBlur={restoreDeepseekApiKeyMask} onChange={(event) => { setDeepseekApiKey(event.target.value); setDeepseekApiKeyMasked(false); setClearDeepseekApiKey(false); }} placeholder={t("settings.deepseekApiKeyPlaceholder")} disabled={webSettingsLoading || webSettingsSaving} />
                 <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyDeepseekApiKey()} title={t("settings.copyDeepseekApiKey")} aria-label={t("settings.copyDeepseekApiKey")} disabled={!deepseekApiKey || webSettingsLoading || webSettingsSaving}>{deepseekApiKeyCopied ? <Check size={16} /> : <Copy size={16} />}</button>
                 <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleDeepseekApiKeyVisible()} title={deepseekApiKeyVisible ? t("settings.hideDeepseekApiKey") : t("settings.showDeepseekApiKey")} aria-label={t(deepseekApiKeyVisible ? "settings.hideDeepseekApiKey" : "settings.showDeepseekApiKey")} disabled={webSettingsLoading || webSettingsSaving}>{deepseekApiKeyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
                 {deepseekApiKeyConfigured && <button type="button" className="api-key-clear" onMouseDown={(event) => event.preventDefault()} onClick={() => setClearDeepseekApiKey((current) => { const next = !current; if (next) { setDeepseekApiKey(""); setDeepseekApiKeyMasked(false); setDeepseekApiKeyVisible(false); } else { setDeepseekApiKey(apiKeyMask(deepseekApiKeyLength)); setDeepseekApiKeyMasked(true); } return next; })} title={t(clearDeepseekApiKey ? "settings.undoClearDeepseekKey" : "settings.clearDeepseekKey")} aria-label={t(clearDeepseekApiKey ? "settings.undoClearDeepseekKey" : "settings.clearDeepseekKey")} disabled={webSettingsLoading || webSettingsSaving}>{clearDeepseekApiKey ? <Undo2 size={16} aria-hidden="true" /> : <Trash2 size={16} aria-hidden="true" />}</button>}
                </div>
                <button type="button" className="web-provider-link" onClick={() => void openSearchProviderSite("https://platform.deepseek.com/api_keys")}><ExternalLink size={16} aria-hidden="true" />{t("settings.deepseekSignup")}</button>
               </div>
               <small>{t("settings.deepseekApiKeyHint")}</small>
              </div>
              <footer className="settings-save-footer"><button type="button" className="primary" onClick={() => void saveWebApiSettings()} disabled={webSettingsLoading || webSettingsSaving}>{webSettingsSaving ? t("common.saving") : t("settings.saveWebApiKeys")}</button></footer>
             </div>
             <div className="web-access-group">
              <h3>{t("settings.webSearchConfiguration")}</h3>
              <div className="web-provider-field"><label>{t("settings.webSearchProvider")}<select className="settings-select" aria-label={t("settings.webSearchProvider")} value={webSearchProvider} onChange={(event) => setWebSearchProvider(event.target.value as WebSearchProvider)} disabled={webSettingsLoading}><option value="duckduckgo">DuckDuckGo</option><option value="tavily">Tavily</option><option value="deepseek">DeepSeek</option></select><small>{t("settings.webSearchProviderHint")}</small></label></div>
              <label>{t("settings.webSearchMaxCalls")}<input aria-label={t("settings.webSearchMaxCalls")} required type="number" min="1" max="50" step="1" inputMode="numeric" value={webSearchMaxCalls} onChange={(event) => setWebSearchMaxCalls(event.target.value)} disabled={webSettingsLoading} /><small>{t("settings.webSearchLimitHint")}</small></label>
              <p className="secret-note">{t("settings.webSearchPrivacyNotice", { provider: webSearchProvider === "tavily" ? "Tavily" : webSearchProvider === "deepseek" ? "DeepSeek" : "DuckDuckGo" })}</p>
              <footer className="settings-save-footer"><button className="primary" disabled={webSettingsLoading || webSettingsSaving}>{webSettingsSaving ? t("common.saving") : t("settings.saveWebAccess")}</button></footer>
             </div>
             <div className="web-access-group">
              <h3>{t("settings.webResearchProvider")}</h3>
              <p className="web-settings-section-description">{t("settings.webResearchProviderHint")}</p>
             </div>
             {webSettingsError && <div className="form-error" role="alert">{webSettingsError}</div>}
            </form>
          </section>
          <section className="appearance-section web-settings-section" aria-labelledby="web-defaults-heading">
             <h2 id="web-defaults-heading">{t("settings.webDefaults")}</h2>
             <p className="web-settings-section-description">{t("settings.webDefaultsDescription")}</p>
             <div className="web-defaults-list">
               <div className="web-default-row">
                 <div><strong>{t("chat.networkModeSearch")}</strong><small>{t("chat.networkModeSearchDescription")}</small></div>
                 <button type="button" className={`settings-toggle${webCapabilityDefaults.webSearchEnabled ? " enabled" : ""}`} role="switch" aria-checked={webCapabilityDefaults.webSearchEnabled} aria-label={t("settings.webDefaultsSearch")} title={t("settings.webDefaultsSearch")} onClick={() => onWebCapabilityDefaultsChange({ ...webCapabilityDefaults, webSearchEnabled: !webCapabilityDefaults.webSearchEnabled })}><span /></button>
               </div>
               <div className="web-default-row">
                 <div><strong>{t("chat.networkModeResearch")}</strong><small>{t("chat.networkModeResearchDescription")}</small></div>
                 <button type="button" className={`settings-toggle${webCapabilityDefaults.webResearchEnabled ? " enabled" : ""}`} role="switch" aria-checked={webCapabilityDefaults.webResearchEnabled} aria-label={t("settings.webDefaultsResearch")} title={t("settings.webDefaultsResearch")} onClick={() => onWebCapabilityDefaultsChange({ ...webCapabilityDefaults, webResearchEnabled: !webCapabilityDefaults.webResearchEnabled })}><span /></button>
               </div>
             </div>
             <p className="secret-note">{t("settings.webDefaultsSaved")}</p>
          </section>
        </div>
      </section> : section === "im" && !IS_WEB_MODE ? <ImSettings /> : section === "environment" ? <section className="settings-page environment-settings-page">
        {/* 暂时隐藏的管理页：导航和 section 入口均已关闭。保留此代码是有意的，后续整理设置页时不要误恢复，重新启用前需评估变量引用和删除风险。 */}
        <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.environment")}</h1><p>{t("settings.environmentDescription")}</p></div></header>
        <div className="environment-settings-form">
          <section className="appearance-section web-settings-section" aria-labelledby="environment-managed-heading">
            <h2 id="environment-managed-heading">{t("settings.managedEnvironmentVariables")}</h2>
            <p className="web-settings-section-description">{t("settings.environmentStorageHint")}</p>
            {environmentSettingsLoading ? <p className="environment-status">{t("settings.loadingEnvironment")}</p> : environmentVariables.length ? <div className="environment-variable-list">
              <div className="environment-variable-head" aria-hidden="true"><span>{t("settings.environmentVariableListName")}</span><span>{t("settings.environmentVariableListValue")}</span></div>
              {environmentVariables.map((variable) => {
                const valueVisible = Object.hasOwn(revealedEnvironmentValues, variable.name);
                const value = valueVisible ? revealedEnvironmentValues[variable.name] : apiKeyMask(variable.value_length);
                const valueLoading = Boolean(environmentValueLoading[variable.name]);
                return <div className="environment-variable-row" key={variable.name}>
                  <input className="environment-variable-name" aria-label={t("settings.environmentVariableNameFor", { name: variable.name })} value={variable.name} readOnly />
                  <div className="environment-variable-value api-key-control has-clear-action"><input aria-label={t("settings.environmentVariableValueFor", { name: variable.name })} type={valueVisible ? "text" : "password"} value={value} readOnly /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyEnvironmentVariableValue(variable.name)} disabled={valueLoading || environmentSettingsSaving} title={t("settings.copyEnvironmentVariableValue", { name: variable.name })} aria-label={t("settings.copyEnvironmentVariableValue", { name: variable.name })}>{environmentValueCopied === variable.name ? <Check size={16} /> : <Copy size={16} />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void toggleEnvironmentVariableVisible(variable.name)} disabled={valueLoading || environmentSettingsSaving} title={valueVisible ? t("settings.hideEnvironmentVariableValue", { name: variable.name }) : t("settings.showEnvironmentVariableValue", { name: variable.name })} aria-label={valueVisible ? t("settings.hideEnvironmentVariableValue", { name: variable.name }) : t("settings.showEnvironmentVariableValue", { name: variable.name })}>{valueVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button><button type="button" className="api-key-clear" onMouseDown={(event) => event.preventDefault()} onClick={() => void clearEnvironmentVariable(variable.name)} disabled={environmentSettingsSaving} title={t("settings.deleteEnvironmentVariable", { name: variable.name })} aria-label={t("settings.deleteEnvironmentVariable", { name: variable.name })}><Trash2 size={16} /></button></div>
                </div>;
              })}
            </div> : <p className="environment-status">{t("settings.noEnvironmentVariables")}</p>}
          </section>
          <section className="appearance-section web-settings-section" aria-labelledby="environment-add-heading">
            <h2 id="environment-add-heading">{t("settings.addEnvironmentVariable")}</h2>
            <form noValidate onSubmit={saveEnvironmentSettings}>
              <label>{t("settings.environmentVariableName")}<input aria-label={t("settings.environmentVariableName")} value={environmentName} onChange={(event) => setEnvironmentName(event.target.value)} placeholder="MCP_TOKEN" disabled={environmentSettingsLoading || environmentSettingsSaving} /><small>{t("settings.environmentVariableNameHint")}</small></label>
              <label>{t("settings.environmentVariableValue")}<input aria-label={t("settings.environmentVariableValue")} type="password" autoComplete="new-password" value={environmentValue} onChange={(event) => setEnvironmentValue(event.target.value)} placeholder={t("settings.environmentVariableValuePlaceholder")} disabled={environmentSettingsLoading || environmentSettingsSaving} /><small>{t("settings.environmentVariableValueHint")}</small></label>
              {environmentSettingsError && <div className="form-error" role="alert">{environmentSettingsError}</div>}
              <footer className="settings-save-footer"><button className="primary" disabled={environmentSettingsLoading || environmentSettingsSaving || !environmentName.trim()}>{environmentSettingsSaving ? t("common.saving") : t("settings.saveEnvironmentVariable")}</button></footer>
            </form>
          </section>
        </div>
      </section> : section === "permissions" ? <section className="settings-page permissions-page">
        <header className="settings-page-header"><div><span className="eyebrow">{t("settings.accessControl")}</span><h1>{t("settings.permissions")}</h1><p>{t("settings.permissionsDescription")}</p></div></header>
        <section className="permission-section" aria-labelledby="permission-project-heading">
          <div className="permission-section-heading"><div><h2 id="permission-project-heading">{t("settings.currentDirectoryPolicy")}</h2><p>{project ? <><strong>{project.display_name}</strong><span className="permission-project-path">{project.canonical_path}</span><small className="permission-project-note">{t("settings.sharedProjectPolicy")}</small></> : t("settings.openProjectPermissions")}</p></div></div>
          {permissionPolicyLoading && <p className="permission-status">{t("settings.loadingProjectPolicy")}</p>}
          {!permissionPolicyLoading && project && permissionPolicy && <div className="permission-policy-form">
            <div className="permission-presets" role="radiogroup" aria-label={t("settings.currentDirectoryPolicy")}>
              {PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`permission-preset${currentProjectPermissionPreset === preset.id ? " selected" : ""}`} onClick={() => void saveProjectPermissionPreset(preset.id)} role="radio" aria-checked={currentProjectPermissionPreset === preset.id} disabled={permissionPolicySaving}>
                <span className="permission-preset-title">{permissionTitle(preset.id)}</span><small>{permissionDetail(preset.id)}</small>
              </button>)}
            </div>
            <p className="permission-warning">{t("settings.permissionWarning")}</p>
            {permissionPolicyError && <div className="form-error" role="alert">{permissionPolicyError}</div>}
          </div>}
          {!permissionPolicyLoading && !project && <p className="permission-status">{t("settings.projectPermissionsAfterOpen")}</p>}
        </section>
      </section> : <section className="settings-page appearance-page">
        <header className="settings-page-header"><div><span className="eyebrow">{t("settings.preferences")}</span><h1>{t("settings.appearance")}</h1><p>{t("settings.appearanceDescription")}</p></div></header>
        <section className="appearance-section" aria-labelledby="language-heading"><h2 id="language-heading">{t("settings.language")}</h2><select className="settings-select" aria-label={t("settings.languagePreference")} value={preference} onChange={(event) => setPreference(event.target.value as LocalePreference)}>
          <option value="system">{t("settings.languageSystem")}</option>
          {SUPPORTED_LOCALES.map((locale) => <option key={locale} value={locale}>{localeLabels[locale]} ({locale})</option>)}
        </select></section>
        <section className="appearance-section" aria-labelledby="theme-heading"><h2 id="theme-heading">{t("settings.theme")}</h2><div className="appearance-options appearance-options-theme" role="radiogroup" aria-label={t("settings.themePreference")}>
          <button type="button" className={theme === "system" ? "selected" : ""} onClick={() => onThemeChange("system")} role="radio" aria-checked={theme === "system"}><Monitor size={18} /><span>{t("settings.followSystem")}<small>{t("settings.currently", { theme: resolvedTheme === "dark" ? t("settings.dark") : t("settings.light") })}</small></span></button>
          <button type="button" className={theme === "dark" ? "selected" : ""} onClick={() => onThemeChange("dark")} role="radio" aria-checked={theme === "dark"}><Moon size={18} /><span>{t("settings.dark")}<small>{t("settings.darkWorkspace")}</small></span></button>
          <button type="button" className={theme === "light" ? "selected" : ""} onClick={() => onThemeChange("light")} role="radio" aria-checked={theme === "light"}><Sun size={18} /><span>{t("settings.light")}<small>{t("settings.lightWorkspace")}</small></span></button>
        </div></section>
        <section className="appearance-section" aria-labelledby="density-heading"><h2 id="density-heading">{t("settings.chatDensity")}</h2><div className="appearance-options appearance-options-density" role="radiogroup" aria-label={t("settings.chatDensityPreference")}>
          <button type="button" className={chatDensity === "standard" ? "selected" : ""} onClick={() => onChatDensityChange("standard")} role="radio" aria-checked={chatDensity === "standard"}><Rows3 size={18} /><span>{t("settings.chatDensityStandard")}<small>{t("settings.chatDensityStandardHint")}</small></span></button>
          <button type="button" className={chatDensity === "compact" ? "selected" : ""} onClick={() => onChatDensityChange("compact")} role="radio" aria-checked={chatDensity === "compact"}><ListCollapse size={18} /><span>{t("settings.chatDensityCompact")}<small>{t("settings.chatDensityCompactHint")}</small></span></button>
        </div></section>
        <section className="appearance-section" aria-labelledby="image-preview-mode-heading"><h2 id="image-preview-mode-heading">{t("settings.imagePreviewMode")}</h2><div className="appearance-options appearance-options-density" role="radiogroup" aria-label={t("settings.imagePreviewMode")}>
          <button type="button" className={imagePreviewMode === "modal" ? "selected" : ""} onClick={() => onImagePreviewModeChange("modal")} role="radio" aria-checked={imagePreviewMode === "modal"}><Image size={18} /><span>{t("settings.imagePreviewModal")}<small>{t("settings.imagePreviewModalHint")}</small></span></button>
          <button type="button" className={imagePreviewMode === "panel" ? "selected" : ""} onClick={() => onImagePreviewModeChange("panel")} role="radio" aria-checked={imagePreviewMode === "panel"}><PanelRightOpen size={18} /><span>{t("settings.imagePreviewPanel")}<small>{t("settings.imagePreviewPanelHint")}</small></span></button>
        </div></section>
        <section className="appearance-section accent-section" aria-labelledby="accent-heading">
          <h2 id="accent-heading">{t("settings.accentColor")}</h2>
          <div className="accent-swatches" role="radiogroup" aria-label={t("settings.accentColor")}>
            <button type="button" className={`accent-swatch${accent === "mono" ? " selected" : ""}`} onClick={() => onAccentChange("mono")} role="radio" aria-checked={accent === "mono"}>
              <span className="accent-dot" style={{ background: "#9ca3af" }} />
              <span className="accent-swatch-label">{t("settings.mono")}<small>{t("settings.grayscaleDefault")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "neutral" ? " selected" : ""}`} onClick={() => onAccentChange("neutral")} role="radio" aria-checked={accent === "neutral"}>
              <span className="accent-dot" style={{ background: "#5b8de8" }} />
              <span className="accent-swatch-label">{t("settings.neutral")}<small>{t("settings.blue")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "teal" ? " selected" : ""}`} onClick={() => onAccentChange("teal")} role="radio" aria-checked={accent === "teal"}>
              <span className="accent-dot" style={{ background: "#2dd4bf" }} />
              <span className="accent-swatch-label">{t("settings.teal")}<small>{t("settings.cyan")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "green" ? " selected" : ""}`} onClick={() => onAccentChange("green")} role="radio" aria-checked={accent === "green"}>
              <span className="accent-dot" style={{ background: "#b6e85b" }} />
              <span className="accent-swatch-label">{t("settings.green")}<small>{t("settings.original")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "rose" ? " selected" : ""}`} onClick={() => onAccentChange("rose")} role="radio" aria-checked={accent === "rose"}>
              <span className="accent-dot" style={{ background: "#fb7185" }} />
              <span className="accent-swatch-label">{t("settings.rose")}<small>{t("settings.pink")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "purple" ? " selected" : ""}`} onClick={() => onAccentChange("purple")} role="radio" aria-checked={accent === "purple"}>
              <span className="accent-dot" style={{ background: "#a78bfa" }} />
              <span className="accent-swatch-label">{t("settings.purple")}<small>{t("settings.violet")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "coral" ? " selected" : ""}`} onClick={() => onAccentChange("coral")} role="radio" aria-checked={accent === "coral"}>
              <span className="accent-dot" style={{ background: "#1d6f8a" }} />
              <span className="accent-swatch-label">{t("settings.coral")}<small>{t("settings.blue")}</small></span>
            </button>
            <button type="button" className={`accent-swatch${accent === "warm" ? " selected" : ""}`} onClick={() => onAccentChange("warm")} role="radio" aria-checked={accent === "warm"}>
              <span className="accent-dot" style={{ background: "#f59e0b" }} />
              <span className="accent-swatch-label">{t("settings.warm")}<small>{t("settings.amber")}</small></span>
            </button>
          </div>
        </section>
        {!IS_WEB_MODE && canManageServiceSettings && <section className="appearance-section" aria-labelledby="run-completion-voice-reminder-heading">
          <h2 id="run-completion-voice-reminder-heading">{t("settings.runCompletionVoiceReminderHeading")}</h2>
          <p className="web-settings-section-description">{t("settings.runCompletionVoiceReminderDescription")}</p>
          <form noValidate onSubmit={saveRunCompletionVoiceReminder}>
            <div className="run-completion-reminder-setting"><span>{t("settings.runCompletionVoiceReminder")}</span><button type="button" className={`settings-toggle${enableRunCompletionVoiceReminder ? " enabled" : ""}`} role="switch" aria-checked={enableRunCompletionVoiceReminder} aria-label={t("settings.runCompletionVoiceReminder")} onClick={() => setEnableRunCompletionVoiceReminder((enabled) => !enabled)} disabled={applicationSettingsLoading || applicationSettingsSaving}><span /></button></div>
            <label htmlFor="run-completion-voice-reminder-text-zh">{t("settings.runCompletionVoiceReminderTextZh")}</label>
            <textarea id="run-completion-voice-reminder-text-zh" className="run-completion-voice-text" rows={2} maxLength={200} required aria-describedby="run-completion-voice-reminder-text-hint" value={runCompletionVoiceReminderTextZh} onChange={(event) => setRunCompletionVoiceReminderTextZh(event.target.value)} disabled={applicationSettingsLoading || applicationSettingsSaving} />
            <label htmlFor="run-completion-voice-reminder-text-en">{t("settings.runCompletionVoiceReminderTextEn")}</label>
            <textarea id="run-completion-voice-reminder-text-en" className="run-completion-voice-text" rows={2} maxLength={200} required aria-describedby="run-completion-voice-reminder-text-hint" value={runCompletionVoiceReminderTextEn} onChange={(event) => setRunCompletionVoiceReminderTextEn(event.target.value)} disabled={applicationSettingsLoading || applicationSettingsSaving} />
            <small id="run-completion-voice-reminder-text-hint">{t("settings.runCompletionVoiceReminderTextHint")}</small>
            {applicationSettingsError && <div className="form-error" role="alert">{applicationSettingsError}</div>}
            <footer className="settings-save-footer"><button className="primary" disabled={applicationSettingsLoading || applicationSettingsSaving}>{applicationSettingsSaving ? t("common.saving") : t("settings.saveRunCompletionVoiceReminder")}</button></footer>
          </form>
          <div className="run-completion-reminder-maintenance">
            <div className="run-completion-reminder-maintenance-copy">
              <strong>{t("settings.runCompletionReminderBadges")}</strong>
              <span aria-live="polite">
                {unreadRunReminderCount > 0
                  ? t("settings.runCompletionReminderBadgesActive", { count: unreadRunReminderCount })
                  : t("settings.runCompletionReminderBadgesEmpty")}
              </span>
            </div>
            <button
              type="button"
              className="secondary run-completion-reminder-clear-button"
              disabled={unreadRunReminderCount === 0}
              onClick={onClearUnreadRunReminders}
            >
              <Trash2 size={15} aria-hidden="true" />
              <span>
                {unreadRunReminderCount > 0
                  ? t("settings.clearUnreadRunReminders", { count: unreadRunReminderCount })
                  : t("settings.noUnreadRunReminders")}
              </span>
            </button>
          </div>
        </section>}
      </section>}
    </section>
  </main>;
}
