import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Minus, Plus } from "lucide-react";
import { api, ApiError, DEFAULT_MODEL_PARAMETER_CONFIG, type ModelCapability, type ModelCapabilityInput, type ModelParameterConfig, type RequestProtocol, type VisionInputState } from "./api";
import { useI18n, type MessageKey } from "./i18n";
import { visionStateHint, visionStateLabel, visionStateOptionTitle, VISION_STATE_ICONS, VISION_STATES } from "./vision-state";

/** Runtime codes the editor can say in the user's own language. */
const CAPABILITY_ERROR_KEYS: Record<string, MessageKey> = {
  capability_url_missing: "chat.capabilityErrorUrlMissing",
  capability_key_missing: "chat.capabilityErrorKeyMissing",
  capability_model_not_listed: "chat.capabilityErrorNotListed",
  capability_not_advertised: "chat.capabilityErrorNotAdvertised",
};

const OUTPUT_PRESETS = [4096, 8192, 16384, 32768, 65536, 131072];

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
  defaultModelId: string;
  modelIds: string[];
  capabilities: ModelCapability[];
  parameterConfig?: ModelParameterConfig;
  requestProtocol?: RequestProtocol;
  profileTemperature?: number;
  /* Bumped when the catalog is replaced by a fresh fetch, so the form re-aligns
     to what was just retrieved even if the values look unchanged. */
  syncToken?: number;
  onCapabilitySaved: (capability: ModelCapability) => void;
  onSaved: () => Promise<void>;
};

