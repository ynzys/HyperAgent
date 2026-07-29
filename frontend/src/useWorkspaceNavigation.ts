import type { Dispatch, FormEvent, MutableRefObject } from "react";
import { arrayMove } from "@dnd-kit/sortable";
import type { DragEndEvent, DragStartEvent } from "@dnd-kit/core";
import { api, type Conversation, type ConversationState, type Project, type ProjectListState, type TreeItem } from "./api";
import { forEachWithConcurrency } from "./async-pool";
import { LatestOrderWriteQueue } from "./order-write-queue";
import type { AppAction, AppState } from "./app-state";

export type ActiveConversationDrag = { projectId: string; conversationId: string } | null;

type WorkspaceNavigationOptions = {
  state: AppState;
  dispatch: Dispatch<AppAction>;
  conversationStateRef: MutableRefObject<ConversationState>;
  projectListStateRef: MutableRefObject<ProjectListState>;
  projectListRequestIdRef: MutableRefObject<number>;
  projectOrderQueuesRef: MutableRefObject<Map<ProjectListState, LatestOrderWriteQueue<Project[]>>>;
  conversationOrderQueuesRef: MutableRefObject<Map<string, LatestOrderWriteQueue<Conversation[]>>>;
  selectedConversationIdRef: MutableRefObject<string | null>;
  selectionRequestIdRef: MutableRefObject<number>;
  setActiveProjectDragId: (value: string | null) => void;
  setActiveConversationDrag: (value: ActiveConversationDrag) => void;
};

export function useWorkspaceNavigation({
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
}: WorkspaceNavigationOptions) {
  function updateConversationListState(nextState: ConversationState) {
    conversationStateRef.current = nextState;
    dispatch({ type: "SET", key: "conversationListState", value: nextState });
  }

  function updateProjectListState(nextState: ProjectListState) {
    projectListStateRef.current = nextState;
    dispatch({ type: "SET", key: "projectListState", value: nextState });
  }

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

  async function renameProject(event: FormEvent, projectId: string) {
    event.preventDefault();
    const displayName = state.projectRenameValue.trim();
    if (!displayName) {
      dispatch({ type: "SET", key: "notice", value: "Enter a project name." });
      return;
    }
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

  function persistConversationOrder(projectId: string, stateFilter: ConversationState, nextOrder: Conversation[]) {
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
    if (next.has(item.path)) {
      next.delete(item.path);
      dispatch({ type: "SET_EXPANDED", value: next });
      return;
    }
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

  return {
    activateProject,
    archiveProject,
    beginConversationSort,
    beginProjectRename,
    beginProjectSort,
    cancelProjectRename,
    changeConversationListState,
    changeProjectListState,
    deleteProject,
    expandProject,
    finishConversationSort,
    finishProjectSort,
    loadProjectConversations,
    openProject,
    openProjectDirectory,
    pinConversationToTop,
    pinProjectToTop,
    refreshConversationList,
    removeProject,
    renameProject,
    restoreProject,
    restoreProjectToList,
    toggleFolder,
    togglePreview,
    updateConversationListState,
    updateProjectListState,
  };
}
