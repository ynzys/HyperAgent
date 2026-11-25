import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, Plus, Trash2 } from "lucide-react";
import type { ReasoningLevelOption } from "./api";
import { useI18n } from "./i18n";
import type { ReasoningTemplate } from "./ReasoningTemplateManager";
import { ReasoningLevelActionsMenu } from "./ReasoningLevelActionsMenu";

type ReasoningLevelEditorProps = {
  levels: ReasoningLevelOption[];
  onChange: (levels: ReasoningLevelOption[]) => void;
  sharedParameters?: Record<string, unknown>;
  onSharedParametersChange?: (parameters: Record<string, unknown>) => void;
  sharedParametersLabel?: string;
  sharedParametersHint?: string;
  onParameterValidityChange?: (valid: boolean) => void;
  templateActions?: {
    provider: ReasoningTemplate["provider"];
    requestProtocol: ReasoningTemplate["request_protocol"];
    templates: ReasoningTemplate[];
    canManageTemplates: boolean;
    onImportTemplate: (template: ReasoningTemplate) => void;
    onImportLevels: (levels: ReasoningLevelOption[]) => void;
    onManageTemplates: () => void;
    onSaveAsTemplate: () => void;
  };
};

type ParameterValueKind = "string" | "number" | "boolean" | "json";

function parameterKind(value: unknown): ParameterValueKind {
  if (typeof value === "number") return "number";
  if (typeof value === "boolean") return "boolean";
  if (typeof value === "string") return "string";
  return "json";
}

function updateLevel(levels: ReasoningLevelOption[], index: number, update: (level: ReasoningLevelOption) => ReasoningLevelOption) {
  return levels.map((level, currentIndex) => currentIndex === index ? update(level) : level);
}

