import { useLayoutEffect, useMemo, useState } from "react";
import { api, type ModelCapability } from "./api";
import { useI18n } from "./i18n";

function tokenFieldValue(value?: number | null, minimum = 1) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= minimum ? String(value) : "";
}

function parseTokenField(value: string, minimum = 1) {
  const trimmed = value.trim();
  if (!trimmed) return { valid: true, value: null as number | null };
  const parsed = Number(trimmed);
  return { valid: Number.isSafeInteger(parsed) && parsed >= minimum, value: Number.isSafeInteger(parsed) && parsed >= minimum ? parsed : null };
}

type ModelCapabilityEditorProps = {
  profileId: string;
  profileName: string;
  defaultModelId: string;
  modelIds: string[];
  capabilities: ModelCapability[];
  onCapabilitySaved: (capability: ModelCapability) => void;
  onSaved: () => Promise<void>;
};

export function ModelCapabilityEditor({ profileId, profileName, defaultModelId, modelIds, capabilities, onCapabilitySaved, onSaved }: ModelCapabilityEditorProps) {
  const { t } = useI18n();
  const [modelId, setModelId] = useState("");
  const [contextWindow, setContextWindow] = useState("");
  const [visionInput, setVisionInput] = useState(false);
  const [saving, setSaving] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const modelIdsKey = modelIds.join("|");
  const capability = useMemo(() => capabilities.find((item) => item.model_id === modelId), [capabilities, modelId]);

  useLayoutEffect(() => {
    setModelId(defaultModelId || modelIds[0] || "");
  }, [profileId]);

  useLayoutEffect(() => {
    setModelId((current) => {
      if (current && modelIds.includes(current)) return current;
      return defaultModelId || modelIds[0] || "";
    });
  }, [defaultModelId, modelIdsKey]);

  useLayoutEffect(() => {
    setContextWindow(tokenFieldValue(capability?.context_window));
    setVisionInput(capability?.vision_input ?? false);
    setError(null);
  }, [profileId, modelId, capability?.context_window, capability?.vision_input]);

  async function saveCapability() {
    setError(null);
    if (!modelId) {
      setError(t("chat.selectModelCapability"));
      return;
    }

    const contextWindowValue = parseTokenField(contextWindow);
    if (!contextWindowValue.valid) {
      setError(t("chat.contextWindowPositive"));
      return;
    }

    setSaving(true);
    try {
      const saved = await api.saveModelCapability(profileId, {
        model_id: modelId,
        context_window: contextWindowValue.value,
        vision_input: visionInput,
      });
      onCapabilitySaved(saved);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const source = capability?.source || "unknown";
  const sourceLabel = t(source === "provider" ? "chat.capabilitySourceProvider" : source === "manual" ? "chat.capabilitySourceManual" : "chat.capabilitySourceUnknown");

  async function restoreAutoCapability() {
    setError(null);
    if (!modelId) {
      setError(t("chat.selectModelCapability"));
      return;
    }
    setRestoring(true);
    try {
      const restored = await api.autoModelCapability(profileId, modelId);
      onCapabilitySaved(restored);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setRestoring(false);
    }
  }

  return <section className="model-capability-editor" aria-labelledby="model-capability-heading">
    <div className="model-capability-heading">
      <div>
        <h3 id="model-capability-heading">{t("chat.modelCapabilities")}</h3>
        <p>{t("chat.modelCapabilityDescription")}</p>
      </div>
      <span className="model-capability-source" title={t("chat.capabilitySource", { source })}>{t("chat.endpoint", { name: profileName })}</span>
    </div>
    <div className="model-capability-controls">
      <label>{t("chat.capabilityModel")}
        <select value={modelId} onChange={(event) => setModelId(event.target.value)} disabled={!modelIds.length}>
          {!modelIds.length && <option value="">{t("chat.noModelsConfiguredOption")}</option>}
          {modelIds.map((id) => <option key={id} value={id}>{id}</option>)}
        </select>
      </label>
      <label><span className="capability-field-heading">{t("chat.contextWindowTokens")}<span className={`capability-source-badge ${source}`} title={t("chat.capabilitySource", { source })}>{sourceLabel}</span></span><input type="number" min="1" step="1" inputMode="numeric" aria-label={t("chat.contextWindowTokens")} value={contextWindow} onChange={(event) => setContextWindow(event.target.value)} placeholder="e.g. 32768" /><small>{t("chat.contextWindowHint")}</small></label>
      <label className="model-capability-vision">
        <input type="checkbox" aria-label={t("chat.supportsVision")} checked={visionInput} onChange={(event) => setVisionInput(event.target.checked)} />
        <span>{t("chat.supportsVision")}<small>{t("chat.supportsVisionHint")}</small></span>
      </label>
      <button type="button" className="primary" onClick={() => void saveCapability()} disabled={saving || restoring || !modelId}>{saving ? t("common.saving") : t("chat.saveModelCapability")}</button>
      <button type="button" className="model-capability-auto" onClick={() => void restoreAutoCapability()} disabled={saving || restoring || !modelId} title={t("chat.restoreAutoCapabilityHint")}>{restoring ? t("chat.restoringAutoCapability") : t("chat.restoreAutoCapability")}</button>
    </div>
    {error && <div className="form-error" role="alert">{error}</div>}
  </section>;
}