export function ModelCapabilityEditor({ profileId, defaultModelId, modelIds, capabilities, parameterConfig = DEFAULT_MODEL_PARAMETER_CONFIG, requestProtocol = "provider_native", profileTemperature = 0.2, syncToken = 0, onCapabilitySaved, onSaved }: ModelCapabilityEditorProps) {
  const { t } = useI18n();
  const [modelId, setModelId] = useState("");
  const [contextWindow, setContextWindow] = useState("");
  const [contextWindowDirty, setContextWindowDirty] = useState(false);
  const [maxOutputTokens, setMaxOutputTokens] = useState("");
  const [manualLimit, setManualLimit] = useState("");
  const outputId = useId();
  const outputInput = useRef<HTMLInputElement>(null);
  const [visionState, setVisionState] = useState<VisionInputState>("unknown");
  const [visionStateDirty, setVisionStateDirty] = useState(false);
  const [temperature, setTemperature] = useState("");
  const [reasoningLevel, setReasoningLevel] = useState("");
  const [reasoningLevelExclusions, setReasoningLevelExclusions] = useState<string[]>([]);
  const [reasoningLevelToAdd, setReasoningLevelToAdd] = useState("");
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
  const endpointLimit = capability?.provider_output_limit;
  const parsedManual = parseTokenField(manualLimit);
  const ceiling = endpointLimit ?? parsedManual.value;
  const outputValue = Number(maxOutputTokens);
  const exceedsLimit = ceiling !== null && outputValue > ceiling;
  const invalidManual = endpointLimit == null && !parsedManual.valid;
  const preset = !maxOutputTokens ? "" : outputValue === ceiling ? "endpoint"
    : OUTPUT_PRESETS.includes(outputValue) ? String(outputValue) : "custom";
  const protocolKey = requestProtocol === "chat_completions" || requestProtocol === "responses" ? requestProtocol : null;
  const configuredReasoningLevels = protocolKey
    ? parameterConfig.reasoning_levels_by_protocol?.[protocolKey] ?? (Object.keys(parameterConfig.reasoning_levels_by_protocol || {}).length ? [] : parameterConfig.reasoning_levels)
    : parameterConfig.reasoning_levels;
  const savedReasoningLevel = protocolKey
    ? capability?.reasoning_levels_by_protocol?.[protocolKey] ?? (Object.keys(capability?.reasoning_levels_by_protocol || {}).length ? "" : capability?.reasoning_level ?? "")
    : capability?.reasoning_level ?? "";
  const savedReasoningExclusions = protocolKey
    ? capability?.reasoning_level_exclusions_by_protocol?.[protocolKey] ?? (Object.keys(capability?.reasoning_level_exclusions_by_protocol || {}).length ? [] : capability?.reasoning_level_exclusions ?? [])
    : capability?.reasoning_level_exclusions ?? [];
  const capabilityExclusionsKey = savedReasoningExclusions.join("\u0000");
  const configuredReasoningLevelsKey = configuredReasoningLevels.map((level) => level.id).join("\u0000");
  const availableReasoningLevels = configuredReasoningLevels.filter((level) => !reasoningLevelExclusions.includes(level.id));
  const excludedReasoningLevels = configuredReasoningLevels.filter((level) => reasoningLevelExclusions.includes(level.id));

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
    setContextWindowDirty(false);
    setVisionState(capability?.vision_state ?? "unknown");
    setVisionStateDirty(false);
    setTemperature(String(capability?.temperature ?? profileTemperature));
    const configuredLevelIds = new Set(configuredReasoningLevels.map((level) => level.id));
    const exclusions = savedReasoningExclusions.filter((id) => configuredLevelIds.has(id));
    setReasoningLevelExclusions(exclusions);
    setReasoningLevelToAdd("");
    setReasoningLevel(savedReasoningLevel && configuredLevelIds.has(savedReasoningLevel) && !exclusions.includes(savedReasoningLevel) ? savedReasoningLevel : "");
    setError(null);
  }, [profileId, modelId, capability?.context_window, capability?.vision_state, capability?.temperature, savedReasoningLevel, capabilityExclusionsKey, configuredReasoningLevelsKey, profileTemperature, syncToken]);

  // Discovering context and vision capabilities must not replace a pending output limit.
  useLayoutEffect(() => {
    setMaxOutputTokens(tokenFieldValue(capability?.max_output_tokens));
  }, [profileId, modelId, capability?.max_output_tokens]);

  useLayoutEffect(() => {
    setManualLimit(tokenFieldValue(capability?.manual_output_limit));
  }, [profileId, modelId, capability?.manual_output_limit, endpointLimit]);

  // The "just restored" note belongs to the probe alone, so only a different
  // model, profile, or a fresh fetch clears it.
  useLayoutEffect(() => {
    setRestored(false);
  }, [profileId, modelId, syncToken]);

  async function saveCapability() {
    setError(null);
    setRestored(false);
    if (invalidManual || exceedsLimit) return;
    if (!modelId) {
      setError(t("chat.selectModelCapability"));
      return;
    }

    const contextWindowValue = parseTokenField(contextWindow);
    if (!contextWindowValue.valid) {
      setError(t("chat.contextWindowPositive"));
      return;
    }
    const outputLimit = parseTokenField(maxOutputTokens);
    if (!outputLimit.valid) {
      setError(t("chat.maxOutputTokensPositive"));
      return;
    }
    const temperatureValue = Number(temperature);
    if (parameterConfig.temperature_supported && (!temperature.trim() || !Number.isFinite(temperatureValue)
      || temperatureValue < parameterConfig.temperature_min
      || temperatureValue > parameterConfig.temperature_max)) {
      setError(t("chat.temperatureOutOfRange", { min: parameterConfig.temperature_min, max: parameterConfig.temperature_max }));
      return;
    }

    setSaving(true);
    try {
      const input: ModelCapabilityInput = {
        model_id: modelId,
        temperature: parameterConfig.temperature_supported ? temperatureValue : null,
        reasoning_level: reasoningLevel || null,
        reasoning_level_exclusions: reasoningLevelExclusions,
        ...(protocolKey ? { request_protocol: requestProtocol } : {}),
      };
      if (contextWindowDirty) input.context_window = contextWindowValue.value;
      if (endpointLimit == null && parsedManual.value !== (capability?.manual_output_limit ?? null)) {
        input.manual_output_limit = parsedManual.value;
      }
      if (outputLimit.value !== (capability?.max_output_tokens ?? null)) input.max_output_tokens = outputLimit.value;
      if (visionStateDirty) input.vision_state = visionState;
      const saved = await api.saveModelCapability(profileId, input);
      setContextWindowDirty(false);
      setVisionStateDirty(false);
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
      setContextWindowDirty(false);
      setVisionState(restored.vision_state);
      setVisionStateDirty(false);
      setRestored(true);
      onCapabilitySaved(restored);
      await onSaved();
    } catch (reason) {
      if (generation === autoRequestGeneration.current) setError(capabilityError(reason));
    } finally {
      if (generation === autoRequestGeneration.current) setRestoring(false);
    }
  }

  return <section className="model-capability-editor" aria-label={t("chat.modelCapabilities")}>
    <div className="model-capability-controls">
      <label className="model-capability-model">{t("chat.capabilityModel")}
        <select value={modelId} onChange={(event) => setModelId(event.target.value)} disabled={!modelIds.length}>
          {!modelIds.length && <option value="">{t("chat.noModelsConfiguredOption")}</option>}
          {modelIds.map((id) => <option key={id} value={id}>{id}</option>)}
        </select>
      </label>
      <label className="model-capability-context"><span className="capability-field-heading">{t("chat.contextWindowTokens")}<span className={`capability-source-badge ${source}`} title={t("chat.capabilitySource", { source })}>{sourceLabel}</span></span><input type="number" min="1" step="1" inputMode="numeric" aria-label={t("chat.contextWindowTokens")} value={contextWindow} onChange={(event) => { const value = event.target.value; const parsed = parseTokenField(value); setContextWindow(value); setContextWindowDirty(!parsed.valid || parsed.value !== (capability?.context_window ?? null)); setRestored(false); }} placeholder="e.g. 32768" /><small>{t("chat.contextWindowHint")}</small></label>
      <label className="model-capability-limit">
        <span className="capability-field-heading">{t("chat.modelOutputLimit")}
          {endpointLimit != null && <span className="capability-source-badge provider">{t("chat.capabilitySourceProvider")}</span>}
        </span>
        <input type="number" min="1" step="1" inputMode="numeric" aria-label={t("chat.modelOutputLimit")}
          value={endpointLimit ?? manualLimit} readOnly={endpointLimit != null} disabled={saving || restoring || !modelId}
          aria-invalid={invalidManual} placeholder={t("chat.outputLimitUnknown")}
          onChange={(event) => { setManualLimit(event.target.value); setRestored(false); }} />
        <small role={invalidManual ? "alert" : undefined}>{t(invalidManual ? "chat.manualLimitInvalid"
          : endpointLimit != null ? "chat.outputLimitDetected" : "chat.manualLimitHint")}</small>
      </label>
      <div className="model-capability-output">
        <label className="capability-field-heading" htmlFor={outputId}>{t("chat.maxOutputTokens")}</label>
        <div className="model-output-controls">
          <select aria-label={t("chat.outputPreset")} value={preset} disabled={saving || !modelId}
            onChange={(event) => {
              const value = event.target.value;
              if (value === "custom") {
                outputInput.current?.focus();
                outputInput.current?.select();
                return;
              }
              setMaxOutputTokens(value === "endpoint" ? tokenFieldValue(ceiling) : value);
              setRestored(false);
            }}>
            <option value="">{t("chat.maxOutputTokensDefault")}</option>
            {OUTPUT_PRESETS.map((value) => <option key={value} value={value}
              disabled={ceiling != null && value > ceiling}>{value / 1024}K</option>)}
            {ceiling != null && <option value="endpoint">{t(endpointLimit != null ? "chat.outputEndpoint" : "chat.useModelLimit")}</option>}
            <option value="custom">{t("chat.outputCustom")}</option>
          </select>
          <input id={outputId} ref={outputInput} type="number" min="1" step="1" inputMode="numeric"
            max={ceiling ?? undefined} aria-invalid={exceedsLimit}
            aria-describedby={outputId + "-hint"} value={maxOutputTokens} placeholder={t("chat.maxOutputTokensDefault")}
            disabled={saving || !modelId} onChange={(event) => { setMaxOutputTokens(event.target.value); setRestored(false); }} />
        </div>
        <small id={outputId + "-hint"} role={exceedsLimit ? "alert" : undefined}>{exceedsLimit && ceiling !== null
          ? t("chat.outputAboveLimit", { limit: ceiling })
          : t("chat.maxOutputTokensHint")}</small>
      </div>
      {parameterConfig.temperature_supported && <label className="model-capability-temperature">{t("chat.modelTemperature")}<input type="number" min={parameterConfig.temperature_min} max={parameterConfig.temperature_max} step={parameterConfig.temperature_step} inputMode="decimal" value={temperature} onChange={(event) => setTemperature(event.target.value)} /><small>{t("chat.modelTemperatureHint", { step: parameterConfig.temperature_step })}</small></label>}
      <label className="model-capability-reasoning">{t("chat.modelReasoningLevel")}<select value={reasoningLevel} onChange={(event) => setReasoningLevel(event.target.value)} disabled={saving || restoring || !modelId}>
        <option value="">{t("chat.reasoningModelDefault")}</option>
        {availableReasoningLevels.map((level) => <option key={level.id} value={level.id}>{level.label}</option>)}
      </select><small>{t("chat.modelReasoningLevelHint")}</small></label>
      <div className="model-capability-vision-area model-capability-vision">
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
              onClick={() => { setVisionState(state); setVisionStateDirty(state !== (capability?.vision_state ?? "unknown")); setRestored(false); }}
              disabled={saving || restoring || !modelId}
            ><StateIcon size={16} aria-hidden="true" /></button>;
          })}
        </div>
        <small>{visionStateOptionTitle(t, visionState)}</small>
      </div>
      <button type="button" className="model-capability-auto" onClick={() => void restoreAutoCapability()} disabled={saving || restoring || !modelId} title={t("chat.restoreAutoCapabilityHint")}>{restoring ? t("chat.restoringAutoCapability") : t("chat.restoreAutoCapability")}</button>
      <div className="model-capability-save"><button type="button" className="primary" onClick={() => void saveCapability()} disabled={saving || restoring || !modelId || invalidManual || exceedsLimit}>{saving ? t("common.saving") : t("chat.saveModelCapability")}</button></div>
      {configuredReasoningLevels.length > 0 && <section className="model-reasoning-levels" aria-label={t("chat.modelReasoningAvailability")}>
      <div className="model-reasoning-levels-heading">
        <span>{t("chat.modelAvailableReasoningLevels")}</span>
        <small>{t("chat.modelAvailableReasoningLevelsHint")}</small>
      </div>
      <div className="model-reasoning-level-list" role="list">
        {availableReasoningLevels.map((level) => <div className="model-reasoning-level-item" role="listitem" key={level.id}>
          <span>{level.label}</span>
          <button type="button" aria-label={t("chat.removeModelReasoningLevel", { level: level.label })} title={t("chat.removeModelReasoningLevel", { level: level.label })} onClick={() => {
            setReasoningLevelExclusions((current) => [...current, level.id]);
            if (reasoningLevel === level.id) setReasoningLevel("");
            setReasoningLevelToAdd("");
            setRestored(false);
          }} disabled={saving || restoring}>
            <Minus size={16} aria-hidden="true" />
          </button>
        </div>)}
        {availableReasoningLevels.length === 0 && <small>{t("chat.noModelReasoningLevels")}</small>}
      </div>
      {excludedReasoningLevels.length > 0 && <div className="model-reasoning-level-add">
        <label>{t("chat.addModelReasoningLevel")}
          <select aria-label={t("chat.addModelReasoningLevel")} value={reasoningLevelToAdd} onChange={(event) => setReasoningLevelToAdd(event.target.value)} disabled={saving || restoring}>
            <option value="">{t("chat.chooseModelReasoningLevel")}</option>
            {excludedReasoningLevels.map((level) => <option key={level.id} value={level.id}>{level.label}</option>)}
          </select>
        </label>
        <button type="button" aria-label={t("chat.addModelReasoningLevelAction")} title={t("chat.addModelReasoningLevelAction")} onClick={() => {
          if (!reasoningLevelToAdd) return;
          setReasoningLevelExclusions((current) => current.filter((id) => id !== reasoningLevelToAdd));
          setReasoningLevelToAdd("");
          setRestored(false);
        }} disabled={saving || restoring || !reasoningLevelToAdd}>
          <Plus size={16} aria-hidden="true" />
        </button>
      </div>}
      </section>}
    </div>
    {restored && <p className="model-capability-restored" role="status">{t("chat.restoreAutoCapabilitySaved")}</p>}
    {error && <div className="form-error" role="alert">{error}</div>}
  </section>;
}
