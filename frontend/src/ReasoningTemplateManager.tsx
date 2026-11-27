import { useEffect, useRef, useState } from "react";
import { CopyPlus, Download, Pencil, Plus, RotateCcw, Trash2, Upload, X } from "lucide-react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { api, type ModelProvider, type ReasoningLevelOption, type RequestProtocol } from "./api";
import { ModalShell } from "./Modal";
import { IS_WEB_MODE, PRODUCT_SLUG } from "./product";
import { ReasoningLevelEditor } from "./ReasoningLevelEditor";
import { useI18n } from "./i18n";

export type ReasoningTemplate = {
  id: string;
  name: string;
  provider: ModelProvider;
  request_protocol: RequestProtocol;
  levels: ReasoningLevelOption[];
  shared_parameters?: Record<string, unknown>;
  is_builtin?: boolean;
  builtin_modified?: boolean;
};

export const BUILT_IN_TEMPLATE_NAME_KEYS = {
  "builtin-deepseek-chat-completions": "settings.builtinDeepseekChatTemplate",
  "builtin-deepseek-responses": "settings.builtinDeepseekResponsesTemplate",
  "builtin-gpt-chat-completions": "settings.builtinGptChatTemplate",
  "builtin-gpt-responses": "settings.builtinGptResponsesTemplate",
  "builtin-gemini": "settings.builtinGeminiTemplate",
  "builtin-claude": "settings.builtinClaudeTemplate",
} as const;

export function isBuiltInReasoningTemplate(template: ReasoningTemplate) {
  return template.is_builtin === true;
}

type ReasoningTemplateManagerProps = {
  provider: ModelProvider;
  requestProtocol: RequestProtocol;
  initialLevels?: ReasoningLevelOption[];
  initialName?: string;
  onClose: () => void;
};

const TEMPLATE_STORAGE_KEY = PRODUCT_SLUG + ".reasoning-templates.v1";
const TEMPLATE_FILE_FORMAT = "hydroagent.reasoning-template";
const MAX_REASONING_LEVELS = 32;
const PROTECTED_PARAMETERS = new Set([
  "model", "api_key", "base_url", "temperature", "http_client", "timeout",
  "model_provider", "use_responses_api", "stream_usage",
]);

function isProvider(value: unknown): value is ModelProvider {
  return value === "openai_compatible" || value === "anthropic" || value === "google_genai";
}

function isProtocol(value: unknown): value is RequestProtocol {
  return value === "chat_completions" || value === "responses" || value === "provider_native";
}

function isJsonValue(value: unknown): boolean {
  if (value === null || typeof value === "string" || typeof value === "boolean") return true;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.every(isJsonValue);
  if (typeof value !== "object") return false;
  return Object.values(value).every(isJsonValue);
}

export function isValidReasoningLevels(value: unknown): value is ReasoningLevelOption[] {
  if (!Array.isArray(value) || value.length > MAX_REASONING_LEVELS) return false;
  const ids = new Set<string>();
  return value.every((level) => {
    if (!level || typeof level.id !== "string" || !/^[A-Za-z0-9_-]{1,80}$/.test(level.id)
      || typeof level.label !== "string" || !level.label.trim() || level.label.length > 80
      || !level.parameters || typeof level.parameters !== "object" || Array.isArray(level.parameters)) return false;
    const id = level.id;
    if (ids.has(id)) return false;
    ids.add(id);
    const entries = Object.entries(level.parameters);
    return entries.length > 0 && entries.every(([key, parameter]) => key.trim().length > 0
      && !PROTECTED_PARAMETERS.has(key.trim().toLowerCase()) && isJsonValue(parameter));
  });
}

