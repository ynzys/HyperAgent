import { Fragment, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { Monitor, Moon, PanelLeftOpen, PanelRightClose, PanelRightOpen, Scan, SquareMinus, Sun } from "lucide-react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { api, type ApprovalDecision, type Conversation, type Detail, type Message, type MessageAttachment, type ModelCapability, type Profile, type Project, type ProjectListState, type Run } from "./api";
import { ArchiveProjectDialog, DeleteConversationDialog, DeleteProjectDialog, RemoveProjectDialog } from "./DeleteDialog";
import type { PendingDeletion } from "./DeleteDialog";
import { Settings } from "./Settings";
import { useStartupUpdateCheck } from "./useStartupUpdateCheck";
import { MessageView } from "./MessageView";
import { Composer, type ComposerSessionState } from "./Composer";
import { ApprovalCard } from "./ApprovalCard";
import { RunTimeline } from "./RunTimeline";
import { modelCapabilityVersionKey } from "./model-capability-key";
import { PreviewRail, type MessageImagePreview } from "./preview/PreviewRail";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import { WorkspaceProjectList } from "./WorkspaceProjectList";
import { shouldSuppressWorkspaceContextMenu } from "./workspace-context-menu";
import { appReducer, createInitialState, previewWorkspaceKey, THEME_STORAGE_KEY, ACCENT_STORAGE_KEY } from "./app-state";
import { useWorkspaceNavigation } from "./useWorkspaceNavigation";
import { LatestOrderWriteQueue } from "./order-write-queue";
import { activeRun, activeRunId, runAnchorMessageId, useRunLifecycle, type PendingConversationResult } from "./useRunLifecycle";
import { useManualCompaction } from "./useManualCompaction";
import { type MessageKey, useI18n } from "./i18n";

const LAYOUT_STORAGE_KEY = "hyperagent-shell-layout-v1";
const DEFAULT_SIDEBAR_WIDTH = 280;
const DEFAULT_PREVIEW_WIDTH = 420;
const PANE_RESIZER_WIDTH = 8;
const DESKTOP_LAYOUT_FALLBACK_WIDTH = 1440;
const RUN_TIMELINE_TERMINAL_VISIBLE_STATUSES = new Set(["failed", "cancelled", "interrupted"]);
const EMPTY_COMPOSER_SESSION_STATE: ComposerSessionState = { draft: "", selectedMcpRefs: [] };

function shouldShowRunTimeline(run: Run) {
  if (RUN_TIMELINE_TERMINAL_VISIBLE_STATUSES.has(run.status)) return true;
  if (run.error_code || run.error_message) return true;
  if (typeof run.side_effect_event_count !== "number") return true;
  return run.side_effect_event_count > 0;
}

function runActivityDetail(status: string | null | undefined, translate: (key: MessageKey) => string) {
  if (status === "queued") return translate("chat.queuedRuntime");
  if (status === "resolving") return translate("chat.startingRuntime");
  if (status === "running") return translate("chat.modelResponding");
  if (status === "waiting_approval") return translate("chat.waitingApproval");
  if (status === "resuming") return translate("chat.resumingApproval");
  return translate("chat.runInProgress");
}

export function mergePendingConversationResults(detail: Detail, results: PendingConversationResult[]): Detail {
  if (results.length === 0) return detail;
  const messageIds = new Set(detail.messages.map((message) => message.id));
  const runIds = new Set(detail.runs.map((run) => run.id));
  const missingMessages = results
    .filter((item) => !messageIds.has(item.message.id))
    .sort((left, right) => left.run.sequence - right.run.sequence)
    .map((item) => item.message);
  const missingRuns = results
    .filter((item) => !runIds.has(item.run.id))
    .map((item) => item.run);
  if (missingMessages.length === 0 && missingRuns.length === 0) return detail;
  return {
    ...detail,
    messages: [...detail.messages, ...missingMessages],
    runs: [...detail.runs, ...missingRuns].sort((left, right) => right.sequence - left.sequence),
  };
}

function RunActivityIndicator({ status }: { status?: string | null }) {
  const { t } = useI18n();
  return <div className="run-activity-indicator" role="status" aria-live="polite">
    <span className="pulse" aria-hidden="true" />
    <strong>{t("chat.runActive")}</strong>
    <span>{runActivityDetail(status, t)}</span>
  </div>;
}

type ShellLayoutPrefs = {
  sidebarWidth: number;
  previewWidth: number;
  sidebarCollapsed: boolean;
};

type PaneResizeTarget = "sidebar" | "preview";

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), Math.max(min, max));
}

function layoutMinimums(viewportWidth: number) {
  return {
    sidebar: Math.max(220, Math.round(viewportWidth * 0.2)),
    workbench: Math.max(320, Math.round(viewportWidth * 0.2)),
    preview: Math.max(320, Math.round(viewportWidth * 0.2)),
  };
}

function readLayoutPrefs(): ShellLayoutPrefs {
  if (typeof window === "undefined") return { sidebarWidth: DEFAULT_SIDEBAR_WIDTH, previewWidth: DEFAULT_PREVIEW_WIDTH, sidebarCollapsed: false };
  try {
    const saved = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!saved) return { sidebarWidth: DEFAULT_SIDEBAR_WIDTH, previewWidth: DEFAULT_PREVIEW_WIDTH, sidebarCollapsed: false };
    const parsed = JSON.parse(saved) as Partial<ShellLayoutPrefs>;
    return {
      sidebarWidth: Number.isFinite(parsed.sidebarWidth) ? Number(parsed.sidebarWidth) : DEFAULT_SIDEBAR_WIDTH,
      previewWidth: Number.isFinite(parsed.previewWidth) ? Number(parsed.previewWidth) : DEFAULT_PREVIEW_WIDTH,
      sidebarCollapsed: Boolean(parsed.sidebarCollapsed),
    };
  } catch {
    return { sidebarWidth: DEFAULT_SIDEBAR_WIDTH, previewWidth: DEFAULT_PREVIEW_WIDTH, sidebarCollapsed: false };
  }
}

