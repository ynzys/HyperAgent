import { useEffect, useRef, useState, type RefObject } from "react";
import { Bot, Check, ChevronDown, FileText, Files, Globe, Grid2X2Plus, Hand, Paperclip, Search, Shield, ShieldAlert, Wrench, Zap } from "lucide-react";
import { api, type AgentCatalog, type AgentDescriptor, type AgentMode, type McpCatalog, type McpServerDescriptor, type PermissionPolicy, type Project, type ProjectPermissionPreset, type SkillCatalog, type SkillDescriptor, type ToolPackageCatalog, type ToolPackageDescriptor } from "./api";
import { PERMISSION_PRESETS, presetForPolicy } from "./permissionPresets";
import { IS_WEB_MODE } from "./product";
import type { ComposerSessionState, ComposerSessionUpdater } from "./composer-types";
import { useI18n } from "./i18n";

type ComposerCapabilitiesProps = {
  conversationId: string;
  project: Project | null;
  archived: boolean;
  runActive?: boolean;
  scheduled?: boolean;
  scheduledSkillRef?: string | null;
  projectPolicyVersion: number;
  submissionId: number;
  sessionState: ComposerSessionState;
  onSessionStateChange: ComposerSessionUpdater;
  imageInputRef: RefObject<HTMLInputElement | null>;
  attachmentUploadCount: number;
  attachmentLimitReached: boolean;
  onImageFiles: (files: File[]) => void;
  onOpenConversationAttachments?: () => void;
  onFocusDraft: () => void;
};

