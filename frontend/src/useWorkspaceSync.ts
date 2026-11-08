import { useEffect, useRef } from "react";
import { api, ApiError, type Conversation, type ConversationState, type Project, type ProjectListState } from "./api";
import { subscribeRuntimeEvents } from "./runtime-events";

/** Shared invalidation only; never reloads chat messages, sends or composer state. */
export function useWorkspaceSync(sessionKey: string | null, context: string, refresh: (current: () => boolean) => Promise<void>) {
  const callback = useRef(refresh);
  const identity = useRef({ sessionKey, context });
  callback.current = refresh;
  identity.current = { sessionKey, context };
  useEffect(() => {
    if (!sessionKey) return;
    let alive = true, busy = false, dirty = false, revision = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const current = (version: number) => alive && version === revision && identity.current.sessionKey === sessionKey && identity.current.context === context;
    const flush = async () => {
      timer = undefined;
      if (!alive || busy || document.visibilityState === "hidden") return;
      busy = true; dirty = false;
      const version = revision;
      let timeout: ReturnType<typeof setTimeout> | undefined;
      try {
        await Promise.race([
          callback.current(() => current(version)),
          new Promise<never>((_resolve, reject) => { timeout = setTimeout(() => { revision++; reject(new Error("Workspace sync timed out")); }, 15_000); }),
        ]);
      }
      catch { /* A transient failure must not clear usable data. Retry on the next signal. */ }
      finally {
        if (timeout) clearTimeout(timeout);
        busy = false;
        if (alive && dirty) timer = setTimeout(() => void flush(), 200);
      }
    };
    const request = () => {
      revision++; dirty = true;
      if (timer) clearTimeout(timer);
      if (!busy) timer = setTimeout(() => void flush(), 200);
    };
    const unsubscribe = subscribeRuntimeEvents((event) => {
      if (event.kind.startsWith("workspace.")) request();
    });
    const foreground = () => { if (document.visibilityState !== "hidden") request(); };
    window.addEventListener("focus", foreground);
    window.addEventListener("online", foreground);
    document.addEventListener("visibilitychange", foreground);
    // Also covers a dropped event / unavailable EventSource, without per-chat polling.
    const fallback = setInterval(foreground, 60_000);
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
      clearInterval(fallback); unsubscribe();
      window.removeEventListener("focus", foreground);
      window.removeEventListener("online", foreground);
      document.removeEventListener("visibilitychange", foreground);
    };
  }, [sessionKey, context]);
}

export type WorkspaceSnapshot = {
  projects: Project[];
  project: Project | null;
  lists: Record<string, Conversation[]>;
  conversation: Conversation | null;
};

async function available<T>(read: () => Promise<T>): Promise<T | null> {
  try { return await read(); }
  catch (error) { if (error instanceof ApiError && error.status === 404) return null; throw error; }
}

/** Read metadata, including tombstones missed while disconnected. Network errors are not deletion. */
export async function readWorkspaceSnapshot(projectState: ProjectListState, conversationState: ConversationState, projectIds: string[], selectedProjectId?: string, selectedConversationId?: string): Promise<WorkspaceSnapshot> {
  const projects = await api.projects(projectState);
  const project = projects.find((item) => item.id === selectedProjectId)
    ?? (selectedProjectId ? (await available(() => api.project(selectedProjectId)))?.project : null) ?? null;
  const ids = [...new Set([...projectIds, ...(project ? [project.id] : [])])].filter((id) => projects.some((item) => item.id === id) || project?.id === id);
  const entries = await Promise.all(ids.map(async (id) => [id, await available(() => api.conversations(id, conversationState)) ?? []] as const));
  const lists = Object.fromEntries(entries);
  const conversation = selectedConversationId
    ? Object.values(lists).flat().find((item) => item.id === selectedConversationId)
      ?? (project ? (await available(() => api.conversation(selectedConversationId)))?.conversation : null) ?? null
    : null;
  return { projects, project, lists, conversation };
}
