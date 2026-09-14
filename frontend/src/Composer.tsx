import { ClipboardEvent, FormEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Bot, Check, ChevronDown, CircleArrowUp, CircleStop, FileText, Globe, Grid2X2Plus, Hand, ImagePlus, Search, ShieldAlert, X, Zap } from "lucide-react";
import { api, type AgentCatalog, type AgentDescriptor, type AgentMode, type McpCatalog, type McpServerDescriptor, type MessageAttachment, type ModelCapability, type PermissionPolicy, type Profile, type Project, type ProjectPermissionPreset, type SkillCatalog, type SkillDescriptor } from "./api";
import { ContextUsageIndicator } from "./ContextUsageIndicator";
import { ModelPicker } from "./ModelPicker";
import { PERMISSION_PRESETS, presetForPolicy } from "./permissionPresets";
import { useI18n } from "./i18n";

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
  selectedModelCapability?: ModelCapability;
  contextCapabilityKey: string;
  modelSelectionDisabled: boolean;
  conversationRevision: string;
  projectPolicyVersion: number;
  onSend: (content: string, capabilityRefs?: string[], attachments?: MessageAttachment[], agentMode?: AgentMode, explicitAgent?: string) => Promise<void>;
  onCompact: () => Promise<void>;
  onCancel: () => void;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
  onVisionInputChange?: (profileId: string, modelId: string, visionInput: boolean) => Promise<void>;
  sessionState?: ComposerSessionState;
  onSessionStateChange?: (updater: (current: ComposerSessionState) => ComposerSessionState) => void;
};

export type ComposerSessionState = {
  draft: string;
  selectedMcpRefs: string[];
  selectedAgent?: string | null;
  selectedAgents?: string[];
  agentMode?: AgentMode;
  webSearchEnabled?: boolean;
  webResearchEnabled?: boolean;
  pendingImageAttachments?: MessageAttachment[];
};

const SKILL_ACTIVATION_PREFIX = /^\/skill\s+(?:(?:global|project)\/)?[a-z0-9]+(?:-[a-z0-9]+)*\s*\n?/;
const MAX_IMAGE_ATTACHMENT_BYTES = 10 * 1024 * 1024;
const SUPPORTED_IMAGE_MEDIA_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);

