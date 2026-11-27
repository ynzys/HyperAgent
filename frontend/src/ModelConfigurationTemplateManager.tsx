import { useMemo, useState } from "react";
import { CopyPlus, Plus, Trash2, X } from "lucide-react";
import type { ModelProvider, ModelConfigurationTemplateRecord, ReasoningTemplateRecord, RequestProtocol } from "./api";
import { ModalShell } from "./Modal";
import { useI18n } from "./i18n";
import { toModelConfigurationTemplate, toModelConfigurationTemplateRecord, type ModelConfigurationTemplate } from "./model-templates";

type Props = {
  templates: ModelConfigurationTemplateRecord[];
  reasoningTemplates: ReasoningTemplateRecord[];
  onSave: (templates: ModelConfigurationTemplateRecord[]) => Promise<void>;
  onClose: () => void;
};

function createId() {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? `custom-${crypto.randomUUID()}`
    : `custom-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function newTemplate(): ModelConfigurationTemplate {
  return {
    id: createId(),
    name: "",
    nameEn: "",
    provider: "openai_compatible",
    baseUrl: "",
    apiKeySignupUrl: "",
    requestProtocol: "chat_completions",
    requestProtocolLocked: false,
    defaultModel: "",
    models: [],
    visionModels: [],
    capabilities: [],
    isBuiltin: false,
    builtinModified: false,
  };
}

function uniqueTemplateName(name: string, existingNames: Set<string>) {
  if (!existingNames.has(name)) return name;
  let suffix = 2;
  while (existingNames.has(`${name} ${suffix}`)) suffix += 1;
  return `${name} ${suffix}`;
}

export function ModelConfigurationTemplateManager({ templates: initialTemplates, reasoningTemplates, onSave, onClose }: Props) {
  const { preference, t } = useI18n();
  const [templates, setTemplates] = useState(() => initialTemplates.map(toModelConfigurationTemplate));
  const [selectedId, setSelectedId] = useState(initialTemplates[0]?.id || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [modelInput, setModelInput] = useState("");
  const selected = templates.find((template) => template.id === selectedId);
  const compatibleReasoningTemplates = useMemo(() => reasoningTemplates.filter((template) => selected
    && template.provider === selected.provider
    && template.request_protocol === selected.requestProtocol), [reasoningTemplates, selected?.provider, selected?.requestProtocol]);

  function updateSelected(update: Partial<ModelConfigurationTemplate>) {
    if (!selected) return;
    setTemplates((current) => current.map((template) => template.id === selected.id ? { ...template, ...update } : template));
  }

  function addTemplate() {
    const template = newTemplate();
    setTemplates((current) => [...current, template]);
    setSelectedId(template.id);
    setError("");
  }

  function copyTemplate(template: ModelConfigurationTemplate) {
    const copy = {
      ...template,
      id: createId(),
      name: uniqueTemplateName(
        t("settings.modelTemplateCopyName", { name: template.name }),
        new Set(templates.map((item) => item.name)),
      ),
      nameEn: uniqueTemplateName(
        t("settings.modelTemplateCopyNameEn", { name: template.nameEn }),
        new Set(templates.map((item) => item.nameEn)),
      ),
      models: [...template.models],
      visionModels: [...template.visionModels],
      capabilities: template.capabilities.map((capability) => ({ ...capability })),
      isBuiltin: false,
      builtinModified: false,
    };
    setTemplates((current) => [...current, copy]);
    setSelectedId(copy.id);
    setError("");
  }

  function changeProvider(provider: ModelProvider) {
    updateSelected({
      provider,
      requestProtocol: provider === "openai_compatible" ? "chat_completions" : "provider_native",
      requestProtocolLocked: false,
      reasoningTemplateId: undefined,
    });
  }

  function changeProtocol(requestProtocol: RequestProtocol) {
    updateSelected({ requestProtocol, reasoningTemplateId: undefined });
  }

  function addModelId(value: string) {
    const modelId = value.trim();
    if (!selected || !modelId) return;
    updateSelected({
      models: selected.models.includes(modelId) ? selected.models : [...selected.models, modelId],
      defaultModel: selected.defaultModel || modelId,
    });
  }

  function removeModelId(modelId: string) {
    if (!selected) return;
    const models = selected.models.filter((item) => item !== modelId);
    updateSelected({
      models,
      defaultModel: selected.defaultModel === modelId ? models[0] || "" : selected.defaultModel,
      visionModels: selected.visionModels.filter((item) => item !== modelId),
    });
  }

  async function saveTemplates() {
    setError("");
    for (const template of templates) {
      if (!template.name.trim() || !template.nameEn.trim() || !template.baseUrl.trim() || !template.defaultModel.trim() || !template.models.length) {
        setSelectedId(template.id);
        setError(t("settings.modelTemplateRequiredFields"));
        return;
      }
      if (!template.models.includes(template.defaultModel.trim())) {
        setSelectedId(template.id);
        setError(t("settings.modelTemplateDefaultMustBeListed"));
        return;
      }
      if (new Set(template.models).size !== template.models.length) {
        setSelectedId(template.id);
        setError(t("settings.modelTemplateDuplicateModel"));
        return;
      }
      if (template.visionModels.some((modelId) => !template.models.includes(modelId))) {
        setSelectedId(template.id);
        setError(t("settings.modelTemplateVisionModelMustBeListed"));
        return;
      }
    }

    setSaving(true);
    try {
      await onSave(templates.map(toModelConfigurationTemplateRecord));
      onClose();
    } catch (reason) {
      setError((reason as Error).message || t("settings.modelTemplatesSaveFailed"));
    } finally {
      setSaving(false);
    }
  }

  function deleteSelected() {
    if (!selected || selected.isBuiltin) return;
    const next = templates.filter((template) => template.id !== selected.id);
    setTemplates(next);
    setSelectedId(next[0]?.id || "");
  }

  const selectedReasoningTemplate = reasoningTemplates.find((template) => template.id === selected?.reasoningTemplateId);

  return <ModalShell className="model-configuration-template-dialog" labelledBy="model-configuration-template-title" onClose={onClose}>
    <header className="model-configuration-template-header">
      <h2 id="model-configuration-template-title">{t("settings.modelTemplateManager")}</h2>
      <button type="button" className="icon-button" aria-label={t("common.close")} onClick={onClose}><X size={18} aria-hidden="true" /></button>
    </header>
    <div className="model-configuration-template-body">
      <aside className="model-configuration-template-list" aria-label={t("settings.modelConfigurationTemplates")}>
        <button type="button" className="model-configuration-template-add" onClick={addTemplate}><Plus size={16} aria-hidden="true" />{t("settings.addModelTemplate")}</button>
        {templates.map((template) => <div key={template.id} className={`model-configuration-template-entry${selectedId === template.id ? " selected" : ""}`}>
          <button type="button" className="model-configuration-template-item" aria-pressed={selectedId === template.id} onClick={() => { setSelectedId(template.id); setError(""); }}>
            <span>{preference === "en-US" ? template.nameEn || template.name : template.name || template.nameEn}</span>
            <small>{template.isBuiltin
              ? `${t("settings.builtInTemplateBadge")}${template.builtinModified ? ` · ${t("settings.modifiedTemplateBadge")}` : ""}`
              : t("settings.customTemplateBadge")}</small>
          </button>
          <button type="button" className="reasoning-template-icon-action" aria-label={t("settings.copyModelConfigurationTemplate")} title={t("settings.copyModelConfigurationTemplate")} onClick={() => copyTemplate(template)}>
            <CopyPlus size={16} aria-hidden="true" />
          </button>
        </div>)}
      </aside>
      {selected ? <div className="model-configuration-template-editor">
        <div className="model-configuration-template-fields">
          <label>{t("settings.reasoningTemplateName")}<input value={selected.name} onChange={(event) => updateSelected({ name: event.target.value })} /></label>
          <label>{t("settings.modelTemplateEnglishName")}<input value={selected.nameEn} onChange={(event) => updateSelected({ nameEn: event.target.value })} /></label>
          <label>{t("settings.providerProtocol")}<select className="settings-select" value={selected.provider} onChange={(event) => changeProvider(event.target.value as ModelProvider)}>
            <option value="openai_compatible">{t("settings.openAiCompatible")}</option>
            <option value="google_genai">{t("settings.gemini")}</option>
            <option value="anthropic">{t("settings.anthropic")}</option>
          </select></label>
          {selected.provider === "openai_compatible" && <label>{t("settings.requestProtocol")}<select className="settings-select" value={selected.requestProtocol} disabled={selected.isBuiltin && selected.requestProtocolLocked} onChange={(event) => changeProtocol(event.target.value as RequestProtocol)}>
            <option value="chat_completions">{t("settings.chatCompletions")}</option>
            <option value="responses">{t("settings.responses")}</option>
          </select></label>}
          <label>{t("settings.apiUrl")}<input type="url" value={selected.baseUrl} onChange={(event) => updateSelected({ baseUrl: event.target.value })} /></label>
          <label>{t("settings.modelTemplateSignupUrl")}<input type="url" value={selected.apiKeySignupUrl} onChange={(event) => updateSelected({ apiKeySignupUrl: event.target.value })} /></label>
          <fieldset className="model-configuration-template-models">
            <legend>{t("settings.modelTemplateModels")}</legend>
            <div className="model-configuration-template-model-list">{selected.models.map((modelId) => <div key={modelId} className="model-configuration-template-model-row">
              <span>{modelId}</span><button type="button" aria-label={`${t("settings.deleteModelTemplateModel")} ${modelId}`} onClick={() => removeModelId(modelId)}><X size={14} aria-hidden="true" /></button>
            </div>)}</div>
            <div className="model-configuration-template-model-add"><input aria-label={t("settings.modelTemplateAddModel")} value={modelInput} onChange={(event) => setModelInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addModelId(modelInput); setModelInput(""); } }} /><button type="button" disabled={!modelInput.trim()} onClick={() => { addModelId(modelInput); setModelInput(""); }}><Plus size={15} aria-hidden="true" />{t("settings.addModelManually")}</button></div>
          </fieldset>
          <label>{t("settings.modelTemplateDefaultModel")}<select className="settings-select" value={selected.defaultModel} onChange={(event) => updateSelected({ defaultModel: event.target.value })}>
            <option value="">{t("settings.selectModel")}</option>
            {selected.models.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}
          </select></label>
          <label>{t("settings.modelTemplateVisionModels")}<select className="settings-select" multiple size={Math.min(Math.max(selected.models.length, 2), 6)} value={selected.visionModels} onChange={(event) => updateSelected({ visionModels: Array.from(event.target.selectedOptions, (option) => option.value) })}>{selected.models.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label>
          <label>{t("settings.modelTemplateReasoningTemplate")}<select className="settings-select" value={selected.reasoningTemplateId || ""} onChange={(event) => updateSelected({ reasoningTemplateId: event.target.value || undefined })}>
            <option value="">{t("settings.default")}</option>
            {compatibleReasoningTemplates.map((template) => <option key={template.id} value={template.id}>{template.name}</option>)}
          </select></label>
          {!selectedReasoningTemplate && selected.provider === "openai_compatible" && <label>{t("settings.modelTemplateReasoningEffort")}<select className="settings-select" value={selected.reasoningEffort || ""} onChange={(event) => updateSelected({ reasoningEffort: (event.target.value || undefined) as ModelConfigurationTemplate["reasoningEffort"] })}>
            <option value="">{t("settings.default")}</option>
            <option value="low">low</option><option value="medium">medium</option><option value="high">high</option>
          </select></label>}
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        <footer className="model-configuration-template-footer">
          {!selected.isBuiltin && <button type="button" className="model-configuration-template-delete" onClick={deleteSelected}><Trash2 size={15} aria-hidden="true" />{t("settings.deleteModelTemplate")}</button>}
          <button type="button" onClick={onClose}>{t("common.cancel")}</button>
          <button type="button" className="primary" disabled={saving} onClick={() => void saveTemplates()}>{saving ? t("common.saving") : t("settings.saveConfiguration")}</button>
        </footer>
      </div> : <div className="model-configuration-template-empty">{t("settings.noModelConfigurationTemplates")}</div>}
    </div>
  </ModalShell>;
}
