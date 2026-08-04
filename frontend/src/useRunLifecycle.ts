import { useEffect, useRef, type Dispatch, type MutableRefObject } from "react";
import { api, type Message, type Run } from "./api";
import type { AppAction, AppState } from "./app-state";

const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const EXECUTING_RUN_STATUSES = new Set(["resolving", "running", "waiting_approval", "resuming"]);

export function activeRun(runs: Run[]) {
  return runs.find((run) => EXECUTING_RUN_STATUSES.has(run.status)) || runs.find((run) => ACTIVE_RUN_STATUSES.has(run.status)) || null;
}

export function activeRunId(runs: Run[]) {
  return activeRun(runs)?.id || null;
}

export function runAnchorMessageId(run: Run, messages: Message[]) {
  return messages.filter((message) => message.role === "user" && message.run_id === run.id).at(-1)?.id || run.trigger_message_id;
}

export function streamAssistantInsertionIndex(messages: Message[], runId: string, anchorIndex: number) {
  const compactionNoticeIndex = messages.findIndex((message) => message.id === `context-compacted-${runId}`);
  const compactionSummaryIndex = messages.findIndex((message) => message.id === `context-summary-${runId}`);
  return Math.max(anchorIndex, compactionNoticeIndex, compactionSummaryIndex);
}

type RunLifecycleOptions = {
  state: AppState;
  dispatch: Dispatch<AppAction>;
  selectedConversationIdRef: MutableRefObject<string | null>;
  watchedRunIdsRef: MutableRefObject<Set<string>>;
  shouldFollowTranscriptRef: MutableRefObject<boolean>;
  refreshConversationList: (projectId: string, stateFilter?: "active" | "archived") => Promise<unknown>;
  isArchivedConversation: boolean;
  selectedConversationActiveRunId: string | null;
  isCancellingSelectedRun: boolean;
};

export function useRunLifecycle({
  state,
  dispatch,
  selectedConversationIdRef,
  watchedRunIdsRef,
  shouldFollowTranscriptRef,
  refreshConversationList,
  isArchivedConversation,
  selectedConversationActiveRunId,
  isCancellingSelectedRun,
}: RunLifecycleOptions) {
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
        const insertionIndex = streamAssistantInsertionIndex(messages, runId, anchorIndex);
        messages.splice(insertionIndex + 1, 0, { id: `stream-${runId}`, run_id: runId, role: "assistant", content: text, state: "streaming", created_at: new Date().toISOString() });
      }
      return { ...current, messages };
    }});
  }

  function applySystemEvent(conversationId: string, runId: string, text: string) {
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (selectedConversationIdRef.current !== conversationId || current.conversation.id !== conversationId) return current;
      if (current.messages.some((message) => message.id === `context-compacted-${runId}`)) return current;
      const messages = [...current.messages];
      const run = current.runs.find((item) => item.id === runId);
      const anchorIndex = run ? messages.findIndex((message) => message.id === runAnchorMessageId(run, messages)) : messages.length - 1;
      messages.splice(anchorIndex + 1, 0, { id: `context-compacted-${runId}`, run_id: runId, role: "system", content: text, state: "complete", created_at: new Date().toISOString() });
      return { ...current, messages };
    }});
  }

  function applyCompactionSummary(conversationId: string, runId: string, summary: string) {
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (selectedConversationIdRef.current !== conversationId || current.conversation.id !== conversationId) return current;
      if (current.messages.some((message) => message.id === `context-summary-${runId}`)) return current;
      const messages = [...current.messages];
      const noticeIndex = messages.findIndex((message) => message.id === `context-compacted-${runId}`);
      const run = current.runs.find((item) => item.id === runId);
      const anchorIndex = run ? messages.findIndex((message) => message.id === runAnchorMessageId(run, messages)) : messages.length - 1;
      messages.splice((noticeIndex >= 0 ? noticeIndex : anchorIndex) + 1, 0, {
        id: `context-summary-${runId}`,
        role: "assistant",
        content: `Conversation summary\n\n${summary}`,
        state: "complete",
        created_at: new Date().toISOString(),
      });
      return { ...current, messages };
    }});
  }

  const activeStreamsRef = useRef(new Map<string, EventSource>());

  // Close any still-open SSE stream when the component unmounts. Streams normally
  // self-close on the "end" event, but a Run that outlives the window would leak
  // its connection otherwise. This is also the pattern later SSE consumers copy.
  useEffect(() => {
    const streams = activeStreamsRef.current;
    return () => {
      for (const stream of streams.values()) stream.close();
      streams.clear();
    };
  }, []);

  function watchRun(conversationId: string, runId: string) {
    if (watchedRunIdsRef.current.has(runId)) return;
    watchedRunIdsRef.current.add(runId);
    dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: true, runId });
    let finished = false;
    const finishRun = async () => {
      if (finished) return;
      finished = true;
      stream.close();
      activeStreamsRef.current.delete(runId);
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
      if (kind === "context_compacted") applySystemEvent(conversationId, runId, payload.payload.message);
      if (kind === "context_summary") applyCompactionSummary(conversationId, runId, payload.payload.summary);
      if (kind === "approval_required") {
        void api.conversation(conversationId).then((refreshed) => {
          if (selectedConversationIdRef.current === conversationId) dispatch({ type: "SET_CONVERSATION", value: refreshed });
        });
      }
      if (kind === "error") dispatch({ type: "SET", key: "notice", value: payload.payload.message });
      if (kind === "end") void finishRun();
    });
    activeStreamsRef.current.set(runId, stream);
  }

  async function send(content: string, toolIds: string[] = []) {
    if (!state.conversation || !content.trim() || state.isLoadingConversation || isArchivedConversation) return;
    const conversationId = state.conversation.conversation.id;
    const messageContent = content.trim();
    shouldFollowTranscriptRef.current = true;
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content: messageContent, state: "complete", created_at: new Date().toISOString() };
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, messages: [...current.messages, optimistic] } : current });
    try {
      const result = await api.send(conversationId, messageContent, toolIds);
      const runResult = result.run;
      if (!result.message?.id || !runResult?.id) throw new Error("The local Runtime returned an invalid message response. Restart the backend and try again.");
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

  return { cancel, send };
}
