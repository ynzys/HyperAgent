import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Download, FileCode2, FolderOpen, GitBranch, Plus, RefreshCw, Search, ShieldCheck, Trash2 } from "lucide-react";
import { api, type BuiltinToolCatalogItem, type Project, type ToolPackageCatalog, type ToolPackageDescriptor, type ToolScope } from "./api";
import { ConfirmDialog } from "./DeleteDialog";
import { useI18n, type MessageKey } from "./i18n";
import { IS_WEB_MODE } from "./product";
import "./SkillSettings.css";

type InstallSource = "local" | "upload" | "git" | "cli";
type ToolSettingsScope = ToolScope | "builtin";
type BuiltinToolSelection = BuiltinToolCatalogItem["tools"][number] & { capabilityId: string };
type BuiltinCapabilitySelection = BuiltinToolCatalogItem;

function scopedTools(catalog: ToolPackageCatalog | null, scope: ToolScope) {
  if (!catalog) return [];
  return scope === "global" ? catalog.global_tools : catalog.project_tools;
}

function builtinCapabilityLabel(capabilityId: string, t: (key: MessageKey) => string) {
  const suffix = capabilityId.replace(/^builtin:/, "");
  const labelKeys: Record<string, MessageKey> = {
    "conversation-history": "tools.capabilityConversationHistory",
    browser: "chat.networkModeBrowser",
    "web-access": "tools.capabilityWebAccess",
    "web-research": "tools.capabilityWebResearch",
    "skill-management": "tools.capabilitySkillManagement",
    "mcp-management": "tools.capabilityMcpManagement",
    "agent-management": "tools.capabilityAgentManagement",
    "tool-management": "tools.capabilityToolManagement",
    attachments: "tools.capabilityAttachments",
    "image-generation": "tools.capabilityImageGeneration",
    "video-generation": "tools.capabilityVideoGeneration",
    "desktop-ui": "tools.desktopUiGroup",
    "podcast-generation": "tools.capabilityPodcastGeneration",
    canvas: "tools.canvasGroup",
  };
  return labelKeys[suffix] ? t(labelKeys[suffix]) : suffix.replaceAll("-", " ");
}

function builtinToggleKey(capabilityId: string, toolName?: string) {
  return toolName ? `tool:${capabilityId}:${toolName}` : `group:${capabilityId}`;
}

