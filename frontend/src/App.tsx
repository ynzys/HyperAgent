import { FormEvent, useEffect, useMemo, useState } from "react";
import { api, Conversation, Detail, Message, Profile, Project, RequestProtocol, Run, TransportMode, TreeItem } from "./api";

const welcome = "Open a local project to create a conversation. HyperAgent keeps each conversation, Run, approval, and Deep Agents thread binding inside that project context.";
const API_KEY_MASK = "********";

function compactPath(path: string) { return path.replace(/\\/g, "/"); }
function time(value: string) { return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).format(new Date(value)); }
function modelKey(profileId: string | null, modelId: string | null) { return JSON.stringify([profileId, modelId]); }

export function App() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversation, setConversation] = useState<Detail | null>(null);
  const [tree, setTree] = useState<TreeItem[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [children, setChildren] = useState<Record<string, TreeItem[]>>({});
  const [draft, setDraft] = useState("");
  const [isRunning, setIsRunning] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [catalogs, setCatalogs] = useState<Record<string, string[]>>({});
  const [showSettings, setShowSettings] = useState(false);
  const [isChoosingFolder, setIsChoosingFolder] = useState(false);
  const [isChangingModel, setIsChangingModel] = useState(false);

  useEffect(() => { void bootstrap(); }, []);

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
    const root = await api.tree(next.id);
    setTree(root.items);
    setChildren({});
    setExpanded(new Set());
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
      setConversations((items) => [next, ...items]);
      await selectConversation(next.id);
    } catch (error) {
      setNotice((error as Error).message);
    }
  }

  async function selectConversation(id: string) {
    try {
      const detail = await api.conversation(id);
      setConversation(detail);
      setIsRunning(Boolean(detail.conversation.active_run_status));
    } catch (error) {
      setNotice((error as Error).message);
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
    if (!conversation || !draft.trim() || isRunning) return;
    const content = draft.trim();
    setDraft("");
    setIsRunning(true);
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content, state: "complete", created_at: new Date().toISOString() };
    setConversation((current) => current ? { ...current, messages: [...current.messages, optimistic] } : current);
    try {
      const result = await api.send(conversation.conversation.id, content);
      let finished = false;
      const finishRun = async () => {
        if (finished) return;
        finished = true;
        stream.close();
        setIsRunning(false);
        const refreshed = await api.conversation(conversation.conversation.id);
        setConversation(refreshed);
        const data = await api.project(refreshed.conversation.project_id);
        setConversations(data.conversations);
      };
      const stream = api.events(result.run.id, async (kind, payload) => {
        if (kind === "assistant_delta") {
          setConversation((current) => {
            if (!current) return current;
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
      setIsRunning(false);
      setNotice((error as Error).message);
    }
  }

  async function cancel() {
    const run = conversation?.runs.find((item) => ["queued", "resolving", "running", "waiting_approval", "resuming"].includes(item.status));
    if (run) await api.cancel(run.id);
  }

  const activeModel = useMemo(() => profiles.find((profile) => profile.is_default) || profiles[0], [profiles]);
  const modelChoices = useMemo(() => {
    const choices = profiles.flatMap((profile) => {
      const modelIds = [...new Set([profile.model, ...(catalogs[profile.id] || [])].filter(Boolean))];
      return modelIds.map((modelId) => ({ profileId: profile.id, modelId, label: `${profile.name} / ${modelId}` }));
    });
    const bound = conversation?.conversation;
    if (bound?.model_profile_id && bound.model_id && !choices.some((item) => item.profileId === bound.model_profile_id && item.modelId === bound.model_id)) {
      const profile = profiles.find((item) => item.id === bound.model_profile_id);
      choices.unshift({ profileId: bound.model_profile_id, modelId: bound.model_id, label: `${profile?.name || "Configured model"} / ${bound.model_id}` });
    }
    return choices;
  }, [profiles, catalogs, conversation?.conversation.model_profile_id, conversation?.conversation.model_id]);
  const selectedModelKey = conversation ? modelKey(
    conversation.conversation.model_profile_id || activeModel?.id || null,
    conversation.conversation.model_id || activeModel?.model || null,
  ) : "";

  async function changeConversationModel(value: string) {
    if (!conversation || !value || isRunning) return;
    const selected = modelChoices.find((item) => modelKey(item.profileId, item.modelId) === value);
    if (!selected) return;
    setIsChangingModel(true);
    setNotice(null);
    try {
      const updated = await api.setConversationModel(conversation.conversation.id, { model_profile_id: selected.profileId, model_id: selected.modelId });
      setConversation((current) => current ? { ...current, conversation: { ...current.conversation, ...updated } } : current);
      setConversations((items) => items.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
    } catch (error) {
      setNotice((error as Error).message);
    } finally {
      setIsChangingModel(false);
    }
  }

  return <main className="shell">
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
      <div className="rail-head"><span>CONVERSATIONS</span><button disabled={!project} onClick={createConversation}>New chat</button></div>
      {project && <div className="workspace-label">{project.display_name}</div>}
      <div className="conversation-list">{conversations.map((item) => <button key={item.id} onClick={() => selectConversation(item.id)} className={`conversation-row ${conversation?.conversation.id === item.id ? "selected" : ""}`}><span className="conversation-title">{item.title}</span><span className="conversation-meta">{item.active_run_status ? "Running" : time(item.updated_at)}</span></button>)}</div>
      <div className="rail-footer"><button onClick={() => setShowSettings(true)}>Model settings</button><span>{activeModel ? activeModel.name : "Demo mode"}</span></div>
    </aside>
    <section className="workbench">
      <header className="conversation-header">
        <div><span className="eyebrow">{project ? project.display_name : "LOCAL WORKSPACE"}</span><h1>{conversation?.conversation.title || "Workspace conversations"}</h1></div>
        <div className="header-actions">
          {conversation && <label className="conversation-model"><span>MODEL</span><select aria-label="Conversation model" value={selectedModelKey} onChange={(event) => void changeConversationModel(event.target.value)} disabled={isRunning || isChangingModel || !modelChoices.length}><option value="">{modelChoices.length ? "Choose a model" : "Demo mode"}</option>{modelChoices.map((choice) => <option key={modelKey(choice.profileId, choice.modelId)} value={modelKey(choice.profileId, choice.modelId)}>{choice.label}</option>)}</select></label>}
          <button className="settings-trigger" onClick={() => setShowSettings(true)}>Model settings</button>
          {isRunning && <button className="danger" onClick={cancel}>Cancel Run</button>}
          <span className={`runtime-dot ${isRunning ? "live" : ""}`}>{isRunning ? "Working" : "Ready"}</span>
        </div>
      </header>
      {!conversation ? <section className="empty-stage"><div className="empty-index">01</div><h2>Start in a project.</h2><p>{project ? "Create a conversation to bind its history and runtime state to this working directory." : welcome}</p>{project && <button className="primary" onClick={createConversation}>New conversation</button>}</section> : <>
        <div className="transcript">{conversation.messages.length ? conversation.messages.map((message) => <MessageView key={message.id} message={message} />) : <div className="start-copy">This conversation is ready. Its Deep Agents thread has been created but no model request has been made.</div>}{isRunning && <div className="run-strip"><span className="pulse" /> Run active. Events are being persisted locally.</div>}</div>
        <form className="composer" onSubmit={send}><textarea value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={isRunning ? "Wait for the current Run to finish" : "Ask about this project..."} disabled={isRunning} rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} /><button className="primary" disabled={!draft.trim() || isRunning}>Send</button></form>
      </>}
    </section>
    {notice && <div className="notice" role="alert"><span>{notice}</span><button onClick={() => setNotice(null)}>Dismiss</button></div>}
    {showSettings && <Settings profiles={profiles} onClose={() => setShowSettings(false)} onSaved={refreshProfiles} />}
  </main>;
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
