const API = import.meta.env.VITE_HYPERAGENT_API_URL || "http://127.0.0.1:8765";
const SMOKE_PROJECT_PATH = import.meta.env.VITE_HYPERAGENT_SMOKE_PROJECT_PATH?.trim();
const PREVIEW_API = new URL(API);

// Project HTML runs on localhost, a separate origin from the Runtime API on 127.0.0.1.
if (PREVIEW_API.hostname === "127.0.0.1") PREVIEW_API.hostname = "localhost";

export type Project = { id: string; canonical_path: string; display_name: string; trust_state: string; archived: boolean; removed: boolean };
export type ProjectListState = "active" | "archived" | "removed";
export type ConversationState = "active" | "archived";
export type Conversation = { id: string; project_id: string; title: string; lifecycle_state: ConversationState; model_profile_id?: string | null; model_id?: string | null; updated_at: string; active_run_status?: string | null };
export type Message = { id: string; run_id?: string | null; role: "user" | "assistant" | "system"; content: string; state: string; created_at: string };
export type Run = { id: string; trigger_message_id: string; status: string; sequence: number; error_message?: string | null; capability_snapshot?: Record<string, unknown>; permission_policy?: PermissionPolicy | null };
export type ApprovalDecision = "approve" | "reject";
export type Approval = { id: string; run_id: string; status: "pending" | "approved" | "rejected"; action_kind: string; action_payload: Record<string, unknown>; decision?: string | null; requested_at: string; decided_at?: string | null };
export type Detail = { conversation: Conversation; messages: Message[]; runs: Run[]; approvals: Approval[]; artifacts: unknown[] };
export type RunEventStream = Pick<EventSource, "close">;
export type TreeItem = { name: string; path: string; kind: "directory" | "file" };
export type TreePage = { path: string; items: TreeItem[]; next_offset?: number | null };
export type ResourceContent = { path: string; name: string; media_type: string; content: string; revision: string };
export type TransportMode = "system" | "direct" | "proxy";
export type RequestProtocol = "chat_completions" | "responses";
export type Profile = { id: string; name: string; provider: string; model: string; base_url: string; api_key_env: string; temperature: number; request_protocol?: RequestProtocol; transport_mode?: TransportMode; proxy_url?: string; is_default: boolean; api_key_configured: boolean; api_key_length?: number };
export type ProfileInput = Partial<Profile> & {
  name: string;
  model: string;
  api_key?: string;
  clear_api_key?: boolean;
  discovered_models?: Array<Pick<ModelCapability, "model_id" | "context_window">>;
};
export type ChooseProjectResult = { cancelled: boolean; project?: Project; conversations?: Conversation[] };
export type ModelCapability = {
  model_id: string;
  context_window: number | null;
  source: string;
  updated_at?: string;
};
export type ModelCapabilityInput = {
  model_id: string;
  context_window?: number | null;
};
export type ModelCatalog = { base_url: string; models: string[]; capabilities: ModelCapability[] };
export type ContextSettings = { auto_compact_threshold: number };
export type PermissionDecision = "allow" | "interrupt" | "deny";
export type ExecutionBackend = "filesystem" | "local_shell";
export type ProjectPermissionPreset = "chat_only" | "controlled" | "project_full" | "full_access";
export type PermissionPolicy = {
  execution_backend: ExecutionBackend;
  filesystem_read: PermissionDecision;
  filesystem_write: PermissionDecision;
  execute: PermissionDecision;
};
export type ApplicationSettings = { default_web_url: string; default_project_permission_preset?: ProjectPermissionPreset };
export type SendResult = { message: Message; run: Run; queued: boolean };
export type ContextUsage = {
  estimated_prompt_tokens?: number;
  history_tokens?: number;
  draft_tokens?: number;
  system_tokens?: number;
  context_window?: number | null;
  remaining_tokens?: number | null;
  usage_ratio?: number | null;
  auto_compact_threshold?: number | null;
  is_compacted?: boolean;
  is_estimate?: boolean;
};
export type CompactionResult = { compacted: boolean; summarized_message_count: number };

const RUNTIME_WRITE_TOKEN_HEADER = "X-HyperAgent-Request-Token";
const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
let runtimeWriteToken: string | null = null;
let runtimeWriteTokenRequest: Promise<string> | null = null;

async function getRuntimeWriteToken() {
  if (runtimeWriteToken) return runtimeWriteToken;
  if (!runtimeWriteTokenRequest) {
    runtimeWriteTokenRequest = fetch(`${API}/runtime/request-token`)
      .then(async (response) => {
        if (!response.ok) throw new Error((await response.json().catch(() => ({ detail: response.statusText }))).detail || response.statusText);
        const body = await response.json() as { token?: unknown };
        if (typeof body.token !== "string" || !body.token) throw new Error("Local Runtime returned an invalid request token");
        runtimeWriteToken = body.token;
        return body.token;
      })
      .finally(() => { runtimeWriteTokenRequest = null; });
  }
  return runtimeWriteTokenRequest;
}