export function ReasoningLevelEditor({ levels, onChange, sharedParameters, onSharedParametersChange, sharedParametersLabel, sharedParametersHint, onParameterValidityChange, templateActions }: ReasoningLevelEditorProps) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(true);
  const invalidParameterRows = useRef(new Set<string>());

  const reportParameterValidity = useCallback((rowId: string, valid: boolean) => {
    if (valid) invalidParameterRows.current.delete(rowId);
    else invalidParameterRows.current.add(rowId);
    onParameterValidityChange?.(invalidParameterRows.current.size === 0);
  }, [onParameterValidityChange]);

  function addLevel() {
    setExpanded(true);
    onChange([...levels, { id: "", label: "", parameters: { "": "" } }]);
  }

  function moveLevel(index: number, direction: -1 | 1) {
    const nextIndex = index + direction;
    if (nextIndex < 0 || nextIndex >= levels.length) return;
    const nextLevels = [...levels];
    [nextLevels[index], nextLevels[nextIndex]] = [nextLevels[nextIndex], nextLevels[index]];
    onChange(nextLevels);
  }

  function addParameter(levelIndex: number) {
    onChange(updateLevel(levels, levelIndex, (level) => ({
      ...level,
      parameters: { ...level.parameters, "": "" },
    })));
  }

  function updateParameter(levelIndex: number, oldKey: string, key: string, value: unknown) {
    const currentParameters = levels[levelIndex].parameters;
    if (key !== oldKey && Object.prototype.hasOwnProperty.call(currentParameters, key)) return false;
    onChange(updateLevel(levels, levelIndex, (level) => {
      const parameters = { ...level.parameters };
      if (key !== oldKey) delete parameters[oldKey];
      parameters[key] = value;
      return { ...level, parameters };
    }));
    return true;
  }

  function removeParameter(levelIndex: number, key: string) {
    onChange(updateLevel(levels, levelIndex, (level) => {
      if (Object.keys(level.parameters).length <= 1) return level;
      const parameters = { ...level.parameters };
      delete parameters[key];
      return { ...level, parameters };
    }));
  }

  function updateSharedParameter(oldKey: string, key: string, value: unknown) {
    const parameters = sharedParameters || {};
    if (key !== oldKey && Object.prototype.hasOwnProperty.call(parameters, key)) return false;
    const next = { ...parameters };
    if (key !== oldKey) delete next[oldKey];
    next[key] = value;
    onSharedParametersChange?.(next);
    return true;
  }

  function removeSharedParameter(key: string) {
    const next = { ...(sharedParameters || {}) };
    delete next[key];
    onSharedParametersChange?.(next);
  }

  function addSharedParameter() {
    const parameters = sharedParameters || {};
    if (Object.keys(parameters).some((key) => !key.trim())) return;
    onSharedParametersChange?.({ ...parameters, "": "" });
  }

  return <div className="reasoning-level-editor">
    {sharedParameters && onSharedParametersChange && <section className="reasoning-shared-parameters" aria-label={sharedParametersLabel}>
      <div className="reasoning-shared-parameters-heading">
        <strong>{sharedParametersLabel}</strong>
        {sharedParametersHint && <small>{sharedParametersHint}</small>}
      </div>
      <div className="reasoning-parameter-list">
        {Object.entries(sharedParameters).map(([key, value], index) => <ParameterRow
          key={`shared-${index}`}
          name={key}
          value={value}
          rowId={`shared-${index}`}
          canRemove
          onChange={(nextKey, nextValue) => updateSharedParameter(key, nextKey, nextValue)}
          onValidityChange={reportParameterValidity}
          onRemove={() => removeSharedParameter(key)}
        />)}
        <button type="button" className="reasoning-add-parameter" onClick={addSharedParameter} disabled={Object.keys(sharedParameters).some((key) => !key.trim())}><Plus size={14} aria-hidden="true" />{t("settings.addReasoningParameter")}</button>
      </div>
    </section>}
    <div className="reasoning-levels-toolbar">
      <button type="button" className="reasoning-levels-toggle" aria-expanded={expanded} onClick={() => setExpanded((current) => !current)}>
        {expanded ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
        <span className="reasoning-levels-label">{t("settings.reasoningLevels")}</span>
        {levels.length > 0 && <span className="reasoning-level-count">({levels.length})</span>}
      </button>
      <div className="reasoning-level-toolbar-actions">
        {templateActions && <ReasoningLevelActionsMenu levels={levels} {...templateActions} />}
        <button type="button" className="reasoning-add-level" onClick={addLevel}><Plus size={16} aria-hidden="true" />{t("settings.addReasoningLevel")}</button>
      </div>
    </div>
    {expanded && <>
      <small className="reasoning-levels-hint">{t("settings.reasoningLevelsHint")}</small>
      <div className="reasoning-level-list">
        {levels.map((level, levelIndex) => <section className="reasoning-level-row" key={levelIndex} aria-label={t("settings.reasoningLevelItem", { number: levelIndex + 1 })}>
          <div className="reasoning-level-fields">
            <label><span className="reasoning-level-id-label">{t("settings.reasoningLevelId")}<small>{t("settings.reasoningLevelIdHint")}</small></span><input aria-label={t("settings.reasoningLevelId")} value={level.id} onChange={(event) => onChange(updateLevel(levels, levelIndex, (item) => ({ ...item, id: event.target.value })))} placeholder="medium" /></label>
            <label>{t("settings.reasoningLevelLabel")}<input aria-label={t("settings.reasoningLevelLabel")} value={level.label} onChange={(event) => onChange(updateLevel(levels, levelIndex, (item) => ({ ...item, label: event.target.value })))} placeholder={t("settings.reasoningLevelLabelPlaceholder")} /></label>
            <div className="reasoning-level-actions">
              <button type="button" className="reasoning-level-move" onClick={() => moveLevel(levelIndex, -1)} disabled={levelIndex === 0} title={t("settings.moveReasoningLevelUp", { number: levelIndex + 1 })} aria-label={t("settings.moveReasoningLevelUp", { number: levelIndex + 1 })}><ArrowUp size={16} aria-hidden="true" /></button>
              <button type="button" className="reasoning-level-move" onClick={() => moveLevel(levelIndex, 1)} disabled={levelIndex === levels.length - 1} title={t("settings.moveReasoningLevelDown", { number: levelIndex + 1 })} aria-label={t("settings.moveReasoningLevelDown", { number: levelIndex + 1 })}><ArrowDown size={16} aria-hidden="true" /></button>
              <button type="button" className="reasoning-level-remove" onClick={() => onChange(levels.filter((_, index) => index !== levelIndex))} title={t("settings.removeReasoningLevel")} aria-label={t("settings.removeReasoningLevel")}><Trash2 size={16} aria-hidden="true" /></button>
            </div>
          </div>
          <div className="reasoning-parameter-list">
            {Object.entries(level.parameters).map(([key, value], parameterIndex) => <ParameterRow
              key={`${levelIndex}-${parameterIndex}`}
              name={key}
              value={value}
              rowId={`${levelIndex}-${parameterIndex}`}
              canRemove={Object.keys(level.parameters).length > 1}
              onChange={(nextKey, nextValue) => updateParameter(levelIndex, key, nextKey, nextValue)}
              onValidityChange={reportParameterValidity}
              onRemove={() => removeParameter(levelIndex, key)}
            />)}
            <button type="button" className="reasoning-add-parameter" onClick={() => addParameter(levelIndex)} disabled={Object.keys(level.parameters).some((key) => !key.trim())}><Plus size={14} aria-hidden="true" />{t("settings.addReasoningParameter")}</button>
          </div>
        </section>)}
        <button type="button" className="reasoning-add-level reasoning-add-level-bottom" onClick={addLevel}><Plus size={16} aria-hidden="true" />{t("settings.addReasoningLevel")}</button>
      </div>
    </>}
  </div>;
}

