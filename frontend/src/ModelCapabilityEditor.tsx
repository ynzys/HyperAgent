import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type ModelCapability, type VisionInputState } from "./api";
import { useI18n, type MessageKey } from "./i18n";
import { visionStateHint, visionStateLabel, visionStateOptionTitle, VISION_STATE_ICONS, VISION_STATES } from "./vision-state";

/** Runtime codes the editor can say in the user's own language. */
const CAPABILITY_ERROR_KEYS: Record<string, MessageKey> = {
  capability_url_missing: "chat.capabilityErrorUrlMissing",
  capability_key_missing: "chat.capabilityErrorKeyMissing",
  capability_model_not_listed: "chat.capabilityErrorNotListed",
  capability_not_advertised: "chat.capabilityErrorNotAdvertised",
};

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
  /* Bumped when the catalog is replaced by a fresh fetch, so the form re-aligns
     to what was just retrieved even if the values look unchanged. */
  syncToken?: number;
  onCapabilitySaved: (capability: ModelCapability) => void;
  onSaved: () => Promise<void>;
};

export function ModelCapabilityEditor({ profileId, profileName, defaultModelId, modelIds, capabilities, syncToken = 0, onCapabilitySaved, onSaved }: ModelCapabilityEditorProps) {
  const { t } = useI18n();
  const [modelId, setModelId] = useState("");
  const [contextWindow, setContextWindow] = useState("");
  const [visionState, setVisionState] = useState<VisionInputState>("unknown");
  const [saving, setSaving] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [restored, setRestored] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const autoRequestGeneration = useRef(0);

  useLayoutEffect(() => {
    setRestoring(false);
    // Invalidate even when the user switches away and back to the same model.
    return () => { autoRequestGeneration.current += 1; };
  }, [profileId, modelId, syncToken]);

  const capabilityError = (reason: unknown) => {
    if (reason instanceof ApiError) {
      const key = reason.code ? CAPABILITY_ERROR_KEYS[reason.code] : undefined;
      if (key) return t(key, { model: modelId });
    }
    return reason instanceof Error ? reason.message : String(reason);
  };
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
    setVisionState(capability?.vision_state ?? "unknown");
    setError(null);
  }, [profileId, modelId, capability?.context_window, capability?.vision_state, syncToken]);

  // The "just restored" note belongs to the probe alone, so only a different
  // model, profile, or a fresh fetch clears it.
  useLayoutEffect(() => {
    setRestored(false);
  }, [profileId, modelId, syncToken]);

  async function saveCapability() {
    setError(null);
    setRestored(false);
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
        vision_state: visionState,
      });
      onCapabilitySaved(saved);
      await onSaved();
    } catch (reason) {
      setError(capabilityError(reason));
    } finally {
      setSaving(false);
    }
  }

  const source = capability?.source || "unknown";  const visionSource = capability?.vision_source || "unknown";
  const sourceLabel = t(source === "provider" ? "chat.capabilitySourceProvider" : source === "manual" ? "chat.capabilitySourceManual" : "chat.capabilitySourceUnknown");
  const visionSourceLabel = t(visionSource === "provider" ? "chat.capabilitySourceProvider" : visionSource === "manual" ? "chat.capabilitySourceManual" : "chat.capabilitySourceUnknown");

  async function restoreAutoCapability() {
    setError(null);
    setRestored(false);
    if (!modelId) {
      setError(t("chat.selectModelCapability"));
      return;
    }
    const generation = ++autoRequestGeneration.current;
    setRestoring(true);
    try {
      const restored = await api.autoModelCapability(profileId, modelId);
      if (generation !== autoRequestGeneration.current) return;
      // The probe's answer is authoritative for the fields it could restore, so
      // it replaces unsaved edits too: the form shows what is now stored, not a
      // local choice the probe has just been asked to overwrite.
      setContextWindow(tokenFieldValue(restored.context_window));
      setVisionState(restored.vision_state);
      setRestored(true);
      onCapabilitySaved(restored);
      await onSaved();
    } catch (reason) {
      if (generation === autoRequestGeneration.current) setError(capabilityError(reason));
    } finally {
      if (generation === autoRequestGeneration.current) setRestoring(false);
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
      <label><span className="capability-field-heading">{t("chat.contextWindowTokens")}<span className={`capability-source-badge ${source}`} title={t("chat.capabilitySource", { source })}>{sourceLabel}</span></span><input type="number" min="1" step="1" inputMode="numeric" aria-label={t("chat.contextWindowTokens")} value={contextWindow} onChange={(event) => { setContextWindow(event.target.value); setRestored(false); }} placeholder="e.g. 32768" /><small>{t("chat.contextWindowHint")}</small></label>
      <div className="model-capability-vision">
        <span className="capability-field-heading">{t("chat.visionInput")}<span className={`capability-source-badge ${visionSource}`} title={t("chat.capabilitySource", { source: visionSource })}>{visionSourceLabel}</span></span>
        <div className="vision-state-control" role="radiogroup" aria-label={t("chat.visionInput")}>
          {VISION_STATES.map((state) => {
            const StateIcon = VISION_STATE_ICONS[state];
            return <button
              key={state}
              type="button"
              role="radio"
              aria-checked={visionState === state}
              aria-label={visionStateLabel(t, state)}
              className={visionState === state ? "selected" : ""}
              title={visionStateOptionTitle(t, state)}
              onClick={() => { setVisionState(state); setRestored(false); }}
              disabled={saving || restoring || !modelId}
            ><StateIcon size={16} aria-hidden="true" /></button>;
          })}
        </div>
        <small>{visionStateOptionTitle(t, visionState)}</small>
      </div>
      <div className="model-capability-actions">
        <button type="button" className="model-capability-auto" onClick={() => void restoreAutoCapability()} disabled={saving || restoring || !modelId} title={t("chat.restoreAutoCapabilityHint")}>{restoring ? t("chat.restoringAutoCapability") : t("chat.restoreAutoCapability")}</button>
        <button type="button" className="primary" onClick={() => void saveCapability()} disabled={saving || restoring || !modelId}>{saving ? t("common.saving") : t("chat.saveModelCapability")}</button>
      </div>
    </div>
    {restored && <p className="model-capability-restored" role="status">{t("chat.restoreAutoCapabilitySaved")}</p>}
    {error && <div className="form-error" role="alert">{error}</div>}
  </section>;
}
