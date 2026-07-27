import { FormEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, Conversation, ConversationState, Detail, Message, Profile, Project, RequestProtocol, Run, TransportMode, TreeItem } from "./api";

const welcome = "Open a local project to create a conversation. HyperAgent keeps each conversation, Run, approval, and Deep Agents thread binding inside that project context.";
const API_KEY_MASK = "********";
const THEME_STORAGE_KEY = "hyperagent-theme";
const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);

type Theme = "dark" | "light";
type PendingDeletion = Pick<Conversation, "id" | "title">;

function compactPath(path: string) { return path.replace(/\\/g, "/"); }
function time(value: string) { return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).format(new Date(value)); }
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

type ConversationRowProps = {
  item: Conversation;
  selected: boolean;
  runActive: boolean;
  menuOpen: boolean;
  renaming: boolean;
  renameValue: string;
  busy: boolean;
  onSelect: (conversationId: string) => Promise<void>;
  onToggleMenu: (conversationId: string) => void;
  onBeginRename: (item: Conversation) => void;
  onRename: (event: FormEvent, conversationId: string) => Promise<void>;
  onRenameValueChange: (value: string) => void;
  onCancelRename: () => void;
  onArchive: (item: Conversation) => Promise<void>;
  onRestore: (item: Conversation) => Promise<void>;
  onDelete: (item: Conversation) => void;
};

function ConversationRow({ item, selected, runActive, menuOpen, renaming, renameValue, busy, onSelect, onToggleMenu, onBeginRename, onRename, onRenameValueChange, onCancelRename, onArchive, onRestore, onDelete }: ConversationRowProps) {
  const archived = item.lifecycle_state === "archived";
  const runIsActive = runActive;
  const blockedActionMessage = "Cancel the active Run before archiving or deleting this conversation.";

  return <div className={`conversation-row ${selected ? "selected" : ""} ${renaming ? "renaming" : ""}`}>
    {renaming ? <form className="conversation-rename" onSubmit={(event) => void onRename(event, item.id)}><input aria-label="Conversation name" autoFocus value={renameValue} onChange={(event) => onRenameValueChange(event.target.value)} disabled={busy} /><div className="conversation-rename-actions"><button type="submit" disabled={busy}>Save</button><button type="button" onClick={onCancelRename} disabled={busy}>Cancel</button></div></form> : <button type="button" className="conversation-select" onClick={() => void onSelect(item.id)}><span className="conversation-title">{item.title}</span><span className="conversation-meta">{runIsActive ? "Running" : archived ? "Archived" : time(item.updated_at)}</span></button>}
    <div className="conversation-menu-wrap">
      <button type="button" className="conversation-menu-trigger" aria-label={`Conversation actions for ${item.title}`} aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => onToggleMenu(item.id)} disabled={busy}>...</button>
      {menuOpen && <div className="conversation-menu" role="menu" aria-label={`Actions for ${item.title}`}>
        <button type="button" role="menuitem" onClick={() => onBeginRename(item)} disabled={busy}>Rename</button>
        {archived ? <button type="button" role="menuitem" onClick={() => void onRestore(item)} disabled={busy}>Restore</button> : <button type="button" role="menuitem" onClick={() => void onArchive(item)} disabled={busy || runIsActive} title={runIsActive ? blockedActionMessage : undefined}>Archive</button>}
        <button type="button" role="menuitem" className="danger-text" onClick={() => onDelete(item)} disabled={busy || runIsActive} title={runIsActive ? blockedActionMessage : undefined}>Delete</button>
        {runIsActive && <p className="conversation-menu-note">Cancel the active Run before archiving or deleting.</p>}
      </div>}
    </div>
  </div>;
}