function clampLayoutPrefs(prefs: ShellLayoutPrefs, viewportWidth: number, previewOpen: boolean): ShellLayoutPrefs {
  const minimums = layoutMinimums(viewportWidth);
  const sidebarMax = viewportWidth - minimums.workbench - (previewOpen ? minimums.preview : 0);
  const sidebarWidth = prefs.sidebarCollapsed ? prefs.sidebarWidth : clamp(prefs.sidebarWidth, minimums.sidebar, sidebarMax);
  const previewMax = viewportWidth - (prefs.sidebarCollapsed ? 0 : sidebarWidth) - minimums.workbench;
  const previewWidth = previewOpen ? clamp(prefs.previewWidth, minimums.preview, previewMax) : Math.max(prefs.previewWidth, minimums.preview);
  return { ...prefs, sidebarWidth, previewWidth };
}

export function App() {
  const { t } = useI18n();
  const [state, dispatch] = useReducer(appReducer, null, createInitialState);
  const [systemTheme, setSystemTheme] = useState<"dark" | "light">(() => typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const [viewportWidth, setViewportWidth] = useState(() => typeof window === "undefined" ? DESKTOP_LAYOUT_FALLBACK_WIDTH : window.innerWidth);
  const [layoutPrefs, setLayoutPrefs] = useState<ShellLayoutPrefs>(readLayoutPrefs);
  const [previewMaximized, setPreviewMaximized] = useState(false);
  const [decidingApprovalId, setDecidingApprovalId] = useState<string | null>(null);
  const [pendingProjectDeletion, setPendingProjectDeletion] = useState<Project | null>(null);
  const [pendingProjectArchive, setPendingProjectArchive] = useState<Project | null>(null);
  const [pendingProjectRemoval, setPendingProjectRemoval] = useState<Project | null>(null);
  const [composerSessionStates, setComposerSessionStates] = useState<Record<string, ComposerSessionState>>({});
  const [messageImagePreview, setMessageImagePreview] = useState<(MessageImagePreview & { conversationId: string }) | null>(null);
  const [runtimeReady, setRuntimeReady] = useState(false);

  const transcriptRef = useRef<HTMLDivElement>(null);
  const conversationDragOverlayRootRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const visiblePendingApprovalKeysRef = useRef(new Set<string>());
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectionRequestIdRef = useRef(0);
  const pendingConversationResultsRef = useRef<Map<string, PendingConversationResult[]>>(new Map());
  const conversationStateRef = useRef<"active" | "archived">("active");
  const watchedRunIdsRef = useRef(new Set<string>());
  const [activeProjectDragId, setActiveProjectDragId] = useReducer((_: string | null, value: string | null) => value, null);
  const [activeConversationDrag, setActiveConversationDrag] = useReducer((_: { projectId: string; conversationId: string } | null, value: { projectId: string; conversationId: string } | null) => value, null);
  const projectListStateRef = useRef(state.projectListState);
  const projectListRequestIdRef = useRef(0);
  const catalogRequestVersionRef = useRef(0);
  const projectOrderQueuesRef = useRef(new Map<ProjectListState, LatestOrderWriteQueue<Project[]>>());
  const conversationOrderQueuesRef = useRef(new Map<string, LatestOrderWriteQueue<Conversation[]>>());
  const resolvedTheme = state.theme === "system" ? systemTheme : state.theme;
  const activePreviewWorkspaceKey = previewWorkspaceKey(state.project?.id, state.selectedConversationId);
  const previewOpen = Boolean(activePreviewWorkspaceKey && state.previewOpenByWorkspace[activePreviewWorkspaceKey]);
  const previewOccluded = Boolean(state.showSettings || state.notice || state.pendingDeletion || pendingProjectDeletion || pendingProjectArchive || pendingProjectRemoval || activeProjectDragId || activeConversationDrag);
  const startupUpdate = useStartupUpdateCheck();

  const workspace = useWorkspaceNavigation({
    state,
    dispatch,
    conversationStateRef,
    projectListStateRef,
    projectListRequestIdRef,
    projectOrderQueuesRef,
    conversationOrderQueuesRef,
    selectedConversationIdRef,
    selectionRequestIdRef,
    setActiveProjectDragId,
    setActiveConversationDrag,
  });

  function toggleTheme() {
    dispatch({ type: "SET_THEME", value: resolvedTheme === "dark" ? "light" : "dark" });
  }

  const approvableRunIds = useMemo(() => new Set(
    state.conversation?.runs
      .filter((run) => run.status === "waiting_approval")
      .map((run) => run.id) || [],
  ), [state.conversation?.runs]);
  const visiblePendingApprovals = useMemo(() => state.conversation?.approvals.filter(
    (approval) => approval.status === "pending" && approvableRunIds.has(approval.run_id),
  ) || [], [approvableRunIds, state.conversation?.approvals]);
  const visiblePendingApprovalCount = visiblePendingApprovals.length;
  const visiblePendingApprovalKey = visiblePendingApprovals.map((approval) => approval.id).sort().join("\u0000");

  const transcriptTail = state.conversation?.messages.at(-1);
  const isArchivedConversation = state.conversation?.conversation.lifecycle_state === "archived";
  const selectedConversationActiveRunId = state.conversation && state.conversation.conversation.id === state.selectedConversationId
    ? state.activeRunIdsByConversation[state.conversation.conversation.id] || activeRunId(state.conversation.runs)
    : null;
  const currentRun = state.conversation && selectedConversationActiveRunId
    ? state.conversation.runs.find((run) => run.id === selectedConversationActiveRunId) || activeRun(state.conversation.runs)
    : null;
  const runTimelineGroups = useMemo(() => {
    const byMessage = new Map<string, Run[]>();
    const orphaned: Run[] = [];
    if (!state.conversation) return { byMessage, orphaned };
    const messageIds = new Set(state.conversation.messages.map((message) => message.id));
    const sortedRuns = [...state.conversation.runs].sort((a, b) => a.sequence - b.sequence);
    for (const run of sortedRuns) {
      if (!shouldShowRunTimeline(run)) continue;
      const anchorId = runAnchorMessageId(run, state.conversation.messages);
      if (messageIds.has(anchorId)) {
        byMessage.set(anchorId, [...(byMessage.get(anchorId) || []), run]);
      } else {
        orphaned.push(run);
      }
    }
    return { byMessage, orphaned };
  }, [state.conversation]);
  const queuedMessageCount = state.conversation?.messages.filter((message) => (
    message.role === "user" && state.conversation?.runs.some((run) => (
      run.status === "queued" && (message.run_id === run.id || message.id === run.trigger_message_id)
    ))
  )).length || 0;
  const isSelectedConversationRunning = Boolean(
    state.conversation
      && state.conversation.conversation.id === state.selectedConversationId
      && (selectedConversationActiveRunId || state.conversation.conversation.active_run_status || state.runningConversationIds.has(state.conversation.conversation.id)),
  );
  const isCancellingSelectedRun = Boolean(selectedConversationActiveRunId && state.cancellingRunIds.has(selectedConversationActiveRunId));
  const composerSessionState = state.conversation
    ? composerSessionStates[state.conversation.conversation.id] || EMPTY_COMPOSER_SESSION_STATE
    : EMPTY_COMPOSER_SESSION_STATE;

  function updateComposerSessionState(updater: (current: ComposerSessionState) => ComposerSessionState) {
    const conversationId = state.conversation?.conversation.id;
    if (!conversationId) return;
    setComposerSessionStates((current) => ({
      ...current,
      [conversationId]: updater(current[conversationId] || EMPTY_COMPOSER_SESSION_STATE),
    }));
  }

  const shellLayout = useMemo(() => clampLayoutPrefs(layoutPrefs, viewportWidth, previewOpen), [layoutPrefs, previewOpen, viewportWidth]);

  function updateTranscriptFollowState(transcript: HTMLDivElement) {
    shouldFollowTranscriptRef.current = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight <= 48;
  }

  function toggleSidebarCollapse() {
    setLayoutPrefs((current) => ({ ...current, sidebarCollapsed: !current.sidebarCollapsed }));
  }

  function togglePreviewMaximized() {
    if (!previewOpen) return;
    setPreviewMaximized((current) => !current);
  }

  function previewMessageImage(attachment: MessageAttachment) {
    const conversationId = state.conversation?.conversation.id;
    if (!conversationId || !activePreviewWorkspaceKey) return;
    dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: true });
    setMessageImagePreview({
      id: attachment.id,
      name: attachment.original_name,
      url: api.attachmentBlobUrl(attachment.id),
      requestId: crypto.randomUUID(),
      conversationId,
    });
  }

  function beginPaneResize(target: PaneResizeTarget) {
    return (event: ReactPointerEvent<HTMLElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const startX = event.clientX;
      const startLayout = shellLayout;
      const separator = event.currentTarget;
      try {
        separator.setPointerCapture(event.pointerId);
      } catch {
        // Pointer capture is best-effort.
      }
      const finish = () => {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", finish);
        document.removeEventListener("pointercancel", finish);
        try {
          separator.releasePointerCapture(event.pointerId);
        } catch {
          // Pointer capture is best-effort.
        }
      };
      const move = (moveEvent: PointerEvent) => {
        const delta = moveEvent.clientX - startX;
        const nextLayout = target === "sidebar"
          ? { ...startLayout, sidebarWidth: startLayout.sidebarWidth + delta }
          : { ...startLayout, previewWidth: startLayout.previewWidth - delta };
        setLayoutPrefs(clampLayoutPrefs(nextLayout, window.innerWidth, previewOpen));
      };
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", finish, { once: true });
      document.addEventListener("pointercancel", finish, { once: true });
    };
  }

  function handlePaneResizeKey(target: PaneResizeTarget) {
    return (event: ReactKeyboardEvent<HTMLElement>) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const delta = event.shiftKey ? 40 : 16;
      const nextLayout = target === "sidebar"
        ? { ...shellLayout, sidebarWidth: shellLayout.sidebarWidth + (event.key === "ArrowLeft" ? -delta : delta) }
        : { ...shellLayout, previewWidth: shellLayout.previewWidth + (event.key === "ArrowLeft" ? delta : -delta) };
      setLayoutPrefs(clampLayoutPrefs(nextLayout, viewportWidth, previewOpen));
    };
  }

  function closeSettings() {
    shouldFollowTranscriptRef.current = true;
    dispatch({ type: "SET", key: "showSettings", value: false });
  }

  function applyConversationUpdate(updated: Conversation) {
    dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item) });
    dispatch({ type: "PATCH_CACHED_CONVERSATION", value: updated });
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === updated.id ? { ...current, conversation: { ...current.conversation, ...updated } } : current });
  }

  useEffect(() => { void bootstrap(); }, []);

  useEffect(() => {
    const closeMenus = (event: globalThis.PointerEvent) => {
      const menuType = event.target instanceof Element ? event.target.closest<HTMLElement>("[data-action-menu]")?.dataset.actionMenu : undefined;
      if (menuType !== "project") dispatch({ type: "SET", key: "openProjectMenuId", value: null });
      if (menuType !== "conversation") dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    };
    const closeMenusOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      dispatch({ type: "SET", key: "openProjectMenuId", value: null });
      dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    };
    document.addEventListener("pointerdown", closeMenus);
    document.addEventListener("keydown", closeMenusOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeMenus);
      document.removeEventListener("keydown", closeMenusOnEscape);
    };
  }, []);

  useEffect(() => {
    if (!isTauri()) return;
    const closeNativePreviews = () => {
      void invoke("preview_webview_close_all").catch(() => undefined);
    };
    window.addEventListener("pagehide", closeNativePreviews);
    return () => {
      window.removeEventListener("pagehide", closeNativePreviews);
    };
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, state.theme);
    } catch {
      // localStorage is unavailable in some test or private contexts.
    }
  }, [state.theme]);

  useEffect(() => {
    try {
      window.localStorage.setItem(ACCENT_STORAGE_KEY, state.accent);
    } catch {
      // localStorage is unavailable in some test or private contexts.
    }
  }, [state.accent]);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const update = () => setSystemTheme(media.matches ? "light" : "dark");
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const update = () => setViewportWidth(window.innerWidth);
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, []);

  useEffect(() => {
    setLayoutPrefs((current) => {
      const next = clampLayoutPrefs(current, viewportWidth, previewOpen);
      return next.sidebarWidth === current.sidebarWidth && next.previewWidth === current.previewWidth && next.sidebarCollapsed === current.sidebarCollapsed ? current : next;
    });
  }, [previewOpen, viewportWidth]);

  useEffect(() => {
    if (!previewOpen && previewMaximized) setPreviewMaximized(false);
  }, [previewMaximized, previewOpen]);

  useEffect(() => {
    try {
      window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(layoutPrefs));
    } catch {
      // localStorage is unavailable in some test or private contexts.
    }
  }, [layoutPrefs]);

  useLayoutEffect(() => {
    const pendingApprovalKeys = new Set(visiblePendingApprovals.map((approval) => approval.id));
    const hasNewPendingApproval = [...pendingApprovalKeys].some((id) => !visiblePendingApprovalKeysRef.current.has(id));
    visiblePendingApprovalKeysRef.current = pendingApprovalKeys;
    if (hasNewPendingApproval) shouldFollowTranscriptRef.current = true;
    if (state.showSettings || !state.conversation || !shouldFollowTranscriptRef.current) return;
    const frame = window.requestAnimationFrame(() => {
      const transcript = transcriptRef.current;
      if (transcript) transcript.scrollTop = transcript.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [state.showSettings, state.conversation?.conversation.id, state.conversation?.messages.length, transcriptTail?.content, isSelectedConversationRunning, visiblePendingApprovalKey]);

  async function bootstrap() {
    try {
      if (isTauri()) await api.waitForRuntime();
      setRuntimeReady(true);
      const [savedProjects, savedProfiles] = await Promise.all([api.projects(), api.profiles()]);
      dispatch({ type: "SET", key: "projects", value: savedProjects });
      dispatch({ type: "SET", key: "profiles", value: savedProfiles });
      void loadCatalogs(savedProfiles);
      if (savedProjects[0]) await workspace.expandProject(savedProjects[0], true);
    } catch (error) {
      setRuntimeReady(true);
      dispatch({ type: "SET", key: "notice", value: t("chat.localRuntimeUnavailable", { message: (error as Error).message }) });
    }
  }

  async function loadCatalogs(nextProfiles: Profile[]) {
    const requestVersion = ++catalogRequestVersionRef.current;
    const entries = await Promise.all(nextProfiles.map(async (profile) => {
      try {
        return [profile.id, await api.profileModels(profile.id)] as const;
      } catch {
        return [profile.id, { base_url: profile.base_url, models: [], capabilities: [] }] as const;
      }
    }));
    if (requestVersion !== catalogRequestVersionRef.current) return;
    dispatch({ type: "SET_CATALOGS", value: Object.fromEntries(entries) });
  }

  async function refreshProfiles() {
    const nextProfiles = await api.profiles();
    dispatch({ type: "SET", key: "profiles", value: nextProfiles });
    await loadCatalogs(nextProfiles);
  }

  async function createConversation(projectId = state.project?.id) {
    if (!projectId) return;
    const defaultProfile = state.profiles.find((profile) => profile.is_default) || state.profiles[0];
    const model = defaultProfile?.model || state.catalogs[defaultProfile?.id || ""]?.models[0] || null;
    try {
      const next = await api.createConversation(projectId, defaultProfile ? { model_profile_id: defaultProfile.id, model_id: model } : undefined);
      workspace.updateConversationListState("active");
      const project = state.projects.find((item) => item.id === projectId) || state.project;
      if (project) await workspace.expandProject(project, true);
      await workspace.refreshConversationList(projectId, "active");
      await selectConversation(next.id, project || undefined);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function selectConversation(id: string, owner?: Project) {
    if (owner && state.project?.id !== owner.id) await workspace.activateProject(owner);
    const selectionRequestId = ++selectionRequestIdRef.current;
    const previousConversation = state.conversation;
    const previousConversationId = selectedConversationIdRef.current;
    try {
      shouldFollowTranscriptRef.current = true;
      selectedConversationIdRef.current = id;
      dispatch({ type: "SET", key: "selectedConversationId", value: id });
      dispatch({ type: "SET", key: "isLoadingConversation", value: true });
      dispatch({ type: "SET_CONVERSATION", value: null });
      dispatch({ type: "SET", key: "openConversationMenuId", value: null });
      dispatch({ type: "SET", key: "renamingConversationId", value: null });
      const loadedDetail = await api.conversation(id);
      if (selectionRequestIdRef.current !== selectionRequestId || selectedConversationIdRef.current !== id) return;
      const pendingResults = pendingConversationResultsRef.current.get(id) || [];
      pendingConversationResultsRef.current.delete(id);
      const detail = mergePendingConversationResults(loadedDetail, pendingResults);
      dispatch({ type: "SET_CONVERSATION", value: detail });
      const detailActiveRunId = activeRunId(detail.runs);
      if (detailActiveRunId) {
        dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: id, active: true, runId: detailActiveRunId });
        ensureRunWatched(id, detail.runs);
      } else if (!detail.conversation.active_run_status) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: id, active: false });
      dispatch({ type: "SET", key: "isLoadingConversation", value: false });
      dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === id ? { ...item, ...detail.conversation } : item) });
    } catch (error) {
      if (selectionRequestIdRef.current === selectionRequestId && selectedConversationIdRef.current === id) {
        selectedConversationIdRef.current = previousConversationId;
        dispatch({ type: "SET", key: "selectedConversationId", value: previousConversationId });
        dispatch({ type: "SET_CONVERSATION", value: previousConversation });
        dispatch({ type: "SET", key: "isLoadingConversation", value: false });
      }
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  function beginRename(item: Conversation) {
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "renamingConversationId", value: item.id });
    dispatch({ type: "SET", key: "renameValue", value: item.title });
  }

  function cancelRename() {
    dispatch({ type: "SET", key: "renamingConversationId", value: null });
  }

  async function renameConversation(event: React.FormEvent, conversationId: string) {
    event.preventDefault();
    const title = state.renameValue.trim();
    if (!title) {
      dispatch({ type: "SET", key: "notice", value: t("chat.enterChatName") });
      return;
    }
    dispatch({ type: "SET", key: "conversationActionId", value: conversationId });
    try {
      applyConversationUpdate(await api.renameConversation(conversationId, title));
      cancelRename();
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  async function archiveConversation(item: Conversation) {
    if (item.active_run_status) {
      dispatch({ type: "SET", key: "notice", value: t("chat.cancelBeforeArchive") });
      return;
    }
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "conversationActionId", value: item.id });
    try {
      await api.archiveConversation(item.id);
      dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: item.id });
      await workspace.refreshConversationList(item.project_id, item.lifecycle_state);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  async function restoreConversation(item: Conversation) {
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "conversationActionId", value: item.id });
    try {
      applyConversationUpdate(await api.restoreConversation(item.id));
      workspace.updateConversationListState("active");
      await Promise.all([
        workspace.refreshConversationList(item.project_id, item.lifecycle_state),
        workspace.refreshConversationList(item.project_id, "active"),
      ]);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  function requestConversationDeletion(item: Conversation) {
    if (item.active_run_status) {
      dispatch({ type: "SET", key: "notice", value: t("chat.cancelBeforeDelete") });
      return;
    }
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "pendingDeletion", value: { id: item.id, title: item.title, project_id: item.project_id, lifecycle_state: item.lifecycle_state } });
  }

  function requestProjectDeletion(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    setPendingProjectDeletion(item);
  }

  function requestProjectArchive(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    setPendingProjectArchive(item);
  }

  function requestProjectRemoval(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    setPendingProjectRemoval(item);
  }

  async function deleteConversation() {
    if (!state.pendingDeletion) return;
    const target = state.pendingDeletion;
    dispatch({ type: "SET", key: "conversationActionId", value: target.id });
    try {
      await api.deleteConversation(target.id);
      dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: target.id });
      dispatch({ type: "SET", key: "pendingDeletion", value: null });
      await workspace.refreshConversationList(target.project_id, target.lifecycle_state);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  async function deleteProject() {
    if (!pendingProjectDeletion) return;
    const deleted = await workspace.deleteProject(pendingProjectDeletion);
    if (deleted) setPendingProjectDeletion(null);
  }

  async function archiveProject() {
    if (!pendingProjectArchive) return;
    const archived = await workspace.archiveProject(pendingProjectArchive);
    if (archived) setPendingProjectArchive(null);
  }

  async function removeProject() {
    if (!pendingProjectRemoval) return;
    const removed = await workspace.removeProject(pendingProjectRemoval);
    if (removed) setPendingProjectRemoval(null);
  }

  const { applyApprovalUpdate, cancel, send, ensureRunWatched } = useRunLifecycle({
    state,
    dispatch,
    selectedConversationIdRef,
    watchedRunIdsRef,
    shouldFollowTranscriptRef,
    pendingConversationResultsRef,
    refreshConversationList: workspace.refreshConversationList,
    isArchivedConversation: Boolean(isArchivedConversation),
    selectedConversationActiveRunId,
    isCancellingSelectedRun,
  });
  const { compactConversation, isCompacting } = useManualCompaction({
    state,
    dispatch,
    selectedConversationIdRef,
    shouldFollowTranscriptRef,
    runActive: isSelectedConversationRunning,
    archived: Boolean(isArchivedConversation),
  });

  async function decideApproval(approvalId: string, decision: ApprovalDecision) {
    if (!state.conversation) return;
    const conversationId = state.conversation.conversation.id;
    const projectId = state.conversation.conversation.project_id;
    setDecidingApprovalId(approvalId);
    try {
      const result = await api.decideApproval(approvalId, decision);
      applyApprovalUpdate(conversationId, result.approval);
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
        if (current.conversation.id !== conversationId) return current;
        const runs = current.runs.some((run) => run.id === result.run.id)
          ? current.runs.map((run) => run.id === result.run.id ? result.run : run)
          : [result.run, ...current.runs];
        return { ...current, runs, conversation: { ...current.conversation, active_run_status: result.run.status } };
      }});
      await workspace.refreshConversationList(projectId);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      setDecidingApprovalId(null);
    }
  }

  const activeModel = useMemo(() => state.profiles.find((profile) => profile.is_default) || state.profiles[0], [state.profiles]);
  const selectedProfile = useMemo(() => {
    const boundProfileId = state.conversation?.conversation.model_profile_id;
    return state.profiles.find((profile) => profile.id === boundProfileId) || activeModel;
  }, [state.profiles, activeModel, state.conversation?.conversation.model_profile_id]);
  const selectedProfileId = selectedProfile?.id || "";
  const modelIdsByProfile = useMemo(() => {
    const bound = state.conversation?.conversation;
    return Object.fromEntries(state.profiles.map((profile) => {
      const catalog = state.catalogs[profile.id];
      const ids = [profile.model, ...(catalog?.models || []), ...(catalog?.capabilities?.map((capability) => capability.model_id) || [])];
      if (bound?.model_profile_id === profile.id && bound.model_id) ids.unshift(bound.model_id);
      return [profile.id, [...new Set(ids.filter(Boolean))]];
    }));
  }, [state.profiles, state.catalogs, state.conversation?.conversation.model_profile_id, state.conversation?.conversation.model_id]);
  const availableModelIds = selectedProfile ? modelIdsByProfile[selectedProfile.id] || [] : [];
  const isBoundToSelectedProfile = Boolean(state.conversation?.conversation.model_profile_id && state.conversation.conversation.model_profile_id === selectedProfile?.id);
  const selectedModelId = isBoundToSelectedProfile
    ? state.conversation?.conversation.model_id || selectedProfile?.model || availableModelIds[0] || ""
    : selectedProfile?.model || availableModelIds[0] || "";
  const selectedModelCapability = state.catalogs[selectedProfileId]?.capabilities?.find((capability) => capability.model_id === selectedModelId);
  const activeRunStatus = currentRun?.status || state.conversation?.conversation.active_run_status;
  const showRunActivityIndicator = Boolean(
    isSelectedConversationRunning
      && visiblePendingApprovalCount === 0
      && (!currentRun || !shouldShowRunTimeline(currentRun)),
  );
  const contextCapabilityKey = modelCapabilityVersionKey(selectedProfileId, selectedModelId, selectedModelCapability);
  const contextTail = state.conversation?.messages.at(-1);
  const contextRevision = `${state.conversation?.messages.length || 0}:${contextTail?.id || ""}:${contextTail?.state || ""}:${contextTail?.content.length || 0}:${currentRun?.status || ""}`;
  const shellStyle = {
    "--sidebar-width": `${shellLayout.sidebarCollapsed ? 0 : shellLayout.sidebarWidth}px`,
    "--preview-width": `${previewOpen ? shellLayout.previewWidth : 0}px`,
  } as CSSProperties;

  async function updateConversationModel(profileId: string, modelId: string | null) {
    if (!state.conversation || state.isLoadingConversation || isSelectedConversationRunning) return;
    dispatch({ type: "SET", key: "isChangingModel", value: true });
    dispatch({ type: "SET", key: "notice", value: null });
    try {
      const updated = await api.setConversationModel(state.conversation.conversation.id, { model_profile_id: profileId, model_id: modelId });
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current ? { ...current, conversation: { ...current.conversation, ...updated } } : current });
      dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item) });
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "isChangingModel", value: false });
    }
  }

  async function recognizePreviewImage(path: string) {
    const conversation = state.conversation?.conversation;
    if (!conversation || !state.project) {
      dispatch({ type: "SET", key: "notice", value: t("chat.openChatBeforeImage") });
      return;
    }
    if (conversation.lifecycle_state !== "active") {
      dispatch({ type: "SET", key: "notice", value: t("chat.restoreBeforeImage") });
      return;
    }
    if (!selectedModelCapability?.vision_input) {
      dispatch({ type: "SET", key: "notice", value: t("chat.enableVisualBeforeImage") });
      return;
    }
    let attachment: MessageAttachment | null = null;
    try {
      attachment = await api.snapshotProjectImageAttachment(conversation.id, state.project.id, path);
      await send("Recognize this image. Describe its content and relevant visible text.", [], [attachment]);
    } catch (error) {
      if (attachment) await api.deleteImageAttachment(conversation.id, attachment.id).catch(() => undefined);
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  function applyModelCapability(profileId: string, saved: ModelCapability) {
    catalogRequestVersionRef.current += 1;
    const profile = state.profiles.find((item) => item.id === profileId);
    dispatch({
      type: "UPSERT_MODEL_CAPABILITY",
      profileId,
      baseUrl: profile?.base_url || "",
      capability: saved,
    });
  }

  async function updateModelVisionInput(profileId: string, modelId: string, visionInput: boolean) {
    const catalog = state.catalogs[profileId];
    const existingCapability = catalog?.capabilities.find((capability) => capability.model_id === modelId);
    try {
      const saved = await api.saveModelCapability(profileId, {
        model_id: modelId,
        context_window: existingCapability?.context_window ?? null,
        vision_input: visionInput,
      });
      applyModelCapability(profileId, saved);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      throw error;
    }
  }

  return <>
    <main className={`shell${previewOpen ? " preview-open" : ""}${previewMaximized ? " preview-maximized" : ""}${shellLayout.sidebarCollapsed ? " sidebar-collapsed" : ""}${state.showSettings ? " shell-hidden" : ""}`} style={shellStyle} data-theme={resolvedTheme} data-accent={state.accent} hidden={state.showSettings} aria-hidden={state.showSettings || undefined} onContextMenu={(event) => { if (shouldSuppressWorkspaceContextMenu(event.target)) event.preventDefault(); }}>
    {isTauri() && !runtimeReady && <div className="runtime-startup" role="status" aria-live="polite" aria-busy="true"><div className="runtime-startup-card"><span className="runtime-startup-spinner" aria-hidden="true" /><strong>{t("chat.startingRuntime")}</strong><div className="runtime-startup-progress" aria-hidden="true"><span /></div></div></div>}
    <div ref={conversationDragOverlayRootRef} className="conversation-drag-overlay-root" />
    {!shellLayout.sidebarCollapsed && <WorkspaceSidebar projectListState={state.projectListState} isChoosingFolder={state.isChoosingFolder} isLoadingConversations={state.isLoadingConversations} conversationListState={state.conversationListState} theme={state.theme} resolvedTheme={resolvedTheme} onOpenProject={() => void workspace.openProject()} onProjectListStateChange={(nextState) => void workspace.changeProjectListState(nextState)} onConversationListStateChange={(nextState) => void workspace.changeConversationListState(nextState)} onOpenSettings={() => dispatch({ type: "SET", key: "showSettings", value: true })} onToggleTheme={toggleTheme} onCollapse={toggleSidebarCollapse}>
      <WorkspaceProjectList
        projects={state.projects}
        project={state.project}
        projectListState={state.projectListState}
        isLoadingProjects={state.isLoadingProjects}
        conversationLists={state.conversationLists}
        conversationListState={state.conversationListState}
        expandedProjectIds={state.expandedProjectIds}
        loadingConversationProjectIds={state.loadingConversationProjectIds}
        selectedConversationId={state.selectedConversationId}
        runningConversationIds={state.runningConversationIds}
        activeProjectDragId={activeProjectDragId}
        activeConversationDrag={activeConversationDrag}
        projectActionId={state.projectActionId}
        conversationActionId={state.conversationActionId}
        openProjectMenuId={state.openProjectMenuId}
        openConversationMenuId={state.openConversationMenuId}
        renamingProjectId={state.renamingProjectId}
        projectRenameValue={state.projectRenameValue}
        renamingConversationId={state.renamingConversationId}
        renameValue={state.renameValue}
        conversationOverlayRoot={conversationDragOverlayRootRef.current}
        onProjectMenuChange={(projectId) => dispatch({ type: "SET", key: "openProjectMenuId", value: projectId })}
        onConversationMenuChange={(conversationId) => dispatch({ type: "SET", key: "openConversationMenuId", value: conversationId })}
        onProjectRenameValueChange={(value) => dispatch({ type: "SET", key: "projectRenameValue", value })}
        onBeginProjectRename={workspace.beginProjectRename}
        onCancelProjectRename={workspace.cancelProjectRename}
        onRenameProject={workspace.renameProject}
        onActivateProject={workspace.activateProject}
        onExpandProject={workspace.expandProject}
        onCreateConversation={createConversation}
        onRestoreProject={workspace.restoreProject}
        onRestoreProjectToList={workspace.restoreProjectToList}
        onDeleteProject={requestProjectDeletion}
        onOpenProjectDirectory={workspace.openProjectDirectory}
        onPinProjectToTop={workspace.pinProjectToTop}
        onArchiveProject={requestProjectArchive}
        onRemoveProject={requestProjectRemoval}
        onProjectSortStart={workspace.beginProjectSort}
        onProjectSortCancel={() => setActiveProjectDragId(null)}
        onProjectSortEnd={workspace.finishProjectSort}
        onConversationSortStart={workspace.beginConversationSort}
        onConversationSortCancel={() => setActiveConversationDrag(null)}
        onConversationSortEnd={workspace.finishConversationSort}
        onSelectConversation={selectConversation}
        onBeginConversationRename={beginRename}
        onRenameConversation={renameConversation}
        onConversationRenameValueChange={(value) => dispatch({ type: "SET", key: "renameValue", value })}
        onCancelConversationRename={cancelRename}
        onArchiveConversation={archiveConversation}
        onRestoreConversation={restoreConversation}
        onRequestConversationDeletion={requestConversationDeletion}
        onPinConversationToTop={workspace.pinConversationToTop}
      />
    </WorkspaceSidebar>
    }
    {!shellLayout.sidebarCollapsed && <div className="pane-resizer sidebar-resizer" role="separator" aria-orientation="vertical" aria-label={t("chat.resizeSidebar")} tabIndex={0} onPointerDown={beginPaneResize("sidebar")} onKeyDown={handlePaneResizeKey("sidebar")} />}
    <section className="workbench">
      <header className={`conversation-header${shellLayout.sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
        {shellLayout.sidebarCollapsed && <button type="button" className="sidebar-expand-button" onClick={toggleSidebarCollapse} title={t("chat.expandSidebar")} aria-label={t("chat.expandSidebar")}><PanelLeftOpen size={17} /></button>}
        <div className="conversation-title"><span className="eyebrow">{state.project ? state.project.display_name : t("chat.localWorkspace")}</span><h1>{state.conversation?.conversation.title || t("chat.workspaceChats")}</h1></div>
        <div className="header-actions">
          {previewOpen && <button type="button" className="preview-maximize-toggle" onClick={togglePreviewMaximized} title={previewMaximized ? t("chat.restorePreviewSize") : t("chat.maximizePreview")} aria-label={previewMaximized ? t("chat.restorePreviewSize") : t("chat.maximizePreview")} aria-pressed={previewMaximized}>{previewMaximized ? <SquareMinus size={16} /> : <Scan size={16} />}</button>}
          <button type="button" className="preview-toggle" onClick={() => void workspace.togglePreview()} title={previewOpen ? t("chat.closePreview") : t("chat.openPreview")} aria-label={previewOpen ? t("chat.closePreview") : t("chat.openPreview")} aria-pressed={previewOpen}>{previewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</button>
          <button type="button" className="theme-toggle mobile-theme-toggle" onClick={toggleTheme} aria-label={t("workspace.switchTheme", { theme: resolvedTheme === "dark" ? t("workspace.lightTheme") : t("workspace.darkTheme") })} aria-pressed={resolvedTheme === "light"} title={t("workspace.switchTheme", { theme: resolvedTheme === "dark" ? t("workspace.lightTheme") : t("workspace.darkTheme") })}>{state.theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />}</button>
        </div>
      </header>
      {state.isLoadingConversation ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>{t("chat.loadingChat")}</h2></section> : !state.conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>{t("chat.startInProject")}</h2><p>{state.project ? t("chat.createChatDescription") : t("chat.welcome")}</p>{state.project && <button className="primary" onClick={() => void createConversation()}>{t("workspace.newChat")}</button>}</section> : <>
        {isArchivedConversation && <div className="archived-conversation-notice" role="status">{t("chat.archivedNotice")}</div>}
        <div className="transcript" ref={transcriptRef} onScroll={(event) => updateTranscriptFollowState(event.currentTarget)}>
          {state.conversation.messages.length
            ? state.conversation.messages.map((message) => <Fragment key={message.id}><MessageView message={message} onPreviewImage={previewMessageImage} />{runTimelineGroups.byMessage.get(message.id)?.map((run) => <RunTimeline key={run.id} run={run} approvals={state.conversation!.approvals} />)}</Fragment>)
            : <div className="start-copy">{t("chat.ready")}</div>}
          {runTimelineGroups.orphaned.map((run) => <RunTimeline key={run.id} run={run} approvals={state.conversation!.approvals} />)}
          {showRunActivityIndicator && <RunActivityIndicator status={activeRunStatus} />}
          {visiblePendingApprovals.map((approval) => <ApprovalCard key={approval.id} approval={approval} deciding={decidingApprovalId === approval.id} onDecide={decideApproval} />)}
        </div>
        <Composer conversationId={state.conversation.conversation.id} project={state.project} queueCount={queuedMessageCount} archived={isArchivedConversation} runActive={isSelectedConversationRunning} compacting={isCompacting} cancelling={isCancellingSelectedRun} canStop={Boolean(selectedConversationActiveRunId)} profiles={state.profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} selectedModelCapability={selectedModelCapability} contextCapabilityKey={contextCapabilityKey} modelSelectionDisabled={state.isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || state.isChangingModel || isCompacting} conversationRevision={contextRevision} projectPolicyVersion={state.projectPolicyVersion} onSend={send} onCompact={compactConversation} onCancel={() => void cancel()} onModelSelect={updateConversationModel} onVisionInputChange={updateModelVisionInput} sessionState={composerSessionState} onSessionStateChange={updateComposerSessionState} />
      </>}
    </section>
    <PreviewRail
      project={state.project}
      workspaceKey={activePreviewWorkspaceKey}
      open={previewOpen}
      occluded={previewOccluded}
      onNotice={(message) => dispatch({ type: "SET", key: "notice", value: message })}
      onRecognizeImage={recognizePreviewImage}
      canRecognizeImages={Boolean(state.conversation && state.conversation.conversation.lifecycle_state === "active" && selectedModelCapability?.vision_input)}
      messageImagePreview={messageImagePreview?.conversationId === state.conversation?.conversation.id ? messageImagePreview : null}
    />
    {previewOpen && !previewMaximized && <div className="pane-resizer preview-resizer" role="separator" aria-orientation="vertical" aria-label={t("chat.resizePreview")} tabIndex={0} onPointerDown={beginPaneResize("preview")} onKeyDown={handlePaneResizeKey("preview")} />}
    {state.notice && <div className="notice" role="alert"><span>{state.notice}</span><button onClick={() => dispatch({ type: "SET", key: "notice", value: null })}>{t("chat.dismiss")}</button></div>}
    {state.pendingDeletion && <DeleteConversationDialog conversation={state.pendingDeletion} deleting={state.conversationActionId === state.pendingDeletion.id} onCancel={() => dispatch({ type: "SET", key: "pendingDeletion", value: null })} onConfirm={deleteConversation} />}
    {pendingProjectArchive && <ArchiveProjectDialog project={pendingProjectArchive} archiving={state.projectActionId === pendingProjectArchive.id} onCancel={() => setPendingProjectArchive(null)} onConfirm={archiveProject} />}
    {pendingProjectRemoval && <RemoveProjectDialog project={pendingProjectRemoval} removing={state.projectActionId === pendingProjectRemoval.id} onCancel={() => setPendingProjectRemoval(null)} onConfirm={removeProject} />}
    {pendingProjectDeletion && <DeleteProjectDialog project={pendingProjectDeletion} deleting={state.projectActionId === pendingProjectDeletion.id} onCancel={() => setPendingProjectDeletion(null)} onConfirm={deleteProject} />}
    </main>
    {state.showSettings && <Settings
      profiles={state.profiles}
      catalogs={state.catalogs}
      project={state.project}
      theme={state.theme}
      resolvedTheme={resolvedTheme}
      accent={state.accent}
      startupUpdate={startupUpdate}
      onClose={closeSettings}
      onThemeChange={(theme) => dispatch({ type: "SET_THEME", value: theme })}
      onAccentChange={(accent) => dispatch({ type: "SET_ACCENT", value: accent })}
      onSaved={refreshProfiles}
      onModelCapabilitySaved={applyModelCapability}
      onPermissionSaved={() => dispatch({ type: "INCREMENT_PROJECT_POLICY_VERSION" })}
    />}
  </>;
}
