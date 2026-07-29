import { Fragment, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { Monitor, Moon, PanelRightClose, PanelRightOpen, Sun } from "lucide-react";
import { api, type Conversation, type Detail, type ModelCatalog, type Profile, type Project, type ProjectListState } from "./api";
import { DeleteConversationDialog } from "./DeleteDialog";
import type { PendingDeletion } from "./DeleteDialog";
import { Settings } from "./Settings";
import { MessageView } from "./MessageView";
import { Composer } from "./Composer";
import { modelCapabilityVersionKey } from "./model-capability-key";
import { TreeNode } from "./TreeNode";
import { WorkspaceSidebar } from "./WorkspaceSidebar";
import { WorkspaceProjectList } from "./WorkspaceProjectList";
import { shouldSuppressWorkspaceContextMenu } from "./workspace-context-menu";
import { appReducer, createInitialState, THEME_STORAGE_KEY } from "./app-state";
import { useWorkspaceNavigation } from "./useWorkspaceNavigation";
import { LatestOrderWriteQueue } from "./order-write-queue";
import { activeRun, activeRunId, runAnchorMessageId, useRunLifecycle } from "./useRunLifecycle";

const welcome = "Open a local project to create a chat. HyperAgent keeps each chat, Run, approval, and Deep Agents thread binding inside that project context.";
export function App() {
  const [state, dispatch] = useReducer(appReducer, null, createInitialState);
  const [systemTheme, setSystemTheme] = useState<"dark" | "light">(() => typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  const [isCompacting, setIsCompacting] = useState(false);

  const transcriptRef = useRef<HTMLDivElement>(null);
  const conversationDragOverlayRootRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectionRequestIdRef = useRef(0);
  const conversationStateRef = useRef<"active" | "archived">("active");
  const watchedRunIdsRef = useRef(new Set<string>());
  const [activeProjectDragId, setActiveProjectDragId] = useReducer((_: string | null, value: string | null) => value, null);
  const [activeConversationDrag, setActiveConversationDrag] = useReducer((_: { projectId: string; conversationId: string } | null, value: { projectId: string; conversationId: string } | null) => value, null);
  const projectListStateRef = useRef(state.projectListState);
  const projectListRequestIdRef = useRef(0);
  const projectOrderQueuesRef = useRef(new Map<ProjectListState, LatestOrderWriteQueue<Project[]>>());
  const conversationOrderQueuesRef = useRef(new Map<string, LatestOrderWriteQueue<Conversation[]>>());
  const resolvedTheme = state.theme === "system" ? systemTheme : state.theme;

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
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, state.theme);
    } catch {
      // localStorage is unavailable in some test or private contexts.
    }
  }, [state.theme]);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const update = () => setSystemTheme(media.matches ? "light" : "dark");
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useLayoutEffect(() => {
    if (state.showSettings || !state.conversation || !shouldFollowTranscriptRef.current) return;
    const frame = window.requestAnimationFrame(() => {
      const transcript = transcriptRef.current;
      if (transcript) transcript.scrollTop = transcript.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [state.showSettings, state.conversation?.conversation.id, state.conversation?.messages.length, transcriptTail?.content, isSelectedConversationRunning]);

  async function bootstrap() {
    try {
      const [savedProjects, savedProfiles] = await Promise.all([api.projects(), api.profiles()]);
      dispatch({ type: "SET", key: "projects", value: savedProjects });
      dispatch({ type: "SET", key: "profiles", value: savedProfiles });
      void loadCatalogs(savedProfiles);
      if (savedProjects[0]) await workspace.expandProject(savedProjects[0], true);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: `Local runtime unavailable: ${(error as Error).message}` });
    }
  }

  async function loadCatalogs(nextProfiles: Profile[]) {
    const entries = await Promise.all(nextProfiles.map(async (profile) => {
      try {
        return [profile.id, await api.profileModels(profile.id)] as const;
      } catch {
        return [profile.id, { base_url: profile.base_url, models: [], capabilities: [] }] as const;
      }
    }));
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
      dispatch({ type: "SET", key: "notice", value: "Enter a chat name." });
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
      dispatch({ type: "SET", key: "notice", value: "Cancel the active Run before archiving this chat." });
      return;
    }
    dispatch({ type: "SET", key: "openConversationMenuId", value: null });
    dispatch({ type: "SET", key: "conversationActionId", value: item.id });
    try {
      await api.archiveConversation(item.id);
      dispatch({ type: "CLEAR_SELECTED_CONVERSATION", conversationId: item.id });
      if (state.project) await workspace.refreshConversationList(state.project.id);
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
      if (state.project) await workspace.refreshConversationList(state.project.id, "active");
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  function requestConversationDeletion(item: Conversation) {
    if (item.active_run_status) {
      dispatch({ type: "SET", key: "notice", value: "Cancel the active Run before deleting this chat." });
      return;
    }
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
      if (state.project) await workspace.refreshConversationList(state.project.id);
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      dispatch({ type: "SET", key: "conversationActionId", value: null });
    }
  }

  const { cancel, send } = useRunLifecycle({
    state,
    dispatch,
    selectedConversationIdRef,
    watchedRunIdsRef,
    shouldFollowTranscriptRef,
    refreshConversationList: workspace.refreshConversationList,
    isArchivedConversation: Boolean(isArchivedConversation),
    selectedConversationActiveRunId,
    isCancellingSelectedRun,
  });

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
  const contextCapabilityKey = modelCapabilityVersionKey(selectedProfileId, selectedModelId, selectedModelCapability);
  const contextTail = state.conversation?.messages.at(-1);
  const contextRevision = `${state.conversation?.messages.length || 0}:${contextTail?.id || ""}:${contextTail?.state || ""}:${contextTail?.content.length || 0}:${currentRun?.status || ""}`;

  async function compactConversation() {
    const conversationId = state.conversation?.conversation.id;
    if (!conversationId || isSelectedConversationRunning || isArchivedConversation) return;
    setIsCompacting(true);
    dispatch({ type: "SET", key: "notice", value: null });
    try {
      const result = await api.compactConversation(conversationId);
      if (!result.compacted) {
        dispatch({ type: "SET", key: "notice", value: "Nothing to compact yet. More history is required." });
        return;
      }
      const detail = await api.conversation(conversationId);
      if (selectedConversationIdRef.current === conversationId) {
        const messages = [...detail.messages];
        let summaryIndex = -1;
        for (let index = messages.length - 1; index >= 0; index -= 1) {
          const message = messages[index];
          if (message.role === "assistant" && !message.run_id && message.content.startsWith("Conversation summary\n\n")) {
            summaryIndex = index;
            break;
          }
        }
        messages.splice(summaryIndex >= 0 ? summaryIndex : messages.length, 0, {
          id: `context-compacted-manual-${Date.now()}`,
          role: "system",
          content: "Context compacted manually. Full chat history is retained.",
          state: "complete",
          created_at: new Date().toISOString(),
        });
        dispatch({ type: "SET_CONVERSATION", value: { ...detail, messages } });
      }
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      setIsCompacting(false);
    }
  }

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

  if (state.showSettings) {
    return <Settings
      profiles={state.profiles}
      theme={state.theme}
      resolvedTheme={resolvedTheme}
      onClose={closeSettings}
      onThemeChange={(theme) => dispatch({ type: "SET_THEME", value: theme })}
      onSaved={refreshProfiles}
    />;
  }

  return <main className={`shell${state.previewOpen ? " preview-open" : ""}`} data-theme={resolvedTheme} onContextMenu={(event) => { if (shouldSuppressWorkspaceContextMenu(event.target)) event.preventDefault(); }}>
    <div ref={conversationDragOverlayRootRef} className="conversation-drag-overlay-root" />
    <WorkspaceSidebar projectListState={state.projectListState} isChoosingFolder={state.isChoosingFolder} isLoadingConversations={state.isLoadingConversations} conversationListState={state.conversationListState} theme={state.theme} resolvedTheme={resolvedTheme} onOpenProject={() => void workspace.openProject()} onProjectListStateChange={(nextState) => void workspace.changeProjectListState(nextState)} onConversationListStateChange={(nextState) => void workspace.changeConversationListState(nextState)} onOpenSettings={() => dispatch({ type: "SET", key: "showSettings", value: true })} onToggleTheme={toggleTheme}>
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
        onDeleteProject={workspace.deleteProject}
        onOpenProjectDirectory={workspace.openProjectDirectory}
        onPinProjectToTop={workspace.pinProjectToTop}
        onArchiveProject={workspace.archiveProject}
        onRemoveProject={workspace.removeProject}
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
    <section className="workbench">
      <header className="conversation-header">
        <div><span className="eyebrow">{state.project ? state.project.display_name : "LOCAL WORKSPACE"}</span><h1>{state.conversation?.conversation.title || "Workspace chats"}</h1></div>
        <div className="header-actions">
          <button type="button" className="preview-toggle" onClick={() => void workspace.togglePreview()} title={state.previewOpen ? "Close preview" : "Open preview"} aria-label={state.previewOpen ? "Close preview" : "Open preview"} aria-pressed={state.previewOpen}>{state.previewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</button>
          <button type="button" className="theme-toggle mobile-theme-toggle" onClick={toggleTheme} aria-label={`Switch to ${resolvedTheme === "dark" ? "light" : "dark"} theme`} aria-pressed={resolvedTheme === "light"} title={`Switch to ${resolvedTheme === "dark" ? "light" : "dark"} theme`}>{state.theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />}</button>
        </div>
      </header>
      {state.isLoadingConversation ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>Loading chat...</h2></section> : !state.conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>Start in a project.</h2><p>{state.project ? "Create a chat to bind its history and runtime state to this working directory." : welcome}</p>{state.project && <button className="primary" onClick={() => void createConversation()}>New chat</button>}</section> : <>
        {isArchivedConversation && <div className="archived-conversation-notice" role="status">This chat is archived. Restore it from its menu before sending messages or changing its model.</div>}
        <div className="transcript" ref={transcriptRef} onScroll={(event) => updateTranscriptFollowState(event.currentTarget)}>{state.conversation.messages.length ? state.conversation.messages.map((message) => <Fragment key={message.id}><MessageView message={message} />{currentRun && runAnchorMessageId(currentRun, state.conversation!.messages) === message.id && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</Fragment>) : <div className="start-copy">This chat is ready. Its Deep Agents thread has been created but no model request has been made.</div>}{currentRun && !state.conversation.messages.some((message) => message.id === runAnchorMessageId(currentRun, state.conversation!.messages)) && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</div>
        <Composer conversationId={state.conversation.conversation.id} queueCount={queuedMessageCount} archived={isArchivedConversation} runActive={isSelectedConversationRunning} compacting={isCompacting} cancelling={isCancellingSelectedRun} canStop={Boolean(selectedConversationActiveRunId)} profiles={state.profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} contextCapabilityKey={contextCapabilityKey} modelSelectionDisabled={state.isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || state.isChangingModel || isCompacting} conversationRevision={contextRevision} onSend={send} onCompact={compactConversation} onCancel={() => void cancel()} onModelSelect={updateConversationModel} />
      </>}
    </section>
    {state.previewOpen && <aside className="preview-rail">
      <div className="preview-head"><div><span>PREVIEW</span><strong title={state.project?.canonical_path}>{state.project?.display_name || "No project selected"}</strong></div><button type="button" onClick={() => void workspace.togglePreview()} title="Close preview" aria-label="Close preview"><PanelRightClose size={16} /></button></div>
      {state.project ? <><nav className="tree preview-tree">{state.tree.map((item) => <TreeNode key={item.path} item={item} depth={0} expanded={state.expanded} children={state.children} onToggle={workspace.toggleFolder} />)}</nav><div className="preview-empty">Select a file to inspect it here.</div></> : <div className="empty-rail">Select a project to browse its files.</div>}
    </aside>}
    {state.notice && <div className="notice" role="alert"><span>{state.notice}</span><button onClick={() => dispatch({ type: "SET", key: "notice", value: null })}>Dismiss</button></div>}
    {state.pendingDeletion && <DeleteConversationDialog conversation={state.pendingDeletion} deleting={state.conversationActionId === state.pendingDeletion.id} onCancel={() => dispatch({ type: "SET", key: "pendingDeletion", value: null })} onConfirm={deleteConversation} />}
  </main>;
}