export function ToolSettings({ project, canManageGlobal = true }: { project: Project | null; canManageGlobal?: boolean }) {
  const { t } = useI18n();
  const projectId = project?.id;
  const [scope, setScope] = useState<ToolSettingsScope>(canManageGlobal ? "global" : "project");
  const [catalog, setCatalog] = useState<ToolPackageCatalog | null>(null);
  const [selection, setSelection] = useState<ToolPackageDescriptor | null>(null);
  const [builtinSelection, setBuiltinSelection] = useState<BuiltinToolSelection | null>(null);
  const [expandedBuiltins, setExpandedBuiltins] = useState<Set<string>>(new Set());
  const [selectFirstBuiltin, setSelectFirstBuiltin] = useState(false);
  const [installMode, setInstallMode] = useState(true);
  const [source, setSource] = useState<InstallSource>(IS_WEB_MODE ? "upload" : "cli");
  const [localPath, setLocalPath] = useState("");
  const [cliExecutable, setCliExecutable] = useState("");
  const [cliId, setCliId] = useState("");
  const [cliDescription, setCliDescription] = useState("");
  const [gitUrl, setGitUrl] = useState("");
  const [gitRef, setGitRef] = useState("");
  const [gitSubdirectory, setGitSubdirectory] = useState("");
  const [builtinSearch, setBuiltinSearch] = useState("");
  const [archiveFile, setArchiveFile] = useState<File | null>(null);
  const archiveInputRef = useRef<HTMLInputElement>(null);
  const currentProjectIdRef = useRef(projectId);
  currentProjectIdRef.current = projectId;
  const [loading, setLoading] = useState(true);
  const [builtinCatalogLoadedFor, setBuiltinCatalogLoadedFor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [busyBuiltinToggles, setBusyBuiltinToggles] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [pendingReplace, setPendingReplace] = useState(false);
  const packages = useMemo(() => scope === "builtin" ? [] : scopedTools(catalog, scope), [catalog, scope]);
  const normalizedBuiltinSearch = builtinSearch.trim().toLocaleLowerCase();
  const filteredBuiltinCapabilities = useMemo(() => (catalog?.builtin_capabilities || []).map((capability) => ({
    ...capability,
    toolCount: capability.tools.length,
    tools: capability.tools.filter((tool) =>
      !normalizedBuiltinSearch
      || tool.name.toLocaleLowerCase().includes(normalizedBuiltinSearch)
      || builtinCapabilityLabel(capability.id, t).toLocaleLowerCase().includes(normalizedBuiltinSearch)
      || capability.id.toLocaleLowerCase().includes(normalizedBuiltinSearch),
    ),
  })).filter((capability) => capability.tools.length > 0), [catalog, normalizedBuiltinSearch, t]);
  const builtinToolCount = (catalog?.builtin_capabilities || []).reduce((total, capability) => total + capability.tools.length, 0);

  useLayoutEffect(() => {
    if (!selectFirstBuiltin || scope !== "builtin" || builtinCatalogLoadedFor !== (projectId || "")) return;
    const first = filteredBuiltinCapabilities[0];
    if (!first) return;
    setExpandedBuiltins(new Set([first.id]));
    setBuiltinSelection({ ...first.tools[0], capabilityId: first.id });
    setSelectFirstBuiltin(false);
  }, [selectFirstBuiltin, scope, builtinCatalogLoadedFor, projectId, filteredBuiltinCapabilities]);

  async function load() {
    const requestedProjectId = projectId;
    setLoading(true);
    setError(null);
    try {
      const localCatalog = await api.toolPackages(requestedProjectId, false);
      if (currentProjectIdRef.current !== requestedProjectId) return;
      setCatalog((current) => ({
        ...localCatalog,
        ...(current?.builtin_capabilities ? { builtin_capabilities: current.builtin_capabilities } : {}),
      }));
    } catch (reason) {
      if (currentProjectIdRef.current !== requestedProjectId) return;
      setError((reason as Error).message);
    } finally {
      if (currentProjectIdRef.current === requestedProjectId) setLoading(false);
    }
  }

  async function loadBuiltinCatalog(force = false) {
    const requestedProjectId = projectId;
    const projectKey = projectId || "";
    if (!force && builtinCatalogLoadedFor === projectKey) return;
    setLoading(true);
    setError(null);
    try {
      const builtinCapabilities = await api.builtinToolCatalog(requestedProjectId);
      if (currentProjectIdRef.current !== requestedProjectId) return;
      setCatalog((current) => current ? { ...current, builtin_capabilities: builtinCapabilities } : {
        global_tools: [],
        project_tools: [],
        builtin_capabilities: builtinCapabilities,
      });
      setBuiltinCatalogLoadedFor(projectKey);
    } catch (reason) {
      if (currentProjectIdRef.current !== requestedProjectId) return;
      setError((reason as Error).message);
    } finally {
      if (currentProjectIdRef.current === requestedProjectId) setLoading(false);
    }
  }

  useEffect(() => {
    setSelection(null);
    setBuiltinSelection(null);
    setInstallMode(true);
    setCatalog(null);
    setBuiltinCatalogLoadedFor(null);
    setSelectFirstBuiltin(scope === "builtin");
    void load();
    if (scope === "builtin") void loadBuiltinCatalog(true);
  }, [projectId]);

  function select(item: ToolPackageDescriptor) {
    setSelection(item);
    setBuiltinSelection(null);
    setInstallMode(false);
    setError(null);
  }

  function selectBuiltin(item: BuiltinToolSelection) {
    setSelection(null);
    setBuiltinSelection(item);
    setInstallMode(false);
    setError(null);
  }

  function selectBuiltinCapability(item: BuiltinCapabilitySelection) {
    setSelection(null);
    setBuiltinSelection(null);
    setInstallMode(false);
    setError(null);
    setExpandedBuiltins((current) => {
      const next = new Set(current);
      if (next.has(item.id)) next.delete(item.id);
      else next.add(item.id);
      return next;
    });
  }

  async function changeBuiltinCapabilityEnabled(capability: BuiltinCapabilitySelection, enabled: boolean) {
    const toggleKey = builtinToggleKey(capability.id);
    setBusyBuiltinToggles((current) => new Set(current).add(toggleKey));
    setError(null);
    try {
      const result = await api.setBuiltinCapabilityEnabled(capability.id, enabled, projectId);
      setCatalog((current) => current ? {
        ...current,
        builtin_capabilities: current.builtin_capabilities?.map((item) => item.id === capability.id ? { ...item, enabled: result.enabled } : item),
      } : current);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusyBuiltinToggles((current) => {
        const next = new Set(current);
        next.delete(toggleKey);
        return next;
      });
    }
  }

  async function changeBuiltinToolEnabled(capability: BuiltinCapabilitySelection, toolName: string, enabled: boolean) {
    const toggleKey = builtinToggleKey(capability.id, toolName);
    setBusyBuiltinToggles((current) => new Set(current).add(toggleKey));
    setError(null);
    try {
      const result = await api.setBuiltinToolEnabled(capability.id, toolName, enabled, projectId);
      setCatalog((current) => current ? {
        ...current,
        builtin_capabilities: current.builtin_capabilities?.map((item) => item.id === capability.id ? {
          ...item,
          tools: item.tools.map((tool) => tool.name === toolName ? { ...tool, enabled: result.enabled } : tool),
        } : item),
      } : current);
      setBuiltinSelection((current) => current?.capabilityId === capability.id && current.name === toolName
        ? { ...current, enabled: result.enabled }
        : current);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusyBuiltinToggles((current) => {
        const next = new Set(current);
        next.delete(toggleKey);
        return next;
      });
    }
  }

  async function install(replace = false) {
    if (scope === "builtin" || (scope === "project" && !projectId)) return;
    setPendingReplace(false);
    setBusy(true);
    setError(null);
    try {
      const input = { scope, ...(scope === "project" ? { project_id: projectId } : {}) };
      const installed = source === "cli"
        ? await api.registerLocalCli({ ...input, id: cliId.trim(), executable: cliExecutable.trim(), description: cliDescription.trim(), ...(replace ? { replace: true } : {}) })
        : source === "local"
        ? await api.installLocalToolPackage({ ...input, source_path: localPath.trim(), ...(replace ? { replace: true } : {}) })
        : source === "git"
        ? await api.installGitToolPackage({ ...input, url: gitUrl.trim(), ...(gitRef.trim() ? { ref: gitRef.trim() } : {}), ...(gitSubdirectory.trim() ? { subdirectory: gitSubdirectory.trim() } : {}), ...(replace ? { replace: true } : {}) })
        : archiveFile
        ? await api.uploadToolPackage({ ...input, file: archiveFile, ...(replace ? { replace: true } : {}) })
        : (() => { throw new Error(t("tools.chooseArchive")); })();
      await load();
      select(installed);
      setLocalPath("");
      setCliExecutable("");
      setCliId("");
      setCliDescription("");
      setGitUrl("");
      setGitRef("");
      setGitSubdirectory("");
      setArchiveFile(null);
    } catch (reason) {
      const message = (reason as Error).message;
      if (!replace && /already exists|already registered/i.test(message)) setPendingReplace(true);
      else setError(message);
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
    if (!selection || scope === "builtin") return;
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
    if (!selection || scope === "builtin") return;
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
    if (!selection || scope === "builtin") return;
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

  return <section className="settings-page agent-settings-page tool-settings-page">
    <header className="settings-page-header agent-settings-header">
      <div><span className="eyebrow">{t("tools.eyebrow")}</span><h1>{t("tools.title")}</h1><p>{t("tools.description")}</p></div>
      <button type="button" className="skill-icon-button" onClick={() => scope === "builtin" ? void loadBuiltinCatalog(true) : void load()} disabled={loading} title={t("tools.refresh")} aria-label={t("tools.refresh")}><RefreshCw size={16} /></button>
    </header>
    <div className="skill-scope-tabs" role="tablist" aria-label={t("tools.scope")}>
      {([...(canManageGlobal ? ["global"] : []), "project", "builtin"] as ToolSettingsScope[]).map((item) => <button type="button" role="tab" key={item} aria-selected={scope === item} className={scope === item ? "selected" : ""} disabled={item === "project" && !projectId} onClick={() => { setScope(item); setSelectFirstBuiltin(item === "builtin"); setBuiltinSearch(""); setSelection(null); setBuiltinSelection(null); setInstallMode(item !== "builtin"); if (item === "builtin") void loadBuiltinCatalog(); }}>{item === "global" ? t("tools.global") : item === "project" ? t("tools.project", { suffix: project?.display_name ? `: ${project.display_name}` : "" }) : t("tools.builtinsTitle")}</button>)}
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="skill-settings-layout agent-settings-layout">
      <section className="skill-catalog" aria-label={t("tools.title")}>
        <div className="skill-catalog-heading"><span>{scope === "global" ? t("tools.global") : scope === "project" ? t("tools.project", { suffix: "" }) : t("tools.builtinsTitle")}</span><div><span>{loading ? t("common.loading") : t(scope === "builtin" ? "tools.builtinToolCount" : "tools.count", { count: scope === "builtin" ? builtinToolCount : packages.length })}</span>{scope !== "builtin" && <button type="button" className="skill-catalog-add" onClick={() => { setInstallMode(true); setSelection(null); setBuiltinSelection(null); setError(null); }} aria-label={t("tools.install")}><Plus size={15} /></button>}</div></div>
        {scope === "builtin" && <label className="tool-builtin-search"><Search size={15} aria-hidden="true" /><input type="search" aria-label={t("tools.searchBuiltinTools")} value={builtinSearch} onChange={(event) => setBuiltinSearch(event.target.value)} placeholder={t("tools.searchBuiltinTools")} /></label>}
        <div className="skill-list">
          {!loading && scope !== "builtin" && !packages.length && <p className="skill-empty">{t("tools.empty")}</p>}
          {!loading && scope === "builtin" && !filteredBuiltinCapabilities.length && <p className="skill-empty">{t(builtinToolCount ? "tools.noMatchingBuiltins" : "tools.noBuiltinTools")}</p>}
          {scope === "builtin" ? filteredBuiltinCapabilities.map((capability) => <div className="builtin-capability" key={capability.id}>
            <div className="builtin-capability-heading">
              <button type="button" className="builtin-capability-toggle" aria-expanded={expandedBuiltins.has(capability.id)} onClick={() => selectBuiltinCapability(capability)}>
                <ChevronDown size={16} className={expandedBuiltins.has(capability.id) ? "expanded" : ""} aria-hidden="true" />
                <span className="builtin-capability-title"><strong>{builtinCapabilityLabel(capability.id, t)}</strong><span>{t("tools.builtinGroupCount", { count: capability.toolCount })}</span></span>
              </button>
              <label className="builtin-switch" title={capability.enabled ? t("tools.disableBuiltinGroup") : t("tools.enableBuiltinGroup")}>
                <input type="checkbox" role="switch" checked={capability.enabled} disabled={busy || busyBuiltinToggles.has(builtinToggleKey(capability.id)) || capability.status !== "ready"} onChange={(event) => void changeBuiltinCapabilityEnabled(capability, event.target.checked)} aria-label={`${builtinCapabilityLabel(capability.id, t)} ${t("tools.enableBuiltinGroup")}`} />
              </label>
            </div>
            {expandedBuiltins.has(capability.id) && <div className="builtin-tool-list">{capability.tools.map((item) => <div className={`builtin-tool-row ${builtinSelection?.capabilityId === capability.id && builtinSelection.name === item.name ? "selected" : ""}`} key={`${capability.id}:${item.name}`}>
              <button type="button" className="builtin-tool-select" onClick={() => selectBuiltin({ ...item, capabilityId: capability.id })}>
                <ShieldCheck size={15} aria-hidden="true" /><span>{item.name}</span>
              </button>
              <label className="builtin-switch" title={item.enabled ? t("tools.disableBuiltinTool") : t("tools.enableBuiltinTool")}>
                <input type="checkbox" role="switch" checked={item.enabled} disabled={busy || busyBuiltinToggles.has(builtinToggleKey(capability.id, item.name)) || capability.status !== "ready" || !capability.enabled} onChange={(event) => void changeBuiltinToolEnabled(capability, item.name, event.target.checked)} aria-label={`${item.name} ${t("tools.enableBuiltinTool")}`} />
              </label>
            </div>)}</div>}
          </div>) : packages.map((item) => <button type="button" key={item.id} className={`skill-list-item ${selection?.id === item.id ? "selected" : ""}`} onClick={() => select(item)}>
            <span className="skill-list-name"><FileCode2 size={15} />{item.id}</span>
            <span className="skill-list-meta"><span>{item.kind === "cli" ? t("tools.cliCommand") : item.source}</span>{item.kind !== "cli" && <span>v{item.version}</span>}<span>{item.trusted ? t("tools.trusted") : t("tools.untrusted")}</span><span>{item.enabled ? t("tools.enabled") : t("tools.disabled")}</span>{item.status !== "ready" && <span className="skill-status">{item.status}</span>}</span>
          </button>)}
        </div>
      </section>
      <section className="skill-detail">
        {scope === "builtin" ? builtinSelection ? <>
          <div className="skill-detail-heading"><div><span className="eyebrow">{t("tools.builtinsTitle")} · {builtinCapabilityLabel(builtinSelection.capabilityId, t)}</span><h2>{builtinSelection.name}</h2><p>{builtinSelection.description}</p></div><span className="tool-builtin-readonly-indicator" role="img" aria-label={t("tools.readOnly")} title={t("tools.readOnlyDescription")} tabIndex={0}><ShieldCheck size={16} aria-hidden="true" /></span></div>
          <section className="tool-package-actions">
            <h3>{t("tools.builtinAvailability")}</h3>
            <p>{t("tools.builtinAvailabilityDescription")}</p>
            <label className="tool-trust-control builtin-tool-detail-toggle"><span>{t("tools.enableForAgents")}</span><span className="builtin-switch"><input type="checkbox" role="switch" checked={builtinSelection.enabled} disabled={busy || busyBuiltinToggles.has(builtinToggleKey(builtinSelection.capabilityId, builtinSelection.name)) || !catalog?.builtin_capabilities?.find((item) => item.id === builtinSelection.capabilityId)?.enabled} onChange={(event) => { const capability = catalog?.builtin_capabilities?.find((item) => item.id === builtinSelection.capabilityId); if (capability) void changeBuiltinToolEnabled(capability, builtinSelection.name, event.target.checked); }} aria-label={`${builtinSelection.name} ${t("tools.enableBuiltinTool")}`} /></span></label>
          </section>
          <div className="tool-definition-list"><article className="tool-definition"><h3>{t("tools.inputSchema")}</h3><pre>{JSON.stringify(builtinSelection.input_schema, null, 2)}</pre></article></div>
        </> : <div className="skill-empty">{t("tools.selectBuiltin")}</div> : selection && !installMode ? <>
          <div className="skill-detail-heading"><div><span className="eyebrow">{selection.scope} · {selection.source}</span><h2>{selection.id}</h2><p>{selection.description}</p></div><div className="skill-detail-actions"><button type="button" onClick={() => void api.openToolPackageDirectory(scope, selection.id, scope === "project" ? projectId : undefined).catch((reason) => setError((reason as Error).message))} title={t("tools.openFolder")} aria-label={t("tools.openFolder")}><FolderOpen size={15} /></button>{selection.source === "git" && <button type="button" onClick={() => void api.refreshGitToolPackage(scope, selection.id, scope === "project" ? projectId : undefined).then(async (updated) => { await load(); select(updated); }).catch((reason) => setError((reason as Error).message))} title={t("tools.refreshSource")} aria-label={t("tools.refreshSource")} disabled={busy}><RefreshCw size={15} /></button>}<button type="button" className="danger" onClick={() => void remove()} disabled={busy} title={t("tools.delete")} aria-label={t("tools.delete")}><Trash2 size={15} /></button></div></div>
          <div className="skill-metadata">{selection.kind !== "cli" && <span>{t("tools.version", { value: selection.version })}</span>}<span>{t("tools.resources", { count: selection.resource_count })}</span><span>{selection.content_hash.slice(0, 12)}</span></div>
          {selection.status === "invalid" && <p className="form-error" role="alert">{selection.error || t("tools.invalid")}</p>}
          <section className="tool-package-actions">
            <h3><ShieldCheck size={16} />{t("tools.trustTitle")}</h3>
            <p>{t("tools.trustDescription")}</p>
            <label className="tool-trust-control"><input type="checkbox" checked={selection.trusted} disabled={busy || selection.status !== "ready"} onChange={(event) => void changeTrust(event.target.checked)} />{t(selection.trusted ? "tools.trusted" : "tools.trustCode")}</label>
            <label className="tool-trust-control"><input type="checkbox" checked={selection.enabled} disabled={busy || !selection.trusted || selection.status !== "ready"} onChange={(event) => void changeEnabled(event.target.checked)} />{t("tools.enableForAgents")}</label>
          </section>
          <div className="tool-definition-list">{selection.tools.map((tool) => <article className="tool-definition" key={tool.name}><h3>{tool.name}</h3><p>{tool.description}</p><pre>{JSON.stringify(tool.input_schema, null, 2)}</pre></article>)}</div>
        </> : <form className="skill-install-form" onSubmit={(event) => { event.preventDefault(); void install(false); }}>
          <div className="skill-detail-heading"><div><span className="eyebrow">{t("tools.install")}</span><h2>{t("tools.installTo", { scope: scope === "global" ? t("tools.global") : t("tools.project", { suffix: "" }) })}</h2></div></div>
          <div className="skill-source-tabs" role="tablist" aria-label={t("tools.source")}><button type="button" role="tab" aria-selected={source === "cli"} className={source === "cli" ? "selected" : ""} onClick={() => setSource("cli")}><FileCode2 size={15} />{t("tools.cliCommand")}</button><button type="button" role="tab" aria-selected={source === "local"} className={source === "local" ? "selected" : ""} onClick={() => setSource("local")}><FolderOpen size={15} />{t("tools.localFolder")}</button><button type="button" role="tab" aria-selected={source === "upload"} className={source === "upload" ? "selected" : ""} onClick={() => setSource("upload")}><FolderOpen size={15} />{t("tools.uploadArchive")}</button><button type="button" role="tab" aria-selected={source === "git"} className={source === "git" ? "selected" : ""} onClick={() => setSource("git")}><GitBranch size={15} />{t("tools.gitRepository")}</button></div>
          {source === "cli" ? <><label>{t("tools.cliExecutable")}<input aria-label={t("tools.cliExecutable")} required value={cliExecutable} onChange={(event) => setCliExecutable(event.target.value)} placeholder="ffmpeg or C:\\Tools\\ffmpeg.exe" /></label><label>{t("tools.cliId")}<input aria-label={t("tools.cliId")} required value={cliId} onChange={(event) => setCliId(event.target.value)} placeholder="ffmpeg" /></label><label>{t("tools.cliDescription")}<input aria-label={t("tools.cliDescription")} value={cliDescription} onChange={(event) => setCliDescription(event.target.value)} placeholder={t("tools.cliDescriptionHint")} /></label><p className="skill-empty">{t("tools.cliHelpHint")}</p></> : source === "local" ? <label>{t("tools.directory")}<input aria-label={t("tools.directory")} required value={localPath} onChange={(event) => setLocalPath(event.target.value)} onClick={() => void chooseDirectory()} placeholder="C:\\Tools\\my-tool" /></label> : source === "upload" ? <div className="skill-install-field"><label htmlFor="tool-package-archive">{t("tools.uploadArchive")}</label><input id="tool-package-archive" type="text" readOnly required value={archiveFile?.name || ""} placeholder={t("tools.chooseArchive")} onClick={() => archiveInputRef.current?.click()} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); archiveInputRef.current?.click(); } }} /><input ref={archiveInputRef} type="file" accept=".zip,application/zip" required style={{ display: "none" }} onChange={(event) => setArchiveFile(event.currentTarget.files?.[0] || null)} /></div> : <><label>{t("tools.repositoryUrl")}<input aria-label={t("tools.repositoryUrl")} required value={gitUrl} onChange={(event) => setGitUrl(event.target.value)} placeholder="https://github.com/org/tool-repo.git" /></label><label>{t("tools.gitRef")}<input aria-label={t("tools.gitRef")} value={gitRef} onChange={(event) => setGitRef(event.target.value)} /></label><label>{t("tools.subdirectory")}<input aria-label={t("tools.subdirectory")} value={gitSubdirectory} onChange={(event) => setGitSubdirectory(event.target.value)} /></label></>}
          <button type="submit" className="primary skill-command-button" disabled={busy || (source === "cli" ? !cliExecutable.trim() || !cliId.trim() : source === "local" ? !localPath.trim() : source === "upload" ? !archiveFile : !gitUrl.trim())}><Download size={15} />{busy ? t("common.saving") : source === "cli" ? t("tools.registerCli") : t("tools.installAction")}</button>
        </form>}
      </section>
    </div>
    {pendingReplace && <ConfirmDialog title={t("tools.replaceTitle")} description={t("tools.replaceDescription")} confirmLabel={t("tools.replaceAction")} confirming={busy} onCancel={() => setPendingReplace(false)} onConfirm={() => void install(true)} />}
  </section>;
}
