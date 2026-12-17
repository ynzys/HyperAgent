import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Download, FileCode2, FolderOpen, GitBranch, Plus, RefreshCw, Save, Trash2 } from "lucide-react";
import { api, type AgentCatalog, type AgentDescriptor, type AgentScope, type Project } from "./api";
import { ConfirmDialog } from "./DeleteDialog";
import { type MessageKey, useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";
import "./SkillSettings.css";

function scopeTitle(scope: AgentScope, project: Project | null, t: (key: MessageKey, values?: Record<string, string | number>) => string) {
  if (scope === "distribution") return t("agents.distribution");
  if (scope === "global") return t("agents.global");
  return t("agents.project", { suffix: `: ${project?.display_name || t("agents.currentProject")}` });
}

function scopeAgents(catalog: AgentCatalog | null, scope: AgentScope) {
  if (!catalog) return [];
  return scope === "distribution" ? catalog.distribution_agents : scope === "global" ? catalog.global_agents : catalog.project_agents;
}

export function AgentSettings({ project, canManageGlobal = true }: { project: Project | null; canManageGlobal?: boolean }) {
  const { t } = useI18n();
  const [scope, setScope] = useState<AgentScope>(canManageGlobal ? "global" : "project");
  const [catalog, setCatalog] = useState<AgentCatalog | null>(null);
  const [selection, setSelection] = useState<AgentDescriptor | null>(null);
  const [installMode, setInstallMode] = useState(true);
  const [content, setContent] = useState("");
  const [source, setSource] = useState<"local" | "git" | "upload">(IS_WEB_MODE ? "upload" : "local");
  const [localPath, setLocalPath] = useState("");
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const archiveInputRef = useRef<HTMLInputElement>(null);
  const [gitUrl, setGitUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [gitSubdirectory, setGitSubdirectory] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [pendingReplace, setPendingReplace] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [generalPurposeEnabled, setGeneralPurposeEnabled] = useState(false);
  const [generalPurposeSaving, setGeneralPurposeSaving] = useState(false);
  const projectId = project?.id;
  const agents = useMemo(() => scopeAgents(catalog, scope), [catalog, scope]);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      setCatalog(await api.agents(projectId));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setSelection(null);
    setInstallMode(true);
    setContent("");
    void load();
  }, [projectId]);

  useEffect(() => {
    if (!canManageGlobal) return;
    void api.applicationSettings()
      .then((settings) => setGeneralPurposeEnabled(Boolean(settings.enable_general_purpose_subagent)))
      .catch((reason) => setError((reason as Error).message));
  }, [canManageGlobal]);

  async function saveGeneralPurpose(enabled: boolean) {
    setGeneralPurposeEnabled(enabled);
    setGeneralPurposeSaving(true);
    setError(null);
    try {
      const saved = await api.saveApplicationSettings({ enable_general_purpose_subagent: enabled });
      setGeneralPurposeEnabled(Boolean(saved.enable_general_purpose_subagent));
    } catch (reason) {
      setGeneralPurposeEnabled(!enabled);
      setError((reason as Error).message);
    } finally {
      setGeneralPurposeSaving(false);
    }
  }

  async function select(agent: AgentDescriptor) {
    setSelection(agent);
    setError(null);
    try {
      setContent((await api.agent(agent.scope, agent.name, agent.scope === "project" ? projectId : undefined)).content);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function installAgent(replace: boolean) {
    setPendingReplace(false);
    setInstalling(true);
    setError(null);
    try {
      const installScope = scope as "global" | "project";
      const descriptor = source === "upload"
        ? archiveFile ? await api.uploadAgentArchive({ scope: scope as "global" | "project", file: archiveFile, ...(scope === "project" ? { project_id: projectId } : {}), ...(replace ? { replace: true } : {}) }) : (() => { throw new Error(t("agents.installAction")); })()
        : source === "local"
        ? await api.installLocalAgent({ scope: installScope, source_path: localPath.trim(), ...(scope === "project" ? { project_id: projectId } : {}), ...(replace ? { replace: true } : {}) })
        : await api.installGitAgent({ scope: installScope, url: gitUrl.trim(), ...(gitRef.trim() ? { ref: gitRef.trim() } : {}), ...(gitSubdirectory.trim() ? { subdirectory: gitSubdirectory.trim() } : {}), ...(scope === "project" ? { project_id: projectId } : {}), ...(replace ? { replace: true } : {}) });
      await load();
      await select(descriptor);
      if (descriptor.mcp_setup_warnings?.length) {
        setError(descriptor.mcp_setup_warnings.map((warning) => t("agents.mcpDependencyMissing", {
          ...warning,
          scope: t(warning.scope === "global" ? "agents.global" : "agents.project"),
        })).join(" "));
      }
      setInstallMode(false);
      setArchiveFile(null);
    } catch (reason) {
      const message = (reason as Error).message;
      if (!replace && message.toLowerCase().includes("already exists")) setPendingReplace(true);
      else setError(message);
    } finally {
      setInstalling(false);
    }
  }

  async function install(event: FormEvent) {
    event.preventDefault();
    if (scope === "distribution" || (scope === "project" && !projectId)) return;
    const sourceName = source === "upload"
      ? archiveFile?.name.replace(/\.zip$/i, "")
      : source === "local"
      ? localPath.trim().replace(/[\\/]+$/, "").split(/[\\/]/).pop()
      : (gitSubdirectory.trim() || gitUrl.trim().replace(/[\\/]+$/, "").split(/[\\/]/).pop()?.replace(/\.git$/, ""));
    const existing = Boolean(sourceName && agents.some((agent) => agent.name === sourceName));
    if (existing) {
      setPendingReplace(true);
      return;
    }
    await installAgent(false);
  }

  async function chooseLocalDirectory() {
    try {
      const selectedPath = await api.chooseSkillDirectory();
      if (selectedPath) setLocalPath(selectedPath);
    } catch (reason) { setError((reason as Error).message); }
  }

  async function save() {
    if (!selection || selection.scope === "distribution") return;
    setSaving(true);
    setError(null);
    try {
      await api.saveAgent(selection.scope, selection.name, content, selection.scope === "project" ? projectId : undefined);
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!selection || selection.scope === "distribution") return;
    setSaving(true);
    try {
      await api.deleteAgent(selection.scope, selection.name, selection.scope === "project" ? projectId : undefined);
      setSelection(null);
      setContent("");
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return <section className="settings-page agent-settings-page">
    <header className="settings-page-header agent-settings-header">
      <div><span className="eyebrow">{t("agents.eyebrow")}</span><h1>{t("agents.title")}</h1><p>{t("agents.description")}</p></div>
      <button type="button" className="skill-icon-button" onClick={() => void load()} disabled={loading} title={t("agents.refresh")} aria-label={t("agents.refresh")}><RefreshCw size={16} /></button>
    </header>
    {canManageGlobal && <div className="agent-runtime-setting">
      <div>
        <h2>{t("agents.generalPurpose")}</h2>
        <p>{t("agents.generalPurposeHint")}</p>
      </div>
      <button type="button" className={`settings-toggle${generalPurposeEnabled ? " enabled" : ""}`} role="switch" aria-checked={generalPurposeEnabled} aria-label={t("agents.generalPurposeToggle")} title={t("agents.generalPurposeToggle")} disabled={generalPurposeSaving} onClick={() => void saveGeneralPurpose(!generalPurposeEnabled)}>
        <span />
      </button>
    </div>}
    <div className="skill-scope-tabs" role="tablist" aria-label={t("agents.scope")}>
      {([...(canManageGlobal ? ["global"] : []), "project", ...(canManageGlobal ? ["distribution"] : [])] as AgentScope[]).map((item) => <button type="button" role="tab" key={item} aria-selected={scope === item} className={scope === item ? "selected" : ""} disabled={item === "project" && !projectId} onClick={() => { setScope(item); setSelection(null); setContent(""); }}>{scopeTitle(item, project, t)}</button>)}
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="skill-settings-layout agent-settings-layout">
      <section className="skill-catalog" aria-label={scopeTitle(scope, project, t)}>
        <div className="skill-catalog-heading"><span>{scopeTitle(scope, project, t)}</span><div><span>{loading ? t("common.loading") : t("agents.count", { count: agents.length })}</span>{scope !== "distribution" && <button type="button" className="skill-catalog-add" onClick={() => { setInstallMode(true); setSelection(null); setError(null); }} aria-label={t("agents.install")}><Plus size={15} /></button>}</div></div>
        <div className="skill-list">
          {!loading && !agents.length && <p className="skill-empty">{t("agents.empty")}</p>}
        {agents.map((agent) => <button type="button" key={agent.name} className={`skill-list-item ${selection?.name === agent.name ? "selected" : ""}`} onClick={() => { setInstallMode(false); void select(agent); }}>
            <span className="skill-list-name"><FileCode2 size={15} />{agent.name}</span>
          <span className="skill-list-meta"><span>{agent.source}</span><span>v{agent.version}</span>{agent.status !== "ready" && <span className="skill-status">{agent.status}</span>}{agent.effective && <span>{t("agents.effective")}</span>}{agent.overrides && <span>{t("agents.overrides", { scope: scopeTitle(agent.overrides, project, t) })}</span>}{agent.overridden_by && <span>{t("agents.overriddenBy", { scope: scopeTitle(agent.overridden_by, project, t) })}</span>}</span>
          </button>)}
        </div>
      </section>
      <section className="skill-detail">
        {selection && !installMode ? <>
          <div className="skill-detail-heading">
            <div><span className="eyebrow">{selection.source}</span><h2>{selection.name}</h2><p>{selection.description}</p></div>
            <div className="skill-detail-actions">
              {!IS_WEB_MODE && <button type="button" onClick={() => void api.openAgentDirectory(selection.scope, selection.name, selection.scope === "project" ? projectId : undefined)} title={t("agents.openFolder")} aria-label={t("agents.openFolder")}><FolderOpen size={15} /></button>}
              {selection.source === "git" && <button type="button" onClick={() => void api.refreshGitAgent(selection.scope as "global" | "project", selection.name, selection.scope === "project" ? projectId : undefined).then(load).catch((reason) => setError((reason as Error).message))} title={t("agents.refreshSource")} aria-label={t("agents.refreshSource")}><RefreshCw size={15} /></button>}
              {selection.scope !== "distribution" && <button type="button" className="danger" onClick={() => void remove()} title={t("agents.delete")} aria-label={t("agents.delete")} disabled={saving}><Trash2 size={15} /></button>}
            </div>
          </div>
          <div className="skill-metadata"><span>{t("agents.version", { value: selection.version })}</span><span>{t("agents.resources", { count: selection.resource_count })}</span><span>{selection.content_hash.slice(0, 12)}</span></div>
          {selection.status === "invalid" && <p className="form-error" role="alert">{selection.error || t("agents.invalid")}</p>}
          <label className="skill-editor-label">{t("agents.manifest")}<textarea value={content} onChange={(event) => setContent(event.target.value)} readOnly={selection.scope === "distribution"} /></label>
          {selection.scope !== "distribution" && <footer className="settings-save-footer"><button className="primary" type="button" onClick={() => void save()} disabled={saving}><Save size={15} />{t("agents.save")}</button></footer>}
        </> : scope !== "distribution" ? <form className="skill-install-form" onSubmit={install}>
          <div className="skill-detail-heading"><div><span className="eyebrow">{t("agents.install")}</span><h2>{t("agents.installTo", { scope: scopeTitle(scope, project, t) })}</h2></div></div>
          <div className="skill-source-tabs" role="tablist" aria-label={t("agents.source")}>{!IS_WEB_MODE && <button type="button" role="tab" aria-selected={source === "local"} className={source === "local" ? "selected" : ""} onClick={() => setSource("local")}><FolderOpen size={15} />{t("agents.localFolder")}</button>}<button type="button" role="tab" aria-selected={source === "upload"} className={source === "upload" ? "selected" : ""} onClick={() => setSource("upload")}><FolderOpen size={15} />{t("agents.uploadArchive")}</button><button type="button" role="tab" aria-selected={source === "git"} className={source === "git" ? "selected" : ""} onClick={() => setSource("git")}><GitBranch size={15} />{t("agents.gitRepository")}</button></div>
          {source === "upload" ? <div className="skill-install-field"><label htmlFor="agent-archive-path">{t("agents.uploadArchive")}</label><input id="agent-archive-path" type="text" readOnly required value={archiveFile?.name || ""} placeholder={t("agents.chooseArchive")} onClick={() => archiveInputRef.current?.click()} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); archiveInputRef.current?.click(); } }} /><input ref={archiveInputRef} type="file" accept=".zip,application/zip" required style={{ display: "none" }} onChange={(event) => setArchiveFile(event.currentTarget.files?.[0] || null)} /></div> : source === "local" ? <label>{t("agents.directory")}<input aria-label={t("agents.directory")} required value={localPath} onChange={(event) => setLocalPath(event.target.value)} onClick={() => void chooseLocalDirectory()} placeholder="C:\\Agents\\my-agent" /></label> : <><label>{t("agents.repositoryUrl")}<input aria-label={t("agents.repositoryUrl")} required value={gitUrl} onChange={(event) => setGitUrl(event.target.value)} placeholder="https://github.com/org/agent-repo.git" /></label><label>{t("agents.gitRef")}<input aria-label={t("agents.gitRef")} value={gitRef} onChange={(event) => setGitRef(event.target.value)} placeholder="main" /></label><label>{t("agents.subdirectory")}<input aria-label={t("agents.subdirectory")} value={gitSubdirectory} onChange={(event) => setGitSubdirectory(event.target.value)} placeholder="agents/my-agent" /></label></>}
          <button type="submit" className="primary skill-command-button" disabled={installing || (source === "upload" ? !archiveFile : source === "local" ? !localPath.trim() : !gitUrl.trim())}><Download size={15} />{installing ? t("agents.installing") : t("agents.installAction")}</button>
        </form> : <div className="skill-empty">{t("agents.select")}</div>}
      </section>
    </div>
    {pendingReplace && <ConfirmDialog title={t("agents.replaceTitle")} description={t("agents.replaceDescription")} confirmLabel={t("agents.replaceAction")} confirming={installing} onCancel={() => setPendingReplace(false)} onConfirm={() => void installAgent(true)} />}
  </section>;
}
