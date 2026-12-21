import { ArrowUp, Check, ChevronDown, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ModelCapability, Profile, ReasoningLevelOption, VisionInputState } from "./api";
import { ModelPicker, type ModelDirectorySnapshot } from "./ModelPicker";
import { CpuAiIcon } from "./CpuAiIcon";
import { focusFirstMenuItem, handleMenuKeyDown, restoreTriggerFocus } from "./menu-focus";
import { usePopupClose } from "./usePopupClose";
import { useI18n } from "./i18n";

type ComposerActionsProps = {
  conversationId: string;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  selectedModelCapability?: ModelCapability;
  reasoningLevels: ReasoningLevelOption[];
  modelDefaultReasoningLevel?: ReasoningLevelOption;
  reasoningLevelOverride: string;
  onReasoningLevelChange: (level: string) => void;
  modelSelectionDisabled: boolean;
  onRefreshModelDirectory?: () => Promise<ModelDirectorySnapshot>;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
  onVisionStateChange?: (profileId: string, modelId: string, visionState: VisionInputState) => Promise<void>;
  runActive: boolean;
  cancelling: boolean;
  canStop: boolean;
  submitDisabled: boolean;
  onCancel: () => void;
};

export function ComposerActions({ conversationId, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, selectedModelCapability, reasoningLevels, modelDefaultReasoningLevel, reasoningLevelOverride, onReasoningLevelChange, modelSelectionDisabled, onRefreshModelDirectory, onModelSelect, onVisionStateChange, runActive, cancelling, canStop, submitDisabled, onCancel }: ComposerActionsProps) {
  const { t } = useI18n();
  const [reasoningMenuOpen, setReasoningMenuOpen] = useState(false);
  const reasoningRootRef = useRef<HTMLDivElement>(null);
  const reasoningTriggerRef = useRef<HTMLButtonElement>(null);
  const reasoningMenuRef = useRef<HTMLDivElement>(null);
  const selectedReasoningLevel = reasoningLevels.find((level) => level.id === reasoningLevelOverride);
  const defaultReasoningLabel = t("chat.reasoningModelDefault");
  const reasoningLabel = selectedReasoningLevel?.label || defaultReasoningLabel;
  const defaultOptionLabel = defaultReasoningLabel;

  usePopupClose(reasoningRootRef, () => setReasoningMenuOpen(false), { active: reasoningMenuOpen, capture: true });

  useEffect(() => {
    if (!reasoningMenuOpen) return;
    const frame = window.requestAnimationFrame(() => focusFirstMenuItem(reasoningMenuRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [reasoningMenuOpen]);

  function selectReasoningLevel(level: string) {
    onReasoningLevelChange(level);
    setReasoningMenuOpen(false);
    restoreTriggerFocus(reasoningTriggerRef);
  }

  return <div className="composer-actions">
    {reasoningLevels.length > 0 && <div className="composer-reasoning-picker" ref={reasoningRootRef}>
      <button
        type="button"
        ref={reasoningTriggerRef}
        className="composer-reasoning-trigger"
        aria-label={t("chat.reasoningLevel")}
        aria-haspopup="menu"
        aria-expanded={reasoningMenuOpen}
        title={`${t("chat.reasoningLevel")}: ${reasoningLabel}`}
        disabled={modelSelectionDisabled}
        onClick={() => setReasoningMenuOpen((open) => !open)}
        onKeyDown={(event) => {
          if (event.key !== "Escape" || !reasoningMenuOpen) return;
          event.stopPropagation();
          setReasoningMenuOpen(false);
          restoreTriggerFocus(reasoningTriggerRef);
        }}
      >
        <CpuAiIcon size={16} aria-hidden="true" />
        <span>{reasoningLabel}</span>
        <ChevronDown size={15} aria-hidden="true" />
      </button>
      {reasoningMenuOpen && <div
        className="composer-reasoning-menu"
        ref={reasoningMenuRef}
        role="menu"
        aria-label={t("chat.reasoningLevel")}
        onKeyDown={(event) => handleMenuKeyDown(event, reasoningMenuRef.current, () => setReasoningMenuOpen(false), reasoningTriggerRef)}
      >
        <button type="button" role="menuitemradio" aria-checked={!reasoningLevelOverride} className={!reasoningLevelOverride ? "selected" : ""} onClick={() => selectReasoningLevel("")}>
          <span>{defaultOptionLabel}</span>
          {!reasoningLevelOverride && <Check size={16} aria-hidden="true" />}
        </button>
        {reasoningLevels.map((level) => <button key={level.id} type="button" role="menuitemradio" aria-checked={reasoningLevelOverride === level.id} className={reasoningLevelOverride === level.id ? "selected" : ""} onClick={() => selectReasoningLevel(level.id)}>
          <span>{level.label}</span>
          {reasoningLevelOverride === level.id && <Check size={16} aria-hidden="true" />}
        </button>)}
      </div>}
    </div>}
    <ModelPicker conversationId={conversationId} profiles={profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} selectedModelCapability={selectedModelCapability} disabled={modelSelectionDisabled} onRefreshDirectory={onRefreshModelDirectory} onSelect={onModelSelect} onVisionStateChange={onVisionStateChange} />
    {runActive
      ? <>
        {cancelling
          ? <button type="button" className="composer-btn cancelling" disabled title={t("chat.stopping")} aria-label={t("chat.stopping")}>{t("chat.stopping")}</button>
          : <button type="button" className="composer-btn stop" onClick={onCancel} disabled={!canStop} title={t("chat.stopRun")} aria-label={t("chat.stopRun")}><Square size={12} fill="currentColor" strokeWidth={1.5} /></button>}
      </>
      : <button type="submit" className="composer-btn send" disabled={submitDisabled} title={t("chat.sendMessage")} aria-label={t("chat.sendMessage")}><ArrowUp size={18} strokeWidth={2.25} /></button>}
  </div>;
}
