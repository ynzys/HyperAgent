import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Download, FileCode2, FolderOpen, GitBranch, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { api, type Project, type ToolPackageCatalog, type ToolPackageDescriptor, type ToolScope } from "./api";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";
import "./SkillSettings.css";

type InstallSource = "local" | "upload" | "git";

function scopedTools(catalog: ToolPackageCatalog | null, scope: ToolScope) {
  if (!catalog) return [];
  return scope === "global" ? catalog.global_tools : catalog.project_tools;
}

export function ToolSettings({ project, canManageGlobal = true }: { project: Project | null; canManageGlobal?: boolean }) {
  const { t } = useI18n();
  const [scope, setScope] = useState<ToolScope>(canManageGlobal ? "global" : "project");
  const [catalog, setCatalog] = useState<ToolPackageCatalog | null>(null);
  const [selection, setSelection] = useState<ToolPackageDescriptor | null>(null);
  const [installMode, setInstallMode] = useState(true);
  const [source, setSource] = useState<InstallSource>(IS_WEB_MODE ? "upload" : "local");
  const [localPath, setLocalPath] = useState("");
  const [gitUrl, setGitUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [gitSubdirectory, setGitSubdirectory] = useState("");
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const archiveInputRef = useRef<HTMLInputElement>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const projectId = project?.id;
  const packages = useMemo(() => scopedTools(catalog, scope), [catalog, scope]);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      setCatalog(await api.toolPackages(projectId));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setSelection(null);
    setInstallMode(true);
    void load();
  }, [projectId]);

  function select(item: ToolPackageDescriptor) {
    setSelection(item);
    setInstallMode(false);
    setError(null);
  }

  async function install(event: FormEvent) {
    event.preventDefault();
    if (scope === "project" && !projectId) return;
    setBusy(true);
    setError(null);
    try {
      const input = { scope, ...(scope === "project" ? { project_id: projectId } : {}) };
      const installed = source === "local"
        ? await api.installLocalToolPackage({ ...input, source_path: localPath.trim() })
        : source === "git"
        ? await api.installGitToolPackage({ ...input, url: gitUrl.trim(), ...(gitRef.trim() ? { ref: gitRef.trim() } : {}), ...(gitSubdirectory.trim() ? { subdirectory: gitSubdirectory.trim() } : {}) })
        : archiveFile
        ? await api.uploadToolPackage({ ...input, file: archiveFile })
        : (() => { throw new Error(t("tools.chooseArchive")); })();
      await load();
      select(installed);
      setLocalPath("");
      setGitUrl("");
      setGitRef("");
      setGitSubdirectory("");
      setArchiveFile(null);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function chooseDirectory() {
    try {
      const path = await api.chooseToolPackageDirectory();
      if (path) setLocalPath(path);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function changeTrust(trusted: boolean) {
    if (!selection) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.setToolPackageTrust(scope, selection.id, trusted, scope === "project" ? projectId : undefined);
      await load();
      select(updated);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function changeEnabled(enabled: boolean) {
    if (!selection) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.setToolPackageEnabled(scope, selection.id, enabled, scope === "project" ? projectId : undefined);
      await load();
      select(updated);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!selection) return;
    setBusy(true);
    setError(null);
    try {
      await api.deleteToolPackage(scope, selection.id, scope === "project" ? projectId : undefined);
      setSelection(null);
      setInstallMode(true);
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="settings-page agent-settings-page">
    <header className="settings-page-header agent-settings-header">
      <div><span className="eyebrow">{t("tools.eyebrow")}</span><h1>{t("tools.title")}</h1><p>{t("tools.description")}</p></div>
      <button type="button" className="skill-icon-button" onClick={() => void load()} disabled={loading} title={t("tools.refresh")} aria-label={t("tools.refresh")}><RefreshCw size={16} /></button>
    </header>
    <div className="skill-scope-tabs" role="tablist" aria-label={t("tools.scope")}>
      {([...(canManageGlobal ? ["global"] : []), "project"] as ToolScope[]).map((item) => <button type="button" role="tab" key={item} aria-selected={scope === item} className={scope === item ? "selected" : ""} disabled={item === "project" && !projectId} onClick={() => { setScope(item); setSelection(null); setInstallMode(true); }}>{item === "global" ? t("tools.global") : t("tools.project", { suffix: project?.display_name ? `: ${project.display_name}` : "" })}</button>)}
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="skill-settings-layout agent-settings-layout">
      <section className="skill-catalog" aria-label={t("tools.title")}>
        <div className="skill-catalog-heading"><span>{scope === "global" ? t("tools.global") : t("tools.project", { suffix: "" })}</span><div><span>{loading ? t("common.loading") : t("tools.count", { count: packages.length })}</span><button type="button" className="skill-catalog-add" onClick={() => { setInstallMode(true); setSelection(null); setError(null); }} aria-label={t("tools.install")}><Plus size={15} /></button></div></div>
        <div className="skill-list">
          {!loading && !packages.length && <p className="skill-empty">{t("tools.empty")}</p>}
          {packages.map((item) => <button type="button" key={item.id} className={`skill-list-item ${selection?.id === item.id ? "selected" : ""}`} onClick={() => select(item)}>
            <span className="skill-list-name"><FileCode2 size={15} />{item.id}</span>
            <span className="skill-list-meta"><span>{item.source}</span><span>v{item.version}</span><span>{item.trusted ? t("tools.trusted") : t("tools.untrusted")}</span><span>{item.enabled ? t("tools.enabled") : t("tools.disabled")}</span>{item.status !== "ready" && <span className="skill-status">{item.status}</span>}</span>
          </button>)}
        </div>
      </section>
      <section className="skill-detail">
        {selection && !installMode ? <>
          <div className="skill-detail-heading"><div><span className="eyebrow">{selection.scope} · {selection.source}</span><h2>{selection.id}</h2><p>{selection.description}</p></div><div className="skill-detail-actions"><button type="button" onClick={() => void api.openToolPackageDirectory(scope, selection.id, scope === "project" ? projectId : undefined).catch((reason) => setError((reason as Error).message))} title={t("tools.openFolder")} aria-label={t("tools.openFolder")}><FolderOpen size={15} /></button>{selection.source === "git" && <button type="button" onClick={() => void api.refreshGitToolPackage(scope, selection.id, scope === "project" ? projectId : undefined).then(async (updated) => { await load(); select(updated); }).catch((reason) => setError((reason as Error).message))} title={t("tools.refreshSource")} aria-label={t("tools.refreshSource")} disabled={busy}><RefreshCw size={15} /></button>}<button type="button" className="danger" onClick={() => void remove()} disabled={busy} title={t("tools.delete")} aria-label={t("tools.delete")}><Trash2 size={15} /></button></div></div>
          <div className="skill-metadata"><span>{t("tools.version", { value: selection.version })}</span><span>{t("tools.resources", { count: selection.resource_count })}</span><span>{selection.content_hash.slice(0, 12)}</span></div>
          {selection.status === "invalid" && <p className="form-error" role="alert">{selection.error || t("tools.invalid")}</p>}
          <section className="tool-package-actions">
            <h3><ShieldCheck size={16} />{t("tools.trustTitle")}</h3>
            <p>{t("tools.trustDescription")}</p>
            <label className="tool-trust-control"><input type="checkbox" checked={selection.trusted} disabled={busy || selection.status !== "ready"} onChange={(event) => void changeTrust(event.target.checked)} />{t(selection.trusted ? "tools.trusted" : "tools.trustCode")}</label>
            <label className="tool-trust-control"><input type="checkbox" checked={selection.enabled} disabled={busy || !selection.trusted || selection.status !== "ready"} onChange={(event) => void changeEnabled(event.target.checked)} />{t("tools.enableForAgents")}</label>
          </section>
          <div className="tool-definition-list">{selection.tools.map((tool) => <article className="tool-definition" key={tool.name}><h3>{tool.name}</h3><p>{tool.description}</p><pre>{JSON.stringify(tool.input_schema, null, 2)}</pre></article>)}</div>
        </> : <form className="skill-install-form" onSubmit={install}>
          <div className="skill-detail-heading"><div><span className="eyebrow">{t("tools.install")}</span><h2>{t("tools.installTo", { scope: scope === "global" ? t("tools.global") : t("tools.project", { suffix: "" }) })}</h2></div></div>
          <div className="skill-source-tabs" role="tablist" aria-label={t("tools.source")}><button type="button" role="tab" aria-selected={source === "local"} className={source === "local" ? "selected" : ""} onClick={() => setSource("local")}><FolderOpen size={15} />{t("tools.localFolder")}</button><button type="button" role="tab" aria-selected={source === "upload"} className={source === "upload" ? "selected" : ""} onClick={() => setSource("upload")}><FolderOpen size={15} />{t("tools.uploadArchive")}</button><button type="button" role="tab" aria-selected={source === "git"} className={source === "git" ? "selected" : ""} onClick={() => setSource("git")}><GitBranch size={15} />{t("tools.gitRepository")}</button></div>
          {source === "local" ? <label>{t("tools.directory")}<input aria-label={t("tools.directory")} required value={localPath} onChange={(event) => setLocalPath(event.target.value)} onClick={() => void chooseDirectory()} placeholder="C:\\Tools\\my-tool" /></label> : source === "upload" ? <div className="skill-install-field"><label htmlFor="tool-package-archive">{t("tools.uploadArchive")}</label><input id="tool-package-archive" type="text" readOnly required value={archiveFile?.name || ""} placeholder={t("tools.chooseArchive")} onClick={() => archiveInputRef.current?.click()} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); archiveInputRef.current?.click(); } }} /><input ref={archiveInputRef} type="file" accept=".zip,application/zip" required style={{ display: "none" }} onChange={(event) => setArchiveFile(event.currentTarget.files?.[0] || null)} /></div> : <><label>{t("tools.repositoryUrl")}<input aria-label={t("tools.repositoryUrl")} required value={gitUrl} onChange={(event) => setGitUrl(event.target.value)} placeholder="https://github.com/org/tool-repo.git" /></label><label>{t("tools.gitRef")}<input aria-label={t("tools.gitRef")} value={gitRef} onChange={(event) => setGitRef(event.target.value)} /></label><label>{t("tools.subdirectory")}<input aria-label={t("tools.subdirectory")} value={gitSubdirectory} onChange={(event) => setGitSubdirectory(event.target.value)} /></label></>}
          <button type="submit" className="primary skill-command-button" disabled={busy || (source === "local" ? !localPath.trim() : source === "upload" ? !archiveFile : !gitUrl.trim())}><Download size={15} />{busy ? t("common.saving") : t("tools.installAction")}</button>
        </form>}
      </section>
    </div>
  </section>;
}
