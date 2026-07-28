import { Fragment, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { DragEndEvent, DragStartEvent } from "@dnd-kit/core";
import { arrayMove } from "@dnd-kit/sortable";
import { Monitor, Moon, PanelRightClose, PanelRightOpen, Sun } from "lucide-react";
import { api, ConversationState, Detail, Profile, Project, ProjectListState, TreeItem } from "./api";
import type { Conversation, Message, Run } from "./api";
import { DeleteConversationDialog } from "./DeleteDialog";
import type { PendingDeletion } from "./DeleteDialog";
import { Settings, type ThemePreference } from "./Settings";
import { MessageView } from "./MessageView";
import { forEachWithConcurrency } from "./async-pool";
import { Composer } from "./Composer";
import { LatestOrderWriteQueue } from "./order-write-queue";
import { TreeNode } from "./TreeNode";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import { WorkspaceProjectList } from "./WorkspaceProjectList";
import { shouldSuppressWorkspaceContextMenu } from "./workspace-context-menu";

const welcome = "Open a local project to create a chat. HyperAgent keeps each chat, Run, approval, and Deep Agents thread binding inside that project context.";
const THEME_STORAGE_KEY = "hyperagent-theme";
const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const EXECUTING_RUN_STATUSES = new Set(["resolving", "running", "waiting_approval", "resuming"]);

function activeRun(runs: Run[]) { return runs.find((run) => EXECUTING_RUN_STATUSES.has(run.status)) || runs.find((run) => ACTIVE_RUN_STATUSES.has(run.status)) || null; }
function activeRunId(runs: Run[]) { return activeRun(runs)?.id || null; }
function runAnchorMessageId(run: Run, messages: Message[]) {
  return messages.filter((message) => message.role === "user" && message.run_id === run.id).at(-1)?.id || run.trigger_message_id;
}

// ── State ──────────────────────────────────────────────────────────────────

type State = {
  projects: Project[];
  project: Project | null;
  conversations: Conversation[];
  conversationLists: Record<string, Partial<Record<ConversationState, Conversation[]>>>;
  expandedProjectIds: Set<string>;
  loadingConversationProjectIds: Set<string>;
  conversation: Detail | null;
  tree: TreeItem[];
  expanded: Set<string>;
  children: Record<string, TreeItem[]>;
  runningConversationIds: Set<string>;
  activeRunIdsByConversation: Record<string, string>;
  cancellingRunIds: Set<string>;
  selectedConversationId: string | null;
  isLoadingConversation: boolean;
  notice: string | null;
  profiles: Profile[];
  catalogs: Record<string, string[]>;
  showSettings: boolean;
  isChoosingFolder: boolean;
  projectListState: ProjectListState;
  isLoadingProjects: boolean;
  openProjectMenuId: string | null;
  renamingProjectId: string | null;
  projectRenameValue: string;
  projectActionId: string | null;
  isChangingModel: boolean;
  conversationListState: ConversationState;
  isLoadingConversations: boolean;
  previewOpen: boolean;
  openConversationMenuId: string | null;
  renamingConversationId: string | null;
  renameValue: string;
  conversationActionId: string | null;
  pendingDeletion: PendingDeletion | null;
  theme: ThemePreference;
};

const initialConversationIds = new Set<string>();
const initialCancellingIds = new Set<string>();

function initialState(): State {
  return {
    projects: [],
    project: null,
    conversations: [],
    conversationLists: {},
    expandedProjectIds: new Set(),
    loadingConversationProjectIds: new Set(),
    conversation: null,
    tree: [],
    expanded: new Set(),
    children: {},
    runningConversationIds: initialConversationIds,
    activeRunIdsByConversation: {},
    cancellingRunIds: initialCancellingIds,
    selectedConversationId: null,
    isLoadingConversation: false,
    notice: null,
    profiles: [],
    catalogs: {},
    showSettings: false,
    isChoosingFolder: false,
    projectListState: "active",
    isLoadingProjects: false,
    openProjectMenuId: null,
    renamingProjectId: null,
    projectRenameValue: "",
    projectActionId: null,
    isChangingModel: false,
    conversationListState: "active" as ConversationState,
    isLoadingConversations: false,
    previewOpen: false,
    openConversationMenuId: null,
    renamingConversationId: null,
    renameValue: "",
    conversationActionId: null,
    pendingDeletion: null,
    theme: (() => {
      if (typeof window === "undefined") return "dark" as ThemePreference;
      try {
        const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
        return saved === "light" || saved === "system" ? saved as ThemePreference : "dark" as ThemePreference;
      } catch { return "dark" as ThemePreference; }
    })(),
  };
}

// ── Actions ─────────────────────────────────────────────────────────────────

type Action =
  | { type: "SET"; key: keyof State; value: State[keyof State] }
  | { type: "SET_CONVERSATION"; value: Detail | null; transform?: (current: Detail) => Detail }
  | { type: "SET_CONVERSATIONS"; value: Conversation[] | ((prev: Conversation[]) => Conversation[]) }
  | { type: "SET_PROJECT_CONVERSATIONS"; projectId: string; stateFilter: ConversationState; items: Conversation[] }
  | { type: "PATCH_CACHED_CONVERSATION"; value: Conversation }
  | { type: "SET_EXPANDED_PROJECTS"; value: Set<string> }
  | { type: "SET_LOADING_CONVERSATION_PROJECTS"; value: Set<string> }
  | { type: "SET_EXPANDED"; value: Set<string> }
  | { type: "SET_CHILDREN"; value: Record<string, TreeItem[]> }
  | { type: "SET_CATALOGS"; value: Record<string, string[]> }
  | { type: "MARK_CONVERSATION_RUN"; conversationId: string; active: boolean; runId?: string | null }
  | { type: "CLEAR_SELECTED_CONVERSATION"; conversationId: string }
  | { type: "SET_THEME"; value: ThemePreference }
  | { type: "CLEAR_WORKSPACE" }
  | { type: "RESET_WORKSPACE"; project: Project; conversations: Conversation[]; treeRoot: TreeItem[] };

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case "SET":
      return { ...state, [action.key]: action.value };

    case "SET_CONVERSATION":
      if (action.transform && state.conversation) {
        return { ...state, conversation: action.transform(state.conversation) };
      }
      return { ...state, conversation: action.value };

    case "SET_CONVERSATIONS": {
      const next = typeof action.value === "function" ? action.value(state.conversations) : action.value;
      return { ...state, conversations: next };
    }

    case "SET_PROJECT_CONVERSATIONS": {
      const conversationLists = {
        ...state.conversationLists,
        [action.projectId]: { ...state.conversationLists[action.projectId], [action.stateFilter]: action.items },
      };
      const conversations = state.project?.id === action.projectId && state.conversationListState === action.stateFilter
        ? action.items
        : state.conversations;
      return { ...state, conversationLists, conversations };
    }

    case "PATCH_CACHED_CONVERSATION": {
      const conversationLists = Object.fromEntries(Object.entries(state.conversationLists).map(([projectId, lists]) => [
        projectId,
        Object.fromEntries(Object.entries(lists).map(([stateFilter, items]) => [
          stateFilter,
          items?.map((item) => item.id === action.value.id ? { ...item, ...action.value } : item),
        ])),
      ]));
      return { ...state, conversationLists };
    }

    case "SET_EXPANDED_PROJECTS":
      return { ...state, expandedProjectIds: action.value };

    case "SET_LOADING_CONVERSATION_PROJECTS":
      return { ...state, loadingConversationProjectIds: action.value };

    case "SET_EXPANDED":
      return { ...state, expanded: action.value };

    case "SET_CHILDREN":
      return { ...state, children: action.value };

    case "SET_CATALOGS":
      return { ...state, catalogs: action.value };

    case "MARK_CONVERSATION_RUN": {
      const { conversationId, active, runId } = action;
      let nextRunning = state.runningConversationIds;
      let nextActive = state.activeRunIdsByConversation;
      let nextCancelling = state.cancellingRunIds;

      if (state.runningConversationIds.has(conversationId) !== active) {
        nextRunning = new Set(state.runningConversationIds);
        if (active) nextRunning.add(conversationId);
        else nextRunning.delete(conversationId);
      }
      if (active && runId) {
        nextActive = { ...state.activeRunIdsByConversation, [conversationId]: runId };
      } else if (!active) {
        nextActive = { ...state.activeRunIdsByConversation };
        delete nextActive[conversationId];
      }
      if (!active && runId && state.cancellingRunIds.has(runId)) {
        nextCancelling = new Set(state.cancellingRunIds);
        nextCancelling.delete(runId);
      }
      return { ...state, runningConversationIds: nextRunning, activeRunIdsByConversation: nextActive, cancellingRunIds: nextCancelling };
    }

    case "CLEAR_SELECTED_CONVERSATION":
      if (state.selectedConversationId !== action.conversationId) return state;
      return { ...state, selectedConversationId: null, isLoadingConversation: false, conversation: null };

    case "SET_THEME":
      return { ...state, theme: action.value };

    case "CLEAR_WORKSPACE":
      return { ...state, project: null, conversations: [], conversation: null, tree: [], children: {}, expanded: new Set(), selectedConversationId: null, isLoadingConversation: false };

    case "RESET_WORKSPACE":
      return {
        ...state,
        project: action.project,
        conversations: action.conversations,
        openConversationMenuId: null,
        renamingConversationId: null,
        openProjectMenuId: null,
        renamingProjectId: null,
        tree: action.treeRoot,
        children: {},
        expanded: new Set(),
        selectedConversationId: null,
        isLoadingConversation: false,
        conversation: null,
        conversationLists: {
          ...state.conversationLists,
          [action.project.id]: { ...state.conversationLists[action.project.id], [state.conversationListState]: action.conversations },
        },
      };

    default:
      return state;
  }
}

