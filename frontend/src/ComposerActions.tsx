import { CircleArrowUp, CircleStop } from "lucide-react";
import type { ModelCapability, Profile, VisionInputState } from "./api";
import { ModelPicker } from "./ModelPicker";
import { useI18n } from "./i18n";

type ComposerActionsProps = {
  conversationId: string;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  selectedModelCapability?: ModelCapability;
  modelSelectionDisabled: boolean;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
  onVisionStateChange?: (profileId: string, modelId: string, visionState: VisionInputState) => Promise<void>;
  runActive: boolean;
  cancelling: boolean;
  canStop: boolean;
  submitDisabled: boolean;
  onCancel: () => void;
};

export function ComposerActions({ conversationId, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, selectedModelCapability, modelSelectionDisabled, onModelSelect, onVisionStateChange, runActive, cancelling, canStop, submitDisabled, onCancel }: ComposerActionsProps) {
  const { t } = useI18n();
  return <>
    <div className="composer-controls-spacer" />
    <ModelPicker conversationId={conversationId} profiles={profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} selectedModelCapability={selectedModelCapability} disabled={modelSelectionDisabled} onSelect={onModelSelect} onVisionStateChange={onVisionStateChange} />
    {runActive
      ? (cancelling
        ? <button type="button" className="composer-btn cancelling" disabled title={t("chat.stopping")} aria-label={t("chat.stopping")}>{t("chat.stopping")}</button>
        : <button type="button" className="composer-btn stop" onClick={onCancel} disabled={!canStop} title={t("chat.stopRun")} aria-label={t("chat.stopRun")}><CircleStop size={28} strokeWidth={1.5} /></button>)
      : <button type="submit" className="composer-btn send" disabled={submitDisabled} title={t("chat.sendMessage")} aria-label={t("chat.sendMessage")}><CircleArrowUp size={28} strokeWidth={1.5} /></button>}
  </>;
}
