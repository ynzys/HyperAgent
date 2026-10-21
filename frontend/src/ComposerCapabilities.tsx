import { useEffect, useRef, useState, type RefObject } from "react";
import { Bot, Check, ChevronDown, FileText, Globe, Grid2X2Plus, Hand, Paperclip, Search, ShieldAlert, Zap } from "lucide-react";
import { api, type AgentCatalog, type AgentDescriptor, type AgentMode, type McpCatalog, type McpServerDescriptor, type PermissionPolicy, type Project, type ProjectPermissionPreset, type SkillCatalog, type SkillDescriptor } from "./api";
import { PERMISSION_PRESETS, presetForPolicy } from "./permissionPresets";
import type { ComposerSessionState, ComposerSessionUpdater } from "./composer-types";
import { useI18n } from "./i18n";

type ComposerCapabilitiesProps = {
  conversationId: string;
  project: Project | null;
  archived: boolean;
  projectPolicyVersion: number;
  submissionId: number;
  sessionState: ComposerSessionState;
  onSessionStateChange: ComposerSessionUpdater;
  imageInputRef: RefObject<HTMLInputElement | null>;
  attachmentUploadCount: number;
  attachmentLimitReached: boolean;
  onImageFiles: (files: File[]) => void;
  onFocusDraft: () => void;
  onAgentMcpPreparationChange: (pending: boolean, error: string | null) => void;
};

