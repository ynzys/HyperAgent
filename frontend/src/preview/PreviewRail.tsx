import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, ChevronsLeft, ChevronsRight, Copy, ExternalLink, Eye, EyeOff, File, FileAudio, FileImage, FileText, FileVideo, FolderOpen, Globe, Pencil, Plus, RefreshCw, RotateCcw, Save, X, ZoomIn, ZoomOut } from "lucide-react";
import { api, type Project, type TreeItem } from "../api";
import { ResourceContentView, WebContentView } from "./ResourceContentView";
import { ResourceContextMenu } from "./ResourceContextMenu";
import { ResourceTree } from "./ResourceTree";
import { isEditableResource, resourceKind, type ResourceTab } from "./resource-types";
import "./PreviewRail.css";

type CachedContent = { content: string; revision: string | null; loading: boolean; error: string | null; dirty: boolean };
export type MessageImagePreview = { id: string; name: string; url: string; requestId: string };
type PreviewRailProps = { project: Project | null; workspaceKey?: string | null; open: boolean; occluded?: boolean; onClose?: () => void; onNotice: (message: string) => void; onRecognizeImage?: (path: string) => Promise<void>; canRecognizeImages?: boolean; messageImagePreview?: MessageImagePreview | null };
type ResourceMenuState = { item: TreeItem; position: { x: number; y: number } };
type ProjectPreviewWorkspace = {
  projectId: string;
  tree: TreeItem[];
  treeLoaded: boolean;
  children: Record<string, TreeItem[]>;
  nextOffsets: Record<string, number | null>;
  expanded: Set<string>;
  tabs: ResourceTab[];
  activeId: string | null;
  contents: Record<string, CachedContent>;
  editing: boolean;
  explorerVisible: boolean;
  webExplorerVisible: boolean;
  showHiddenFiles: boolean;
  webDrafts: Record<string, string>;
  webFrameKeys: Record<string, number>;
  webZooms: Record<string, number>;
  imageFits: Record<string, boolean>;
  imageZooms: Record<string, number>;
};

const tabId = (path: string) => `file:${path}`;
const IMAGE_ZOOM_STEP = 0.05;
const IMAGE_ZOOM_MIN = 0.25;
const IMAGE_ZOOM_MAX = 3;
const MAX_HANDLED_MESSAGE_IMAGE_REQUESTS = 100;
// Cap retained preview workspaces so switching across many project/conversation
// pairs cannot grow this map without bound. The active workspace is never evicted.
const MAX_WORKSPACES = 12;

function resourcePathContains(path: string, ancestor: string) {
  return path === ancestor || path.startsWith(`${ancestor}/`);
}

function remapResourcePath(path: string, source: string, destination: string) {
  return resourcePathContains(path, source) ? `${destination}${path.slice(source.length)}` : path;
}

function createProjectPreviewWorkspace(projectId = ""): ProjectPreviewWorkspace {
  return {
    projectId,
    tree: [],
    treeLoaded: false,
    children: {},
    nextOffsets: {},
    expanded: new Set(),
    tabs: [],
    activeId: null,
    contents: {},
    editing: false,
    explorerVisible: true,
    webExplorerVisible: false,
    showHiddenFiles: false,
    webDrafts: {},
    webFrameKeys: {},
    webZooms: {},
    imageFits: {},
    imageZooms: {},
  };
}

function normalizeWebNavigationUrl(value: string) {
  const normalized = value.trim();
  try {
    const parsed = new URL(normalized);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") throw new Error("unsupported protocol");
    return parsed.toString();
  } catch {
    return null;
  }
}

function displayWebAddress(url: string) {
  const normalized = normalizeWebNavigationUrl(url);
  if (!normalized) return url;
  const parsed = new URL(normalized);
  return parsed.pathname === "/" && !parsed.search && !parsed.hash ? parsed.origin : normalized;
}

function resourceTabIcon(tab: ResourceTab) {
  if (tab.kind === "web") return <Globe size={14} />;
  switch (resourceKind(tab.path)) {
    case "image": return <FileImage size={14} />;
    case "audio": return <FileAudio size={14} />;
    case "video": return <FileVideo size={14} />;
    case "html":
    case "text":
    case "markdown": return <File size={14} />;
    case "pdf":
    case "office": return <FileText size={14} />;
    default: return <File size={14} />;
  }
}

