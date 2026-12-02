import { useEffect, useRef, type Dispatch, type FormEvent, type MutableRefObject } from "react";
import { arrayMove } from "@dnd-kit/sortable";
import type { DragEndEvent, DragStartEvent } from "@dnd-kit/core";
import { api, type Conversation, type ConversationState, type Project, type ProjectListState } from "./api";
import { forEachWithConcurrency } from "./async-pool";
import { LatestOrderWriteQueue } from "./order-write-queue";
import { previewWorkspaceKey, type AppAction, type AppState } from "./app-state";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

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
  const { t } = useI18n();
  const stateRef = useRef(state);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  function updateConversationListState(nextState: ConversationState) {
    conversationStateRef.current = nextState;
    dispatch({ type: "SET", key: "conversationListState", value: nextState });
  }

  function updateProjectListState(nextState: ProjectListState) {
    projectListStateRef.current = nextState;
    dispatch({ type: "SET", key: "projectListState", value: nextState });
  }

  async function activateProject(next: Project, initialConversations?: Conversation[], loadIfMissing = true) {
    const stateFilter = conversationStateRef.current;
    const current = stateRef.current;
    const cached = current.conversationLists[next.id]?.[stateFilter];
    const conversations = initialConversations ?? cached ?? [];
    selectionRequestIdRef.current += 1;
    selectedConversationIdRef.current = null;
    dispatch({ type: "RESET_WORKSPACE", project: next, conversations });
    if (!loadIfMissing || initialConversations || (cached && cached.length > 0)) return;
    try {
      await loadProjectConversations(next.id, stateFilter, true);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    }
  }

  async function openProject(projectName?: string): Promise<Project | null> {
    dispatch({ type: "SET", key: "isChoosingFolder", value: true });
    dispatch({ type: "SET", key: "notice", value: null });
    try {
      const data = IS_WEB_MODE
        ? await createWebProject(projectName)
        : await api.chooseProjectFolder();
      if (data.cancelled || !data.project || !data.conversations) return null;
      updateProjectListState("active");
      dispatch({ type: "SET", key: "projects", value: await api.projects() });
      await expandProject(data.project, true, data.conversations);
      return data.project;
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      return null;
    } finally {
      dispatch({ type: "SET", key: "isChoosingFolder", value: false });
    }
  }

  async function createWebProject(projectName?: string): Promise<{ cancelled: boolean; project?: Project; conversations?: Conversation[] }> {
    const name = projectName?.trim();
    if (!name) return { cancelled: true };
    const result = await api.createWebProject(name);
    return { cancelled: false, ...result };
  }

  async function changeProjectListState(nextState: ProjectListState) {
    if (nextState === projectListStateRef.current) return;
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
      dispatch({ type: "SET", key: "notice", value: t("chat.enterProjectName") });
      return;
    }
    dispatch({ type: "SET", key: "projectActionId", value: projectId });
    try {
      const updated = await api.renameProject(projectId, displayName);
      const current = stateRef.current;
      dispatch({ type: "SET", key: "projects", value: current.projects.map((item) => item.id === updated.id ? updated : item) });
      if (current.project?.id === updated.id) dispatch({ type: "SET", key: "project", value: updated });
      cancelProjectRename();
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "projectActionId", value: null });
    }
  }

  async function archiveProject(item: Project) {
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      await api.archiveProject(item.id);
      const activeProjects = await api.projects("active");
      dispatch({ type: "SET", key: "projects", value: activeProjects });
      if (stateRef.current.project?.id === item.id) {
        if (activeProjects[0]) await activateProject(activeProjects[0]);
        else dispatch({ type: "CLEAR_WORKSPACE" });
      }
      return true;
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      return false;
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
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      await api.removeProject(item.id);
      const activeProjects = await api.projects("active");
      dispatch({ type: "SET", key: "projects", value: activeProjects });
      if (stateRef.current.project?.id === item.id) {
        if (activeProjects[0]) await activateProject(activeProjects[0]);
        else dispatch({ type: "CLEAR_WORKSPACE" });
      }
      return true;
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      return false;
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
    dispatch({ type: "SET", key: "openProjectMenuId", value: null });
    dispatch({ type: "SET", key: "projectActionId", value: item.id });
    try {
      await api.deleteProject(item.id);
      const current = stateRef.current;
      const listedProjects = await api.projects(current.projectListState);
      dispatch({ type: "SET", key: "projects", value: listedProjects });
      if (stateRef.current.project?.id === item.id) {
        const activeProjects = stateRef.current.projectListState === "active" ? listedProjects : await api.projects("active");
        if (activeProjects[0]) await activateProject(activeProjects[0]);
        else dispatch({ type: "CLEAR_WORKSPACE" });
      }
      return true;
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      return false;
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
      onError: (error) => dispatch({ type: "SET", key: "notice", value: t("chat.saveProjectOrderFailed", { message: (error as Error).message }) }),
    });
  }

  function pinProjectToTop(item: Project) {
    const currentProjects = stateRef.current.projects;
    const sourceIndex = currentProjects.findIndex((project) => project.id === item.id);
    if (sourceIndex <= 0) {
      dispatch({ type: "SET", key: "openProjectMenuId", value: null });
      return;
    }
    const nextOrder = arrayMove(currentProjects, sourceIndex, 0);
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
    const currentProjects = stateRef.current.projects;
    const sourceIndex = currentProjects.findIndex((item) => item.id === event.active.id);
    const targetIndex = currentProjects.findIndex((item) => item.id === overId);
    if (sourceIndex < 0 || targetIndex < 0) return;
    const nextOrder = arrayMove(currentProjects, sourceIndex, targetIndex);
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
      onError: (error) => dispatch({ type: "SET", key: "notice", value: t("chat.saveChatOrderFailed", { message: (error as Error).message }) }),
    });
  }

  function pinConversationToTop(item: Conversation, currentOrderOverride?: Conversation[]) {
    const stateFilter = item.lifecycle_state;
    const currentOrder = currentOrderOverride ?? stateRef.current.conversationLists[item.project_id]?.[stateFilter] ?? [];
    const sourceIndex = currentOrder.findIndex((conversation) => conversation.id === item.id);
    if (sourceIndex === 0) {
      dispatch({ type: "SET", key: "openConversationMenuId", value: null });
      return;
    }
    const nextOrder = sourceIndex < 0
      ? [item, ...currentOrder]
      : arrayMove(currentOrder, sourceIndex, 0);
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
    const currentOrder = stateRef.current.conversationLists[projectId]?.[stateFilter] || [];
    const sourceIndex = currentOrder.findIndex((item) => item.id === event.active.id);
    const targetIndex = currentOrder.findIndex((item) => item.id === overId);
    if (sourceIndex < 0 || targetIndex < 0) return;
    const nextOrder = arrayMove(currentOrder, sourceIndex, targetIndex);
    dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items: nextOrder });
    persistConversationOrder(projectId, stateFilter, nextOrder);
  }

  function togglePreview() {
    if (!state.project) return;
    const workspaceKey = previewWorkspaceKey(state.project.id, state.selectedConversationId);
    if (!workspaceKey) return;
    dispatch({ type: "SET_PREVIEW_OPEN", workspaceKey, value: !state.previewOpenByWorkspace[workspaceKey] });
  }

  async function refreshConversationList(projectId: string, stateFilter = conversationStateRef.current) {
    const items = await api.conversations(projectId, stateFilter);
    dispatch({ type: "SET_PROJECT_CONVERSATIONS", projectId, stateFilter, items });
    return items;
  }

  async function loadProjectConversations(projectId: string, stateFilter = conversationStateRef.current, force = false) {
    const cached = stateRef.current.conversationLists[projectId]?.[stateFilter];
    if (!force && cached && cached.length > 0) return cached;
    const loading = new Set(stateRef.current.loadingConversationProjectIds);
    loading.add(projectId);
    dispatch({ type: "SET_LOADING_CONVERSATION_PROJECTS", value: loading });
    try {
      return await refreshConversationList(projectId, stateFilter);
    } finally {
      const nextLoading = new Set(stateRef.current.loadingConversationProjectIds);
      nextLoading.delete(projectId);
      dispatch({ type: "SET_LOADING_CONVERSATION_PROJECTS", value: nextLoading });
    }
  }

  async function expandProject(item: Project, force = false, initialConversations?: Conversation[]) {
    const expanded = new Set(stateRef.current.expandedProjectIds);
    const wasExpanded = expanded.has(item.id);
    if (wasExpanded && !force) {
      expanded.delete(item.id);
      dispatch({ type: "SET_EXPANDED_PROJECTS", value: expanded });
      return;
    }
    expanded.add(item.id);
    dispatch({ type: "SET_EXPANDED_PROJECTS", value: expanded });
    if (stateRef.current.project?.id !== item.id) await activateProject(item, initialConversations, false);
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
    if (nextState === conversationStateRef.current) return;
    const previousState = conversationStateRef.current;
    updateConversationListState(nextState);
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "renamingConversationId", value: null });
    dispatch({ type: "SET", key: "isLoadingConversations", value: true });
    try {
      const visibleProjectIds = new Set(stateRef.current.projects.map((project) => project.id));
      const expandedVisibleProjectIds = [...stateRef.current.expandedProjectIds].filter((projectId) => visibleProjectIds.has(projectId));
      await forEachWithConcurrency(expandedVisibleProjectIds, 4, (projectId) => loadProjectConversations(projectId, nextState).then(() => undefined));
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
    togglePreview,
    updateConversationListState,
    updateProjectListState,
  };
}
