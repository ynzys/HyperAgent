import { Fragment, FormEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Check, ChevronDown, CircleArrowUp, CircleStop, Hand, MessageSquareText, ShieldAlert } from "lucide-react";
import { api, type PermissionPolicy, type Profile, type Project, type ProjectPermissionPreset } from "./api";
import { ContextUsageIndicator } from "./ContextUsageIndicator";
import { ModelPicker } from "./ModelPicker";
import { PERMISSION_PRESET_LABELS, PERMISSION_PRESETS, presetForPolicy } from "./permissionPresets";

type ComposerProps = {
  conversationId: string;
  project: Project | null;
  queueCount: number;
  archived: boolean;
  runActive: boolean;
  compacting: boolean;
  cancelling: boolean;
  canStop: boolean;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  contextCapabilityKey: string;
  modelSelectionDisabled: boolean;
  conversationRevision: string;
  projectPolicyVersion: number;
  onSend: (content: string) => Promise<void>;
  onCompact: () => Promise<void>;
  onCancel: () => void;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
};

export function Composer({ conversationId, project, queueCount, archived, runActive, compacting, cancelling, canStop, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, contextCapabilityKey, modelSelectionDisabled, conversationRevision, projectPolicyVersion, onSend, onCompact, onCancel, onModelSelect }: ComposerProps) {
  const [draft, setDraft] = useState("");
  const [toolMenuOpen, setToolMenuOpen] = useState(false);
  const [projectPermissionPolicy, setProjectPermissionPolicy] = useState<PermissionPolicy | null>(null);
  const [toolPolicyLoading, setToolPolicyLoading] = useState(false);
  const [toolPolicySaving, setToolPolicySaving] = useState(false);
  const [toolPolicyError, setToolPolicyError] = useState<string | null>(null);
  const toolMenuRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const policyRequestVersionRef = useRef(0);
  const contextModelKey = `${selectedProfileId}:${selectedModelId}:${contextCapabilityKey}`;

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "0px";
    textarea.style.height = `${Math.max(textarea.scrollHeight, 64)}px`;
  }, [draft]);

  useEffect(() => {
    setDraft("");
    setToolMenuOpen(false);
    setToolPolicyError(null);
  }, [conversationId]);

  useEffect(() => {
    const requestVersion = ++policyRequestVersionRef.current;
    if (!project) {
      setProjectPermissionPolicy(null);
      setToolPolicyLoading(false);
      setToolPolicyError(null);
      return;
    }
    const controller = new AbortController();
    setProjectPermissionPolicy(null);
    setToolPolicyLoading(true);
    setToolPolicyError(null);
    void api.projectPermissionPolicy(project.id, controller.signal)
      .then((policy) => {
        if (controller.signal.aborted || requestVersion !== policyRequestVersionRef.current) return;
        setProjectPermissionPolicy(policy);
        setToolPolicyError(null);
      })
      .catch(() => {
        if (controller.signal.aborted || requestVersion !== policyRequestVersionRef.current) return;
        setProjectPermissionPolicy(null);
        setToolPolicyError("Unable to load the current project policy.");
      })
      .finally(() => {
        if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false);
      });
    return () => { controller.abort(); };
  }, [project?.id, projectPolicyVersion]);

  useEffect(() => {
    if (!toolMenuOpen || !project || toolPolicySaving) return;
    const controller = new AbortController();
    const requestVersion = ++policyRequestVersionRef.current;
    const hadPolicy = projectPermissionPolicy !== null;
    setToolPolicyLoading(true);
    setToolPolicyError(null);
    void api.projectPermissionPolicy(project.id, controller.signal)
      .then((policy) => {
        if (controller.signal.aborted || requestVersion !== policyRequestVersionRef.current) return;
        setProjectPermissionPolicy(policy);
        setToolPolicyError(null);
      })
      .catch(() => {
        if (controller.signal.aborted || requestVersion !== policyRequestVersionRef.current) return;
        if (!hadPolicy) setProjectPermissionPolicy(null);
        setToolPolicyError("Unable to load the current project policy.");
      })
      .finally(() => {
        if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false);
      });
    return () => { controller.abort(); };
  }, [project?.id, toolMenuOpen, toolPolicySaving]);

  useEffect(() => {
    if (!toolMenuOpen) return;
    function closeOnOutsidePointer(event: PointerEvent) {
      if (event.target instanceof Node && !toolMenuRef.current?.contains(event.target)) setToolMenuOpen(false);
    }
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setToolMenuOpen(false);
    }
    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [toolMenuOpen]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if (!content || archived) return;
    setDraft("");
    void onSend(content);
  }

  async function setProjectPermissionPreset(preset: ProjectPermissionPreset) {
    if (!project || !projectPermissionPolicy || toolPolicySaving) return;
    if (presetForPolicy(projectPermissionPolicy) === preset) {
      setToolMenuOpen(false);
      return;
    }
    setToolPolicySaving(true);
    setToolPolicyError(null);
    try {
      const saved = await api.saveProjectPermissionPreset(project.id, preset);
      setProjectPermissionPolicy(saved);
      setToolMenuOpen(false);
    } catch (reason) {
      setToolPolicyError((reason as Error).message || "Unable to save the project permission.");
    } finally {
      setToolPolicySaving(false);
    }
  }

  const selectedPermissionPreset = projectPermissionPolicy ? presetForPolicy(projectPermissionPolicy) : null;
  const toolPermissionUnavailable = !project || !projectPermissionPolicy || toolPolicyLoading || toolPolicySaving;
  const toolPermissionLabel = !project
    ? "No project"
    : toolPolicyLoading || (!projectPermissionPolicy && !toolPolicyError)
      ? "Loading permission..."
      : projectPermissionPolicy
        ? (selectedPermissionPreset
          ? PERMISSION_PRESET_LABELS[selectedPermissionPreset]
          : "Custom")
        : "Permission unavailable";

  return <form className="composer" onSubmit={submit}>
    <div className="composer-status-row">
      <div className="queue-status" role="status">Queue: {queueCount}{queueCount === 1 ? " message" : " messages"}</div>
      <ContextUsageIndicator conversationId={conversationId} draft={draft} conversationRevision={conversationRevision} modelSelectionKey={contextModelKey} canCompact={!archived && !runActive} compacting={compacting} onCompact={() => void onCompact()} />
    </div>
    <div className="composer-input-wrap">
      <textarea ref={textareaRef} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={archived ? "Restore this chat to continue" : runActive ? "Run active - type to queue a reply" : "Ask about this project..."} disabled={archived} rows={1} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
      <div className="composer-controls">
        <div className="composer-tool-menu-anchor" ref={toolMenuRef}>
          <button type="button" className={`composer-tool-selector${selectedPermissionPreset === "full_access" ? " full-access" : ""}`} onClick={() => setToolMenuOpen((current) => !current)} disabled={archived} aria-label={`Project tool permission: ${toolPermissionLabel}`} aria-busy={toolPolicyLoading} aria-expanded={toolMenuOpen} aria-haspopup="menu" aria-controls="project-tool-permissions-menu"><span>{toolPermissionLabel}</span><ChevronDown size={15} aria-hidden="true" /></button>
          {toolMenuOpen && <div id="project-tool-permissions-menu" className="composer-capability-menu" role="menu" aria-label="Project tool permissions">
            {PERMISSION_PRESETS.map((preset, index) => <Fragment key={preset.id}>
              {index === 1 && <div className="composer-capability-separator" />}
              <button type="button" className={`composer-capability-option${preset.id === "full_access" ? " full-access" : ""}${selectedPermissionPreset === preset.id ? " selected" : ""}`} role="menuitemradio" aria-checked={selectedPermissionPreset === preset.id} disabled={toolPermissionUnavailable} onClick={() => void setProjectPermissionPreset(preset.id)}>
                {preset.id === "chat_only" ? <MessageSquareText size={19} aria-hidden="true" /> : preset.id === "controlled" ? <Hand size={19} aria-hidden="true" /> : <ShieldAlert size={19} aria-hidden="true" />}
                <span className="composer-capability-copy"><strong>{preset.title}</strong><small>{preset.detail}</small></span>
                {selectedPermissionPreset === preset.id && <Check className="composer-capability-check" size={18} aria-hidden="true" />}
              </button>
            </Fragment>)}
            {toolPolicyError && <div className="composer-capability-error" role="alert">{toolPolicyError}</div>}
          </div>}
        </div>
        <div className="composer-controls-spacer" />
        <ModelPicker conversationId={conversationId} profiles={profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} disabled={modelSelectionDisabled} onSelect={onModelSelect} />
        {runActive
          ? (cancelling ? <span className="composer-btn cancelling">Stopping...</span> : <button type="button" className="composer-btn stop" onClick={onCancel} disabled={!canStop} title="Stop run" aria-label="Stop run"><CircleStop size={28} strokeWidth={1.5} /></button>)
          : <button type="submit" className="composer-btn send" disabled={!draft.trim() || archived} title="Send message" aria-label="Send message"><CircleArrowUp size={28} strokeWidth={1.5} /></button>}
      </div>
    </div>
  </form>;
}