function isValidTemplate(template: Partial<ReasoningTemplate>): template is ReasoningTemplate {
  if (!template.name?.trim() || !isProvider(template.provider) || !isProtocol(template.request_protocol)) return false;
  if (template.provider === "openai_compatible" ? template.request_protocol === "provider_native" : template.request_protocol !== "provider_native") return false;
  if (template.shared_parameters !== undefined
    && (!template.shared_parameters || typeof template.shared_parameters !== "object" || Array.isArray(template.shared_parameters)
      || !Object.values(template.shared_parameters).every(isJsonValue))) return false;
  if (!Array.isArray(template.levels) || template.levels.length === 0 || template.levels.length > MAX_REASONING_LEVELS) return false;

  return template.levels.length > 0 && isValidReasoningLevels(template.levels);
}

function isStoredTemplate(value: unknown): value is ReasoningTemplate {
  if (!value || typeof value !== "object") return false;
  const template = value as Partial<ReasoningTemplate>;
  if (typeof template.id !== "string" || typeof template.name !== "string"
    || !isProvider(template.provider) || !isProtocol(template.request_protocol)
    || (template.provider === "openai_compatible" ? template.request_protocol === "provider_native" : template.request_protocol !== "provider_native")
    || !Array.isArray(template.levels) || template.levels.length > 100
    || (template.shared_parameters !== undefined
      && (!template.shared_parameters || typeof template.shared_parameters !== "object" || Array.isArray(template.shared_parameters)
        || !Object.values(template.shared_parameters).every(isJsonValue)))) return false;

  return template.levels.every((level) => Boolean(level
    && typeof level.id === "string"
    && typeof level.label === "string"
    && level.parameters && typeof level.parameters === "object" && !Array.isArray(level.parameters)));
}

export function readReasoningTemplates(): ReasoningTemplate[] {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(TEMPLATE_STORAGE_KEY) || "[]");
    return Array.isArray(parsed) ? parsed.filter(isStoredTemplate) : [];
  } catch {
    return [];
  }
}

let reasoningTemplateLoadPromise: Promise<ReasoningTemplate[]> | null = null;

export function loadReasoningTemplates(): Promise<ReasoningTemplate[]> {
  if (reasoningTemplateLoadPromise) return reasoningTemplateLoadPromise;

  reasoningTemplateLoadPromise = (async () => {
    const result = await api.reasoningTemplates();
    const templates = result.templates.filter(isStoredTemplate);
    if (IS_WEB_MODE) return templates;

    const legacyTemplates = readReasoningTemplates();
    if (!legacyTemplates.length) return templates;

    const merged = [...templates];
    const names = new Set(templates.map((template) => normalizeTemplateName(template.name)));
    const unresolved: ReasoningTemplate[] = legacyTemplates.filter((template) => !isValidTemplate(template));
    for (const legacyTemplate of legacyTemplates.filter(isValidTemplate)) {
      const normalizedName = normalizeTemplateName(legacyTemplate.name);
      const matchingId = merged.find((template) => template.id === legacyTemplate.id);
      if (matchingId) {
        const sameTemplate = matchingId.name === legacyTemplate.name
          && matchingId.provider === legacyTemplate.provider
          && matchingId.request_protocol === legacyTemplate.request_protocol
          && JSON.stringify(matchingId.levels) === JSON.stringify(legacyTemplate.levels);
        if (!sameTemplate) unresolved.push(legacyTemplate);
        continue;
      }
      if (names.has(normalizedName)) {
        const matchingName = merged.find((template) => normalizeTemplateName(template.name) === normalizedName);
        const sameTemplate = Boolean(matchingName
          && matchingName.provider === legacyTemplate.provider
          && matchingName.request_protocol === legacyTemplate.request_protocol
          && JSON.stringify(matchingName.levels) === JSON.stringify(legacyTemplate.levels));
        if (!sameTemplate) unresolved.push(legacyTemplate);
        continue;
      }
      merged.push(legacyTemplate);
      names.add(normalizedName);
    }
    if (merged.length === templates.length) {
      if (unresolved.length) window.localStorage.setItem(TEMPLATE_STORAGE_KEY, JSON.stringify(unresolved));
      return templates;
    }

    const migrated = await api.saveReasoningTemplates(merged);
    if (unresolved.length) window.localStorage.setItem(TEMPLATE_STORAGE_KEY, JSON.stringify(unresolved));
    else window.localStorage.removeItem(TEMPLATE_STORAGE_KEY);
    return migrated.templates.filter(isStoredTemplate);
  })().finally(() => {
    reasoningTemplateLoadPromise = null;
  });

  return reasoningTemplateLoadPromise;
}

