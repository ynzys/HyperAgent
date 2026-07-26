const API = "http://127.0.0.1:8765";

export type Project = { id: string; canonical_path: string; display_name: string; trust_state: string };
export type Conversation = { id: string; project_id: string; title: string; model_profile_id?: string | null; model_id?: string | null; updated_at: string; active_run_status?: string | null };
export type Message = { id: string; role: "user" | "assistant" | "system"; content: string; state: string; created_at: string };
export type Run = { id: string; status: string; sequence: number; error_message?: string | null };
export type Detail = { conversation: Conversation; thread_id: string; messages: Message[]; runs: Run[]; approvals: unknown[]; artifacts: unknown[] };
export type TreeItem = { name: string; path: string; kind: "directory" | "file" };
export type TransportMode = "system" | "direct" | "proxy";
export type RequestProtocol = "chat_completions" | "responses";
export type Profile = { id: string; name: string; provider: string; model: string; base_url: string; api_key_env: string; temperature: number; request_protocol?: RequestProtocol; transport_mode?: TransportMode; proxy_url?: string; is_default: boolean; api_key_configured: boolean };
export type ProfileInput = Partial<Profile> & { name: string; model: string; api_key?: string; clear_api_key?: boolean };
export type ChooseProjectResult = { cancelled: boolean; project?: Project; conversations?: Conversation[] };
export type ModelCatalog = { base_url: string; models: string[] };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, init);
  if (!response.ok) throw new Error((await response.json().catch(() => ({ detail: response.statusText }))).detail || response.statusText);
  return response.json();
}

export const api = {
  projects: () => request<Project[]>("/projects"),
  chooseProjectFolder: () => request<ChooseProjectResult>("/projects/choose-folder", { method: "POST" }),
  openProject: (path: string) => request<{ project: Project; conversations: Conversation[] }>("/projects/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  project: (id: string) => request<{ project: Project; conversations: Conversation[] }>(`/projects/${id}`),
  tree: (id: string, path = "") => request<{ path: string; items: TreeItem[] }>(`/projects/${id}/tree?path=${encodeURIComponent(path)}`),
  createConversation: (projectId: string, model?: { model_profile_id: string; model_id?: string | null }) => request<Conversation>(`/projects/${projectId}/conversations`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(model || {}) }),
  conversation: (id: string) => request<Detail>(`/conversations/${id}`),
  setConversationModel: (id: string, model: { model_profile_id: string | null; model_id?: string | null }) => request<Conversation>(`/conversations/${id}/model-profile`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(model) }),
  send: (id: string, content: string) => request<{ run: Run }>(`/conversations/${id}/messages`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }) }),
  cancel: (id: string) => request(`/runs/${id}/cancel`, { method: "POST" }),
  profiles: () => request<Profile[]>("/model-profiles"),
  saveProfile: (profile: ProfileInput) => request<Profile>("/model-profiles", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  setDefaultProfile: (id: string) => request<Profile>(`/model-profiles/${id}/default`, { method: "POST" }),
  deleteProfile: (id: string) => request<{ ok: boolean }>(`/model-profiles/${id}`, { method: "DELETE" }),
  profileModels: (id: string) => request<ModelCatalog>(`/model-profiles/${id}/models`),
  refreshProfileModels: (id: string) => request<ModelCatalog>(`/model-profiles/${id}/models/refresh`, { method: "POST" }),
  events: (runId: string, handler: (kind: string, payload: any) => void) => {
    const stream = new EventSource(`${API}/runs/${runId}/events`);
    for (const kind of ["runtime", "assistant_delta", "completed", "error", "cancelled", "end"]) {
      stream.addEventListener(kind, (event) => handler(kind, JSON.parse((event as MessageEvent).data)));
    }
    stream.onerror = () => {
      handler("end", {});
      stream.close();
    };
    return stream;
  },
};
