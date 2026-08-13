import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Download, ExternalLink, FileCode2, FolderOpen, GitBranch, Link2, Plus, RefreshCw, Save, Trash2 } from "lucide-react";
import { api, type Project, type SkillCatalog, type SkillDescriptor, type SkillScope } from "./api";
import "./SkillSettings.css";

type Selection = { scope: SkillScope; name: string } | null;
type InstallSource = "local" | "git" | "link";
type HostedGitSource = { repositoryUrl: string; ref: string; subdirectory: string };

function scopeTitle(scope: SkillScope) {
  return scope === "global" ? "Global Skills" : "Project Skills";
}

function sourceLabel(source: SkillDescriptor["source"]) {
  if (source === "git") return "Git";
  if (source === "local") return "Local";
  return "Copied";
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

export function SkillSettings({ project }: { project: Project | null }) {
  const [scope, setScope] = useState<SkillScope>("global");
  const [catalog, setCatalog] = useState<SkillCatalog | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [installMode, setInstallMode] = useState(true);
  const [content, setContent] = useState("");
  const [source, setSource] = useState<InstallSource>("local");
  const [localPath, setLocalPath] = useState("");
  const [gitUrl, setGitUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [gitSubdirectory, setGitSubdirectory] = useState("");
  const [skillLink, setSkillLink] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [openingDirectory, setOpeningDirectory] = useState(false);
  const [openingGitSource, setOpeningGitSource] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const catalogRequestVersionRef = useRef(0);

  const projectId = project?.id;
  const installTarget = scope === "global" ? "Global Skills" : `Project: ${project?.display_name || "current project"}`;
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

  async function install(event: FormEvent) {
    event.preventDefault();
    if (scope === "project" && !projectId) return;
    const linkedGitSource = source === "link" ? parseHostedGitSource(skillLink) : null;
    if (source === "link" && !linkedGitSource) {
      setError("Enter a GitHub or Gitee Skill tree link.");
      return;
    }
    setInstalling(true);
    setError(null);
    try {
      const descriptor = source === "local"
        ? await api.installLocalSkill({ scope, source_path: localPath.trim(), ...(scope === "project" ? { project_id: projectId } : {}) })
        : await api.installGitSkill(source === "link"
          ? {
            scope,
            url: linkedGitSource!.repositoryUrl,
            ref: linkedGitSource!.ref,
            ...(linkedGitSource!.subdirectory ? { subdirectory: linkedGitSource!.subdirectory } : {}),
            ...(scope === "project" ? { project_id: projectId } : {}),
          }
          : {
            scope,
            url: gitUrl.trim(),
            ...(gitRef.trim() ? { ref: gitRef.trim() } : {}),
            ...(gitSubdirectory.trim() ? { subdirectory: gitSubdirectory.trim() } : {}),
            ...(scope === "project" ? { project_id: projectId } : {}),
          });
      if (await loadCatalog()) {
        setSelection({ scope: descriptor.scope, name: descriptor.name });
        setInstallMode(false);
      }
      if (source === "local") setLocalPath("");
      if (source === "link") setSkillLink("");
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setInstalling(false);
    }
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
      <div><span className="eyebrow">AGENT EXTENSIONS</span><h1>Skills</h1><p>Installed Skills are discovered from their directories and loaded on demand. Each Run records the Skill list and content hashes used at start.</p></div>
      <button type="button" className="skill-icon-button" onClick={() => void loadCatalog()} title="Refresh Skill catalog" aria-label="Refresh Skill catalog" disabled={loading}><RefreshCw size={16} /></button>
    </header>

    <div className="skill-scope-tabs" role="tablist" aria-label="Skill scope">
      <button type="button" role="tab" aria-selected={scope === "global"} className={scope === "global" ? "selected" : ""} onClick={() => chooseScope("global")}>Global</button>
      <button type="button" role="tab" aria-selected={scope === "project"} className={scope === "project" ? "selected" : ""} onClick={() => chooseScope("project")} disabled={!projectId}>Project{project ? `: ${project.display_name}` : ""}</button>
    </div>

    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="skill-settings-layout">
      <section className="skill-catalog" aria-label={scopeTitle(scope)}>
        <div className="skill-catalog-heading">
          <span>{scopeTitle(scope)}</span>
          <div><span>{loading ? "Loading" : `${skills.length} installed`}</span><button type="button" className="skill-catalog-add" onClick={beginInstall} title="Add Skill" aria-label="Add Skill"><Plus size={15} /></button></div>
        </div>
        <div className="skill-list">
          {!loading && skills.length === 0 && <p className="skill-empty">No Skills found in this directory.</p>}
          {skills.map((skill) => <button key={skill.name} type="button" className={`skill-list-item ${selection?.scope === skill.scope && selection.name === skill.name ? "selected" : ""}`} onClick={() => { setSelection({ scope: skill.scope, name: skill.name }); setInstallMode(false); setError(null); }}>
            <span className="skill-list-name"><FileCode2 size={15} />{skill.name}</span>
            <span className="skill-list-meta"><span>{sourceLabel(skill.source)}</span><span>{skill.resource_count} resources</span>{skill.status !== "ready" && <span className={`skill-status ${skill.status}`}>{skill.status}</span>}</span>
          </button>)}
        </div>
      </section>

      <section className="skill-detail">
        {selected && !installMode ? <>
          <div className="skill-detail-heading">
            <div><span className="eyebrow">{selected.scope.toUpperCase()}</span><h2>{selected.name}</h2><p>{selected.description}</p></div>
            <div className="skill-detail-actions">
              {selected.source === "git" && <button type="button" onClick={() => void refresh()} title="Reinstall from Git" aria-label="Reinstall from Git" disabled={saving}><RefreshCw size={15} /></button>}
              <button type="button" onClick={() => void openDirectory()} title="Open Skill folder" aria-label="Open Skill folder" disabled={openingDirectory}><FolderOpen size={15} /></button>
              <button type="button" onClick={() => void remove()} title="Delete Skill" aria-label="Delete Skill" className="danger" disabled={saving}><Trash2 size={15} /></button>
            </div>
          </div>
          <div className="skill-metadata">
            <span>{sourceLabel(selected.source)}</span>
            <span>{selected.resource_count} resource{selected.resource_count === 1 ? "" : "s"}</span>
            {selected.git_url && <>
              <span>Ref: {selected.git_ref || "Default branch"}</span>
              <span>Path: {selected.git_subdirectory || "Repository root"}</span>
              <button type="button" className="skill-source-link" onClick={() => void openGitSource()} title={gitSourceUrl || selected.git_url} aria-label={`Open Git source: ${gitSourceUrl || selected.git_url}`} disabled={openingGitSource}>
                <ExternalLink size={13} /><span>{gitSourceUrl || selected.git_url}</span>
              </button>
            </>}
          </div>
          {selected.status === "invalid" ? <p className="form-error">{selected.error || "This Skill directory is invalid."}</p> : <>
            <label className="skill-editor-label">SKILL.md<textarea aria-label="SKILL.md content" value={content} onChange={(event) => setContent(event.target.value)} spellCheck={false} /></label>
            <div className="settings-save-footer"><button type="button" className="primary skill-command-button" onClick={() => void save()} disabled={saving}><Save size={15} />{saving ? "Saving" : "Save Skill"}</button></div>
          </>}
        </> : <form className="skill-install-form" onSubmit={install}>
          <div className="skill-detail-heading"><div><span className="eyebrow">INSTALL</span><h2>Add a Skill to {installTarget}</h2></div></div>
          <div className="skill-source-tabs" role="tablist" aria-label="Skill source">
            <button type="button" role="tab" aria-selected={source === "local"} className={source === "local" ? "selected" : ""} onClick={() => setSource("local")}><FolderOpen size={15} />Local folder</button>
            <button type="button" role="tab" aria-selected={source === "git"} className={source === "git" ? "selected" : ""} onClick={() => setSource("git")}><GitBranch size={15} />Git repository</button>
            <button type="button" role="tab" aria-selected={source === "link"} className={source === "link" ? "selected" : ""} onClick={() => setSource("link")}><Link2 size={15} />Skill link</button>
          </div>
          {source === "local" ? <label>Skill directory<input aria-label="Skill directory" required value={localPath} onChange={(event) => setLocalPath(event.target.value)} onClick={() => void chooseLocalSkillDirectory()} placeholder="C:\\Skills\\my-skill" /></label> : source === "git" ? <>
            <label>Repository URL<input aria-label="Repository URL" required value={gitUrl} onChange={(event) => setGitUrl(event.target.value)} placeholder="https://github.com/org/skill-repo.git" /></label>
            <label>Git ref<input aria-label="Git ref" value={gitRef} onChange={(event) => setGitRef(event.target.value)} placeholder="main" /></label>
            <label>Skill subdirectory<input aria-label="Skill subdirectory" value={gitSubdirectory} onChange={(event) => setGitSubdirectory(event.target.value)} placeholder="skills/my-skill" /></label>
          </> : <label>Skill link<input aria-label="Skill link" required value={skillLink} onChange={(event) => setSkillLink(event.target.value)} placeholder="https://github.com/org/repo/tree/main/skills/my-skill" /></label>}
          <button type="submit" className="primary skill-command-button" disabled={installing || (source === "local" ? !localPath.trim() : source === "git" ? !gitUrl.trim() : !skillLink.trim())}><Download size={15} />{installing ? "Installing" : "Install Skill"}</button>
        </form>}
      </section>
    </div>
  </section>;
}