async function request<T>(path: string, init?: RequestInit, retried = false, alwaysToken = false): Promise<T> {
  const method = (init?.method || "GET").toUpperCase();
  const needsWriteToken = alwaysToken || WRITE_METHODS.has(method);
  const headers = new Headers(init?.headers);
  if (needsWriteToken) headers.set(RUNTIME_WRITE_TOKEN_HEADER, await getRuntimeWriteToken());
  const response = await fetch(`${API}${path}`, needsWriteToken ? { ...init, headers } : init);
  if (response.status === 403 && needsWriteToken && !retried) {
    runtimeWriteToken = null;
    return request<T>(path, init, true);
  }
  if (!response.ok) throw new Error((await response.json().catch(() => ({ detail: response.statusText }))).detail || response.statusText);
  return response.json();
}

async function chooseProjectFolder(): Promise<ChooseProjectResult> {
  if (SMOKE_PROJECT_PATH) {
    const result = await request<{ project: Project; conversations: Conversation[] }>("/projects/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: SMOKE_PROJECT_PATH }),
    });
    return { cancelled: false, ...result };
  }

  if (!("__TAURI_INTERNALS__" in window)) {
    return request<ChooseProjectResult>("/projects/choose-folder", { method: "POST" });
  }

  const { open } = await import("@tauri-apps/plugin-dialog");
  const selectedPath = await open({ directory: true, multiple: false, title: "Select HyperAgent project folder" });
  if (!selectedPath || Array.isArray(selectedPath)) return { cancelled: true };

  const result = await request<{ project: Project; conversations: Conversation[] }>("/projects/open", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: selectedPath }),
  });
  return { cancelled: false, ...result };
}

