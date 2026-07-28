import { Fragment, useEffect, useLayoutEffect, useMemo, useReducer, useRef, type MouseEventHandler, type ReactNode } from "react";
import { closestCenter, DndContext, DragEndEvent, DragOverlay, DragStartEvent, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { arrayMove, SortableContext, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Archive, ArchiveRestore, Check, FolderOpen, FolderPlus, GripVertical, ListMinus, MoreHorizontal, Pencil, Pin, Trash2, X } from "lucide-react";
import { api, ConversationState, Detail, Profile, Project, ProjectListState, TreeItem } from "./api";
import type { Conversation, Message, Run } from "./api";
import { ConversationRow } from "./ConversationRow";
import { DeleteConversationDialog } from "./DeleteDialog";
import type { PendingDeletion } from "./DeleteDialog";
import { Settings } from "./Settings";
import { MessageView } from "./MessageView";
import { TreeNode } from "./TreeNode";

const welcome = "Open a local project to create a chat. HyperAgent keeps each chat, Run, approval, and Deep Agents thread binding inside that project context.";
const THEME_STORAGE_KEY = "hyperagent-theme";
const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const EXECUTING_RUN_STATUSES = new Set(["resolving", "running", "waiting_approval", "resuming"]);

type Theme = "dark" | "light";
function activeRun(runs: Run[]) { return runs.find((run) => EXECUTING_RUN_STATUSES.has(run.status)) || runs.find((run) => ACTIVE_RUN_STATUSES.has(run.status)) || null; }
function activeRunId(runs: Run[]) { return activeRun(runs)?.id || null; }
function runAnchorMessageId(run: Run, messages: Message[]) {
  return messages.filter((message) => message.role === "user" && message.run_id === run.id).at(-1)?.id || run.trigger_message_id;
}

type ProjectSortableRowProps = {
  item: Project;
  selected: boolean;
  disabled: boolean;
  onContextMenu: MouseEventHandler<HTMLDivElement>;
  children: ReactNode;
};

function ProjectSortableRow({ item, selected, disabled, onContextMenu, children }: ProjectSortableRowProps) {
  const { attributes, isDragging, listeners, setActivatorNodeRef, setNodeRef, transform, transition } = useSortable({ id: item.id, disabled });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return <div ref={setNodeRef} style={style} className={`project-row${selected ? " selected" : ""}${isDragging ? " dragging" : ""}`} onContextMenu={onContextMenu}>
    <button type="button" ref={setActivatorNodeRef} className="project-drag-handle" disabled={disabled} {...attributes} {...listeners} title="Drag to reorder" aria-label={`Drag ${item.display_name} to reorder`}><GripVertical size={14} /></button>
    {children}
  </div>;
}

function ProjectDragOverlay({ item }: { item: Project }) {
  return <div className="project-drag-overlay"><GripVertical size={14} /><strong>{item.display_name}</strong></div>;
}

// ── State ──────────────────────────────────────────────────────────────────

type State = {
  projects: Project[];
  project: Project | null;
  conversations: Conversation[];
  conversation: Detail | null;
  tree: TreeItem[];
  expanded: Set<string>;
  children: Record<string, TreeItem[]>;
  draft: string;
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
  openConversationMenuId: string | null;
  renamingConversationId: string | null;
  renameValue: string;
  conversationActionId: string | null;
  pendingDeletion: PendingDeletion | null;
  theme: Theme;
};

const initialConversationIds = new Set<string>();
const initialCancellingIds = new Set<string>();

function initialState(): State {
  return {
    projects: [],
    project: null,
    conversations: [],
    conversation: null,
    tree: [],
    expanded: new Set(),
    children: {},
    draft: "",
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
    openConversationMenuId: null,
    renamingConversationId: null,
    renameValue: "",
    conversationActionId: null,
    pendingDeletion: null,
    theme: (() => {
      if (typeof window === "undefined") return "dark" as Theme;
      try { return window.localStorage.getItem(THEME_STORAGE_KEY) === "light" ? "light" as Theme : "dark" as Theme; }
      catch { return "dark" as Theme; }
    })(),
  };
}

// ── Actions ─────────────────────────────────────────────────────────────────

type Action =
  | { type: "SET"; key: keyof State; value: State[keyof State] }
  | { type: "SET_CONVERSATION"; value: Detail | null; transform?: (current: Detail) => Detail }
  | { type: "SET_CONVERSATIONS"; value: Conversation[] | ((prev: Conversation[]) => Conversation[]) }
  | { type: "SET_EXPANDED"; value: Set<string> }
  | { type: "SET_CHILDREN"; value: Record<string, TreeItem[]> }
  | { type: "SET_DRAFT"; value: string }
  | { type: "SET_CATALOGS"; value: Record<string, string[]> }
  | { type: "MARK_CONVERSATION_RUN"; conversationId: string; active: boolean; runId?: string | null }
  | { type: "CLEAR_SELECTED_CONVERSATION"; conversationId: string }
  | { type: "SET_THEME"; value: Theme }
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

    case "SET_EXPANDED":
      return { ...state, expanded: action.value };

    case "SET_CHILDREN":
      return { ...state, children: action.value };

    case "SET_DRAFT":
      return { ...state, draft: action.value };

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
      return { ...state, selectedConversationId: null, isLoadingConversation: false, conversation: null, draft: "" };

    case "SET_THEME":
      return { ...state, theme: action.value };

    case "CLEAR_WORKSPACE":
      return { ...state, project: null, conversations: [], conversation: null, tree: [], children: {}, expanded: new Set(), selectedConversationId: null, isLoadingConversation: false, draft: "" };

    case "RESET_WORKSPACE":
      return {
        ...state,
        project: action.project,
        conversations: action.conversations,
        conversationListState: "active" as ConversationState,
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
      };

    default:
      return state;
  }
}

