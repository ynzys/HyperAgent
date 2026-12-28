import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { ArrowRight, ChevronsLeft, ChevronsRight, Copy, ExternalLink, Eye, EyeOff, File, FileAudio, FileDown, FileImage, FileText, FileVideo, FolderOpen, Globe, ListPlus, ListX, PenTool, Pencil, RefreshCw, RotateCcw, Save, TerminalSquare, X, ZoomIn, ZoomOut } from "lucide-react";
import { ApiError, api, type Project, type TreeItem } from "../api";
import { ResourceContentView, WebContentView } from "./ResourceContentView";
import { SavePreviewFileButton } from "./SavePreviewFileButton";
import { ResourceContextMenu } from "./ResourceContextMenu";
import { ResourceTree } from "./ResourceTree";
import type { CanvasTabHandle } from "./CanvasTab";
import type { CanvasAction, CanvasActionClaim, CanvasActionOutcome, CanvasActionRequest } from "./canvas-tool-types";
import { isEditableResource, isEditableTextEncoding, resourceKind, type ResourceTab, type TerminalCommandRequest } from "./resource-types";
import { chatPreviewPathCandidates, isAbsoluteChatPath, type PreviewOpenRequest } from "./preview-target";
import { useI18n } from "../i18n";
import { IS_DESKTOP_MODE, IS_WEB_MODE } from "../product";
import "./PreviewRail.css";

const TerminalTab = lazy(() => import("./TerminalTab").then(({ TerminalTab: component }) => ({ default: component })));
const CanvasTab = lazy(() => import("./CanvasTab").then(({ CanvasTab: component }) => ({ default: component })));
const EMPTY_CANVAS = JSON.stringify({ type: "excalidraw", version: 2, source: "hyperagent", elements: [], appState: {}, files: {} });

type CachedContent = { content: string; revision: string | null; loading: boolean; error: string | null; dirty: boolean; encoding?: string | null };
export type MessageImagePreview = { id: string; name: string; url: string; requestId: string };
type PreviewRailProps = { project: Project | null; workspaceKey?: string | null; open: boolean; layoutRevision?: number; occluded?: boolean; workspaceRevision?: number; onClose?: () => void; onNotice: (message: string) => void; onFileOpened?: () => void; onFileTabsCleared?: (hasOtherTabs: boolean) => void; onInsertPath?: (path: string) => void; onRecognizeImage?: (path: string) => Promise<void>; canRecognizeImages?: boolean; messageImagePreview?: MessageImagePreview | null; previewOpenRequest?: PreviewOpenRequest | null; canvasActionRequest?: CanvasActionRequest | null; resourceRevealRequest?: { projectId: string; path: string; requestId: string } | null };
type ResourceMenuState = { item: TreeItem; position: { x: number; y: number }; root?: boolean; pasteFilesAvailable?: boolean };
type PathCandidateState = { requestedPath: string; items: TreeItem[]; anchor?: HTMLElement; incomplete?: boolean };
type WorkspacePathSearchIndex = { files: TreeItem[]; complete: boolean };
type ProjectPreviewWorkspace = {
  projectId: string;
  tree: TreeItem[];
  treeLoaded: boolean;
  children: Record<string, TreeItem[]>;
  nextOffsets: Record<string, number | null>;
  expanded: Set<string>;
  tabs: ResourceTab[];
  nextTerminalNumber: number;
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
  explorerWidth: number;
};

const tabId = (path: string, source = "project") => `file:${source}:${path}`;
const IMAGE_ZOOM_STEP = 0.05;
const IMAGE_ZOOM_MIN = 0.25;
const IMAGE_ZOOM_MAX = 3;
const EXPLORER_DEFAULT_WIDTH = 190;
const EXPLORER_RESIZE_STEP = 16;
const EXPLORER_RESIZE_LARGE_STEP = 40;
const MAX_HANDLED_PREVIEW_REQUESTS = 100;
const MAX_PATH_SEARCH_INDEXES = 8;
const PATH_SEARCH_INDEX_TTL_MS = 30_000;
const NATIVE_WEB_OPEN_REQUEST_DEDUP_WINDOW_MS = 300;
/** Tool calls arrive in bursts, and each refresh re-reads the project; coalesce them. */
const WORKSPACE_REFRESH_DEBOUNCE_MS = 300;
// Cap retained preview workspaces so switching across many project/conversation
// pairs cannot grow this map without bound. The active workspace is never evicted.
const MAX_WORKSPACES = 12;
const MAX_PREVIEW_TABS = 32;
const MAX_PREVIEW_CONTENT_BYTES = 16 * 1024 * 1024;
const PREVIEW_TAB_ACTIONS_POPUP_WIDTH = 190;
const PREVIEW_TAB_ACTIONS_POPUP_HEIGHT = 200;
const workspacePathSearchIndexes = new Map<string, { expiresAt: number; result: Promise<WorkspacePathSearchIndex> }>();

function limitPreviewWorkspace(workspace: ProjectPreviewWorkspace): ProjectPreviewWorkspace {
  const tabs = [...workspace.tabs];
  const contents = { ...workspace.contents };
  let bytes = Object.values(contents).reduce((size, item) => size + item.content.length * 2, 0);
  for (const tab of [...tabs]) {
    if (tabs.length <= MAX_PREVIEW_TABS && bytes <= MAX_PREVIEW_CONTENT_BYTES) break;
    if (tab.id === workspace.activeId || (tab.kind === "file" && contents[tab.path]?.dirty)) continue;
    tabs.splice(tabs.indexOf(tab), 1);
    if (tab.kind === "file" && !tabs.some((item) => item.kind === "file" && item.path === tab.path)) {
      bytes -= (contents[tab.path]?.content.length || 0) * 2;
      delete contents[tab.path];
    }
  }
  const retain = <T,>(values: Record<string, T>) => Object.fromEntries(Object.entries(values || {}).filter(([id]) => tabs.some((tab) => tab.id === id)));
  return { ...workspace, tabs, contents, webDrafts: retain(workspace.webDrafts), webFrameKeys: retain(workspace.webFrameKeys), webZooms: retain(workspace.webZooms), imageFits: retain(workspace.imageFits), imageZooms: retain(workspace.imageZooms) };
}

function resourcePathContains(path: string, ancestor: string) {
  return path === ancestor || path.startsWith(`${ancestor}/`);
}

function remapResourcePath(path: string, source: string, destination: string) {
  return resourcePathContains(path, source) ? `${destination}${path.slice(source.length)}` : path;
}

async function buildWorkspacePathSearchIndex(projectId: string, workspace: ProjectPreviewWorkspace): Promise<WorkspacePathSearchIndex> {
  const files = new Map<string, TreeItem>();
  const pendingDirectories: string[] = [];
  const queuedDirectories = new Set<string>();
  const visitedCachedDirectories = new Set<string>();
  let complete = true;
  const addItems = (items: TreeItem[]) => {
    for (const item of items) {
      if (item.kind === "file") files.set(item.path.replaceAll("\\", "/"), item);
      else if (!queuedDirectories.has(item.path)) {
        queuedDirectories.add(item.path);
        pendingDirectories.push(item.path);
      }
    }
  };

  const visitCached = (directoryPath: string, items: TreeItem[]) => {
    if (directoryPath && visitedCachedDirectories.has(directoryPath)) return;
    if (directoryPath) visitedCachedDirectories.add(directoryPath);
    addItems(items);
    for (const item of items) {
      if (item.kind === "directory" && workspace.children[item.path]) {
        visitCached(item.path, workspace.children[item.path]);
      }
    }
  };
  visitCached("", workspace.tree);

  const listDirectory = async (directoryPath: string) => {
    const cachedItems = directoryPath ? workspace.children[directoryPath] || [] : workspace.tree;
    const hasCachedItems = directoryPath ? Object.hasOwn(workspace.children, directoryPath) : workspace.treeLoaded;
    const items = [...cachedItems];
    let offset = hasCachedItems ? workspace.nextOffsets[directoryPath] ?? null : 0;
    try {
      while (offset !== null) {
        const page = await api.tree(projectId, directoryPath, offset);
        items.push(...page.items);
        offset = page.next_offset ?? null;
      }
    } catch {
      return { items, complete: false };
    }
    return { items, complete: true };
  };

  const root = await listDirectory("");
  complete &&= root.complete;
  addItems(root.items);

  while (pendingDirectories.length) {
    const batch = pendingDirectories.splice(0, 8);
    const directoryItems = await Promise.all(batch.map((directoryPath) => listDirectory(directoryPath)));
    for (const directory of directoryItems) {
      complete &&= directory.complete;
      addItems(directory.items);
    }
  }

  return { files: [...files.values()], complete };
}

function getWorkspacePathSearchIndex(projectId: string, workspace: ProjectPreviewWorkspace) {
  const now = Date.now();
  const cached = workspacePathSearchIndexes.get(projectId);
  if (cached && cached.expiresAt > now) {
    workspacePathSearchIndexes.delete(projectId);
    workspacePathSearchIndexes.set(projectId, cached);
    return cached.result;
  }
  if (cached) workspacePathSearchIndexes.delete(projectId);

  const result = buildWorkspacePathSearchIndex(projectId, workspace);
  const entry = { expiresAt: now + PATH_SEARCH_INDEX_TTL_MS, result };
  workspacePathSearchIndexes.set(projectId, entry);
  while (workspacePathSearchIndexes.size > MAX_PATH_SEARCH_INDEXES) {
    const oldestProjectId = workspacePathSearchIndexes.keys().next().value;
    if (oldestProjectId === undefined) break;
    workspacePathSearchIndexes.delete(oldestProjectId);
  }
  void result.then((index) => {
    if (!index.complete && workspacePathSearchIndexes.get(projectId) === entry) workspacePathSearchIndexes.delete(projectId);
  }, () => {
    if (workspacePathSearchIndexes.get(projectId) === entry) workspacePathSearchIndexes.delete(projectId);
  });
  return result;
}

