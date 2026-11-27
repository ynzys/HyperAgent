import type { ModelConfigurationTemplateRecord, ModelCapability, ModelProvider, RequestProtocol } from "./api";

export type ModelConfigurationTemplate = {
  id: string;
  name: string;
  nameEn: string;
  provider: ModelProvider;
  baseUrl: string;
  apiKeySignupUrl: string;
  requestProtocol: RequestProtocol;
  requestProtocolLocked: boolean;
  defaultModel: string;
  models: string[];
  visionModels: string[];
  capabilities: ModelCapability[];
  reasoningTemplateId?: string;
  reasoningEffort?: "low" | "medium" | "high";
  isBuiltin: boolean;
  builtinModified: boolean;
};

export function toModelConfigurationTemplate(record: ModelConfigurationTemplateRecord): ModelConfigurationTemplate {
  const visionModels = new Set(record.vision_models);
  return {
    id: record.id,
    name: record.name,
    nameEn: record.name_en,
    provider: record.provider,
    baseUrl: record.base_url,
    apiKeySignupUrl: record.api_key_signup_url,
    requestProtocol: record.request_protocol,
    requestProtocolLocked: Boolean(record.request_protocol_locked),
    defaultModel: record.default_model,
    models: [...record.models],
    visionModels: [...record.vision_models],
    capabilities: record.models.map((modelId) => ({
      model_id: modelId,
      context_window: null,
      vision_input: visionModels.has(modelId) ? true : null,
      source: visionModels.has(modelId) ? "provider" : "unknown",
      vision_source: visionModels.has(modelId) ? "provider" : "unknown",
      vision_state: visionModels.has(modelId) ? "supported" : "unknown",
    })),
    reasoningTemplateId: record.reasoning_template_id || undefined,
    reasoningEffort: record.reasoning_effort || undefined,
    isBuiltin: Boolean(record.is_builtin),
    builtinModified: Boolean(record.builtin_modified),
  };
}

export function toModelConfigurationTemplateRecord(template: ModelConfigurationTemplate): ModelConfigurationTemplateRecord {
  return {
    id: template.id,
    name: template.name.trim(),
    name_en: template.nameEn.trim(),
    provider: template.provider,
    base_url: template.baseUrl.trim(),
    api_key_signup_url: template.apiKeySignupUrl.trim(),
    request_protocol: template.requestProtocol,
    request_protocol_locked: template.requestProtocolLocked && template.isBuiltin,
    default_model: template.defaultModel.trim(),
    models: template.models.map((model) => model.trim()).filter(Boolean),
    vision_models: template.visionModels.filter((model) => template.models.includes(model)),
    reasoning_template_id: template.reasoningTemplateId || null,
    reasoning_effort: template.reasoningEffort || null,
    is_builtin: template.isBuiltin,
    builtin_modified: template.builtinModified,
  };
}