// ── Component ───────────────────────────────────────────────────────────────

export function App() {
  const [state, dispatch] = useReducer(reducer, null, initialState);
  const [systemTheme, setSystemTheme] = useState<"dark" | "light">(() => typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");

  const transcriptRef = useRef<HTMLDivElement>(null);
  const conversationDragOverlayRootRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectionRequestIdRef = useRef(0);
  const conversationStateRef = useRef<ConversationState>("active");
  const watchedRunIdsRef = useRef(new Set<string>());
  const [activeProjectDragId, setActiveProjectDragId] = useReducer((_: string | null, value: string | null) => value, null);
  const [activeConversationDrag, setActiveConversationDrag] = useReducer((_: { projectId: string; conversationId: string } | null, value: { projectId: string; conversationId: string } | null) => value, null);
  const projectListStateRef = useRef<ProjectListState>(state.projectListState);
  const projectListRequestIdRef = useRef(0);
  const projectOrderQueuesRef = useRef(new Map<ProjectListState, LatestOrderWriteQueue<Project[]>>());
  const conversationOrderQueuesRef = useRef(new Map<string, LatestOrderWriteQueue<Conversation[]>>());
  const resolvedTheme = state.theme === "system" ? systemTheme : state.theme;

  function toggleTheme() {
    dispatch({ type: "SET_THEME", value: resolvedTheme === "dark" ? "light" : "dark" });
  }

  const transcriptTail = state.conversation?.messages.at(-1);
  const isArchivedConversation = state.conversation?.conversation.lifecycle_state === "archived";
  const selectedConversationActiveRunId = state.conversation && state.conversation.conversation.id === state.selectedConversationId
    ? state.activeRunIdsByConversation[state.conversation.conversation.id] || activeRunId(state.conversation.runs)
    : null;
  const currentRun = state.conversation && selectedConversationActiveRunId
    ? state.conversation.runs.find((run) => run.id === selectedConversationActiveRunId) || activeRun(state.conversation.runs)
    : null;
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

  function updateTranscriptFollowState(transcript: HTMLDivElement) {
    shouldFollowTranscriptRef.current = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight <= 48;
  }

  function updateConversationListState(nextState: ConversationState) {
    conversationStateRef.current = nextState;
    dispatch({ type: "SET", key: "conversationListState", value: nextState });
  }

  function updateProjectListState(nextState: ProjectListState) {
    projectListStateRef.current = nextState;
    dispatch({ type: "SET", key: "projectListState", value: nextState });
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
    try { window.localStorage.setItem(THEME_STORAGE_KEY, state.theme); }
    catch { /* localStorage unavailable */ }
  }, [state.theme]);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const update = () => setSystemTheme(media.matches ? "light" : "dark");
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useLayoutEffect(() => {
    if (!state.conversation || !shouldFollowTranscriptRef.current) return;
    const frame = window.requestAnimationFrame(() => {
      const transcript = transcriptRef.current;
      if (transcript) transcript.scrollTop = transcript.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [state.conversation?.conversation.id, state.conversation?.messages.length, transcriptTail?.content, isSelectedConversationRunning]);

  // ── Data loading ─────────────────────────────────────────────────────────

  async function bootstrap() {
    try {
      const [savedProjects, savedProfiles] = await Promise.all([api.projects(), api.profiles()]);
      dispatch({ type: "SET", key: "projects", value: savedProjects });
      dispatch({ type: "SET", key: "profiles", value: savedProfiles });
      void loadCatalogs(savedProfiles);
      if (savedProjects[0]) await expandProject(savedProjects[0], true);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: `Local runtime unavailable: ${(error as Error).message}` });
    }
  }

  async function loadCatalogs(nextProfiles: Profile[]) {
    const entries = await Promise.all(nextProfiles.map(async (profile) => {
      try { return [profile.id, (await api.profileModels(profile.id)).models] as const; }
      catch { return [profile.id, []] as const; }
    }));
    dispatch({ type: "SET_CATALOGS", value: Object.fromEntries(entries) });
  }

  async function refreshProfiles() {
    const nextProfiles = await api.profiles();
    dispatch({ type: "SET", key: "profiles", value: nextProfiles });
    await loadCatalogs(nextProfiles);
  }

  // ── Workspace ─────────────────────────────────────────────────────────────

  async function activateProject(next: Project, initialConversations?: Conversation[]) {
    const conversations = initialConversations || state.conversationLists[next.id]?.[conversationStateRef.current] || [];
    const existingTree = state.project?.id === next.id ? state.tree : [];
    selectionRequestIdRef.current += 1;
    selectedConversationIdRef.current = null;
    dispatch({ type: "RESET_WORKSPACE", project: next, conversations, treeRoot: existingTree });
    if (state.previewOpen && (!existingTree.length || state.project?.id !== next.id)) {
      try {
        const root = await api.tree(next.id);
        dispatch({ type: "SET", key: "tree", value: root.items });
      } catch (error) {
        dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      }
    }
  }

  async function openProject() {
    dispatch({ type: "SET", key: "isChoosingFolder", value: true });
    dispatch({ type: "SET", key: "notice", value: null });
    try {
      const data = await api.chooseProjectFolder();
      if (data.cancelled || !data.project || !data.conversations) return;
      updateProjectListState("active");
      dispatch({ type: "SET", key: "projects", value: await api.projects() });
      await expandProject(data.project, true, data.conversations);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "isChoosingFolder", value: false });
    }
  }

  async function changeProjectListState(nextState: ProjectListState) {
    if (nextState === state.projectListState) return;
    const requestId = ++projectListRequestIdRef.current;
    updateProjectListState(nextState);
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "renamingProjectId", value: null });
    dispatch({ type: "SET", key: "isLoadingProjects", value: true });
    try {
      const projects = await api.projects(nextState);
      if (projectListRequestIdRef.current === requestId) dispatch({ type: "SET", key: "projects", value: projects });
    } catch (error) {
      if (projectListRequestIdRef.current === requestId) dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      if (projectListRequestIdRef.current === requestId) dispatch({ type: "SET", key: "isLoadingProjects", value: false });
    }
  }

  function beginProjectRename(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "renamingProjectId", value: item.id });
    dispatch({ type: "SET", key: "projectRenameValue", value: item.display_name });
  }

  function cancelProjectRename() {
    dispatch({ type: "SET", key: "renamingProjectId", value: null });
    dispatch({ type: "SET", key: "projectRenameValue", value: "" });
  }

  async function renameProject(e: React.FormEvent, projectId: string) {
    e.preventDefault();
    const displayName = state.projectRenameValue.trim();
    if (!displayName) { dispatch({ type: "SET", key: "notice", value: "Enter a project name." }); return; }
    dispatch({ type: "SET", key: "projectActionId", value: projectId });
    try {
      const updated = await api.renameProject(projectId, displayName);
      dispatch({ type: "SET", key: "projects", value: state.projects.map((item) => item.id === updated.id ? updated : item) });
      if (state.project?.id === updated.id) dispatch({ type: "SET", key: "project", value: updated });
      cancelProjectRename();
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  async function archiveProject(item: Project) {
    if (!window.confirm(`Archive ${item.display_name}? Its chats and files will remain available if you restore it.`)) return;
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      await api.archiveProject(item.id);
      const activeProjects = await api.projects("active");
      dispatch({ type: "SET", key: "projects", value: activeProjects });
      if (state.project?.id === item.id) {
        if (activeProjects[0]) await activateProject(activeProjects[0]);
        else dispatch({ type: "CLEAR_WORKSPACE" });
      }
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  async function restoreProject(item: Project) {
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      const restored = await api.restoreProject(item.id);
      updateProjectListState("active");
      dispatch({ type: "SET", key: "projects", value: await api.projects("active") });
      await activateProject(restored);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  async function removeProject(item: Project) {
    if (!window.confirm(`Remove ${item.display_name} from the project list? Its chats and local data will be kept.`)) return;
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      await api.removeProject(item.id);
      const activeProjects = await api.projects("active");
      dispatch({ type: "SET", key: "projects", value: activeProjects });
      if (state.project?.id === item.id) {
        if (activeProjects[0]) await activateProject(activeProjects[0]);
        else dispatch({ type: "CLEAR_WORKSPACE" });
      }
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  async function restoreProjectToList(item: Project) {
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      const restored = await api.restoreProjectToList(item.id);
      updateProjectListState("active");
      dispatch({ type: "SET", key: "projects", value: await api.projects("active") });
      await activateProject(restored);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  async function deleteProject(item: Project) {
    if (!window.confirm(`Delete all HyperAgent data for ${item.display_name}? Chats, runs, approvals, artifacts, and runtime history will be permanently removed. The local folder will not be changed.`)) return;
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      await api.deleteProject(item.id);
      const listedProjects = await api.projects(state.projectListState);
      dispatch({ type: "SET", key: "projects", value: listedProjects });
      if (state.project?.id === item.id) {
        const activeProjects = state.projectListState === "active" ? listedProjects : await api.projects("active");
        if (activeProjects[0]) await activateProject(activeProjects[0]);
        else dispatch({ type: "CLEAR_WORKSPACE" });
      }
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  function persistProjectOrder(nextOrder: Project[]) {
    const listState = projectListStateRef.current;
    const queue = projectOrderQueuesRef.current.get(listState) || new LatestOrderWriteQueue<Project[]>();
    projectOrderQueuesRef.current.set(listState, queue);
    void queue.submit({
      write: () => api.reorderProjects(listState, nextOrder.map((item) => item.id)),
      reconcile: () => api.projects(listState),
      onCommit: (savedProjects) => {
        if (projectListStateRef.current === listState) dispatch({ type: "SET", key: "projects", value: savedProjects });
      },
      onError: (error) => dispatch({ type: "SET", key: "notice", value: `Unable to save project order: ${(error as Error).message}` }),
    });
  }

  function pinProjectToTop(item: Project) {
    const sourceIndex = state.projects.findIndex((project) => project.id === item.id);
    if (sourceIndex <= 0) {
      dispatch({ type: "SET", key: "openProjectMenuId", value: null });
      return;
    }
    const nextOrder = arrayMove(state.projects, sourceIndex, 0);
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projects", value: nextOrder });
    persistProjectOrder(nextOrder);
  }

  async function openProjectDirectory(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    try {
      await api.openProjectDirectory(item.id);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  function beginProjectSort(event: DragStartEvent) {
    setActiveProjectDragId(String(event.active.id));
  }

  function finishProjectSort(event: DragEndEvent) {
    setActiveProjectDragId(null);
    const overId = event.over?.id;
    if (!overId || event.active.id === overId) return;
    const sourceIndex = state.projects.findIndex((item) => item.id === event.active.id);
    const targetIndex = state.projects.findIndex((item) => item.id === overId);
    if (sourceIndex < 0 || targetIndex < 0) return;
    const nextOrder = arrayMove(state.projects, sourceIndex, targetIndex);
    dispatch({ type: "SET", key: "projects", value: nextOrder });
    persistProjectOrder(nextOrder);
  }

  async function persistConversationOrder(
    projectId: string,
    stateFilter: ConversationState,
    nextOrder: Conversation[],
  ) {
    const queueKey = `${projectId}:${stateFilter}`;
    const queue = conversationOrderQueuesRef.current.get(queueKey) || new LatestOrderWriteQueue<Conversation[]>();
    conversationOrderQueuesRef.current.set(queueKey, queue);
    void queue.submit({
      write: () => api.reorderConversations(projectId, stateFilter, nextOrder.map((item) => item.id)),
      reconcile: () => api.conversations(projectId, stateFilter),
      onCommit: (saved) => dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items: saved }),
      onError: (error) => dispatch({ type: "SET", key: "notice", value: `Unable to save chat order: ${(error as Error).message}` }),
    });
  }

  function pinConversationToTop(item: Conversation) {
    const stateFilter = item.lifecycle_state;
    const currentOrder = state.conversationLists[item.project_id]?.[stateFilter] || [];
    const sourceIndex = currentOrder.findIndex((conversation) => conversation.id === item.id);
    if (sourceIndex <= 0) {
      dispatch({ type: "SET", key: "openConversationMenuId", value: null });
      return;
    }
    const nextOrder = arrayMove(currentOrder, sourceIndex, 0);
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId: item.project_id, stateFilter, items: nextOrder });
    persistConversationOrder(item.project_id, stateFilter, nextOrder);
  }

  function beginConversationSort(projectId: string, event: DragStartEvent) {
    setActiveConversationDrag({ projectId, conversationId: String(event.active.id) });
  }

  function finishConversationSort(projectId: string, stateFilter: ConversationState, event: DragEndEvent) {
    setActiveConversationDrag(null);
    const overId = event.over?.id;
    if (!overId || event.active.id === overId) return;
    const currentOrder = state.conversationLists[projectId]?.[stateFilter] || [];
    const sourceIndex = currentOrder.findIndex((item) => item.id === event.active.id);
    const targetIndex = currentOrder.findIndex((item) => item.id === overId);
    if (sourceIndex < 0 || targetIndex < 0) return;
    const nextOrder = arrayMove(currentOrder, sourceIndex, targetIndex);
    dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items: nextOrder });
    persistConversationOrder(projectId, stateFilter, nextOrder);
  }

  async function toggleFolder(item: TreeItem) {
    if (!state.project || item.kind !== "directory") return;
    const next = new Set(state.expanded);
    if (next.has(item.path)) { next.delete(item.path); dispatch({ type: "SET_EXPANDED", value: next }); return; }
    try {
      const result = state.children[item.path] ? { items: state.children[item.path] } : await api.tree(state.project.id, item.path);
      dispatch({ type: "SET_CHILDREN", value: { ...state.children, [item.path]: result.items } });
      next.add(item.path);
      dispatch({ type: "SET_EXPANDED", value: next });
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function togglePreview() {
    const nextOpen = !state.previewOpen;
    dispatch({ type: "SET", key: "previewOpen", value: nextOpen });
    if (!nextOpen || !state.project || state.tree.length) return;
    try {
      const root = await api.tree(state.project.id);
      dispatch({ type: "SET", key: "tree", value: root.items });
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  // ── Conversation list ─────────────────────────────────────────────────────

  async function refreshConversationList(projectId: string, stateFilter = conversationStateRef.current) {
    const items = await api.conversations(projectId, stateFilter);
    dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items });
    return items;
  }

  async function loadProjectConversations(projectId: string, stateFilter = conversationStateRef.current, force = false) {
    const cached = state.conversationLists[projectId]?.[stateFilter];
    if (!force && cached) return cached;
    const loading = new Set(state.loadingConversationProjectIds);
    loading.add(projectId);
    dispatch({ type: "SET_LOADING_CONVERSATION_PROJECTS", value: loading });
    try {
      return await refreshConversationList(projectId, stateFilter);
    } finally {
      const nextLoading = new Set(loading);
      nextLoading.delete(projectId);
      dispatch({ type: "SET_LOADING_CONVERSATION_PROJECTS", value: nextLoading });
    }
  }

  async function expandProject(item: Project, force = false, initialConversations?: Conversation[]) {
    const expanded = new Set(state.expandedProjectIds);
    const wasExpanded = expanded.has(item.id);
    if (wasExpanded && !force) {
      expanded.delete(item.id);
      dispatch({ type: "SET_EXPANDED_PROJECTS", value: expanded });
      return;
    }
    expanded.add(item.id);
    dispatch({ type: "SET_EXPANDED_PROJECTS", value: expanded });
    if (state.project?.id !== item.id) await activateProject(item, initialConversations);
    if (initialConversations) {
      dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId: item.id, stateFilter: "active", items: initialConversations });
      return;
    }
    try {
      await loadProjectConversations(item.id);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function changeConversationListState(nextState: ConversationState) {
    if (nextState === state.conversationListState) return;
    const previousState = state.conversationListState;
    updateConversationListState(nextState);
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "renamingConversationId", value: null });
    dispatch({ type: "SET", key: "isLoadingConversations", value: true });
    try {
      await forEachWithConcurrency([...state.expandedProjectIds], 4, (projectId) => loadProjectConversations(projectId, nextState).then(() => undefined));
    } catch (error) {
      updateConversationListState(previousState);
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "isLoadingConversations", value: false });
    }
  }

  // ── Conversation detail ───────────────────────────────────────────────────

  async function createConversation(projectId = state.project?.id) {
    if (!projectId) return;
    const defaultProfile = state.profiles.find((p) => p.is_default) || state.profiles[0];
    const model = defaultProfile?.model || state.catalogs[defaultProfile?.id || ""]?.[0] || null;
    try {
      const next = await api.createConversation(projectId, defaultProfile ? { model_profile_id: defaultProfile.id, model_id: model } : undefined);
      updateConversationListState("active");
      const project = state.projects.find((item) => item.id === projectId) || state.project;
      if (project) await expandProject(project, true);
      await refreshConversationList(projectId, "active");
      await selectConversation(next.id, project || undefined);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function selectConversation(id: string, owner?: Project) {
    if (owner && state.project?.id !== owner.id) await activateProject(owner);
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
      const detail = await api.conversation(id);
      if (selectionRequestIdRef.current !== selectionRequestId || selectedConversationIdRef.current !== id) return;
      dispatch({ type: "SET_CONVERSATION", value: detail });
      const detailActiveRunId = activeRunId(detail.runs);
      if (detailActiveRunId) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: id, active: true, runId: detailActiveRunId });
      else if (!detail.conversation.active_run_status) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: id, active: false });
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

  // ── Conversation actions ──────────────────────────────────────────────────

  function beginRename(item: Conversation) {
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "renamingConversationId", value: item.id });
    dispatch({ type: "SET", key: "renameValue", value: item.title });
  }

  function cancelRename() {
    dispatch({ type: "SET", key: "renamingConversationId", value: null });
  }

  async function renameConversation(e: React.FormEvent, conversationId: string) {
    e.preventDefault();
    const title = state.renameValue.trim();
    if (!title) { dispatch({ type: "SET", key: "notice", value: "Enter a chat name." }); return; }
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
    if (item.active_run_status) { dispatch({ type: "SET", key: "notice", value: "Cancel the active Run before archiving this chat." }); return; }
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "conversationActionId", value: item.id });
    try {
      await api.archiveConversation(item.id);
      dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: item.id });
      if (state.project) await refreshConversationList(state.project.id);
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
      updateConversationListState("active");
      if (state.project) await refreshConversationList(state.project.id, "active");
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  function requestConversationDeletion(item: Conversation) {
    if (item.active_run_status) { dispatch({ type: "SET", key: "notice", value: "Cancel the active Run before deleting this chat." }); return; }
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "pendingDeletion", value: { id: item.id, title: item.title } });
  }

  async function deleteConversation() {
    if (!state.pendingDeletion) return;
    const target = state.pendingDeletion;
    dispatch({ type: "SET", key: "conversationActionId", value: target.id });
    try {
      await api.deleteConversation(target.id);
      dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: target.id });
      dispatch({ type: "SET", key: "pendingDeletion", value: null });
      if (state.project) await refreshConversationList(state.project.id);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  // ── Run — send / cancel ───────────────────────────────────────────────────

  function applyAssistantDelta(conversationId: string, runId: string, text: string) {
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (selectedConversationIdRef.current !== conversationId || current.conversation.id !== conversationId) return current;
      const messages = [...current.messages];
      const assistantIndex = messages.reduce(
        (latest, message, index) => message.role === "assistant" && message.run_id === runId ? index : latest,
        -1,
      );
      if (assistantIndex >= 0) {
        messages[assistantIndex] = { ...messages[assistantIndex], content: messages[assistantIndex].content + text };
      } else {
        const run = current.runs.find((item) => item.id === runId);
        const anchorIndex = run ? messages.findIndex((message) => message.id === runAnchorMessageId(run, messages)) : messages.length - 1;
        messages.splice(anchorIndex + 1, 0, { id: `stream-${runId}`, run_id: runId, role: "assistant", content: text, state: "streaming", created_at: new Date().toISOString() });
      }
      return { ...current, messages };
    }});
  }

  function watchRun(conversationId: string, runId: string) {
    if (watchedRunIdsRef.current.has(runId)) return;
    watchedRunIdsRef.current.add(runId);
    dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: true, runId });
    let finished = false;
    const finishRun = async () => {
      if (finished) return;
      finished = true;
      stream.close();
      watchedRunIdsRef.current.delete(runId);
      const refreshed = await api.conversation(conversationId);
      if (selectedConversationIdRef.current === conversationId) dispatch({ type: "SET_CONVERSATION", value: refreshed });
      await refreshConversationList(refreshed.conversation.project_id);
      const nextRun = activeRun(refreshed.runs);
      if (nextRun && nextRun.id !== runId) {
        watchRun(conversationId, nextRun.id);
      } else {
        dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: false, runId });
      }
    };
    const stream = api.events(runId, (kind, payload) => {
      if (kind === "assistant_delta") applyAssistantDelta(conversationId, runId, payload.payload.text);
      if (kind === "error") dispatch({ type: "SET", key: "notice", value: payload.payload.message });
      if (["completed", "error", "cancelled", "end"].includes(kind)) {
        if (kind === "end") void finishRun();
      }
    });
  }

  async function send(content: string) {
    if (!state.conversation || !content.trim() || state.isLoadingConversation || isArchivedConversation) return;
    const conversationId = state.conversation.conversation.id;
    const messageContent = content.trim();
    shouldFollowTranscriptRef.current = true;
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content: messageContent, state: "complete", created_at: new Date().toISOString() };
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, messages: [...current.messages, optimistic] } : current });
    try {
      const result = await api.send(conversationId, messageContent);
      const runResult = result.run;
      if (!result.message?.id || !runResult?.id) {
        throw new Error("The local Runtime returned an invalid message response. Restart the backend and try again.");
      }
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? {
        ...current,
        messages: current.messages.map((message) => message.id === optimistic.id ? result.message : message),
        runs: current.runs.some((run) => run.id === runResult.id) ? current.runs : [runResult, ...current.runs],
      } : current });
      dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === conversationId ? { ...item, active_run_status: runResult.status } : item) });
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, conversation: { ...current.conversation, active_run_status: runResult.status } } : current });
      if (!result.queued) watchRun(conversationId, runResult.id);
    } catch (error) {
      dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: false });
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function cancel() {
    if (!state.conversation || !selectedConversationActiveRunId || isCancellingSelectedRun) return;
    const runId = selectedConversationActiveRunId;
    dispatch({ type: "SET", key: "cancellingRunIds", value: new Set(state.cancellingRunIds).add(runId) });
    try {
      await api.cancel(runId);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      dispatch({ type: "SET", key: "cancellingRunIds", value: (() => { const next = new Set(state.cancellingRunIds); next.delete(runId); return next; })() });
    }
  }

  // ── Model ─────────────────────────────────────────────────────────────────

  const activeModel = useMemo(() => state.profiles.find((p) => p.is_default) || state.profiles[0], [state.profiles]);
  const selectedProfile = useMemo(() => {
    const boundProfileId = state.conversation?.conversation.model_profile_id;
    return state.profiles.find((p) => p.id === boundProfileId) || activeModel;
  }, [state.profiles, activeModel, state.conversation?.conversation.model_profile_id]);
  const selectedProfileId = selectedProfile?.id || "";
  const availableModelIds = useMemo(() => {
    if (!selectedProfile) return [];
    const bound = state.conversation?.conversation;
    const ids = [selectedProfile.model, ...(state.catalogs[selectedProfile.id] || [])];
    if (bound?.model_profile_id === selectedProfile.id && bound.model_id) ids.unshift(bound.model_id);
    return [...new Set(ids.filter(Boolean))];
  }, [selectedProfile, state.catalogs, state.conversation?.conversation.model_profile_id, state.conversation?.conversation.model_id]);
  const isBoundToSelectedProfile = Boolean(state.conversation?.conversation.model_profile_id && state.conversation.conversation.model_profile_id === selectedProfile?.id);
  const selectedModelId = isBoundToSelectedProfile
    ? state.conversation?.conversation.model_id || selectedProfile?.model || availableModelIds[0] || ""
    : selectedProfile?.model || availableModelIds[0] || "";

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

  async function changeConversationProfile(profileId: string) {
    const profile = state.profiles.find((p) => p.id === profileId);
    if (!profile) return;
    await updateConversationModel(profile.id, profile.model || state.catalogs[profile.id]?.[0] || null);
  }

  async function changeConversationModel(modelId: string) {
    if (!selectedProfile || !modelId) return;
    await updateConversationModel(selectedProfile.id, modelId);
  }

  // ── Render ────────────────────────────────────────────────────────────────

  if (state.showSettings) {
    return <Settings
      profiles={state.profiles}
      theme={state.theme}
      resolvedTheme={resolvedTheme}
      onClose={() => dispatch({ type: "SET", key: "showSettings", value: false })}
      onThemeChange={(theme) => dispatch({ type: "SET_THEME", value: theme })}
      onSaved={refreshProfiles}
    />;
  }

  return <main className={`shell${state.previewOpen ? " preview-open" : ""}`} data-theme={resolvedTheme} onContextMenu={(event) => { if (shouldSuppressWorkspaceContextMenu(event.target)) event.preventDefault(); }}>
    <div ref={conversationDragOverlayRootRef} className="conversation-drag-overlay-root" />
    <WorkspaceSidebar projectListState={state.projectListState} isChoosingFolder={state.isChoosingFolder} isLoadingConversations={state.isLoadingConversations} conversationListState={state.conversationListState} theme={state.theme} resolvedTheme={resolvedTheme} onOpenProject={() => void openProject()} onProjectListStateChange={(nextState) => void changeProjectListState(nextState)} onConversationListStateChange={(nextState) => void changeConversationListState(nextState)} onOpenSettings={() => dispatch({ type: "SET", key: "showSettings", value: true })} onToggleTheme={toggleTheme}>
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
        onBeginProjectRename={beginProjectRename}
        onCancelProjectRename={cancelProjectRename}
        onRenameProject={renameProject}
        onActivateProject={activateProject}
        onExpandProject={expandProject}
        onCreateConversation={createConversation}
        onRestoreProject={restoreProject}
        onRestoreProjectToList={restoreProjectToList}
        onDeleteProject={deleteProject}
        onOpenProjectDirectory={openProjectDirectory}
        onPinProjectToTop={pinProjectToTop}
        onArchiveProject={archiveProject}
        onRemoveProject={removeProject}
        onProjectSortStart={beginProjectSort}
        onProjectSortCancel={() => setActiveProjectDragId(null)}
        onProjectSortEnd={finishProjectSort}
        onConversationSortStart={beginConversationSort}
        onConversationSortCancel={() => setActiveConversationDrag(null)}
        onConversationSortEnd={finishConversationSort}
        onSelectConversation={selectConversation}
        onBeginConversationRename={beginRename}
        onRenameConversation={renameConversation}
        onConversationRenameValueChange={(value) => dispatch({ type: "SET", key: "renameValue", value })}
        onCancelConversationRename={cancelRename}
        onArchiveConversation={archiveConversation}
        onRestoreConversation={restoreConversation}
        onRequestConversationDeletion={requestConversationDeletion}
        onPinConversationToTop={pinConversationToTop}
      />
    </WorkspaceSidebar>
    <section className="workbench">
      <header className="conversation-header">
        <div><span className="eyebrow">{state.project ? state.project.display_name : "LOCAL WORKSPACE"}</span><h1>{state.conversation?.conversation.title || "Workspace chats"}</h1></div>
        <div className="header-actions">
          {state.conversation && <div className="conversation-model">
            <label className="conversation-model-field"><span>API PROFILE</span><select aria-label="Chat API profile" value={selectedProfileId} onChange={(e) => void changeConversationProfile(e.target.value)} disabled={state.isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || state.isChangingModel || !state.profiles.length}><option value="">{state.profiles.length ? "Choose an API profile" : "Demo mode"}</option>{state.profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.name}</option>)}</select></label>
            <label className="conversation-model-field"><span>MODEL ID</span><select aria-label="Chat model ID" value={selectedModelId} onChange={(e) => void changeConversationModel(e.target.value)} disabled={state.isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || state.isChangingModel || !selectedProfile || !availableModelIds.length}><option value="">{availableModelIds.length ? "Choose a model" : "No models configured"}</option>{availableModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label>
          </div>}
          <button type="button" className="preview-toggle" onClick={() => void togglePreview()} title={state.previewOpen ? "Close preview" : "Open preview"} aria-label={state.previewOpen ? "Close preview" : "Open preview"} aria-pressed={state.previewOpen}>{state.previewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</button>
          <button type="button" className="theme-toggle mobile-theme-toggle" onClick={toggleTheme} aria-label={`Switch to ${resolvedTheme === "dark" ? "light" : "dark"} theme`} aria-pressed={resolvedTheme === "light"} title={`Switch to ${resolvedTheme === "dark" ? "light" : "dark"} theme`}>{state.theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />}</button>
        </div>
      </header>
      {state.isLoadingConversation ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>Loading chat...</h2></section> : !state.conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>Start in a project.</h2><p>{state.project ? "Create a chat to bind its history and runtime state to this working directory." : welcome}</p>{state.project && <button className="primary" onClick={() => void createConversation()}>New chat</button>}</section> : <>
        {isArchivedConversation && <div className="archived-conversation-notice" role="status">This chat is archived. Restore it from its menu before sending messages or changing its model.</div>}
        <div className="transcript" ref={transcriptRef} onScroll={(e) => updateTranscriptFollowState(e.currentTarget)}>{state.conversation.messages.length ? state.conversation.messages.map((message) => <Fragment key={message.id}><MessageView message={message} />{currentRun && runAnchorMessageId(currentRun, state.conversation!.messages) === message.id && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</Fragment>) : <div className="start-copy">This chat is ready. Its Deep Agents thread has been created but no model request has been made.</div>}{currentRun && !state.conversation.messages.some((message) => message.id === runAnchorMessageId(currentRun, state.conversation!.messages)) && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</div>
        <Composer conversationId={state.conversation.conversation.id} queueCount={queuedMessageCount} archived={isArchivedConversation} runActive={isSelectedConversationRunning} cancelling={isCancellingSelectedRun} canStop={Boolean(selectedConversationActiveRunId)} onSend={send} onCancel={() => void cancel()} />
      </>}
    </section>
    {state.previewOpen && <aside className="preview-rail">
      <div className="preview-head"><div><span>PREVIEW</span><strong title={state.project?.canonical_path}>{state.project?.display_name || "No project selected"}</strong></div><button type="button" onClick={() => void togglePreview()} title="Close preview" aria-label="Close preview"><PanelRightClose size={16} /></button></div>
      {state.project ? <><nav className="tree preview-tree">{state.tree.map((item) => <TreeNode key={item.path} item={item} depth={0} expanded={state.expanded} children={state.children} onToggle={toggleFolder} />)}</nav><div className="preview-empty">Select a file to inspect it here.</div></> : <div className="empty-rail">Select a project to browse its files.</div>}
    </aside>}
    {state.notice && <div className="notice" role="alert"><span>{state.notice}</span><button onClick={() => dispatch({ type: "SET", key: "notice", value: null })}>Dismiss</button></div>}
    {state.pendingDeletion && <DeleteConversationDialog conversation={state.pendingDeletion} deleting={state.conversationActionId === state.pendingDeletion.id} onCancel={() => dispatch({ type: "SET", key: "pendingDeletion", value: null })} onConfirm={deleteConversation} />}
  </main>;
}