function escapeRegex(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function explicitDelegateFor(content: string, selectedAgents: string[], agentMode: AgentMode) {
  if (agentMode !== "delegate") return undefined;
  return selectedAgents.find((name) => new RegExp(`(?:^|\\s)@${escapeRegex(name)}(?=$|\\s|[.,!?，。！？])`, "i").test(content));
}

function fileNames(files: File[]) {
  return files.map((file) => file.name || "unnamed image").join(", ");
}

export function Composer({ conversationId, project, queueCount, archived, runActive, compacting, cancelling, canStop, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, selectedModelCapability, contextCapabilityKey, modelSelectionDisabled, conversationRevision, projectPolicyVersion, onSend, onCompact, onCancel, onModelSelect, onVisionInputChange, sessionState, onSessionStateChange }: ComposerProps) {
  const { t } = useI18n();
  const [localSessionState, setLocalSessionState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [] });
  const [toolMenuOpen, setToolMenuOpen] = useState(false);
  const [skillMenuOpen, setSkillMenuOpen] = useState(false);
  const [projectPermissionPolicy, setProjectPermissionPolicy] = useState<PermissionPolicy | null>(null);
  const [toolPolicyLoading, setToolPolicyLoading] = useState(false);
  const [toolPolicySaving, setToolPolicySaving] = useState(false);
  const [toolPolicyError, setToolPolicyError] = useState<string | null>(null);
  const [skillCatalog, setSkillCatalog] = useState<SkillCatalog | null>(null);
  const [skillCatalogLoading, setSkillCatalogLoading] = useState(false);
  const [skillCatalogError, setSkillCatalogError] = useState<string | null>(null);
  const [agentCatalog, setAgentCatalog] = useState<AgentCatalog | null>(null);
  const [agentCatalogLoading, setAgentCatalogLoading] = useState(false);
  const [agentCatalogError, setAgentCatalogError] = useState<string | null>(null);
  const [mcpCatalog, setMcpCatalog] = useState<McpCatalog | null>(null);
  const [mcpCatalogLoading, setMcpCatalogLoading] = useState(false);
  const [mcpCatalogError, setMcpCatalogError] = useState<string | null>(null);
  const [mcpMenuOpen, setMcpMenuOpen] = useState(false);
  const [webMenuOpen, setWebMenuOpen] = useState(false);
  const [agentMenuOpen, setAgentMenuOpen] = useState(false);
  const [attachmentUploadCount, setAttachmentUploadCount] = useState(0);
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const toolMenuRef = useRef<HTMLDivElement>(null);
  const skillMenuRef = useRef<HTMLDivElement>(null);
  const mcpMenuRef = useRef<HTMLDivElement>(null);
  const webMenuRef = useRef<HTMLDivElement>(null);
  const agentMenuRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const policyRequestVersionRef = useRef(0);
  const skillCatalogRequestVersionRef = useRef(0);
  const contextModelKey = `${selectedProfileId}:${selectedModelId}:${contextCapabilityKey}`;
  const usesExternalSessionState = sessionState !== undefined && onSessionStateChange !== undefined;
  const activeSessionState = usesExternalSessionState ? sessionState : localSessionState;
  const draft = activeSessionState.draft;
  const selectedMcpRefs = activeSessionState.selectedMcpRefs;
  const selectedAgents = activeSessionState.selectedAgents?.length
    ? activeSessionState.selectedAgents
    : (activeSessionState.selectedAgent ? [activeSessionState.selectedAgent] : []);
  const selectedAgent = selectedAgents[0] || null;
  const agentMode = activeSessionState.agentMode || "direct";
  const delegateMention = agentMode === "delegate" ? /(?:^|\s)@([a-z0-9-]*)$/i.exec(draft) : null;
  const delegateMentionCandidates = delegateMention
    ? selectedAgents.filter((name) => name.toLowerCase().startsWith(delegateMention[1].toLowerCase()))
    : [];
  const webSearchEnabled = Boolean(activeSessionState.webSearchEnabled);
  const webResearchEnabled = Boolean(activeSessionState.webResearchEnabled);
  const pendingImageAttachments = activeSessionState.pendingImageAttachments || [];

  function updateSessionState(updater: (current: ComposerSessionState) => ComposerSessionState) {
    if (usesExternalSessionState) {
      onSessionStateChange!(updater);
      return;
    }
    setLocalSessionState(updater);
  }

  function updateDraft(next: string | ((current: string) => string)) {
    updateSessionState((current) => ({
      ...current,
      draft: typeof next === "function" ? next(current.draft) : next,
    }));
  }

  function updateSelectedMcpRefs(next: string[] | ((current: string[]) => string[])) {
    updateSessionState((current) => ({
      ...current,
      selectedMcpRefs: typeof next === "function" ? next(current.selectedMcpRefs) : next,
    }));
  }

  function updateWebCapability(key: "webSearchEnabled" | "webResearchEnabled", enabled: boolean) {
    updateSessionState((current) => ({ ...current, [key]: enabled }));
  }

  function updatePendingImageAttachments(next: MessageAttachment[] | ((current: MessageAttachment[]) => MessageAttachment[])) {
    updateSessionState((current) => ({
      ...current,
      pendingImageAttachments: typeof next === "function" ? next(current.pendingImageAttachments || []) : next,
    }));
  }

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "0px";
    textarea.style.height = `${Math.max(textarea.scrollHeight, 64)}px`;
  }, [draft]);

  useEffect(() => {
    if (!usesExternalSessionState) setLocalSessionState({ draft: "", selectedMcpRefs: [] });
    setToolMenuOpen(false);
    setSkillMenuOpen(false);
    setMcpMenuOpen(false);
    setWebMenuOpen(false);
    setAgentMenuOpen(false);
    setToolPolicyError(null);
    setAttachmentError(null);
  }, [conversationId, usesExternalSessionState]);

  function loadSkillCatalog() {
    const projectId = project?.id;
    const requestVersion = ++skillCatalogRequestVersionRef.current;
    if (!projectId) {
      setSkillCatalog(null);
      setSkillCatalogLoading(false);
      setSkillCatalogError(null);
      return;
    }
    setSkillCatalogLoading(true);
    setSkillCatalogError(null);
    void api.skills(projectId)
      .then((catalog) => {
        if (requestVersion !== skillCatalogRequestVersionRef.current) return;
        setSkillCatalog(catalog);
      })
      .catch(() => {
        if (requestVersion !== skillCatalogRequestVersionRef.current) return;
        setSkillCatalog(null);
        setSkillCatalogError(t("chat.unableLoadSkills"));
      })
      .finally(() => {
        if (requestVersion === skillCatalogRequestVersionRef.current) setSkillCatalogLoading(false);
      });
  }

  useEffect(() => {
    if (skillMenuOpen) loadSkillCatalog();
  }, [project?.id, skillMenuOpen]);

  useEffect(() => {
    if (!agentMenuOpen) return;
    const projectId = project?.id;
    setAgentCatalogLoading(true);
    setAgentCatalogError(null);
    void api.agents(projectId)
      .then(setAgentCatalog)
      .catch(() => { setAgentCatalog(null); setAgentCatalogError(t("chat.unableLoadAgents")); })
      .finally(() => setAgentCatalogLoading(false));
  }, [project?.id, agentMenuOpen]);

  useEffect(() => {
    if (!mcpMenuOpen) return;
    const projectId = project?.id;
    if (!projectId) {
      setMcpCatalog(null);
      setMcpCatalogError(null);
      return;
    }
    setMcpCatalogLoading(true);
    setMcpCatalogError(null);
    void api.mcpServers(projectId)
      .then(setMcpCatalog)
      .catch(() => { setMcpCatalog(null); setMcpCatalogError(t("chat.unableLoadMcp")); })
      .finally(() => setMcpCatalogLoading(false));
  }, [project?.id, mcpMenuOpen]);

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
        setToolPolicyError(t("chat.unableLoadPolicy"));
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
        setToolPolicyError(t("chat.unableLoadPolicy"));
      })
      .finally(() => {
        if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false);
      });
    return () => { controller.abort(); };
  }, [project?.id, toolMenuOpen, toolPolicySaving]);

  useEffect(() => {
    if (!toolMenuOpen && !skillMenuOpen && !mcpMenuOpen && !webMenuOpen && !agentMenuOpen) return;
    function closeOnOutsidePointer(event: PointerEvent) {
      if (!(event.target instanceof Node)) return;
      if (!toolMenuRef.current?.contains(event.target)) setToolMenuOpen(false);
      if (!skillMenuRef.current?.contains(event.target)) setSkillMenuOpen(false);
      if (!mcpMenuRef.current?.contains(event.target)) setMcpMenuOpen(false);
      if (!webMenuRef.current?.contains(event.target)) setWebMenuOpen(false);
      if (!agentMenuRef.current?.contains(event.target)) setAgentMenuOpen(false);
    }
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      setToolMenuOpen(false);
      setSkillMenuOpen(false);
      setMcpMenuOpen(false);
      setWebMenuOpen(false);
      setAgentMenuOpen(false);
    }
    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
    }, [toolMenuOpen, skillMenuOpen, mcpMenuOpen, webMenuOpen, agentMenuOpen]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if ((!content && pendingImageAttachments.length === 0) || archived || attachmentUploadCount > 0) return;
    updateDraft("");
    const refs = [...selectedMcpRefs];
    for (const name of selectedAgents) refs.push(`agent:${name}`);
    const explicitAgent = explicitDelegateFor(content, selectedAgents, agentMode);
    if (webSearchEnabled) refs.push("builtin:web-access");
    if (webResearchEnabled) refs.push("builtin:web-research");
    const attachments = pendingImageAttachments;
    updatePendingImageAttachments([]);
    setMcpMenuOpen(false);
    try {
      if (attachments.length) {
        if (selectedAgents.length) {
          if (explicitAgent) await onSend(content, refs, attachments, agentMode, explicitAgent);
          else await onSend(content, refs, attachments, agentMode);
        }
        else await onSend(content, refs, attachments);
      } else if (refs.length) {
        if (selectedAgents.length) {
          if (explicitAgent) await onSend(content, refs, [], agentMode, explicitAgent);
          else await onSend(content, refs, [], agentMode);
        }
        else await onSend(content, refs);
      }
      else await onSend(content);
    } catch {
      // Keep an unsent image available for retry after a transient Runtime error.
      updateSessionState((current) => ({
        ...current,
        draft: current.draft || content,
        pendingImageAttachments: [...attachments, ...(current.pendingImageAttachments || [])]
          .filter((attachment, index, all) => all.findIndex((candidate) => candidate.id === attachment.id) === index),
      }));
    }
  }

  async function addImageFiles(files: File[]) {
    if (archived || attachmentUploadCount > 0) return;
    const unsupported = files.filter((file) => !SUPPORTED_IMAGE_MEDIA_TYPES.has(file.type));
    const oversized = files.filter((file) => SUPPORTED_IMAGE_MEDIA_TYPES.has(file.type) && file.size > MAX_IMAGE_ATTACHMENT_BYTES);
    const remainingSlots = Math.max(0, 8 - pendingImageAttachments.length);
    const valid = files.filter((file) => SUPPORTED_IMAGE_MEDIA_TYPES.has(file.type) && file.size <= MAX_IMAGE_ATTACHMENT_BYTES);
    const candidates = valid.slice(0, remainingSlots);
    const validationErrors = [
      unsupported.length > 0 ? t("chat.unsupportedImage", { names: fileNames(unsupported) }) : null,
      oversized.length > 0 ? t("chat.imageTooLarge", { names: fileNames(oversized) }) : null,
      valid.length > remainingSlots ? t("chat.imageLimit") : null,
    ].filter((message): message is string => Boolean(message));
    if (candidates.length === 0) {
      setAttachmentError(validationErrors.join(" ") || t("chat.selectImage"));
      return;
    }
    setAttachmentUploadCount(candidates.length);
    setAttachmentError(validationErrors.join(" ") || null);
    try {
      const outcomes = await Promise.allSettled(candidates.map((file) => api.uploadImageAttachment(conversationId, file)));
      const uploaded = outcomes
        .filter((outcome): outcome is PromiseFulfilledResult<MessageAttachment> => outcome.status === "fulfilled")
        .map((outcome) => outcome.value);
      if (uploaded.length) updatePendingImageAttachments((current) => [...current, ...uploaded]);
      const rejected = outcomes.find((outcome): outcome is PromiseRejectedResult => outcome.status === "rejected");
      if (rejected) setAttachmentError([...validationErrors, (rejected.reason as Error)?.message || t("chat.unableAddImages")].join(" "));
    } finally {
      setAttachmentUploadCount(0);
      if (imageInputRef.current) imageInputRef.current.value = "";
    }
  }

  async function removeImageAttachment(attachment: MessageAttachment) {
    try {
      await api.deleteImageAttachment(conversationId, attachment.id);
      updatePendingImageAttachments((current) => current.filter((item) => item.id !== attachment.id));
    } catch (error) {
      setAttachmentError((error as Error).message || t("chat.unableRemoveImage"));
    }
  }

  function pasteImages(event: ClipboardEvent<HTMLTextAreaElement>) {
    const files = Array.from(event.clipboardData.items)
      .filter((item) => item.kind === "file")
      .map((item) => item.getAsFile())
      .filter((file): file is File => file !== null);
    if (!files.length) return;
    event.preventDefault();
    void addImageFiles(files);
  }

  function activateSkill(skill: SkillDescriptor) {
    updateDraft((current) => `/skill ${skill.scope}/${skill.name}\n${current.replace(SKILL_ACTIVATION_PREFIX, "")}`);
    setSkillMenuOpen(false);
    requestAnimationFrame(() => textareaRef.current?.focus());
  }

  function currentSelectedAgents(state: ComposerSessionState) {
    if (state.selectedAgents?.length) return state.selectedAgents;
    return state.selectedAgent ? [state.selectedAgent] : [];
  }

  function selectAgent(agent: AgentDescriptor | null, mode: AgentMode = "direct") {
    updateSessionState((current) => {
      if (!agent) {
        return { ...current, selectedAgent: null, selectedAgents: [], agentMode: undefined };
      }
      if (mode === "direct") {
        return { ...current, selectedAgent: agent.name, selectedAgents: [agent.name], agentMode: "direct" };
      }
      const currentMode = current.agentMode || "direct";
      const currentNames = currentSelectedAgents(current);
      if (currentMode !== "delegate") {
        return { ...current, selectedAgent: agent.name, selectedAgents: [agent.name], agentMode: "delegate" };
      }
      const next = currentNames.includes(agent.name)
        ? currentNames.filter((name) => name !== agent.name)
        : [...currentNames, agent.name];
      return {
        ...current,
        selectedAgent: next[0] || null,
        selectedAgents: next,
        agentMode: next.length ? "delegate" : undefined,
      };
    });
    if (mode === "direct" || !agent) setAgentMenuOpen(false);
  }

  function completeDelegateMention(agentName: string) {
    updateDraft((current) => current.replace(/(?:^|\s)@[a-z0-9-]*$/i, (match) => `${match.startsWith(" ") ? " " : ""}@${agentName} `));
    requestAnimationFrame(() => textareaRef.current?.focus());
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
      setToolPolicyError((reason as Error).message || t("chat.unableSavePermission"));
    } finally {
      setToolPolicySaving(false);
    }
  }

  const permissionTitle = (preset: ProjectPermissionPreset) => preset === "controlled" ? t("settings.permissionControlled") : t("settings.permissionFullAccess");
  const permissionDetail = (preset: ProjectPermissionPreset) => preset === "controlled" ? t("settings.permissionControlledDetail") : t("settings.permissionFullAccessDetail");
  const selectedPermissionPreset = projectPermissionPolicy ? presetForPolicy(projectPermissionPolicy) : null;
  const toolPermissionUnavailable = !project || !projectPermissionPolicy || toolPolicyLoading || toolPolicySaving;
  const toolPermissionLabel = !project
    ? t("chat.noProject")
    : toolPolicyLoading || (!projectPermissionPolicy && !toolPolicyError)
      ? t("chat.loadingPermission")
      : projectPermissionPolicy
        ? (selectedPermissionPreset
          ? permissionTitle(selectedPermissionPreset)
          : t("chat.custom"))
        : t("chat.permissionUnavailable");
  const effectiveSkills = skillCatalog?.effective_skills || [];
  const availableMcpServers = (mcpCatalog?.servers || []).filter((server) => server.status === "ready" && server.enabled && server.trusted);
  const scopeLabel = (scope: SkillDescriptor["scope"] | McpServerDescriptor["scope"]) => scope === "global" ? t("chat.globalScope") : t("chat.projectScope");
  const mcpRefFor = (server: McpServerDescriptor) => `mcp:${server.scope}:${server.server_id}`;
  const mcpSelectionDisabled = archived || !project || !projectPermissionPolicy || toolPolicyLoading || toolPolicySaving;
  const mcpSelectionTitle = t("chat.selectTrustedMcp");
  const activeWebModeLabels = [
    webSearchEnabled ? t("chat.networkModeSearch") : null,
    webResearchEnabled ? t("chat.networkModeResearch") : null,
  ].filter((label): label is string => label !== null);
  const webCapabilitiesSelected = activeWebModeLabels.length > 0;
  const networkModeLabel = webCapabilitiesSelected ? activeWebModeLabels.join(" + ") : t("chat.networkModeOff");
  const effectiveAgents = agentCatalog?.effective_agents || [];
  const selectedAgentLabel = selectedAgents.join(", ");

  return <form className="composer" onSubmit={submit}>
    <div className="composer-status-row">
      <div className="queue-status" role="status">{t("chat.queue", { count: queueCount, noun: queueCount === 1 ? t("chat.queueMessage") : t("chat.queueMessages") })}</div>
      <ContextUsageIndicator conversationId={conversationId} draft={draft} conversationRevision={conversationRevision} modelSelectionKey={contextModelKey} canCompact={!archived && !runActive} compacting={compacting} onCompact={() => void onCompact()} />
    </div>
    <div className="composer-input-wrap">
      <textarea ref={textareaRef} value={draft} onChange={(event) => updateDraft(event.target.value)} onPaste={pasteImages} placeholder={archived ? t("chat.restoreToContinue") : runActive ? t("chat.queueReply") : t("chat.askProject")} disabled={archived} rows={1} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
      {delegateMention && delegateMentionCandidates.length > 0 && <div className="composer-delegate-mention-menu" role="listbox" aria-label={t("chat.explicitDelegate")}>
        {delegateMentionCandidates.map((agentName) => <button type="button" key={agentName} role="option" aria-selected={false} onMouseDown={(event) => event.preventDefault()} onClick={() => completeDelegateMention(agentName)}>
          <Bot size={16} aria-hidden="true" />
          <span>@{agentName}</span>
          <small>{t("chat.explicitDelegate")}</small>
        </button>)}
      </div>}
      {(pendingImageAttachments.length > 0 || attachmentUploadCount > 0 || attachmentError) && <div className="composer-image-attachments" aria-live="polite">
        {pendingImageAttachments.map((attachment) => <div className="composer-image-attachment" key={attachment.id}>
          <img src={api.attachmentBlobUrl(attachment.id)} alt={attachment.original_name} />
          <span title={`${attachment.original_name} (${attachment.width}x${attachment.height})`}>{attachment.original_name}</span>
          <button type="button" onClick={() => void removeImageAttachment(attachment)} title={t("chat.removeAttachment", { name: attachment.original_name })} aria-label={t("chat.removeAttachment", { name: attachment.original_name })}><X size={13} /></button>
        </div>)}
        {attachmentUploadCount > 0 && <span className="composer-image-uploading">{t("chat.addingImage")}</span>}
        {attachmentError && <span className="composer-image-error" role="alert">{attachmentError}</span>}
      </div>}
      <div className="composer-controls">
        <div className="composer-tool-menu-anchor" ref={toolMenuRef}>
          <button type="button" className={`composer-tool-selector${selectedPermissionPreset === "full_access" ? " full-access" : ""}`} onClick={() => { setSkillMenuOpen(false); setMcpMenuOpen(false); setWebMenuOpen(false); setToolMenuOpen((current) => !current); }} disabled={archived} aria-label={t("chat.projectToolPermission", { label: toolPermissionLabel })} aria-busy={toolPolicyLoading} aria-expanded={toolMenuOpen} aria-haspopup="menu" aria-controls="project-tool-permissions-menu"><span>{toolPermissionLabel}</span><ChevronDown size={15} aria-hidden="true" /></button>
          {toolMenuOpen && <div id="project-tool-permissions-menu" className="composer-capability-menu" role="menu" aria-label={t("chat.projectToolPermissions")}>
            {PERMISSION_PRESETS.map((preset) =>
              <button type="button" className={`composer-capability-option${preset.id === "full_access" ? " full-access" : ""}${selectedPermissionPreset === preset.id ? " selected" : ""}`} role="menuitemradio" aria-checked={selectedPermissionPreset === preset.id} disabled={toolPermissionUnavailable} onClick={() => void setProjectPermissionPreset(preset.id)}>
                {preset.id === "controlled" ? <Hand size={19} aria-hidden="true" /> : <ShieldAlert size={19} aria-hidden="true" />}
                <span className="composer-capability-copy"><strong>{permissionTitle(preset.id)}</strong><small>{permissionDetail(preset.id)}</small></span>
                {selectedPermissionPreset === preset.id && <Check className="composer-capability-check" size={18} aria-hidden="true" />}
              </button>
            )}
            {toolPolicyError && <div className="composer-capability-error" role="alert">{toolPolicyError}</div>}
          </div>}
        </div>
        <div className="composer-skill-menu-anchor" ref={agentMenuRef}>
          <button type="button" className={`composer-skill-selector${selectedAgents.length ? " selected" : ""}`} onClick={() => { setToolMenuOpen(false); setSkillMenuOpen(false); setMcpMenuOpen(false); setWebMenuOpen(false); setAgentMenuOpen((current) => !current); }} disabled={archived || !project} title={t("chat.selectAgent")} aria-label={t("chat.selectAgent")} aria-expanded={agentMenuOpen} aria-haspopup="true" aria-controls="agent-menu"><Bot size={17} aria-hidden="true" />{selectedAgentLabel && <span className="composer-selection-count">({selectedAgentLabel})</span>}</button>
          {agentMenuOpen && <div id="agent-menu" className="composer-skill-menu composer-agent-menu" role="group" aria-label={t("chat.agents")}>
            {agentCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingAgents")}</div>}
            {!agentCatalogLoading && agentCatalogError && <div className="composer-skill-menu-status error" role="alert">{agentCatalogError}</div>}
            {!agentCatalogLoading && !agentCatalogError && effectiveAgents.length === 0 && <div className="composer-skill-menu-status">{t("chat.noAgents")}</div>}
            {!agentCatalogLoading && effectiveAgents.map((agent) => {
              const directSelected = agentMode === "direct" && selectedAgents.length === 1 && selectedAgent === agent.name;
              const delegateSelected = agentMode === "delegate" && selectedAgents.includes(agent.name);
              return (
                <div className={`composer-agent-option${selectedAgents.includes(agent.name) ? " selected" : ""}`} key={agent.name}>
                  <span className="composer-agent-option-name" title={agent.description || agent.name}>{agent.name}</span>
                  <label className="composer-agent-control" title={t("chat.agentDirect")}>
                    <input type="radio" name={`composer-agent-direct-${conversationId}`} aria-label={t("chat.agentDirect")} checked={directSelected} onChange={() => selectAgent(agent, "direct")} />
                  </label>
                  <label className="composer-agent-control" title={t("chat.agentDelegate")}>
                    <input type="checkbox" aria-label={t("chat.agentDelegate")} checked={delegateSelected} onChange={() => selectAgent(agent, "delegate")} />
                  </label>
                </div>
              );
            })}
            {selectedAgents.length > 0 && <button type="button" className="composer-agent-clear" onClick={() => selectAgent(null)}>{t("chat.clearAgent")}</button>}
          </div>}
        </div>
        <div className="composer-skill-menu-anchor" ref={skillMenuRef}>
          <button type="button" className="composer-skill-selector" onClick={() => { setToolMenuOpen(false); setMcpMenuOpen(false); setWebMenuOpen(false); setSkillMenuOpen((current) => !current); }} disabled={archived || !project} title={t("chat.selectInstalledSkill")} aria-label={t("chat.selectInstalledSkill")} aria-expanded={skillMenuOpen} aria-haspopup="menu" aria-controls="installed-skills-menu"><Zap size={17} aria-hidden="true" /></button>
          {skillMenuOpen && <div id="installed-skills-menu" className="composer-skill-menu" role="menu" aria-label={t("chat.installedSkills")}>
            {skillCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingSkills")}</div>}
            {!skillCatalogLoading && skillCatalogError && <div className="composer-skill-menu-status error" role="alert">{skillCatalogError}</div>}
            {!skillCatalogLoading && !skillCatalogError && effectiveSkills.length === 0 && <div className="composer-skill-menu-status">{t("chat.noInstalledSkills")}</div>}
            {!skillCatalogLoading && effectiveSkills.map((skill) => <button type="button" className="composer-skill-option" role="menuitem" key={`${skill.scope}:${skill.name}`} onClick={() => activateSkill(skill)}>
              <Zap size={16} aria-hidden="true" />
              <span><strong>{skill.name}</strong><small>{skill.description}</small></span>
              <em>{scopeLabel(skill.scope)}</em>
            </button>)}
          </div>}
        </div>
        <div className="composer-skill-menu-anchor" ref={mcpMenuRef}>
          <button type="button" className={`composer-skill-selector${selectedMcpRefs.length ? " selected" : ""}`} onClick={() => { setToolMenuOpen(false); setSkillMenuOpen(false); setWebMenuOpen(false); setMcpMenuOpen((current) => !current); }} disabled={mcpSelectionDisabled} title={mcpSelectionTitle} aria-label={mcpSelectionTitle} aria-expanded={mcpMenuOpen} aria-haspopup="menu" aria-controls="installed-mcp-menu"><Grid2X2Plus size={17} aria-hidden="true" />{selectedMcpRefs.length > 0 && <span className="composer-selection-count composer-mcp-count">({selectedMcpRefs.length})</span>}</button>
          {mcpMenuOpen && <div id="installed-mcp-menu" className="composer-skill-menu" role="menu" aria-label={t("chat.trustedMcpServers")}>
            {mcpCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingMcp")}</div>}
            {!mcpCatalogLoading && mcpCatalogError && <div className="composer-skill-menu-status error" role="alert">{mcpCatalogError}</div>}
            {!mcpCatalogLoading && !mcpCatalogError && availableMcpServers.length === 0 && <div className="composer-skill-menu-status">{t("chat.noEnabledMcp")}</div>}
            {!mcpCatalogLoading && availableMcpServers.map((server) => { const ref = mcpRefFor(server); const selectedRef = selectedMcpRefs.includes(ref); return <button type="button" className={`composer-skill-option${selectedRef ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={selectedRef} key={ref} onClick={() => updateSelectedMcpRefs((current) => selectedRef ? current.filter((item) => item !== ref) : [...current, ref])}><Grid2X2Plus size={16} aria-hidden="true" /><span><strong>{server.server_id}</strong><small>{server.transport}</small></span><span className="composer-mcp-option-meta"><em>{scopeLabel(server.scope)}</em>{selectedRef && <Check size={16} aria-hidden="true" />}</span></button>; })}
          </div>}
        </div>
        <div className="composer-skill-menu-anchor" ref={webMenuRef}>
          <button type="button" className={`composer-skill-selector${webCapabilitiesSelected ? " selected" : ""}`} onClick={() => { setToolMenuOpen(false); setSkillMenuOpen(false); setMcpMenuOpen(false); setWebMenuOpen((current) => !current); }} disabled={archived} title={t("chat.networkCapabilities")} aria-label={t("chat.networkCapabilitySelection", { mode: networkModeLabel })} aria-pressed={webCapabilitiesSelected} aria-expanded={webMenuOpen} aria-haspopup="menu" aria-controls="network-capabilities-menu"><Globe size={17} aria-hidden="true" /></button>
          {webMenuOpen && <div id="network-capabilities-menu" className="composer-skill-menu composer-network-menu" role="menu" aria-label={t("chat.networkCapabilities")}>
            <button type="button" className={`composer-skill-option composer-network-option${webSearchEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={webSearchEnabled} onClick={() => updateWebCapability("webSearchEnabled", !webSearchEnabled)}>
              <Search size={16} aria-hidden="true" />
              <span><strong>{t("chat.networkModeSearch")}</strong><small>{t("chat.networkModeSearchDescription")}</small></span>
              {webSearchEnabled && <Check size={16} aria-hidden="true" />}
            </button>
            <button type="button" className={`composer-skill-option composer-network-option${webResearchEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={webResearchEnabled} onClick={() => updateWebCapability("webResearchEnabled", !webResearchEnabled)}>
              <FileText size={16} aria-hidden="true" />
              <span><strong>{t("chat.networkModeResearch")}</strong><small>{t("chat.networkModeResearchDescription")}</small></span>
              {webResearchEnabled && <Check size={16} aria-hidden="true" />}
            </button>
          </div>}
        </div>
        <input ref={imageInputRef} className="composer-image-input" type="file" accept="image/png,image/jpeg,image/webp" onChange={(event) => void addImageFiles(Array.from(event.target.files || []))} />
        <button type="button" className="composer-skill-selector" onClick={() => imageInputRef.current?.click()} disabled={archived || attachmentUploadCount > 0 || pendingImageAttachments.length >= 8} title={t("chat.attachImage")} aria-label={t("chat.attachImage")}><ImagePlus size={17} aria-hidden="true" /></button>
        <div className="composer-controls-spacer" />
        <ModelPicker conversationId={conversationId} profiles={profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} selectedModelCapability={selectedModelCapability} disabled={modelSelectionDisabled} onSelect={onModelSelect} onVisionInputChange={onVisionInputChange} />
        {runActive
          ? (cancelling ? <span className="composer-btn cancelling">{t("chat.stopping")}</span> : <button type="button" className="composer-btn stop" onClick={onCancel} disabled={!canStop} title={t("chat.stopRun")} aria-label={t("chat.stopRun")}><CircleStop size={28} strokeWidth={1.5} /></button>)
          : <button type="submit" className="composer-btn send" disabled={(!draft.trim() && pendingImageAttachments.length === 0) || archived || attachmentUploadCount > 0} title={t("chat.sendMessage")} aria-label={t("chat.sendMessage")}><CircleArrowUp size={28} strokeWidth={1.5} /></button>}
      </div>
    </div>
  </form>;
}