export function PreviewRail({ project, workspaceKey, open, occluded = false, onNotice, onRecognizeImage, canRecognizeImages = false, messageImagePreview = null }: PreviewRailProps) {
  const [workspaces, setWorkspaces] = useState<Record<string, ProjectPreviewWorkspace>>({});
  const [resourceMenu, setResourceMenu] = useState<ResourceMenuState | null>(null);
  const handledMessageImageRequestsRef = useRef(new Set<string>());
  const nativeLayoutEpochRef = useRef({ scope: "", value: 0 });
  const projectId = project?.id || null;
  const activeWorkspaceKey = workspaceKey || (projectId ? `${projectId}:` : null);
  const workspace = projectId && activeWorkspaceKey ? workspaces[activeWorkspaceKey] || createProjectPreviewWorkspace(projectId) : createProjectPreviewWorkspace();
  const { tree, children, expanded, tabs, activeId, contents, editing } = workspace;
  const webZooms = workspace.webZooms || {};
  const imageFits = workspace.imageFits || {};
  const imageZooms = workspace.imageZooms || {};

  function updateWorkspace(targetWorkspaceKey: string, targetProjectId: string, update: (current: ProjectPreviewWorkspace) => ProjectPreviewWorkspace) {
    setWorkspaces((current) => {
      // Re-insert the touched key last so object order tracks recency.
      const { [targetWorkspaceKey]: existing, ...rest } = current;
      const next: Record<string, ProjectPreviewWorkspace> = {
        ...rest,
        [targetWorkspaceKey]: update(existing || createProjectPreviewWorkspace(targetProjectId)),
      };
      const keys = Object.keys(next);
      if (keys.length > MAX_WORKSPACES) {
        for (const key of keys.slice(0, keys.length - MAX_WORKSPACES)) {
          if (key !== activeWorkspaceKey && key !== targetWorkspaceKey) delete next[key];
        }
      }
      return next;
    });
  }

  function updateCurrentWorkspace(update: (current: ProjectPreviewWorkspace) => ProjectPreviewWorkspace) {
    if (!activeWorkspaceKey || !projectId) return;
    updateWorkspace(activeWorkspaceKey, projectId, update);
  }

  const activeTab = tabs.find((tab) => tab.id === activeId) || null;
  const explorerVisible = activeTab?.kind === "web" ? workspace.webExplorerVisible : workspace.explorerVisible;
  const activeKind = activeTab?.kind === "file" ? resourceKind(activeTab.path) : null;
  const activePage = Boolean(activeTab && (activeTab.kind === "web" || (activeKind === "html" && !editing)));
  const activeImage = Boolean(activeTab?.kind === "file" && activeKind === "image");
  const activePageZoom = activeTab ? webZooms[activeTab.id] || 1 : 1;
  const activeImageFit = activeTab ? imageFits[activeTab.id] ?? true : true;
  const activeImageZoom = activeTab ? imageZooms[activeTab.id] || 1 : 1;
  const activeContent = activeTab?.kind === "file" ? contents[activeTab.path] : undefined;
  const breadcrumb = useMemo(() => activeTab?.kind === "file" ? activeTab.path.split("/") : [], [activeTab]);
  const nativeLayoutScope = [
    activeWorkspaceKey || "",
    activeId || "",
    activeTab?.kind || "",
    editing ? "editing" : "viewing",
    open ? "open" : "closed",
    occluded ? "occluded" : "clear",
    resourceMenu ? "menu" : "clear-menu",
  ].join(":");
  if (nativeLayoutEpochRef.current.scope !== nativeLayoutScope) {
    nativeLayoutEpochRef.current = { scope: nativeLayoutScope, value: nativeLayoutEpochRef.current.value + 1 };
  }
  const nativeLayoutEpoch = nativeLayoutEpochRef.current.value;

  useEffect(() => {
    if (!open || !project || !activeWorkspaceKey || workspace.treeLoaded) return;
    void refreshRoot(project.id, activeWorkspaceKey);
  }, [open, project?.id, activeWorkspaceKey, workspace.treeLoaded]);

  useEffect(() => setResourceMenu(null), [projectId, activeWorkspaceKey]);

  useEffect(() => {
    if (!messageImagePreview || !projectId || !activeWorkspaceKey) return;
    if (handledMessageImageRequestsRef.current.has(messageImagePreview.requestId)) return;
    handledMessageImageRequestsRef.current.add(messageImagePreview.requestId);
    if (handledMessageImageRequestsRef.current.size > MAX_HANDLED_MESSAGE_IMAGE_REQUESTS) {
      const oldest = handledMessageImageRequestsRef.current.values().next().value;
      if (oldest) handledMessageImageRequestsRef.current.delete(oldest);
    }
    const id = `attachment:${messageImagePreview.id}`;
    updateWorkspace(activeWorkspaceKey, projectId, (current) => ({
      ...current,
      tabs: current.tabs.some((tab) => tab.id === id) ? current.tabs : [...current.tabs, {
        id,
        kind: "file",
        path: messageImagePreview.name,
        name: messageImagePreview.name,
        previewUrl: messageImagePreview.url,
      }],
      activeId: id,
      editing: false,
      explorerVisible: false,
    }));
  }, [messageImagePreview?.requestId, projectId, activeWorkspaceKey]);

  useEffect(() => {
    if (!project || !activeWorkspaceKey || !activeTab || activeTab.kind !== "file") return;
    const activePath = activeTab.path;
    const kind = resourceKind(activeTab.path);
    if (!["markdown", "html", "text"].includes(kind) || contents[activePath]) return;
    updateWorkspace(activeWorkspaceKey, project.id, (current) => ({ ...current, contents: { ...current.contents, [activePath]: { content: "", revision: null, loading: true, error: null, dirty: false } } }));
    void api.resourceContent(project.id, activePath)
      .then((result) => updateWorkspace(activeWorkspaceKey, project.id, (current) => ({ ...current, contents: { ...current.contents, [activePath]: { content: result.content, revision: result.revision, loading: false, error: null, dirty: false } } })))
      .catch((error) => updateWorkspace(activeWorkspaceKey, project.id, (current) => ({ ...current, contents: { ...current.contents, [activePath]: { content: "", revision: null, loading: false, error: (error as Error).message, dirty: false } } })));
  }, [activeTab?.id, project?.id, activeWorkspaceKey]);

  async function refreshRoot(targetProjectId = project?.id, targetWorkspaceKey = activeWorkspaceKey) {
    if (!targetProjectId || !targetWorkspaceKey) return;
    try {
      const result = await api.tree(targetProjectId);
      updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => ({ ...current, tree: result.items, treeLoaded: true, children: {}, nextOffsets: { "": result.next_offset ?? null }, expanded: new Set() }));
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function toggleDirectory(item: TreeItem) {
    if (!project) return;
    const next = new Set(expanded);
    if (next.has(item.path)) {
      next.delete(item.path);
      updateCurrentWorkspace((current) => ({ ...current, expanded: next }));
      return;
    }
    try {
      const result = children[item.path] ? { items: children[item.path], next_offset: workspace.nextOffsets[item.path] ?? null } : await api.tree(project.id, item.path);
      next.add(item.path);
      updateCurrentWorkspace((current) => ({
        ...current,
        children: children[item.path] ? current.children : { ...current.children, [item.path]: result.items },
        nextOffsets: children[item.path] ? current.nextOffsets : { ...current.nextOffsets, [item.path]: result.next_offset ?? null },
        expanded: next,
      }));
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function loadMoreResources(path: string) {
    if (!project) return;
    const offset = workspace.nextOffsets[path];
    if (offset === undefined || offset === null) return;
    try {
      const result = await api.tree(project.id, path, offset);
      updateCurrentWorkspace((current) => ({
        ...current,
        tree: path ? current.tree : [...current.tree, ...result.items],
        children: path ? { ...current.children, [path]: [...(current.children[path] || []), ...result.items] } : current.children,
        nextOffsets: { ...current.nextOffsets, [path]: result.next_offset ?? null },
      }));
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  function openFile(item: TreeItem) {
    if (!project) return;
    if (["office", "unknown"].includes(resourceKind(item.path))) {
      void openResourceExternally(project.id, item.path);
      return;
    }
    const id = tabId(item.path);
    updateCurrentWorkspace((current) => ({
      ...current,
      tabs: current.tabs.some((tab) => tab.id === id) ? current.tabs : [...current.tabs, { id, kind: "file", path: item.path, name: item.name }],
      activeId: id,
      editing: false,
    }));
  }

  function openWebAtUrl(url: string, allowInitialUrl = false) {
    if (!project) return;
    const normalizedUrl = normalizeWebNavigationUrl(url);
    const tabUrl = normalizedUrl || (allowInitialUrl ? url.trim() : "");
    if (!tabUrl && !allowInitialUrl) return;
    let name = "Web";
    try {
      name = new URL(tabUrl).hostname || "Web";
    } catch {
      // The native bridge only emits normalized HTTP(S) addresses.
    }
    const id = `web:${crypto.randomUUID()}`;
    updateCurrentWorkspace((current) => ({
      ...current,
      tabs: [...current.tabs, { id, kind: "web", path: "", name, url: tabUrl }],
      activeId: id,
      editing: false,
      webExplorerVisible: false,
      webDrafts: { ...current.webDrafts, [id]: displayWebAddress(tabUrl) },
    }));
  }

  async function openWeb() {
    if (!project) return;
    let url = "https://www.baidu.com";
    try {
      url = (await api.applicationSettings()).default_web_url;
    } catch (error) {
      onNotice((error as Error).message);
    }
    openWebAtUrl(url, true);
  }

  function closeTab(id: string) {
    const tab = tabs.find((item) => item.id === id);
    if (tab?.kind === "file" && contents[tab.path]?.dirty && !window.confirm(`Discard unsaved changes to ${tab.name}?`)) return;
    if (!project) return;
    updateCurrentWorkspace((current) => {
      const index = current.tabs.findIndex((item) => item.id === id);
      const next = current.tabs.filter((item) => item.id !== id);
      const { [id]: _draft, ...webDrafts } = current.webDrafts;
      const { [id]: _frameKey, ...webFrameKeys } = current.webFrameKeys;
      const { [id]: _zoom, ...webZooms } = current.webZooms || {};
      const { [id]: _imageFit, ...imageFits } = current.imageFits || {};
      const { [id]: _imageZoom, ...imageZooms } = current.imageZooms || {};
      return { ...current, tabs: next, activeId: current.activeId === id ? next[index]?.id || next[index - 1]?.id || null : current.activeId, editing: current.activeId === id ? false : current.editing, webDrafts, webFrameKeys, webZooms, imageFits, imageZooms };
    });
  }

  function updateContent(targetWorkspaceKey: string, targetProjectId: string, path: string, value: string) {
    updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => {
      const existing = current.contents[path];
      return existing ? { ...current, contents: { ...current.contents, [path]: { ...existing, content: value, dirty: true } } } : current;
    });
  }

  async function saveActiveContent() {
    if (!project || !activeTab || activeTab.kind !== "file" || !activeContent?.dirty) return;
    try {
      const result = await api.saveResourceContent(project.id, activeTab.path, activeContent.content, activeContent.revision);
      updateCurrentWorkspace((current) => {
        const currentContent = current.contents[activeTab.path];
        if (!currentContent || currentContent.content !== activeContent.content) return current;
        return { ...current, contents: { ...current.contents, [activeTab.path]: { ...currentContent, revision: result.revision, dirty: false } } };
      });
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  useEffect(() => {
    function saveOnShortcut(event: KeyboardEvent) {
      if ((!event.ctrlKey && !event.metaKey) || event.key.toLowerCase() !== "s") return;
      if (!open || !editing || !activeTab || activeTab.kind !== "file" || !activeContent?.dirty) return;
      event.preventDefault();
      void saveActiveContent();
    }
    document.addEventListener("keydown", saveOnShortcut);
    return () => document.removeEventListener("keydown", saveOnShortcut);
  }, [open, editing, activeTab, activeContent]);

  async function copyActivePath() {
    if (!activeTab || activeTab.kind !== "file") return;
    try {
      await navigator.clipboard.writeText(activeTab.path);
    } catch {
      onNotice("Unable to copy the relative path");
    }
  }

  async function copyResourcePath(path: string) {
    if (!project) return;
    const separator = project.canonical_path.includes("\\") ? "\\" : "/";
    const absolutePath = `${project.canonical_path.replace(/[\\/]+$/, "")}${separator}${path.replaceAll("/", separator)}`;
    try {
      await navigator.clipboard.writeText(absolutePath);
      setResourceMenu(null);
    } catch {
      onNotice("Unable to copy the resource path");
    }
  }

  async function openResourceExternally(targetProjectId: string, path: string, reveal = false) {
    try {
      if (reveal) await api.revealResource(targetProjectId, path);
      else await api.openResourceExternally(targetProjectId, path);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function openProjectFolder() {
    if (!project) return;
    try {
      await api.openProjectDirectory(project.id);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function renameResource(item: TreeItem) {
    if (!project) return;
    setResourceMenu(null);
    const newName = window.prompt(`Rename ${item.name}`, item.name)?.trim();
    if (!newName || newName === item.name) return;
    try {
      const renamed = await api.renameResource(project.id, item.path, newName);
      updateCurrentWorkspace((current) => {
        const tabs = current.tabs.map((tab) => tab.kind === "file" && !tab.previewUrl ? { ...tab, path: remapResourcePath(tab.path, item.path, renamed.path), name: resourcePathContains(tab.path, item.path) && tab.path === item.path ? renamed.name : tab.name, id: tabId(remapResourcePath(tab.path, item.path, renamed.path)) } : tab);
        const contents = Object.fromEntries(Object.entries(current.contents).map(([path, content]) => [remapResourcePath(path, item.path, renamed.path), content]));
        const remapTabState = <T,>(values: Record<string, T>) => Object.fromEntries(Object.entries(values).map(([id, value]) => [id.startsWith("file:") ? tabId(remapResourcePath(id.slice(5), item.path, renamed.path)) : id, value]));
        const activeId = current.activeId?.startsWith("file:") ? tabId(remapResourcePath(current.activeId.slice(5), item.path, renamed.path)) : current.activeId;
        return { ...current, tabs, activeId, contents, webFrameKeys: remapTabState(current.webFrameKeys), webZooms: remapTabState(current.webZooms), imageFits: remapTabState(current.imageFits || {}), imageZooms: remapTabState(current.imageZooms || {}), tree: [], treeLoaded: false, children: {}, nextOffsets: {}, expanded: new Set() };
      });
      void refreshRoot(project.id);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function deleteResource(item: TreeItem) {
    if (!project || !window.confirm(`Delete ${item.kind === "directory" ? "folder" : "file"} "${item.name}"? This cannot be undone.`)) return;
    setResourceMenu(null);
    try {
      await api.deleteResource(project.id, item.path);
      updateCurrentWorkspace((current) => {
        const removedTabIds = new Set(current.tabs.filter((tab) => tab.kind === "file" && !tab.previewUrl && resourcePathContains(tab.path, item.path)).map((tab) => tab.id));
        const tabs = current.tabs.filter((tab) => !removedTabIds.has(tab.id));
        const contents = Object.fromEntries(Object.entries(current.contents).filter(([path]) => !resourcePathContains(path, item.path)));
        const webFrameKeys = Object.fromEntries(Object.entries(current.webFrameKeys).filter(([id]) => !removedTabIds.has(id)));
        const webZooms = Object.fromEntries(Object.entries(current.webZooms || {}).filter(([id]) => !removedTabIds.has(id)));
        const imageFits = Object.fromEntries(Object.entries(current.imageFits || {}).filter(([id]) => !removedTabIds.has(id)));
        const imageZooms = Object.fromEntries(Object.entries(current.imageZooms || {}).filter(([id]) => !removedTabIds.has(id)));
        return { ...current, tabs, activeId: current.activeId && removedTabIds.has(current.activeId) ? tabs[0]?.id || null : current.activeId, editing: current.activeId && removedTabIds.has(current.activeId) ? false : current.editing, contents, webFrameKeys, webZooms, imageFits, imageZooms, tree: [], treeLoaded: false, children: {}, nextOffsets: {}, expanded: new Set() };
      });
      void refreshRoot(project.id);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function openActiveExternally() {
    if (!activeTab) return;
    if (activeTab.previewUrl) return;
    if (activeTab.kind === "web") {
      if (!activeTab.url) return;
      try {
        await api.openExternalUrl(activeTab.url);
      } catch (error) {
        onNotice((error as Error).message);
      }
      return;
    }
    if (project) await openResourceExternally(project.id, activeTab.path);
  }

  function updateWebDraft(tabId: string, url: string) {
    if (!project) return;
    updateCurrentWorkspace((current) => ({ ...current, webDrafts: { ...current.webDrafts, [tabId]: url } }));
  }

  function navigateWeb(tabId: string, url: string) {
    const normalizedUrl = normalizeWebNavigationUrl(url);
    if (!normalizedUrl) {
      onNotice("Enter a complete HTTP or HTTPS address");
      return;
    }
    let name = "Web";
    try {
      name = new URL(normalizedUrl).hostname || "Web";
    } catch {
      // Preserve a useful tab name while the address is incomplete.
    }
    updateCurrentWorkspace((current) => ({
      ...current,
      tabs: current.tabs.map((tab) => tab.id === tabId ? { ...tab, url: normalizedUrl, name } : tab),
      webDrafts: { ...current.webDrafts, [tabId]: displayWebAddress(normalizedUrl) },
    }));
  }

  function reflectWebNavigation(targetWorkspaceKey: string, targetProjectId: string, tabId: string, url: string) {
    const normalizedUrl = normalizeWebNavigationUrl(url);
    if (!normalizedUrl) return;
    let name = "Web";
    try {
      name = new URL(normalizedUrl).hostname || "Web";
    } catch {
      // The bridge only sends normalized HTTP(S) addresses.
    }
    updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => {
      const tab = current.tabs.find((item) => item.id === tabId);
      if (!tab) return current;
      if (tab.kind !== "web" || tab.url === normalizedUrl) return current;
      return {
        ...current,
        tabs: current.tabs.map((item) => item.id === tabId ? { ...item, url: normalizedUrl, name } : item),
        webDrafts: { ...current.webDrafts, [tabId]: displayWebAddress(normalizedUrl) },
      };
    });
  }

  function reflectWebTitle(targetWorkspaceKey: string, targetProjectId: string, tabId: string, title: string) {
    const normalizedTitle = title.trim();
    if (!normalizedTitle) return;
    updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => {
      const tab = current.tabs.find((item) => item.id === tabId);
      if (!tab || tab.kind !== "web" || tab.name === normalizedTitle) return current;
      return { ...current, tabs: current.tabs.map((item) => item.id === tabId ? { ...item, name: normalizedTitle } : item) };
    });
  }

  function refreshWeb(tabId: string) {
    updateCurrentWorkspace((current) => ({ ...current, webFrameKeys: { ...current.webFrameKeys, [tabId]: (current.webFrameKeys[tabId] || 0) + 1 } }));
  }

  function setWebZoom(tabId: string, zoom: number) {
    const nextZoom = Math.round(Math.min(2, Math.max(0.5, zoom)) * 100) / 100;
    updateCurrentWorkspace((current) => ({ ...current, webZooms: { ...(current.webZooms || {}), [tabId]: nextZoom } }));
  }

  function setImageZoom(tabId: string, zoom: number) {
    const nextZoom = Math.round(Math.min(IMAGE_ZOOM_MAX, Math.max(IMAGE_ZOOM_MIN, zoom)) * 100) / 100;
    updateCurrentWorkspace((current) => ({ ...current, imageFits: { ...(current.imageFits || {}), [tabId]: false }, imageZooms: { ...(current.imageZooms || {}), [tabId]: nextZoom } }));
  }

  function fitImageToView(tabId: string) {
    updateCurrentWorkspace((current) => ({ ...current, imageFits: { ...(current.imageFits || {}), [tabId]: true } }));
  }

  const persistentTabContents = Object.entries(workspaces).flatMap(([ownerWorkspaceKey, ownerWorkspace]) => ownerWorkspace.tabs.map((tab) => {
    const active = ownerWorkspaceKey === activeWorkspaceKey && tab.id === ownerWorkspace.activeId;
    const ownerKind = tab.kind === "file" ? resourceKind(tab.path) : null;
    const ownerContent = tab.kind === "file" ? ownerWorkspace.contents[tab.path] : undefined;
    return <div className={`resource-tab-content${active ? "" : " resource-content-hidden"}`} key={`${ownerWorkspaceKey}:${tab.id}`} aria-hidden={!active}>
      {tab.kind === "web"
        ? <WebContentView tabId={tab.id} previewKey={`${ownerWorkspaceKey}:${tab.id}`} title={tab.name} url={tab.url || ""} active={active} visible={active && open && !occluded && !resourceMenu} layoutEpoch={nativeLayoutEpoch} reloadKey={ownerWorkspace.webFrameKeys[tab.id] || 0} zoom={ownerWorkspace.webZooms?.[tab.id] || 1} sandbox="allow-forms allow-popups allow-scripts" onWebNavigation={(url) => reflectWebNavigation(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, url)} onWebOpenRequest={openWebAtUrl} onWebTitleChange={(title) => reflectWebTitle(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, title)} onNativeError={onNotice} />
        : ownerKind === "html"
          ? <><WebContentView tabId={tab.id} previewKey={`${ownerWorkspaceKey}:${tab.id}`} title={tab.name} url={api.resourcePreviewUrl(ownerWorkspace.projectId, tab.path)} active={active && !ownerWorkspace.editing} visible={active && !ownerWorkspace.editing && open && !occluded && !resourceMenu} layoutEpoch={nativeLayoutEpoch} reloadKey={ownerWorkspace.webFrameKeys[tab.id] || 0} zoom={ownerWorkspace.webZooms?.[tab.id] || 1} sandbox="allow-forms allow-popups allow-scripts" onWebNavigation={(url) => reflectWebNavigation(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, url)} onWebOpenRequest={openWebAtUrl} onNativeError={onNotice} />{active && ownerWorkspace.editing && <ResourceContentView projectId={ownerWorkspace.projectId} tab={tab} content={ownerContent?.content || ""} loading={Boolean(ownerContent?.loading)} error={ownerContent?.error || null} editing onContentChange={(value) => updateContent(ownerWorkspaceKey, ownerWorkspace.projectId, tab.path, value)} onOpenExternal={() => void openResourceExternally(ownerWorkspace.projectId, tab.path)} onWebOpenRequest={openWebAtUrl} />}</>
          : <ResourceContentView projectId={ownerWorkspace.projectId} tab={tab} content={ownerContent?.content || ""} loading={Boolean(ownerContent?.loading)} error={ownerContent?.error || null} editing={active && ownerWorkspace.editing} imageFit={ownerWorkspace.imageFits?.[tab.id] ?? true} imageZoom={ownerWorkspace.imageZooms?.[tab.id] || 1} onContentChange={(value) => updateContent(ownerWorkspaceKey, ownerWorkspace.projectId, tab.path, value)} onImageZoom={(zoom) => updateWorkspace(ownerWorkspaceKey, ownerWorkspace.projectId, (current) => ({ ...current, imageFits: { ...(current.imageFits || {}), [tab.id]: false }, imageZooms: { ...(current.imageZooms || {}), [tab.id]: Math.round(Math.min(IMAGE_ZOOM_MAX, Math.max(IMAGE_ZOOM_MIN, zoom)) * 100) / 100 } }))} onOpenExternal={() => void openResourceExternally(ownerWorkspace.projectId, tab.path)} onWebOpenRequest={openWebAtUrl} />}
    </div>;
  }));

  const activeFileActions = activeTab?.kind === "file" && !activeTab.previewUrl ? <>
    <button type="button" onClick={() => updateCurrentWorkspace((current) => ({ ...current, editing: !current.editing }))} disabled={!activeKind || !isEditableResource(activeKind)} title={editing ? "View rendered content" : "Edit source"} aria-label={editing ? "View rendered content" : "Edit source"}>{editing ? <Eye size={15} /> : <Pencil size={15} />}</button>
    {activeContent?.dirty && <button type="button" onClick={() => void saveActiveContent()} title="Save file" aria-label="Save file"><Save size={15} /></button>}
    <button type="button" onClick={() => void copyActivePath()} title="Copy relative path" aria-label="Copy relative path"><Copy size={15} /></button>
  </> : null;

  const activePageActions = activePage && project && activeTab ? <>
    <button type="button" onClick={() => setWebZoom(activeTab.id, activePageZoom - 0.1)} disabled={activePageZoom <= 0.5} title={`Zoom out (${Math.round(activePageZoom * 100)}%)`} aria-label="Zoom out"><ZoomOut size={15} /></button>
    <button type="button" onClick={() => setWebZoom(activeTab.id, 1)} disabled={activePageZoom === 1} title="Reset zoom to 100%" aria-label="Reset zoom"><RotateCcw size={15} /></button>
    <button type="button" onClick={() => setWebZoom(activeTab.id, activePageZoom + 0.1)} disabled={activePageZoom >= 2} title={`Zoom in (${Math.round(activePageZoom * 100)}%)`} aria-label="Zoom in"><ZoomIn size={15} /></button>
    {activeTab.kind === "file" && <button type="button" onClick={() => refreshWeb(activeTab.id)} title="Reload preview" aria-label="Reload preview"><RefreshCw size={15} /></button>}
  </> : null;

  const activeImageActions = activeImage && project && activeTab ? <>
    <button type="button" onClick={() => setImageZoom(activeTab.id, activeImageFit ? 1 - IMAGE_ZOOM_STEP : activeImageZoom - IMAGE_ZOOM_STEP)} disabled={!activeImageFit && activeImageZoom <= IMAGE_ZOOM_MIN} title={`Zoom out (${activeImageFit ? "fit" : `${Math.round(activeImageZoom * 100)}%`})`} aria-label="Zoom out"><ZoomOut size={15} /></button>
    <button type="button" onClick={() => setImageZoom(activeTab.id, activeImageFit ? 1 + IMAGE_ZOOM_STEP : activeImageZoom + IMAGE_ZOOM_STEP)} disabled={!activeImageFit && activeImageZoom >= IMAGE_ZOOM_MAX} title={`Zoom in (${activeImageFit ? "fit" : `${Math.round(activeImageZoom * 100)}%`})`} aria-label="Zoom in"><ZoomIn size={15} /></button>
    <button type="button" onClick={() => fitImageToView(activeTab.id)} disabled={activeImageFit} title="Fit image to view" aria-label="Fit image to view"><RotateCcw size={15} /></button>
  </> : null;

  return <aside className={`preview-rail${open ? " open" : ""}${explorerVisible ? "" : " explorer-hidden"}`} aria-label="Resource workspace" onPointerDownCapture={(event) => {
    if (!resourceMenu || (event.target instanceof Element && event.target.closest(".resource-context-menu"))) return;
    setResourceMenu(null);
  }}>
    <div className="resource-tabs" role="tablist" aria-label="Open resources">
      {tabs.map((tab) => <div className={`resource-tab${tab.id === activeId ? " active" : ""}`} key={tab.id}><button type="button" role="tab" aria-selected={tab.id === activeId} onClick={() => updateCurrentWorkspace((current) => ({ ...current, activeId: tab.id, editing: tab.id === current.activeId ? current.editing : false }))} title={tab.name}>{resourceTabIcon(tab)}<span>{tab.name}</span></button><button type="button" className="resource-tab-close" onClick={() => closeTab(tab.id)} title={`Close ${tab.name}`} aria-label={`Close ${tab.name}`}><X size={13} /></button></div>)}
      <button type="button" className="resource-tab-add" onClick={() => void openWeb()} title="Open web page" aria-label="Open web page"><Plus size={16} /></button>
    </div>
    <div className="resource-context-bar">
      {activeTab?.kind === "web" ? <form className="resource-web-toolbar" onSubmit={(event) => { event.preventDefault(); navigateWeb(activeTab.id, (workspace.webDrafts[activeTab.id] ?? activeTab.url ?? "").trim()); }}><button className="resource-web-control" type="button" onClick={() => refreshWeb(activeTab.id)} disabled={!activeTab.url} title="Refresh page" aria-label="Refresh page"><RefreshCw size={15} /></button><input aria-label="Web address" value={workspace.webDrafts[activeTab.id] ?? activeTab.url ?? ""} onChange={(event) => updateWebDraft(activeTab.id, event.target.value)} placeholder="https://example.com" /><button className="resource-web-control" type="submit" title="Go to address" aria-label="Go to address"><ArrowRight size={15} /></button></form> : activeTab?.kind === "file" ? <div className="resource-breadcrumb">{[...(activeTab.previewUrl ? ["Chat attachment", activeTab.name] : [project?.display_name, ...breadcrumb])].filter(Boolean).map((part, index) => <span key={`${part}-${index}`}>{index ? <b>/</b> : null}{part}</span>)}</div> : <div className="resource-breadcrumb">Files</div>}
      <div className="resource-actions">
        {activeFileActions}
        {activePageActions}
        {activeImageActions}
        {activeTab && !activeTab.previewUrl && <button type="button" onClick={() => void openActiveExternally()} title="Open externally" aria-label="Open externally"><ExternalLink size={15} /></button>}
        {activeTab?.kind === "file" && !activeTab.previewUrl && <button type="button" onClick={() => project && void openResourceExternally(project.id, activeTab.path, true)} title="Reveal in file explorer" aria-label="Reveal in file explorer"><FolderOpen size={16} /></button>}
        <button type="button" onClick={() => updateCurrentWorkspace((current) => activeTab?.kind === "web" ? { ...current, webExplorerVisible: !current.webExplorerVisible } : { ...current, explorerVisible: !current.explorerVisible })} title={explorerVisible ? "Hide file explorer" : "Show file explorer"} aria-label={explorerVisible ? "Hide file explorer" : "Show file explorer"}>{explorerVisible ? <ChevronsRight size={16} /> : <ChevronsLeft size={16} />}</button>
      </div>
    </div>
    <div className="resource-body"><main className="resource-canvas">{persistentTabContents}{!activeTab && <ResourceContentView projectId="" tab={null} content="" loading={false} error={null} editing={false} onContentChange={() => undefined} onOpenExternal={() => undefined} />}{resourceMenu && <div className="resource-context-menu-canvas-dismiss" aria-hidden="true" onPointerDown={() => setResourceMenu(null)} onContextMenu={(event) => { event.preventDefault(); setResourceMenu(null); }} />}</main>{explorerVisible && <section className="resource-explorer"><header><strong><button type="button" onClick={() => void openProjectFolder()} disabled={!project} title="Open project folder" aria-label="Open project folder"><FolderOpen size={15} /></button> Files</strong><span className="resource-explorer-actions"><button type="button" onClick={() => updateCurrentWorkspace((current) => ({ ...current, showHiddenFiles: !current.showHiddenFiles }))} title={workspace.showHiddenFiles ? "Hide hidden files" : "Show hidden files"} aria-label={workspace.showHiddenFiles ? "Hide hidden files" : "Show hidden files"}>{workspace.showHiddenFiles ? <Eye size={15} /> : <EyeOff size={15} />}</button><button type="button" onClick={() => void refreshRoot()} title="Refresh files" aria-label="Refresh files"><RefreshCw size={15} /></button></span></header><nav>{project ? <ResourceTree items={tree} expanded={expanded} children={children} nextOffsets={workspace.nextOffsets} selectedPath={activeTab?.kind === "file" && !activeTab.previewUrl ? activeTab.path : null} showHiddenFiles={workspace.showHiddenFiles} onToggleDirectory={(item) => void toggleDirectory(item)} onOpenFile={openFile} onContextMenu={(item, position) => setResourceMenu({ item, position })} onLoadMore={(path) => void loadMoreResources(path)} /> : <div className="resource-explorer-empty">Select a project to browse local files.</div>}</nav></section>}</div>
    {resourceMenu && <ResourceContextMenu item={resourceMenu.item} position={resourceMenu.position} onClose={() => setResourceMenu(null)} onRename={() => void renameResource(resourceMenu.item)} onCopyPath={() => void copyResourcePath(resourceMenu.item.path)} onRecognizeImage={() => { const path = resourceMenu.item.path; setResourceMenu(null); if (onRecognizeImage) void onRecognizeImage(path); else onNotice("Open a chat with a vision-enabled model to recognize this image."); }} imageRecognitionDisabled={!canRecognizeImages} onDelete={() => void deleteResource(resourceMenu.item)} onOpenExternally={() => { setResourceMenu(null); if (project) void openResourceExternally(project.id, resourceMenu.item.path, resourceMenu.item.kind === "directory"); }} />}
  </aside>;
}