function DeleteConversationDialog({ conversation, deleting, onCancel, onConfirm }: { conversation: PendingDeletion; deleting: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  return <div className="modal-backdrop" role="presentation"><section className="conversation-confirmation" role="alertdialog" aria-modal="true" aria-labelledby="delete-conversation-title"><div className="confirmation-heading"><span className="eyebrow">CONVERSATION</span><h2 id="delete-conversation-title">Delete conversation?</h2></div><p><strong>{conversation.title}</strong> and its local conversation history will be permanently removed.</p><footer><button type="button" onClick={onCancel} disabled={deleting}>Cancel</button><button type="button" className="danger" onClick={() => void onConfirm()} disabled={deleting}>{deleting ? "Deleting..." : "Delete"}</button></footer></section></div>;
}

function TreeNode({ item, depth, expanded, children, onToggle }: { item: TreeItem; depth: number; expanded: Set<string>; children: Record<string, TreeItem[]>; onToggle: (item: TreeItem) => void }) {
  const isDirectory = item.kind === "directory";
  const isOpen = expanded.has(item.path);
  return <div><button className="tree-row" style={{ paddingLeft: 12 + depth * 16 }} onClick={() => isDirectory && onToggle(item)}><span className="tree-arrow">{isDirectory ? (isOpen ? "v" : ">") : ""}</span><span className={isDirectory ? "folder" : "file"}>{item.name}</span></button>{isDirectory && isOpen && (children[item.path] || []).map((child) => <TreeNode key={child.path} item={child} depth={depth + 1} expanded={expanded} children={children} onToggle={onToggle} />)}</div>;
}

function MessageView({ message }: { message: Message }) {
  return <article className={`message ${message.role}`}><div className="message-role">{message.role === "assistant" ? "HYPERAGENT" : "YOU"}</div><div className="message-content">{message.content || (message.state === "streaming" ? <span className="typing">Thinking</span> : null)}</div></article>;
}

function Settings({ profiles, onClose, onSaved }: { profiles: Profile[]; onClose: () => void; onSaved: () => Promise<void> }) {
  const [selectedId, setSelectedId] = useState<string | null>(profiles.find((profile) => profile.is_default)?.id || profiles[0]?.id || null);
  const selected = profiles.find((profile) => profile.id === selectedId);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [apiKeyMasked, setApiKeyMasked] = useState(false);
  const [requestProtocol, setRequestProtocol] = useState<RequestProtocol>("chat_completions");
  const [transportMode, setTransportMode] = useState<TransportMode>("system");
  const [proxyUrl, setProxyUrl] = useState("");
  const [catalog, setCatalog] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setName(selected?.name || "OpenAI-compatible");
    setBaseUrl(selected?.base_url || "");
    setModel(selected?.model || "");
    const hasSavedApiKey = Boolean(selected?.api_key_configured);
    setApiKey(hasSavedApiKey ? API_KEY_MASK : "");
    setApiKeyMasked(hasSavedApiKey);
    setRequestProtocol(selected?.request_protocol || "chat_completions");
    setTransportMode(selected?.transport_mode || "system");
    setProxyUrl(selected?.proxy_url || "");
    setError(null);
    if (selected) void api.profileModels(selected.id).then((result) => setCatalog(result.models)).catch(() => setCatalog([]));
    else setCatalog([]);
  }, [selectedId, selected?.api_key_configured]);

  function createProfile() {
    setSelectedId(null);
    setCatalog([]);
    setName("OpenAI-compatible");
    setBaseUrl("");
    setModel("");
    setApiKey("");
    setApiKeyMasked(false);
    setRequestProtocol("chat_completions");
    setTransportMode("system");
    setProxyUrl("");
    setError(null);
  }

  async function refreshModels(profileId: string, syncParentCatalog = true) {
    setRefreshing(true);
    setError(null);
    try {
      const result = await api.refreshProfileModels(profileId);
      setCatalog(result.models);
      if (!model && result.models[0]) setModel(result.models[0]);
      if (syncParentCatalog) await onSaved();
      return result.models;
    } catch (reason) {
      setError((reason as Error).message);
      return [];
    } finally {
      setRefreshing(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const savedProxyUrl = transportMode === "proxy" ? proxyUrl.trim() : "";
      const replacementApiKey = apiKeyMasked ? undefined : apiKey || undefined;
      let saved = await api.saveProfile({ id: selected?.id, name: name.trim() || "OpenAI-compatible", model: model.trim(), base_url: baseUrl.trim(), api_key: replacementApiKey, temperature: 0.2, request_protocol: requestProtocol, transport_mode: transportMode, proxy_url: savedProxyUrl, is_default: selected?.is_default || profiles.length === 0 });
      setSelectedId(saved.id);
      setApiKey(saved.api_key_configured ? API_KEY_MASK : "");
      setApiKeyMasked(Boolean(saved.api_key_configured));
      if (saved.api_key_configured && saved.base_url) {
        const models = await refreshModels(saved.id, false);
        if (!saved.model && models[0]) {
          saved = await api.saveProfile({ id: saved.id, name: saved.name, model: models[0], base_url: saved.base_url, api_key_env: saved.api_key_env, temperature: saved.temperature, request_protocol: requestProtocol, transport_mode: transportMode, proxy_url: savedProxyUrl, is_default: saved.is_default });
          setModel(saved.model);
        }
      }
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function setDefault(profile: Profile) {
    try {
      await api.setDefaultProfile(profile.id);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function removeProfile(profile: Profile) {
    try {
      await api.deleteProfile(profile.id);
      const remaining = profiles.filter((item) => item.id !== profile.id);
      setSelectedId(remaining[0]?.id || null);
      await onSaved();
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  function beginApiKeyEdit() {
    if (apiKeyMasked) {
      setApiKey("");
      setApiKeyMasked(false);
    }
  }

  function restoreApiKeyMask() {
    if (!apiKey && selected?.api_key_configured) {
      setApiKey(API_KEY_MASK);
      setApiKeyMasked(true);
    }
  }

  const modelControl = catalog.length ? <select value={model} onChange={(event) => setModel(event.target.value)}><option value="" disabled>Select a model</option>{!catalog.includes(model) && model && <option value={model}>{model}</option>}{catalog.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select> : <input value={model} onChange={(event) => setModel(event.target.value)} placeholder="Save the connection, then refresh models" />;

  return <div className="modal-backdrop"><section className="settings profile-settings" aria-label="Model settings"><header><div><span className="eyebrow">RUNTIME</span><h2>Model configurations</h2></div><button onClick={onClose}>Close</button></header><div className="profile-layout"><aside className="profile-list"><div className="profile-list-head"><span>CONNECTIONS</span><button type="button" onClick={createProfile} title="Add model configuration">+</button></div>{profiles.length ? profiles.map((profile) => <button type="button" key={profile.id} className={`profile-item ${selectedId === profile.id ? "selected" : ""}`} onClick={() => setSelectedId(profile.id)}><span className="profile-item-name">{profile.name}</span><span className="profile-item-meta">{profile.api_key_configured ? "Key saved" : "Key needed"}{profile.is_default ? " / Default" : ""}</span></button>) : <div className="profile-empty">Add an OpenAI-compatible endpoint.</div>}</aside><form className="profile-form" onSubmit={save}><div className="form-heading"><div><span className="eyebrow">OPENAI COMPATIBLE</span><h3>{selected ? "Edit connection" : "New connection"}</h3></div>{selected && <div className="profile-actions"><button type="button" onClick={() => void setDefault(selected)} disabled={selected.is_default}>Set default</button><button type="button" className="danger-text" onClick={() => void removeProfile(selected)}>Remove</button></div>}</div><label>Connection name<input required value={name} onChange={(event) => setName(event.target.value)} placeholder="DeepSeek" /></label><label>API URL<input required type="url" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="https://api.example.com/v1" /></label><label>API key<input type={apiKeyMasked ? "text" : "password"} autoComplete="new-password" value={apiKey} onFocus={beginApiKeyEdit} onBlur={restoreApiKeyMask} onChange={(event) => { setApiKey(event.target.value); setApiKeyMasked(false); }} placeholder={selected?.api_key_configured ? "Enter a replacement to change it." : "Paste API key"} /></label><label>Request protocol<select value={requestProtocol} onChange={(event) => setRequestProtocol(event.target.value as RequestProtocol)}><option value="chat_completions">Chat Completions</option><option value="responses">Responses</option></select></label><label>Connection route<select value={transportMode} onChange={(event) => setTransportMode(event.target.value as TransportMode)}><option value="system">System proxy</option><option value="direct">Direct connection</option><option value="proxy">Custom proxy</option></select></label>{transportMode === "proxy" && <label>Proxy URL<input required type="url" value={proxyUrl} onChange={(event) => setProxyUrl(event.target.value)} placeholder="http://127.0.0.1:7890" /></label>}<div className="model-field"><label>Model{modelControl}</label><button type="button" onClick={() => selected && void refreshModels(selected.id)} disabled={!selected || refreshing || !selected.api_key_configured}>{refreshing ? "Loading..." : "Refresh models"}</button></div>{catalog.length > 0 && <div className="catalog-count">{catalog.length} models cached for this API URL</div>}{error && <div className="form-error" role="alert">{error}</div>}<p className="secret-note">The API key is written only to the local Runtime `.env` file. It is never saved in SQLite or returned to this page.</p><footer><button type="button" onClick={onClose}>Close</button><button className="primary" disabled={saving}>{saving ? "Saving..." : "Save configuration"}</button></footer></form></div></section></div>;
}