export function ComposerCapabilities({ conversationId, project, archived, runActive = false, scheduled = false, scheduledSkillRef = null, projectPolicyVersion, submissionId, sessionState, onSessionStateChange, imageInputRef, attachmentUploadCount, attachmentLimitReached, onImageFiles, onOpenConversationAttachments, onFocusDraft }: ComposerCapabilitiesProps) {
  const { t } = useI18n();
  const [toolMenuOpen, setToolMenuOpen] = useState(false);
  const [skillMenuOpen, setSkillMenuOpen] = useState(false);
  const [conversationPermissionPolicy, setConversationPermissionPolicy] = useState<PermissionPolicy | null>(null);
  const [draftProjectPermission, setDraftProjectPermission] = useState<{ projectId: string; policy: PermissionPolicy } | null>(null);
  const [draftProjectPermissionLoading, setDraftProjectPermissionLoading] = useState(false);
  const [toolPolicyLoading, setToolPolicyLoading] = useState(false);
  const [toolPolicySaving, setToolPolicySaving] = useState(false);
  const [toolPolicyError, setToolPolicyError] = useState<string | null>(null);
  const [skillCatalog, setSkillCatalog] = useState<SkillCatalog | null>(null);
  const [skillCatalogLoading, setSkillCatalogLoading] = useState(false);
  const [skillCatalogError, setSkillCatalogError] = useState<string | null>(null);
  const [agentCatalog, setAgentCatalog] = useState<AgentCatalog | null>(null);
  const [agentCatalogProjectId, setAgentCatalogProjectId] = useState<string | null>(null);
  const [agentCatalogError, setAgentCatalogError] = useState<string | null>(null);
  const [mcpCatalog, setMcpCatalog] = useState<McpCatalog | null>(null);
  const [mcpCatalogLoading, setMcpCatalogLoading] = useState(false);
  const [mcpCatalogError, setMcpCatalogError] = useState<string | null>(null);
  const [mcpMenuOpen, setMcpMenuOpen] = useState(false);
  const [localToolCatalog, setLocalToolCatalog] = useState<ToolPackageCatalog | null>(null);
  const [localToolCatalogProjectId, setLocalToolCatalogProjectId] = useState<string | null>(null);
  const [localToolCatalogLoading, setLocalToolCatalogLoading] = useState(false);
  const [localToolCatalogError, setLocalToolCatalogError] = useState<string | null>(null);
  const [localToolMenuOpen, setLocalToolMenuOpen] = useState(false);
  const [localToolSearch, setLocalToolSearch] = useState("");
  const [webMenuOpen, setWebMenuOpen] = useState(false);
  const [agentMenuOpen, setAgentMenuOpen] = useState(false);
  const [attachmentMenuOpen, setAttachmentMenuOpen] = useState(false);
  const toolMenuRef = useRef<HTMLDivElement>(null);
  const skillMenuRef = useRef<HTMLDivElement>(null);
  const mcpMenuRef = useRef<HTMLDivElement>(null);
  const localToolMenuRef = useRef<HTMLDivElement>(null);
  const webMenuRef = useRef<HTMLDivElement>(null);
  const agentMenuRef = useRef<HTMLDivElement>(null);
  const attachmentMenuRef = useRef<HTMLDivElement>(null);
  const policyRequestVersionRef = useRef(0);
  const skillCatalogRequestVersionRef = useRef(0);
  const selectedMcpRefs = sessionState.selectedMcpRefs;
  const selectedToolRefs = sessionState.selectedToolRefs || [];
  const selectedAgents = sessionState.selectedAgents?.length ? sessionState.selectedAgents : (sessionState.selectedAgent ? [sessionState.selectedAgent] : []);
  const agentMode = sessionState.agentMode || "direct";
  const webSearchEnabled = Boolean(sessionState.webSearchEnabled);
  const webResearchEnabled = Boolean(sessionState.webResearchEnabled);
  const browserAvailable = !IS_WEB_MODE && !scheduled;
  const browserUseEnabled = browserAvailable && Boolean(sessionState.browserUseEnabled);

  function closeOtherMenus(next: "tool" | "skill" | "mcp" | "local-tool" | "web" | "agent" | "attachments") {
    if (next !== "tool") setToolMenuOpen(false);
    if (next !== "skill") setSkillMenuOpen(false);
    if (next !== "mcp") setMcpMenuOpen(false);
    if (next !== "local-tool") setLocalToolMenuOpen(false);
    if (next !== "web") setWebMenuOpen(false);
    if (next !== "agent") setAgentMenuOpen(false);
    if (next !== "attachments") setAttachmentMenuOpen(false);
  }

  function loadSkillCatalog() {
    const projectId = project?.id;
    const requestVersion = ++skillCatalogRequestVersionRef.current;
    if (!projectId) { setSkillCatalog(null); setSkillCatalogLoading(false); setSkillCatalogError(null); return; }
    setSkillCatalogLoading(true);
    setSkillCatalogError(null);
    void api.availableSkills(projectId).then((catalog) => {
      if (requestVersion === skillCatalogRequestVersionRef.current) setSkillCatalog(catalog);
    }).catch(() => {
      if (requestVersion === skillCatalogRequestVersionRef.current) { setSkillCatalog(null); setSkillCatalogError(t("chat.unableLoadSkills")); }
    }).finally(() => {
      if (requestVersion === skillCatalogRequestVersionRef.current) setSkillCatalogLoading(false);
    });
  }

  useEffect(() => { if (skillMenuOpen) loadSkillCatalog(); }, [project?.id, skillMenuOpen]);
  useEffect(() => {
    if (!agentMenuOpen) return;
    const projectId = project?.id;
    let cancelled = false;
    setAgentCatalogError(null);
    void api.availableAgents(projectId).then((catalog) => {
      if (cancelled) return;
      setAgentCatalog(catalog);
      setAgentCatalogProjectId(projectId || null);
    }).catch(() => {
      if (!cancelled) setAgentCatalogError(t("chat.unableLoadAgents"));
    });
    return () => { cancelled = true; };
  }, [project?.id, agentMenuOpen]);
  useEffect(() => {
    if (!mcpMenuOpen) return;
    if (!project?.id) { setMcpCatalog(null); setMcpCatalogError(null); return; }
    setMcpCatalogLoading(true); setMcpCatalogError(null);
    void api.availableMcpServers(project.id).then((catalog) => { setMcpCatalog(catalog); }).catch(() => { setMcpCatalog(null); setMcpCatalogError(t("chat.unableLoadMcp")); }).finally(() => setMcpCatalogLoading(false));
  }, [project?.id, mcpMenuOpen]);
  useEffect(() => {
    const projectId = project?.id;
    if (!projectId || IS_WEB_MODE) {
      setLocalToolCatalog(null);
      setLocalToolCatalogProjectId(null);
      setLocalToolCatalogLoading(false);
      setLocalToolCatalogError(null);
      return;
    }
    let cancelled = false;
    setLocalToolCatalogLoading(true);
    setLocalToolCatalogError(null);
    void api.toolPackages(projectId).then((catalog) => {
      if (cancelled) return;
      setLocalToolCatalog(catalog);
      setLocalToolCatalogProjectId(projectId);
      const selectableRefs = new Set([
        ...catalog.global_tools.filter((item) => item.status === "ready" && item.enabled && item.trusted),
        ...catalog.project_tools.filter((item) => item.status === "ready" && item.enabled && item.trusted),
      ].map((item) => `tool:${item.scope}/${item.id}`));
      onSessionStateChange((current) => {
        const selected = current.selectedToolRefs || [];
        const next = selected.filter((reference) => selectableRefs.has(reference));
        return next.length === selected.length ? current : { ...current, selectedToolRefs: next };
      });
    }).catch(() => {
      if (!cancelled) { setLocalToolCatalog(null); setLocalToolCatalogError(t("chat.unableLoadLocalTools")); }
    }).finally(() => {
      if (!cancelled) setLocalToolCatalogLoading(false);
    });
    return () => { cancelled = true; };
  }, [project?.id]);
  useEffect(() => {
    const requestVersion = ++policyRequestVersionRef.current;
    if (!conversationId) { setConversationPermissionPolicy(null); setToolPolicyLoading(false); setToolPolicyError(null); return; }
    const controller = new AbortController();
    setConversationPermissionPolicy(null); setToolPolicyLoading(true); setToolPolicyError(null);
    void api.conversationPermissionPolicy(conversationId, controller.signal).then((policy) => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) setConversationPermissionPolicy(policy);
    }).catch(() => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) setToolPolicyError(t("chat.unableLoadPolicy"));
    }).finally(() => { if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false); });
    return () => controller.abort();
  }, [conversationId, projectPolicyVersion]);
  useEffect(() => {
    if (conversationId || !project?.id) {
      setDraftProjectPermission(null);
      setDraftProjectPermissionLoading(false);
      return;
    }
    const controller = new AbortController();
    setDraftProjectPermissionLoading(true);
    void api.projectPermissionPolicy(project.id, controller.signal).then((policy) => {
      if (controller.signal.aborted) return;
      setDraftProjectPermission({ projectId: project.id, policy });
      const preset = presetForPolicy(policy);
      onSessionStateChange((current) => current.permissionPreset !== undefined
        ? current
        : { ...current, permissionPreset: preset || undefined });
    }).catch(() => {
      if (!controller.signal.aborted) setDraftProjectPermission(null);
    }).finally(() => {
      if (!controller.signal.aborted) setDraftProjectPermissionLoading(false);
    });
    return () => controller.abort();
  }, [conversationId, project?.id]);
  useEffect(() => {
    if (!toolMenuOpen || !conversationId || toolPolicySaving) return;
    const controller = new AbortController();
    const requestVersion = ++policyRequestVersionRef.current;
    const hadPolicy = conversationPermissionPolicy !== null;
    setToolPolicyLoading(true); setToolPolicyError(null);
    void api.conversationPermissionPolicy(conversationId, controller.signal).then((policy) => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) setConversationPermissionPolicy(policy);
    }).catch(() => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) { if (!hadPolicy) setConversationPermissionPolicy(null); setToolPolicyError(t("chat.unableLoadPolicy")); }
    }).finally(() => { if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false); });
    return () => controller.abort();
  }, [conversationId, toolMenuOpen, toolPolicySaving]);
  useEffect(() => {
    setToolMenuOpen(false); setSkillMenuOpen(false); setMcpMenuOpen(false); setLocalToolMenuOpen(false); setWebMenuOpen(false); setAgentMenuOpen(false); setAttachmentMenuOpen(false);
    setToolPolicyError(null);
  }, [conversationId]);
  useEffect(() => { setMcpMenuOpen(false); setLocalToolMenuOpen(false); }, [submissionId]);
  useEffect(() => {
    if (!runActive) return;
    setToolMenuOpen(false);
    setSkillMenuOpen(false);
    setMcpMenuOpen(false);
    setLocalToolMenuOpen(false);
    setWebMenuOpen(false);
    setAgentMenuOpen(false);
  }, [runActive]);
  const draftProjectPolicy = draftProjectPermission
    && draftProjectPermission.projectId === project?.id
    ? draftProjectPermission.policy
    : null;
  const draftDefaultPermissionPreset = draftProjectPolicy ? presetForPolicy(draftProjectPolicy) : null;
  useEffect(() => {
    if (!toolMenuOpen && !skillMenuOpen && !mcpMenuOpen && !localToolMenuOpen && !webMenuOpen && !agentMenuOpen && !attachmentMenuOpen) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (!(event.target instanceof Node)) return;
      if (!toolMenuRef.current?.contains(event.target)) setToolMenuOpen(false);
      if (!skillMenuRef.current?.contains(event.target)) setSkillMenuOpen(false);
      if (!mcpMenuRef.current?.contains(event.target)) setMcpMenuOpen(false);
      if (!localToolMenuRef.current?.contains(event.target)) setLocalToolMenuOpen(false);
      if (!webMenuRef.current?.contains(event.target)) setWebMenuOpen(false);
      if (!agentMenuRef.current?.contains(event.target)) setAgentMenuOpen(false);
      if (!attachmentMenuRef.current?.contains(event.target)) setAttachmentMenuOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") { setToolMenuOpen(false); setSkillMenuOpen(false); setMcpMenuOpen(false); setLocalToolMenuOpen(false); setWebMenuOpen(false); setAgentMenuOpen(false); setAttachmentMenuOpen(false); } };
    document.addEventListener("pointerdown", closeOnOutsidePointer); document.addEventListener("keydown", closeOnEscape);
    return () => { document.removeEventListener("pointerdown", closeOnOutsidePointer); document.removeEventListener("keydown", closeOnEscape); };
  }, [toolMenuOpen, skillMenuOpen, mcpMenuOpen, localToolMenuOpen, webMenuOpen, agentMenuOpen, attachmentMenuOpen]);

  function updateSelectedMcpRefs(next: string[] | ((current: string[]) => string[])) { onSessionStateChange((current) => ({ ...current, selectedMcpRefs: typeof next === "function" ? next(current.selectedMcpRefs) : next })); }
  function toggleLocalTool(reference: string) {
    onSessionStateChange((current) => {
      const refs = current.selectedToolRefs || [];
      return {
        ...current,
        selectedToolRefs: refs.includes(reference)
          ? refs.filter((item) => item !== reference)
          : [...refs, reference],
      };
    });
  }
  function updateWebCapability(key: "webSearchEnabled" | "webResearchEnabled" | "browserUseEnabled", enabled: boolean) { onSessionStateChange((current) => ({ ...current, [key]: enabled })); }
  function activateSkill(skill: SkillDescriptor) { onSessionStateChange((current) => ({ ...current, draft: `/skill ${skill.scope}/${skill.name}\n${current.draft.replace(/^\/skill\s+(?:(?:global|project)\/)?[a-z0-9]+(?:-[a-z0-9]+)*\s*\n?/, "")}` })); setSkillMenuOpen(false); requestAnimationFrame(onFocusDraft); }
  function selectAgent(agent: AgentDescriptor | null, mode: AgentMode = "direct", enabled = true) {
    onSessionStateChange((current) => {
      if (!agent) return { ...current, selectedAgent: null, selectedAgents: [], agentMode: undefined };
      if (mode === "direct") return { ...current, selectedAgent: agent.name, selectedAgents: [agent.name], agentMode: "direct" };
      const currentNames = (current.agentMode || "direct") === "delegate"
        ? current.selectedAgents?.length ? current.selectedAgents : (current.selectedAgent ? [current.selectedAgent] : [])
        : [];
      const next = enabled ? [...new Set([...currentNames, agent.name])] : currentNames.filter((name) => name !== agent.name);
      return { ...current, selectedAgent: next[0] || null, selectedAgents: next, agentMode: next.length ? "delegate" : undefined };
    });
    if (mode === "direct" || !agent) setAgentMenuOpen(false);
  }
  async function setConversationPermissionPreset(preset: ProjectPermissionPreset) {
    if (!conversationId || !conversationPermissionPolicy || toolPolicySaving) return;
    if (presetForPolicy(conversationPermissionPolicy) === preset) { setToolMenuOpen(false); return; }
    setToolPolicySaving(true); setToolPolicyError(null);
    try {
      setConversationPermissionPolicy(await api.saveConversationPermissionPreset(conversationId, preset));
      setToolMenuOpen(false);
    }
    catch (reason) { setToolPolicyError((reason as Error).message || t("chat.unableSavePermission")); }
    finally { setToolPolicySaving(false); }
  }

  const selectedPermissionPreset = conversationId
    ? conversationPermissionPolicy ? presetForPolicy(conversationPermissionPolicy) : null
    : sessionState.permissionPreset ?? draftDefaultPermissionPreset;
  const toolPermissionUnavailable = !conversationPermissionPolicy || toolPolicyLoading || toolPolicySaving;
  const permissionTitle = (preset: ProjectPermissionPreset) => preset === "controlled" ? t("settings.permissionControlled") : t("settings.permissionFullAccess");
  const permissionDetail = (preset: ProjectPermissionPreset) => IS_WEB_MODE
    ? t(preset === "controlled" ? "settings.permissionControlledDetailWeb" : "settings.permissionFullAccessDetailWeb")
    : t(preset === "controlled" ? "settings.permissionControlledDetail" : "settings.permissionFullAccessDetail");
  const toolPermissionLabel = !project
    ? t("chat.noProject")
    : conversationId
      ? toolPolicyLoading || (!conversationPermissionPolicy && !toolPolicyError)
        ? t("chat.loadingPermission")
        : conversationPermissionPolicy
          ? selectedPermissionPreset ? permissionTitle(selectedPermissionPreset) : t("chat.custom")
          : t("chat.permissionUnavailable")
      : draftProjectPermissionLoading
        ? t("chat.loadingPermission")
        : draftProjectPolicy
          ? selectedPermissionPreset === draftDefaultPermissionPreset
            ? t("chat.projectDefaultPermission", { label: selectedPermissionPreset ? permissionTitle(selectedPermissionPreset) : t("chat.custom") })
            : selectedPermissionPreset ? permissionTitle(selectedPermissionPreset) : t("chat.custom")
          : t("chat.permissionUnavailable");
  const effectiveSkills = skillCatalog?.effective_skills || [];
  const availableMcpServers = (mcpCatalog?.servers || []).filter((server) => server.status === "ready" && server.enabled && server.trusted);
  const currentLocalToolCatalog = localToolCatalogProjectId === project?.id ? localToolCatalog : null;
  const availableLocalToolPackages = [
    ...(currentLocalToolCatalog?.global_tools || []),
    ...(currentLocalToolCatalog?.project_tools || []),
  ].filter((item) => item.status === "ready" && item.enabled && item.trusted);
  const normalizedToolSearch = localToolSearch.trim().toLocaleLowerCase();
  const filteredLocalToolPackages = availableLocalToolPackages.filter((item) => {
    if (!normalizedToolSearch) return true;
    const searchable = [item.id, item.description, ...item.tools.flatMap((tool) => [tool.name, tool.description])]
      .join(" ")
      .toLocaleLowerCase();
    return searchable.includes(normalizedToolSearch);
  });
  const scopeLabel = (scope: SkillDescriptor["scope"] | McpServerDescriptor["scope"]) => scope === "global" ? t("chat.globalScope") : t("chat.projectScope");
  const hasToolPermissionPolicy = Boolean(conversationPermissionPolicy || (!conversationId && draftProjectPolicy));
  const mcpSelectionDisabled = runActive || archived || !project || !hasToolPermissionPolicy || toolPolicyLoading || toolPolicySaving || draftProjectPermissionLoading;
  const localToolSelectionDisabled = runActive || IS_WEB_MODE || archived || !project || !hasToolPermissionPolicy || toolPolicyLoading || toolPolicySaving || draftProjectPermissionLoading || conversationPermissionPolicy?.run_agent_script === "deny" || draftProjectPolicy?.run_agent_script === "deny";
  const activeWebModeLabels = [webSearchEnabled ? t("chat.networkModeSearch") : null, webResearchEnabled ? t("chat.networkModeResearch") : null, browserUseEnabled ? t("chat.networkModeBrowser") : null].filter((label): label is string => label !== null);
  const webCapabilitiesSelected = activeWebModeLabels.length > 0;
  const agentCatalogIsCurrent = agentCatalogProjectId === project?.id;
  const effectiveAgents = agentCatalogIsCurrent ? agentCatalog?.effective_agents || [] : [];
  const selectedAgent = selectedAgents[0] || null;

  return <>
    <div className="composer-tool-menu-anchor" ref={toolMenuRef}>
      <button type="button" className={`composer-tool-selector${selectedPermissionPreset === "full_access" ? " full-access" : ""}`} onClick={() => { closeOtherMenus("tool"); setToolMenuOpen((current) => !current); }} disabled={runActive || archived || (!conversationId && !project)} title={t("chat.sessionToolPermission", { label: toolPermissionLabel })} aria-label={t("chat.sessionToolPermission", { label: toolPermissionLabel })} aria-busy={toolPolicyLoading || draftProjectPermissionLoading} aria-expanded={toolMenuOpen} aria-haspopup="menu" aria-controls="session-tool-permissions-menu">{selectedPermissionPreset === "controlled" ? <Hand size={18} aria-hidden="true" /> : selectedPermissionPreset === "full_access" ? <ShieldAlert size={18} aria-hidden="true" /> : <Shield size={18} aria-hidden="true" />}</button>
      {toolMenuOpen && !conversationId && project && <div id="session-tool-permissions-menu" className="composer-capability-menu" role="menu" aria-label={t("chat.sessionToolPermissions")}>{PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`composer-capability-option${preset.id === "full_access" ? " full-access" : ""}${selectedPermissionPreset === preset.id ? " selected" : ""}`} role="menuitemradio" aria-checked={selectedPermissionPreset === preset.id} disabled={draftProjectPermissionLoading || !draftProjectPolicy} onClick={() => { onSessionStateChange((current) => ({ ...current, permissionPreset: preset.id })); setToolMenuOpen(false); }}>{preset.id === "controlled" ? <Hand size={19} aria-hidden="true" /> : <ShieldAlert size={19} aria-hidden="true" />}<span className="composer-capability-copy"><strong>{permissionTitle(preset.id)}</strong><small>{permissionDetail(preset.id)}</small></span>{selectedPermissionPreset === preset.id && <Check className="composer-capability-check" size={18} aria-hidden="true" />}</button>)}</div>}
      {toolMenuOpen && conversationId && <div id="session-tool-permissions-menu" className="composer-capability-menu" role="menu" aria-label={t("chat.sessionToolPermissions")}>{PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`composer-capability-option${preset.id === "full_access" ? " full-access" : ""}${selectedPermissionPreset === preset.id ? " selected" : ""}`} role="menuitemradio" aria-checked={selectedPermissionPreset === preset.id} disabled={toolPermissionUnavailable} onClick={() => void setConversationPermissionPreset(preset.id)}>{preset.id === "controlled" ? <Hand size={19} aria-hidden="true" /> : <ShieldAlert size={19} aria-hidden="true" />}<span className="composer-capability-copy"><strong>{permissionTitle(preset.id)}</strong><small>{permissionDetail(preset.id)}</small></span>{selectedPermissionPreset === preset.id && <Check className="composer-capability-check" size={18} aria-hidden="true" />}</button>)}{toolPolicyError && <div className="composer-capability-error" role="alert">{toolPolicyError}</div>}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={agentMenuRef}>
      <button type="button" className={`composer-skill-selector composer-agent-selector${selectedAgents.length ? " selected" : ""}${agentMode === "delegate" && selectedAgents.length ? " delegate-selected" : ""}`} onClick={() => { closeOtherMenus("agent"); setAgentMenuOpen((current) => !current); }} disabled={runActive || archived || !project} title={t("chat.selectAgent")} aria-label={t("chat.selectAgent")} aria-expanded={agentMenuOpen} aria-haspopup="true" aria-controls="agent-menu"><Bot size={17} aria-hidden="true" />{agentMode === "direct" && selectedAgent && <span className="composer-selection-count">({selectedAgent})</span>}</button>
      {agentMenuOpen && <div id="agent-menu" className="composer-skill-menu composer-agent-menu" role="group" aria-label={t("chat.agents")}>
        {!agentCatalogIsCurrent && !agentCatalogError && <div className="composer-skill-menu-status" role="status">{t("chat.loadingAgents")}</div>}
        {!agentCatalogIsCurrent && agentCatalogError && <div className="composer-skill-menu-status error" role="alert">{agentCatalogError}</div>}
        {agentCatalogIsCurrent && agentCatalogError && <div className="composer-skill-menu-status error" role="alert">{agentCatalogError}</div>}
        {agentCatalogIsCurrent && !effectiveAgents.length && !agentCatalogError && <div className="composer-skill-menu-status">{t("chat.noAgents")}</div>}
        {agentCatalogIsCurrent && effectiveAgents.map((agent) => {
          const directSelected = agentMode === "direct" && selectedAgents.length === 1 && selectedAgent === agent.name;
          const delegateSelected = agentMode === "delegate" && selectedAgents.includes(agent.name);
          return <div className={`composer-agent-option${selectedAgents.includes(agent.name) ? " selected" : ""}`} key={agent.name}>
            <span className="composer-agent-option-name" title={agent.description || agent.name}>{agent.name}</span>
            <label className="composer-agent-control" title={t("chat.agentDirect")}>
              <input type="radio" name={`composer-agent-direct-${conversationId}`} aria-label={t("chat.agentDirect")} checked={directSelected} disabled={runActive} onChange={() => selectAgent(agent, "direct")} />
            </label>
            <label className="composer-agent-control" title={t("chat.agentDelegate")}>
              <input type="checkbox" aria-label={t("chat.agentDelegate")} checked={delegateSelected} disabled={runActive} onChange={(event) => selectAgent(agent, "delegate", event.target.checked)} />
            </label>
          </div>;
        })}
        {agentCatalogIsCurrent && selectedAgents.length > 0 && <button type="button" className="composer-agent-clear" disabled={runActive} onClick={() => selectAgent(null)}>{t("chat.clearAgent")}</button>}
      </div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={skillMenuRef}>
      <button type="button" className={`composer-skill-selector${scheduledSkillRef ? " selected" : ""}`} onClick={() => { closeOtherMenus("skill"); setSkillMenuOpen((current) => !current); }} disabled={runActive || archived || !project} title={t("chat.selectInstalledSkill")} aria-label={t("chat.selectInstalledSkill")} aria-expanded={skillMenuOpen} aria-haspopup="menu" aria-controls="installed-skills-menu"><Zap size={17} aria-hidden="true" /></button>
      {skillMenuOpen && <div id="installed-skills-menu" className="composer-skill-menu" role="menu" aria-label={t("chat.installedSkills")}>{skillCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingSkills")}</div>}{!skillCatalogLoading && skillCatalogError && <div className="composer-skill-menu-status error" role="alert">{skillCatalogError}</div>}{!skillCatalogLoading && !skillCatalogError && effectiveSkills.length === 0 && <div className="composer-skill-menu-status">{t("chat.noInstalledSkills")}</div>}{!skillCatalogLoading && effectiveSkills.map((skill) => <button type="button" className="composer-skill-option" role="menuitem" key={`${skill.scope}:${skill.name}`} disabled={runActive} onClick={() => activateSkill(skill)}><Zap size={16} aria-hidden="true" /><span><strong>{skill.name}</strong><small>{skill.description}</small></span><em>{scopeLabel(skill.scope)}</em></button>)}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={mcpMenuRef}>
      <button type="button" className={`composer-skill-selector${selectedMcpRefs.length ? " selected" : ""}`} onClick={() => { closeOtherMenus("mcp"); setMcpMenuOpen((current) => !current); }} disabled={mcpSelectionDisabled} title={t("chat.selectTrustedMcp")} aria-label={t("chat.selectTrustedMcp")} aria-expanded={mcpMenuOpen} aria-haspopup="menu" aria-controls="installed-mcp-menu"><Grid2X2Plus size={17} aria-hidden="true" />{selectedMcpRefs.length > 0 && <span className="composer-selection-count composer-mcp-count">({selectedMcpRefs.length})</span>}</button>
      {mcpMenuOpen && <div id="installed-mcp-menu" className="composer-skill-menu" role="menu" aria-label={t("chat.trustedMcpServers")}>{mcpCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingMcp")}</div>}{!mcpCatalogLoading && mcpCatalogError && <div className="composer-skill-menu-status error" role="alert">{mcpCatalogError}</div>}{!mcpCatalogLoading && !mcpCatalogError && availableMcpServers.length === 0 && <div className="composer-skill-menu-status">{t("chat.noEnabledMcp")}</div>}{!mcpCatalogLoading && availableMcpServers.map((server) => { const ref = `mcp:${server.scope}:${server.server_id}`; const selectedRef = selectedMcpRefs.includes(ref); return <button type="button" className={`composer-skill-option${selectedRef ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={selectedRef} key={ref} onClick={() => updateSelectedMcpRefs((current) => selectedRef ? current.filter((item) => item !== ref) : [...current, ref])}><Grid2X2Plus size={16} aria-hidden="true" /><span><strong>{server.server_id}</strong><small>{server.transport}</small></span><span className="composer-mcp-option-meta"><em>{scopeLabel(server.scope)}</em>{selectedRef && <Check size={16} aria-hidden="true" />}</span></button>; })}</div>}
    </div>
    {!IS_WEB_MODE && <div className="composer-skill-menu-anchor" ref={localToolMenuRef}>
      <button type="button" className={`composer-skill-selector${selectedToolRefs.length ? " selected" : ""}`} onClick={() => { closeOtherMenus("local-tool"); setLocalToolMenuOpen((current) => !current); }} disabled={localToolSelectionDisabled} title={t("chat.selectLocalTools")} aria-label={t("chat.selectLocalTools")} aria-expanded={localToolMenuOpen} aria-haspopup="menu" aria-controls="installed-local-tools-menu"><Wrench size={17} aria-hidden="true" />{selectedToolRefs.length > 0 && <span className="composer-selection-count">({selectedToolRefs.length})</span>}</button>
      {localToolMenuOpen && <div id="installed-local-tools-menu" className="composer-skill-menu composer-local-tool-menu" role="menu" aria-label={t("chat.localTools")}>
        <label className="composer-local-tool-search" role="none"><Search size={15} aria-hidden="true" /><input type="search" value={localToolSearch} onChange={(event) => setLocalToolSearch(event.target.value)} placeholder={t("chat.filterLocalTools")} aria-label={t("chat.filterLocalTools")} /></label>
        {localToolCatalogLoading && !currentLocalToolCatalog && <div className="composer-skill-menu-status" role="status">{t("chat.loadingLocalTools")}</div>}
        {!localToolCatalogLoading && localToolCatalogError && <div className="composer-skill-menu-status error" role="alert">{localToolCatalogError}</div>}
        {currentLocalToolCatalog && !localToolCatalogError && availableLocalToolPackages.length === 0 && <div className="composer-skill-menu-status">{t("chat.noEnabledLocalTools")}</div>}
        {currentLocalToolCatalog && !localToolCatalogError && availableLocalToolPackages.length > 0 && filteredLocalToolPackages.length === 0 && <div className="composer-skill-menu-status">{t("chat.noMatchingLocalTools")}</div>}
        {currentLocalToolCatalog && !localToolCatalogError && filteredLocalToolPackages.map((item: ToolPackageDescriptor) => {
          const reference = `tool:${item.scope}/${item.id}`;
          const selected = selectedToolRefs.includes(reference);
          return <button type="button" className={`composer-skill-option${selected ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={selected} key={reference} onClick={() => toggleLocalTool(reference)}><Wrench size={16} aria-hidden="true" /><span><strong>{item.id}</strong><small>{t("chat.localToolCount", { count: item.tools.length })}</small></span><span className="composer-mcp-option-meta"><em>{scopeLabel(item.scope)}</em>{selected && <Check size={16} aria-hidden="true" />}</span></button>;
        })}
      </div>}
    </div>}
    <div className="composer-skill-menu-anchor" ref={webMenuRef}>
      <button type="button" className={`composer-skill-selector${webCapabilitiesSelected ? " selected" : ""}`} onClick={() => { closeOtherMenus("web"); setWebMenuOpen((current) => !current); }} disabled={runActive || archived} title={t("chat.networkCapabilities")} aria-label={t("chat.networkCapabilitySelection", { mode: webCapabilitiesSelected ? activeWebModeLabels.join(" + ") : t("chat.networkModeOff") })} aria-pressed={webCapabilitiesSelected} aria-expanded={webMenuOpen} aria-haspopup="menu" aria-controls="network-capabilities-menu"><Globe size={17} aria-hidden="true" /></button>
      {webMenuOpen && <div id="network-capabilities-menu" className="composer-skill-menu composer-network-menu" role="menu" aria-label={t("chat.networkCapabilities")}><button type="button" className={`composer-skill-option composer-network-option${webSearchEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={webSearchEnabled} onClick={() => updateWebCapability("webSearchEnabled", !webSearchEnabled)}><Search size={16} aria-hidden="true" /><span><strong>{t("chat.networkModeSearch")}</strong></span>{webSearchEnabled && <Check size={16} aria-hidden="true" />}</button><button type="button" className={`composer-skill-option composer-network-option${webResearchEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={webResearchEnabled} onClick={() => updateWebCapability("webResearchEnabled", !webResearchEnabled)}><FileText size={16} aria-hidden="true" /><span><strong>{t("chat.networkModeResearch")}</strong></span>{webResearchEnabled && <Check size={16} aria-hidden="true" />}</button>{browserAvailable && <button type="button" className={`composer-skill-option composer-network-option${browserUseEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={browserUseEnabled} onClick={() => updateWebCapability("browserUseEnabled", !browserUseEnabled)}><Globe size={16} aria-hidden="true" /><span><strong>{t("chat.networkModeBrowser")}</strong></span>{browserUseEnabled && <Check size={16} aria-hidden="true" />}</button>}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={attachmentMenuRef}>
      <button type="button" className="composer-skill-selector" onClick={() => { closeOtherMenus("attachments"); setAttachmentMenuOpen((current) => !current); }} title={t("chat.attachmentActions")} aria-label={t("chat.attachmentActions")} aria-expanded={attachmentMenuOpen} aria-haspopup="menu" aria-controls="composer-attachment-menu"><Paperclip size={17} aria-hidden="true" /></button>
      {attachmentMenuOpen && <div id="composer-attachment-menu" className="composer-skill-menu composer-attachment-menu" role="menu" aria-label={t("chat.attachmentActions")}>
        <button type="button" className="composer-skill-option composer-attachment-option" role="menuitem" onClick={() => { setAttachmentMenuOpen(false); imageInputRef.current?.click(); }} disabled={archived || attachmentUploadCount > 0 || attachmentLimitReached}><Paperclip size={16} aria-hidden="true" /><span><strong>{t("chat.uploadAttachments")}</strong></span></button>
        {conversationId && onOpenConversationAttachments && <button type="button" className="composer-skill-option composer-attachment-option" role="menuitem" onClick={() => { setAttachmentMenuOpen(false); onOpenConversationAttachments(); }}><Files size={16} aria-hidden="true" /><span><strong>{t("chat.viewConversationAttachments")}</strong></span></button>}
      </div>}
    </div>
    <input ref={imageInputRef} className="composer-image-input" type="file" accept="image/png,image/jpeg,image/webp,image/heic,image/heif,.heic,.heif,.txt,.md,.csv,.json,.html,.htm,.pdf,.docx,.xlsx,.pptx,.zip,.aac,.flac,.m4a,.mp3,.oga,.ogg,.opus,.wav,.weba,.avi,.mkv,.mov,.mp4,.mpeg,.mpg,.webm" multiple onChange={(event) => onImageFiles(Array.from(event.target.files || []))} />
  </>;
}