export function ComposerCapabilities({ conversationId, project, archived, projectPolicyVersion, submissionId, sessionState, onSessionStateChange, imageInputRef, attachmentUploadCount, attachmentLimitReached, onImageFiles, onFocusDraft, onAgentMcpPreparationChange }: ComposerCapabilitiesProps) {
  const { t } = useI18n();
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
  const [mcpCatalogProjectId, setMcpCatalogProjectId] = useState<string | null>(null);
  const [mcpCatalogLoading, setMcpCatalogLoading] = useState(false);
  const [mcpCatalogError, setMcpCatalogError] = useState<string | null>(null);
  const [mcpMenuOpen, setMcpMenuOpen] = useState(false);
  const [webMenuOpen, setWebMenuOpen] = useState(false);
  const [agentMenuOpen, setAgentMenuOpen] = useState(false);
  const toolMenuRef = useRef<HTMLDivElement>(null);
  const skillMenuRef = useRef<HTMLDivElement>(null);
  const mcpMenuRef = useRef<HTMLDivElement>(null);
  const webMenuRef = useRef<HTMLDivElement>(null);
  const agentMenuRef = useRef<HTMLDivElement>(null);
  const policyRequestVersionRef = useRef(0);
  const skillCatalogRequestVersionRef = useRef(0);
  const agentMcpPreparationRef = useRef(false);
  const selectedMcpRefs = sessionState.selectedMcpRefs;
  const selectedAgents = sessionState.selectedAgents?.length ? sessionState.selectedAgents : (sessionState.selectedAgent ? [sessionState.selectedAgent] : []);
  const agentMode = sessionState.agentMode || "direct";
  const webSearchEnabled = Boolean(sessionState.webSearchEnabled);
  const webResearchEnabled = Boolean(sessionState.webResearchEnabled);

  function closeOtherMenus(next: "tool" | "skill" | "mcp" | "web" | "agent") {
    if (next !== "tool") setToolMenuOpen(false);
    if (next !== "skill") setSkillMenuOpen(false);
    if (next !== "mcp") setMcpMenuOpen(false);
    if (next !== "web") setWebMenuOpen(false);
    if (next !== "agent") setAgentMenuOpen(false);
  }

  function loadSkillCatalog() {
    const projectId = project?.id;
    const requestVersion = ++skillCatalogRequestVersionRef.current;
    if (!projectId) { setSkillCatalog(null); setSkillCatalogLoading(false); setSkillCatalogError(null); return; }
    setSkillCatalogLoading(true);
    setSkillCatalogError(null);
    void api.skills(projectId).then((catalog) => {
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
    setAgentCatalogLoading(true); setAgentCatalogError(null);
    void api.agents(project?.id).then(setAgentCatalog).catch(() => { setAgentCatalog(null); setAgentCatalogError(t("chat.unableLoadAgents")); }).finally(() => setAgentCatalogLoading(false));
  }, [project?.id, agentMenuOpen]);
  useEffect(() => {
    if (!mcpMenuOpen) return;
    if (!project?.id) { setMcpCatalog(null); setMcpCatalogError(null); return; }
    setMcpCatalogLoading(true); setMcpCatalogError(null);
    void api.mcpServers(project.id).then((catalog) => { setMcpCatalog(catalog); setMcpCatalogProjectId(project.id); }).catch(() => { setMcpCatalog(null); setMcpCatalogProjectId(null); setMcpCatalogError(t("chat.unableLoadMcp")); }).finally(() => setMcpCatalogLoading(false));
  }, [project?.id, mcpMenuOpen]);
  useEffect(() => {
    const requestVersion = ++policyRequestVersionRef.current;
    if (!project) { setProjectPermissionPolicy(null); setToolPolicyLoading(false); setToolPolicyError(null); return; }
    const controller = new AbortController();
    setProjectPermissionPolicy(null); setToolPolicyLoading(true); setToolPolicyError(null);
    void api.projectPermissionPolicy(project.id, controller.signal).then((policy) => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) setProjectPermissionPolicy(policy);
    }).catch(() => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) setToolPolicyError(t("chat.unableLoadPolicy"));
    }).finally(() => { if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false); });
    return () => controller.abort();
  }, [project?.id, projectPolicyVersion]);
  useEffect(() => {
    if (!toolMenuOpen || !project || toolPolicySaving) return;
    const controller = new AbortController();
    const requestVersion = ++policyRequestVersionRef.current;
    const hadPolicy = projectPermissionPolicy !== null;
    setToolPolicyLoading(true); setToolPolicyError(null);
    void api.projectPermissionPolicy(project.id, controller.signal).then((policy) => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) setProjectPermissionPolicy(policy);
    }).catch(() => {
      if (!controller.signal.aborted && requestVersion === policyRequestVersionRef.current) { if (!hadPolicy) setProjectPermissionPolicy(null); setToolPolicyError(t("chat.unableLoadPolicy")); }
    }).finally(() => { if (requestVersion === policyRequestVersionRef.current) setToolPolicyLoading(false); });
    return () => controller.abort();
  }, [project?.id, toolMenuOpen, toolPolicySaving]);
  useEffect(() => {
    setToolMenuOpen(false); setSkillMenuOpen(false); setMcpMenuOpen(false); setWebMenuOpen(false); setAgentMenuOpen(false);
    setToolPolicyError(null);
  }, [conversationId]);
  useEffect(() => { setMcpMenuOpen(false); }, [submissionId]);
  useEffect(() => {
    if (!toolMenuOpen && !skillMenuOpen && !mcpMenuOpen && !webMenuOpen && !agentMenuOpen) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (!(event.target instanceof Node)) return;
      if (!toolMenuRef.current?.contains(event.target)) setToolMenuOpen(false);
      if (!skillMenuRef.current?.contains(event.target)) setSkillMenuOpen(false);
      if (!mcpMenuRef.current?.contains(event.target)) setMcpMenuOpen(false);
      if (!webMenuRef.current?.contains(event.target)) setWebMenuOpen(false);
      if (!agentMenuRef.current?.contains(event.target)) setAgentMenuOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") { setToolMenuOpen(false); setSkillMenuOpen(false); setMcpMenuOpen(false); setWebMenuOpen(false); setAgentMenuOpen(false); } };
    document.addEventListener("pointerdown", closeOnOutsidePointer); document.addEventListener("keydown", closeOnEscape);
    return () => { document.removeEventListener("pointerdown", closeOnOutsidePointer); document.removeEventListener("keydown", closeOnEscape); };
  }, [toolMenuOpen, skillMenuOpen, mcpMenuOpen, webMenuOpen, agentMenuOpen]);

  function updateSelectedMcpRefs(next: string[] | ((current: string[]) => string[])) { onSessionStateChange((current) => ({ ...current, selectedMcpRefs: typeof next === "function" ? next(current.selectedMcpRefs) : next })); }
  function updateWebCapability(key: "webSearchEnabled" | "webResearchEnabled", enabled: boolean) { onSessionStateChange((current) => ({ ...current, [key]: enabled })); }
  function activateSkill(skill: SkillDescriptor) { onSessionStateChange((current) => ({ ...current, draft: `/skill ${skill.scope}/${skill.name}\n${current.draft.replace(/^\/skill\s+(?:(?:global|project)\/)?[a-z0-9]+(?:-[a-z0-9]+)*\s*\n?/, "")}` })); setSkillMenuOpen(false); requestAnimationFrame(onFocusDraft); }
  async function resolveAgentMcpRefs(agent: AgentDescriptor) {
    const requirements = agent.mcp_requirements || [];
    if (!requirements.length) return [];
    if (!project?.id) throw new Error(t("chat.agentMcpProjectRequired", { agent: agent.name }));
    let catalog: McpCatalog;
    try {
      catalog = mcpCatalog && mcpCatalogProjectId === project.id ? mcpCatalog : await api.mcpServers(project.id);
      setMcpCatalog(catalog);
      setMcpCatalogProjectId(project.id);
    } catch {
      throw new Error(t("chat.agentMcpLoadFailed", { agent: agent.name }));
    }
    const available = (catalog.servers || []).filter((server) => server.status === "ready" && server.enabled && server.trusted);
    const refs: string[] = [];
    const unavailable: string[] = [];
    for (const requirement of requirements) {
      const candidates = available.filter((server) => server.server_id === requirement.server && (!requirement.scope || server.scope === requirement.scope));
      const server = requirement.scope ? candidates[0] : candidates.find((item) => item.scope === "project") || candidates.find((item) => item.scope === "global");
      if (server) refs.push(`mcp:${server.scope}:${server.server_id}`);
      else unavailable.push(requirement.scope ? `${requirement.server} (${requirement.scope})` : requirement.server);
    }
    if (unavailable.length) throw new Error(t("chat.agentMcpUnavailable", { agent: agent.name, servers: unavailable.join(", ") }));
    return refs;
  }
  function selectAgent(agent: AgentDescriptor | null, mode: AgentMode = "direct", enabled = true) {
    if (agentMcpPreparationRef.current) return;
    if (agent && enabled) {
      agentMcpPreparationRef.current = true;
      onAgentMcpPreparationChange(true, null);
      void resolveAgentMcpRefs(agent).then((requiredRefs) => {
        onSessionStateChange((current) => {
          const refs = [...new Set([...current.selectedMcpRefs, ...requiredRefs])];
          if (mode === "direct") return { ...current, selectedAgent: agent.name, selectedAgents: [agent.name], agentMode: "direct", selectedMcpRefs: refs };
          const currentNames = current.selectedAgents?.length ? current.selectedAgents : (current.selectedAgent ? [current.selectedAgent] : []);
          const next = (current.agentMode || "direct") !== "delegate" ? [agent.name] : currentNames.includes(agent.name) ? currentNames : [...currentNames, agent.name];
          return { ...current, selectedAgent: next[0] || null, selectedAgents: next, agentMode: next.length ? "delegate" : undefined, selectedMcpRefs: refs };
        });
        onAgentMcpPreparationChange(false, null);
      }).catch((error: unknown) => {
        onAgentMcpPreparationChange(false, error instanceof Error ? error.message : t("chat.agentMcpLoadFailed", { agent: agent.name }));
      }).finally(() => { agentMcpPreparationRef.current = false; });
      return;
    }
    onSessionStateChange((current) => {
      if (!agent) return { ...current, selectedAgent: null, selectedAgents: [], agentMode: undefined };
      if (mode === "direct") return { ...current, selectedAgent: agent.name, selectedAgents: [agent.name], agentMode: "direct" };
      const currentNames = current.selectedAgents?.length ? current.selectedAgents : (current.selectedAgent ? [current.selectedAgent] : []);
      const next = (current.agentMode || "direct") !== "delegate" ? [] : currentNames.filter((name) => name !== agent.name);
      return { ...current, selectedAgent: next[0] || null, selectedAgents: next, agentMode: next.length ? "delegate" : undefined };
    });
    onAgentMcpPreparationChange(false, null);
    if (mode === "direct" || !agent) setAgentMenuOpen(false);
  }
  async function setProjectPermissionPreset(preset: ProjectPermissionPreset) {
    if (!project || !projectPermissionPolicy || toolPolicySaving) return;
    if (presetForPolicy(projectPermissionPolicy) === preset) { setToolMenuOpen(false); return; }
    setToolPolicySaving(true); setToolPolicyError(null);
    try { setProjectPermissionPolicy(await api.saveProjectPermissionPreset(project.id, preset)); setToolMenuOpen(false); }
    catch (reason) { setToolPolicyError((reason as Error).message || t("chat.unableSavePermission")); }
    finally { setToolPolicySaving(false); }
  }

  const selectedPermissionPreset = projectPermissionPolicy ? presetForPolicy(projectPermissionPolicy) : null;
  const toolPermissionUnavailable = !project || !projectPermissionPolicy || toolPolicyLoading || toolPolicySaving;
  const permissionTitle = (preset: ProjectPermissionPreset) => preset === "controlled" ? t("settings.permissionControlled") : t("settings.permissionFullAccess");
  const permissionDetail = (preset: ProjectPermissionPreset) => preset === "controlled" ? t("settings.permissionControlledDetail") : t("settings.permissionFullAccessDetail");
  const toolPermissionLabel = !project ? t("chat.noProject") : toolPolicyLoading || (!projectPermissionPolicy && !toolPolicyError) ? t("chat.loadingPermission") : projectPermissionPolicy ? (selectedPermissionPreset ? permissionTitle(selectedPermissionPreset) : t("chat.custom")) : t("chat.permissionUnavailable");
  const effectiveSkills = skillCatalog?.effective_skills || [];
  const availableMcpServers = (mcpCatalog?.servers || []).filter((server) => server.status === "ready" && server.enabled && server.trusted);
  const scopeLabel = (scope: SkillDescriptor["scope"] | McpServerDescriptor["scope"]) => scope === "global" ? t("chat.globalScope") : t("chat.projectScope");
  const mcpSelectionDisabled = archived || !project || !projectPermissionPolicy || toolPolicyLoading || toolPolicySaving;
  const activeWebModeLabels = [webSearchEnabled ? t("chat.networkModeSearch") : null, webResearchEnabled ? t("chat.networkModeResearch") : null].filter((label): label is string => label !== null);
  const webCapabilitiesSelected = activeWebModeLabels.length > 0;
  const effectiveAgents = agentCatalog?.effective_agents || [];
  const selectedAgent = selectedAgents[0] || null;

  return <>
    <div className="composer-tool-menu-anchor" ref={toolMenuRef}>
      <button type="button" className={`composer-tool-selector${selectedPermissionPreset === "full_access" ? " full-access" : ""}`} onClick={() => { closeOtherMenus("tool"); setToolMenuOpen((current) => !current); }} disabled={archived} aria-label={t("chat.projectToolPermission", { label: toolPermissionLabel })} aria-busy={toolPolicyLoading} aria-expanded={toolMenuOpen} aria-haspopup="menu" aria-controls="project-tool-permissions-menu"><span>{toolPermissionLabel}</span><ChevronDown size={15} aria-hidden="true" /></button>
      {toolMenuOpen && <div id="project-tool-permissions-menu" className="composer-capability-menu" role="menu" aria-label={t("chat.projectToolPermissions")}>{PERMISSION_PRESETS.map((preset) => <button type="button" key={preset.id} className={`composer-capability-option${preset.id === "full_access" ? " full-access" : ""}${selectedPermissionPreset === preset.id ? " selected" : ""}`} role="menuitemradio" aria-checked={selectedPermissionPreset === preset.id} disabled={toolPermissionUnavailable} onClick={() => void setProjectPermissionPreset(preset.id)}>{preset.id === "controlled" ? <Hand size={19} aria-hidden="true" /> : <ShieldAlert size={19} aria-hidden="true" />}<span className="composer-capability-copy"><strong>{permissionTitle(preset.id)}</strong><small>{permissionDetail(preset.id)}</small></span>{selectedPermissionPreset === preset.id && <Check className="composer-capability-check" size={18} aria-hidden="true" />}</button>)}{toolPolicyError && <div className="composer-capability-error" role="alert">{toolPolicyError}</div>}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={agentMenuRef}>
      <button type="button" className={`composer-skill-selector${selectedAgents.length ? " selected" : ""}`} onClick={() => { closeOtherMenus("agent"); setAgentMenuOpen((current) => !current); }} disabled={archived || !project} title={t("chat.selectAgent")} aria-label={t("chat.selectAgent")} aria-expanded={agentMenuOpen} aria-haspopup="true" aria-controls="agent-menu"><Bot size={17} aria-hidden="true" />{selectedAgents.length > 0 && <span className="composer-selection-count">({selectedAgents.join(", ")})</span>}</button>
      {agentMenuOpen && <div id="agent-menu" className="composer-skill-menu composer-agent-menu" role="group" aria-label={t("chat.agents")}>{agentCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingAgents")}</div>}{!agentCatalogLoading && agentCatalogError && <div className="composer-skill-menu-status error" role="alert">{agentCatalogError}</div>}{!agentCatalogLoading && !agentCatalogError && effectiveAgents.length === 0 && <div className="composer-skill-menu-status">{t("chat.noAgents")}</div>}{!agentCatalogLoading && effectiveAgents.map((agent) => { const directSelected = agentMode === "direct" && selectedAgents.length === 1 && selectedAgent === agent.name; const delegateSelected = agentMode === "delegate" && selectedAgents.includes(agent.name); return <div className={`composer-agent-option${selectedAgents.includes(agent.name) ? " selected" : ""}`} key={agent.name}><span className="composer-agent-option-name" title={agent.description || agent.name}>{agent.name}</span><label className="composer-agent-control" title={t("chat.agentDirect")}><input type="radio" name={`composer-agent-direct-${conversationId}`} aria-label={t("chat.agentDirect")} checked={directSelected} onChange={() => selectAgent(agent, "direct")} /></label><label className="composer-agent-control" title={t("chat.agentDelegate")}><input type="checkbox" aria-label={t("chat.agentDelegate")} checked={delegateSelected} onChange={(event) => selectAgent(agent, "delegate", event.target.checked)} /></label></div>; })}{selectedAgents.length > 0 && <button type="button" className="composer-agent-clear" onClick={() => selectAgent(null)}>{t("chat.clearAgent")}</button>}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={skillMenuRef}>
      <button type="button" className="composer-skill-selector" onClick={() => { closeOtherMenus("skill"); setSkillMenuOpen((current) => !current); }} disabled={archived || !project} title={t("chat.selectInstalledSkill")} aria-label={t("chat.selectInstalledSkill")} aria-expanded={skillMenuOpen} aria-haspopup="menu" aria-controls="installed-skills-menu"><Zap size={17} aria-hidden="true" /></button>
      {skillMenuOpen && <div id="installed-skills-menu" className="composer-skill-menu" role="menu" aria-label={t("chat.installedSkills")}>{skillCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingSkills")}</div>}{!skillCatalogLoading && skillCatalogError && <div className="composer-skill-menu-status error" role="alert">{skillCatalogError}</div>}{!skillCatalogLoading && !skillCatalogError && effectiveSkills.length === 0 && <div className="composer-skill-menu-status">{t("chat.noInstalledSkills")}</div>}{!skillCatalogLoading && effectiveSkills.map((skill) => <button type="button" className="composer-skill-option" role="menuitem" key={`${skill.scope}:${skill.name}`} onClick={() => activateSkill(skill)}><Zap size={16} aria-hidden="true" /><span><strong>{skill.name}</strong><small>{skill.description}</small></span><em>{scopeLabel(skill.scope)}</em></button>)}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={mcpMenuRef}>
      <button type="button" className={`composer-skill-selector${selectedMcpRefs.length ? " selected" : ""}`} onClick={() => { closeOtherMenus("mcp"); setMcpMenuOpen((current) => !current); }} disabled={mcpSelectionDisabled} title={t("chat.selectTrustedMcp")} aria-label={t("chat.selectTrustedMcp")} aria-expanded={mcpMenuOpen} aria-haspopup="menu" aria-controls="installed-mcp-menu"><Grid2X2Plus size={17} aria-hidden="true" />{selectedMcpRefs.length > 0 && <span className="composer-selection-count composer-mcp-count">({selectedMcpRefs.length})</span>}</button>
      {mcpMenuOpen && <div id="installed-mcp-menu" className="composer-skill-menu" role="menu" aria-label={t("chat.trustedMcpServers")}>{mcpCatalogLoading && <div className="composer-skill-menu-status" role="status">{t("chat.loadingMcp")}</div>}{!mcpCatalogLoading && mcpCatalogError && <div className="composer-skill-menu-status error" role="alert">{mcpCatalogError}</div>}{!mcpCatalogLoading && !mcpCatalogError && availableMcpServers.length === 0 && <div className="composer-skill-menu-status">{t("chat.noEnabledMcp")}</div>}{!mcpCatalogLoading && availableMcpServers.map((server) => { const ref = `mcp:${server.scope}:${server.server_id}`; const selectedRef = selectedMcpRefs.includes(ref); return <button type="button" className={`composer-skill-option${selectedRef ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={selectedRef} key={ref} onClick={() => updateSelectedMcpRefs((current) => selectedRef ? current.filter((item) => item !== ref) : [...current, ref])}><Grid2X2Plus size={16} aria-hidden="true" /><span><strong>{server.server_id}</strong><small>{server.transport}</small></span><span className="composer-mcp-option-meta"><em>{scopeLabel(server.scope)}</em>{selectedRef && <Check size={16} aria-hidden="true" />}</span></button>; })}</div>}
    </div>
    <div className="composer-skill-menu-anchor" ref={webMenuRef}>
      <button type="button" className={`composer-skill-selector${webCapabilitiesSelected ? " selected" : ""}`} onClick={() => { closeOtherMenus("web"); setWebMenuOpen((current) => !current); }} disabled={archived} title={t("chat.networkCapabilities")} aria-label={t("chat.networkCapabilitySelection", { mode: webCapabilitiesSelected ? activeWebModeLabels.join(" + ") : t("chat.networkModeOff") })} aria-pressed={webCapabilitiesSelected} aria-expanded={webMenuOpen} aria-haspopup="menu" aria-controls="network-capabilities-menu"><Globe size={17} aria-hidden="true" /></button>
      {webMenuOpen && <div id="network-capabilities-menu" className="composer-skill-menu composer-network-menu" role="menu" aria-label={t("chat.networkCapabilities")}><button type="button" className={`composer-skill-option composer-network-option${webSearchEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={webSearchEnabled} onClick={() => updateWebCapability("webSearchEnabled", !webSearchEnabled)}><Search size={16} aria-hidden="true" /><span><strong>{t("chat.networkModeSearch")}</strong><small>{t("chat.networkModeSearchDescription")}</small></span>{webSearchEnabled && <Check size={16} aria-hidden="true" />}</button><button type="button" className={`composer-skill-option composer-network-option${webResearchEnabled ? " selected" : ""}`} role="menuitemcheckbox" aria-checked={webResearchEnabled} onClick={() => updateWebCapability("webResearchEnabled", !webResearchEnabled)}><FileText size={16} aria-hidden="true" /><span><strong>{t("chat.networkModeResearch")}</strong><small>{t("chat.networkModeResearchDescription")}</small></span>{webResearchEnabled && <Check size={16} aria-hidden="true" />}</button></div>}
    </div>
    <input ref={imageInputRef} className="composer-image-input" type="file" accept="image/png,image/jpeg,image/webp,.txt,.md,.csv,.json,.html,.htm,.pdf,.docx,.xlsx,.pptx,.aac,.flac,.m4a,.mp3,.oga,.ogg,.opus,.wav,.weba,.avi,.mkv,.mov,.mp4,.mpeg,.mpg,.webm" multiple onChange={(event) => onImageFiles(Array.from(event.target.files || []))} />
    <button type="button" className="composer-skill-selector" onClick={() => imageInputRef.current?.click()} disabled={archived || attachmentUploadCount > 0 || attachmentLimitReached} title={t("chat.attachFiles")} aria-label={t("chat.attachFiles")}><Paperclip size={17} aria-hidden="true" /></button>
  </>;
}