// ── Component ───────────────────────────────────────────────────────────────

export function App() {
  const [state, dispatch] = useReducer(reducer, null, initialState);

  const transcriptRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectionRequestIdRef = useRef(0);
  const conversationStateRef = useRef<ConversationState>("active");
  const watchedRunIdsRef = useRef(new Set<string>());
  const [activeProjectDragId, setActiveProjectDragId] = useReducer((_: string | null, value: string | null) => value, null);
  const projectSortSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));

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

  function applyConversationUpdate(updated: Conversation) {
    dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item) });
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === updated.id ? { ...current, conversation: { ...current.conversation, ...updated } } : current });
  }

  useEffect(() => { void bootstrap(); }, []);

  useEffect(() => {
    const closeMenus = (event: globalThis.PointerEvent) => {
      const menuType = event.target instanceof Element ? event.target.closest<HTMLElement>("[data-action-menu]")?.dataset.actionMenu : undefined;
      if (menuType !== "project") dispatch({ type: "SET", key: "openProjectMenuId", value: null });
      if (menuType !== "conversation") dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    };
    document.addEventListener("pointerdown", closeMenus);
    return () => document.removeEventListener("pointerdown", closeMenus);
  }, []);

  useEffect(() => {
    try { window.localStorage.setItem(THEME_STORAGE_KEY, state.theme); }
    catch { /* localStorage unavailable */ }
  }, [state.theme]);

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
      if (savedProjects[0]) await activateProject(savedProjects[0]);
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
    const data = initialConversations ? { project: next, conversations: initialConversations } : await api.project(next.id);
    const root = await api.tree(next.id);
    selectionRequestIdRef.current += 1;
    selectedConversationIdRef.current = null;
    dispatch({ type: "RESET_WORKSPACE", project: data.project, conversations: data.conversations, treeRoot: root.items });
  }

  async function openProject() {
    dispatch({ type: "SET", key: "isChoosingFolder", value: true });
    dispatch({ type: "SET", key: "notice", value: null });
    try {
      const data = await api.chooseProjectFolder();
      if (data.cancelled || !data.project || !data.conversations) return;
      dispatch({ type: "SET", key: "projectListState", value: "active" });
      dispatch({ type: "SET", key: "projects", value: await api.projects() });
      await activateProject(data.project, data.conversations);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "isChoosingFolder", value: false });
    }
  }

  async function changeProjectListState(nextState: ProjectListState) {
    if (nextState === state.projectListState) return;
    dispatch({ type: "SET", key: "projectListState", value: nextState });
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "renamingProjectId", value: null });
    dispatch({ type: "SET", key: "isLoadingProjects", value: true });
    try {
      dispatch({ type: "SET", key: "projects", value: await api.projects(nextState) });
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "isLoadingProjects", value: false });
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
      dispatch({ type: "SET", key: "projectListState", value: "active" });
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
      dispatch({ type: "SET", key: "projectListState", value: "active" });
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

  async function persistProjectOrder(previousOrder: Project[], nextOrder: Project[]) {
    if (!previousOrder || !nextOrder || previousOrder === nextOrder) return;
    try {
      const savedProjects = await api.reorderProjects(state.projectListState, nextOrder.map((item) => item.id));
      dispatch({ type: "SET", key: "projects", value: savedProjects });
    } catch (error) {
      dispatch({ type: "SET", key: "projects", value: previousOrder });
      dispatch({ type: "SET", key: "notice", value: `Unable to save project order: ${(error as Error).message}` });
    }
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
    void persistProjectOrder(state.projects, nextOrder);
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
    void persistProjectOrder(state.projects, nextOrder);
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

  // ── Conversation list ─────────────────────────────────────────────────────

  async function refreshConversationList(projectId: string, stateFilter = conversationStateRef.current) {
    const items = await api.conversations(projectId, stateFilter);
    if (state.project?.id === projectId && conversationStateRef.current === stateFilter) dispatch({ type: "SET_CONVERSATIONS", value: items });
    return items;
  }

  async function changeConversationListState(nextState: ConversationState) {
    if (nextState === state.conversationListState || !state.project) return;
    const previousState = state.conversationListState;
    updateConversationListState(nextState);
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "renamingConversationId", value: null });
    dispatch({ type: "SET", key: "isLoadingConversations", value: true });
    try {
      await refreshConversationList(state.project.id, nextState);
    } catch (error) {
      updateConversationListState(previousState);
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "isLoadingConversations", value: false });
    }
  }

  // ── Conversation detail ───────────────────────────────────────────────────

  async function createConversation() {
    if (!state.project) return;
    const defaultProfile = state.profiles.find((p) => p.is_default) || state.profiles[0];
    const model = defaultProfile?.model || state.catalogs[defaultProfile?.id || ""]?.[0] || null;
    try {
      const next = await api.createConversation(state.project.id, defaultProfile ? { model_profile_id: defaultProfile.id, model_id: model } : undefined);
      updateConversationListState("active");
      dispatch({ type: "SET_CONVERSATIONS", value: await api.conversations(state.project.id, "active") });
      await selectConversation(next.id);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function selectConversation(id: string) {
    const selectionRequestId = ++selectionRequestIdRef.current;
    const previousConversation = state.conversation;
    const previousConversationId = selectedConversationIdRef.current;
    try {
      shouldFollowTranscriptRef.current = true;
      selectedConversationIdRef.current = id;
      dispatch({ type: "SET", key: "selectedConversationId", value: id });
      dispatch({ type: "SET", key: "isLoadingConversation", value: true });
      dispatch({ type: "SET_CONVERSATION", value: null });
      dispatch({ type: "SET_DRAFT", value: "" });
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
    dispatch({ type: "SET_DRAFT", value: "" });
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

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (!state.conversation || !state.draft.trim() || state.isLoadingConversation || isArchivedConversation) return;
    const conversationId = state.conversation.conversation.id;
    const content = state.draft.trim();
    shouldFollowTranscriptRef.current = true;
    dispatch({ type: "SET_DRAFT", value: "" });
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content, state: "complete", created_at: new Date().toISOString() };
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, messages: [...current.messages, optimistic] } : current });
    try {
      const result = await api.send(conversationId, content);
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

  return <main className="shell" data-theme={state.theme} onContextMenu={(event) => event.preventDefault()}>
    <aside className="project-rail">
      <div className="brand"><span className="brand-mark">H</span><span>HyperAgent</span><span className="beta">LOCAL</span></div>
      <div className="rail-head"><span>PROJECTS</span><button type="button" disabled={state.isChoosingFolder} onClick={openProject} title="Open local folder" aria-label="Open local folder">{state.isChoosingFolder ? "Opening..." : <FolderPlus size={16} />}</button></div>
      <div className="project-filter" role="tablist" aria-label="Project state"><button type="button" className={state.projectListState === "active" ? "active" : ""} onClick={() => void changeProjectListState("active")} aria-selected={state.projectListState === "active"}>Active</button><button type="button" className={state.projectListState === "archived" ? "active" : ""} onClick={() => void changeProjectListState("archived")} aria-selected={state.projectListState === "archived"}>Archived</button><button type="button" className={state.projectListState === "removed" ? "active" : ""} onClick={() => void changeProjectListState("removed")} aria-selected={state.projectListState === "removed"}>Removed</button></div>
      <DndContext sensors={projectSortSensors} collisionDetection={closestCenter} onDragStart={beginProjectSort} onDragCancel={() => setActiveProjectDragId(null)} onDragEnd={finishProjectSort}>
        <nav className="project-list" aria-busy={state.isLoadingProjects}>
        {state.projects.length ? <SortableContext items={state.projects.map((item) => item.id)} strategy={verticalListSortingStrategy}>{state.projects.map((item) => {
          if (state.renamingProjectId === item.id) {
            return <form key={item.id} className="project-rename" onSubmit={(event) => void renameProject(event, item.id)}>
              <input value={state.projectRenameValue} onChange={(event) => dispatch({ type: "SET", key: "projectRenameValue", value: event.target.value })} autoFocus aria-label="Project name" />
              <button type="submit" disabled={state.projectActionId === item.id} title="Save project name" aria-label="Save project name"><Check size={14} /></button>
              <button type="button" onClick={cancelProjectRename} title="Cancel rename" aria-label="Cancel rename"><X size={14} /></button>
            </form>;
          }
          return <ProjectSortableRow
            key={item.id}
            item={item}
            selected={state.project?.id === item.id}
            disabled={Boolean(state.projectActionId)}
            onContextMenu={(event) => { event.preventDefault(); dispatch({ type: "SET", key: "openProjectMenuId", value: item.id }); }}
          >
            <button type="button" className="project-select" disabled={item.archived || item.removed || state.projectActionId === item.id} onClick={() => void activateProject(item)} title={item.canonical_path}><span>{item.display_name}</span></button>
            <button type="button" className="project-menu-trigger" data-action-menu="project" disabled={state.projectActionId === item.id} onClick={() => dispatch({ type: "SET", key: "openProjectMenuId", value: state.openProjectMenuId === item.id ? null : item.id })} onContextMenu={(event) => { event.preventDefault(); dispatch({ type: "SET", key: "openProjectMenuId", value: item.id }); }} title="Project actions" aria-label={`Project actions for ${item.display_name}`}><MoreHorizontal size={16} /></button>
            {state.openProjectMenuId === item.id && <div className="project-menu" data-action-menu="project">{item.removed ? <><button type="button" onClick={() => void restoreProjectToList(item)}><ArchiveRestore size={14} /> Restore to list</button><button type="button" onClick={() => void deleteProject(item)}><Trash2 size={14} /> Delete data</button></> : item.archived ? <><button type="button" onClick={() => void restoreProject(item)}><ArchiveRestore size={14} /> Restore</button><button type="button" onClick={() => void deleteProject(item)}><Trash2 size={14} /> Delete data</button></> : <><button type="button" onClick={() => void openProjectDirectory(item)}><FolderOpen size={14} /> Open folder</button><button type="button" disabled={state.projects[0]?.id === item.id} onClick={() => pinProjectToTop(item)}><Pin size={14} /> Pin to top</button><button type="button" onClick={() => beginProjectRename(item)}><Pencil size={14} /> Rename</button><button type="button" onClick={() => void archiveProject(item)}><Archive size={14} /> Archive</button><button type="button" onClick={() => void removeProject(item)}><ListMinus size={14} /> Remove</button><button type="button" onClick={() => void deleteProject(item)}><Trash2 size={14} /> Delete data</button></>}</div>}
          </ProjectSortableRow>;
        })}</SortableContext> : <div className="project-empty">{state.projectListState === "archived" ? "No archived projects." : state.projectListState === "removed" ? "No removed projects." : "Open a local folder to add a project."}</div>}
        </nav>
        <DragOverlay>{activeProjectDragId ? <ProjectDragOverlay item={state.projects.find((item) => item.id === activeProjectDragId)!} /> : null}</DragOverlay>
      </DndContext>
      {state.project ? <section className="project-explorer"><div className="explorer-head"><span>FILES</span><strong title={state.project.canonical_path}>{state.project.display_name}</strong></div><nav className="tree">{state.tree.map((item) => <TreeNode key={item.path} item={item} depth={0} expanded={state.expanded} children={state.children} onToggle={toggleFolder} />)}</nav></section> : <div className="empty-rail">Select a project to establish the working context.</div>}
    </aside>
    <aside className="conversation-rail">
      <div className="rail-head"><span>CHATS</span><button disabled={!state.project || state.isLoadingConversations} onClick={createConversation}>New chat</button></div>
      {state.project && <><div className="workspace-label">{state.project.display_name}</div><div className="conversation-toolbar"><label className="conversation-state-filter"><span>SHOW</span><select aria-label="Chat state" value={state.conversationListState} onChange={(e) => void changeConversationListState(e.target.value as ConversationState)} disabled={state.isLoadingConversations}><option value="active">Active</option><option value="archived">Archived</option></select></label></div></>}
      <div className="conversation-list" aria-busy={state.isLoadingConversations}>{state.conversations.length ? state.conversations.map((item) => <ConversationRow key={item.id} item={item} selected={state.selectedConversationId === item.id} runActive={Boolean(item.active_run_status) || state.runningConversationIds.has(item.id)} menuOpen={state.openConversationMenuId === item.id} renaming={state.renamingConversationId === item.id} renameValue={state.renameValue} busy={state.conversationActionId === item.id} onSelect={selectConversation} onToggleMenu={(id) => dispatch({ type: "SET", key: "openConversationMenuId", value: state.openConversationMenuId === id ? null : id })} onOpenMenu={(id) => dispatch({ type: "SET", key: "openConversationMenuId", value: id })} onBeginRename={beginRename} onRename={renameConversation} onRenameValueChange={(v) => dispatch({ type: "SET", key: "renameValue", value: v })} onCancelRename={cancelRename} onArchive={archiveConversation} onRestore={restoreConversation} onDelete={requestConversationDeletion} />) : <div className="conversation-empty">{state.project ? `No ${state.conversationListState} chats.` : "Choose a project to view chats."}</div>}</div>
      <div className="rail-footer"><div className="rail-footer-actions"><button onClick={() => dispatch({ type: "SET", key: "showSettings", value: true })}>Model settings</button><button type="button" className="theme-toggle" onClick={() => dispatch({ type: "SET_THEME", value: state.theme === "dark" ? "light" : "dark" })} aria-label={`Switch to ${state.theme === "dark" ? "light" : "dark"} theme`} aria-pressed={state.theme === "light"} title={`Switch to ${state.theme === "dark" ? "light" : "dark"} theme`}><span aria-hidden="true">{state.theme === "dark" ? "☀" : "☾"}</span></button></div><span>{activeModel ? activeModel.name : "Demo mode"}</span></div>
    </aside>
    <section className="workbench">
      <header className="conversation-header">
        <div><span className="eyebrow">{state.project ? state.project.display_name : "LOCAL WORKSPACE"}</span><h1>{state.conversation?.conversation.title || "Workspace chats"}</h1></div>
        <div className="header-actions">
          {state.conversation && <div className="conversation-model">
            <label className="conversation-model-field"><span>API PROFILE</span><select aria-label="Chat API profile" value={selectedProfileId} onChange={(e) => void changeConversationProfile(e.target.value)} disabled={state.isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || state.isChangingModel || !state.profiles.length}><option value="">{state.profiles.length ? "Choose an API profile" : "Demo mode"}</option>{state.profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.name}</option>)}</select></label>
            <label className="conversation-model-field"><span>MODEL ID</span><select aria-label="Chat model ID" value={selectedModelId} onChange={(e) => void changeConversationModel(e.target.value)} disabled={state.isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || state.isChangingModel || !selectedProfile || !availableModelIds.length}><option value="">{availableModelIds.length ? "Choose a model" : "No models configured"}</option>{availableModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label>
          </div>}
          <button type="button" className="theme-toggle mobile-theme-toggle" onClick={() => dispatch({ type: "SET_THEME", value: state.theme === "dark" ? "light" : "dark" })} aria-label={`Switch to ${state.theme === "dark" ? "light" : "dark"} theme`} aria-pressed={state.theme === "light"} title={`Switch to ${state.theme === "dark" ? "light" : "dark"} theme`}><span aria-hidden="true">{state.theme === "dark" ? "☀" : "☾"}</span></button>
        </div>
      </header>
      {state.isLoadingConversation ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>Loading chat...</h2></section> : !state.conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>Start in a project.</h2><p>{state.project ? "Create a chat to bind its history and runtime state to this working directory." : welcome}</p>{state.project && <button className="primary" onClick={createConversation}>New chat</button>}</section> : <>
        {isArchivedConversation && <div className="archived-conversation-notice" role="status">This chat is archived. Restore it from its menu before sending messages or changing its model.</div>}
        <div className="transcript" ref={transcriptRef} onScroll={(e) => updateTranscriptFollowState(e.currentTarget)}>{state.conversation.messages.length ? state.conversation.messages.map((message) => <Fragment key={message.id}><MessageView message={message} />{currentRun && runAnchorMessageId(currentRun, state.conversation!.messages) === message.id && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</Fragment>) : <div className="start-copy">This chat is ready. Its Deep Agents thread has been created but no model request has been made.</div>}{currentRun && !state.conversation.messages.some((message) => message.id === runAnchorMessageId(currentRun, state.conversation!.messages)) && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</div>
        <form className="composer" onSubmit={send}><div className="queue-status" role="status">Queue: {queuedMessageCount}{queuedMessageCount === 1 ? " message" : " messages"}</div><div className="composer-input-wrap"><textarea value={state.draft} onChange={(e) => dispatch({ type: "SET_DRAFT", value: e.target.value })} placeholder={isArchivedConversation ? "Restore this chat to continue" : isSelectedConversationRunning ? "Run active — type to queue a reply" : "Ask about this project..."} disabled={isArchivedConversation} rows={2} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }} />{isSelectedConversationRunning ? (isCancellingSelectedRun ? <span className="composer-btn cancelling">Stopping…</span> : <button type="button" className="composer-btn stop" onClick={cancel} disabled={!selectedConversationActiveRunId} title="Stop run" aria-label="Stop run"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><circle cx="12" cy="12" r="10"/><rect x="8" y="8" width="8" height="8" rx="1" fill="currentColor" stroke="none"/></svg></button>) : <button type="submit" className="composer-btn send" disabled={!state.draft.trim() || isArchivedConversation} title="Send message" aria-label="Send message"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="8"/><polyline points="9 11 12 8 15 11"/></svg></button>}</div></form>
      </>}
    </section>
    {state.notice && <div className="notice" role="alert"><span>{state.notice}</span><button onClick={() => dispatch({ type: "SET", key: "notice", value: null })}>Dismiss</button></div>}
    {state.pendingDeletion && <DeleteConversationDialog conversation={state.pendingDeletion} deleting={state.conversationActionId === state.pendingDeletion.id} onCancel={() => dispatch({ type: "SET", key: "pendingDeletion", value: null })} onConfirm={deleteConversation} />}
    {state.showSettings && <Settings profiles={state.profiles} onClose={() => dispatch({ type: "SET", key: "showSettings", value: false })} onSaved={refreshProfiles} />}
  </main>;
}