function matchingWorkspacePathCandidates(path: string, index: WorkspacePathSearchIndex) {
  const normalized = path.replaceAll("\\", "/").replace(/^\.\//, "").replace(/^\/+|\/+$/g, "").toLocaleLowerCase();
  if (!normalized) return [];
  const pathMatches = index.files.filter((item) => item.path.replaceAll("\\", "/").toLocaleLowerCase() === normalized);
  if (pathMatches.length) return pathMatches.sort((left, right) => left.path.localeCompare(right.path));
  if (/[\\/]/.test(path.trim()) || isAbsoluteChatPath(path.trim())) {
    return index.files.filter((item) => item.path.replaceAll("\\", "/").toLocaleLowerCase().endsWith(`/${normalized}`)).sort((left, right) => left.path.localeCompare(right.path));
  }
  const basename = normalized.split("/").at(-1);
  return index.files.filter((item) => item.name.toLocaleLowerCase() === basename).sort((left, right) => left.path.localeCompare(right.path));
}

function invalidateWorkspacePathSearchIndex(projectId: string | null) {
  if (projectId) workspacePathSearchIndexes.delete(projectId);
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
    nextTerminalNumber: 1,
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
    explorerWidth: EXPLORER_DEFAULT_WIDTH,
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
  if (tab.kind === "terminal") return <TerminalSquare size={14} />;
  if (tab.kind === "web") return <Globe size={14} />;
  switch (resourceKind(tab.path)) {
    case "canvas": return <PenTool size={14} />;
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

export function PreviewRail({ project, workspaceKey, open, layoutRevision = 0, occluded = false, workspaceRevision = 0, onClose, onNotice, onFileOpened, onFileTabsCleared, onInsertPath, onRecognizeImage, canRecognizeImages = false, messageImagePreview = null, previewOpenRequest = null, canvasActionRequest = null, resourceRevealRequest = null }: PreviewRailProps) {
  const { t } = useI18n();
  const [workspaces, setWorkspaces] = useState<Record<string, ProjectPreviewWorkspace>>({});
  const [activeCanvasEditor, setActiveCanvasEditor] = useState<CanvasTabHandle | null>(null);
  const activeCanvasEditorRef = useRef<CanvasTabHandle | null>(null);
  const [exportingCanvas, setExportingCanvas] = useState(false);
  const [resourceMenu, setResourceMenu] = useState<ResourceMenuState | null>(null);
  const pastingFilesRef = useRef(false);
  const [tabActionsOpen, setTabActionsOpen] = useState(false);
  const [tabCloseConfirmation, setTabCloseConfirmation] = useState<{ id: string; name: string } | null>(null);
  const [deleteConfirmation, setDeleteConfirmation] = useState<TreeItem | null>(null);
  const [deletingResource, setDeletingResource] = useState(false);
  const [savingTabCloseId, setSavingTabCloseId] = useState<string | null>(null);
  const [pathCandidates, setPathCandidates] = useState<PathCandidateState | null>(null);
  const [pathCandidatePosition, setPathCandidatePosition] = useState<{ left: number; top: number } | null>(null);
  const [renameTarget, setRenameTarget] = useState<TreeItem | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renamingResource, setRenamingResource] = useState(false);
  const [resourceUploadDirectory, setResourceUploadDirectory] = useState<string | null>(null);
  const [uploadingResources, setUploadingResources] = useState(false);
  const [highlightedResourcePath, setHighlightedResourcePath] = useState<string | null>(null);
  const resourceHighlightTimerRef = useRef<number | null>(null);
  const workspaceUploadInputRef = useRef<HTMLInputElement | null>(null);
  const handledMessageImageRequestsRef = useRef(new Set<string>());
  const handledPreviewOpenRequestsRef = useRef(new Set<string>());
  const handledResourceRevealRequestsRef = useRef(new Set<string>());
  const pendingResourceRevealPathRef = useRef<string | null>(null);
  const appliedWorkspaceRevisionRef = useRef(workspaceRevision);
  const workspacesRef = useRef(workspaces);
  const contentSaveRequestsRef = useRef(new Map<string, Promise<{ dirty: boolean }>>());
  const contentSaveRevisionsRef = useRef(new Map<string, { previousRevision: string | null; revision: string | null }>());
  const nativeLayoutEpochRef = useRef({ scope: "", value: 0 });
  const resourceBodyRef = useRef<HTMLDivElement | null>(null);
  const tabActionsButtonRef = useRef<HTMLButtonElement | null>(null);
  const tabActionsOpenRef = useRef(false);
  const nativeTabActionsPopupSessionRef = useRef<string | null>(null);
  const nativeTabActionsPopupSequenceRef = useRef(0);
  const nativeTabActionsPopupQueueRef = useRef<Promise<unknown>>(Promise.resolve());
  const resourceExplorerNavRef = useRef<HTMLElement | null>(null);
  const pathCandidatesDialogRef = useRef<HTMLElement | null>(null);
  const pathOpenRequestVersionRef = useRef(0);
  const explorerResizePointerRef = useRef<number | null>(null);
  const recentNativeWebOpenRequestsRef = useRef(new Map<string, number>());
  const projectId = project?.id || null;
  const activeWorkspaceKey = workspaceKey || (projectId ? `${projectId}:` : null);
  const workspace = projectId && activeWorkspaceKey ? workspaces[activeWorkspaceKey] || createProjectPreviewWorkspace(projectId) : createProjectPreviewWorkspace();
  const { tree, children, expanded, tabs, activeId, contents, editing } = workspace;
  const webZooms = workspace.webZooms || {};
  const imageFits = workspace.imageFits || {};
  const imageZooms = workspace.imageZooms || {};
  // Tauri child webviews sit above the main DOM, so their popup menu needs its own top-level window.
  const useNativeTabActionsPopup = IS_DESKTOP_MODE && isTauri();
  const macDesktop = /Macintosh/i.test(navigator.userAgent);
  const canPasteFiles = !!project && IS_DESKTOP_MODE && isTauri() && (macDesktop || /Windows/i.test(navigator.userAgent));
  const pasteMenu = canPasteFiles && resourceMenu?.item.kind === "directory" ? resourceMenu.position : null;

  useEffect(() => {
    if (!pasteMenu) return;
    let disposed = false;
    const updateClipboardState = async () => {
      let available = false;
      try {
        const paths = await invoke<string[]>("read_clipboard_file_paths");
        available = paths.length > 0;
      } catch {
        // Leave Paste disabled when the clipboard cannot be read.
      }
      if (!disposed) {
        setResourceMenu((current) => current?.position === pasteMenu ? { ...current, pasteFilesAvailable: available } : current);
      }
    };
    void updateClipboardState();
    // Recheck when returning from Finder, without polling the macOS pasteboard.
    const interval = macDesktop ? undefined : window.setInterval(updateClipboardState, 1_000);
    if (macDesktop) window.addEventListener("focus", updateClipboardState);
    return () => {
      disposed = true;
      window.removeEventListener("focus", updateClipboardState);
      window.clearInterval(interval);
    };
  }, [pasteMenu, macDesktop]);

  function enqueueNativeTabActionsPopupCommand(command: string, args?: Record<string, unknown>) {
    const next = nativeTabActionsPopupQueueRef.current.then(() => invoke(command, args));
    nativeTabActionsPopupQueueRef.current = next.catch(() => undefined);
    return next;
  }

  function closeTabActions(closeNativePopup = true) {
    const sessionId = nativeTabActionsPopupSessionRef.current;
    nativeTabActionsPopupSessionRef.current = null;
    nativeTabActionsPopupSequenceRef.current += 1;
    tabActionsOpenRef.current = false;
    setTabActionsOpen(false);
    if (closeNativePopup && useNativeTabActionsPopup && sessionId) {
      void enqueueNativeTabActionsPopupCommand("preview_tab_actions_popup_close", { sessionId }).catch(() => undefined);
    }
  }

  function openTabActions() {
    const button = tabActionsButtonRef.current;
    if (!button) return;
    tabActionsOpenRef.current = true;
    setTabActionsOpen(true);
    if (!useNativeTabActionsPopup) return;

    const sequence = ++nativeTabActionsPopupSequenceRef.current;
    const sessionId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    nativeTabActionsPopupSessionRef.current = sessionId;
    const bounds = button.getBoundingClientRect();
    const shell = document.querySelector<HTMLElement>(".shell");
    void enqueueNativeTabActionsPopupCommand("preview_tab_actions_popup_open", {
      x: bounds.left,
      y: bounds.bottom + 4,
      width: PREVIEW_TAB_ACTIONS_POPUP_WIDTH,
      height: PREVIEW_TAB_ACTIONS_POPUP_HEIGHT,
      theme: shell?.dataset.theme || "dark",
      accent: shell?.dataset.accent || "neutral",
      sessionId,
      hasProject: Boolean(project),
      hasTabs: tabs.length > 0,
    }).catch((error: unknown) => {
      if (nativeTabActionsPopupSequenceRef.current !== sequence) return;
      nativeTabActionsPopupSessionRef.current = null;
      tabActionsOpenRef.current = false;
      setTabActionsOpen(false);
      onNotice(error instanceof Error ? error.message : String(error));
    });
  }

  function terminalTabName(tab: ResourceTab) {
    if (tab.kind !== "terminal") return tab.name;
    const index = tab.terminalNumber ?? tabs.filter((item) => item.kind === "terminal").findIndex((item) => item.id === tab.id) + 1;
    return t("preview.terminalNumber", { index });
  }

  function updateWorkspace(targetWorkspaceKey: string, targetProjectId: string, update: (current: ProjectPreviewWorkspace) => ProjectPreviewWorkspace) {
    setWorkspaces((current) => {
      // Re-insert the touched key last so object order tracks recency.
      const { [targetWorkspaceKey]: existing, ...rest } = current;
      const next: Record<string, ProjectPreviewWorkspace> = {
        ...rest,
        [targetWorkspaceKey]: limitPreviewWorkspace(update(existing || createProjectPreviewWorkspace(targetProjectId))),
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

  async function renameProjectResource(item: TreeItem, newName: string) {
    if (!project || !activeWorkspaceKey) throw new Error("No active project is available to rename the canvas");
    const renamed = await api.renameResource(project.id, item.path, newName);
    updateWorkspace(activeWorkspaceKey, project.id, (current) => {
      const tabs = current.tabs.map((tab) => tab.kind === "file" && tab.source !== "local" && !tab.previewUrl
        ? {
          ...tab,
          path: remapResourcePath(tab.path, item.path, renamed.path),
          name: tab.path === item.path ? renamed.name : tab.name,
          id: tabId(remapResourcePath(tab.path, item.path, renamed.path)),
        }
        : tab);
      const contents = Object.fromEntries(Object.entries(current.contents).map(([path, content]) => [
        remapResourcePath(path, item.path, renamed.path), content,
      ]));
      const activeId = current.activeId?.startsWith("file:project:")
        ? tabId(remapResourcePath(current.activeId.slice("file:project:".length), item.path, renamed.path))
        : current.activeId;
      const remapTabState = <T,>(values: Record<string, T>) => Object.fromEntries(Object.entries(values).map(([id, value]) => [
        id.startsWith("file:project:")
          ? tabId(remapResourcePath(id.slice("file:project:".length), item.path, renamed.path))
          : id,
        value,
      ]));
      const remapTreeItem = (treeItem: TreeItem): TreeItem => ({
        ...treeItem,
        path: remapResourcePath(treeItem.path, item.path, renamed.path),
        name: treeItem.path === item.path ? renamed.name : treeItem.name,
      });
      return {
        ...current,
        tabs,
        activeId,
        contents,
        tree: current.tree.map(remapTreeItem),
        children: Object.fromEntries(Object.entries(current.children).map(([path, items]) => [
          remapResourcePath(path, item.path, renamed.path), items.map(remapTreeItem),
        ])),
        nextOffsets: Object.fromEntries(Object.entries(current.nextOffsets).map(([path, offset]) => [
          remapResourcePath(path, item.path, renamed.path), offset,
        ])),
        expanded: new Set([...current.expanded].map((path) => remapResourcePath(path, item.path, renamed.path))),
        webFrameKeys: remapTabState(current.webFrameKeys),
        webZooms: remapTabState(current.webZooms),
        imageFits: remapTabState(current.imageFits || {}),
        imageZooms: remapTabState(current.imageZooms || {}),
      };
    });
    void refreshWorkspaceAfterMutation(activeWorkspaceKey, project.id);
    return renamed;
  }

  function toggleExplorerVisibility() {
    updateCurrentWorkspace((current) => activeTab?.kind === "web"
      ? { ...current, webExplorerVisible: !current.webExplorerVisible }
      : { ...current, explorerVisible: !current.explorerVisible });
  }

  function boundedExplorerWidth(desiredWidth: number) {
    const bodyWidth = resourceBodyRef.current?.getBoundingClientRect().width || EXPLORER_DEFAULT_WIDTH * 1.5;
    const maxWidth = Math.max(EXPLORER_DEFAULT_WIDTH, Math.floor(bodyWidth * 2 / 3));
    return Math.min(maxWidth, Math.max(EXPLORER_DEFAULT_WIDTH, Math.round(desiredWidth)));
  }

  function setExplorerWidth(desiredWidth: number) {
    const nextWidth = boundedExplorerWidth(desiredWidth);
    updateCurrentWorkspace((current) => current.explorerWidth === nextWidth ? current : { ...current, explorerWidth: nextWidth });
  }

  function resizeExplorerAt(clientX: number) {
    const bounds = resourceBodyRef.current?.getBoundingClientRect();
    if (!bounds) return;
    setExplorerWidth(bounds.right - clientX);
  }

  const activeTab = tabs.find((tab) => tab.id === activeId) || null;
  const hasFileTabs = tabs.some((tab) => tab.kind === "file");
  const hasTabs = tabs.length > 0;
  useLayoutEffect(() => {
    if (!pathCandidates) {
      setPathCandidatePosition(null);
      return;
    }
    const dialog = pathCandidatesDialogRef.current;
    if (!dialog) return;
    const anchor = pathCandidates.anchor;
    const updatePosition = () => {
      if (anchor && !anchor.isConnected) {
        setPathCandidates(null);
        return;
      }
      const anchorBounds = anchor?.getBoundingClientRect();
      const transcriptBounds = anchor?.closest<HTMLElement>(".transcript")?.getBoundingClientRect();
      if (anchorBounds && (anchorBounds.bottom < (transcriptBounds?.top ?? 0) || anchorBounds.top > (transcriptBounds?.bottom ?? window.innerHeight))) {
        setPathCandidates(null);
        return;
      }
      const availableWidth = Math.max(1, Math.min(window.innerWidth - 24, (transcriptBounds?.width ?? window.innerWidth) - 24));
      const dialogWidth = Math.min(400, availableWidth);
      dialog.style.width = `${dialogWidth}px`;
      const dialogBounds = dialog.getBoundingClientRect();
      const minLeft = transcriptBounds ? transcriptBounds.left + 12 : 12;
      const maxLeft = Math.min(window.innerWidth - dialogWidth - 12, transcriptBounds ? transcriptBounds.right - dialogWidth - 12 : window.innerWidth - dialogWidth - 12);
      const left = anchorBounds
        ? Math.max(minLeft, Math.min(anchorBounds.left, maxLeft))
        : Math.max(12, (window.innerWidth - dialogWidth) / 2);
      const minTop = transcriptBounds ? transcriptBounds.top + 12 : 12;
      const maxTop = Math.min(window.innerHeight - dialogBounds.height - 12, transcriptBounds ? transcriptBounds.bottom - dialogBounds.height - 12 : window.innerHeight - dialogBounds.height - 12);
      let top = anchorBounds ? anchorBounds.bottom + 8 : (window.innerHeight - dialogBounds.height) / 2;
      if (anchorBounds && top + dialogBounds.height > (transcriptBounds?.bottom ?? window.innerHeight) - 12) top = anchorBounds.top - dialogBounds.height - 8;
      top = Math.max(minTop, Math.min(top, maxTop));
      setPathCandidatePosition((current) => current?.left === left && current.top === top ? current : { left, top });
    };
    updatePosition();
    window.addEventListener("scroll", updatePosition, true);
    window.addEventListener("resize", updatePosition);
    return () => {
      window.removeEventListener("scroll", updatePosition, true);
      window.removeEventListener("resize", updatePosition);
    };
  }, [pathCandidates]);
  useEffect(() => {
    if (!pathCandidates) return;
    const closeOutsidePopover = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)
        || pathCandidatesDialogRef.current?.contains(target)
        || pathCandidates.anchor?.contains(target)) return;
      setPathCandidates(null);
    };
    document.addEventListener("pointerdown", closeOutsidePopover);
    return () => document.removeEventListener("pointerdown", closeOutsidePopover);
  }, [pathCandidates]);
  const previousOpenRef = useRef(open);
  useEffect(() => {
    if (!previousOpenRef.current && open && !hasTabs) {
      updateCurrentWorkspace((current) => current.explorerVisible ? current : { ...current, explorerVisible: true });
    }
    previousOpenRef.current = open;
  }, [open, hasTabs, activeWorkspaceKey]);
  useEffect(() => {
    if (!hasFileTabs) onFileTabsCleared?.(hasTabs);
  }, [activeWorkspaceKey, hasFileTabs, hasTabs, onFileTabsCleared]);
  const explorerVisible = activeTab?.kind === "web" ? workspace.webExplorerVisible : workspace.explorerVisible;
  useEffect(() => {
    const path = pendingResourceRevealPathRef.current;
    const rows = resourceExplorerNavRef.current?.querySelectorAll<HTMLButtonElement>(".resource-tree-row");
    const target = path && rows ? Array.from(rows).find((row) => row.title === path) : null;
    if (!target) return;
    target.scrollIntoView?.({ block: "nearest" });
    pendingResourceRevealPathRef.current = null;
  }, [activeWorkspaceKey, children, expanded, explorerVisible, tree]);
  useEffect(() => {
    if (!resourceRevealRequest || resourceRevealRequest.projectId !== projectId || !projectId || !activeWorkspaceKey) return;
    if (handledResourceRevealRequestsRef.current.has(resourceRevealRequest.requestId)) return;
    handledResourceRevealRequestsRef.current.add(resourceRevealRequest.requestId);
    let active = true;
    void refreshWorkspaceAfterMutation(activeWorkspaceKey, projectId).then((refreshed) => {
      if (!active || !refreshed) return;
      pendingResourceRevealPathRef.current = resourceRevealRequest.path;
      setHighlightedResourcePath(resourceRevealRequest.path);
      updateWorkspace(activeWorkspaceKey, projectId, (current) => {
        const selectedTab = current.tabs.find((tab) => tab.id === current.activeId);
        if (selectedTab?.kind === "web") {
          return current.webExplorerVisible ? current : { ...current, webExplorerVisible: true };
        }
        return current.explorerVisible ? current : { ...current, explorerVisible: true };
      });
      if (resourceHighlightTimerRef.current !== null) window.clearTimeout(resourceHighlightTimerRef.current);
      resourceHighlightTimerRef.current = window.setTimeout(() => {
        setHighlightedResourcePath((current) => current === resourceRevealRequest.path ? null : current);
        resourceHighlightTimerRef.current = null;
      }, 2400);
    });
    return () => { active = false; };
  }, [resourceRevealRequest?.requestId, projectId, activeWorkspaceKey]);
  useEffect(() => () => {
    if (resourceHighlightTimerRef.current !== null) window.clearTimeout(resourceHighlightTimerRef.current);
  }, []);
  const activeKind = activeTab?.kind === "file" ? resourceKind(activeTab.path) : null;
  const activePage = Boolean(activeTab && (activeTab.kind === "web" || (activeKind === "html" && !editing)));
  const activeImage = Boolean(activeTab?.kind === "file" && activeKind === "image");
  const activePageZoom = activeTab ? webZooms[activeTab.id] || 1 : 1;
  const activeImageFit = activeTab ? imageFits[activeTab.id] ?? true : true;
  const activeImageZoom = activeTab ? imageZooms[activeTab.id] || 1 : 1;
  const explorerWidth = workspace.explorerWidth || EXPLORER_DEFAULT_WIDTH;
  const activeContent = activeTab?.kind === "file" ? contents[activeTab.path] : undefined;
  const activeTabRef = useRef(activeTab);
  activeTabRef.current = activeTab;
  activeCanvasEditorRef.current = activeCanvasEditor;
  const breadcrumb = useMemo(() => activeTab?.kind === "file" ? activeTab.path.split("/") : [], [activeTab]);
  const nativeLayoutScope = [
    activeWorkspaceKey || "",
    activeId || "",
    activeTab?.kind || "",
    editing ? "editing" : "viewing",
    open ? "open" : "closed",
    occluded ? "occluded" : "clear",
    renameTarget ? "rename" : "clear-rename",
  ].join(":");
  if (nativeLayoutEpochRef.current.scope !== nativeLayoutScope) {
    nativeLayoutEpochRef.current = { scope: nativeLayoutScope, value: nativeLayoutEpochRef.current.value + 1 };
  }
  const nativeLayoutEpoch = nativeLayoutEpochRef.current.value;

  useEffect(() => {
    workspacesRef.current = workspaces;
  });

  useEffect(() => {
    if (appliedWorkspaceRevisionRef.current === workspaceRevision) return;
    appliedWorkspaceRevisionRef.current = workspaceRevision;
    if (!projectId) return;
    // While the rail is closed there is nothing to keep current: let it reload on open.
    if (!open || !activeWorkspaceKey) {
      invalidateWorkspaces();
      return;
    }
    const timer = window.setTimeout(() => {
      void refreshWorkspaceAfterMutation(activeWorkspaceKey, projectId);
    }, WORKSPACE_REFRESH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [workspaceRevision]);

  useEffect(() => {
    if (!open || !project || !activeWorkspaceKey || workspace.treeLoaded) return;
    void refreshRoot(project.id, activeWorkspaceKey);
  }, [open, project?.id, activeWorkspaceKey, workspace.treeLoaded]);

  useEffect(() => {
    setResourceMenu(null);
    setRenameTarget(null);
    setRenameValue("");
    setRenamingResource(false);
  }, [projectId, activeWorkspaceKey]);

  useEffect(() => {
    if (!messageImagePreview || !projectId || !activeWorkspaceKey) return;
    if (handledMessageImageRequestsRef.current.has(messageImagePreview.requestId)) return;
    handledMessageImageRequestsRef.current.add(messageImagePreview.requestId);
    if (handledMessageImageRequestsRef.current.size > MAX_HANDLED_PREVIEW_REQUESTS) {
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
        source: "attachment",
        previewUrl: messageImagePreview.url,
      }],
      activeId: id,
      editing: false,
      explorerVisible: false,
    }));
  }, [messageImagePreview?.requestId, projectId, activeWorkspaceKey]);

  useEffect(() => {
    if (!previewOpenRequest || !projectId || !activeWorkspaceKey) return;
    if (handledPreviewOpenRequestsRef.current.has(previewOpenRequest.requestId)) return;
    handledPreviewOpenRequestsRef.current.add(previewOpenRequest.requestId);
    if (handledPreviewOpenRequestsRef.current.size > MAX_HANDLED_PREVIEW_REQUESTS) {
      const oldest = handledPreviewOpenRequestsRef.current.values().next().value;
      if (oldest) handledPreviewOpenRequestsRef.current.delete(oldest);
    }
    if (previewOpenRequest.kind === "web") {
      openWebAtUrl(previewOpenRequest.url);
      return;
    }
    if (previewOpenRequest.kind === "terminal") {
      manageTerminal(previewOpenRequest.action, previewOpenRequest.terminalIndex, previewOpenRequest.command, previewOpenRequest.requestId);
      return;
    }
    const path = previewOpenRequest.path;
    void openPathInPreview(path).catch((error) => {
      onNotice(error instanceof Error ? error.message : "Unable to open preview path");
    });
  }, [previewOpenRequest, projectId, activeWorkspaceKey]);

  useEffect(() => {
    if (!project || !activeWorkspaceKey || !activeTab || activeTab.kind !== "file" || activeTab.source === "attachment") return;
    const activePath = activeTab.path;
    const kind = resourceKind(activeTab.path);
    if (!["markdown", "html", "text", "canvas"].includes(kind) || contents[activePath]) return;
    const pending: CachedContent = { content: "", revision: null, loading: true, error: null, dirty: false, encoding: null };
    updateWorkspace(activeWorkspaceKey, project.id, (current) => ({ ...current, contents: { ...current.contents, [activePath]: pending } }));
    const complete = (value: CachedContent) => setWorkspaces((current) => {
      const owner = current[activeWorkspaceKey];
      // Closing, evicting, or reopening the tab invalidates this request's token.
      if (!owner || owner.contents[activePath] !== pending) return current;
      return { ...current, [activeWorkspaceKey]: limitPreviewWorkspace({ ...owner, contents: { ...owner.contents, [activePath]: value } }) };
    });
    const loadContent = activeTab.source === "local" ? api.localPreviewContent(activePath) : api.resourceContent(project.id, activePath);
    void loadContent
      .then((result) => complete({ content: result.content, revision: result.revision, loading: false, error: null, dirty: false, encoding: result.encoding || "utf-8" }))
      .catch((error) => complete({ content: "", revision: null, loading: false, error: (error as Error).message, dirty: false, encoding: null }));
  }, [activeTab?.id, project?.id, activeWorkspaceKey]);

  async function refreshRoot(targetProjectId = project?.id, targetWorkspaceKey = activeWorkspaceKey) {
    if (!targetProjectId || !targetWorkspaceKey) return;
    invalidateWorkspacePathSearchIndex(targetProjectId);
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
      if (!children[item.path]) invalidateWorkspacePathSearchIndex(project.id);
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
      invalidateWorkspacePathSearchIndex(project.id);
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

  /** Re-reads the root and every directory the reader has open, keeping the expansion. */
  async function refreshWorkspaceAfterMutation(targetWorkspaceKey: string, targetProjectId: string, excludedPath?: string): Promise<boolean> {
    invalidateWorkspacePathSearchIndex(targetProjectId);
    const expandedPaths = [...(workspacesRef.current[targetWorkspaceKey]?.expanded ?? [])]
      .filter((path) => !excludedPath || !resourcePathContains(path, excludedPath));
    try {
      const root = await api.tree(targetProjectId);
      const folders = await Promise.all(expandedPaths.map(async (path) => ({ path, result: await api.tree(targetProjectId, path) })));
      invalidateWorkspacePathSearchIndex(targetProjectId);
      updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => ({
        ...current,
        tree: root.items,
        treeLoaded: true,
        children: Object.fromEntries(folders.map((folder) => [folder.path, folder.result.items])),
        nextOffsets: {
          "": root.next_offset ?? null,
          ...Object.fromEntries(folders.map((folder) => [folder.path, folder.result.next_offset ?? null])),
        },
      }));
    } catch {
      // A listing can fail while the model is mid-write; the next tool call retries.
      return false;
    }
    await reloadOpenContents(targetWorkspaceKey, targetProjectId);
    markOtherWorkspacesStale(targetWorkspaceKey);
    return true;
  }

  /** Replaces cached file contents the model may have rewritten, never a dirty buffer. */
  async function reloadOpenContents(targetWorkspaceKey: string, targetProjectId: string) {
    const current = workspacesRef.current[targetWorkspaceKey];
    if (!current) return;
    const targets = current.tabs.filter((tab) => tab.kind === "file"
      && (tab.source ?? "project") === "project"
      && !tab.previewUrl
      && ["markdown", "html", "text"].includes(resourceKind(tab.path))
      && current.contents[tab.path]
      && !current.contents[tab.path].dirty);
    await Promise.all(targets.map(async (tab) => {
      try {
        const result = await api.resourceContent(targetProjectId, tab.path);
        updateWorkspace(targetWorkspaceKey, targetProjectId, (workspaceState) => {
          const existing = workspaceState.contents[tab.path];
          if (!existing || existing.dirty || existing.content === result.content) return workspaceState;
          return {
            ...workspaceState,
            contents: {
              ...workspaceState.contents,
              [tab.path]: { ...existing, content: result.content, revision: result.revision, loading: false, error: null, encoding: result.encoding || "utf-8" },
            },
          };
        });
      } catch {
        // The file may be gone; the tree refresh is what reports the deletion.
      }
    }));
  }

  /** Another conversation's explorer is cached too, and the same Run can invalidate it. */
  function markOtherWorkspacesStale(keepWorkspaceKey: string) {
    setWorkspaces((current) => {
      let changed = false;
      const next: Record<string, ProjectPreviewWorkspace> = {};
      for (const [key, value] of Object.entries(current)) {
        if (key === keepWorkspaceKey || !value.treeLoaded) {
          next[key] = value;
          continue;
        }
        changed = true;
        next[key] = { ...value, treeLoaded: false, children: {}, nextOffsets: {} };
      }
      return changed ? next : current;
    });
  }

  function invalidateWorkspaces() {
    setWorkspaces((current) => {
      let changed = false;
      const next: Record<string, ProjectPreviewWorkspace> = {};
      for (const [key, value] of Object.entries(current)) {
        if (value.treeLoaded) changed = true;
        next[key] = { ...value, treeLoaded: false, children: {}, nextOffsets: {} };
      }
      return changed ? next : current;
    });
  }

  function openFile(item: TreeItem, hideExplorer = false) {
    if (!project) return;
    pathOpenRequestVersionRef.current += 1;
    if (["office", "unknown"].includes(resourceKind(item.path))) {
      void openResourceExternally(project.id, item.path);
      return;
    }
    onFileOpened?.();
    const id = tabId(item.path);
    updateCurrentWorkspace((current) => ({
      ...current,
      tabs: current.tabs.some((tab) => tab.id === id) ? current.tabs : [...current.tabs, { id, kind: "file", path: item.path, name: item.name, source: "project" }],
      activeId: id,
      editing: false,
      explorerVisible: hideExplorer ? false : current.explorerVisible,
    }));
  }

  async function createCanvasFile() {
    if (!project) return;
    const name = `canvas-${Date.now()}.excalidraw`;
    const path = `excalidraw/${name}`;
    try {
      const created = await api.createResourceFile(project.id, path, EMPTY_CANVAS);
      invalidateWorkspaces();
      openFile({ name, path: created.path, kind: "file" }, true);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  async function exportCanvasSvg(tab: ResourceTab) {
    if (!project || !activeCanvasEditor || exportingCanvas) return;
    setExportingCanvas(true);
    try {
      const svgContent = await activeCanvasEditor.exportSvg();
      if (!svgContent) return;
      const name = `${tab.name.replace(/\.excalidraw$/i, "")}-${Date.now()}.svg`;
      const exported = await api.createResourceFile(project.id, `excalidraw/output-svg/${name}`, svgContent);
      await revealResourceInExplorer(exported.path);
    } catch (error) {
      onNotice((error as Error).message);
    } finally {
      setExportingCanvas(false);
    }
  }

  async function runCanvasAction(request: CanvasActionRequest, claim: CanvasActionClaim): Promise<CanvasActionOutcome> {
    const action = claim.action as CanvasAction;
    if (!project || request.projectId !== project.id) throw new Error("The canvas belongs to a different project");
    if (action.action === "list") {
      const pendingDirectories = [""];
      const visitedDirectories = new Set<string>();
      const canvasFiles: Array<{ name: string; path: string }> = [];
      let scannedEntries = 0;
      while (pendingDirectories.length && scannedEntries < 10_000) {
        const directory = pendingDirectories.shift()!;
        if (visitedDirectories.has(directory)) continue;
        visitedDirectories.add(directory);
        let offset = 0;
        let nextOffset: number | null = 0;
        while (nextOffset !== null && scannedEntries < 10_000) {
          const page = await api.tree(project.id, directory, offset);
          scannedEntries += page.items.length;
          for (const item of page.items) {
            if (item.kind === "directory") pendingDirectories.push(item.path);
            else if (item.path.toLowerCase().endsWith(".excalidraw")) {
              canvasFiles.push({ name: item.name, path: item.path });
            }
          }
          nextOffset = page.next_offset ?? null;
          offset = nextOffset ?? offset;
        }
      }
      canvasFiles.sort((left, right) => left.path.localeCompare(right.path));
      return { output: { canvases: canvasFiles, truncated: pendingDirectories.length > 0 || scannedEntries >= 10_000 } };
    }
    if (action.action === "list_open") {
      const canvasTabs = tabs.filter((tab) => tab.kind === "file" && resourceKind(tab.path) === "canvas");
      return { output: {
        canvases: canvasTabs.map((tab) => ({
          name: tab.name,
          path: tab.path,
          active: tab.id === activeTab?.id,
        })),
        active_path: activeTab?.kind === "file" && resourceKind(activeTab.path) === "canvas"
          ? activeTab.path
          : null,
      } };
    }
    if (action.action === "close") {
      const target = action.path
        ? tabs.find((tab) => tab.kind === "file" && tab.path === action.path)
        : activeTab?.kind === "file" && resourceKind(activeTab.path) === "canvas"
          ? activeTab
          : null;
      if (!target || target.kind !== "file" || resourceKind(target.path) !== "canvas") {
        throw new Error(action.path ? `Canvas is not open: ${action.path}` : "There is no active canvas to close");
      }
      const hasUnsavedChanges = tabHasUnsavedChanges(target);
      if (hasUnsavedChanges && !action.discard_unsaved_changes) {
        throw new Error("Save the canvas before closing it, or explicitly set discard_unsaved_changes=true");
      }
      if (hasUnsavedChanges) removeTab(target.id);
      else closeTab(target.id);
      return { output: { path: target.path, closed: true, discarded_unsaved_changes: hasUnsavedChanges } };
    }
    if (action.action === "close_all") {
      const canvasTabs = tabs.filter((tab) => tab.kind === "file" && resourceKind(tab.path) === "canvas");
      if (!canvasTabs.length) return { output: { closed: [], closed_count: 0 } };
      const dirtyTabs = canvasTabs.filter(tabHasUnsavedChanges);
      if (dirtyTabs.length && !action.discard_unsaved_changes) {
        throw new Error(
          `Save open canvas files before closing all canvases, or explicitly set discard_unsaved_changes=true: ${dirtyTabs.map((tab) => tab.name).join(", ")}`,
        );
      }
      const canvasTabIds = new Set(canvasTabs.map((tab) => tab.id));
      updateCurrentWorkspace((current) => {
        const nextTabs = current.tabs.filter((tab) => !canvasTabIds.has(tab.id));
        const activeIndex = current.tabs.findIndex((tab) => tab.id === current.activeId);
        const nextActiveId = canvasTabIds.has(current.activeId || "")
          ? nextTabs[Math.min(activeIndex, nextTabs.length - 1)]?.id || null
          : current.activeId;
        const nextContents = { ...current.contents };
        for (const tab of canvasTabs) {
          if (!nextTabs.some((item) => item.kind === "file" && item.path === tab.path)) delete nextContents[tab.path];
        }
        return { ...current, tabs: nextTabs, activeId: nextActiveId, contents: nextContents, editing: canvasTabIds.has(current.activeId || "") ? false : current.editing };
      });
      if (!tabs.some((tab) => tab.kind === "file" && !canvasTabIds.has(tab.id))) {
        onFileTabsCleared?.(tabs.some((tab) => !canvasTabIds.has(tab.id)));
      }
      if (tabs.every((tab) => canvasTabIds.has(tab.id))) onClose?.();
      return { output: {
        closed: canvasTabs.map((tab) => tab.path),
        closed_count: canvasTabs.length,
        discarded_unsaved_changes: dirtyTabs.length > 0,
      } };
    }
    if (action.action === "open") {
      if (!action.path) throw new Error("Provide a project-relative canvas path to open");
      const resource = await api.resourceMetadata(project.id, action.path);
      if (resource.kind !== "file" || !resource.path.toLowerCase().endsWith(".excalidraw")) {
        throw new Error(`Canvas resource not found: ${action.path}`);
      }
      openFile(resource, true);
      return { output: { path: resource.path, opened: true } };
    }
    if (action.action === "rename") {
      if (!action.path || !action.new_name) throw new Error("Provide the current canvas path and a new file name");
      const resource = await api.resourceMetadata(project.id, action.path);
      if (resource.kind !== "file" || !resource.path.toLowerCase().endsWith(".excalidraw")) {
        throw new Error(`Canvas resource not found: ${action.path}`);
      }
      const renamed = await renameProjectResource(
        { name: resource.name, path: resource.path, kind: "file" }, action.new_name,
      );
      return { output: { old_path: resource.path, path: renamed.path, name: renamed.name, renamed: true } };
    }
    if (action.action === "create") {
      const path = action.path || `excalidraw/canvas-${Date.now()}.excalidraw`;
      const name = path.split("/").at(-1)!;
      const created = await api.createResourceFile(project.id, path, EMPTY_CANVAS);
      invalidateWorkspaces();
      openFile({ name, path: created.path, kind: "file" }, true);
    } else if (action.path && (
      activeTabRef.current?.kind !== "file" || activeTabRef.current.path !== action.path
    )) {
      try {
        const resource = await api.resourceMetadata(project.id, action.path);
        if (resource.kind !== "file" || !resource.path.toLowerCase().endsWith(".excalidraw")) {
          throw new Error(`Canvas resource not found: ${action.path}`);
        }
        openFile(resource, true);
      } catch (error) {
        // A model-provided path is part of the tool result, not a user navigation request.
        // Return path errors to the model without flashing the file tree or a preview toast.
        const index = await getWorkspacePathSearchIndex(
          project.id, workspacesRef.current[activeWorkspaceKey || ""] || workspace,
        );
        const matches = matchingWorkspacePathCandidates(action.path, index)
          .filter((item) => item.path.toLowerCase().endsWith(".excalidraw"));
        if (matches.length === 1) openFile(matches[0], true);
        else throw error;
      }
    }
    const deadline = Date.now() + Math.min(claim.remaining_ms, 20_000);
    while (Date.now() < deadline) {
      const currentTab = activeTabRef.current;
      const editor = activeCanvasEditorRef.current;
      if (currentTab?.kind === "file" && currentTab.source === "project"
        && (!action.path || currentTab.path === action.path)
        && currentTab.path.toLowerCase().endsWith(".excalidraw")
        && editor?.isReady()) {
        if (action.action === "create") {
          return { output: { path: currentTab.path, created: true, saved: true } };
        }
        if (action.action === "read") return { output: editor.readScene(action.offset) };
        if (action.action === "zoom_in" || action.action === "zoom_out" || action.action === "zoom_to_fit"
          || action.action === "zoom_to_selection" || action.action === "center_canvas"
          || action.action === "center_selection" || action.action === "pan") {
          editor.controlView(action);
          return { output: { path: currentTab.path, action: action.action, changed_content: false } };
        }
        if (action.action === "select") {
          const selectedIds = editor.selectElements(action.element_ids);
          return { output: { path: currentTab.path, selected_ids: selectedIds } };
        }
        if (action.action === "clear") {
          editor.clearSelection();
          return { output: { path: currentTab.path, selection_cleared: true } };
        }
        if (action.action === "add" || action.action === "update" || action.action === "delete") {
          const elementIds = editor.applyAction(action);
          await new Promise((resolve) => window.requestAnimationFrame(() => resolve(undefined)));
          const saved = editor.serialize();
          updateContent(activeWorkspaceKey!, project.id, currentTab.path, saved);
          return { output: { path: currentTab.path, changed_ids: elementIds, saved: false } };
        }
        if (action.action === "save") {
          const serialized = editor.serialize();
          const saveResult = await savePreviewContent(activeWorkspaceKey!, project.id, currentTab.path, serialized, editor);
          return { output: { path: currentTab.path, saved: !saveResult.dirty, unsaved_changes: saveResult.dirty } };
        }
        if (action.action === "export_svg") {
          const svg = await editor.exportSvg();
          if (!svg) throw new Error("Unable to export the canvas as SVG");
          const name = `${currentTab.name.replace(/\.excalidraw$/i, "")}-${Date.now()}.svg`;
          const result = await api.createResourceFile(project.id, `excalidraw/output-svg/${name}`, svg);
          await revealResourceInExplorer(result.path);
          return { output: { path: result.path } };
        }
      }
      await new Promise((resolve) => window.setTimeout(resolve, 50));
    }
    throw new Error("The requested canvas is not ready in the desktop preview");
  }

  useEffect(() => {
    if (!canvasActionRequest || !project || !IS_DESKTOP_MODE) return;
    void (async () => {
      let claimToken: string | null = null;
      try {
        const claim = await api.claimCanvasAction(
          canvasActionRequest.actionId, canvasActionRequest.projectId, canvasActionRequest.conversationId,
        );
        claimToken = claim.claim_token;
        const output = await runCanvasAction(
          { ...canvasActionRequest, claimToken },
          claim,
        );
        await api.acknowledgeCanvasAction(
          { ...canvasActionRequest, claimToken }, output,
        );
      } catch (error) {
        if (claimToken) {
          await api.acknowledgeCanvasAction(
            { ...canvasActionRequest, claimToken },
            { error: (error as Error).message.slice(0, 500) },
          ).catch(() => undefined);
        }
      }
    })();
    return undefined;
  }, [canvasActionRequest?.actionId, project?.id]);

  async function revealResourceInExplorer(path: string) {
    if (!project || !activeWorkspaceKey) return;
    const targetProjectId = project.id;
    const directoryPaths = path.split("/").slice(0, -1).map((_, index, parts) => parts.slice(0, index + 1).join("/"));
    const directories = ["", ...directoryPaths];

    async function loadThroughTarget(directory: string, target: string) {
      const items: TreeItem[] = [];
      let offset = 0;
      let nextOffset: number | null = 0;
      do {
        const page = await api.tree(targetProjectId, directory, offset);
        items.push(...page.items);
        nextOffset = page.next_offset ?? null;
        if (items.some((item) => item.path === target) || nextOffset === null) break;
        offset = nextOffset;
      } while (true);
      return { path: directory, items, nextOffset };
    }

    try {
      const listings = await Promise.all(directories.map((directory, index) =>
        loadThroughTarget(directory, directoryPaths[index] || path),
      ));
      const root = listings[0];
      const children = Object.fromEntries(listings.slice(1).map((listing) => [listing.path, listing.items]));
      const nextOffsets = Object.fromEntries(listings.map((listing) => [listing.path, listing.nextOffset]));
      pendingResourceRevealPathRef.current = path;
      invalidateWorkspacePathSearchIndex(project.id);
      updateWorkspace(activeWorkspaceKey, targetProjectId, (current) => ({
        ...current,
        tree: root.items,
        treeLoaded: true,
        children: { ...current.children, ...children },
        nextOffsets: { ...current.nextOffsets, ...nextOffsets },
        expanded: new Set([...current.expanded, ...directoryPaths]),
        explorerVisible: true,
      }));
      markOtherWorkspacesStale(activeWorkspaceKey);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  function openLocalFile(path: string, name: string, hideExplorer = false) {
    if (!project) return;
    pathOpenRequestVersionRef.current += 1;
    if (["office", "unknown"].includes(resourceKind(path))) {
      void openLocalPathExternally(path);
      return;
    }
    onFileOpened?.();
    const id = tabId(path, "local");
    updateCurrentWorkspace((current) => ({
      ...current,
      tabs: current.tabs.some((tab) => tab.id === id) ? current.tabs : [...current.tabs, { id, kind: "file", path, name, source: "local" }],
      activeId: id,
      editing: false,
      explorerVisible: hideExplorer ? false : current.explorerVisible,
    }));
  }

  async function openResolvedResource(resource: TreeItem, local: boolean, hideExplorer = false) {
    if (resource.kind === "directory") {
      if (!local && (resource.path === "." || resource.path === project?.canonical_path)) {
        await openProjectFolder();
        return;
      }
      if (local) await openLocalPathExternally(resource.path);
      else await openResourceExternally(project!.id, resource.path);
      return;
    }
    if (local) openLocalFile(resource.path, resource.name, hideExplorer);
    else openFile(resource, hideExplorer);
  }

  async function openPathInPreview(path: string) {
    if (!project) return;
    const requestVersion = ++pathOpenRequestVersionRef.current;
    const isCurrentRequest = () => requestVersion === pathOpenRequestVersionRef.current;
    setPathCandidates(null);
    let lastError: unknown;
    const candidates = chatPreviewPathCandidates(path, project.canonical_path);
    for (const candidate of candidates) {
      if (candidate === ".") {
        await openProjectFolder();
        return;
      }
      if (isAbsoluteChatPath(candidate) && !IS_WEB_MODE) {
        try {
          const resource = await api.localPreviewMetadata(candidate);
          if (!isCurrentRequest()) return;
          await openResolvedResource(resource, true, true);
          return;
        } catch (error) {
          if (!isCurrentRequest()) return;
          lastError = error;
        }
      }
      try {
        const resource = await api.resourceMetadata(project.id, candidate);
        if (!isCurrentRequest()) return;
        await openResolvedResource(resource, false, true);
        return;
      } catch (error) {
        if (!isCurrentRequest()) return;
        lastError = error;
      }
    }

    const index = await getWorkspacePathSearchIndex(project.id, workspacesRef.current[activeWorkspaceKey || ""] || workspace);
    if (!isCurrentRequest()) return;
    const matches = matchingWorkspacePathCandidates(path, index);
    const anchor = previewOpenRequest?.kind === "path" && previewOpenRequest.path === path ? previewOpenRequest.anchor : undefined;
    if (matches.length > 1) {
      setPathCandidates({ requestedPath: path, items: matches, anchor, incomplete: !index.complete });
      return;
    }
    if (matches.length === 1) {
      await openResolvedResource(matches[0], false, true);
      return;
    }
    onNotice(!index.complete
      ? t("preview.pathSearchIncomplete", { path })
      : lastError instanceof ApiError && lastError.status === 404
        ? t("preview.resourceNotFound", { path })
        : (lastError as Error)?.message || "Unable to open preview path");
  }

  async function openMarkdownLink(sourcePath: string, href: string) {
    try {
      const basePath = sourcePath.split("/").map(encodeURIComponent).join("/");
      const target = new URL(href, `http://preview.local/${basePath}`);
      if (target.origin !== "http://preview.local") return;
      const relativePath = decodeURIComponent(target.pathname.slice(1));
      if (project) {
        try {
          const resource = await api.resourceMetadata(project.id, relativePath);
          await openResolvedResource(resource, false, true);
          return;
        } catch {
          // Some workspace documents use project-root-relative links.
        }
      }
      await openPathInPreview(href.split(/[?#]/, 1)[0]);
    } catch {
      onNotice(t("preview.unableLoadFile"));
    }
  }

  function openWebAtUrl(url: string, allowInitialUrl = false) {
    if (!project) return;
    pathOpenRequestVersionRef.current += 1;
    const normalizedUrl = normalizeWebNavigationUrl(url);
    const tabUrl = normalizedUrl || (allowInitialUrl ? url.trim() : "");
    if (!tabUrl && !allowInitialUrl) return;
    let name = t("preview.web");
    try {
      name = new URL(tabUrl).hostname || t("preview.web");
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

  function openNativeWebAtUrl(sourceTabId: string, url: string) {
    const normalizedUrl = normalizeWebNavigationUrl(url);
    if (!normalizedUrl) return;
    const now = Date.now();
    const requestKey = `${sourceTabId}\u0000${normalizedUrl}`;
    const previousRequestAt = recentNativeWebOpenRequestsRef.current.get(requestKey);
    if (previousRequestAt !== undefined && now - previousRequestAt < NATIVE_WEB_OPEN_REQUEST_DEDUP_WINDOW_MS) return;
    recentNativeWebOpenRequestsRef.current.set(requestKey, now);
    window.setTimeout(() => {
      if (recentNativeWebOpenRequestsRef.current.get(requestKey) === now) recentNativeWebOpenRequestsRef.current.delete(requestKey);
    }, NATIVE_WEB_OPEN_REQUEST_DEDUP_WINDOW_MS);
    openWebAtUrl(normalizedUrl);
  }

  async function openWeb() {
    if (!project) return;
    let url = "https://www.deepseek.com/";
    try {
      url = (await api.applicationSettings()).default_web_url;
    } catch (error) {
      // Web users without admin access can still open the fallback homepage.
      if (!(IS_WEB_MODE && error instanceof ApiError && error.status === 403)) {
        onNotice((error as Error).message);
      }
    }
    openWebAtUrl(url, true);
  }

  function openTerminal(commandRequest?: TerminalCommandRequest) {
    if (!IS_DESKTOP_MODE || !project) return;
    const id = `terminal:${crypto.randomUUID()}`;
    updateCurrentWorkspace((current) => {
      let nextTerminalNumber = Math.max(1, current.nextTerminalNumber || 1);
      const numberedTabs = current.tabs.map((tab) => {
        if (tab.kind !== "terminal") return tab;
        const terminalNumber = Number.isInteger(tab.terminalNumber) && (tab.terminalNumber || 0) > 0
          ? tab.terminalNumber!
          : nextTerminalNumber;
        nextTerminalNumber = Math.max(nextTerminalNumber, terminalNumber + 1);
        return tab.terminalNumber === terminalNumber ? tab : { ...tab, terminalNumber };
      });
      const terminalNumber = nextTerminalNumber;
      return {
        ...current,
        tabs: [...numberedTabs, { id, kind: "terminal", terminalNumber, path: project.canonical_path, name: t("preview.terminal"), ...(commandRequest ? { terminalCommandRequest: commandRequest } : {}) }],
        nextTerminalNumber: terminalNumber + 1,
        activeId: id,
        editing: false,
        explorerVisible: false,
      };
    });
  }

  function manageTerminal(action: "open" | "close" | "switch" | "run", terminalIndex?: number, command?: string, requestId?: string) {
    if (action === "open") {
      openTerminal();
      return;
    }
    const terminalTabs = tabs.filter((tab) => tab.kind === "terminal");
    const target = terminalIndex
      ? terminalTabs.find((tab) => tab.terminalNumber === terminalIndex)
      : activeTab?.kind === "terminal" ? activeTab : terminalTabs.at(-1);
    if (action === "run") {
      if (!command || !requestId) return;
      if (terminalIndex !== undefined && !target) {
        onNotice(t("preview.terminalNotFound", { index: terminalIndex }));
        settleTerminalCommand(requestId, false, `Terminal ${terminalIndex} does not exist.`);
        return;
      }
      const commandRequest = { id: requestId, command };
      if (!target) {
        openTerminal(commandRequest);
        return;
      }
      updateCurrentWorkspace((current) => ({
        ...current,
        activeId: target.id,
        editing: false,
        explorerVisible: false,
        tabs: current.tabs.map((tab) => tab.id === target.id ? { ...tab, terminalCommandRequest: commandRequest } : tab),
      }));
      return;
    }
    if (!target) {
      onNotice(action === "close" ? t("preview.noTerminalToClose") : t("preview.terminalNotFound", { index: terminalIndex || "?" }));
      return;
    }
    if (action === "close") {
      closeTab(target.id);
      return;
    }
    updateCurrentWorkspace((current) => ({ ...current, activeId: target.id, editing: false }));
  }

  function settleTerminalCommand(
    requestId: string,
    succeeded: boolean,
    error?: string,
    afterAcknowledgement?: () => void,
    result?: { output: string; exitCode: number | null; truncated: boolean },
  ) {
    const acknowledgement = result
      ? api.acknowledgeTerminalCommand(requestId, succeeded, error, result)
      : api.acknowledgeTerminalCommand(requestId, succeeded, error);
    void acknowledgement
      .catch((acknowledgementError: unknown) => {
        onNotice((acknowledgementError as Error).message);
      })
      .finally(() => afterAcknowledgement?.());
  }

  function clearTerminalCommandRequest(targetWorkspaceKey: string, targetProjectId: string, tabId: string, requestId: string) {
    updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => {
      const tab = current.tabs.find((item) => item.id === tabId);
      if (!tab || tab.terminalCommandRequest?.id !== requestId) return current;
      return {
        ...current,
        tabs: current.tabs.map((item) => {
          if (item.id !== tabId) return item;
          const { terminalCommandRequest: _request, ...retainedTab } = item;
          return retainedTab;
        }),
      };
    });
  }

  function closeTab(id: string) {
    const tab = tabs.find((item) => item.id === id);
    if (!project) return;
    if (tab?.kind === "file" && tabHasUnsavedChanges(tab)) {
      setTabCloseConfirmation({ id, name: tab.name });
      return;
    }
    removeTab(id);
  }

  function tabHasUnsavedChanges(tab: ResourceTab) {
    if (tab.kind !== "file") return false;
    const activeCanvasHasChanges = tab.id === activeId
      && resourceKind(tab.path) === "canvas"
      && Boolean(activeCanvasEditorRef.current?.hasUnsavedChanges());
    return Boolean(contents[tab.path]?.dirty || activeCanvasHasChanges);
  }

  function removeTab(id: string) {
    if (!project) return;
    setTabCloseConfirmation(null);
    const tab = tabs.find((item) => item.id === id);
    const closesLastTab = tabs.length === 1 && tabs[0]?.id === id;
    const nextTabs = tabs.filter((item) => item.id !== id);
    updateCurrentWorkspace((current) => {
      const index = current.tabs.findIndex((item) => item.id === id);
      const next = current.tabs.filter((item) => item.id !== id);
      const { [id]: _draft, ...webDrafts } = current.webDrafts;
      const { [id]: _frameKey, ...webFrameKeys } = current.webFrameKeys;
      const { [id]: _zoom, ...webZooms } = current.webZooms || {};
      const { [id]: _imageFit, ...imageFits } = current.imageFits || {};
      const { [id]: _imageZoom, ...imageZooms } = current.imageZooms || {};
      const nextContents = { ...current.contents };
      if (tab?.kind === "file" && !next.some((item) => item.kind === "file" && item.path === tab.path)) delete nextContents[tab.path];
      return { ...current, contents: nextContents, tabs: next, activeId: current.activeId === id ? next[index]?.id || next[index - 1]?.id || null : current.activeId, editing: current.activeId === id ? false : current.editing, webDrafts, webFrameKeys, webZooms, imageFits, imageZooms };
    });
    if (!nextTabs.some((item) => item.kind === "file")) onFileTabsCleared?.(nextTabs.length > 0);
    if (closesLastTab) onClose?.();
  }

  async function saveAndCloseTab(id: string) {
    const tab = tabs.find((item) => item.id === id);
    const content = tab?.kind === "file" ? contents[tab.path] : undefined;
    const editor = tab?.kind === "file" && tab.id === activeId && resourceKind(tab.path) === "canvas"
      ? activeCanvasEditorRef.current
      : null;
    const dirty = Boolean(tab?.kind === "file" && tabHasUnsavedChanges(tab));
    if (!project || !activeWorkspaceKey || tab?.kind !== "file" || !content || !dirty || savingTabCloseId) return;

    setSavingTabCloseId(id);
    try {
      const contentToSave = editor ? editor.serialize() : content.content;
      const saveResult = await savePreviewContent(activeWorkspaceKey, project.id, tab.path, contentToSave, editor);
      if (saveResult.dirty) {
        onNotice(t("preview.changedWhileSaving"));
        return;
      }
      removeTab(id);
    } catch (error) {
      onNotice((error as Error).message);
    } finally {
      setSavingTabCloseId(null);
    }
  }

  function closeAllTabs() {
    if (!project || !tabs.length) return;
    const hasDirtyFiles = tabs.some(tabHasUnsavedChanges);
    if (hasDirtyFiles && !window.confirm(t("preview.closeAllDirty"))) return;
    updateCurrentWorkspace((current) => ({
      ...current,
      tabs: [],
      activeId: null,
      contents: {},
      editing: false,
      webDrafts: {},
      webFrameKeys: {},
      webZooms: {},
      imageFits: {},
      imageZooms: {},
    }));
    onFileTabsCleared?.(false);
    onClose?.();
  }

  const nativeTabActionHandlersRef = useRef({ openWeb, openTerminal, createCanvasFile, closeAllTabs });
  nativeTabActionHandlersRef.current = { openWeb, openTerminal, createCanvasFile, closeAllTabs };

  useEffect(() => {
    if (!useNativeTabActionsPopup) return;
    let cancelled = false;
    const unlisteners: Array<() => void> = [];
    const selected = listen<{ sessionId: string; action: string }>("preview-tab-actions-selected", (event) => {
      if (nativeTabActionsPopupSessionRef.current !== event.payload.sessionId) return;
      closeTabActions(false);
      switch (event.payload.action) {
        case "open-web": void nativeTabActionHandlersRef.current.openWeb(); break;
        case "open-terminal": nativeTabActionHandlersRef.current.openTerminal(); break;
        case "new-canvas": void nativeTabActionHandlersRef.current.createCanvasFile(); break;
        case "close-all": nativeTabActionHandlersRef.current.closeAllTabs(); break;
      }
    });
    const closed = listen<{ sessionId: string }>("preview-tab-actions-closed", (event) => {
      if (nativeTabActionsPopupSessionRef.current === event.payload.sessionId) closeTabActions(false);
    });
    void Promise.all([selected, closed]).then((listeners) => {
      if (cancelled) listeners.forEach((unlisten) => unlisten());
      else unlisteners.push(...listeners);
    });
    return () => {
      cancelled = true;
      unlisteners.forEach((unlisten) => unlisten());
      const sessionId = nativeTabActionsPopupSessionRef.current;
      if (tabActionsOpenRef.current && sessionId) {
        void enqueueNativeTabActionsPopupCommand("preview_tab_actions_popup_close", { sessionId }).catch(() => undefined);
      }
    };
  }, [useNativeTabActionsPopup]);

  useEffect(() => {
    if (!useNativeTabActionsPopup || !tabActionsOpen) return;
    const dismissOnPointerDown = (event: PointerEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(".resource-tab-actions")) return;
      if (tabActionsOpenRef.current) closeTabActions();
    };
    document.addEventListener("pointerdown", dismissOnPointerDown, true);
    return () => {
      document.removeEventListener("pointerdown", dismissOnPointerDown, true);
    };
  }, [tabActionsOpen, useNativeTabActionsPopup]);

  function updateContent(targetWorkspaceKey: string, targetProjectId: string, path: string, value: string, dirty = true) {
    updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => {
      const existing = current.contents[path];
      if (!existing) return current;
      if (existing.content === value && existing.dirty === dirty) return current;
      return { ...current, contents: { ...current.contents, [path]: { ...existing, content: value, dirty } } };
    });
  }

  async function savePreviewContent(
    targetWorkspaceKey: string,
    targetProjectId: string,
    path: string,
    contentToSave: string,
    editor: CanvasTabHandle | null = null,
  ): Promise<{ dirty: boolean }> {
    const saveKey = `${targetWorkspaceKey}\0${path}`;
    const pendingSave = contentSaveRequestsRef.current.get(saveKey);
    if (pendingSave) await pendingSave;

    const saveRequest = (async () => {
      const currentContent = workspacesRef.current[targetWorkspaceKey]?.contents[path];
      const cachedRevision = currentContent?.revision ?? null;
      const previousSave = contentSaveRevisionsRef.current.get(saveKey);
      const revision = previousSave && cachedRevision === previousSave.previousRevision
        ? previousSave.revision
        : cachedRevision;
      const result = await api.saveResourceContent(targetProjectId, path, contentToSave, revision);
      contentSaveRevisionsRef.current.set(saveKey, { previousRevision: revision, revision: result.revision });
      editor?.markSaved(contentToSave);
      const latestContent = editor
        ? editor.serialize()
        : workspacesRef.current[targetWorkspaceKey]?.contents[path]?.content ?? contentToSave;
      const dirty = latestContent !== contentToSave;
      updateWorkspace(targetWorkspaceKey, targetProjectId, (current) => {
        const cachedContent = current.contents[path];
        if (!cachedContent) return current;
        return {
          ...current,
          contents: {
            ...current.contents,
            [path]: { ...cachedContent, content: latestContent, revision: result.revision, dirty },
          },
        };
      });
      return { dirty };
    })();
    contentSaveRequestsRef.current.set(saveKey, saveRequest);
    try {
      return await saveRequest;
    } finally {
      if (contentSaveRequestsRef.current.get(saveKey) === saveRequest) {
        contentSaveRequestsRef.current.delete(saveKey);
      }
    }
  }

  async function saveActiveContent() {
    if (!project || !activeTab || activeTab.kind !== "file" || activeTab.source === "local" || !tabHasUnsavedChanges(activeTab)) return;
    try {
      const canvasEditor = activeKind === "canvas" ? activeCanvasEditorRef.current : null;
      const contentToSave = canvasEditor?.serialize() ?? activeContent?.content;
      if (contentToSave === undefined) return;
      await savePreviewContent(activeWorkspaceKey!, project.id, activeTab.path, contentToSave, canvasEditor);
    } catch (error) {
      onNotice((error as Error).message);
    }
  }

  useEffect(() => {
    function saveOnShortcut(event: KeyboardEvent) {
      if ((!event.ctrlKey && !event.metaKey) || event.key.toLowerCase() !== "s") return;
      if (!open || (!editing && activeKind !== "canvas") || !activeTab || activeTab.kind !== "file" || !tabHasUnsavedChanges(activeTab)) return;
      event.preventDefault();
      void saveActiveContent();
    }
    document.addEventListener("keydown", saveOnShortcut);
    return () => document.removeEventListener("keydown", saveOnShortcut);
  }, [open, editing, activeKind, activeTab, activeContent]);

  async function copyActivePath() {
    if (!activeTab || activeTab.kind !== "file") return;
    onInsertPath?.(activeTab.path);
    try {
      await navigator.clipboard.writeText(activeTab.path);
    } catch {
      onNotice(t("preview.unableCopyRelative"));
    }
  }

  async function copyLocalPath(path: string) {
    onInsertPath?.(path);
    try {
      await navigator.clipboard.writeText(path);
    } catch {
      onNotice(t("preview.unableCopyPath"));
    }
  }

  async function copyResourcePath(path: string) {
    if (!project) return;
    const separator = project.canonical_path.includes("\\") ? "\\" : "/";
    const absolutePath = `${project.canonical_path.replace(/[\\/]+$/, "")}${separator}${path.replaceAll("/", separator)}`;
    onInsertPath?.(absolutePath);
    try {
      await navigator.clipboard.writeText(absolutePath);
      setResourceMenu(null);
    } catch {
      onNotice(t("preview.unableCopyPath"));
    }
  }

  async function copyResourceRelativePath(path: string) {
    onInsertPath?.(path);
    try {
      await navigator.clipboard.writeText(path);
      setResourceMenu(null);
    } catch {
      onNotice(t("preview.unableCopyRelative"));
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

  async function openLocalPathExternally(path: string) {
    try {
      await api.openLocalPathExternally(path);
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

  function beginResourceRename(item: TreeItem) {
    setResourceMenu(null);
    setRenameTarget(item);
    setRenameValue(item.name);
  }

  function cancelResourceRename() {
    if (renamingResource) return;
    setRenameTarget(null);
    setRenameValue("");
  }

  async function submitResourceRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const item = renameTarget;
    const newName = renameValue.trim();
    if (!project || !item || renamingResource) return;
    if (!newName || newName === item.name) {
      cancelResourceRename();
      return;
    }
    setRenamingResource(true);
    try {
      await renameProjectResource(item, newName);
      setRenameTarget(null);
      setRenameValue("");
    } catch (error) {
      onNotice((error as Error).message);
    } finally {
      setRenamingResource(false);
    }
  }

  function requestResourceDelete(item: TreeItem) {
    setResourceMenu(null);
    setDeleteConfirmation(item);
  }

  async function confirmResourceDelete() {
    const item = deleteConfirmation;
    if (!project || !activeWorkspaceKey || !item || deletingResource) return;
    setDeletingResource(true);
    try {
      await api.deleteResource(project.id, item.path);
      setDeleteConfirmation(null);
      updateCurrentWorkspace((current) => {
        const removedTabIds = new Set(current.tabs.filter((tab) => tab.kind === "file" && tab.source !== "local" && !tab.previewUrl && resourcePathContains(tab.path, item.path)).map((tab) => tab.id));
        const tabs = current.tabs.filter((tab) => !removedTabIds.has(tab.id));
        const contents = Object.fromEntries(Object.entries(current.contents).filter(([path]) => !resourcePathContains(path, item.path)));
        const webFrameKeys = Object.fromEntries(Object.entries(current.webFrameKeys).filter(([id]) => !removedTabIds.has(id)));
        const webZooms = Object.fromEntries(Object.entries(current.webZooms || {}).filter(([id]) => !removedTabIds.has(id)));
        const imageFits = Object.fromEntries(Object.entries(current.imageFits || {}).filter(([id]) => !removedTabIds.has(id)));
        const imageZooms = Object.fromEntries(Object.entries(current.imageZooms || {}).filter(([id]) => !removedTabIds.has(id)));
        const expanded = new Set([...current.expanded].filter((path) => !resourcePathContains(path, item.path)));
        const children = Object.fromEntries(Object.entries(current.children).filter(([path]) => !resourcePathContains(path, item.path)));
        const nextOffsets = Object.fromEntries(Object.entries(current.nextOffsets).filter(([path]) => !resourcePathContains(path, item.path)));
        return { ...current, tabs, activeId: current.activeId && removedTabIds.has(current.activeId) ? tabs[0]?.id || null : current.activeId, editing: current.activeId && removedTabIds.has(current.activeId) ? false : current.editing, contents, webFrameKeys, webZooms, imageFits, imageZooms, children, nextOffsets, expanded };
      });
      void refreshWorkspaceAfterMutation(activeWorkspaceKey, project.id, item.kind === "directory" ? item.path : undefined);
    } catch (error) {
      onNotice((error as Error).message);
    } finally {
      setDeletingResource(false);
    }
  }

  function openWorkspaceUpload(directory: string) {
    setResourceMenu(null);
    setResourceUploadDirectory(directory);
    workspaceUploadInputRef.current?.click();
  }

  function reportWorkspaceImportError(error: unknown) {
    if ((error instanceof ApiError && error.status === 409) || error === "destination_exists") {
      onNotice(t("preview.workspaceFileExists"));
      return;
    }
    const message = error instanceof Error ? error.message : typeof error === "string" ? error : "";
    const failed = t("preview.workspaceUploadFailed");
    onNotice(message ? `${failed}: ${message}` : failed);
  }

  async function uploadWorkspaceFiles(files: FileList | null) {
    const directory = resourceUploadDirectory;
    setResourceUploadDirectory(null);
    if (!project || !activeWorkspaceKey || directory === null || !files?.length) return;
    setUploadingResources(true);
    let uploaded = false;
    try {
      for (const file of Array.from(files)) {
        await api.uploadProjectResource(project.id, directory, file);
        uploaded = true;
      }
    } catch (error) {
      reportWorkspaceImportError(error);
    } finally {
      setUploadingResources(false);
      if (workspaceUploadInputRef.current) workspaceUploadInputRef.current.value = "";
      if (uploaded) await refreshWorkspaceAfterMutation(activeWorkspaceKey, project.id);
    }
  }

  function handleTreePaste(event: React.SyntheticEvent<HTMLElement>) {
    if (!canPasteFiles || event.defaultPrevented || !(event.target instanceof HTMLElement)) return;
    if (resourceMenu && !pasteMenu) return;
    const directory = resourceMenu?.item.path ?? event.target.dataset.pasteDirectory;
    if (directory === undefined) return;
    event.preventDefault();
    void pasteFilesIntoDirectory(directory);
  }

  async function pasteFilesIntoDirectory(directory: string) {
    setResourceMenu(null);
    if (!canPasteFiles || !project || !activeWorkspaceKey || pastingFilesRef.current) return;
    pastingFilesRef.current = true;
    let copyStarted = false;
    try {
      const paths = await invoke<string[]>("read_clipboard_file_paths");
      if (!paths.length) {
        onNotice(t("preview.pasteNoFiles"));
        return;
      }
      const destination = `${project.canonical_path.replace(/[\\/]+$/, "")}/${directory.replaceAll("\\", "/")}`;
      copyStarted = true;
      await invoke<string[]>("copy_clipboard_files_to_directory", { paths, directory: destination });
    } catch (error) {
      reportWorkspaceImportError(error);
    } finally {
      pastingFilesRef.current = false;
      // The native command can fail after copying earlier items in the batch.
      if (copyStarted) await refreshWorkspaceAfterMutation(activeWorkspaceKey, project.id);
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
    if (activeTab.source === "local") await openLocalPathExternally(activeTab.path);
    else if (project) await openResourceExternally(project.id, activeTab.path);
  }

  function updateWebDraft(tabId: string, url: string) {
    if (!project) return;
    updateCurrentWorkspace((current) => ({ ...current, webDrafts: { ...current.webDrafts, [tabId]: url } }));
  }

  function navigateWeb(tabId: string, url: string) {
    const normalizedUrl = normalizeWebNavigationUrl(url);
    if (!normalizedUrl) {
      onNotice(t("preview.completeAddress"));
      return;
    }
    let name = t("preview.web");
    try {
      name = new URL(normalizedUrl).hostname || t("preview.web");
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
    let name = t("preview.web");
    try {
      name = new URL(normalizedUrl).hostname || t("preview.web");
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
      {tab.kind === "terminal"
        ? <Suspense fallback={<div className="preview-terminal-loading" role="status" />}><TerminalTab
          sessionId={tab.id}
          directory={tab.path}
          layoutRevision={layoutRevision}
          commandRequest={tab.terminalCommandRequest}
          onCommandCompleted={(requestId, output, exitCode, truncated) => settleTerminalCommand(
            requestId,
            true,
            undefined,
            () => clearTerminalCommandRequest(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, requestId),
            { output, exitCode, truncated },
          )}
          onCommandFailed={(requestId, error) => settleTerminalCommand(
            requestId,
            false,
            error,
            () => clearTerminalCommandRequest(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, requestId),
          )}
        /></Suspense>
        : tab.kind === "web"
        ? <WebContentView tabId={tab.id} previewKey={`${ownerWorkspaceKey}:${tab.id}`} title={tab.name} url={tab.url || ""} active={active} visible={active && open && !occluded && !renameTarget} layoutEpoch={nativeLayoutEpoch} reloadKey={ownerWorkspace.webFrameKeys[tab.id] || 0} zoom={ownerWorkspace.webZooms?.[tab.id] || 1} sandbox="allow-forms allow-popups allow-scripts" onWebNavigation={(url) => reflectWebNavigation(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, url)} onWebOpenRequest={(url) => openNativeWebAtUrl(`${ownerWorkspaceKey}:${tab.id}`, url)} onWebTitleChange={(title) => reflectWebTitle(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, title)} onNativeError={onNotice} />
        : ownerKind === "canvas"
          ? !ownerContent || ownerContent.loading
            ? <div className="resource-empty" role="status">{t("preview.loadingFile")}</div>
            : ownerContent?.error
              ? <div className="resource-empty" role="alert"><strong>{t("preview.unableLoadFile")}</strong><span>{ownerContent.error}</span></div>
              : <Suspense fallback={<div className="preview-terminal-loading" role="status" />}><CanvasTab ref={active ? setActiveCanvasEditor : undefined} content={ownerContent.content} readOnly={tab.source === "local"} onChange={(value, dirty) => updateContent(ownerWorkspaceKey, ownerWorkspace.projectId, tab.path, value, dirty)} /></Suspense>
        : ownerKind === "html"
          ? <>
            <WebContentView tabId={tab.id} previewKey={`${ownerWorkspaceKey}:${tab.id}`} title={tab.name} url={tab.source === "local" ? api.localPreviewUrl(tab.path) : api.resourcePreviewUrl(ownerWorkspace.projectId, tab.path)} active={active && !((IS_DESKTOP_MODE || IS_WEB_MODE) && ownerWorkspace.editing)} visible={active && !((IS_DESKTOP_MODE || IS_WEB_MODE) && ownerWorkspace.editing) && open && !occluded && !renameTarget} layoutEpoch={nativeLayoutEpoch} reloadKey={ownerWorkspace.webFrameKeys[tab.id] || 0} zoom={ownerWorkspace.webZooms[tab.id] || 1} sandbox="allow-forms allow-popups allow-scripts" onWebNavigation={(url) => reflectWebNavigation(ownerWorkspaceKey, ownerWorkspace.projectId, tab.id, url)} onWebOpenRequest={(url) => openNativeWebAtUrl(`${ownerWorkspaceKey}:${tab.id}`, url)} onNativeError={onNotice} />
            {(IS_DESKTOP_MODE || IS_WEB_MODE) && active && ownerWorkspace.editing && tab.source !== "local" && <ResourceContentView projectId={ownerWorkspace.projectId} tab={tab} content={ownerContent?.content || ""} loading={Boolean(ownerContent?.loading)} error={ownerContent?.error || null} encoding={ownerContent?.encoding} editing onContentChange={(value) => updateContent(ownerWorkspaceKey, ownerWorkspace.projectId, tab.path, value)} showExternalAction={!IS_WEB_MODE} onOpenExternal={() => void openResourceExternally(ownerWorkspace.projectId, tab.path)} onWebOpenRequest={openWebAtUrl} onMarkdownLink={(href) => openMarkdownLink(tab.path, href)} />}
          </>
          : <ResourceContentView projectId={ownerWorkspace.projectId} projectRoot={ownerWorkspace.projectId === project?.id ? project.canonical_path : undefined} active={active && open} tab={tab} blobUrl={tab.source === "local" ? api.localPreviewBlobUrl(tab.path) : undefined} content={ownerContent?.content || ""} loading={Boolean(ownerContent?.loading)} error={ownerContent?.error || null} encoding={ownerContent?.encoding} editing={(IS_DESKTOP_MODE || IS_WEB_MODE) && active && ownerWorkspace.editing && tab.source !== "local"} imageFit={ownerWorkspace.imageFits?.[tab.id] ?? true} imageZoom={ownerWorkspace.imageZooms[tab.id] || 1} onContentChange={(value) => updateContent(ownerWorkspaceKey, ownerWorkspace.projectId, tab.path, value)} onImageZoom={(zoom) => updateWorkspace(ownerWorkspaceKey, ownerWorkspace.projectId, (current) => ({ ...current, imageFits: { ...(current.imageFits || {}), [tab.id]: false }, imageZooms: { ...(current.imageZooms || {}), [tab.id]: Math.round(Math.min(IMAGE_ZOOM_MAX, Math.max(IMAGE_ZOOM_MIN, zoom)) * 100) / 100 } }))} showExternalAction={!IS_WEB_MODE} onOpenExternal={() => void (tab.source === "local" ? openLocalPathExternally(tab.path) : openResourceExternally(ownerWorkspace.projectId, tab.path))} onWebOpenRequest={openWebAtUrl} onMarkdownLink={(href) => openMarkdownLink(tab.path, href)} />}
    </div>;
  }));

  const activeFileActions = activeTab?.kind === "file" ? <>
    {activeTab.source !== "local" && activeTab.source !== "attachment" && !activeTab.previewUrl && <>
    {activeKind !== "canvas" && <button type="button" onClick={() => updateCurrentWorkspace((current) => ({ ...current, editing: !current.editing }))} disabled={(!IS_DESKTOP_MODE && !IS_WEB_MODE) || !activeKind || !isEditableResource(activeKind) || !isEditableTextEncoding(activeContent?.encoding)} title={editing ? t("preview.viewRendered") : t("preview.editSource")} aria-label={editing ? t("preview.viewRendered") : t("preview.editSource")}>{editing ? <Eye size={15} /> : <Pencil size={15} />}</button>}
    {(activeContent?.dirty || activeKind === "canvas") && <button type="button" onClick={() => void saveActiveContent()} disabled={!activeTab || !tabHasUnsavedChanges(activeTab)} title={t("preview.saveFile")} aria-label={t("preview.saveFile")}><Save size={15} /></button>}
    {activeKind === "canvas" && <button type="button" onClick={() => void exportCanvasSvg(activeTab)} disabled={!activeCanvasEditor || exportingCanvas} title={t("preview.exportSvg")} aria-label={t("preview.exportSvg")}><FileDown size={15} aria-hidden="true" /></button>}
    <button type="button" onClick={() => void copyActivePath()} title={t("preview.copyRelative")} aria-label={t("preview.copyRelative")}><Copy size={15} /></button>
    </>}
    {activeTab.source === "local" && <button type="button" onClick={() => void copyLocalPath(activeTab.path)} title={t("preview.copyPath")} aria-label={t("preview.copyPath")}><Copy size={15} /></button>}
  </> : null;

  const activePageActions = activePage && activeTab ? <>
    <button type="button" onClick={() => setWebZoom(activeTab.id, activePageZoom - 0.1)} disabled={activePageZoom <= 0.5} title={t("preview.zoomOut", { percent: Math.round(activePageZoom * 100) })} aria-label={t("preview.zoomOutShort")}><ZoomOut size={15} /></button>
    <button type="button" onClick={() => setWebZoom(activeTab.id, 1)} disabled={activePageZoom === 1} title={t("preview.resetZoom")} aria-label={t("preview.resetZoomShort")}><RotateCcw size={15} /></button>
    <button type="button" onClick={() => setWebZoom(activeTab.id, activePageZoom + 0.1)} disabled={activePageZoom >= 2} title={t("preview.zoomIn", { percent: Math.round(activePageZoom * 100) })} aria-label={t("preview.zoomInShort")}><ZoomIn size={15} /></button>
    {activeTab.kind === "file" && <button type="button" onClick={() => refreshWeb(activeTab.id)} title={t("preview.reloadPreview")} aria-label={t("preview.reloadPreview")}><RefreshCw size={15} /></button>}
  </> : null;

  const activeImageActions = activeImage && activeTab ? <>
    <button type="button" onClick={() => setImageZoom(activeTab.id, activeImageFit ? 1 - IMAGE_ZOOM_STEP : activeImageZoom - IMAGE_ZOOM_STEP)} disabled={!activeImageFit && activeImageZoom <= IMAGE_ZOOM_MIN} title={t("preview.zoomOut", { percent: activeImageFit ? 100 : Math.round(activeImageZoom * 100) })} aria-label={t("preview.zoomOutShort")}><ZoomOut size={15} /></button>
    <button type="button" onClick={() => setImageZoom(activeTab.id, activeImageFit ? 1 + IMAGE_ZOOM_STEP : activeImageZoom + IMAGE_ZOOM_STEP)} disabled={!activeImageFit && activeImageZoom >= IMAGE_ZOOM_MAX} title={t("preview.zoomIn", { percent: activeImageFit ? 100 : Math.round(activeImageZoom * 100) })} aria-label={t("preview.zoomInShort")}><ZoomIn size={15} /></button>
    <button type="button" onClick={() => fitImageToView(activeTab.id)} disabled={activeImageFit} title={t("preview.fitImage")} aria-label={t("preview.fitImage")}><RotateCcw size={15} /></button>
  </> : null;

  return <aside className={`preview-rail${open ? " open" : ""}${explorerVisible ? "" : " explorer-hidden"}`} aria-label={t("preview.resourceWorkspace")} onPointerDownCapture={(event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (resourceMenu && !target?.closest(".resource-context-menu")) setResourceMenu(null);
  }}>
    <div className={`resource-tabs-row${tabActionsOpen ? " tab-actions-open" : ""}`}>
      <div className="resource-tab-actions">
        <button ref={tabActionsButtonRef} type="button" className="resource-tab-add" onClick={() => tabActionsOpen ? closeTabActions() : openTabActions()} title={t("preview.tabActions")} aria-label={t("preview.tabActions")} aria-haspopup="menu" aria-expanded={tabActionsOpen} aria-controls={useNativeTabActionsPopup ? undefined : "resource-tab-actions-menu"}><ListPlus size={17} aria-hidden="true" /></button>
        {tabActionsOpen && !useNativeTabActionsPopup && <div id="resource-tab-actions-menu" className="resource-tab-actions-menu" role="menu" aria-label={t("preview.tabActions")}>
          <button type="button" role="menuitem" onClick={() => { closeTabActions(); void openWeb(); }}><Globe size={15} aria-hidden="true" />{t("preview.openWebPage")}</button>
          {IS_DESKTOP_MODE && <button type="button" role="menuitem" onClick={() => { closeTabActions(); openTerminal(); }} disabled={!project}><TerminalSquare size={15} aria-hidden="true" />{t("preview.openTerminal")}</button>}
          <button type="button" role="menuitem" onClick={() => { closeTabActions(); void createCanvasFile(); }} disabled={!project}><PenTool size={15} aria-hidden="true" />{t("preview.newCanvas")}</button>
          <div className="resource-tab-actions-separator" />
          <button type="button" role="menuitem" className="danger" onClick={() => { closeTabActions(); closeAllTabs(); }} disabled={!tabs.length}><ListX size={15} aria-hidden="true" />{t("preview.closeAllTabs")}</button>
        </div>}
      </div>
      <div className="resource-tabs" role="tablist" aria-label={t("preview.openResources")}>
        {tabs.map((tab) => {
          const name = terminalTabName(tab);
          return <div className={`resource-tab${tab.id === activeId ? " active" : ""}`} key={tab.id}>
            <button type="button" role="tab" aria-selected={tab.id === activeId} onClick={() => updateCurrentWorkspace((current) => ({ ...current, activeId: tab.id, editing: tab.id === current.activeId ? current.editing : false }))} title={name}>
              {resourceTabIcon(tab)}<span>{name}</span>
            </button>
            <button type="button" className="resource-tab-close" onClick={() => closeTab(tab.id)} title={t("preview.close", { name })} aria-label={t("preview.close", { name })}><X size={13} /></button>
          </div>;
        })}
      </div>
    </div>
    <div className="resource-context-bar">
      {activeTab?.kind === "web" ? <form className="resource-web-toolbar" onSubmit={(event) => { event.preventDefault(); navigateWeb(activeTab.id, (workspace.webDrafts[activeTab.id] ?? activeTab.url ?? "").trim()); }}><button className="resource-web-control" type="button" onClick={() => refreshWeb(activeTab.id)} disabled={!activeTab.url} title={t("preview.refreshPage")} aria-label={t("preview.refreshPage")}><RefreshCw size={15} /></button><input aria-label={t("preview.webAddress")} value={workspace.webDrafts[activeTab.id] ?? activeTab.url ?? ""} onChange={(event) => updateWebDraft(activeTab.id, event.target.value)} placeholder="https://example.com" /><button className="resource-web-control" type="submit" title={t("preview.goToAddress")} aria-label={t("preview.goToAddress")}><ArrowRight size={15} /></button></form> : activeTab?.kind === "terminal" ? <div className="resource-breadcrumb" title={activeTab.path}>{activeTab.path}</div> : activeTab?.kind === "file" ? <div className="resource-breadcrumb">{[...(activeTab.previewUrl ? [t("preview.chatAttachment"), activeTab.name] : activeTab.source === "local" ? [activeTab.path] : [project?.display_name, ...breadcrumb])].filter(Boolean).map((part, index) => <span key={`${part}-${index}`}>{index ? <b>/</b> : null}{part}</span>)}</div> : !explorerVisible ? <div className="resource-breadcrumb">{t("preview.files")}</div> : null}
      <div className="resource-actions">
        {activeFileActions}
        {activeTab?.kind === "file" && activeKind !== "canvas" && project && <SavePreviewFileButton tab={activeTab} projectId={project.id} />}
        {activePageActions}
        {activeImageActions}
        {activeTab && activeTab.kind !== "terminal" && activeKind !== "canvas" && !activeTab.previewUrl && (!IS_WEB_MODE || activeTab.kind === "web") && <button type="button" onClick={() => void openActiveExternally()} title={t("preview.openExternally")} aria-label={t("preview.openExternally")}><ExternalLink size={15} /></button>}
        {activeTab?.kind === "file" && activeTab.source !== "local" && !activeTab.previewUrl && !IS_WEB_MODE && <button type="button" onClick={() => project && void openResourceExternally(project.id, activeTab.path, true)} title={t("preview.revealExplorer")} aria-label={t("preview.revealExplorer")}><FolderOpen size={16} /></button>}
        {(activeTab || !explorerVisible) && <button type="button" onClick={toggleExplorerVisibility} title={explorerVisible ? t("preview.hideExplorer") : t("preview.showExplorer")} aria-label={explorerVisible ? t("preview.hideExplorer") : t("preview.showExplorer")}>{explorerVisible ? <ChevronsRight size={16} /> : <ChevronsLeft size={16} />}</button>}
      </div>
    </div>
    <div className={`resource-body${activeTab ? "" : " resource-body-explorer-only"}`} ref={resourceBodyRef}>
      <main className={`resource-canvas${activeTab ? "" : " resource-canvas-hidden"}`} aria-hidden={!activeTab}>
        {persistentTabContents}
        {resourceMenu && <div className="resource-context-menu-canvas-dismiss" aria-hidden="true" onPointerDown={() => setResourceMenu(null)} onContextMenu={(event) => { event.preventDefault(); setResourceMenu(null); }} />}
      </main>
      {explorerVisible && <>
        {activeTab && <div
          className="resource-explorer-resizer"
          role="separator"
          aria-orientation="vertical"
          aria-label={t("preview.resizeExplorer")}
          aria-controls="resource-file-explorer"
          aria-valuemin={EXPLORER_DEFAULT_WIDTH}
          aria-valuenow={explorerWidth}
          aria-valuetext={`${explorerWidth}px`}
          tabIndex={0}
          onPointerDown={(event) => {
            if (event.button !== 0) return;
            explorerResizePointerRef.current = event.pointerId;
            event.currentTarget.setPointerCapture?.(event.pointerId);
            event.preventDefault();
          }}
          onPointerMove={(event) => {
            if (explorerResizePointerRef.current !== event.pointerId) return;
            resizeExplorerAt(event.clientX);
          }}
          onPointerUp={(event) => {
            if (explorerResizePointerRef.current !== event.pointerId) return;
            explorerResizePointerRef.current = null;
            event.currentTarget.releasePointerCapture?.(event.pointerId);
          }}
          onPointerCancel={() => { explorerResizePointerRef.current = null; }}
          onLostPointerCapture={() => { explorerResizePointerRef.current = null; }}
          onKeyDown={(event) => {
            const step = event.shiftKey ? EXPLORER_RESIZE_LARGE_STEP : EXPLORER_RESIZE_STEP;
            if (event.key === "ArrowLeft") {
              event.preventDefault();
              setExplorerWidth(explorerWidth + step);
            } else if (event.key === "ArrowRight") {
              event.preventDefault();
              setExplorerWidth(explorerWidth - step);
            }
          }}
        />}
        <section id="resource-file-explorer" className="resource-explorer" style={{ "--resource-explorer-width": `${explorerWidth}px` } as CSSProperties}>
          <header><strong>{IS_DESKTOP_MODE && <button type="button" onClick={() => void openProjectFolder()} disabled={!project} title={t("preview.openProjectFolder")} aria-label={t("preview.openProjectFolder")}><FolderOpen size={15} /></button>} {t("preview.files")}</strong><span className="resource-explorer-actions">{!activeTab && <button type="button" onClick={toggleExplorerVisibility} title={explorerVisible ? t("preview.hideExplorer") : t("preview.showExplorer")} aria-label={explorerVisible ? t("preview.hideExplorer") : t("preview.showExplorer")}>{explorerVisible ? <ChevronsRight size={16} /> : <ChevronsLeft size={16} />}</button>}<button type="button" onClick={() => updateCurrentWorkspace((current) => ({ ...current, showHiddenFiles: !current.showHiddenFiles }))} title={workspace.showHiddenFiles ? t("preview.hideHidden") : t("preview.showHidden")} aria-label={workspace.showHiddenFiles ? t("preview.hideHidden") : t("preview.showHidden")}>{workspace.showHiddenFiles ? <Eye size={15} /> : <EyeOff size={15} />}</button><button type="button" onClick={() => void refreshRoot()} title={t("preview.refreshFiles")} aria-label={t("preview.refreshFiles")}><RefreshCw size={15} /></button></span></header>
          <nav ref={resourceExplorerNavRef}
            tabIndex={canPasteFiles ? 0 : undefined}
            data-paste-directory={canPasteFiles ? "" : undefined}
            onClickCapture={(event) => {
              // WebKit doesn't always focus a button on mouse click.
              if (!canPasteFiles || !(event.target instanceof Element)) return;
              const target = event.target === event.currentTarget ? event.currentTarget : event.target.closest("button");
              target?.focus({ preventScroll: true });
            }}
            onPaste={handleTreePaste}
            onKeyDown={(event) => {
              if (!canPasteFiles || event.altKey || event.shiftKey || event.key.toLowerCase() !== "v") return;
              if (macDesktop ? !event.metaKey || event.ctrlKey : !event.ctrlKey || event.metaKey) return;
              if (event.repeat) event.preventDefault();
              else handleTreePaste(event);
            }}
            onContextMenu={(event) => {
              if (!project || event.target !== event.currentTarget) return;
              event.preventDefault();
              setResourceMenu({ item: { name: project.display_name, path: "", kind: "directory" }, position: { x: event.clientX, y: event.clientY }, root: true });
          }}>{project ? <ResourceTree items={tree} expanded={expanded} children={children} nextOffsets={workspace.nextOffsets} selectedPath={activeTab?.kind === "file" && activeTab.source !== "local" && !activeTab.previewUrl ? activeTab.path : null} highlightedPath={highlightedResourcePath} showHiddenFiles={workspace.showHiddenFiles} onToggleDirectory={(item) => void toggleDirectory(item)} onOpenFile={openFile} onContextMenu={(item, position) => setResourceMenu({ item, position })} onLoadMore={(path) => void loadMoreResources(path)} /> : <div className="resource-explorer-empty">{t("preview.selectProject")}</div>}</nav>
        </section>
      </>}
    </div>
    {resourceMenu && <ResourceContextMenu item={resourceMenu.item} position={resourceMenu.position} root={resourceMenu.root} onClose={() => setResourceMenu(null)} onRename={() => beginResourceRename(resourceMenu.item)} onCopyPath={() => void copyResourcePath(resourceMenu.item.path)} onCopyRelativePath={() => void copyResourceRelativePath(resourceMenu.item.path)} onPasteFiles={pasteMenu ? () => void pasteFilesIntoDirectory(resourceMenu.item.path) : undefined} pasteFilesDisabled={!resourceMenu.pasteFilesAvailable} onUploadFiles={project && resourceMenu.item.kind === "directory" && IS_WEB_MODE ? () => openWorkspaceUpload(resourceMenu.item.path) : undefined} onRecognizeImage={() => { const path = resourceMenu.item.path; setResourceMenu(null); if (onRecognizeImage) void onRecognizeImage(path); else onNotice(t("preview.recognizeChat")); }} imageRecognitionDisabled={!canRecognizeImages} onDelete={() => requestResourceDelete(resourceMenu.item)} showExternalAction={!IS_WEB_MODE && !resourceMenu.root} onOpenExternally={() => { setResourceMenu(null); if (project) void openResourceExternally(project.id, resourceMenu.item.path, resourceMenu.item.kind === "directory"); }} />}
    <input ref={workspaceUploadInputRef} type="file" multiple hidden disabled={uploadingResources} onChange={(event) => void uploadWorkspaceFiles(event.currentTarget.files)} />
    {deleteConfirmation && <div className="resource-rename-backdrop" role="presentation" onPointerDown={(event) => { if (event.target === event.currentTarget && !deletingResource) setDeleteConfirmation(null); }}>
      <section className="resource-rename-dialog resource-close-confirmation" role="dialog" aria-modal="true" aria-labelledby="resource-delete-title">
        <h2 id="resource-delete-title">{t("preview.deleteResourceTitle")}</h2>
        <p>{t("preview.deletePrompt", { kind: deleteConfirmation.kind === "directory" ? t("preview.folder") : t("preview.file"), name: deleteConfirmation.name })}</p>
        <div className="resource-rename-actions">
          <button type="button" onClick={() => setDeleteConfirmation(null)} disabled={deletingResource}>{t("common.cancel")}</button>
          <button type="button" className="danger" onClick={() => void confirmResourceDelete()} disabled={deletingResource}>{deletingResource ? t("preview.deletingResource") : t("preview.delete")}</button>
        </div>
      </section>
    </div>}
    {tabCloseConfirmation && <div className="resource-rename-backdrop" role="presentation">
      <section className="resource-rename-dialog resource-close-confirmation" role="dialog" aria-modal="true" aria-labelledby="resource-close-title">
        <h2 id="resource-close-title">{t("preview.unsavedChangesTitle")}</h2>
        <p>{t("preview.discardChanges", { name: tabCloseConfirmation.name })}</p>
        <div className="resource-rename-actions">
          <button type="button" onClick={() => removeTab(tabCloseConfirmation.id)} disabled={Boolean(savingTabCloseId)}>{t("preview.closeWithoutSaving")}</button>
          <button type="button" className="primary" onClick={() => void saveAndCloseTab(tabCloseConfirmation.id)} disabled={Boolean(savingTabCloseId)}>
            {savingTabCloseId ? t("preview.savingAndClosing") : t("preview.saveAndClose")}
          </button>
        </div>
      </section>
    </div>}
    {renameTarget && <div className="resource-rename-backdrop" role="presentation" onPointerDown={(event) => { if (event.target === event.currentTarget) cancelResourceRename(); }}>
      <form className="resource-rename-dialog" role="dialog" aria-modal="true" aria-labelledby="resource-rename-title" onSubmit={(event) => void submitResourceRename(event)} onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); cancelResourceRename(); } }}>
        <h2 id="resource-rename-title">{t("preview.renameResource", { name: renameTarget.name })}</h2>
        <label htmlFor="resource-rename-name">{t("preview.resourceName")}</label>
        <input id="resource-rename-name" value={renameValue} onChange={(event) => setRenameValue(event.target.value)} onFocus={(event) => event.currentTarget.select()} autoFocus disabled={renamingResource} />
        <div className="resource-rename-actions">
          <button type="button" onClick={cancelResourceRename} disabled={renamingResource}>{t("common.cancel")}</button>
          <button type="submit" className="primary" disabled={renamingResource || !renameValue.trim()}>{renamingResource ? t("preview.renamingResource") : t("common.save")}</button>
        </div>
      </form>
    </div>}
    {pathCandidates && createPortal(<section ref={pathCandidatesDialogRef} className="resource-rename-dialog resource-path-candidates" style={{ left: pathCandidatePosition?.left ?? 12, top: pathCandidatePosition?.top ?? 12 }} role="dialog" aria-modal="false" aria-labelledby="resource-path-candidates-title" onKeyDown={(event) => { if (event.key === "Escape") setPathCandidates(null); }}>
        <h2 id="resource-path-candidates-title">{t("preview.pathCandidatesTitle")}</h2>
        <p>{pathCandidates.incomplete ? t("preview.pathSearchPartial", { path: pathCandidates.requestedPath }) : t("preview.pathCandidatesDescription", { path: pathCandidates.requestedPath })}</p>
        <nav aria-label={t("preview.pathCandidatesTitle")}>
          {pathCandidates.items.map((item, index) => <button type="button" className="resource-path-candidate" key={item.path} autoFocus={index === 0} onClick={() => {
            setPathCandidates(null);
            void openResolvedResource(item, false, true);
          }} title={item.path}>{item.path}</button>)}
        </nav>
        <div className="resource-rename-actions"><button type="button" onClick={() => setPathCandidates(null)}>{t("common.cancel")}</button></div>
    </section>, pathCandidates.anchor?.closest(".shell") || document.querySelector(".shell") || document.body)}
  </aside>;
}
