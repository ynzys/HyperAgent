import { FormEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Check, ChevronDown, CircleArrowUp, CircleStop, Hand, MessageSquareText, ShieldAlert } from "lucide-react";
import { api, type PermissionDecision, type PermissionPolicy, type Profile, type Project } from "./api";
import { ContextUsageIndicator } from "./ContextUsageIndicator";
import { ModelPicker } from "./ModelPicker";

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
  onSend: (content: string, toolIds?: string[]) => Promise<void>;
  onCompact: () => Promise<void>;
  onCancel: () => void;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
};

export function Composer({ conversationId, project, queueCount, archived, runActive, compacting, cancelling, canStop, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, contextCapabilityKey, modelSelectionDisabled, conversationRevision, onSend, onCompact, onCancel, onModelSelect }: ComposerProps) {
  const [draft, setDraft] = useState("");
  const [toolMenuOpen, setToolMenuOpen] = useState(false);
  const [projectPermissionPolicy, setProjectPermissionPolicy] = useState<PermissionPolicy | null>(null);
  const [toolPolicySaving, setToolPolicySaving] = useState(false);
  const [toolPolicyError, setToolPolicyError] = useState<string | null>(null);
  const toolMenuRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const contextModelKey = `${selectedProfileId}:${selectedModelId}:${contextCapabilityKey}`;

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "0px";
    textarea.style.height = `${Math.max(textarea.scrollHeight, 46)}px`;
  }, [draft]);

  useEffect(() => {
    setDraft("");
    setToolMenuOpen(false);
    setToolPolicyError(null);
  }, [conversationId]);

  useEffect(() => {
    if (!project) {
      setProjectPermissionPolicy(null);
      setToolPolicyError(null);
      return;
    }
    let disposed = false;
    setProjectPermissionPolicy(null);
    setToolPolicyError(null);
    void api.projectPermissionPolicy(project.id)
      .then((policy) => { if (!disposed) setProjectPermissionPolicy(policy); })
      .catch(() => { if (!disposed) setToolPolicyError("Unable to load the current project policy."); });
    return () => { disposed = true; };
  }, [project?.id]);

  useEffect(() => {
    if (!toolMenuOpen || !project || toolPolicySaving) return;
    let disposed = false;
    void api.projectPermissionPolicy(project.id)
      .then((policy) => { if (!disposed) { setProjectPermissionPolicy(policy); setToolPolicyError(null); } })
      .catch(() => { if (!disposed) setToolPolicyError("Unable to load the current project policy."); });
    return () => { disposed = true; };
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
    const toolIds = projectPermissionPolicy?.workspace_read === "deny" || !project ? [] : ["workspace.read"];
    setDraft("");
    void onSend(content, toolIds);
  }

  async function setWorkspaceReadPermission(workspaceRead: PermissionDecision) {
    if (!project || !projectPermissionPolicy || toolPolicySaving) return;
    if (workspaceRead === projectPermissionPolicy.workspace_read) {
      setToolMenuOpen(false);
      return;
    }
    setToolPolicySaving(true);
    setToolPolicyError(null);
    try {
      const saved = await api.saveProjectPermissionPolicy(project.id, { ...projectPermissionPolicy, workspace_read: workspaceRead });
      setProjectPermissionPolicy(saved);
      setToolMenuOpen(false);
    } catch (reason) {
      setToolPolicyError((reason as Error).message || "Unable to save the project permission.");
    } finally {
      setToolPolicySaving(false);
    }
  }

  const workspaceReadPermission = projectPermissionPolicy?.workspace_read || "deny";
  const toolPermissionUnavailable = !project || !projectPermissionPolicy || toolPolicySaving;
  const workspaceReadLabel = workspaceReadPermission === "allow" ? "Full access" : workspaceReadPermission === "approval" ? "Request approval" : "Chat only";

  return <form className="composer" onSubmit={submit}>
    <div className="composer-status-row">
      <div className="queue-status" role="status">Queue: {queueCount}{queueCount === 1 ? " message" : " messages"}</div>
      <ContextUsageIndicator conversationId={conversationId} draft={draft} conversationRevision={conversationRevision} modelSelectionKey={contextModelKey} canCompact={!archived && !runActive} compacting={compacting} onCompact={() => void onCompact()} />
    </div>
    <div className="composer-input-wrap">
      <textarea ref={textareaRef} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={archived ? "Restore this chat to continue" : runActive ? "Run active - type to queue a reply" : "Ask about this project..."} disabled={archived} rows={1} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
      <div className="composer-controls">
        <div className="composer-tool-menu-anchor" ref={toolMenuRef}>
          <button type="button" className={`composer-tool-selector${workspaceReadPermission === "allow" ? " full-access" : ""}`} onClick={() => setToolMenuOpen((current) => !current)} disabled={archived} aria-label={`Project tool permission: ${workspaceReadLabel}`} aria-expanded={toolMenuOpen} aria-haspopup="menu" aria-controls="project-tool-permissions-menu"><span>{workspaceReadLabel}</span><ChevronDown size={15} aria-hidden="true" /></button>
          {toolMenuOpen && <div id="project-tool-permissions-menu" className="composer-capability-menu" role="menu" aria-label="Project tool permissions">
            <button type="button" className={`composer-capability-option${workspaceReadPermission === "deny" ? " selected" : ""}`} role="menuitemradio" aria-checked={workspaceReadPermission === "deny"} disabled={toolPermissionUnavailable} onClick={() => void setWorkspaceReadPermission("deny")}>
              <MessageSquareText size={19} aria-hidden="true" />
              <span className="composer-capability-copy"><strong>Chat only</strong><small>No project tools are attached.</small></span>
              {workspaceReadPermission === "deny" && <Check className="composer-capability-check" size={18} aria-hidden="true" />}
            </button>
            <div className="composer-capability-separator" />
            <button type="button" className={`composer-capability-option${workspaceReadPermission === "approval" ? " selected" : ""}`} role="menuitemradio" aria-checked={workspaceReadPermission === "approval"} disabled={toolPermissionUnavailable} onClick={() => void setWorkspaceReadPermission("approval")}>
              <Hand size={19} aria-hidden="true" />
              <span className="composer-capability-copy"><strong>Request approval</strong><small>Ask before starting a Run with project tools.</small></span>
              {workspaceReadPermission === "approval" && <Check className="composer-capability-check" size={18} aria-hidden="true" />}
            </button>
            <button type="button" className={`composer-capability-option full-access${workspaceReadPermission === "allow" ? " selected" : ""}`} role="menuitemradio" aria-checked={workspaceReadPermission === "allow"} disabled={toolPermissionUnavailable} onClick={() => void setWorkspaceReadPermission("allow")}>
              <ShieldAlert size={19} aria-hidden="true" />
              <span className="composer-capability-copy"><strong>Full access</strong><small>Allow all currently available project tools without approval.</small></span>
              {workspaceReadPermission === "allow" && <Check className="composer-capability-check" size={18} aria-hidden="true" />}
            </button>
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
