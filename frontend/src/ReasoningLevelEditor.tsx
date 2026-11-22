import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Plus, Trash2 } from "lucide-react";
import type { ReasoningLevelOption } from "./api";
import { useI18n } from "./i18n";

type ReasoningLevelEditorProps = {
  levels: ReasoningLevelOption[];
  onChange: (levels: ReasoningLevelOption[]) => void;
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

export function ReasoningLevelEditor({ levels, onChange }: ReasoningLevelEditorProps) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(true);

  function addLevel() {
    setExpanded(true);
    onChange([...levels, { id: "", label: "", parameters: { "": "" } }]);
  }

  function addParameter(levelIndex: number) {
    onChange(updateLevel(levels, levelIndex, (level) => ({
      ...level,
      parameters: { ...level.parameters, "": "" },
    })));
  }

  function updateParameter(levelIndex: number, oldKey: string, key: string, value: unknown) {
    onChange(updateLevel(levels, levelIndex, (level) => {
      const parameters = { ...level.parameters };
      if (key !== oldKey) delete parameters[oldKey];
      parameters[key] = value;
      return { ...level, parameters };
    }));
  }

  function removeParameter(levelIndex: number, key: string) {
    onChange(updateLevel(levels, levelIndex, (level) => {
      if (Object.keys(level.parameters).length <= 1) return level;
      const parameters = { ...level.parameters };
      delete parameters[key];
      return { ...level, parameters };
    }));
  }

  return <div className="reasoning-level-editor">
    <div className="reasoning-levels-toolbar">
      <button type="button" className="reasoning-levels-toggle" aria-expanded={expanded} onClick={() => setExpanded((current) => !current)}>
        {expanded ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
        <span className="reasoning-levels-label">{t("settings.reasoningLevels")}</span>
        {levels.length > 0 && <span className="reasoning-level-count">({levels.length})</span>}
      </button>
      <button type="button" className="reasoning-add-level" onClick={addLevel}><Plus size={16} aria-hidden="true" />{t("settings.addReasoningLevel")}</button>
    </div>
    {expanded && <>
      <small className="reasoning-levels-hint">{t("settings.reasoningLevelsHint")}</small>
      <div className="reasoning-level-list">
        {levels.map((level, levelIndex) => <section className="reasoning-level-row" key={levelIndex} aria-label={t("settings.reasoningLevelItem", { number: levelIndex + 1 })}>
          <div className="reasoning-level-fields">
            <label><span className="reasoning-level-id-label">{t("settings.reasoningLevelId")}<small>{t("settings.reasoningLevelIdHint")}</small></span><input aria-label={t("settings.reasoningLevelId")} value={level.id} onChange={(event) => onChange(updateLevel(levels, levelIndex, (item) => ({ ...item, id: event.target.value })))} placeholder="medium" /></label>
            <label>{t("settings.reasoningLevelLabel")}<input aria-label={t("settings.reasoningLevelLabel")} value={level.label} onChange={(event) => onChange(updateLevel(levels, levelIndex, (item) => ({ ...item, label: event.target.value })))} placeholder={t("settings.reasoningLevelLabelPlaceholder")} /></label>
            <button type="button" className="reasoning-level-remove" onClick={() => onChange(levels.filter((_, index) => index !== levelIndex))} title={t("settings.removeReasoningLevel")} aria-label={t("settings.removeReasoningLevel")}><Trash2 size={16} aria-hidden="true" /></button>
          </div>
          <div className="reasoning-parameter-list">
            {Object.entries(level.parameters).map(([key, value], parameterIndex) => <ParameterRow
              key={`${levelIndex}-${parameterIndex}`}
              name={key}
              value={value}
              canRemove={Object.keys(level.parameters).length > 1}
              onChange={(nextKey, nextValue) => updateParameter(levelIndex, key, nextKey, nextValue)}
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

function ParameterRow({ name, value, canRemove, onChange, onRemove }: { name: string; value: unknown; canRemove: boolean; onChange: (name: string, value: unknown) => void; onRemove: () => void }) {
  const { t } = useI18n();
  const kind = parameterKind(value);
  const [jsonDraft, setJsonDraft] = useState(kind === "json" ? JSON.stringify(value, null, 2) : "");

  useEffect(() => {
    setJsonDraft(kind === "json" ? JSON.stringify(value, null, 2) : "");
  }, [kind, value]);

  function changeKind(nextKind: ParameterValueKind) {
    if (nextKind === "number") onChange(name, 0);
    else if (nextKind === "boolean") onChange(name, false);
    else if (nextKind === "json") onChange(name, null);
    else onChange(name, "");
  }

  return <div className="reasoning-parameter-row">
    <label>{t("settings.reasoningParameterName")}<input aria-label={t("settings.reasoningParameterName")} value={name} onChange={(event) => onChange(event.target.value, value)} placeholder="reasoning_effort" /></label>
    <label>{t("settings.reasoningParameterType")}<select className="settings-select" aria-label={t("settings.reasoningParameterType")} value={kind} onChange={(event) => changeKind(event.target.value as ParameterValueKind)}>
      <option value="string">{t("settings.parameterTypeText")}</option>
      <option value="number">{t("settings.parameterTypeNumber")}</option>
      <option value="boolean">{t("settings.parameterTypeBoolean")}</option>
      <option value="json">{t("settings.parameterTypeJson")}</option>
    </select></label>
    {kind === "boolean" ? <label className="reasoning-parameter-boolean"><input type="checkbox" checked={value as boolean} onChange={(event) => onChange(name, event.target.checked)} /><span>{t("settings.parameterValue")}</span></label>
      : kind === "json" ? <label className="reasoning-parameter-value">{t("settings.parameterValue")}<textarea aria-label={t("settings.parameterValue")} rows={2} value={jsonDraft} onChange={(event) => {
        const next = event.target.value;
        setJsonDraft(next);
        try { onChange(name, JSON.parse(next)); } catch { /* Keep incomplete JSON in the editor until it becomes valid. */ }
      }} /></label>
      : <label className="reasoning-parameter-value">{t("settings.parameterValue")}<input type={kind === "number" ? "number" : "text"} step={kind === "number" ? "any" : undefined} aria-label={t("settings.parameterValue")} value={String(value)} onChange={(event) => onChange(name, kind === "number" ? Number(event.target.value) : event.target.value)} /></label>}
    {canRemove && <button type="button" className="reasoning-parameter-remove" onClick={onRemove} title={t("settings.removeReasoningParameter")} aria-label={t("settings.removeReasoningParameter")}><Trash2 size={16} aria-hidden="true" /></button>}
  </div>;
}
