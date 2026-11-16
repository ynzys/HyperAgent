import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Download, ExternalLink, FileCode2, FolderOpen, GitBranch, Link2, Plus, RefreshCw, Save, Trash2 } from "lucide-react";
import { api, type Project, type SkillCatalog, type SkillDescriptor, type SkillScope } from "./api";
import { ConfirmDialog } from "./DeleteDialog";
import "./SkillSettings.css";
import { type MessageKey, useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

type Selection = { scope: SkillScope; name: string } | null;
type InstallSource = "local" | "git" | "link" | "upload";
type HostedGitSource = { repositoryUrl: string; ref: string; subdirectory: string };

function scopeTitle(scope: SkillScope, translate: (key: MessageKey) => string) {
  return scope === "global" ? translate("skills.globalSkills") : translate("skills.projectSkills");
}

function sourceLabel(source: SkillDescriptor["source"], translate: (key: MessageKey) => string) {
  if (source === "git") return translate("skills.git");
  if (source === "local") return translate("skills.local");
  return translate("skills.copied");
}

function catalogForScope(catalog: SkillCatalog | null, scope: SkillScope) {
  if (!catalog) return [];
  return scope === "global" ? catalog.global_skills : catalog.project_skills;
}

function parseHostedGitSource(value: string): HostedGitSource | null {
  try {
    const url = new URL(value.trim());
    if (url.protocol !== "https:" || !["github.com", "gitee.com"].includes(url.hostname.toLowerCase())) return null;
    const segments = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
    if (segments.length < 4 || segments[2] !== "tree") return null;
    const [owner, repository, , ref, ...subdirectory] = segments;
    if (!owner || !repository || !ref) return null;
    return {
      repositoryUrl: `https://${url.host}/${owner}/${repository}.git`,
      ref,
      subdirectory: subdirectory.join("/"),
    };
  } catch {
    return null;
  }
}

function gitSourceWebUrl(gitUrl: string, gitRef?: string | null, gitSubdirectory?: string | null) {
  try {
    const url = new URL(gitUrl);
    if (url.protocol !== "https:" || !["github.com", "gitee.com"].includes(url.hostname.toLowerCase())) return gitUrl;
    const [owner, repository] = url.pathname.split("/").filter(Boolean);
    if (!owner || !repository) return gitUrl;
    const repositoryName = repository.replace(/\.git$/, "");
    const repositoryUrl = `https://${url.host}/${encodeURIComponent(owner)}/${encodeURIComponent(repositoryName)}`;
    if (!gitRef) return repositoryUrl;
    const path = [repositoryName, "tree", gitRef, ...(gitSubdirectory || "").split("/").filter(Boolean)]
      .map(encodeURIComponent)
      .join("/");
    return `https://${url.host}/${encodeURIComponent(owner)}/${path}`;
  } catch {
    return gitUrl;
  }
}

export function SkillSettings({ project, canManageGlobal = true }: { project: Project | null; canManageGlobal?: boolean }) {
  const { t } = useI18n();
  const [scope, setScope] = useState<SkillScope>(canManageGlobal ? "global" : "project");
  const [catalog, setCatalog] = useState<SkillCatalog | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [installMode, setInstallMode] = useState(true);
  const [content, setContent] = useState("");
  const [source, setSource] = useState<InstallSource>(IS_WEB_MODE ? "upload" : "local");
  const [localPath, setLocalPath] = useState("");
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const archiveInputRef = useRef<HTMLInputElement>(null);
  const [gitUrl, setGitUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [gitSubdirectory, setGitSubdirectory] = useState("");
  const [skillLink, setSkillLink] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [pendingReplace, setPendingReplace] = useState(false);
  const [openingDirectory, setOpeningDirectory] = useState(false);
  const [openingGitSource, setOpeningGitSource] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const catalogRequestVersionRef = useRef(0);

  const projectId = project?.id;
  const installTarget = scope === "global" ? t("skills.globalSkills") : t("skills.projectTarget", { name: project?.display_name || t("skills.currentProject") });
  const skills = useMemo(() => catalogForScope(catalog, scope), [catalog, scope]);
  const selected = useMemo(() => {
    if (!selection) return null;
    return catalogForScope(catalog, selection.scope).find((skill) => skill.name === selection.name) || null;
  }, [catalog, selection]);
  const gitSourceUrl = selected?.git_url ? gitSourceWebUrl(selected.git_url, selected.git_ref, selected.git_subdirectory) : null;

  async function loadCatalog(): Promise<boolean> {
    const requestVersion = ++catalogRequestVersionRef.current;
    setLoading(true);
    setError(null);
    try {
      const next = await api.skills(projectId);
      if (requestVersion !== catalogRequestVersionRef.current) return false;
      setCatalog(next);
      return true;
    } catch (reason) {
      if (requestVersion !== catalogRequestVersionRef.current) return false;
      setError((reason as Error).message);
      return false;
    } finally {
      if (requestVersion === catalogRequestVersionRef.current) setLoading(false);
    }
  }

  useEffect(() => {
    if (!canManageGlobal) setScope("project");
  }, [canManageGlobal]);

  useEffect(() => {
    setCatalog(null);
    setSelection(null);
    setContent("");
    void loadCatalog();
  }, [projectId]);

  useEffect(() => {
    if (!selection) {
      setContent("");
      return;
    }
    let disposed = false;
    setSaving(false);
    void api.skill(selection.scope, selection.name, selection.scope === "project" ? projectId : undefined)
      .then((result) => { if (!disposed) setContent(result.content); })
      .catch((reason) => { if (!disposed) setError((reason as Error).message); });
    return () => { disposed = true; };
  }, [projectId, selection]);

  function chooseScope(nextScope: SkillScope) {
    if (nextScope === "project" && !projectId) return;
    setScope(nextScope);
    setSelection(null);
    setInstallMode(true);
    setError(null);
  }

  function beginInstall() {
    setSelection(null);
    setInstallMode(true);
    setError(null);
  }

  async function installSkill(replace: boolean) {
    setPendingReplace(false);
    if (scope === "project" && !projectId) return;
    const linkedGitSource = source === "link" ? parseHostedGitSource(skillLink) : null;
    if (source === "link" && !linkedGitSource) {
      setError(t("skills.invalidLink"));
      return;
    }
    setInstalling(true);
    setError(null);
    try {
      const requestInstall = (shouldReplace: boolean) => source === "upload"
        ? archiveFile ? api.uploadSkillArchive({ scope, file: archiveFile, ...(scope === "project" ? { project_id: projectId } : {}), ...(shouldReplace ? { replace: true } : {}) }) : Promise.reject(new Error(t("skills.installSkill")))
        : source === "local"
        ? api.installLocalSkill({ scope, source_path: localPath.trim(), ...(scope === "project" ? { project_id: projectId } : {}), ...(shouldReplace ? { replace: true } : {}) })
        : api.installGitSkill(source === "link"
          ? {
            scope,
            url: linkedGitSource!.repositoryUrl,
            ref: linkedGitSource!.ref,
            ...(linkedGitSource!.subdirectory ? { subdirectory: linkedGitSource!.subdirectory } : {}),
            ...(scope === "project" ? { project_id: projectId } : {}),
            ...(shouldReplace ? { replace: true } : {}),
          }
          : {
            scope,
            url: gitUrl.trim(),
            ...(gitRef.trim() ? { ref: gitRef.trim() } : {}),
            ...(gitSubdirectory.trim() ? { subdirectory: gitSubdirectory.trim() } : {}),
            ...(scope === "project" ? { project_id: projectId } : {}),
            ...(shouldReplace ? { replace: true } : {}),
          });
      try {
        const descriptor = await requestInstall(replace);
        if (await loadCatalog()) {
          setSelection({ scope: descriptor.scope, name: descriptor.name });
          setInstallMode(false);
        }
        if (source === "local") setLocalPath("");
        if (source === "upload") setArchiveFile(null);
        if (source === "link") setSkillLink("");
      } catch (reason) {
        const message = (reason as Error).message;
        if (!replace && message.toLowerCase().includes("already exists")) setPendingReplace(true);
        else throw reason;
      }
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setInstalling(false);
    }
  }

  async function install(event: FormEvent) {
    event.preventDefault();
    await installSkill(false);
  }

  async function save() {
    if (!selected) return;
    setSaving(true);
    setError(null);
    try {
      await api.saveSkill(selected.scope, selected.name, content, selected.scope === "project" ? projectId : undefined);
      await loadCatalog();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function refresh() {
    if (!selected) return;
    setSaving(true);
    setError(null);
    try {
      await api.refreshGitSkill(selected.scope, selected.name, selected.scope === "project" ? projectId : undefined);
      await loadCatalog();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!selected) return;
    setSaving(true);
    setError(null);
    try {
      await api.deleteSkill(selected.scope, selected.name, selected.scope === "project" ? projectId : undefined);
      setSelection(null);
      setInstallMode(true);
      await loadCatalog();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function chooseLocalSkillDirectory() {
    setError(null);
    try {
      const selectedPath = await api.chooseSkillDirectory();
      if (selectedPath) setLocalPath(selectedPath);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function openDirectory() {
    if (!selected) return;
    setOpeningDirectory(true);
    setError(null);
    try {
      await api.openSkillDirectory(selected.scope, selected.name, selected.scope === "project" ? projectId : undefined);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setOpeningDirectory(false);
    }
  }

  async function openGitSource() {
    if (!gitSourceUrl) return;
    setOpeningGitSource(true);
    setError(null);
    try {
      await api.openExternalUrl(gitSourceUrl);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setOpeningGitSource(false);
    }
  }

  return <section className="settings-page skill-settings-page">
    <header className="settings-page-header skill-settings-header">
      <div><span className="eyebrow">{t("skills.agentExtensions")}</span><h1>{t("skills.title")}</h1><p>{t("skills.description")}</p></div>
      <button type="button" className="skill-icon-button" onClick={() => void loadCatalog()} title={t("skills.refreshCatalog")} aria-label={t("skills.refreshCatalog")} disabled={loading}><RefreshCw size={16} /></button>
    </header>

    <div className="skill-scope-tabs" role="tablist" aria-label={t("skills.scope")}>
      {canManageGlobal && <button type="button" role="tab" aria-selected={scope === "global"} className={scope === "global" ? "selected" : ""} onClick={() => chooseScope("global")}>{t("skills.global")}</button>}
      <button type="button" role="tab" aria-selected={scope === "project"} className={scope === "project" ? "selected" : ""} onClick={() => chooseScope("project")} disabled={!projectId}>{t("skills.project", { suffix: project ? `: ${project.display_name}` : "" })}</button>
    </div>

    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="skill-settings-layout">
      <section className="skill-catalog" aria-label={scopeTitle(scope, t)}>
        <div className="skill-catalog-heading">
          <span>{scopeTitle(scope, t)}</span>
          <div><span>{loading ? t("common.loading") : t("skills.installed", { count: skills.length })}</span><button type="button" className="skill-catalog-add" onClick={beginInstall} title={t("skills.add")} aria-label={t("skills.add")}><Plus size={15} /></button></div>
        </div>
        <div className="skill-list">
          {!loading && skills.length === 0 && <p className="skill-empty">{t("skills.empty")}</p>}
          {skills.map((skill) => <button key={skill.name} type="button" className={`skill-list-item ${selection?.scope === skill.scope && selection.name === skill.name ? "selected" : ""}`} onClick={() => { setSelection({ scope: skill.scope, name: skill.name }); setInstallMode(false); setError(null); }}>
            <span className="skill-list-name"><FileCode2 size={15} />{skill.name}</span>
            <span className="skill-list-meta"><span>{sourceLabel(skill.source, t)}</span><span>{t("skills.resources", { count: skill.resource_count })}</span>{skill.status !== "ready" && <span className={`skill-status ${skill.status}`}>{skill.status}</span>}</span>
          </button>)}
        </div>
      </section>

      <section className="skill-detail">
        {selected && !installMode ? <>
          <div className="skill-detail-heading">
            <div><span className="eyebrow">{selected.scope.toUpperCase()}</span><h2>{selected.name}</h2><p>{selected.description}</p></div>
            <div className="skill-detail-actions">
              {selected.source === "git" && <button type="button" onClick={() => void refresh()} title={t("skills.reinstall")} aria-label={t("skills.reinstall")} disabled={saving}><RefreshCw size={15} /></button>}
              {!IS_WEB_MODE && <button type="button" onClick={() => void openDirectory()} title={t("skills.openFolder")} aria-label={t("skills.openFolder")} disabled={openingDirectory}><FolderOpen size={15} /></button>}
              <button type="button" onClick={() => void remove()} title={t("skills.delete")} aria-label={t("skills.delete")} className="danger" disabled={saving}><Trash2 size={15} /></button>
            </div>
          </div>
          <div className="skill-metadata">
            <span>{sourceLabel(selected.source, t)}</span>
            <span>{selected.resource_count === 1 ? t("skills.resource", { count: selected.resource_count }) : t("skills.resources", { count: selected.resource_count })}</span>
            {selected.git_url && <>
              <span>{t("skills.ref", { value: selected.git_ref || t("skills.defaultBranch") })}</span>
              <span>{t("skills.path", { value: selected.git_subdirectory || t("skills.repositoryRoot") })}</span>
              {!IS_WEB_MODE && <button type="button" className="skill-source-link" onClick={() => void openGitSource()} title={gitSourceUrl || selected.git_url} aria-label={t("skills.openGitSource", { url: gitSourceUrl || selected.git_url })} disabled={openingGitSource}>
                <ExternalLink size={13} /><span>{gitSourceUrl || selected.git_url}</span>
              </button>}
            </>}
          </div>
          {selected.status === "invalid" ? <p className="form-error">{selected.error || t("skills.invalidDirectory")}</p> : <>
            <label className="skill-editor-label">SKILL.md<textarea aria-label={t("skills.content")} value={content} onChange={(event) => setContent(event.target.value)} spellCheck={false} /></label>
            <div className="settings-save-footer"><button type="button" className="primary skill-command-button" onClick={() => void save()} disabled={saving}><Save size={15} />{saving ? t("common.saving") : t("skills.saveSkill")}</button></div>
          </>}
        </> : <form className="skill-install-form" onSubmit={install}>
          <div className="skill-detail-heading"><div><span className="eyebrow">{t("skills.install")}</span><h2>{t("skills.addTo", { target: installTarget })}</h2></div></div>
          <div className="skill-source-tabs" role="tablist" aria-label={t("skills.source")}>
            {IS_WEB_MODE && <button type="button" role="tab" aria-selected={source === "upload"} className={source === "upload" ? "selected" : ""} onClick={() => setSource("upload")}><FolderOpen size={15} />{t("skills.localFolder")}</button>}
            {!IS_WEB_MODE && <button type="button" role="tab" aria-selected={source === "local"} className={source === "local" ? "selected" : ""} onClick={() => setSource("local")}><FolderOpen size={15} />{t("skills.localFolder")}</button>}
            <button type="button" role="tab" aria-selected={source === "git"} className={source === "git" ? "selected" : ""} onClick={() => setSource("git")}><GitBranch size={15} />{t("skills.gitRepository")}</button>
            <button type="button" role="tab" aria-selected={source === "link"} className={source === "link" ? "selected" : ""} onClick={() => setSource("link")}><Link2 size={15} />{t("skills.link")}</button>
          </div>
          {source === "upload" && IS_WEB_MODE ? <div className="skill-install-field"><label htmlFor="skill-archive-path">{t("skills.localFolder")}</label><input id="skill-archive-path" type="text" readOnly required value={archiveFile?.name || ""} placeholder={t("skills.chooseArchive")} onClick={() => archiveInputRef.current?.click()} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); archiveInputRef.current?.click(); } }} /><input ref={archiveInputRef} type="file" accept=".zip,application/zip" required style={{ display: "none" }} onChange={(event) => setArchiveFile(event.currentTarget.files?.[0] || null)} /></div> : source === "local" && !IS_WEB_MODE ? <label>{t("skills.directory")}<input aria-label={t("skills.directory")} required value={localPath} onChange={(event) => setLocalPath(event.target.value)} onClick={() => void chooseLocalSkillDirectory()} placeholder="C:\\Skills\\my-skill" /></label> : source === "git" ? <>
            <label>{t("skills.repositoryUrl")}<input aria-label={t("skills.repositoryUrl")} required value={gitUrl} onChange={(event) => setGitUrl(event.target.value)} placeholder="https://github.com/org/skill-repo.git" /></label>
            <label>{t("skills.gitRef")}<input aria-label={t("skills.gitRef")} value={gitRef} onChange={(event) => setGitRef(event.target.value)} placeholder="main" /></label>
            <label>{t("skills.subdirectory")}<input aria-label={t("skills.subdirectory")} value={gitSubdirectory} onChange={(event) => setGitSubdirectory(event.target.value)} placeholder="skills/my-skill" /></label>
          </> : <label>{t("skills.link")}<input aria-label={t("skills.link")} required value={skillLink} onChange={(event) => setSkillLink(event.target.value)} placeholder="https://github.com/org/repo/tree/main/skills/my-skill" /></label>}
          <button type="submit" className="primary skill-command-button" disabled={installing || (source === "upload" ? !archiveFile : source === "local" ? !localPath.trim() : source === "git" ? !gitUrl.trim() : !skillLink.trim())}><Download size={15} />{installing ? t("skills.installing") : t("skills.installSkill")}</button>
        </form>}
      </section>
    </div>
    {pendingReplace && <ConfirmDialog title={t("skills.replaceTitle")} description={t("skills.replaceDescription")} confirmLabel={t("skills.replaceAction")} confirming={installing} onCancel={() => setPendingReplace(false)} onConfirm={() => void installSkill(true)} />}
  </section>;
}