function createTemplateId() {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : "template-" + Date.now() + "-" + Math.random().toString(36).slice(2);
}

function normalizeTemplateName(name: string) {
  return name.trim().normalize("NFKC").toLowerCase();
}

function hasDuplicateTemplateName(templates: ReasoningTemplate[], name: string, excludeId?: string) {
  const normalizedName = normalizeTemplateName(name);
  return templates.some((template) => template.id !== excludeId && normalizeTemplateName(template.name) === normalizedName);
}

function providerLabel(provider: ModelProvider, t: ReturnType<typeof useI18n>["t"]) {
  if (provider === "openai_compatible") return t("settings.openAiCompatible");
  if (provider === "anthropic") return t("settings.anthropic");
  return t("settings.gemini");
}

function protocolLabel(protocol: RequestProtocol, t: ReturnType<typeof useI18n>["t"]) {
  if (protocol === "chat_completions") return t("settings.chatCompletions");
  if (protocol === "responses") return t("settings.responses");
  return t("settings.providerNativeProtocol");
}

function supportsSharedReasoningParameters(provider: ModelProvider) {
  return provider === "google_genai" || provider === "anthropic";
}

function builtInTemplateLabel(template: ReasoningTemplate, t: ReturnType<typeof useI18n>["t"]) {
  const nameKey = BUILT_IN_TEMPLATE_NAME_KEYS[template.id as keyof typeof BUILT_IN_TEMPLATE_NAME_KEYS];
  return nameKey ? t(nameKey) : template.name;
}

