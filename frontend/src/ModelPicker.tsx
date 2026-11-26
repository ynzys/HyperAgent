import { useEffect, useRef, useState } from "react";
import { Bot, Check, ChevronDown, ChevronLeft, X } from "lucide-react";
import type { ModelCapability, Profile, VisionInputState } from "./api";
import { usePopupClose } from "./usePopupClose";
import { focusFirstMenuItem, handleMenuKeyDown, restoreTriggerFocus } from "./menu-focus";
import { useI18n } from "./i18n";
import { visionStateHint, visionStateLabel, VISION_STATE_ICONS, VISION_STATES } from "./vision-state";

type ModelPickerProps = {
  conversationId: string;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  selectedModelCapability?: ModelCapability;
  disabled: boolean;
  onRefreshDirectory?: () => Promise<ModelDirectorySnapshot>;
  onSelect: (profileId: string, modelId: string) => Promise<void>;
  onVisionStateChange?: (profileId: string, modelId: string, visionState: VisionInputState) => Promise<void>;
};

export type ModelDirectorySnapshot = { profiles: Profile[]; modelIdsByProfile: Record<string, string[]> };

export function ModelPicker({ conversationId, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, selectedModelCapability, disabled, onRefreshDirectory, onSelect, onVisionStateChange }: ModelPickerProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<"profiles" | "models">("profiles");
  const [pendingProfileId, setPendingProfileId] = useState(selectedProfileId);
  const [directory, setDirectory] = useState<ModelDirectorySnapshot | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [visionSaving, setVisionSaving] = useState(false);
  const [visionMenuOpen, setVisionMenuOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const visionRootRef = useRef<HTMLDivElement>(null);
  const visionMarkerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const visionMenuRef = useRef<HTMLDivElement>(null);
  const pickerProfiles = directory?.profiles ?? profiles;
  const pickerModelIdsByProfile = directory?.modelIdsByProfile ?? modelIdsByProfile;
  const pendingProfile = pickerProfiles.find((profile) => profile.id === pendingProfileId);
  const pendingModels = pendingProfile
    ? [...new Set([pendingProfile.model, ...(pickerModelIdsByProfile[pendingProfile.id] || [])].filter(Boolean))]
    : [];
  const isDisabled = disabled || (!pickerProfiles.length && !onRefreshDirectory) || submitting || visionSaving;
  const visionDisabled = disabled || submitting || visionSaving || !selectedProfileId || !selectedModelId || !onVisionStateChange;
  const label = selectedModelId || t("chat.chooseModel");
  const visionState: VisionInputState = selectedModelCapability?.vision_state ?? "unknown";
  const visionTitle = t("chat.visionMarkerTitle", { state: visionStateLabel(t, visionState) });
  const VisionIcon = VISION_STATE_ICONS[visionState];

  useEffect(() => {
    setOpen(false);
    setVisionMenuOpen(false);
    setStep("profiles");
    setPendingProfileId(selectedProfileId);
  }, [conversationId, selectedProfileId]);

  usePopupClose(rootRef, () => setOpen(false), { active: open, capture: true });
  usePopupClose(visionRootRef, () => setVisionMenuOpen(false), { active: visionMenuOpen, capture: true });

  useEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => focusFirstMenuItem(menuRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [open, step]);

  useEffect(() => {
    if (!visionMenuOpen) return;
    const frame = window.requestAnimationFrame(() => focusFirstMenuItem(visionMenuRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [visionMenuOpen]);

  async function openPicker() {
    let refreshed: ModelDirectorySnapshot | null = null;
    if (onRefreshDirectory) {
      setSubmitting(true);
      try {
        refreshed = await onRefreshDirectory();
        setDirectory(refreshed);
      } catch {
        return;
      } finally {
        setSubmitting(false);
      }
    }
    const availableProfiles = refreshed?.profiles ?? pickerProfiles;
    const initialProfileId = availableProfiles.some((profile) => profile.id === selectedProfileId)
      ? selectedProfileId
      : availableProfiles[0]?.id || "";
    setPendingProfileId(initialProfileId);
    setStep("profiles");
    setVisionMenuOpen(false);
    setOpen(true);
  }

  function closePicker() {
    setOpen(false);
  }

  async function selectModel(modelId: string) {
    if (!pendingProfile || submitting) return;
    if (pendingProfile.id === selectedProfileId && modelId === selectedModelId) {
      setOpen(false);
      return;
    }
    setSubmitting(true);
    try {
      await onSelect(pendingProfile.id, modelId);
      setOpen(false);
      setVisionMenuOpen(false);
    } finally {
      setSubmitting(false);
    }
  }

  async function changeVisionState(next: VisionInputState) {
    setVisionMenuOpen(false);
    if (visionDisabled || !onVisionStateChange || next === visionState) return;
    setVisionSaving(true);
    try {
      await onVisionStateChange(selectedProfileId, selectedModelId, next);
    } catch {
      // The caller reports the persistence failure in the application notice.
    } finally {
      setVisionSaving(false);
    }
  }

  return <div className="model-picker" ref={rootRef}>
    <button type="button" ref={triggerRef} className="model-picker-trigger" onClick={openPicker} disabled={isDisabled} aria-haspopup="dialog" aria-expanded={open} title={label} aria-label={label}>
      <Bot size={16} />
      <span>{label}</span>
      <ChevronDown size={15} />
    </button>
    {/* Escape must dismiss the list from the marker too, not only from inside it. */}
    <div
      className="model-picker-vision"
      ref={visionRootRef}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !visionMenuOpen) return;
        event.stopPropagation();
        setVisionMenuOpen(false);
        restoreTriggerFocus(visionMarkerRef);
      }}
    >
      <button
        type="button"
        ref={visionMarkerRef}
        className={`model-picker-vision-marker ${visionState}`}
        aria-haspopup="menu"
        aria-expanded={visionMenuOpen}
        aria-label={visionTitle}
        title={visionTitle}
        onClick={() => { setOpen(false); setVisionMenuOpen((current) => !current); }}
        disabled={visionDisabled}
        aria-busy={visionSaving}
      ><VisionIcon size={15} aria-hidden="true" /></button>
      {visionMenuOpen && <div ref={visionMenuRef} className="model-picker-vision-menu" role="menu" aria-label={t("chat.visionInput")} onKeyDown={(event) => handleMenuKeyDown(event, visionMenuRef.current, () => setVisionMenuOpen(false), visionMarkerRef)}>
        {VISION_STATES.map((state) => {
          const StateIcon = VISION_STATE_ICONS[state];
          return <button key={state} type="button" role="menuitemradio" aria-checked={visionState === state} className={visionState === state ? "selected" : ""} title={visionStateHint(t, state)} onClick={() => void changeVisionState(state)}>
            <StateIcon size={15} aria-hidden="true" />
            <span>{visionStateLabel(t, state)}</span>
            {visionState === state && <Check size={16} />}
          </button>;
        })}
      </div>}
    </div>
    {open && <div ref={menuRef} className="model-picker-menu" role="dialog" aria-label={t("chat.chooseChatModel")} onKeyDown={(event) => handleMenuKeyDown(event, menuRef.current, closePicker, triggerRef)}>
      <div className="model-picker-menu-head">
        {step === "models"
          ? <button type="button" className="model-picker-back" onClick={() => setStep("profiles")} aria-label={t("chat.chooseApiProfile")}><ChevronLeft size={16} /></button>
          : <Bot size={16} aria-hidden="true" />}
        <strong>{step === "profiles" ? t("chat.apiProfile") : pendingProfile?.name || t("chat.modelId")}</strong>
        <button type="button" className="model-picker-close" onClick={() => { setOpen(false); restoreTriggerFocus(triggerRef); }} aria-label={t("chat.closeModelPicker")}><X size={15} /></button>
      </div>
      {step === "profiles" ? <div className="model-picker-list" role="menu">
        {pickerProfiles.map((profile) => <button key={profile.id} type="button" role="menuitem" className={profile.id === selectedProfileId ? "selected" : ""} onClick={() => { setPendingProfileId(profile.id); setStep("models"); }}>
          <span>{profile.name}</span>
          {profile.id === selectedProfileId && <Check size={16} />}
        </button>)}
      </div> : <div className="model-picker-list" role="menu">
        {pendingModels.length ? pendingModels.map((modelId) => <button key={modelId} type="button" role="menuitem" className={pendingProfileId === selectedProfileId && modelId === selectedModelId ? "selected" : ""} onClick={() => void selectModel(modelId)} disabled={submitting} title={modelId}>
          <span>{modelId}</span>
          {pendingProfileId === selectedProfileId && modelId === selectedModelId && <Check size={16} />}
        </button>) : <p className="model-picker-empty">{t("chat.noModelsConfigured")}</p>}
      </div>}
    </div>}
  </div>;
}
