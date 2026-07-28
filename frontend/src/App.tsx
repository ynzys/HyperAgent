import { Fragment, useEffect, useLayoutEffect, useMemo, useReducer, useRef, type MouseEventHandler, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { closestCenter, DndContext, DragEndEvent, DragOverlay, DragStartEvent, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { arrayMove, SortableContext, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Archive, ArchiveRestore, Check, ChevronDown, ChevronRight, FolderOpen, FolderPlus, GripVertical, ListMinus, MoreHorizontal, PanelRightClose, PanelRightOpen, Pencil, Pin, Plus, Trash2, X } from "lucide-react";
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
  details?: ReactNode;
};

function ProjectSortableRow({ item, selected, disabled, onContextMenu, children, details }: ProjectSortableRowProps) {
  const { attributes, isDragging, listeners, setActivatorNodeRef, setNodeRef, transform, transition } = useSortable({ id: item.id, disabled });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return <div ref={setNodeRef} style={style} className={`project-sortable${isDragging ? " dragging" : ""}`}>
    <div className={`project-row${selected ? " selected" : ""}`} onContextMenu={onContextMenu}>
      <button type="button" ref={setActivatorNodeRef} className="project-drag-handle" disabled={disabled} {...attributes} {...listeners} title="Drag to reorder" aria-label={`Drag ${item.display_name} to reorder`}><GripVertical size={14} /></button>
      {children}
    </div>
    {details}
  </div>;
}

function ProjectDragOverlay({ item }: { item: Project }) {
  return <div className="project-drag-overlay"><GripVertical size={14} /><strong>{item.display_name}</strong></div>;
}

type ConversationSortableRowProps = {
  item: Conversation;
  disabled: boolean;
  children: ReactNode;
};

function ConversationSortableRow({ item, disabled, children }: ConversationSortableRowProps) {
  const { attributes, isDragging, listeners, setActivatorNodeRef, setNodeRef, transform, transition } = useSortable({ id: item.id, disabled });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return <div ref={setNodeRef} style={style} className={`chat-sortable${isDragging ? " dragging" : ""}`}>
    <button type="button" ref={setActivatorNodeRef} className="chat-drag-handle" disabled={disabled} {...attributes} {...listeners} title="Drag to reorder" aria-label={`Drag ${item.title} to reorder`}><GripVertical size={13} /></button>
    {children}
  </div>;
}

function ConversationDragOverlay({ item }: { item: Conversation }) {
  return <div className="conversation-drag-overlay"><GripVertical size={13} /><strong>{item.title}</strong></div>;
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
  previewOpen: boolean;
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
    conversationLists: {},
    expandedProjectIds: new Set(),
    loadingConversationProjectIds: new Set(),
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
    previewOpen: false,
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
  | { type: "SET_PROJECT_CONVERSATIONS"; projectId: string; stateFilter: ConversationState; items: Conversation[] }
  | { type: "PATCH_CACHED_CONVERSATION"; value: Conversation }
  | { type: "SET_EXPANDED_PROJECTS"; value: Set<string> }
  | { type: "SET_LOADING_CONVERSATION_PROJECTS"; value: Set<string> }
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
      return { ...state, project: null, conversations: [], conversation: null, tree: [], children: {}, expanded: new Set(), expandedProjectIds: new Set(), selectedConversationId: null, isLoadingConversation: false, draft: "" };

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

  const transcriptRef = useRef<HTMLDivElement>(null);
  const conversationDragOverlayRootRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectionRequestIdRef = useRef(0);
  const conversationStateRef = useRef<ConversationState>("active");
  const watchedRunIdsRef = useRef(new Set<string>());
  const [activeProjectDragId, setActiveProjectDragId] = useReducer((_: string | null, value: string | null) => value, null);
  const [activeConversationDrag, setActiveConversationDrag] = useReducer((_: { projectId: string; conversationId: string } | null, value: { projectId: string; conversationId: string } | null) => value, null);
  const projectSortSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));
  const conversationSortSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));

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
      dispatch({ type: "SET", key: "projectListState", value: "active" });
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

  async function persistConversationOrder(
    projectId: string,
    stateFilter: ConversationState,
    previousOrder: Conversation[],
    nextOrder: Conversation[],
  ) {
    try {
      const saved = await api.reorderConversations(projectId, stateFilter, nextOrder.map((item) => item.id));
      dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items: saved });
    } catch (error) {
      dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items: previousOrder });
      dispatch({ type: "SET", key: "notice", value: `Unable to save chat order: ${(error as Error).message}` });
    }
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
    void persistConversationOrder(item.project_id, stateFilter, currentOrder, nextOrder);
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
    void persistConversationOrder(projectId, stateFilter, currentOrder, nextOrder);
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
      await Promise.all([...state.expandedProjectIds].map((projectId) => loadProjectConversations(projectId, nextState)));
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

  return <main className={`shell${state.previewOpen ? " preview-open" : ""}`} data-theme={state.theme} onContextMenu={(event) => event.preventDefault()}>
    <div ref={conversationDragOverlayRootRef} className="conversation-drag-overlay-root" />
    <aside className="navigation-rail">
      <div className="brand"><span className="brand-mark">H</span><span>HyperAgent</span><span className="beta">LOCAL</span></div>
      <div className="rail-head"><span>PROJECTS</span><button type="button" disabled={state.isChoosingFolder} onClick={openProject} title="Open local folder" aria-label="Open local folder">{state.isChoosingFolder ? "Opening..." : <FolderPlus size={16} />}</button></div>
      <div className="project-filter" role="tablist" aria-label="Project state"><button type="button" className={state.projectListState === "active" ? "active" : ""} onClick={() => void changeProjectListState("active")} aria-selected={state.projectListState === "active"}>Active</button><button type="button" className={state.projectListState === "archived" ? "active" : ""} onClick={() => void changeProjectListState("archived")} aria-selected={state.projectListState === "archived"}>Archived</button><button type="button" className={state.projectListState === "removed" ? "active" : ""} onClick={() => void changeProjectListState("removed")} aria-selected={state.projectListState === "removed"}>Removed</button></div>
      <div className="chat-navigation-head"><span>CHATS</span><label className="conversation-state-filter"><select aria-label="Chat state" value={state.conversationListState} onChange={(e) => void changeConversationListState(e.target.value as ConversationState)} disabled={state.isLoadingConversations}><option value="active">Active</option><option value="archived">Archived</option></select></label></div>
      <DndContext sensors={projectSortSensors} collisionDetection={closestCenter} onDragStart={beginProjectSort} onDragCancel={() => setActiveProjectDragId(null)} onDragEnd={finishProjectSort}>
        <nav className="project-list project-chat-list" aria-busy={state.isLoadingProjects}>
        {state.projects.length ? <SortableContext items={state.projects.map((item) => item.id)} strategy={verticalListSortingStrategy}>{state.projects.map((item) => {
          if (state.renamingProjectId === item.id) {
            return <form key={item.id} className="project-rename" onSubmit={(event) => void renameProject(event, item.id)}>
              <input value={state.projectRenameValue} onChange={(event) => dispatch({ type: "SET", key: "projectRenameValue", value: event.target.value })} autoFocus aria-label="Project name" />
              <button type="submit" disabled={state.projectActionId === item.id} title="Save project name" aria-label="Save project name"><Check size={14} /></button>
              <button type="button" onClick={cancelProjectRename} title="Cancel rename" aria-label="Cancel rename"><X size={14} /></button>
            </form>;
          }
          const chats = state.conversationLists[item.id]?.[state.conversationListState] || [];
          const activeDraggedChat = activeConversationDrag?.projectId === item.id
            ? chats.find((chat) => chat.id === activeConversationDrag.conversationId)
            : undefined;
          return <ProjectSortableRow
            key={item.id}
            item={item}
            selected={state.project?.id === item.id}
            disabled={Boolean(state.projectActionId)}
            onContextMenu={(event) => { event.preventDefault(); dispatch({ type: "SET", key: "openProjectMenuId", value: item.id }); }}
            details={state.expandedProjectIds.has(item.id) ? <div className="project-chat-group" aria-busy={state.loadingConversationProjectIds.has(item.id)}>
              {state.loadingConversationProjectIds.has(item.id) ? <div className="conversation-empty">Loading chats...</div> : chats.length ? <DndContext sensors={conversationSortSensors} collisionDetection={closestCenter} onDragStart={(event) => beginConversationSort(item.id, event)} onDragCancel={() => setActiveConversationDrag(null)} onDragEnd={(event) => finishConversationSort(item.id, state.conversationListState, event)}>
                <SortableContext items={chats.map((chat) => chat.id)} strategy={verticalListSortingStrategy}>
                  {chats.map((chat) => <ConversationSortableRow key={chat.id} item={chat} disabled={Boolean(state.conversationActionId)}>
                    <ConversationRow item={chat} selected={state.selectedConversationId === chat.id} runActive={Boolean(chat.active_run_status) || state.runningConversationIds.has(chat.id)} menuOpen={state.openConversationMenuId === chat.id} renaming={state.renamingConversationId === chat.id} renameValue={state.renameValue} busy={state.conversationActionId === chat.id} onSelect={(conversationId) => selectConversation(conversationId, item)} onToggleMenu={(id) => dispatch({ type: "SET", key: "openConversationMenuId", value: state.openConversationMenuId === id ? null : id })} onOpenMenu={(id) => dispatch({ type: "SET", key: "openConversationMenuId", value: id })} onBeginRename={beginRename} onRename={renameConversation} onRenameValueChange={(v) => dispatch({ type: "SET", key: "renameValue", value: v })} onCancelRename={cancelRename} onArchive={archiveConversation} onRestore={restoreConversation} onDelete={requestConversationDeletion} onPinToTop={pinConversationToTop} />
                  </ConversationSortableRow>)}
                </SortableContext>
                {activeDraggedChat && conversationDragOverlayRootRef.current && createPortal(
                  <DragOverlay><ConversationDragOverlay item={activeDraggedChat} /></DragOverlay>,
                  conversationDragOverlayRootRef.current,
                )}
              </DndContext> : <div className="conversation-empty">No {state.conversationListState} chats.</div>}
            </div> : undefined}
          >
            <div className="project-main">
              <button type="button" className="project-expand" disabled={item.removed || state.projectActionId === item.id} onClick={() => void expandProject(item)} title={state.expandedProjectIds.has(item.id) ? "Collapse chats" : "Expand chats"} aria-label={`${state.expandedProjectIds.has(item.id) ? "Collapse" : "Expand"} chats for ${item.display_name}`}>{state.expandedProjectIds.has(item.id) ? <ChevronDown size={15} /> : <ChevronRight size={15} />}</button>
              <button type="button" className="project-select" disabled={item.archived || item.removed || state.projectActionId === item.id} onClick={() => void activateProject(item)} title={item.canonical_path}><span>{item.display_name}</span></button>
              <button type="button" className="project-new-chat" disabled={item.archived || item.removed || state.projectActionId === item.id} onClick={() => void createConversation(item.id)} title="New chat" aria-label={`New chat in ${item.display_name}`}><Plus size={14} /></button>
            </div>
            <button type="button" className="project-menu-trigger" data-action-menu="project" disabled={state.projectActionId === item.id} onClick={() => dispatch({ type: "SET", key: "openProjectMenuId", value: state.openProjectMenuId === item.id ? null : item.id })} onContextMenu={(event) => { event.preventDefault(); dispatch({ type: "SET", key: "openProjectMenuId", value: item.id }); }} title="Project actions" aria-label={`Project actions for ${item.display_name}`}><MoreHorizontal size={16} /></button>
            {state.openProjectMenuId === item.id && <div className="project-menu" data-action-menu="project">{item.removed ? <><button type="button" onClick={() => void restoreProjectToList(item)}><ArchiveRestore size={14} /> Restore to list</button><button type="button" onClick={() => void deleteProject(item)}><Trash2 size={14} /> Delete data</button></> : item.archived ? <><button type="button" onClick={() => void restoreProject(item)}><ArchiveRestore size={14} /> Restore</button><button type="button" onClick={() => void deleteProject(item)}><Trash2 size={14} /> Delete data</button></> : <><button type="button" onClick={() => void openProjectDirectory(item)}><FolderOpen size={14} /> Open folder</button><button type="button" disabled={state.projects[0]?.id === item.id} onClick={() => pinProjectToTop(item)}><Pin size={14} /> Pin to top</button><button type="button" onClick={() => beginProjectRename(item)}><Pencil size={14} /> Rename</button><button type="button" onClick={() => void archiveProject(item)}><Archive size={14} /> Archive</button><button type="button" onClick={() => void removeProject(item)}><ListMinus size={14} /> Remove</button><button type="button" onClick={() => void deleteProject(item)}><Trash2 size={14} /> Delete data</button></>}</div>}
          </ProjectSortableRow>;
        })}</SortableContext> : <div className="project-empty">{state.projectListState === "archived" ? "No archived projects." : state.projectListState === "removed" ? "No removed projects." : "Open a local folder to add a project."}</div>}
        </nav>
        <DragOverlay>{activeProjectDragId ? <ProjectDragOverlay item={state.projects.find((item) => item.id === activeProjectDragId)!} /> : null}</DragOverlay>
      </DndContext>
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
          <button type="button" className="preview-toggle" onClick={() => void togglePreview()} title={state.previewOpen ? "Close preview" : "Open preview"} aria-label={state.previewOpen ? "Close preview" : "Open preview"} aria-pressed={state.previewOpen}>{state.previewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</button>
          <button type="button" className="theme-toggle mobile-theme-toggle" onClick={() => dispatch({ type: "SET_THEME", value: state.theme === "dark" ? "light" : "dark" })} aria-label={`Switch to ${state.theme === "dark" ? "light" : "dark"} theme`} aria-pressed={state.theme === "light"} title={`Switch to ${state.theme === "dark" ? "light" : "dark"} theme`}><span aria-hidden="true">{state.theme === "dark" ? "☀" : "☾"}</span></button>
        </div>
      </header>
      {state.isLoadingConversation ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>Loading chat...</h2></section> : !state.conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>Start in a project.</h2><p>{state.project ? "Create a chat to bind its history and runtime state to this working directory." : welcome}</p>{state.project && <button className="primary" onClick={() => void createConversation()}>New chat</button>}</section> : <>
        {isArchivedConversation && <div className="archived-conversation-notice" role="status">This chat is archived. Restore it from its menu before sending messages or changing its model.</div>}
        <div className="transcript" ref={transcriptRef} onScroll={(e) => updateTranscriptFollowState(e.currentTarget)}>{state.conversation.messages.length ? state.conversation.messages.map((message) => <Fragment key={message.id}><MessageView message={message} />{currentRun && runAnchorMessageId(currentRun, state.conversation!.messages) === message.id && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</Fragment>) : <div className="start-copy">This chat is ready. Its Deep Agents thread has been created but no model request has been made.</div>}{currentRun && !state.conversation.messages.some((message) => message.id === runAnchorMessageId(currentRun, state.conversation!.messages)) && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</div>
        <form className="composer" onSubmit={send}><div className="queue-status" role="status">Queue: {queuedMessageCount}{queuedMessageCount === 1 ? " message" : " messages"}</div><div className="composer-input-wrap"><textarea value={state.draft} onChange={(e) => dispatch({ type: "SET_DRAFT", value: e.target.value })} placeholder={isArchivedConversation ? "Restore this chat to continue" : isSelectedConversationRunning ? "Run active — type to queue a reply" : "Ask about this project..."} disabled={isArchivedConversation} rows={2} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }} />{isSelectedConversationRunning ? (isCancellingSelectedRun ? <span className="composer-btn cancelling">Stopping…</span> : <button type="button" className="composer-btn stop" onClick={cancel} disabled={!selectedConversationActiveRunId} title="Stop run" aria-label="Stop run"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><circle cx="12" cy="12" r="10"/><rect x="8" y="8" width="8" height="8" rx="1" fill="currentColor" stroke="none"/></svg></button>) : <button type="submit" className="composer-btn send" disabled={!state.draft.trim() || isArchivedConversation} title="Send message" aria-label="Send message"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="8"/><polyline points="9 11 12 8 15 11"/></svg></button>}</div></form>
      </>}
    </section>
    {state.previewOpen && <aside className="preview-rail">
      <div className="preview-head"><div><span>PREVIEW</span><strong title={state.project?.canonical_path}>{state.project?.display_name || "No project selected"}</strong></div><button type="button" onClick={() => void togglePreview()} title="Close preview" aria-label="Close preview"><PanelRightClose size={16} /></button></div>
      {state.project ? <><nav className="tree preview-tree">{state.tree.map((item) => <TreeNode key={item.path} item={item} depth={0} expanded={state.expanded} children={state.children} onToggle={toggleFolder} />)}</nav><div className="preview-empty">Select a file to inspect it here.</div></> : <div className="empty-rail">Select a project to browse its files.</div>}
    </aside>}
    {state.notice && <div className="notice" role="alert"><span>{state.notice}</span><button onClick={() => dispatch({ type: "SET", key: "notice", value: null })}>Dismiss</button></div>}
    {state.pendingDeletion && <DeleteConversationDialog conversation={state.pendingDeletion} deleting={state.conversationActionId === state.pendingDeletion.id} onCancel={() => dispatch({ type: "SET", key: "pendingDeletion", value: null })} onConfirm={deleteConversation} />}
    {state.showSettings && <Settings profiles={state.profiles} onClose={() => dispatch({ type: "SET", key: "showSettings", value: false })} onSaved={refreshProfiles} />}
  </main>;
}
