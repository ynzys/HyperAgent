import { FormEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, Conversation, ConversationState, Detail, Message, Profile, Project, Run, TreeItem } from "./api";
import { ConversationRow } from "./ConversationRow";
import { DeleteConversationDialog, PendingDeletion } from "./DeleteDialog";
import { Settings } from "./Settings";
import { MessageView } from "./MessageView";
import { TreeNode } from "./TreeNode";

const welcome = "Open a local project to create a conversation. HyperAgent keeps each conversation, Run, approval, and Deep Agents thread binding inside that project context.";
const THEME_STORAGE_KEY = "hyperagent-theme";
const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);

type Theme = "dark" | "light";

function compactPath(path: string) { return path.replace(/\\/g, "/"); }
function activeRunId(runs: Run[]) { return runs.find((run) => ACTIVE_RUN_STATUSES.has(run.status))?.id || null; }

export function App() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversation, setConversation] = useState<Detail | null>(null);
  const [tree, setTree] = useState<TreeItem[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [children, setChildren] = useState<Record<string, TreeItem[]>>({});
  const [draft, setDraft] = useState("");
  const [runningConversationIds, setRunningConversationIds] = useState<Set<string>>(() => new Set());
  const [activeRunIdsByConversation, setActiveRunIdsByConversation] = useState<Record<string, string>>({});
  const [cancellingRunIds, setCancellingRunIds] = useState<Set<string>>(() => new Set());
  const [selectedConversationId, setSelectedConversationId] = useState<string | null>(null);
  const [isLoadingConversation, setIsLoadingConversation] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [catalogs, setCatalogs] = useState<Record<string, string[]>>({});
  const [showSettings, setShowSettings] = useState(false);
  const [isChoosingFolder, setIsChoosingFolder] = useState(false);
  const [isChangingModel, setIsChangingModel] = useState(false);
  const [conversationState, setConversationState] = useState<ConversationState>("active");
  const [isLoadingConversations, setIsLoadingConversations] = useState(false);
  const [openConversationMenuId, setOpenConversationMenuId] = useState<string | null>(null);
  const [renamingConversationId, setRenamingConversationId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [conversationActionId, setConversationActionId] = useState<string | null>(null);
  const [pendingDeletion, setPendingDeletion] = useState<PendingDeletion | null>(null);
  const [theme, setTheme] = useState<Theme>(() => {
    if (typeof window === "undefined") return "dark";
    try {
      return window.localStorage.getItem(THEME_STORAGE_KEY) === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });
  const transcriptRef = useRef<HTMLDivElement>(null);
  const shouldFollowTranscriptRef = useRef(true);
  const selectedConversationIdRef = useRef<string | null>(null);
  const selectionRequestIdRef = useRef(0);
  const conversationStateRef = useRef<ConversationState>("active");
  const transcriptTail = conversation?.messages.at(-1);
  const isArchivedConversation = conversation?.conversation.lifecycle_state === "archived";
  const selectedConversationActiveRunId = conversation && conversation.conversation.id === selectedConversationId
    ? activeRunIdsByConversation[conversation.conversation.id] || activeRunId(conversation.runs)
    : null;
  const isSelectedConversationRunning = Boolean(
    conversation
      && conversation.conversation.id === selectedConversationId
      && (selectedConversationActiveRunId || conversation.conversation.active_run_status || runningConversationIds.has(conversation.conversation.id)),
  );
  const isCancellingSelectedRun = Boolean(selectedConversationActiveRunId && cancellingRunIds.has(selectedConversationActiveRunId));

  function updateTranscriptFollowState(transcript: HTMLDivElement) {
    shouldFollowTranscriptRef.current = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight <= 48;
  }

  function updateConversationState(nextState: ConversationState) {
    conversationStateRef.current = nextState;
    setConversationState(nextState);
  }

  function markConversationRun(conversationId: string, active: boolean, runId?: string | null) {
    setRunningConversationIds((current) => {
      if (current.has(conversationId) === active) return current;
      const next = new Set(current);
      if (active) next.add(conversationId);
      else next.delete(conversationId);
      return next;
    });
    setActiveRunIdsByConversation((current) => {
      if (active && runId) return { ...current, [conversationId]: runId };
      if (active) return current;
      const next = { ...current };
      delete next[conversationId];
      return next;
    });
    if (!active && runId) {
      setCancellingRunIds((current) => {
        if (!current.has(runId)) return current;
        const next = new Set(current);
        next.delete(runId);
        return next;
      });
    }
  }

  function clearSelectedConversation(conversationId: string) {
    if (selectedConversationIdRef.current !== conversationId) return;
    selectionRequestIdRef.current += 1;
    selectedConversationIdRef.current = null;
    setSelectedConversationId(null);
    setIsLoadingConversation(false);
    setConversation(null);
    setDraft("");
  }

  function applyConversationUpdate(updated: Conversation) {
    setConversations((items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
    setConversation((current) => current?.conversation.id === updated.id
      ? { ...current, conversation: { ...current.conversation, ...updated } }
      : current);
  }

  useEffect(() => { void bootstrap(); }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // The interface remains usable if browser storage is unavailable.
    }
  }, [theme]);

  useLayoutEffect(() => {
    if (!conversation || !shouldFollowTranscriptRef.current) return;
    const frame = window.requestAnimationFrame(() => {
      const transcript = transcriptRef.current;
      if (transcript) transcript.scrollTop = transcript.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [conversation?.conversation.id, conversation?.messages.length, transcriptTail?.content, isSelectedConversationRunning]);

  async function bootstrap() {
    try {
      const [savedProjects, savedProfiles] = await Promise.all([api.projects(), api.profiles()]);
      setProjects(savedProjects);
      setProfiles(savedProfiles);
      void loadCatalogs(savedProfiles);
      if (savedProjects[0]) await activateProject(savedProjects[0]);
    } catch (error) {
      setNotice(`Local runtime unavailable: ${(error as Error).message}`);
    }
  }

  async function loadCatalogs(nextProfiles: Profile[]) {
    const entries = await Promise.all(nextProfiles.map(async (profile) => {
      try {
        return [profile.id, (await api.profileModels(profile.id)).models] as const;
      } catch {
        return [profile.id, []] as const;
      }
    }));
    setCatalogs(Object.fromEntries(entries));
  }

  async function refreshProfiles() {
    const nextProfiles = await api.profiles();
    setProfiles(nextProfiles);
    await loadCatalogs(nextProfiles);
  }

  async function activateProject(next: Project, initialConversations?: Conversation[]) {
    const data = initialConversations ? { project: next, conversations: initialConversations } : await api.project(next.id);
    setProject(data.project);
    setConversations(data.conversations);
    updateConversationState("active");
    setOpenConversationMenuId(null);
    setRenamingConversationId(null);
    const root = await api.tree(next.id);
    setTree(root.items);
    setChildren({});
    setExpanded(new Set());
    selectionRequestIdRef.current += 1;
    selectedConversationIdRef.current = null;
    setSelectedConversationId(null);
    setIsLoadingConversation(false);
    setConversation(null);
  }

  async function openProject() {
    setIsChoosingFolder(true);
    setNotice(null);
    try {
      const data = await api.chooseProjectFolder();
      if (data.cancelled || !data.project || !data.conversations) return;
      setProjects(await api.projects());
      await activateProject(data.project, data.conversations);
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setIsChoosingFolder(false);
    }
  }

  async function createConversation() {
    if (!project) return;
    const defaultProfile = profiles.find((profile) => profile.is_default) || profiles[0];
    const model = defaultProfile?.model || catalogs[defaultProfile?.id || ""]?.[0] || null;
    try {
      const next = await api.createConversation(project.id, defaultProfile ? { model_profile_id: defaultProfile.id, model_id: model } : undefined);
      updateConversationState("active");
      setConversations(await api.conversations(project.id, "active"));
      await selectConversation(next.id);
    } catch (error) {
      setNotice((error as Error).message);
    }
  }

  async function selectConversation(id: string) {
    const selectionRequestId = ++selectionRequestIdRef.current;
    const previousConversation = conversation;
    const previousConversationId = selectedConversationIdRef.current;
    try {
      shouldFollowTranscriptRef.current = true;
      selectedConversationIdRef.current = id;
      setSelectedConversationId(id);
      setIsLoadingConversation(true);
      setConversation(null);
      setDraft("");
      setOpenConversationMenuId(null);
      setRenamingConversationId(null);
      const detail = await api.conversation(id);
      if (selectionRequestIdRef.current !== selectionRequestId || selectedConversationIdRef.current !== id) return;
      setConversation(detail);
      const detailActiveRunId = activeRunId(detail.runs);
      if (detailActiveRunId) markConversationRun(id, true, detailActiveRunId);
      else if (!detail.conversation.active_run_status) markConversationRun(id, false);
      setIsLoadingConversation(false);
      setConversations((items) => items.map((item) => item.id === id ? { ...item, ...detail.conversation } : item));
    } catch (error) {
      if (selectionRequestIdRef.current === selectionRequestId && selectedConversationIdRef.current === id) {
        selectedConversationIdRef.current = previousConversationId;
        setSelectedConversationId(previousConversationId);
        setConversation(previousConversation);
        setIsLoadingConversation(false);
      }
      setNotice((error as Error).message);
    }
  }

  async function refreshConversationList(projectId: string, state = conversationStateRef.current) {
    const items = await api.conversations(projectId, state);
    if (project?.id === projectId && conversationStateRef.current === state) setConversations(items);
    return items;
  }

  async function changeConversationState(nextState: ConversationState) {
    if (nextState === conversationState || !project) return;
    const previousState = conversationState;
    updateConversationState(nextState);
    setOpenConversationMenuId(null);
    setRenamingConversationId(null);
    setIsLoadingConversations(true);
    try {
      await refreshConversationList(project.id, nextState);
    } catch (error) {
      updateConversationState(previousState);
      setNotice((error as Error).message);
    } finally {
      setIsLoadingConversations(false);
    }
  }

  function beginRename(item: Conversation) {
    setOpenConversationMenuId(null);
    setRenamingConversationId(item.id);
    setRenameValue(item.title);
  }

  function cancelRename() {
    setRenamingConversationId(null);
    setRenameValue("");
  }

  async function renameConversation(event: FormEvent, conversationId: string) {
    event.preventDefault();
    const title = renameValue.trim();
    if (!title) {
      setNotice("Enter a conversation name.");
      return;
    }
    setConversationActionId(conversationId);
    try {
      applyConversationUpdate(await api.renameConversation(conversationId, title));
      cancelRename();
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setConversationActionId(null);
    }
  }

  async function archiveConversation(item: Conversation) {
    if (item.active_run_status) {
      setNotice("Cancel the active Run before archiving this conversation.");
      return;
    }
    setOpenConversationMenuId(null);
    setConversationActionId(item.id);
    try {
      await api.archiveConversation(item.id);
      clearSelectedConversation(item.id);
      if (project) await refreshConversationList(project.id);
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setConversationActionId(null);
    }
  }

  async function restoreConversation(item: Conversation) {
    setOpenConversationMenuId(null);
    setConversationActionId(item.id);
    try {
      applyConversationUpdate(await api.restoreConversation(item.id));
      updateConversationState("active");
      if (project) await refreshConversationList(project.id, "active");
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setConversationActionId(null);
    }
  }

  function requestConversationDeletion(item: Conversation) {
    if (item.active_run_status) {
      setNotice("Cancel the active Run before deleting this conversation.");
      return;
    }
    setOpenConversationMenuId(null);
    setPendingDeletion({ id: item.id, title: item.title });
  }

  async function deleteConversation() {
    if (!pendingDeletion) return;
    const target = pendingDeletion;
    setConversationActionId(target.id);
    try {
      await api.deleteConversation(target.id);
      clearSelectedConversation(target.id);
      setPendingDeletion(null);
      if (project) await refreshConversationList(project.id);
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setConversationActionId(null);
    }
  }

  async function toggleFolder(item: TreeItem) {
    if (!project || item.kind !== "directory") return;
    const next = new Set(expanded);
    if (next.has(item.path)) {
      next.delete(item.path);
      setExpanded(next);
      return;
    }
    try {
      const result = children[item.path] ? { items: children[item.path] } : await api.tree(project.id, item.path);
      setChildren((old) => ({ ...old, [item.path]: result.items }));
      next.add(item.path);
      setExpanded(next);
    } catch (error) {
      setNotice((error as Error).message);
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!conversation || !draft.trim() || isLoadingConversation || isSelectedConversationRunning || isArchivedConversation) return;
    const conversationId = conversation.conversation.id;
    const content = draft.trim();
    shouldFollowTranscriptRef.current = true;
    setDraft("");
    markConversationRun(conversationId, true);
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content, state: "complete", created_at: new Date().toISOString() };
    setConversation((current) => current?.conversation.id === conversationId ? { ...current, messages: [...current.messages, optimistic] } : current);
    try {
      const result = await api.send(conversationId, content);
      markConversationRun(conversationId, true, result.run.id);
      setConversations((items) => items.map((item) => item.id === conversationId ? { ...item, active_run_status: result.run.status } : item));
      setConversation((current) => current?.conversation.id === conversationId
        ? { ...current, conversation: { ...current.conversation, active_run_status: result.run.status } }
        : current);
      let finished = false;
      const finishRun = async () => {
        if (finished) return;
        finished = true;
        stream.close();
        markConversationRun(conversationId, false, result.run.id);
        const refreshed = await api.conversation(conversationId);
        if (selectedConversationIdRef.current === conversationId) setConversation(refreshed);
        await refreshConversationList(refreshed.conversation.project_id);
      };
      const stream = api.events(result.run.id, async (kind, payload) => {
        if (kind === "assistant_delta") {
          setConversation((current) => {
            if (selectedConversationIdRef.current !== conversationId || current?.conversation.id !== conversationId) return current;
            const messages = [...current.messages];
            const last = messages.at(-1);
            if (last?.role === "assistant" && last.state === "streaming") {
              messages[messages.length - 1] = { ...last, content: last.content + payload.payload.text };
            } else {
              messages.push({ id: `stream-${result.run.id}`, role: "assistant", content: payload.payload.text, state: "streaming", created_at: new Date().toISOString() });
            }
            return { ...current, messages };
          });
        }
        if (["completed", "error", "cancelled", "end"].includes(kind)) {
          if (kind === "end") await finishRun();
          if (kind === "error") setNotice(payload.payload.message);
        }
      });
    } catch (error) {
      markConversationRun(conversationId, false);
      setNotice((error as Error).message);
    }
  }

  async function cancel() {
    if (!conversation || !selectedConversationActiveRunId || isCancellingSelectedRun) return;
    const runId = selectedConversationActiveRunId;
    setCancellingRunIds((current) => new Set(current).add(runId));
    try {
      await api.cancel(runId);
    } catch (error) {
      setNotice((error as Error).message);
      setCancellingRunIds((current) => {
        const next = new Set(current);
        next.delete(runId);
        return next;
      });
    }
  }

  const activeModel = useMemo(() => profiles.find((profile) => profile.is_default) || profiles[0], [profiles]);
  const selectedProfile = useMemo(() => {
    const boundProfileId = conversation?.conversation.model_profile_id;
    return profiles.find((profile) => profile.id === boundProfileId) || activeModel;
  }, [profiles, activeModel, conversation?.conversation.model_profile_id]);
  const selectedProfileId = selectedProfile?.id || "";
  const availableModelIds = useMemo(() => {
    if (!selectedProfile) return [];
    const bound = conversation?.conversation;
    const modelIds = [selectedProfile.model, ...(catalogs[selectedProfile.id] || [])];
    if (bound?.model_profile_id === selectedProfile.id && bound.model_id) modelIds.unshift(bound.model_id);
    return [...new Set(modelIds.filter(Boolean))];
  }, [selectedProfile, catalogs, conversation?.conversation.model_profile_id, conversation?.conversation.model_id]);
  const isBoundToSelectedProfile = Boolean(conversation?.conversation.model_profile_id && conversation.conversation.model_profile_id === selectedProfile?.id);
  const selectedModelId = isBoundToSelectedProfile
    ? conversation?.conversation.model_id || selectedProfile?.model || availableModelIds[0] || ""
    : selectedProfile?.model || availableModelIds[0] || "";

  async function updateConversationModel(profileId: string, modelId: string | null) {
    if (!conversation || isLoadingConversation || isSelectedConversationRunning) return;
    setIsChangingModel(true);
    setNotice(null);
    try {
      const updated = await api.setConversationModel(conversation.conversation.id, { model_profile_id: profileId, model_id: modelId });
      setConversation((current) => current ? { ...current, conversation: { ...current.conversation, ...updated } } : current);
      setConversations((items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setIsChangingModel(false);
    }
  }

  async function changeConversationProfile(profileId: string) {
    const profile = profiles.find((item) => item.id === profileId);
    if (!profile) return;
    await updateConversationModel(profile.id, profile.model || catalogs[profile.id]?.[0] || null);
  }

  async function changeConversationModel(modelId: string) {
    if (!selectedProfile || !modelId) return;
    await updateConversationModel(selectedProfile.id, modelId);
  }

  return <main className="shell" data-theme={theme}>
    <aside className="project-rail">
      <div className="brand"><span className="brand-mark">H</span><span>HyperAgent</span><span className="beta">LOCAL</span></div>
      <div className="rail-head"><span>PROJECT</span><button disabled={isChoosingFolder} onClick={openProject}>{isChoosingFolder ? "Opening..." : "Choose folder"}</button></div>
      {project ? <>
        <div className="project-name" title={project.canonical_path}>{project.display_name}</div>
        <div className="project-path">{compactPath(project.canonical_path)}</div>
        <nav className="tree">{tree.map((item) => <TreeNode key={item.path} item={item} depth={0} expanded={expanded} children={children} onToggle={toggleFolder} />)}</nav>
      </> : <div className="empty-rail">Select a local folder to establish the working context.</div>}
    </aside>
    <aside className="conversation-rail">
      <div className="rail-head"><span>CONVERSATIONS</span><button disabled={!project || isLoadingConversations} onClick={createConversation}>New chat</button></div>
      {project && <><div className="workspace-label">{project.display_name}</div><div className="conversation-toolbar"><label className="conversation-state-filter"><span>SHOW</span><select aria-label="Conversation state" value={conversationState} onChange={(event) => void changeConversationState(event.target.value as ConversationState)} disabled={isLoadingConversations}><option value="active">Active</option><option value="archived">Archived</option></select></label></div></>}
      <div className="conversation-list" aria-busy={isLoadingConversations}>{conversations.length ? conversations.map((item) => <ConversationRow key={item.id} item={item} selected={selectedConversationId === item.id} runActive={Boolean(item.active_run_status) || runningConversationIds.has(item.id)} menuOpen={openConversationMenuId === item.id} renaming={renamingConversationId === item.id} renameValue={renameValue} busy={conversationActionId === item.id} onSelect={selectConversation} onToggleMenu={(id) => setOpenConversationMenuId((current) => current === id ? null : id)} onBeginRename={beginRename} onRename={renameConversation} onRenameValueChange={setRenameValue} onCancelRename={cancelRename} onArchive={archiveConversation} onRestore={restoreConversation} onDelete={requestConversationDeletion} />) : <div className="conversation-empty">{project ? `No ${conversationState} conversations.` : "Choose a project to view conversations."}</div>}</div>
      <div className="rail-footer"><div className="rail-footer-actions"><button onClick={() => setShowSettings(true)}>Model settings</button><button type="button" className="theme-toggle" onClick={() => setTheme((current) => current === "dark" ? "light" : "dark")} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`} aria-pressed={theme === "light"} title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}><span aria-hidden="true">{theme === "dark" ? "\u2600" : "\u263E"}</span></button></div><span>{activeModel ? activeModel.name : "Demo mode"}</span></div>
    </aside>
    <section className="workbench">
      <header className="conversation-header">
        <div><span className="eyebrow">{project ? project.display_name : "LOCAL WORKSPACE"}</span><h1>{conversation?.conversation.title || "Workspace conversations"}</h1></div>
        <div className="header-actions">
          {conversation && <div className="conversation-model">
            <label className="conversation-model-field"><span>API PROFILE</span><select aria-label="Conversation API profile" value={selectedProfileId} onChange={(event) => void changeConversationProfile(event.target.value)} disabled={isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || isChangingModel || !profiles.length}><option value="">{profiles.length ? "Choose an API profile" : "Demo mode"}</option>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.name}</option>)}</select></label>
            <label className="conversation-model-field"><span>MODEL ID</span><select aria-label="Conversation model ID" value={selectedModelId} onChange={(event) => void changeConversationModel(event.target.value)} disabled={isLoadingConversation || isSelectedConversationRunning || isArchivedConversation || isChangingModel || !selectedProfile || !availableModelIds.length}><option value="">{availableModelIds.length ? "Choose a model" : "No models configured"}</option>{availableModelIds.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label>
          </div>}
          <button type="button" className="theme-toggle mobile-theme-toggle" onClick={() => setTheme((current) => current === "dark" ? "light" : "dark")} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`} aria-pressed={theme === "light"} title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}><span aria-hidden="true">{theme === "dark" ? "\u2600" : "\u263E"}</span></button>
        </div>
      </header>
      {isLoadingConversation ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>Loading conversation...</h2></section> : !conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>Start in a project.</h2><p>{project ? "Create a conversation to bind its history and runtime state to this working directory." : welcome}</p>{project && <button className="primary" onClick={createConversation}>New conversation</button>}</section> : <>
        {isArchivedConversation && <div className="archived-conversation-notice" role="status">This conversation is archived. Restore it from its menu before sending messages or changing its model.</div>}
        <div className="transcript" ref={transcriptRef} onScroll={(event) => updateTranscriptFollowState(event.currentTarget)}>{conversation.messages.length ? conversation.messages.map((message) => <MessageView key={message.id} message={message} />) : <div className="start-copy">This conversation is ready. Its Deep Agents thread has been created but no model request has been made.</div>}{isSelectedConversationRunning && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</div>
        <form className="composer" onSubmit={send}><div className="composer-input-wrap"><textarea value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={isArchivedConversation ? "Restore this conversation to continue" : isSelectedConversationRunning ? "Wait for the current Run to finish" : "Ask about this project..."} disabled={isSelectedConversationRunning || isArchivedConversation} rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />{isSelectedConversationRunning ? <button type="button" className="composer-btn stop" onClick={cancel} disabled={!selectedConversationActiveRunId || isCancellingSelectedRun} title={isCancellingSelectedRun ? "Stopping..." : "Stop run"} aria-label="Stop run"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><circle cx="12" cy="12" r="10"/><rect x="8" y="8" width="8" height="8" rx="1" fill="currentColor" stroke="none"/></svg></button> : <button type="submit" className="composer-btn send" disabled={!draft.trim() || isArchivedConversation} title="Send message" aria-label="Send message"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="8"/><polyline points="9 11 12 8 15 11"/></svg></button>}</div></form>
      </>}
    </section>
    {notice && <div className="notice" role="alert"><span>{notice}</span><button onClick={() => setNotice(null)}>Dismiss</button></div>}
    {pendingDeletion && <DeleteConversationDialog conversation={pendingDeletion} deleting={conversationActionId === pendingDeletion.id} onCancel={() => setPendingDeletion(null)} onConfirm={deleteConversation} />}
    {showSettings && <Settings profiles={profiles} onClose={() => setShowSettings(false)} onSaved={refreshProfiles} />}
  </main>;
}