function ParameterRow({ name, value, rowId, canRemove, onChange, onValidityChange, onRemove }: {
  name: string;
  value: unknown;
  rowId: string;
  canRemove: boolean;
  onChange: (name: string, value: unknown) => boolean;
  onValidityChange: (rowId: string, valid: boolean) => void;
  onRemove: () => void;
}) {
  const { t } = useI18n();
  const kind = parameterKind(value);
  const nameIsValid = useRef(true);
  const jsonIsValid = useRef(true);
  const [parameterName, setParameterName] = useState(name);
  const [duplicateName, setDuplicateName] = useState(false);
  const [jsonDraft, setJsonDraft] = useState(kind === "json" ? JSON.stringify(value, null, 2) : "");
  const [invalidJson, setInvalidJson] = useState(false);

  const reportValidity = useCallback(() => {
    onValidityChange(rowId, nameIsValid.current && jsonIsValid.current);
  }, [onValidityChange, rowId]);

  useEffect(() => {
    setJsonDraft(kind === "json" ? JSON.stringify(value, null, 2) ?? "" : "");
    if (!jsonIsValid.current) {
      jsonIsValid.current = true;
      setInvalidJson(false);
      reportValidity();
    }
  }, [kind, value, reportValidity]);

  useEffect(() => {
    setParameterName(name);
    if (!nameIsValid.current) {
      nameIsValid.current = true;
      setDuplicateName(false);
      reportValidity();
    }
  }, [name, reportValidity]);

  useEffect(() => () => onValidityChange(rowId, true), [onValidityChange, rowId]);

  function changeKind(nextKind: ParameterValueKind) {
    if (!nameIsValid.current || !jsonIsValid.current) {
      nameIsValid.current = true;
      jsonIsValid.current = true;
      setParameterName(name);
      setDuplicateName(false);
      setInvalidJson(false);
      reportValidity();
    }
    if (nextKind === "number") onChange(name, 0);
    else if (nextKind === "boolean") onChange(name, false);
    else if (nextKind === "json") onChange(name, null);
    else onChange(name, "");
  }

  return <div className="reasoning-parameter-row">
    <label>{t("settings.reasoningParameterName")}<input aria-label={t("settings.reasoningParameterName")} value={parameterName} aria-invalid={duplicateName} aria-describedby={duplicateName ? `reasoning-parameter-name-error-${rowId}` : undefined} onChange={(event) => {
      const nextName = event.target.value;
      setParameterName(nextName);
      const accepted = onChange(nextName, value);
      nameIsValid.current = accepted;
      setDuplicateName(!accepted);
      reportValidity();
    }} placeholder="reasoning_effort" />{duplicateName && <small id={`reasoning-parameter-name-error-${rowId}`} className="form-error" role="alert">{t("settings.reasoningParameterNameDuplicate")}</small>}</label>
    <label>{t("settings.reasoningParameterType")}<select className="settings-select" aria-label={t("settings.reasoningParameterType")} value={kind} onChange={(event) => changeKind(event.target.value as ParameterValueKind)}>
      <option value="string">{t("settings.parameterTypeText")}</option>
      <option value="number">{t("settings.parameterTypeNumber")}</option>
      <option value="boolean">{t("settings.parameterTypeBoolean")}</option>
      <option value="json">{t("settings.parameterTypeJson")}</option>
    </select></label>
    {kind === "boolean" ? <label className="reasoning-parameter-boolean">
      <span className="reasoning-parameter-boolean-heading">
        <input type="checkbox" aria-label={t("settings.parameterValue")} checked={value as boolean} onChange={(event) => onChange(name, event.target.checked)} />
        <span>{t("settings.parameterValue")}</span>
      </span>
      <span className="reasoning-parameter-boolean-value" aria-label={t("settings.parameterValue")}>{String(value)}</span>
    </label>
      : kind === "json" ? <label className="reasoning-parameter-value">{t("settings.parameterValue")}<textarea aria-label={t("settings.parameterValue")} rows={2} value={jsonDraft} onChange={(event) => {
        const next = event.target.value;
        setJsonDraft(next);
        try {
          const parsed = JSON.parse(next);
          jsonIsValid.current = true;
          setInvalidJson(false);
          onChange(name, parsed);
        } catch {
          jsonIsValid.current = false;
          setInvalidJson(true);
        }
        reportValidity();
      }} />{invalidJson && <small className="form-error" role="alert">{t("settings.reasoningParameterJsonInvalid")}</small>}</label>
      : <label className="reasoning-parameter-value">{t("settings.parameterValue")}<input type={kind === "number" ? "number" : "text"} step={kind === "number" ? "any" : undefined} aria-label={t("settings.parameterValue")} value={String(value)} onChange={(event) => onChange(name, kind === "number" ? Number(event.target.value) : event.target.value)} /></label>}
    {canRemove && <button type="button" className="reasoning-parameter-remove" onClick={onRemove} title={t("settings.removeReasoningParameter")} aria-label={t("settings.removeReasoningParameter")}><Trash2 size={16} aria-hidden="true" /></button>}
  </div>;
}
