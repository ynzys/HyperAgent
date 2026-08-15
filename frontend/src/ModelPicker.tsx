import { useEffect, useRef, useState } from "react";
import { Bot, Check, ChevronDown, ChevronLeft, X } from "lucide-react";
import type { Profile } from "./api";
import { usePopupClose } from "./usePopupClose";
import { focusFirstMenuItem, handleMenuKeyDown, restoreTriggerFocus } from "./menu-focus";
import { useI18n } from "./i18n";

type ModelPickerProps = {
  conversationId: string;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  disabled: boolean;
  onSelect: (profileId: string, modelId: string) => Promise<void>;
};

export function ModelPicker({ conversationId, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, disabled, onSelect }: ModelPickerProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<"profiles" | "models">("profiles");
  const [pendingProfileId, setPendingProfileId] = useState(selectedProfileId);
  const [submitting, setSubmitting] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const pendingProfile = profiles.find((profile) => profile.id === pendingProfileId);
  const pendingModels = pendingProfile ? modelIdsByProfile[pendingProfile.id] || [] : [];
  const isDisabled = disabled || !profiles.length || submitting;
  const label = selectedModelId || t("chat.chooseModel");

  useEffect(() => {
    setOpen(false);
    setStep("profiles");
    setPendingProfileId(selectedProfileId);
  }, [conversationId, selectedProfileId]);

  usePopupClose(rootRef, () => setOpen(false), { active: open });

  useEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => focusFirstMenuItem(menuRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [open, step]);

  function openPicker() {
    setPendingProfileId(selectedProfileId || profiles[0]?.id || "");
    setStep("profiles");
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
    } finally {
      setSubmitting(false);
    }
  }

  return <div className="model-picker" ref={rootRef}>
    <button type="button" ref={triggerRef} className="model-picker-trigger" onClick={openPicker} disabled={isDisabled} aria-haspopup="dialog" aria-expanded={open} title={label}>
      <Bot size={16} />
      <span>{label}</span>
      <ChevronDown size={15} />
    </button>
    {open && <div ref={menuRef} className="model-picker-menu" role="dialog" aria-label={t("chat.chooseChatModel")} onKeyDown={(event) => handleMenuKeyDown(event, menuRef.current, closePicker, triggerRef)}>
      <div className="model-picker-menu-head">
        {step === "models"
          ? <button type="button" className="model-picker-back" onClick={() => setStep("profiles")} aria-label={t("chat.chooseApiProfile")}><ChevronLeft size={16} /></button>
          : <Bot size={16} aria-hidden="true" />}
        <strong>{step === "profiles" ? t("chat.apiProfile") : pendingProfile?.name || t("chat.modelId")}</strong>
        <button type="button" className="model-picker-close" onClick={() => { setOpen(false); restoreTriggerFocus(triggerRef); }} aria-label={t("chat.closeModelPicker")}><X size={15} /></button>
      </div>
      {step === "profiles" ? <div className="model-picker-list" role="menu">
        {profiles.map((profile) => <button key={profile.id} type="button" role="menuitem" className={profile.id === selectedProfileId ? "selected" : ""} onClick={() => { setPendingProfileId(profile.id); setStep("models"); }}>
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
