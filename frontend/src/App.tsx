import { WebPasswordRecovery } from "./WebPasswordRecovery";
import { type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import type { CanvasActionRequest } from "./preview/canvas-tool-types";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { api, type AgentMode, type ApprovalDecision, type Conversation, type Detail, type ImBinding, type McpServerDescriptor, type MessageAttachment, type ModelCapability, type Profile, type Project, type ProjectListState, type ProjectPermissionPreset, type QueuedInputDraftPayload, type ReasoningLevelOption, type ReasoningProtocol, type RuntimeRunEvent, type Schedule, type VisionInputState, type WebAccount } from "./api";
import { ArchiveProjectDialog, DeleteConversationDialog, DeleteProjectDialog, RemoveProjectDialog } from "./DeleteDialog";
import { CreateProjectDialog } from "./CreateProjectDialog";
import type { PendingDeletion } from "./DeleteDialog";
import { ScheduleDialog } from "./ScheduleDialog";
import { Settings, type SettingsSection } from "./Settings";
import { subscribeRuntimeEventStatus, subscribeRuntimeEvents } from "./runtime-events";
import { subscribeImEvents } from "./im-events";
import { useScheduleIndex } from "./useScheduleIndex";
import { useStartupUpdateCheck } from "./useStartupUpdateCheck";
import { useUpdateReadyReload } from "./useUpdateReadyReload";
import { type ComposerSessionState } from "./Composer";
import { ConversationWorkbench } from "./ConversationWorkbench";
import hyperagentAppIcon from "./assets/hyperagent-app-icon.svg";
import type { ModelDirectorySnapshot } from "./ModelPicker";
import { modelCapabilityVersionKey } from "./model-capability-key";
import { canRecognizeImages } from "./vision-state";
import { PreviewRail, type MessageImagePreview } from "./preview/PreviewRail";
import { chatPreviewPathCandidates, isAbsoluteChatPath, isProjectRootChatPath, type PreviewOpenRequest } from "./preview/preview-target";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import { WorkspaceProjectList } from "./WorkspaceProjectList";
import { shouldSuppressWorkspaceContextMenu } from "./workspace-context-menu";
import { appReducer, createInitialState, previewWorkspaceKey, THEME_STORAGE_KEY, ACCENT_STORAGE_KEY, CHAT_DENSITY_STORAGE_KEY } from "./app-state";
import { viteEnvName, IS_WEB_MODE, IS_DESKTOP_MODE, LAYOUT_STORAGE_KEY, LEGACY_LAYOUT_STORAGE_KEY, IMAGE_PREVIEW_MODE_STORAGE_KEY, readStorageItem } from "./product";
import { writeWebCapabilityDefaults } from "./web-defaults";
import { useWorkspaceNavigation } from "./useWorkspaceNavigation";
import { LatestOrderWriteQueue } from "./order-write-queue";
import { addUnreadRunReminder, clearConversationRunReminders, latestRunReminderByConversation, readUnreadRunReminders, RUN_REMINDERS_STORAGE_KEY, taskbarReminderLabel, unreadRunCountsByConversation, type RunReminderStatus, type UnreadRunReminder } from "./run-reminders";
import { DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN, DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH, speakRunCompletion, type RunCompletionVoiceReminderTexts } from "./run-completion-speech";
import { activeRun, activeRunId, mergePendingConversationResults, useRunLifecycle, type PendingConversationResult } from "./useRunLifecycle";
import { useManualCompaction } from "./useManualCompaction";
import { useI18n } from "./i18n";
import { localizeNetworkError } from "./network-error";
import type { ChatReference, ChatReferenceAnchor } from "./ChatLinkedText";
import { WebAuthGate } from "./WebAuthGate";
import { MobileApp } from "./MobileApp";
import { readWorkspaceSnapshot, useWorkspaceSync } from "./useWorkspaceSync";
import { MessageImagePreviewDialog } from "./MessageImagePreviewDialog";
import type { ImagePreviewMode } from "./appearance-types";
import { resourceKind } from "./preview/resource-types";

const IS_MOBILE_APP = import.meta.env[viteEnvName("MOBILE_APP")] === "true";

const DEFAULT_SIDEBAR_WIDTH = 280;
const DEFAULT_PREVIEW_WIDTH = 420;
const PANE_RESIZER_WIDTH = 8;
const DESKTOP_LAYOUT_FALLBACK_WIDTH = 1440;
const MAX_RECENT_LOCAL_DRAFT_CONVERSATIONS = 64;
const EMPTY_COMPOSER_SESSION_STATE: ComposerSessionState = { draft: "", selectedMcpRefs: [], selectedToolRefs: [] };
const LAST_CONVERSATION_STORAGE_KEY = "hyperagent.lastConversation.v1";
const INLINE_ATTACHMENT_TYPES = new Set(["application/pdf", "text/plain", "text/markdown", "text/csv", "application/json"]);

function conversationTitleFromFirstMessage(firstMessage: string, fallback: string) {
  const normalizedMessage = firstMessage.trim().replace(/\s+/g, " ");
  if (!normalizedMessage) return fallback;
  const sentenceEnd = normalizedMessage.search(/[。！？!?]|[.](?=\s|$)/u);
  const firstSentence = (sentenceEnd < 0 ? normalizedMessage : normalizedMessage.slice(0, sentenceEnd)).trim() || normalizedMessage;
  const titleCharacters = Array.from(firstSentence);
  const maxTitleLength = 30;
  return titleCharacters.length > maxTitleLength
    ? `${titleCharacters.slice(0, maxTitleLength - 1).join("")}…`
    : firstSentence;
}

function lastConversationStorageKey(accountId?: string) {
  return `${LAST_CONVERSATION_STORAGE_KEY}:${IS_WEB_MODE ? `web:${accountId || "anonymous"}` : "desktop"}`;
}

function readImagePreviewMode(): ImagePreviewMode {
  try {
    return window.localStorage.getItem(IMAGE_PREVIEW_MODE_STORAGE_KEY) === "panel" ? "panel" : "modal";
  } catch {
    return "modal";
  }
}

function readLastConversation(accountId?: string): { projectId: string; conversationId: string } | null {
  try {
    const saved = window.localStorage.getItem(lastConversationStorageKey(accountId));
    if (!saved) return null;
    const parsed = JSON.parse(saved) as { projectId?: unknown; conversationId?: unknown };
    return typeof parsed.projectId === "string" && typeof parsed.conversationId === "string"
      ? { projectId: parsed.projectId, conversationId: parsed.conversationId }
      : null;
  } catch {
    return null;
  }
}

function writeLastConversation(projectId: string, conversationId: string, accountId?: string) {
  try {
    window.localStorage.setItem(lastConversationStorageKey(accountId), JSON.stringify({ projectId, conversationId }));
  } catch {
    // Remembering the last chat is best-effort when browser storage is unavailable.
  }
}

export function queuedMessageCount(detail: Detail | null | undefined) {
  return detail?.queued_input_drafts?.length ?? 0;
}

function attachmentOpenUrl(attachment: MessageAttachment) {
  const previewable = attachment.media_type.startsWith(("image/"))
    || attachment.media_type.startsWith("audio/")
    || attachment.media_type.startsWith("video/")
    || INLINE_ATTACHMENT_TYPES.has(attachment.media_type);
  return previewable ? api.attachmentPreviewUrl(attachment.id) : api.attachmentBlobUrl(attachment.id);
}

export { mergePendingConversationResults } from "./useRunLifecycle";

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
    const saved = readStorageItem(window.localStorage, LAYOUT_STORAGE_KEY, LEGACY_LAYOUT_STORAGE_KEY);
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

/** How often an open chat checks whether Runs it did not start (a scheduled task's) appeared. */
const CONVERSATION_RUN_POLL_MS = 5_000;

export function App() {
  if (IS_MOBILE_APP) return <MobileApp />;
  const [webWorkspace, setWebWorkspace] = useState(false);
  const [webAccount, setWebAccount] = useState<WebAccount | null>(null);
  const [recoveryRoute, setRecoveryRoute] = useState(() => window.location.hash);
  useEffect(() => {
    if (!IS_WEB_MODE) return;
    const changed = () => setRecoveryRoute(window.location.hash);
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  if (IS_WEB_MODE && /^#\/(forgot-password|reset-password)(\?|$)/.test(recoveryRoute)) return <WebPasswordRecovery key={recoveryRoute} onBack={() => {
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    setRecoveryRoute(""); setWebAccount(null); setWebWorkspace(false);
  }} />;
  if (IS_WEB_MODE) return webWorkspace
    ? <DesktopApp webAccount={webAccount} onWebAccountChange={(account) => { setWebAccount(account); if (!account) setWebWorkspace(false); }} />
    : <WebAuthGate onAuthenticated={(account) => { setWebAccount(account); setWebWorkspace(Boolean(account)); }} onEnterWorkspace={() => setWebWorkspace(true)} />;
  return <DesktopApp />;
}

function DesktopApp({ webAccount, onWebAccountChange }: { webAccount?: WebAccount | null; onWebAccountChange?: (account: WebAccount | null) => void } = {}) {
  const { t, locale } = useI18n();
  const [closeChoiceOpen, setCloseChoiceOpen] = useState(false);
  const [closeChoiceSaving, setCloseChoiceSaving] = useState(false);
  const [closeChoiceError, setCloseChoiceError] = useState<string | null>(null);

  useEffect(() => {
    if (!isTauri() || IS_WEB_MODE || !("__TAURI_INTERNALS__" in window)) return;
    let unlisten: (() => void) | undefined;
    void listen("desktop-close-requested", () => {
      setCloseChoiceError(null);
      setCloseChoiceSaving(false);
      setCloseChoiceOpen(true);
    }).then((stopListening) => { if (unmounted) stopListening(); else unlisten = stopListening; });
    let unmounted = false;
    return () => { unmounted = true; unlisten?.(); };
  }, []);

  async function chooseCloseBehavior(behavior: "minimize_to_tray" | "quit") {
    setCloseChoiceSaving(true);
    setCloseChoiceError(null);
    try {
      await invoke("set_close_behavior", { behavior });
      setCloseChoiceSaving(false);
      setCloseChoiceOpen(false);
      if (behavior === "minimize_to_tray") await getCurrentWindow().minimize();
      else await getCurrentWindow().close();
    } catch (reason) {
      setCloseChoiceError((reason as Error).message);
      setCloseChoiceSaving(false);
    }
  }
  const [state, dispatch] = useReducer(appReducer, null, createInitialState);
  const [unreadRunReminders, setUnreadRunReminders] = useState<UnreadRunReminder[]>(() => (
    IS_WEB_MODE ? [] : readUnreadRunReminders(window.localStorage)
  ));
  const completedRunReminderIdsRef = useRef(new Set<string>());
  const [workspaceInitialized, setWorkspaceInitialized] = useState(!IS_WEB_MODE);
  const [settingsSection, setSettingsSection] = useState<SettingsSection>(IS_WEB_MODE ? "account" : "models");
  const [systemTheme, setSystemTheme] = useState<"dark" | "light">(() => typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const [viewportWidth, setViewportWidth] = useState(() => typeof window === "undefined" ? DESKTOP_LAYOUT_FALLBACK_WIDTH : window.innerWidth);
  const [layoutPrefs, setLayoutPrefs] = useState<ShellLayoutPrefs>(readLayoutPrefs);
  const [filePreviewAutoExpanded, setFilePreviewAutoExpanded] = useState(false);
  const [previewMaximized, setPreviewMaximized] = useState(false);
  const [decidingApprovalId, setDecidingApprovalId] = useState<string | null>(null);
  const [pendingProjectDeletion, setPendingProjectDeletion] = useState<Project | null>(null);
  const [pendingProjectArchive, setPendingProjectArchive] = useState<Project | null>(null);
  const [pendingProjectRemoval, setPendingProjectRemoval] = useState<Project | null>(null);
  const [createProjectDialogOpen, setCreateProjectDialogOpen] = useState(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const [projectNavigationPending, setProjectNavigationPending] = useState(false);
  const focusReadTimerRef = useRef<number | null>(null);
  const selectedConversationViewRef = useRef<{ conversationId: string | null; settingsOpen: boolean }>({ conversationId: null, settingsOpen: false });
  const runCompletionVoiceReminderEnabledRef = useRef(true);
  const runCompletionVoiceReminderTextsRef = useRef<RunCompletionVoiceReminderTexts>({
    zh: DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH,
    en: DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN,
  });
  selectedConversationViewRef.current = {
    conversationId: state.conversation?.conversation.id === state.selectedConversationId ? state.selectedConversationId : null,
    settingsOpen: state.showSettings,
  };

  useEffect(() => {
    if (IS_WEB_MODE) return;
    let disposed = false;
    let receivedSettingsUpdate = false;
    const applySettings = (enabled: boolean) => { runCompletionVoiceReminderEnabledRef.current = enabled; };
    const applyReminderTexts = (settings: { run_completion_voice_reminder_text_zh?: string; run_completion_voice_reminder_text_en?: string }) => {
      runCompletionVoiceReminderTextsRef.current = {
        zh: settings.run_completion_voice_reminder_text_zh || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH,
        en: settings.run_completion_voice_reminder_text_en || DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN,
      };
    };
    const handleSettingsUpdated = (event: Event) => {
      const detail = (event as CustomEvent<{
        enable_run_completion_voice_reminder?: boolean;
        run_completion_voice_reminder_text_zh?: string;
        run_completion_voice_reminder_text_en?: string;
      }>).detail;
      receivedSettingsUpdate = true;
      if (typeof detail?.enable_run_completion_voice_reminder === "boolean") {
        applySettings(detail.enable_run_completion_voice_reminder);
      }
      if (detail) applyReminderTexts(detail);
    };
    window.addEventListener("application-settings-updated", handleSettingsUpdated);
    void api.applicationSettings().then((settings) => {
      if (!disposed && !receivedSettingsUpdate) {
        applySettings(settings.enable_run_completion_voice_reminder ?? true);
        applyReminderTexts(settings);
      }
    }).catch(() => undefined);
    return () => {
      disposed = true;
      window.removeEventListener("application-settings-updated", handleSettingsUpdated);
    };
  }, []);
  const unreadRunCounts = useMemo(() => unreadRunCountsByConversation(unreadRunReminders), [unreadRunReminders]);
  const unreadRunStatuses = useMemo(() => latestRunReminderByConversation(unreadRunReminders), [unreadRunReminders]);
  const unreadRunCount = unreadRunReminders.length;

  useEffect(() => {
    if (IS_WEB_MODE) return;
    try {
      window.localStorage.setItem(RUN_REMINDERS_STORAGE_KEY, JSON.stringify(unreadRunReminders));
    } catch {
      // The in-memory reminder still works when local storage is unavailable.
    }
  }, [unreadRunReminders]);

  useEffect(() => {
    if (IS_WEB_MODE || !isTauri() || !("__TAURI_INTERNALS__" in window)) return;
    const windowHandle = getCurrentWindow();
    if (navigator.platform.toLowerCase().includes("mac")) {
      let current = true;
      const label = taskbarReminderLabel(unreadRunCount);
      void (async () => {
        if (label === "…") {
          await windowHandle.setBadgeCount(undefined).catch(() => undefined);
          if (current) await windowHandle.setBadgeLabel(label).catch(() => undefined);
        } else {
          await windowHandle.setBadgeLabel(undefined).catch(() => undefined);
          if (current) await windowHandle.setBadgeCount(label ? Number(label) : undefined).catch(() => undefined);
        }
      })();
      return () => { current = false; };
    }
    if (!navigator.platform.toLowerCase().includes("win")) return;
    if (unreadRunCount === 0) {
      void windowHandle.setOverlayIcon(undefined).catch(() => undefined);
      return;
    }

    let disposed = false;
    const canvas = document.createElement("canvas");
    canvas.width = 32;
    canvas.height = 32;
    const context = canvas.getContext("2d");
    if (!context) return;
    context.beginPath();
    context.arc(16, 16, 15, 0, Math.PI * 2);
    context.fillStyle = "#c43d32";
    context.fill();
    context.lineWidth = 2;
    context.strokeStyle = "#ffffff";
    context.stroke();
    const label = taskbarReminderLabel(unreadRunCount);
    if (!label) return;
    context.fillStyle = "#ffffff";
    context.font = `700 ${label === "…" ? 18 : label.length > 1 ? 13 : 18}px Arial, sans-serif`;
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText(label, 16, 17);
    void new Promise<Uint8Array | undefined>((resolve) => {
      canvas.toBlob((blob) => {
        if (!blob) return resolve(undefined);
        void blob.arrayBuffer().then((buffer) => resolve(new Uint8Array(buffer)));
      }, "image/png");
    }).then((icon) => {
      if (!disposed && icon) return windowHandle.setOverlayIcon(icon);
      return undefined;
    }).catch((error) => console.error("Unable to update the Windows taskbar reminder icon", error));
    return () => { disposed = true; };
  }, [unreadRunCount]);

  const markConversationRunRemindersRead = useCallback((conversationId: string) => {
    setUnreadRunReminders((current) => clearConversationRunReminders(current, conversationId));
  }, []);
  const clearAllRunReminders = useCallback(() => {
    setUnreadRunReminders([]);
    if (IS_WEB_MODE) return;
    try {
      window.localStorage.setItem(RUN_REMINDERS_STORAGE_KEY, "[]");
    } catch {
      // The in-memory reminder still clears when local storage is unavailable.
    }
  }, []);

  useEffect(() => {
    const visibleConversation = selectedConversationViewRef.current;
    if (!visibleConversation.settingsOpen
      && visibleConversation.conversationId
      && document.visibilityState === "visible"
      && document.hasFocus()) {
      markConversationRunRemindersRead(visibleConversation.conversationId);
    }
  }, [state.selectedConversationId, state.conversation?.conversation.id, state.showSettings, markConversationRunRemindersRead]);

  useEffect(() => {
    if (IS_WEB_MODE) return;
    const deferVisibleConversationRead = () => {
      if (focusReadTimerRef.current !== null) window.clearTimeout(focusReadTimerRef.current);
      focusReadTimerRef.current = window.setTimeout(() => {
        focusReadTimerRef.current = null;
        const visibleConversation = selectedConversationViewRef.current;
        if (document.visibilityState === "visible"
          && document.hasFocus()
          && !visibleConversation.settingsOpen
          && visibleConversation.conversationId) {
          markConversationRunRemindersRead(visibleConversation.conversationId);
        }
      }, 200);
    };
    const cancelDeferredRead = () => {
      if (focusReadTimerRef.current === null) return;
      window.clearTimeout(focusReadTimerRef.current);
      focusReadTimerRef.current = null;
    };
    const markVisibleConversationRead = () => {
      cancelDeferredRead();
      deferVisibleConversationRead();
    };
    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") deferVisibleConversationRead();
      else cancelDeferredRead();
    };
    window.addEventListener("focus", markVisibleConversationRead);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      cancelDeferredRead();
      window.removeEventListener("focus", markVisibleConversationRead);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [markConversationRunRemindersRead]);

  const onRunFinished = useCallback((conversationId: string, runId: string, status: string) => {
    if (status !== "succeeded" && status !== "failed" && status !== "interrupted") return;
    if (completedRunReminderIdsRef.current.has(runId)) return;
    completedRunReminderIdsRef.current.add(runId);
    const currentView = selectedConversationViewRef.current;
    const isForeground = currentView.conversationId === conversationId
      && !currentView.settingsOpen
      && document.visibilityState === "visible"
      && document.hasFocus();
    if (isForeground) return;
    setUnreadRunReminders((current) => addUnreadRunReminder(current, {
      conversationId,
      runId,
      status: status as RunReminderStatus,
    }));
    if (!IS_WEB_MODE && isTauri() && "__TAURI_INTERNALS__" in window && runCompletionVoiceReminderEnabledRef.current) {
      speakRunCompletion(status as RunReminderStatus, locale, runCompletionVoiceReminderTextsRef.current);
    }
  }, [locale]);
  const reconcileScheduledRunReminders = useCallback(async (disconnectedAt: number) => {
    if (IS_WEB_MODE) return;
    try {
      const schedules = await api.schedules();
      const recentRuns = await Promise.all(schedules.map(async (schedule) => {
        const runs = await api.scheduleRuns(schedule.id, 1);
        return { schedule, run: runs[0] };
      }));
      for (const { schedule, run } of recentRuns) {
        if (!run || !run.finished_at || !["succeeded", "failed", "interrupted"].includes(run.status)) continue;
        const finishedAt = Date.parse(run.finished_at);
        if (Number.isFinite(finishedAt) && finishedAt >= disconnectedAt) onRunFinished(schedule.conversation_id, run.id, run.status);
      }
    } catch {
      // A reconnect reconciliation is best effort. The next runtime event or reconnect retries it.
    }
  }, [onRunFinished]);

  useEffect(() => {
    if (IS_WEB_MODE) return;
    let hasConnected = false;
    let disconnectedAt = 0;
    return subscribeRuntimeEventStatus((status) => {
      if (status === "connected") {
        if (hasConnected && disconnectedAt) {
          const since = disconnectedAt;
          disconnectedAt = 0;
          void reconcileScheduledRunReminders(since);
        }
        hasConnected = true;
        return;
      }
      if (hasConnected && !disconnectedAt) disconnectedAt = Date.now();
    });
  }, [reconcileScheduledRunReminders]);
  const projectNavigationRequestRef = useRef(0);
  const [conversationTransition, setConversationTransition] = useState<{
    project: Project | null;
    detail: Detail;
    targetId: string;
  } | null>(null);
  const conversationTransitionRef = useRef(conversationTransition);
  conversationTransitionRef.current = conversationTransition;
  const [composerSessionStates, setComposerSessionStates] = useState<Record<string, ComposerSessionState>>({});
  const [draftConversationProjectId, setDraftConversationProjectId] = useState<string | null>(null);
  const [draftModelSelections, setDraftModelSelections] = useState<Record<string, { profileId: string; modelId: string | null }>>({});
  // Which MCP servers the user declared as image-capable, so the composer and the
  // preview rail agree on whether an image could reach one at all.
  const [mcpServers, setMcpServers] = useState<McpServerDescriptor[]>([]);
  const [mcpCatalogRevision, setMcpCatalogRevision] = useState(0);
  const [messageImagePreview, setMessageImagePreview] = useState<(MessageImagePreview & { conversationId: string }) | null>(null);
  const [imagePreviewMode, setImagePreviewMode] = useState<ImagePreviewMode>(readImagePreviewMode);
  const [imagePreviewDialog, setImagePreviewDialog] = useState<({ conversationId: string; attachment: MessageAttachment } | { conversationId: string; projectImage: { projectId: string; path: string; name: string } }) | null>(null);
  const [previewOpenRequest, setPreviewOpenRequest] = useState<(PreviewOpenRequest & { conversationId: string }) | null>(null);
  const [resourceRevealRequest, setResourceRevealRequest] = useState<{ projectId: string; path: string; requestId: string } | null>(null);
  const [canvasActionRequest, setCanvasActionRequest] = useState<CanvasActionRequest | null>(null);
  const [runtimeReady, setRuntimeReady] = useState(false);
  const [startupComplete, setStartupComplete] = useState(false);
  const [startupError, setStartupError] = useState<string | null>(null);
  const [modelSetupPromptOpen, setModelSetupPromptOpen] = useState(false);
  const [imBindingsByConversation, setImBindingsByConversation] = useState<Record<string, ImBinding[]>>({});
  const [imConfigured, setImConfigured] = useState(false);
  const imBindingRevisionsRef = useRef<Record<string, number>>({});
  // A scheduled task opened from a project's menu (create), a chat's menu (create in that
  // chat, or view/edit the task it already has).
  const [scheduleDialog, setScheduleDialog] = useState<{ project: Project; schedule: Schedule | null; conversation: { id: string; title: string } | null } | null>(null);
  const scheduleIndex = useScheduleIndex(state.showSettings);
  const schedulesByConversation = scheduleIndex.byConversation;
  const selectedConversationHasSchedule = Boolean(state.selectedConversationId && schedulesByConversation.has(state.selectedConversationId));
  const conversationDragOverlayRootRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectedConversationDetailRef = useRef(state.conversation);
  selectedConversationDetailRef.current = state.conversation;
  const workspaceEventQueueRef = useRef(Promise.resolve());
  const workspaceRef = useRef<ReturnType<typeof useWorkspaceNavigation> | null>(null);
  const selectConversationRef = useRef<((id: string, owner?: Project) => Promise<void>) | null>(null);
  const selectionRequestIdRef = useRef(0);
  const selectionIntentRef = useRef(0);
  const pendingConversationResultsRef = useRef<Map<string, PendingConversationResult[]>>(new Map());
  const conversationStateRef = useRef<"active" | "archived">("active");

  function clearConversationTransition() {
    conversationTransitionRef.current = null;
    setConversationTransition(null);
  }
  const watchedRunIdsRef = useRef(new Set<string>());
  const [activeProjectDragId, setActiveProjectDragId] = useReducer((_: string | null, value: string | null) => value, null);
  const [activeConversationDrag, setActiveConversationDrag] = useReducer((_: { projectId: string; conversationId: string } | null, value: { projectId: string; conversationId: string } | null) => value, null);
  const pendingDraftConversationEventsRef = useRef<{ projectId: string; events: RuntimeRunEvent[] } | null>(null);
  // The backend's created event can arrive after sendComposerMessage clears its in-flight flag.
  const localDraftConversationIdsRef = useRef(new Set<string>());
  const projectListStateRef = useRef(state.projectListState);
  const projectListRequestIdRef = useRef(0);
  const catalogRequestVersionRef = useRef(0);
  const projectOrderQueuesRef = useRef(new Map<ProjectListState, LatestOrderWriteQueue<Project[]>>());
  const conversationOrderQueuesRef = useRef(new Map<string, LatestOrderWriteQueue<Conversation[]>>());
  const resolvedTheme = state.theme === "system" ? systemTheme : state.theme;
  const activePreviewWorkspaceKey = previewWorkspaceKey(state.project?.id, state.selectedConversationId);
  const activePreviewWorkspaceKeyRef = useRef(activePreviewWorkspaceKey);
  activePreviewWorkspaceKeyRef.current = activePreviewWorkspaceKey;
  const previewOpen = Boolean(activePreviewWorkspaceKey && state.previewOpenByWorkspace[activePreviewWorkspaceKey]);
  const [attachmentsOpen, setAttachmentsOpen] = useState(false);
  const [attachmentChoices, setAttachmentChoices] = useState<{ conversationId: string; ids: string[] } | null>(null);
  const previewOccluded = Boolean(attachmentsOpen || state.showSettings || state.pendingDeletion || pendingProjectDeletion || pendingProjectArchive || pendingProjectRemoval || scheduleDialog || activeProjectDragId || activeConversationDrag);
  const startupUpdate = useStartupUpdateCheck();
  const updateReady = useUpdateReadyReload();
  const [updateRestartError, setUpdateRestartError] = useState<string | null>(null);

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
  workspaceRef.current = workspace;

  useWorkspaceSync(runtimeReady ? (IS_WEB_MODE ? webAccount?.id || null : "desktop") : null,
    JSON.stringify([state.projectListState, state.conversationListState, [...state.expandedProjectIds], state.project?.id, state.selectedConversationId, state.isLoadingConversation]), async (current) => {
      const snapshot = await readWorkspaceSnapshot(state.projectListState, state.conversationListState, [...state.expandedProjectIds], state.project?.id, state.selectedConversationId || undefined);
      if (!current()) return;
      dispatch({ type: "SET", key: "projects", value: snapshot.projects });
      if (state.project && (!snapshot.project || (!state.project.archived && snapshot.project.archived) || (!state.project.removed && snapshot.project.removed))) {
        selectedConversationIdRef.current = null; selectionRequestIdRef.current++; selectionIntentRef.current++;
        clearConversationTransition();
        dispatch({ type: "CLEAR_WORKSPACE" });
        dispatch({ type: "SET", key: "notice", value: t("chat.syncedProjectUnavailable") });
        return;
      }
      if (snapshot.project) dispatch({ type: "SET", key: "project", value: snapshot.project });
      for (const [id, items] of Object.entries(snapshot.lists)) dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId: id, stateFilter: state.conversationListState, items });
      if (state.conversation && !state.isLoadingConversation) {
        const updated = snapshot.conversation;
        if (!updated || (state.conversation.conversation.lifecycle_state === "active" && updated.lifecycle_state !== "active")) {
          selectedConversationIdRef.current = null; selectionRequestIdRef.current++; selectionIntentRef.current++;
          clearConversationTransition();
          dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: state.conversation.conversation.id });
          dispatch({ type: "SET", key: "notice", value: t("chat.syncedConversationUnavailable") });
        } else {
          dispatch({ type: "SET_CONVERSATION", value: null, transform: (existing) => existing.conversation.id === updated.id ? { ...existing, conversation: { ...existing.conversation, title: updated.title, lifecycle_state: updated.lifecycle_state } } : existing });
        }
      }
    });

  async function openLocalProject() {
    selectionIntentRef.current += 1;
    clearConversationTransition();
    const openedProject = await workspace.openProject();
    if (openedProject) setDraftConversationProjectId(openedProject.id);
  }

  function requestOpenProject() {
    if (IS_WEB_MODE) setCreateProjectDialogOpen(true);
    else void openLocalProject();
  }

  async function createWebProject(name: string) {
    selectionIntentRef.current += 1;
    clearConversationTransition();
    setCreatingProject(true);
    const requestId = ++projectNavigationRequestRef.current;
    setProjectNavigationPending(true);
    try {
      const openedProject = await workspace.openProject(name);
      if (openedProject) setDraftConversationProjectId(openedProject.id);
      setCreateProjectDialogOpen(false);
    } finally {
      setCreatingProject(false);
      if (projectNavigationRequestRef.current === requestId) setProjectNavigationPending(false);
    }
  }

  useEffect(() => {
    const onExternalProjectVisibilityChange = (event: Event) => {
      const visible = (event as CustomEvent<{ visible?: boolean }>).detail?.visible === true;
      void (async () => {
        try {
          const projects = await api.projects(projectListStateRef.current);
          dispatch({ type: "SET", key: "projects", value: projects });
          const currentProjectId = state.project?.id;
          if (!visible && currentProjectId) {
            const [activeProjects, archivedProjects, removedProjects] = await Promise.all([
              api.projects("active"), api.projects("archived"), api.projects("removed"),
            ]);
            const stillVisible = [...activeProjects, ...archivedProjects, ...removedProjects].some((project) => project.id === currentProjectId);
            if (!stillVisible) {
              selectedConversationIdRef.current = null;
              selectionRequestIdRef.current += 1;
              selectionIntentRef.current += 1;
              clearConversationTransition();
              dispatch({ type: "CLEAR_WORKSPACE" });
            }
          }
        } catch (error) {
          dispatch({ type: "SET", key: "notice", value: (error as Error).message });
        }
      })();
    };
    window.addEventListener("hyperagent:external-project-visibility-change", onExternalProjectVisibilityChange);
    return () => window.removeEventListener("hyperagent:external-project-visibility-change", onExternalProjectVisibilityChange);
  }, [state.project?.id]);

  const imBindingConversationIds = useMemo(
    () => [...new Set(Object.values(state.conversationLists).flatMap((lists) => Object.values(lists).flatMap((items) => (items || []).map((item) => item.id))))].sort(),
    [state.conversationLists],
  );

  useEffect(() => {
    if (IS_WEB_MODE) {
      setImConfigured(false);
      return;
    }
    if (state.showSettings) {
      setImConfigured(false);
      return;
    }
    if (!runtimeReady) return;
    let active = true;
    void api.imChannels().then(({ channels }) => {
      if (active) setImConfigured(channels.some((channel) => channel.enabled && channel.app_secret_configured));
    }).catch(() => {
      if (active) setImConfigured(false);
    });
    return () => { active = false; };
  }, [runtimeReady, state.showSettings]);

  useEffect(() => {
    if (IS_WEB_MODE) return;
    let active = true;
    void api.imBindingsMany(imBindingConversationIds).then((snapshots) => {
      if (!active) return;
      setImBindingsByConversation((current) => {
        const next = { ...current };
        for (const snapshot of snapshots) {
          if (snapshot.revision < (imBindingRevisionsRef.current[snapshot.conversation_id] ?? -1)) continue;
          imBindingRevisionsRef.current[snapshot.conversation_id] = snapshot.revision;
          next[snapshot.conversation_id] = snapshot.bindings;
        }
        return next;
      });
    }).catch(() => {
      if (active) setImBindingsByConversation({});
    });
    return () => { active = false; };
  }, [imBindingConversationIds.join(",")]);

  const refreshImBindings = useCallback(async (conversationIds: string[]) => {
    if (IS_WEB_MODE) return;
    const snapshots = await api.imBindingsMany(conversationIds);
    setImBindingsByConversation((current) => {
      const next = { ...current };
      for (const snapshot of snapshots) {
        if (snapshot.revision < (imBindingRevisionsRef.current[snapshot.conversation_id] ?? -1)) continue;
        imBindingRevisionsRef.current[snapshot.conversation_id] = snapshot.revision;
        next[snapshot.conversation_id] = snapshot.bindings;
      }
      return next;
    });
  }, []);

  useEffect(() => {
    if (IS_WEB_MODE) return;
    return subscribeImEvents((event) => {
      if (!event) {
        imBindingRevisionsRef.current = {};
        void refreshImBindings(imBindingConversationIds).catch(() => undefined);
        return;
      }
      if (event.snapshot.revision < (imBindingRevisionsRef.current[event.conversation_id] ?? -1)) return;
      imBindingRevisionsRef.current[event.conversation_id] = event.snapshot.revision;
      setImBindingsByConversation((current) => ({ ...current, [event.conversation_id]: event.snapshot.bindings }));
    });
  }, [imBindingConversationIds.join(","), refreshImBindings]);

  function toggleTheme() {
    dispatch({ type: "SET_THEME", value: resolvedTheme === "dark" ? "light" : "dark" });
  }

  const isArchivedConversation = state.conversation?.conversation.lifecycle_state === "archived";
  const selectedConversationActiveRunId = state.conversation && state.conversation.conversation.id === state.selectedConversationId
    ? state.activeRunIdsByConversation[state.conversation.conversation.id] || activeRunId(state.conversation.runs)
    : null;
  const currentRun = state.conversation && selectedConversationActiveRunId
    ? state.conversation.runs.find((run) => run.id === selectedConversationActiveRunId) || activeRun(state.conversation.runs)
    : null;
  const isSelectedConversationRunning = Boolean(
    state.conversation
      && state.conversation.conversation.id === state.selectedConversationId
      && (selectedConversationActiveRunId || state.conversation.conversation.active_run_status || state.runningConversationIds.has(state.conversation.conversation.id)),
  );
  const isCancellingSelectedRun = Boolean(selectedConversationActiveRunId && state.cancellingRunIds.has(selectedConversationActiveRunId));
  // A session the reader has not touched yet starts from the configured defaults.
  const defaultComposerSessionState = useMemo<ComposerSessionState>(
    () => ({ ...EMPTY_COMPOSER_SESSION_STATE, ...state.webCapabilityDefaults }),
    [state.webCapabilityDefaults],
  );
  const isProjectDraft = Boolean(state.project && draftConversationProjectId === state.project.id);
  const transitionDisplay = conversationTransition && state.conversation?.conversation.id !== conversationTransition.targetId
    ? conversationTransition
    : null;
  const workbenchDetail = transitionDisplay?.detail ?? state.conversation;
  const workbenchProject = transitionDisplay?.project ?? state.project;
  const draftComposerSessionKey = isProjectDraft && state.project ? `draft:${state.project.id}` : null;
  const composerSessionState = state.conversation
    ? composerSessionStates[state.conversation.conversation.id] || defaultComposerSessionState
    : draftComposerSessionKey
      ? composerSessionStates[draftComposerSessionKey] || defaultComposerSessionState
      : defaultComposerSessionState;

  // Settings may change MCP eligibility through forms, JSON, or deletion.
  // Drop the old gate while settings is open and reload before trusting it again.
  useEffect(() => {
    const projectId = state.project?.id;
    setMcpServers([]);
    if (!projectId || state.showSettings) return;
    let cancelled = false;
    void api.availableMcpServers(projectId)
      .then((catalog) => { if (!cancelled) setMcpServers(catalog.servers); })
      .catch(() => { if (!cancelled) setMcpServers([]); });
    return () => { cancelled = true; };
  }, [state.project?.id, state.showSettings, mcpCatalogRevision]);

  function updateComposerSessionState(updater: (current: ComposerSessionState) => ComposerSessionState) {
    const sessionKey = state.conversation?.conversation.id || draftComposerSessionKey;
    if (!sessionKey) return;
    setComposerSessionStates((current) => ({
      ...current,
      // Seed from the same defaults the reader is looking at. An empty seed would
      // drop the configured web capabilities the moment the first keystroke
      // materialized the session state.
      [sessionKey]: updater(current[sessionKey] || defaultComposerSessionState),
    }));
  }

  function transferDraftComposerState(projectId: string, conversationId: string) {
    setComposerSessionStates((current) => {
      const draftKey = `draft:${projectId}`;
      const draftState = current[draftKey] || defaultComposerSessionState;
      const conversationState = { ...draftState, permissionPreset: undefined };
      return { ...current, [conversationId]: conversationState };
    });
  }

  const shellLayout = useMemo(() => {
    const layout = clampLayoutPrefs(layoutPrefs, viewportWidth, previewOpen);
    if (!filePreviewAutoExpanded || previewMaximized || viewportWidth <= 860) return layout;
    const previewWidth = Math.max(layout.previewWidth, Math.round(viewportWidth * 0.45));
    return clampLayoutPrefs({ ...layout, previewWidth }, viewportWidth, previewOpen);
  }, [filePreviewAutoExpanded, layoutPrefs, previewMaximized, previewOpen, viewportWidth]);

  function toggleSidebarCollapse() {
    setLayoutPrefs((current) => ({ ...current, sidebarCollapsed: !current.sidebarCollapsed }));
  }

  function togglePreviewMaximized() {
    if (!previewOpen) return;
    setPreviewMaximized((current) => !current);
  }

  function expandPreviewForFile() {
    if (activePreviewWorkspaceKey) {
      dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: true });
    }
    if (previewMaximized || viewportWidth <= 860) return;
    setFilePreviewAutoExpanded(true);
  }

  const clearFilePreviewAutoExpansion = useCallback((hasOtherTabs: boolean) => {
    setFilePreviewAutoExpanded(false);
    if (hasOtherTabs) return;
    setLayoutPrefs((current) => current.previewWidth === DEFAULT_PREVIEW_WIDTH
      ? current
      : { ...current, previewWidth: DEFAULT_PREVIEW_WIDTH });
  }, []);

  function previewMessageImage(attachment: MessageAttachment) {
    if (attachment.kind === "file") {
      if (IS_WEB_MODE) {
        window.open(attachmentOpenUrl(attachment), "_blank", "noopener,noreferrer");
        return;
      }
      void api.openAttachmentExternally(attachment.id).catch((error) => {
        dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      });
      return;
    }
    const conversationId = state.conversation?.conversation.id;
    if (!conversationId || !activePreviewWorkspaceKey) return;
    if (imagePreviewMode === "modal" && (attachment.kind === "image" || attachment.media_type.startsWith("image/"))) {
      setImagePreviewDialog({ conversationId, attachment });
      return;
    }
    dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: true });
    setMessageImagePreview({
      id: attachment.id,
      name: attachment.original_name,
      url: api.attachmentBlobUrl(attachment.id),
      requestId: crypto.randomUUID(),
      conversationId,
    });
  }

  // Stable identities keep the memoized message rows from re-rendering on every app render;
  // the freshest closures are read through refs when a message is actually used.
  const previewMessageImageRef = useRef(previewMessageImage);
  previewMessageImageRef.current = previewMessageImage;
  const previewMessageImageStable = useCallback(
    (attachment: MessageAttachment) => previewMessageImageRef.current(attachment),
    [],
  );

  function openMessageReference(reference: ChatReference, anchor?: ChatReferenceAnchor) {
    const detail = state.conversation;
    if (!detail || !activePreviewWorkspaceKey) return;
    const conversationId = detail.conversation.id;
    if (reference.kind === "url") {
      dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: true });
      setPreviewOpenRequest({ kind: "web", url: reference.value, requestId: crypto.randomUUID(), conversationId });
      return;
    }
    if (IS_WEB_MODE && !/[\\/]/.test(reference.value)) {
      const name = reference.value.toLocaleLowerCase();
      const matches = new Map<string, MessageAttachment>();
      for (const message of detail.messages) {
        for (const attachment of message.attachments || []) {
          if (attachment.original_name.toLocaleLowerCase() === name) matches.set(attachment.id, attachment);
        }
      }
      if (matches.size === 1) {
        const attachment = matches.values().next().value!;
        if (imagePreviewMode === "modal" && (attachment.kind === "image" || attachment.media_type.startsWith("image/"))) {
          setImagePreviewDialog({ conversationId, attachment });
          return;
        }
        window.open(attachmentOpenUrl(attachment), "_blank", "noopener,noreferrer");
        return;
      }
      if (matches.size > 1) {
        setAttachmentChoices({ conversationId, ids: [...matches.keys()] });
        return;
      }
    }
    const project = state.project;
    if (imagePreviewMode === "modal" && project && resourceKind(reference.value) === "image") {
      const path = chatPreviewPathCandidates(reference.value, project.canonical_path)
        .find((candidate) => candidate !== "." && !isAbsoluteChatPath(candidate))
        ?? reference.value;
      const name = path.split(/[\\/]/).filter(Boolean).at(-1) || path;
      setImagePreviewDialog({ conversationId, projectImage: { projectId: project.id, path, name } });
      return;
    }
    // The project root has no preview of its own, so it opens in the file manager
    // instead of the rail: one effect, not an empty tab plus an external window.
    if (project && isProjectRootChatPath(reference.value, project.canonical_path)) {
      void api.openProjectDirectory(project.id).catch((error: unknown) => {
        dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      });
      return;
    }
    setPreviewOpenRequest({ kind: "path", path: reference.value, requestId: crypto.randomUUID(), conversationId, anchor });
  }

  // A stable identity keeps the memoized message bodies from re-rendering (and re-parsing
  // their markdown) on every unrelated app render; the latest closure is read at call time.
  const openMessageReferenceRef = useRef(openMessageReference);
  openMessageReferenceRef.current = openMessageReference;
  const openMessageReferenceStable = useCallback(
    (reference: ChatReference, anchor?: ChatReferenceAnchor) => void openMessageReferenceRef.current(reference, anchor),
    [],
  );

  function beginPaneResize(target: PaneResizeTarget) {
    return (event: ReactPointerEvent<HTMLElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const startX = event.clientX;
      const persistedLayout = clampLayoutPrefs(layoutPrefs, viewportWidth, previewOpen);
      const startLayout = target === "sidebar" && filePreviewAutoExpanded
        ? { ...shellLayout, previewWidth: persistedLayout.previewWidth }
        : shellLayout;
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
        if (target === "preview") setFilePreviewAutoExpanded(false);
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
      const persistedLayout = clampLayoutPrefs(layoutPrefs, viewportWidth, previewOpen);
      const currentLayout = target === "sidebar" && filePreviewAutoExpanded
        ? { ...shellLayout, previewWidth: persistedLayout.previewWidth }
        : shellLayout;
      const nextLayout = target === "sidebar"
        ? { ...currentLayout, sidebarWidth: currentLayout.sidebarWidth + (event.key === "ArrowLeft" ? -delta : delta) }
        : { ...currentLayout, previewWidth: currentLayout.previewWidth + (event.key === "ArrowLeft" ? delta : -delta) };
      if (target === "preview") setFilePreviewAutoExpanded(false);
      setLayoutPrefs(clampLayoutPrefs(nextLayout, viewportWidth, previewOpen));
    };
  }

  function closeSettings() {
    shouldFollowTranscriptRef.current = true;
    dispatch({ type: "SET", key: "showSettings", value: false });
    // A task created in Settings adds a chat, so the lists on screen catch up with it.
    for (const projectId of state.expandedProjectIds) {
      if (state.conversationLists[projectId]) void workspace.refreshConversationList(projectId, state.conversationListState);
    }
  }

  async function logoutWebAccount() {
    try {
      await api.webAuth.logout();
      onWebAccountChange?.(null);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  /** The row marker's menu entry: show the task that drives this chat, in place. */
  function openConversationSchedule(item: Conversation) {
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    const schedule = schedulesByConversation.get(item.id);
    if (!schedule) return;
    const owner = state.projects.find((candidate) => candidate.id === schedule.project_id) ?? state.project;
    if (!owner) return;
    setScheduleDialog({ project: owner, schedule, conversation: null });
  }

  async function openConversationImBindings(item: Conversation, owner: Project) {
    if (IS_WEB_MODE) return;
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    await selectConversation(item.id, owner);
    window.requestAnimationFrame(() => {
      const panel = [...document.querySelectorAll<HTMLElement>("[data-im-bindings-panel]")]
        .find((candidate) => candidate.dataset.imBindingsPanel === item.id);
      panel?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      panel?.focus({ preventScroll: true });
    });
  }

  /** The other menu entry: give this chat a task, without leaving the chat list. */
  function addConversationSchedule(item: Conversation) {
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    if (schedulesByConversation.has(item.id)) return;
    const owner = state.projects.find((candidate) => candidate.id === item.project_id) ?? state.project;
    if (!owner) return;
    setScheduleDialog({ project: owner, schedule: null, conversation: { id: item.id, title: item.title } });
  }

  /** The row marker itself: turn the task on or off without leaving the chat list. */
  async function toggleConversationSchedule(_item: Conversation, schedule: Schedule) {
    try {
      await scheduleIndex.toggleEnabled(schedule);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  function applyConversationUpdate(updated: Conversation) {
    dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item) });
    dispatch({ type: "PATCH_CACHED_CONVERSATION", value: updated });
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === updated.id ? { ...current, conversation: { ...current.conversation, ...updated } } : current });
  }

  useEffect(() => { void bootstrap(); }, []);

  // Web grants are changed by an administrator in another session. Refresh the
  // model catalog when the workspace becomes visible so a newly granted model
  // is available without restarting the backend or reloading the whole app.
  useEffect(() => {
    if (!IS_WEB_MODE || !webAccount) return;
    const refreshOnFocus = () => { void refreshProfiles().catch(() => undefined); };
    window.addEventListener("focus", refreshOnFocus);
    document.addEventListener("visibilitychange", refreshOnFocus);
    return () => {
      window.removeEventListener("focus", refreshOnFocus);
      document.removeEventListener("visibilitychange", refreshOnFocus);
    };
  }, [webAccount]);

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
    try {
      window.localStorage.setItem(CHAT_DENSITY_STORAGE_KEY, state.chatDensity);
    } catch {
      // localStorage is unavailable in some test or private contexts.
    }
  }, [state.chatDensity]);

  useEffect(() => {
    try {
      window.localStorage.setItem(IMAGE_PREVIEW_MODE_STORAGE_KEY, imagePreviewMode);
    } catch {
      // localStorage is unavailable in some test or private contexts.
    }
  }, [imagePreviewMode]);

  useEffect(() => {
    const conversationId = state.conversation?.conversation.id ?? null;
    setImagePreviewDialog((current) => current && current.conversationId !== conversationId ? null : current);
  }, [state.conversation?.conversation.id]);

  useEffect(() => {
    writeWebCapabilityDefaults(window.localStorage, state.webCapabilityDefaults);
  }, [state.webCapabilityDefaults]);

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

  async function bootstrap() {
    setStartupError(null);
    try {
      if (isTauri()) await api.waitForRuntime();
      const [savedProjects, savedProfiles] = await Promise.all([api.projects(), api.profiles()]);
      dispatch({ type: "SET", key: "projects", value: savedProjects });
      dispatch({ type: "SET", key: "profiles", value: savedProfiles });
      setRuntimeReady(true);
      if (savedProfiles.length === 0 && (!IS_WEB_MODE || webAccount?.role === "admin")) {
        setModelSetupPromptOpen(true);
      }
      void loadCatalogs(savedProfiles);
      const lastConversation = readLastConversation(webAccount?.id);
      const owner = lastConversation && savedProjects.find((project) => project.id === lastConversation.projectId && !project.archived && !project.removed);
      if (lastConversation && owner) {
        try {
          const conversations = await api.conversations(owner.id, "active");
          const availableConversation = conversations.find((item) => item.id === lastConversation.conversationId && item.project_id === owner.id);
          if (availableConversation) {
            await workspace.expandProject(owner, true, conversations);
            await selectConversation(availableConversation.id, owner);
            setStartupComplete(true);
            return;
          }
        } catch {
          // An unavailable remembered conversation should not block workspace startup.
        }
      }
      const activeProjects = savedProjects.filter((project) => !project.archived && !project.removed);
      if (isTauri() && (!lastConversation || !owner)) {
        const conversationsByProject = await Promise.all(activeProjects.map(async (project) => ({
          project,
          conversations: await api.conversations(project.id, "active"),
        })));
        const latest = conversationsByProject
          .flatMap(({ project, conversations }) => conversations
            .filter((conversation) => conversation.lifecycle_state === "active")
            .map((conversation) => ({ project, conversation })))
          .sort((left, right) => right.conversation.updated_at.localeCompare(left.conversation.updated_at))[0];
        if (latest) {
          await workspace.expandProject(latest.project, true, conversationsByProject.find(({ project }) => project.id === latest.project.id)?.conversations);
          await selectConversation(latest.conversation.id, latest.project);
          setStartupComplete(true);
          return;
        }
      }
      const firstProject = activeProjects[0];
      if (firstProject) await activateProjectDraft(firstProject);
      setStartupComplete(true);
    } catch (error) {
      setStartupError((error as Error).message);
      dispatch({ type: "SET", key: "notice", value: t("chat.localRuntimeUnavailable", { message: (error as Error).message }) });
    } finally {
      if (IS_WEB_MODE) setWorkspaceInitialized(true);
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

  async function refreshPickerModelDirectory(): Promise<ModelDirectorySnapshot> {
    try {
      const profiles = await api.profiles();
      const catalogs = await Promise.all(profiles.map(async (profile) => {
        try {
          return [profile.id, await api.profileModels(profile.id)] as const;
        } catch {
          return [profile.id, { base_url: profile.base_url, models: [], capabilities: [] }] as const;
        }
      }));
      return {
        profiles,
        modelIdsByProfile: Object.fromEntries(catalogs.map(([profileId, catalog]) => [
          profileId,
          [...new Set([catalog.models, catalog.capabilities.map((item) => item.model_id)].flat().filter(Boolean))],
        ])),
      };
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      throw error;
    }
  }

  async function refreshProfiles() {
    const nextProfiles = await api.profiles();
    dispatch({ type: "SET", key: "profiles", value: nextProfiles });
    await loadCatalogs(nextProfiles);
  }

  async function activateProjectDraft(project: Project) {
    selectionIntentRef.current += 1;
    clearConversationTransition();
    const expandedProjectIds = new Set(state.expandedProjectIds);
    expandedProjectIds.add(project.id);
    dispatch({ type: "SET_EXPANDED_PROJECTS", value: expandedProjectIds });
    setDraftConversationProjectId(project.id);
    await workspace.activateProject(project);
    if (viewportWidth <= 570) setLayoutPrefs((current) => current.sidebarCollapsed ? current : { ...current, sidebarCollapsed: true });
  }

  function conversationModelSelection(projectId: string) {
    const draftSelection = draftConversationProjectId === projectId ? draftModelSelections[projectId] : undefined;
    const profile = draftSelection
      ? state.profiles.find((item) => item.id === draftSelection.profileId)
      : undefined;
    const defaultProfile = profile || state.profiles.find((item) => item.is_default) || state.profiles[0];
    const model = draftSelection?.modelId
      || defaultProfile?.model
      || state.catalogs[defaultProfile?.id || ""]?.models[0]
      || null;
    return { profile: defaultProfile, model, hasDraftSelection: Boolean(draftSelection) };
  }

  async function createConversationRecord(projectId: string, firstMessage: string, permissionPreset?: ProjectPermissionPreset) {
    const { profile, model, hasDraftSelection } = conversationModelSelection(projectId);
    const title = conversationTitleFromFirstMessage(firstMessage, t("workspace.defaultChatTitle"));
    const options = {
      title,
      ...(IS_WEB_MODE && !hasDraftSelection ? {} : profile ? { model_profile_id: profile.id, model_id: model } : {}),
      ...(permissionPreset ? { permission_preset: permissionPreset } : {}),
    };
    return api.createConversation(projectId, options);
  }

  async function refreshSelectedConversation(conversationId: string) {
    // Silent refresh: a scheduled task starts its Run in the backend, so an already
    // open chat has to be told about it instead of waiting for the next navigation.
    try {
      const refreshed = await api.conversation(conversationId);
      if (selectedConversationIdRef.current !== conversationId) return;
      const currentActiveRunId = activeRunId(selectedConversationDetailRef.current?.runs ?? []);
      const refreshedActiveRun = currentActiveRunId && refreshed.runs.find((run) => run.id === currentActiveRunId);
      if (IS_WEB_MODE && refreshedActiveRun && ["queued", "resolving", "running", "waiting_approval", "resuming"].includes(refreshedActiveRun.status)) {
        ensureRunWatched(conversationId, refreshed.runs);
        dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId
          ? (() => {
            const refreshedById = new Map(refreshed.messages.map((message) => [message.id, message]));
            const currentIds = new Set(current.messages.map((message) => message.id));
            return {
              ...current,
              // Keep the active Run's local event stream mounted, while accepting
              // newly persisted messages such as a submitted queued interjection.
              messages: [
                ...current.messages.map((message) => refreshedById.get(message.id) || message),
                ...refreshed.messages.filter((message) => !currentIds.has(message.id)),
              ],
              queued_input_drafts: refreshed.queued_input_drafts,
            };
          })()
          : current });
        return;
      }
      dispatch({ type: "SET_CONVERSATION", value: refreshed });
      const activeId = activeRunId(refreshed.runs);
      if (activeId) {
        dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: true, runId: activeId });
        ensureRunWatched(conversationId, refreshed.runs);
      }
      dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === conversationId ? { ...item, ...refreshed.conversation } : item) });
      void workspace.refreshConversationList(refreshed.conversation.project_id, refreshed.conversation.lifecycle_state);
    } catch {
      // A transient poll failure must not disturb the open chat.
    }
  }

  async function selectConversation(id: string, owner?: Project, keepDraftUntilLoaded = false) {
    const selectionIntentId = ++selectionIntentRef.current;
    if (!keepDraftUntilLoaded) setDraftConversationProjectId(null);
    const previousConversationId = selectedConversationIdRef.current;
    const visibleTransition = conversationTransitionRef.current;
    const previousVisibleDetail = visibleTransition?.detail ?? state.conversation;
    const previousVisibleProject = visibleTransition?.project ?? state.project;
    const targetProjectId = owner?.id ?? state.project?.id;
    const isProjectSwitch = Boolean(owner && state.project?.id !== owner.id);
    const shouldKeepTransition = Boolean(visibleTransition || (
      previousVisibleDetail && previousVisibleDetail.conversation.project_id !== targetProjectId
    ));
    if (shouldKeepTransition && previousVisibleDetail) {
      const nextTransition = {
        project: previousVisibleProject,
        detail: previousVisibleDetail,
        targetId: id,
      };
      conversationTransitionRef.current = nextTransition;
      setConversationTransition(nextTransition);
    } else if (!shouldKeepTransition) {
      clearConversationTransition();
    }
    let selectionRequestId = ++selectionRequestIdRef.current;
    let previousConversation = state.conversation;
    let rollbackConversationId = previousConversationId;
    try {
      if (isProjectSwitch && owner) {
        await workspace.activateProject(owner);
        if (selectionIntentRef.current !== selectionIntentId) return;
        selectionRequestId = ++selectionRequestIdRef.current;
        previousConversation = null;
        rollbackConversationId = null;
      }
      shouldFollowTranscriptRef.current = true;
      selectedConversationIdRef.current = id;
      dispatch({ type: "SET", key: "selectedConversationId", value: id });
      dispatch({ type: "SET", key: "isLoadingConversation", value: true });
      if (!shouldKeepTransition && !previousConversation) dispatch({ type: "SET_CONVERSATION", value: null });
      dispatch({ type: "SET", key: "openConversationMenuId", value: null });
      dispatch({ type: "SET", key: "renamingConversationId", value: null });
      const loadedDetail = await api.conversation(id);
      if (selectionRequestIdRef.current !== selectionRequestId || selectedConversationIdRef.current !== id) return;
      const pendingResults = pendingConversationResultsRef.current.get(id) || [];
      pendingConversationResultsRef.current.delete(id);
      const detail = mergePendingConversationResults(loadedDetail, pendingResults);
      dispatch({ type: "SET_CONVERSATION", value: detail });
      clearConversationTransition();
      if (keepDraftUntilLoaded) setDraftConversationProjectId(null);
      if (viewportWidth <= 570) setLayoutPrefs((current) => current.sidebarCollapsed ? current : { ...current, sidebarCollapsed: true });
      const detailActiveRunId = activeRunId(detail.runs);
      if (detailActiveRunId) {
        dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: id, active: true, runId: detailActiveRunId });
        ensureRunWatched(id, detail.runs);
      } else if (!detail.conversation.active_run_status) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: id, active: false });
      dispatch({ type: "SET", key: "isLoadingConversation", value: false });
      dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === id ? { ...item, ...detail.conversation } : item) });
      writeLastConversation(detail.conversation.project_id, id, webAccount?.id);
    } catch (error) {
      if (selectionRequestIdRef.current === selectionRequestId && selectedConversationIdRef.current === id) {
        if (isProjectSwitch && previousVisibleProject && previousVisibleDetail) {
          await workspace.activateProject(previousVisibleProject);
          if (selectionIntentRef.current !== selectionIntentId) return;
          selectionRequestId = ++selectionRequestIdRef.current;
          previousConversation = previousVisibleDetail;
          rollbackConversationId = previousVisibleDetail.conversation.id;
        }
        selectedConversationIdRef.current = rollbackConversationId;
        dispatch({ type: "SET", key: "selectedConversationId", value: rollbackConversationId });
        dispatch({ type: "SET_CONVERSATION", value: previousConversation });
        dispatch({ type: "SET", key: "isLoadingConversation", value: false });
        clearConversationTransition();
        if (keepDraftUntilLoaded && owner) setDraftConversationProjectId(owner.id);
      }
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  selectConversationRef.current = selectConversation;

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

  function requestProjectSchedule(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    setScheduleDialog({ project: item, schedule: null, conversation: null });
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
      markConversationRunRemindersRead(target.id);
      if (selectedConversationIdRef.current === target.id) {
        selectedConversationIdRef.current = null;
        selectionRequestIdRef.current++;
        selectionIntentRef.current++;
        clearConversationTransition();
        setDraftConversationProjectId(target.project_id);
      }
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
    onRunFinished,
    onToolCompleted: (conversationId, event) => {
      const tool = event.payload.tool;
      const uiAction = event.payload.ui_action;
      const toolCallId = event.payload.tool_call_id;
      if (
        !IS_DESKTOP_MODE
        || tool?.name !== "manage_terminal"
        || tool.source !== "builtin"
        || uiAction?.target !== "terminal"
        || !["open", "close", "switch"].includes(uiAction.action)
        || !toolCallId
        || state.selectedConversationId !== conversationId
        || state.conversation?.conversation.id !== conversationId
        || !state.project
        || !activePreviewWorkspaceKey
      ) return;
      dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: true });
      setPreviewOpenRequest({
        kind: "terminal",
        action: uiAction.action,
        ...(typeof uiAction.terminal_index === "number" ? { terminalIndex: uiAction.terminal_index } : {}),
        requestId: `terminal:${toolCallId}`,
        conversationId,
      });
    },
  });

  async function sendComposerMessage(
    content: string,
    capabilityRefs: string[] = [],
    attachments: MessageAttachment[] = [],
    agentMode?: AgentMode,
    explicitAgent?: string,
    reasoningLevel?: string,
    useModelDefault = false,
    draftFiles: File[] = [],
    permissionPreset?: ProjectPermissionPreset,
  ) {
    if (state.conversation) {
      markConversationRunRemindersRead(state.conversation.conversation.id);
      await send(content, capabilityRefs, attachments, agentMode, explicitAgent, reasoningLevel, useModelDefault);
      return;
    }

    const project = state.project;
    if (!project || !isProjectDraft) throw new Error(t("chat.welcome"));

    let created: Conversation | null = null;
    let conversationNavigation: Promise<void> | null = null;
    const pendingWorkspaceEvents = { projectId: project.id, events: [] as RuntimeRunEvent[] };
    pendingDraftConversationEventsRef.current = pendingWorkspaceEvents;
    try {
      created = await createConversationRecord(project.id, content, permissionPreset);
      const createdConversation = created;
      localDraftConversationIdsRef.current.add(created.id);
      if (localDraftConversationIdsRef.current.size > MAX_RECENT_LOCAL_DRAFT_CONVERSATIONS) {
        const oldestId = localDraftConversationIdsRef.current.values().next().value;
        if (oldestId) localDraftConversationIdsRef.current.delete(oldestId);
      }
      releasePendingDraftConversationEvents(pendingWorkspaceEvents, createdConversation.id);
      transferDraftComposerState(project.id, createdConversation.id);
      workspace.updateConversationListState("active");
      conversationNavigation = selectConversation(createdConversation.id, project, true);
      const uploadedFiles = await Promise.all(draftFiles.map((file) => (
        file.type.startsWith("image/") || /\.(?:png|jpe?g|webp|heic|heif)$/i.test(file.name)
          ? api.uploadImageAttachment(createdConversation.id, file)
          : api.uploadFileAttachment(createdConversation.id, file)
      )));
      shouldFollowTranscriptRef.current = true;
      await api.send(
        createdConversation.id,
        content.trim(),
        capabilityRefs,
        [...attachments, ...uploadedFiles].map((attachment) => attachment.id),
        agentMode,
        explicitAgent,
        reasoningLevel,
        useModelDefault,
      );
      void workspace.refreshConversationList(project.id, "active").then((conversations) => {
        workspace.pinConversationToTop(createdConversation, conversations);
      }).catch((error) => {
        dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      });
      await conversationNavigation;
      if (selectedConversationIdRef.current === createdConversation.id) {
        setComposerSessionStates((current) => {
          const next = { ...current };
          delete next[`draft:${project.id}`];
          return next;
        });
      }
    } catch (error) {
      if (conversationNavigation) await conversationNavigation;
      if (created) {
        const createdId = created.id;
        await api.deleteConversation(createdId).catch(() => undefined);
        if (selectedConversationIdRef.current === createdId) {
          selectedConversationIdRef.current = null;
          selectionRequestIdRef.current++;
          selectionIntentRef.current++;
          clearConversationTransition();
          dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: createdId });
        }
        setComposerSessionStates((current) => {
          const next = { ...current };
          delete next[createdId];
          return next;
        });
        setDraftConversationProjectId(project.id);
      }
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      throw error;
    } finally {
      releasePendingDraftConversationEvents(pendingWorkspaceEvents, created?.id);
    }
  }

  async function stageComposerMessage(
    content: string,
    capabilityRefs: string[] = [],
    attachments: MessageAttachment[] = [],
    agentMode?: AgentMode,
    explicitAgent?: string,
    reasoningLevel?: string,
    useModelDefault = false,
  ) {
    const conversationId = state.conversation?.conversation.id;
    if (!conversationId) throw new Error(t("chat.queueDraftRequiresConversation"));
    const payload: QueuedInputDraftPayload = {
      content: content.trim(),
      capability_refs: capabilityRefs,
      attachment_ids: attachments.map((attachment) => attachment.id),
      agent_mode: agentMode,
      explicit_agent: explicitAgent,
      reasoning_level: reasoningLevel,
      use_model_default: useModelDefault,
    };
    const draft = await api.createQueuedInputDraft(conversationId, payload);
    // Saving a staged draft must not replace the live conversation snapshot. A
    // full detail refresh can omit in-flight Run events and make the active
    // timeline disappear while the Run is still executing. The draft response
    // is authoritative for this local append, and the next normal refresh will
    // reconcile the persisted list.
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (current.conversation.id !== conversationId) return current;
      const drafts = [
        ...(current.queued_input_drafts || []).filter((item) => item.id !== draft.id),
        draft,
      ];
      return { ...current, queued_input_drafts: drafts };
    } });
  }

  const { compactConversation, isCompacting } = useManualCompaction({
    state,
    dispatch,
    selectedConversationIdRef,
    shouldFollowTranscriptRef,
    runActive: isSelectedConversationRunning,
    archived: Boolean(isArchivedConversation),
  });

  function enqueueWorkspaceEvent(event: RuntimeRunEvent) {
    if (!event.project_id) return;
    workspaceEventQueueRef.current = workspaceEventQueueRef.current.then(async () => {
      const navigation = workspaceRef.current;
      if (!navigation) return;
      const projectId = event.project_id as string;
      const projects = await api.projects("active");
      if (!projects.some((project) => project.id === projectId)) return;
      const response = await api.project(projectId);
      navigation.updateProjectListState("active");
      navigation.updateConversationListState("active");
      dispatch({ type: "SET", key: "projects", value: projects });
      await navigation.expandProject(response.project, true, response.conversations);
      if (event.kind !== "workspace.conversation.created" || !event.conversation_id) return;
      const conversations = await navigation.refreshConversationList(projectId, "active");
      const created = conversations.find((item) => item.id === event.conversation_id);
      if (created) await selectConversationRef.current?.(created.id, response.project);
    }).catch(() => {
      // A transient workspace refresh failure is retried by the next event or navigation.
    });
  }

  function releasePendingDraftConversationEvents(
    pending: { projectId: string; events: RuntimeRunEvent[] },
    localConversationId?: string,
  ) {
    if (pendingDraftConversationEventsRef.current !== pending) return;
    pendingDraftConversationEventsRef.current = null;
    for (const event of pending.events) {
      if (event.conversation_id !== localConversationId) enqueueWorkspaceEvent(event);
    }
  }

  // A scheduled task starts its Run inside the backend, so the app-level push stream
  // covers other processes and the selected scheduled chat has a polling fallback.
  const refreshSelectedConversationRef = useRef(refreshSelectedConversation);
  refreshSelectedConversationRef.current = refreshSelectedConversation;
  useEffect(() => subscribeRuntimeEvents((event) => {
    if (event.kind === "canvas.action") {
      const workspaceKey = activePreviewWorkspaceKeyRef.current;
      if (
        IS_DESKTOP_MODE && workspaceKey
        && event.conversation_id === selectedConversationIdRef.current
        && activePreviewWorkspaceKeyRef.current?.startsWith(`${event.project_id}:`)
        && typeof event.tool_call_id === "string"
        && typeof event.project_id === "string"
      ) {
        if (event.action !== "list" && event.action !== "list_open" && event.action !== "rename") {
          dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey, value: true });
        }
        setCanvasActionRequest({
          actionId: event.tool_call_id, projectId: event.project_id,
          conversationId: event.conversation_id,
        });
      }
      return;
    }
    if (event.kind === "terminal.command") {
      const workspaceKey = activePreviewWorkspaceKeyRef.current;
      if (
        IS_DESKTOP_MODE
        && workspaceKey
        && event.conversation_id === selectedConversationIdRef.current
        && typeof event.tool_call_id === "string"
        && typeof event.command === "string"
        && event.command.trim()
      ) {
        dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey, value: true });
        setPreviewOpenRequest({
          kind: "terminal",
          action: "run",
          command: event.command,
          ...(typeof event.terminal_index === "number" ? { terminalIndex: event.terminal_index } : {}),
          requestId: event.tool_call_id,
          conversationId: event.conversation_id,
        });
      }
      return;
    }
    if (event.kind === "run.finished" && event.conversation_id && event.run_id) {
      onRunFinished(event.conversation_id, event.run_id, event.status || "");
    }
    const isWorkspaceEvent = event.kind === "workspace.project.created" || event.kind === "workspace.conversation.created";
    if (event.kind === "workspace.conversation.created" && event.conversation_id) {
      if (localDraftConversationIdsRef.current.has(event.conversation_id)) return;
      const pending = pendingDraftConversationEventsRef.current;
      if (pending && event.project_id === pending.projectId) {
        pending.events.push(event);
        return;
      }
    }
    if (!isWorkspaceEvent) {
      const selected = selectedConversationIdRef.current;
      if (selected && event.conversation_id === selected) void refreshSelectedConversationRef.current(selected);
      return;
    }
    enqueueWorkspaceEvent(event);
  }), []);

  useEffect(() => {
    const conversationId = state.selectedConversationId;
    if (!IS_WEB_MODE || !conversationId || !selectedConversationHasSchedule) return;
    const timer = window.setInterval(() => {
      if (selectedConversationIdRef.current !== conversationId) return;
      void refreshSelectedConversationRef.current(conversationId);
    }, CONVERSATION_RUN_POLL_MS);
    return () => window.clearInterval(timer);
  }, [state.selectedConversationId, selectedConversationHasSchedule]);

  async function decideApproval(approvalId: string, decision: ApprovalDecision, fullAccessForRun = false) {
    if (!state.conversation) return;
    const conversationId = state.conversation.conversation.id;
    const projectId = state.conversation.conversation.project_id;
    setDecidingApprovalId(approvalId);
    try {
      const result = fullAccessForRun
        ? await api.decideApproval(approvalId, decision, true)
        : await api.decideApproval(approvalId, decision);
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
  const draftModelSelection = isProjectDraft && state.project ? draftModelSelections[state.project.id] : undefined;
  const selectedProfile = useMemo(() => {
    const boundProfileId = state.conversation?.conversation.model_profile_id;
    return state.profiles.find((profile) => profile.id === boundProfileId)
      || state.profiles.find((profile) => profile.id === draftModelSelection?.profileId)
      || activeModel;
  }, [state.profiles, activeModel, state.conversation?.conversation.model_profile_id, draftModelSelection?.profileId]);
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
    : draftModelSelection && draftModelSelection.profileId === selectedProfile?.id
      ? draftModelSelection.modelId || selectedProfile?.model || availableModelIds[0] || ""
      : selectedProfile?.model || availableModelIds[0] || "";
  const selectedModelCapability = state.catalogs[selectedProfileId]?.capabilities?.find((capability) => capability.model_id === selectedModelId);
  const reasoningProtocol = selectedProfile?.request_protocol === "responses" || selectedProfile?.request_protocol === "chat_completions"
    ? selectedProfile.request_protocol
    : null;
  const configuredReasoningLevels: ReasoningLevelOption[] = reasoningProtocol
    ? selectedProfile?.model_parameter_config?.reasoning_levels_by_protocol?.[reasoningProtocol] || []
    : selectedProfile?.model_parameter_config?.reasoning_levels || [];
  const protocolExclusions = selectedModelCapability?.reasoning_level_exclusions_by_protocol || {};
  const excludedReasoningLevels = reasoningProtocol
    ? protocolExclusions[reasoningProtocol] || (Object.keys(protocolExclusions).length ? [] : selectedModelCapability?.reasoning_level_exclusions || [])
    : selectedModelCapability?.reasoning_level_exclusions || [];
  const reasoningLevels = configuredReasoningLevels.filter((level) => !excludedReasoningLevels.includes(level.id));
  const configuredModelReasoningLevel = reasoningProtocol
    ? selectedModelCapability?.reasoning_levels_by_protocol?.[reasoningProtocol]
      ?? (Object.keys(selectedModelCapability?.reasoning_levels_by_protocol || {}).length ? null : selectedModelCapability?.reasoning_level)
    : selectedModelCapability?.reasoning_level;
  const modelDefaultReasoningLevel = reasoningLevels.find((level) => level.id === configuredModelReasoningLevel);
  const canRecognize = canRecognizeImages(selectedModelCapability?.vision_state ?? "unknown");
  const contextCapabilityKey = modelCapabilityVersionKey(selectedProfileId, selectedModelId, selectedModelCapability);
  const contextTail = state.conversation?.messages.at(-1);
  const contextRevision = `${state.conversation?.messages.length || 0}:${contextTail?.id || ""}:${contextTail?.state || ""}:${contextTail?.content.length || 0}:${currentRun?.status || ""}`;
  const shellStyle = {
    "--sidebar-width": `${shellLayout.sidebarCollapsed ? 0 : shellLayout.sidebarWidth}px`,
    "--preview-width": `${previewOpen ? shellLayout.previewWidth : 0}px`,
  } as CSSProperties;

  async function updateConversationModel(profileId: string, modelId: string | null) {
    if (!state.conversation && isProjectDraft && state.project) {
      const projectId = state.project.id;
      setDraftModelSelections((current) => ({ ...current, [projectId]: { profileId, modelId } }));
      return;
    }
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
    if (!canRecognize) {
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

  async function updateModelVisionState(profileId: string, modelId: string, visionState: VisionInputState) {
    const catalog = state.catalogs[profileId];
    const existingCapability = catalog?.capabilities.find((capability) => capability.model_id === modelId);
    try {
      const saved = await api.saveModelCapability(profileId, {
        model_id: modelId,
        context_window: existingCapability?.context_window ?? null,
        vision_state: visionState,
      });
      applyModelCapability(profileId, saved);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      throw error;
    }
  }

  const activeImagePreviewDialog = imagePreviewDialog?.conversationId === state.conversation?.conversation.id ? imagePreviewDialog : null;

  return <>
    {closeChoiceOpen && <div className="shell desktop-close-choice-backdrop" data-theme={resolvedTheme} data-accent={state.accent} role="presentation">
      <section className="desktop-close-choice" role="dialog" aria-modal="true" aria-labelledby="desktop-close-choice-title">
        <h2 id="desktop-close-choice-title">{t("settings.closeBehaviorPromptTitle")}</h2>
        <p>{t("settings.closeBehaviorPromptDescription")}</p>
        {closeChoiceError && <div className="form-error" role="alert">{closeChoiceError}</div>}
        <div className="desktop-close-choice-actions">
          <button type="button" className="secondary" disabled={closeChoiceSaving} onClick={() => void chooseCloseBehavior("minimize_to_tray")}>{t("settings.closeBehaviorMinimizeRemember")}</button>
          <button type="button" className="primary" disabled={closeChoiceSaving} onClick={() => void chooseCloseBehavior("quit")}>{t("settings.closeBehaviorQuitRemember")}</button>
        </div>
      </section>
    </div>}
    {((IS_WEB_MODE && !workspaceInitialized) || (isTauri() && !startupComplete)) && <div className={`runtime-startup shell${IS_WEB_MODE ? " workspace-restoring" : ""}`} data-theme={resolvedTheme} data-accent={state.accent} role={startupError ? "alert" : "status"} aria-live="polite" aria-busy={!startupError}><div className={`runtime-startup-card${startupError ? " runtime-startup-error" : ""}`}>{!startupError && <><span className="runtime-startup-spinner" aria-hidden="true" /><strong>{t(IS_WEB_MODE ? "chat.restoringWorkspace" : "chat.startingRuntime")}</strong><div className="runtime-startup-progress" aria-hidden="true"><span /></div></>}{startupError && <><strong>{t("chat.localRuntimeUnavailable", { message: startupError })}</strong><button type="button" className="primary" onClick={() => void bootstrap()}>{t("mobile.retryConnection")}</button></>}</div></div>}
    <main className={`shell${previewOpen ? " preview-open" : ""}${previewMaximized ? " preview-maximized" : ""}${shellLayout.sidebarCollapsed ? " sidebar-collapsed" : ""}${state.showSettings || (isTauri() && !startupComplete) ? " shell-hidden" : ""}`} style={shellStyle} data-theme={resolvedTheme} data-accent={state.accent} hidden={state.showSettings || (isTauri() && !startupComplete)} aria-hidden={state.showSettings || (IS_WEB_MODE && !workspaceInitialized) || (isTauri() && !startupComplete) || undefined} onContextMenu={(event) => { if (shouldSuppressWorkspaceContextMenu(event.target)) event.preventDefault(); }}>
    <div ref={conversationDragOverlayRootRef} className="conversation-drag-overlay-root" />
    {!shellLayout.sidebarCollapsed && <WorkspaceSidebar projectListState={state.projectListState} isChoosingFolder={state.isChoosingFolder} isLoadingConversations={state.isLoadingConversations} showProjectTree={state.projects.length > 0} conversationListState={state.conversationListState} theme={state.theme} resolvedTheme={resolvedTheme} onOpenProject={requestOpenProject} onProjectListStateChange={(nextState) => void workspace.changeProjectListState(nextState)} onConversationListStateChange={(nextState) => void workspace.changeConversationListState(nextState)} onOpenSettings={() => dispatch({ type: "SET", key: "showSettings", value: true })} onLogout={IS_WEB_MODE && webAccount ? () => void logoutWebAccount() : undefined} onReload={() => window.location.reload()} onToggleTheme={toggleTheme} onCollapse={toggleSidebarCollapse}>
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
        unreadRunCounts={unreadRunCounts}
        unreadRunStatuses={unreadRunStatuses}
        schedulesByConversation={schedulesByConversation}
        busyScheduleIds={scheduleIndex.busyIds}
        imBindingsByConversation={imBindingsByConversation}
        imConfigured={imConfigured}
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
        onNewProjectSchedule={requestProjectSchedule}
        onCancelProjectRename={workspace.cancelProjectRename}
        onRenameProject={workspace.renameProject}
        onStartConversationDraft={activateProjectDraft}
        onExpandProject={workspace.expandProject}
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
        onOpenConversationSchedule={openConversationSchedule}
        onAddConversationSchedule={addConversationSchedule}
        onToggleConversationSchedule={(item, schedule) => void toggleConversationSchedule(item, schedule)}
        onManageImBindings={IS_WEB_MODE ? undefined : (item, owner) => void openConversationImBindings(item, owner)}
      />
    </WorkspaceSidebar>
    }
    {!shellLayout.sidebarCollapsed && <div className="pane-resizer sidebar-resizer" role="separator" aria-orientation="vertical" aria-label={t("chat.resizeSidebar")} tabIndex={0} onPointerDown={beginPaneResize("sidebar")} onKeyDown={handlePaneResizeKey("sidebar")} />}
    <ConversationWorkbench
      onAttachmentsOpenChange={setAttachmentsOpen}
      onAttachmentSavedToProject={(path) => {
        if (!activePreviewWorkspaceKey || !workbenchProject) return;
        dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: true });
        setResourceRevealRequest({ projectId: workbenchProject.id, path, requestId: crypto.randomUUID() });
      }}
      onAttachmentDeleted={(attachmentId) => dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current ? {
        ...current,
        messages: current.messages.map((message) => ({
          ...message,
          attachments: message.attachments?.filter((attachment) => attachment.id !== attachmentId) || [],
        })),
      } : current })}
      attachmentChoices={attachmentChoices?.conversationId === workbenchDetail?.conversation.id ? attachmentChoices?.ids : undefined}
      onChooseAttachment={(attachment) => window.open(attachmentOpenUrl(attachment), "_blank", "noopener,noreferrer")}
      onDismissAttachmentChoices={() => setAttachmentChoices(null)}
      project={workbenchProject}
      detail={workbenchDetail}
      draftMode={!transitionDisplay && isProjectDraft}
      imBindings={workbenchDetail ? imBindingsByConversation[workbenchDetail.conversation.id] || [] : []}
      imConfigured={imConfigured}
      loading={state.isLoadingConversation || projectNavigationPending || Boolean(transitionDisplay)}
      hidden={state.showSettings}
      sidebarCollapsed={shellLayout.sidebarCollapsed}
      previewOpen={previewOpen}
      previewMaximized={previewMaximized}
      isRunning={isSelectedConversationRunning}
      activeRunId={selectedConversationActiveRunId}
      decidingApprovalId={decidingApprovalId}
      chatDensity={state.chatDensity}
      transcriptFollowRef={shouldFollowTranscriptRef}
      onImBindingsChanged={(conversationId) => refreshImBindings([conversationId])}
      onQueueChanged={refreshSelectedConversation}
      composerProps={{
        conversationId: state.conversation?.conversation.id || "",
        project: state.project,
        queueCount: queuedMessageCount(state.conversation),
        waitingRunCount: state.conversation?.runs.filter((run) => run.status === "queued").length || 0,
        pendingInterjectionCount: state.conversation?.messages.filter((message) => (
          message.role === "user" && message.queue_state === "pending"
        )).length || 0,
        claimedInterjectionCount: state.conversation?.messages.filter((message) => (
          message.role === "user" && message.queue_state === "claimed"
        )).length || 0,
        queuedMessages: state.conversation?.runs.filter((run) => run.status === "queued").flatMap((run) => {
          const message = state.conversation?.messages.find((item) => item.id === run.trigger_message_id && item.role === "user");
          return message ? [{ id: message.id, content: message.content }] : [];
        }) || [],
        archived: Boolean(isArchivedConversation),
        runActive: isSelectedConversationRunning,
        compacting: isCompacting,
        cancelling: isCancellingSelectedRun,
        canStop: Boolean(selectedConversationActiveRunId),
        profiles: state.profiles,
        modelIdsByProfile,
        selectedProfileId,
        selectedModelId,
        selectedModelCapability,
        reasoningLevels,
        modelDefaultReasoningLevel,
        contextCapabilityKey,
        modelSelectionDisabled: state.isLoadingConversation || isSelectedConversationRunning || Boolean(isArchivedConversation) || state.isChangingModel || isCompacting,
        onRefreshModelDirectory: IS_WEB_MODE ? refreshPickerModelDirectory : undefined,
        conversationRevision: contextRevision,
        projectPolicyVersion: state.projectPolicyVersion,
        onSend: sendComposerMessage,
        onStage: stageComposerMessage,
        onCompact: compactConversation,
        onCancel: () => void cancel(),
        onModelSelect: updateConversationModel,
        onVisionStateChange: updateModelVisionState,
        sessionState: composerSessionState,
        onSessionStateChange: updateComposerSessionState,
        queueModeStorageScope: IS_WEB_MODE ? webAccount?.id : undefined,
        schedule: state.conversation ? schedulesByConversation.get(state.conversation.conversation.id) || null : null,
      }}
      onOpenProject={requestOpenProject}
      onPreviewImage={previewMessageImageStable}
      onOpenReference={openMessageReferenceStable}
      onDecideApproval={(approvalId, decision, fullAccessForRun) => void decideApproval(approvalId, decision, fullAccessForRun)}
      onToggleSidebar={toggleSidebarCollapse}
      onTogglePreview={() => void workspace.togglePreview()}
      onTogglePreviewMaximized={togglePreviewMaximized}
    />
    <PreviewRail
      project={state.project}
      workspaceKey={activePreviewWorkspaceKey}
      layoutRevision={previewMaximized ? 1 : 0}
      open={previewOpen}
      occluded={previewOccluded}
      onClose={() => {
        if (activePreviewWorkspaceKey) dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey: activePreviewWorkspaceKey, value: false });
      }}
      onNotice={(message) => dispatch({ type: "SET", key: "notice", value: message })}
      onInsertPath={(path) => updateComposerSessionState((current) => ({
        ...current,
        draft: current.draft ? `${current.draft}\n${path}` : path,
      }))}
      onRecognizeImage={recognizePreviewImage}
      canRecognizeImages={Boolean(state.conversation && state.conversation.conversation.lifecycle_state === "active" && canRecognize)}
      messageImagePreview={messageImagePreview?.conversationId === state.conversation?.conversation.id ? messageImagePreview : null}
      previewOpenRequest={previewOpenRequest?.conversationId === state.conversation?.conversation.id ? previewOpenRequest : null}
      canvasActionRequest={canvasActionRequest?.conversationId === state.conversation?.conversation.id ? canvasActionRequest : null}
      resourceRevealRequest={resourceRevealRequest}
      onFileOpened={expandPreviewForFile}
      onFileTabsCleared={clearFilePreviewAutoExpansion}
      workspaceRevision={state.workspaceRevision}
    />
    {activeImagePreviewDialog && <MessageImagePreviewDialog
      key={"attachment" in activeImagePreviewDialog ? activeImagePreviewDialog.attachment.id : activeImagePreviewDialog.projectImage.path}
      onClose={() => setImagePreviewDialog(null)}
      {...("attachment" in activeImagePreviewDialog ? { attachment: activeImagePreviewDialog.attachment } : { projectImage: activeImagePreviewDialog.projectImage })}
    />}
    {previewOpen && !previewMaximized && <div className="pane-resizer preview-resizer" role="separator" aria-orientation="vertical" aria-label={t("chat.resizePreview")} tabIndex={0} onPointerDown={beginPaneResize("preview")} onKeyDown={handlePaneResizeKey("preview")} />}
    {updateReady.ready.ready && !(state.showSettings && settingsSection === "updates") && <div className="app-update-ready" role="alert">
      <div>
        <strong>{t("settings.updateReadyRestart")}{updateReady.ready.update?.version ? ` (${updateReady.ready.update.version})` : ""}</strong>
        <p>{t("settings.updateCloseToInstall")}</p>
        {updateRestartError && <p className="app-update-error">{updateRestartError}</p>}
      </div>
      <button type="button" className="primary" onClick={() => {
        setUpdateRestartError(null);
        void updateReady.restart().catch((reason: Error) => setUpdateRestartError(reason.message));
      }}>{t("settings.restartNow")}</button>
    </div>}
    {state.notice && <div className="notice" role="alert"><span>{localizeNetworkError(state.notice, () => t("common.networkRequestFailed"), () => t("chat.noAuthorizedModelAvailable"))}</span><button onClick={() => dispatch({ type: "SET", key: "notice", value: null })}>{t("chat.dismiss")}</button></div>}
    {modelSetupPromptOpen && <div className="model-setup-prompt" role="status">
      <span>{t("settings.modelSetupRequired")}</span>
      <button type="button" className="model-setup-action" onClick={() => {
        setSettingsSection("models");
        dispatch({ type: "SET", key: "showSettings", value: true });
        setModelSetupPromptOpen(false);
      }}>{t("settings.configureModel")}</button>
      <button type="button" className="model-setup-dismiss" onClick={() => setModelSetupPromptOpen(false)}>{t("chat.dismiss")}</button>
    </div>}
    {state.pendingDeletion && <DeleteConversationDialog conversation={state.pendingDeletion} deleting={state.conversationActionId === state.pendingDeletion.id} onCancel={() => dispatch({ type: "SET", key: "pendingDeletion", value: null })} onConfirm={deleteConversation} />}
    {IS_WEB_MODE && createProjectDialogOpen && <CreateProjectDialog creating={creatingProject} onCancel={() => { if (!creatingProject) setCreateProjectDialogOpen(false); }} onCreate={(name) => void createWebProject(name)} />}
    {pendingProjectArchive && <ArchiveProjectDialog project={pendingProjectArchive} archiving={state.projectActionId === pendingProjectArchive.id} onCancel={() => setPendingProjectArchive(null)} onConfirm={archiveProject} />}
    {pendingProjectRemoval && <RemoveProjectDialog project={pendingProjectRemoval} removing={state.projectActionId === pendingProjectRemoval.id} onCancel={() => setPendingProjectRemoval(null)} onConfirm={removeProject} />}
    {scheduleDialog && <ScheduleDialog
      projects={state.projects}
      lockedProjectId={scheduleDialog.schedule?.project_id ?? scheduleDialog.project.id}
      lockedConversation={scheduleDialog.schedule ? null : scheduleDialog.conversation}
      eyebrow={scheduleDialog.project.display_name}
      schedule={scheduleDialog.schedule}
      onClose={() => setScheduleDialog(null)}
      onSaved={async (saved) => {
        const { project: owner, schedule: opened } = scheduleDialog;
        const created = opened === null;
        setScheduleDialog(null);
        if (created) dispatch({ type: "SET", key: "notice", value: t("workspace.scheduleCreated", { name: saved.name }) });
        // The task's own chat and the sidebar marker both follow without a reload.
        await Promise.all([
          workspace.refreshConversationList(owner.id, "active"),
          scheduleIndex.reload(),
        ]);
      }}
      onToggled={scheduleIndex.applyUpdated}
      onDeleted={async (deleted) => {
        setScheduleDialog(null);
        dispatch({ type: "SET", key: "notice", value: t("workspace.scheduleDeleted", { name: deleted.name }) });
        await scheduleIndex.reload();
      }}
      onOpenConversation={async (projectId, conversationId) => {
        const owner = state.projects.find((candidate) => candidate.id === projectId);
        // A task whose chat is archived still opens: the chat is readable, and the sidebar
        // switches to the archived list so the row it opens is actually on screen.
        if (scheduleDialog.schedule?.chat_active === false) await workspace.changeConversationListState("archived");
        setScheduleDialog(null);
        await selectConversation(conversationId, owner);
      }}
    />}
    {pendingProjectDeletion && <DeleteProjectDialog project={pendingProjectDeletion} deleting={state.projectActionId === pendingProjectDeletion.id} onCancel={() => setPendingProjectDeletion(null)} onConfirm={deleteProject} />}
    </main>
    {state.showSettings && <Settings
      initialSection={settingsSection}
      onSectionChange={setSettingsSection}
      profiles={state.profiles}
      catalogs={state.catalogs}
      project={state.project}
      theme={state.theme}
      resolvedTheme={resolvedTheme}
      accent={state.accent}
      chatDensity={state.chatDensity}
      imagePreviewMode={imagePreviewMode}
      webCapabilityDefaults={state.webCapabilityDefaults}
      unreadRunReminderCount={unreadRunCount}
      onClearUnreadRunReminders={clearAllRunReminders}
      startupUpdate={startupUpdate}
      updateReady={updateReady}
      webAccount={webAccount}
      onWebAccountChange={onWebAccountChange}
      onLogout={IS_WEB_MODE && webAccount ? () => void logoutWebAccount() : undefined}
      onClose={closeSettings}
      onThemeChange={(theme) => dispatch({ type: "SET_THEME", value: theme })}
      onAccentChange={(accent) => dispatch({ type: "SET_ACCENT", value: accent })}
      onChatDensityChange={(density) => dispatch({ type: "SET_CHAT_DENSITY", value: density })}
      onImagePreviewModeChange={setImagePreviewMode}
      onWebCapabilityDefaultsChange={(value) => dispatch({ type: "SET_WEB_CAPABILITY_DEFAULTS", value })}
      onSaved={async () => { await refreshProfiles(); setModelSetupPromptOpen(false); setMcpCatalogRevision((current) => current + 1); }}
      onModelCapabilitySaved={applyModelCapability}
      onPermissionSaved={() => dispatch({ type: "INCREMENT_PROJECT_POLICY_VERSION" })}
      onOpenConversation={async (projectId, conversationId) => {
        const owner = state.projects.find((item) => item.id === projectId);
        closeSettings();
        await selectConversation(conversationId, owner);
      }}
    />}
  </>;
}