export function ReasoningTemplateManager({ provider, requestProtocol, initialLevels, initialName, onClose }: ReasoningTemplateManagerProps) {
  const { t } = useI18n();
  const [templates, setTemplates] = useState<ReasoningTemplate[]>([]);
  const builtInTemplates = templates.filter(isBuiltInReasoningTemplate);
  const customTemplates = templates.filter((template) => !isBuiltInReasoningTemplate(template));
  const [draft, setDraft] = useState<ReasoningTemplate | null>(() => {
    if (initialLevels !== undefined) {
      return {
        id: createTemplateId(),
        name: initialName || "",
        provider,
        request_protocol: provider === "openai_compatible" ? requestProtocol : "provider_native",
        levels: initialLevels.map((level) => ({ ...level, parameters: { ...level.parameters } })),
      };
    }
    return templates[0] || {
      id: createTemplateId(),
      name: "",
      provider,
      request_protocol: provider === "openai_compatible" ? requestProtocol : "provider_native",
      levels: [],
    };
  });
  const [selectedBuiltInTemplate, setSelectedBuiltInTemplate] = useState<ReasoningTemplate | null>(null);
  const [deleteConfirmationOpen, setDeleteConfirmationOpen] = useState(false);
  const [error, setError] = useState("");
  const [nameError, setNameError] = useState("");
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [templateSaveSucceeded, setTemplateSaveSucceeded] = useState(false);
  const [templateLibraryLoaded, setTemplateLibraryLoaded] = useState(false);
  const [reasoningParametersValid, setReasoningParametersValid] = useState(true);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const savedDraft = templates.find((template) => template.id === draft?.id);
  const isSavedDraft = Boolean(savedDraft);
  const isBuiltInDraft = Boolean(draft && isBuiltInReasoningTemplate(draft));
  const activeBuiltInTemplateId = selectedBuiltInTemplate?.id ?? (isBuiltInDraft ? draft?.id : undefined);

  useEffect(() => {
    let active = true;
    void loadReasoningTemplates().then((loadedTemplates) => {
      if (!active) return;
      setTemplates(loadedTemplates);
      setDraft((current) => current && !current.name && current.levels.length === 0
        ? loadedTemplates.find((template) => !isBuiltInReasoningTemplate(template)) || current
        : current);
      setTemplateLibraryLoaded(true);
    }).catch((reason) => {
      if (!active) return;
      setError((reason as Error).message || t("settings.reasoningTemplateStorageError"));
      setTemplateLibraryLoaded(true);
    });
    return () => { active = false; };
  }, [t]);

  async function persistTemplates(nextTemplates: ReasoningTemplate[]) {
    try {
      const result = await api.saveReasoningTemplates(nextTemplates);
      setTemplates(result.templates.filter(isStoredTemplate));
      return true;
    } catch (reason) {
      setError(reason instanceof Error && reason.message ? reason.message : t("settings.reasoningTemplateStorageError"));
      return false;
    }
  }

  async function restoreBuiltInTemplate(template: ReasoningTemplate) {
    try {
      const result = await api.restoreReasoningTemplate(template.id);
      const restored = result.template as ReasoningTemplate;
      setTemplates((current) => current.map((item) => item.id === restored.id ? restored : item));
      setSelectedBuiltInTemplate(restored);
      setDraft((current) => current?.id === restored.id ? restored : current);
      setError("");
      setTemplateSaveSucceeded(false);
    } catch (reason) {
      setError(reason instanceof Error && reason.message ? reason.message : t("settings.reasoningTemplateStorageError"));
    }
  }

  function addTemplate() {
    setSelectedBuiltInTemplate(null);
    setTemplateSaveSucceeded(false);
    setDraft({
      id: createTemplateId(),
      name: "",
      provider,
      request_protocol: provider === "openai_compatible" ? requestProtocol : "provider_native",
      levels: [],
    });
    setDeleteConfirmationOpen(false);
    setError("");
    setNameError("");
  }

  function copyBuiltInTemplate(template: ReasoningTemplate) {
    setSelectedBuiltInTemplate(null);
    setTemplateSaveSucceeded(false);
    setDraft({
      ...template,
      id: createTemplateId(),
      name: t("settings.reasoningTemplateCopyName", { name: builtInTemplateLabel(template, t) }),
      levels: template.levels.map((level) => ({ ...level, parameters: { ...level.parameters } })),
      shared_parameters: template.shared_parameters ? structuredClone(template.shared_parameters) : undefined,
      is_builtin: false,
      builtin_modified: false,
    });
    setDeleteConfirmationOpen(false);
    setError("");
    setNameError("");
  }

  function editBuiltInTemplate(template: ReasoningTemplate) {
    setSelectedBuiltInTemplate(null);
    setTemplateSaveSucceeded(false);
    setDraft({
      ...template,
      levels: template.levels.map((level) => ({ ...level, parameters: { ...level.parameters } })),
      shared_parameters: template.shared_parameters ? structuredClone(template.shared_parameters) : undefined,
    });
    setDeleteConfirmationOpen(false);
    setError("");
    setNameError("");
  }

  async function saveTemplate() {
    if (!reasoningParametersValid) {
      setError(t("settings.reasoningParameterJsonInvalid"));
      return;
    }
    if (!draft?.name.trim()) {
      setNameError(t("settings.reasoningTemplateNameRequired"));
      return;
    }
    if (hasDuplicateTemplateName(templates, draft.name, draft.id)) {
      setNameError(t("settings.reasoningTemplateNameDuplicate"));
      return;
    }
    setNameError("");
    if (!draft.levels.length) {
      setError(t("settings.reasoningTemplateLevelsRequired"));
      return;
    }

    if (!isValidTemplate(draft)) {
      setError(t("settings.reasoningTemplateLevelsIncomplete"));
      return;
    }

    const saved = {
      ...draft,
      name: draft.name.trim(),
      levels: draft.levels.map((level) => ({ ...level, id: level.id.trim(), label: level.label.trim() })),
    };
    const nextTemplates = templates.some((template) => template.id === saved.id)
      ? templates.map((template) => template.id === saved.id ? saved : template)
      : [...templates, saved];
    setSavingTemplate(true);
    setTemplateSaveSucceeded(false);
    try {
      if (await persistTemplates(nextTemplates)) {
        setDraft(saved);
        setError("");
        setNameError("");
        setTemplateSaveSucceeded(true);
      }
    } finally {
      setSavingTemplate(false);
    }
  }

  async function exportTemplate() {
    if (!draft) return;
    if (!reasoningParametersValid) {
      setError(t("settings.reasoningParameterJsonInvalid"));
      return;
    }
    if (!draft.name.trim()) {
      setNameError(t("settings.reasoningTemplateNameRequired"));
      return;
    }
    if (!draft.levels.length) {
      setError(t("settings.reasoningTemplateLevelsRequired"));
      return;
    }
    if (!isValidTemplate(draft)) {
      setError(t("settings.reasoningTemplateLevelsIncomplete"));
      return;
    }
    const content = JSON.stringify({
      format: TEMPLATE_FILE_FORMAT,
      version: 1,
      template: {
        name: draft.name,
        provider: draft.provider,
        request_protocol: draft.request_protocol,
        shared_parameters: draft.shared_parameters,
        levels: draft.levels,
      },
    }, null, 2);
    const fileName = (draft.name.trim().replace(/[^A-Za-z0-9_-]+/g, "-") || "reasoning-template") + ".json";
    try {
      if (!IS_WEB_MODE && isTauri()) {
        const saved = await invoke<boolean>("export_json_file", {
          fileName,
          title: t("settings.exportReasoningTemplate"),
          content,
        });
        if (!saved) return;
      } else {
        const url = URL.createObjectURL(new Blob([content], { type: "application/json" }));
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = fileName;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
      setError("");
    } catch (reason) {
      setError((reason as Error).message || t("settings.reasoningTemplateExportFailed"));
    }
  }

  async function importTemplate(file: File) {
    setError("");
    setNameError("");
    try {
      const parsed: unknown = JSON.parse(await file.text());
      if (!parsed || typeof parsed !== "object") throw new Error("invalid");
      const envelope = parsed as { format?: unknown; version?: unknown; template?: unknown };
      if (envelope.format !== TEMPLATE_FILE_FORMAT || envelope.version !== 1 || !envelope.template || typeof envelope.template !== "object") {
        throw new Error("invalid");
      }
      const imported = envelope.template as Partial<ReasoningTemplate>;
      if (!isProvider(imported.provider) || !isProtocol(imported.request_protocol)) throw new Error("invalid");
      const template: ReasoningTemplate = {
        id: createTemplateId(),
        name: typeof imported.name === "string" ? imported.name.trim() : "",
        provider: imported.provider,
        request_protocol: imported.request_protocol,
        shared_parameters: imported.shared_parameters && typeof imported.shared_parameters === "object" && !Array.isArray(imported.shared_parameters)
          ? imported.shared_parameters as Record<string, unknown>
          : undefined,
        levels: Array.isArray(imported.levels) ? imported.levels as ReasoningLevelOption[] : [],
      };
      if (!isValidTemplate(template)) throw new Error("invalid");
      if (hasDuplicateTemplateName(templates, template.name)) {
        setDraft(template);
        setDeleteConfirmationOpen(false);
        setNameError(t("settings.reasoningTemplateNameDuplicate"));
        return;
      }
      setDraft(template);
      setDeleteConfirmationOpen(false);
      setNameError("");
      setTemplateSaveSucceeded(false);
    } catch {
      setError(t("settings.reasoningTemplateFileInvalid"));
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  function deleteTemplate() {
    if (!draft || !isSavedDraft) return;
    const nextTemplates = templates.filter((template) => template.id !== draft.id);
    void persistTemplates(nextTemplates).then((persisted) => {
      if (!persisted) return;
      setDraft(nextTemplates[0] || {
        id: createTemplateId(),
        name: "",
        provider,
        request_protocol: provider === "openai_compatible" ? requestProtocol : "provider_native",
        levels: [],
      });
      setDeleteConfirmationOpen(false);
      setError("");
      setNameError("");
    });
  }

  return <>
  <ModalShell className="reasoning-template-manager-dialog" labelledBy="reasoning-template-manager-title" onClose={onClose}>
    <header className="reasoning-template-manager-header">
      <h2 id="reasoning-template-manager-title">{t("settings.reasoningTemplateManager")}</h2>
      <button type="button" className="icon-button" aria-label={t("common.close")} onClick={onClose}><X size={18} aria-hidden="true" /></button>
    </header>
    <div className="reasoning-template-manager-body">
      <aside className="reasoning-template-list" aria-label={t("settings.reasoningTemplates")}>
        <button type="button" className="reasoning-template-add" onClick={addTemplate} disabled={!templateLibraryLoaded}><Plus size={16} aria-hidden="true" />{t("settings.addReasoningTemplate")}</button>
        <input ref={fileInputRef} className="reasoning-template-file-input" type="file" accept=".json,application/json" disabled={!templateLibraryLoaded} onChange={(event) => { const file = event.target.files?.[0]; if (file) void importTemplate(file); }} />
        <button type="button" className="reasoning-template-add" onClick={() => fileInputRef.current?.click()} disabled={!templateLibraryLoaded}><Upload size={16} aria-hidden="true" />{t("settings.importReasoningTemplate")}</button>
        <section className="reasoning-template-builtin-section" aria-label={t("settings.builtInReasoningTemplates")}>
          <h3>{t("settings.builtInReasoningTemplates")}</h3>
          {builtInTemplates.map((template) => <div className={"reasoning-template-builtin-item" + (activeBuiltInTemplateId === template.id ? " selected" : "")} key={template.id}>
            <button type="button" className="reasoning-template-builtin-title" aria-pressed={activeBuiltInTemplateId === template.id} onClick={() => { setSelectedBuiltInTemplate(template); setDeleteConfirmationOpen(false); setError(""); setNameError(""); }}>
              <span>{builtInTemplateLabel(template, t)}</span>
            </button>
            <div className="reasoning-template-builtin-actions">
              <button type="button" className="reasoning-template-icon-action" aria-label={t("settings.editBuiltInTemplate")} title={t("settings.editBuiltInTemplate")} aria-pressed={!selectedBuiltInTemplate && draft?.id === template.id} onClick={() => editBuiltInTemplate(template)}><Pencil size={16} aria-hidden="true" /></button>
              <button type="button" className="reasoning-template-icon-action" aria-label={t("settings.copyBuiltInTemplate")} title={t("settings.copyBuiltInTemplate")} onClick={() => copyBuiltInTemplate(template)} disabled={!templateLibraryLoaded}><CopyPlus size={16} aria-hidden="true" /></button>
            </div>
          </div>)}
        </section>
        {customTemplates.map((template) => <button type="button" key={template.id} className={"reasoning-template-list-item" + (!selectedBuiltInTemplate && draft?.id === template.id ? " selected" : "")} aria-pressed={!selectedBuiltInTemplate && draft?.id === template.id} onClick={() => { setSelectedBuiltInTemplate(null); setDraft(template); setDeleteConfirmationOpen(false); setError(""); setNameError(""); }}>
          <span>{template.name}</span>
          <small>{t("settings.customTemplateBadge")} · {providerLabel(template.provider, t)} · {protocolLabel(template.request_protocol, t)} · {t("settings.reasoningTemplateLevelCount", { count: template.levels.length })}</small>
        </button>)}
      </aside>
      <div className="reasoning-template-editor">
        {selectedBuiltInTemplate ? <div className="reasoning-template-preview">
          <header className="reasoning-template-preview-header">
            <div>
              <h3>{builtInTemplateLabel(selectedBuiltInTemplate, t)}</h3>
              <small>{t("settings.builtInTemplateBadge")} · {providerLabel(selectedBuiltInTemplate.provider, t)} · {protocolLabel(selectedBuiltInTemplate.request_protocol, t)}</small>
            </div>
            {selectedBuiltInTemplate.builtin_modified && <button type="button" onClick={() => void restoreBuiltInTemplate(selectedBuiltInTemplate)} disabled={!templateLibraryLoaded}>
              <RotateCcw size={16} aria-hidden="true" />{t("settings.restoreBuiltInTemplate")}
            </button>}
          </header>
          <p className="reasoning-template-preview-hint">{t("settings.builtInTemplateReadOnlyHint")}</p>
          <fieldset className="reasoning-template-readonly-fields" disabled>
            <div className="reasoning-template-name-field">
              <label htmlFor="reasoning-template-preview-name">{t("settings.reasoningTemplateName")}</label>
              <input id="reasoning-template-preview-name" value={builtInTemplateLabel(selectedBuiltInTemplate, t)} readOnly />
            </div>
            <label>{t("settings.reasoningTemplateProvider")}<select className="settings-select" value={selectedBuiltInTemplate.provider}>
              <option value="openai_compatible">{t("settings.openAiCompatible")}</option>
              <option value="anthropic">{t("settings.anthropic")}</option>
              <option value="google_genai">{t("settings.gemini")}</option>
            </select></label>
            {selectedBuiltInTemplate.provider === "openai_compatible" && <label>{t("settings.requestProtocol")}<select className="settings-select" value={selectedBuiltInTemplate.request_protocol}>
              <option value="chat_completions">{t("settings.chatCompletions")}</option>
              <option value="responses">{t("settings.responses")}</option>
            </select></label>}
            <ReasoningLevelEditor
              levels={selectedBuiltInTemplate.levels}
              onChange={() => undefined}
              sharedParameters={supportsSharedReasoningParameters(selectedBuiltInTemplate.provider)
                ? selectedBuiltInTemplate.shared_parameters || {}
                : undefined}
              onSharedParametersChange={() => undefined}
              sharedParametersLabel={selectedBuiltInTemplate.provider === "google_genai"
                ? t("settings.sharedProviderParameters")
                : selectedBuiltInTemplate.provider === "anthropic"
                  ? t("settings.anthropicSharedParameters")
                  : undefined}
              sharedParametersHint={selectedBuiltInTemplate.provider === "google_genai"
                ? t("settings.sharedProviderParametersHint")
                : selectedBuiltInTemplate.provider === "anthropic"
                  ? t("settings.anthropicSharedParametersHint")
                  : undefined}
            />
          </fieldset>
        </div> : draft ? <>
          <div className="reasoning-template-name-field">
            <label htmlFor="reasoning-template-name">{t("settings.reasoningTemplateName")}</label>
              <input
              id="reasoning-template-name"
              value={draft.name}
                readOnly={isBuiltInDraft}
              aria-invalid={Boolean(nameError)}
              aria-describedby={nameError ? "reasoning-template-name-error" : undefined}
              onChange={(event) => {
                const name = event.target.value;
                setDraft({ ...draft, name });
                setError("");
                setTemplateSaveSucceeded(false);
                setNameError(hasDuplicateTemplateName(templates, name, draft.id) ? t("settings.reasoningTemplateNameDuplicate") : "");
              }}
            />
            {nameError && <span id="reasoning-template-name-error" className="form-error" role="alert">{nameError}</span>}
          </div>
          <label>{t("settings.reasoningTemplateProvider")}<select className="settings-select" value={draft.provider} disabled={isBuiltInDraft} onChange={(event) => {
            const nextProvider = event.target.value as ModelProvider;
            setDraft({ ...draft, provider: nextProvider, request_protocol: nextProvider === "openai_compatible" ? "chat_completions" : "provider_native" });
            setTemplateSaveSucceeded(false);
          }}>
            <option value="openai_compatible">{t("settings.openAiCompatible")}</option>
            <option value="anthropic">{t("settings.anthropic")}</option>
            <option value="google_genai">{t("settings.gemini")}</option>
          </select></label>
          {draft.provider === "openai_compatible" && <label>{t("settings.requestProtocol")}<select className="settings-select" value={draft.request_protocol} disabled={isBuiltInDraft} onChange={(event) => { setDraft({ ...draft, request_protocol: event.target.value as RequestProtocol }); setTemplateSaveSucceeded(false); }}>
            <option value="chat_completions">{t("settings.chatCompletions")}</option>
            <option value="responses">{t("settings.responses")}</option>
          </select></label>}
          <ReasoningLevelEditor
            levels={draft.levels}
            onChange={(levels) => { setDraft({ ...draft, levels }); setTemplateSaveSucceeded(false); }}
            sharedParameters={supportsSharedReasoningParameters(draft.provider)
              ? draft.shared_parameters || {}
              : undefined}
            onSharedParametersChange={(sharedParameters) => { setDraft({ ...draft, shared_parameters: sharedParameters }); setTemplateSaveSucceeded(false); }}
            sharedParametersLabel={draft.provider === "google_genai"
              ? t("settings.sharedProviderParameters")
              : draft.provider === "anthropic"
                ? t("settings.anthropicSharedParameters")
                : undefined}
            sharedParametersHint={draft.provider === "google_genai"
              ? t("settings.sharedProviderParametersHint")
              : draft.provider === "anthropic"
                ? t("settings.anthropicSharedParametersHint")
                : undefined}
            onParameterValidityChange={setReasoningParametersValid}
          />
        </> : <p className="reasoning-template-empty">{t("settings.reasoningTemplateSelect")}</p>}
        {error && <div className="form-error" role="alert">{error}</div>}
      </div>
    </div>
    {draft && !selectedBuiltInTemplate && <footer className="reasoning-template-manager-footer">
      {!isSavedDraft && <p className="reasoning-template-save-hint">{t("settings.reasoningTemplateDraftSaveHint")}</p>}
      {templateSaveSucceeded && <p className="settings-form-success" role="status">{t("settings.reasoningTemplateSaved")}</p>}
      <div className="reasoning-template-manager-actions">
        {isSavedDraft && !isBuiltInDraft && <button type="button" className="reasoning-template-delete" onClick={() => setDeleteConfirmationOpen(true)} disabled={deleteConfirmationOpen}><Trash2 size={16} aria-hidden="true" />{t("settings.deleteReasoningTemplate")}</button>}
        {isSavedDraft && <button type="button" onClick={exportTemplate} disabled={!reasoningParametersValid}><Download size={16} aria-hidden="true" />{t("settings.exportReasoningTemplate")}</button>}
        <button type="button" className="primary" onClick={saveTemplate} disabled={!templateLibraryLoaded || !reasoningParametersValid || savingTemplate}>{savingTemplate ? t("common.saving") : t("settings.saveReasoningTemplate")}</button>
      </div>
    </footer>}
  </ModalShell>
  {deleteConfirmationOpen && draft && isSavedDraft && <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="delete-reasoning-template-title" onClose={() => setDeleteConfirmationOpen(false)}>
    <div className="confirmation-heading"><h2 id="delete-reasoning-template-title">{t("settings.deleteReasoningTemplate")}</h2></div>
    <p>{t("settings.confirmDeleteReasoningTemplate", { name: savedDraft?.name || draft.name })}</p>
    <footer>
      <button type="button" onClick={() => setDeleteConfirmationOpen(false)}>{t("common.cancel")}</button>
      <button type="button" className="danger" onClick={deleteTemplate}>{t("common.delete")}</button>
    </footer>
  </ModalShell>}
  </>;
}