async function sendMessage(conversationId: string, content: string): Promise<SendResult> {
  const result = await request<Partial<SendResult>>(`/conversations/${conversationId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!result.message?.id || !result.run?.id || typeof result.queued !== "boolean") {
    throw new Error("The local Runtime returned an outdated message response. Restart the backend and try again.");
  }
  return result as SendResult;
}

export const api = {
  projects: (state: ProjectListState = "active") => request<Project[]>(`/projects?state=${state}`),
  reorderProjects: (state: ProjectListState, projectIds: string[]) => request<Project[]>("/projects/order", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state, project_ids: projectIds }) }),
  chooseProjectFolder,
  openProject: (path: string) => request<{ project: Project; conversations: Conversation[] }>("/projects/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  project: (id: string) => request<{ project: Project; conversations: Conversation[] }>(`/projects/${id}`),
  renameProject: (id: string, displayName: string) => request<Project>(`/projects/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ display_name: displayName }) }),
  archiveProject: (id: string) => request<Project>(`/projects/${id}/archive`, { method: "POST" }),
  restoreProject: (id: string) => request<Project>(`/projects/${id}/restore`, { method: "POST" }),
  removeProject: (id: string) => request<Project>(`/projects/${id}/remove`, { method: "POST" }),
  restoreProjectToList: (id: string) => request<Project>(`/projects/${id}/restore-to-list`, { method: "POST" }),
  openProjectDirectory: (id: string) => request<{ ok: boolean }>(`/projects/${id}/open-directory`, { method: "POST" }),
  deleteProject: (id: string) => request<{ ok: boolean }>(`/projects/${id}`, { method: "DELETE" }),
  conversations: (projectId: string, state: ConversationState) => request<Conversation[]>(`/projects/${projectId}/conversations?state=${encodeURIComponent(state)}`),
  reorderConversations: (projectId: string, state: ConversationState, conversationIds: string[]) => request<Conversation[]>(`/projects/${projectId}/conversations/order`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state, conversation_ids: conversationIds }) }),
  tree: (id: string, path = "", offset = 0) => request<TreePage>(`/projects/${id}/tree?path=${encodeURIComponent(path)}&offset=${offset}`),
  resourceContent: (projectId: string, path: string) => request<ResourceContent>(`/projects/${projectId}/resources/content?path=${encodeURIComponent(path)}`),
  saveResourceContent: (projectId: string, path: string, content: string, expectedRevision: string | null) => request<{ path: string; revision: string }>(`/projects/${projectId}/resources/content`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path, content, expected_revision: expectedRevision }) }),
  resourceBlobUrl: (projectId: string, path: string) => `${API}/projects/${projectId}/resources/blob?path=${encodeURIComponent(path)}`,
  resourcePreviewUrl: (projectId: string, path: string) => `${PREVIEW_API.origin}/projects/${projectId}/resources/preview/${path.split("/").map(encodeURIComponent).join("/")}`,
  renameResource: (projectId: string, path: string, newName: string) => request<TreeItem>(`/projects/${projectId}/resources/rename`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path, new_name: newName }) }),
  deleteResource: (projectId: string, path: string) => request<{ ok: boolean }>(`/projects/${projectId}/resources?path=${encodeURIComponent(path)}`, { method: "DELETE" }),
  openResourceExternally: (projectId: string, path: string) => request<{ ok: boolean }>(`/projects/${projectId}/resources/open`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  openExternalUrl: (url: string) => request<{ ok: boolean }>("/external/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) }),
  revealResource: (projectId: string, path: string) => request<{ ok: boolean }>(`/projects/${projectId}/resources/reveal`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  createConversation: (projectId: string, model?: { model_profile_id: string; model_id?: string | null }) => request<Conversation>(`/projects/${projectId}/conversations`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(model || {}) }),
  conversation: (id: string) => request<Detail>(`/conversations/${id}`),
  renameConversation: (id: string, title: string) => request<Conversation>(`/conversations/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) }),
  archiveConversation: (id: string) => request<Conversation>(`/conversations/${id}/archive`, { method: "POST" }),
  restoreConversation: (id: string) => request<Conversation>(`/conversations/${id}/restore`, { method: "POST" }),
  deleteConversation: (id: string) => request<{ ok: boolean }>(`/conversations/${id}`, { method: "DELETE" }),
  setConversationModel: (id: string, model: { model_profile_id: string | null; model_id?: string | null }) => request<Conversation>(`/conversations/${id}/model-profile`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(model) }),
  contextUsage: (id: string, draft = "", signal?: AbortSignal) => request<ContextUsage>(`/conversations/${id}/context-usage`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft ? { draft } : {}), signal }),
  compactConversation: (id: string) => request<CompactionResult>(`/conversations/${id}/compact`, { method: "POST" }),
  send: sendMessage,
  decideApproval: (id: string, decision: ApprovalDecision) => request<{ approval: Approval; run: Run }>(`/approvals/${id}/decision`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision }) }),
  cancel: (id: string) => request(`/runs/${id}/cancel`, { method: "POST" }),
  profiles: () => request<Profile[]>("/model-profiles"),
  saveProfile: (profile: ProfileInput) => request<Profile>("/model-profiles", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  setDefaultProfile: (id: string) => request<Profile>(`/model-profiles/${id}/default`, { method: "POST" }),
  deleteProfile: (id: string) => request<{ ok: boolean }>(`/model-profiles/${id}`, { method: "DELETE" }),
  profileApiKey: (id: string) => request<{ api_key: string }>(`/model-profiles/${id}/api-key`, undefined, false, true),
  profileModels: (id: string) => request<ModelCatalog>(`/model-profiles/${id}/models`),
  previewProfileModels: (profile: ProfileInput) => request<ModelCatalog>("/model-profiles/models/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  refreshProfileModels: (id: string) => request<ModelCatalog>(`/model-profiles/${id}/models/refresh`, { method: "POST" }),
  saveModelCapability: (id: string, capability: ModelCapabilityInput) => request<ModelCapability>(`/model-profiles/${id}/model-capabilities`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(capability) }),
  deleteModelCapability: (id: string, modelId: string) => request<ModelCatalog>(`/model-profiles/${id}/model-capabilities?model_id=${encodeURIComponent(modelId)}`, { method: "DELETE" }),
  contextSettings: () => request<ContextSettings>("/context-settings"),
  saveContextSettings: (settings: ContextSettings) => request<ContextSettings>("/context-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  applicationSettings: () => request<ApplicationSettings>("/application-settings"),
  saveApplicationSettings: (settings: Partial<ApplicationSettings>) => request<ApplicationSettings>("/application-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  projectPermissionPolicy: (id: string, signal?: AbortSignal) => request<PermissionPolicy>(`/projects/${id}/permission-policy`, { signal }),
  saveProjectPermissionPreset: (id: string, preset: ProjectPermissionPreset) => request<PermissionPolicy>(`/projects/${id}/permission-policy`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ preset }) }),
  events: (runId: string, handler: (kind: string, payload: any) => void): RunEventStream => {
    const stream = new EventSource(`${API}/runs/${runId}/events`);
    for (const kind of ["runtime", "assistant_delta", "context_compacted", "context_summary", "approval_required", "approval_resolved", "completed", "error", "cancelled", "end"]) {
      stream.addEventListener(kind, (event) => {
        try {
          handler(kind, JSON.parse((event as MessageEvent).data));
        } catch {
          // A malformed frame must not kill the subscription; the durable log resumes by sequence.
        }
      });
    }
    stream.onerror = () => {
      // Transient failures stay CONNECTING: the browser reconnects with Last-Event-ID.
      // Only a server-closed stream without a terminal event is treated as end.
      if (stream.readyState === EventSource.CLOSED) handler("end", {});
    };
    return stream;
  },
};
