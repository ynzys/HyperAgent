import { useEffect, useRef, type Dispatch, type MutableRefObject } from "react";
import { api, CANCEL_REQUEST_TIMEOUT_MS, type AgentMode, type Approval, type Detail, type Message, type MessageAttachment, type Run, type RunEventStream } from "./api";
import type { AppAction, AppState } from "./app-state";
import { useI18n } from "./i18n";
import { toolMayChangeWorkspace } from "./workspace-mutation";
import { IS_WEB_MODE } from "./product";

const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const EXECUTING_RUN_STATUSES = new Set(["resolving", "running", "waiting_approval", "resuming"]);
const LIVE_SIDE_EFFECT_RUN_EVENT_KINDS = new Set(["tool.started", "tool.completed", "tool.failed", "approval_required", "approval_resolved"]);

export function activeRun(runs: Run[]) {
  return runs.find((run) => EXECUTING_RUN_STATUSES.has(run.status)) || runs.find((run) => ACTIVE_RUN_STATUSES.has(run.status)) || null;
}

export function activeRunId(runs: Run[]) {
  return activeRun(runs)?.id || null;
}

export function runAnchorMessageId(run: Run, messages: Message[]) {
  return messages.filter((message) => message.role === "user" && message.run_id === run.id).at(-1)?.id || run.trigger_message_id;
}

export type PendingConversationResult = {
  message: Message;
  run: Run;
};

export function streamAssistantInsertionIndex(messages: Message[], runId: string, anchorIndex: number) {
  return anchorIndex;
}

export function syncPersistedAssistantRun(current: Detail, refreshed: Detail, runId: string) {
  if (current.conversation.id !== refreshed.conversation.id) return current;
  const persisted = refreshed.messages.filter((message) => message.role === "assistant" && message.run_id === runId);
  if (persisted.length === 0) return current;
  const messages = [...current.messages];
  for (const answer of persisted) {
    const index = messages.findIndex((message) => message.role === "assistant" && (message.id === answer.id || message.run_id === runId));
    if (index >= 0) {
      const existing = messages[index];
      messages[index] = {
        ...answer,
        content: existing.content.length > answer.content.length ? existing.content : answer.content,
      };
    } else {
      const run = current.runs.find((item) => item.id === runId);
      const anchorIndex = run ? messages.findIndex((message) => message.id === runAnchorMessageId(run, messages)) : messages.length - 1;
      messages.splice(streamAssistantInsertionIndex(messages, runId, anchorIndex) + 1, 0, answer);
    }
  }
  return { ...current, messages };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function approvalFromEventPayload(payload: unknown, runId?: string, kind?: "approval_required" | "approval_resolved"): Approval | null {
  if (!isRecord(payload)) return null;
  if (typeof payload.approval_id === "string" && typeof payload.action_kind === "string") {
    const eventRunId = typeof payload.run_id === "string" && payload.run_id ? payload.run_id : runId;
    const status = payload.status;
    if (!eventRunId || (status !== "pending" && status !== "approved" && status !== "rejected")) return null;
    const nestedApproval = isRecord(payload.approval) ? payload.approval : {};
    const actionPayload = isRecord(nestedApproval.action_payload)
      ? nestedApproval.action_payload
      : { tools: Array.isArray(payload.tools) ? payload.tools : [], tool_summaries: Array.isArray(payload.tools) ? payload.tools : [] };
    return {
      id: payload.approval_id,
      run_id: eventRunId,
      status,
      action_kind: payload.action_kind,
      action_payload: actionPayload,
      decision: typeof payload.decision === "string" ? payload.decision : null,
      requested_at: typeof nestedApproval.requested_at === "string" ? nestedApproval.requested_at : new Date().toISOString(),
      decided_at: typeof nestedApproval.decided_at === "string" ? nestedApproval.decided_at : null,
    };
  }
  if (isRecord(payload.approval)) {
    const approval = payload.approval;
    const status = approval.status;
    if (
      typeof approval.id !== "string"
      || typeof approval.run_id !== "string"
      || (status !== "pending" && status !== "approved" && status !== "rejected")
      || typeof approval.action_kind !== "string"
      || !isRecord(approval.action_payload)
      || typeof approval.requested_at !== "string"
      || (approval.decision !== undefined && approval.decision !== null && typeof approval.decision !== "string")
      || (approval.decided_at !== undefined && approval.decided_at !== null && typeof approval.decided_at !== "string")
    ) return null;
    return {
      id: approval.id,
      run_id: approval.run_id,
      status,
      action_kind: approval.action_kind,
      action_payload: approval.action_payload,
      decision: typeof approval.decision === "string" ? approval.decision : null,
      requested_at: approval.requested_at,
      decided_at: typeof approval.decided_at === "string" ? approval.decided_at : null,
    };
  }
  if (!runId || !kind || typeof payload.approval_id !== "string" || typeof payload.action !== "string") return null;
  const timestamp = new Date().toISOString();
  if (kind === "approval_required") {
    return {
      id: payload.approval_id,
      run_id: runId,
      status: "pending",
      action_kind: payload.action,
      action_payload: { tools: Array.isArray(payload.tools) ? payload.tools : [] },
      requested_at: timestamp,
    };
  }
  if (payload.decision !== "approve" && payload.decision !== "reject") return null;
  return {
    id: payload.approval_id,
    run_id: runId,
    status: payload.decision === "approve" ? "approved" : "rejected",
    action_kind: payload.action,
    action_payload: { tools: Array.isArray(payload.tools) ? payload.tools : [] },
    decision: payload.decision,
    requested_at: timestamp,
    decided_at: timestamp,
  };
}

export function upsertApproval(approvals: Approval[], approval: Approval) {
  return approvals.some((current) => current.id === approval.id)
    ? approvals.map((current) => current.id === approval.id ? approval : current)
    : [approval, ...approvals];
}

type RunLifecycleOptions = {
  state: AppState;
  dispatch: Dispatch<AppAction>;
  selectedConversationIdRef: MutableRefObject<string | null>;
  watchedRunIdsRef: MutableRefObject<Set<string>>;
  shouldFollowTranscriptRef: MutableRefObject<boolean>;
  pendingConversationResultsRef?: MutableRefObject<Map<string, PendingConversationResult[]>>;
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
  pendingConversationResultsRef,
  refreshConversationList,
  isArchivedConversation,
  selectedConversationActiveRunId,
  isCancellingSelectedRun,
}: RunLifecycleOptions) {
  const { t } = useI18n();
  function applyAssistantDelta(conversationId: string, runId: string, text: string) {
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (selectedConversationIdRef.current !== conversationId || current.conversation.id !== conversationId) return current;
      if (current.approvals.some((a) => a.run_id === runId && a.status === "pending")) return current;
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

  const approvalEventVersionsRef = useRef(new Map<string, number>());

  function applyApprovalUpdate(conversationId: string, approval: Approval) {
    const nextVersion = (approvalEventVersionsRef.current.get(conversationId) || 0) + 1;
    approvalEventVersionsRef.current.set(conversationId, nextVersion);
    if (selectedConversationIdRef.current === conversationId) {
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
        if (current.conversation.id !== conversationId) return current;
        return { ...current, approvals: upsertApproval(current.approvals, approval) };
      }});
    }
    return nextVersion;
  }

  function markRunSideEffect(conversationId: string, runId: string) {
    if (selectedConversationIdRef.current !== conversationId) return;
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (current.conversation.id !== conversationId) return current;
      let changed = false;
      const runs = current.runs.map((run) => {
        if (run.id !== runId) return run;
        const currentCount = typeof run.side_effect_event_count === "number" ? run.side_effect_event_count : 0;
        if (currentCount >= 1) return run;
        changed = true;
        return { ...run, side_effect_event_count: 1 };
      });
      return changed ? { ...current, runs } : current;
    }});
  }

  function settleLiveAssistant(conversationId: string, runId: string, runStatus?: string) {
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
      if (current.conversation.id !== conversationId) return current;
      const messages = current.messages.map((message) => (
        message.run_id === runId && message.role === "assistant" && message.state === "streaming"
          ? { ...message, state: "complete", completed_at: message.completed_at || new Date().toISOString() }
          : message
      ));
      const runs = runStatus
        ? current.runs.map((run) => run.id === runId && ACTIVE_RUN_STATUSES.has(run.status) ? { ...run, status: runStatus } : run)
        : current.runs;
      const conversation = runStatus ? { ...current.conversation, active_run_status: runStatus } : current.conversation;
      return { ...current, messages, runs, conversation };
    }});
    if (runStatus) dispatch({ type: "SET_CONVERSATION_RUN_STATUS", conversationId, status: runStatus });
  }

  function applyApprovalEvent(conversationId: string, runId: string, kind: "approval_required" | "approval_resolved", payload: unknown) {
    const approval = approvalFromEventPayload(payload, runId, kind);
    if (!approval || approval.run_id !== runId) {
      if (selectedConversationIdRef.current === conversationId) {
        dispatch({ type: "SET", key: "notice", value: t("chat.invalidApprovalEvent") });
      }
      return;
    }
    const refreshVersion = applyApprovalUpdate(conversationId, approval);
    if (selectedConversationIdRef.current !== conversationId) return;
    void api.conversation(conversationId)
      .then((refreshed) => {
        if (
          selectedConversationIdRef.current === conversationId
          && approvalEventVersionsRef.current.get(conversationId) === refreshVersion
        ) {
          dispatch({ type: "SET_CONVERSATION", value: refreshed });
          dispatch({ type: "SET_CONVERSATION_RUN_STATUS", conversationId, status: refreshed.conversation.active_run_status || activeRun(refreshed.runs)?.status || null });
        }
      })
      .catch(() => {
        if (
          selectedConversationIdRef.current === conversationId
          && approvalEventVersionsRef.current.get(conversationId) === refreshVersion
        ) {
          dispatch({ type: "SET", key: "notice", value: t("chat.approvalSyncFailed") });
        }
      });
  }

  const activeStreamsRef = useRef(new Map<string, RunEventStream>());
  const activeWebPollTimersRef = useRef(new Map<string, number>());
  const disposedRef = useRef(false);
  const lifetimeRef = useRef(0);
  const lastEventSequenceRef = useRef(new Map<string, number>());

  // Close any still-open SSE stream when the component unmounts. Streams normally
  // self-close on the "end" event, but a Run that outlives the window would leak
  // its connection otherwise. This is also the pattern later SSE consumers copy.
  useEffect(() => {
    disposedRef.current = false;
    lifetimeRef.current += 1;
    const streams = activeStreamsRef.current;
    return () => {
      disposedRef.current = true;
      lifetimeRef.current += 1;
      watchedRunIdsRef.current.clear();
      lastEventSequenceRef.current.clear();
      for (const stream of streams.values()) stream.close();
      streams.clear();
      for (const timer of activeWebPollTimersRef.current.values()) window.clearTimeout(timer);
      activeWebPollTimersRef.current.clear();
    };
  }, []);

  function watchRun(conversationId: string, runId: string) {
    if (disposedRef.current || watchedRunIdsRef.current.has(runId)) return;
    const lifetime = lifetimeRef.current;
    const isCurrent = () => !disposedRef.current && lifetimeRef.current === lifetime;
    watchedRunIdsRef.current.add(runId);
    dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: true, runId });
    let finished = false;
    let terminalEventReceived = false;
    let rewatched = false;
    const finishRun = async () => {
      if (finished || !isCurrent()) return;
      finished = true;
      const pollTimer = activeWebPollTimersRef.current.get(runId);
      if (pollTimer !== undefined) window.clearTimeout(pollTimer);
      activeWebPollTimersRef.current.delete(runId);
      settleLiveAssistant(conversationId, runId);
      stream.close();
      activeStreamsRef.current.delete(runId);
      watchedRunIdsRef.current.delete(runId);
      lastEventSequenceRef.current.delete(runId);
      // A Run is the last chance to notice files we could not attribute to one tool call.
      dispatch({ type: "INCREMENT_WORKSPACE_REVISION" });
      try {
        const refreshed = await api.conversation(conversationId);
        if (!isCurrent()) return;
        if (selectedConversationIdRef.current === conversationId) dispatch({ type: "SET_CONVERSATION", value: refreshed });
        await refreshConversationList(refreshed.conversation.project_id);
        if (!isCurrent()) return;
        const nextRun = activeRun(refreshed.runs);
        if (nextRun && nextRun.id !== runId) {
          rewatched = true;
          watchRun(conversationId, nextRun.id);
          return;
        }
      } catch (error) {
        if (!isCurrent()) return;
        dispatch({ type: "SET", key: "notice", value: t("chat.runRefreshFailed", { message: (error as Error).message }) });
      } finally {
        if (isCurrent() && !rewatched) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: false, runId });
      }
    };
    if (IS_WEB_MODE) {
      const pollPersistedReply = async () => {
        if (finished || !isCurrent()) return;
        try {
          const refreshed = await api.conversation(conversationId);
          if (!isCurrent()) return;
          if (!finished && selectedConversationIdRef.current === conversationId) {
            dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => syncPersistedAssistantRun(current, refreshed, runId) });
          }
        } catch {
          // SSE remains the primary transport; a later poll can recover transient API failures.
        } finally {
          if (!finished && isCurrent()) activeWebPollTimersRef.current.set(runId, window.setTimeout(() => void pollPersistedReply(), 750));
        }
      };
      activeWebPollTimersRef.current.set(runId, window.setTimeout(() => void pollPersistedReply(), 750));
    }
    const stream = api.events(runId, (event) => {
      if (!isCurrent()) return;
      const sequence = event.sequence;
      if (sequence !== null) {
        const last = lastEventSequenceRef.current.get(runId) ?? 0;
        if (sequence <= last) return;
        lastEventSequenceRef.current.set(runId, sequence);
      }
      if (event.kind === "completed" || event.kind === "cancelled" || event.kind === "error") terminalEventReceived = true;
      if (!finished && !terminalEventReceived && (
        (event.kind === "run.status" && event.payload.run_id === runId && event.payload.status === "running")
        || ((event.kind === "assistant_delta" || event.kind === "assistant_reasoning") && typeof event.payload.text === "string" && event.payload.text.length > 0)
      )) {
        dispatch({ type: "ADVANCE_RUN_PROGRESS", conversationId, runId });
      }
      if (event.kind === "assistant_delta") {
        const text = event.payload.text;
        if (typeof text === "string") applyAssistantDelta(conversationId, runId, text);
        return;
      }
      if (LIVE_SIDE_EFFECT_RUN_EVENT_KINDS.has(event.kind)) markRunSideEffect(conversationId, runId);
      if (event.kind === "approval_required" || event.kind === "approval_resolved") {
        if (event.kind === "approval_required") settleLiveAssistant(conversationId, runId, "waiting_approval");
        applyApprovalEvent(conversationId, runId, event.kind, event.payload);
        return;
      }
      if (event.kind === "tool.completed") {
        if (toolMayChangeWorkspace(event)) dispatch({ type: "INCREMENT_WORKSPACE_REVISION" });
        return;
      }
      if (event.kind === "tool.started" || event.kind === "tool.failed") return;
      if (event.kind === "error") dispatch({ type: "SET", key: "notice", value: typeof event.payload.message === "string" ? event.payload.message : t("chat.runFailed") });
      if (event.kind === "end") void finishRun();
    });
    activeStreamsRef.current.set(runId, stream);
  }

  function ensureRunWatched(conversationId: string, runs: Run[]) {
    const run = activeRun(runs);
    if (run && !watchedRunIdsRef.current.has(run.id) && !activeStreamsRef.current.has(run.id)) {
      watchRun(conversationId, run.id);
    }
  }

  async function send(content: string, capabilityRefs: string[] = [], attachments: MessageAttachment[] = [], agentMode?: AgentMode, explicitAgent?: string) {
    const lifetime = lifetimeRef.current;
    const isCurrent = () => !disposedRef.current && lifetimeRef.current === lifetime;
    if (!isCurrent() || !state.conversation || (!content.trim() && attachments.length === 0) || state.isLoadingConversation || isArchivedConversation) return;
    const conversationId = state.conversation.conversation.id;
    const messageContent = content.trim();
    shouldFollowTranscriptRef.current = true;
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content: messageContent, state: "complete", created_at: new Date().toISOString(), attachments };
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, messages: [...current.messages, optimistic] } : current });
    try {
      const result = await api.send(conversationId, messageContent, capabilityRefs, attachments.map((attachment) => attachment.id), agentMode, explicitAgent);
      if (!isCurrent()) return;
      const runResult = result.run;
      if (!result.message?.id || !runResult?.id) throw new Error(t("chat.invalidRuntimeResponse"));
      if (pendingConversationResultsRef) {
        const pending = pendingConversationResultsRef.current.get(conversationId) || [];
        if (!pending.some((item) => item.message.id === result.message.id || item.run.id === runResult.id)) {
          pendingConversationResultsRef.current.set(conversationId, [...pending, { message: result.message, run: runResult }]);
        }
      }
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? {
        ...current,
        messages: current.messages.map((message) => message.id === optimistic.id ? result.message : message),
        runs: current.runs.some((run) => run.id === runResult.id) ? current.runs : [runResult, ...current.runs],
      } : current });
      dispatch({ type: "SET_CONVERSATIONS", value: (items) => items.map((item) => item.id === conversationId ? { ...item, active_run_status: runResult.status } : item) });
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, conversation: { ...current.conversation, active_run_status: runResult.status } } : current });
      if (!result.queued) watchRun(conversationId, runResult.id);
    } catch (error) {
      if (!isCurrent()) return;
      dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? {
        ...current,
        messages: current.messages.filter((message) => message.id !== optimistic.id),
      } : current });
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
      throw error;
    }
  }

  async function cancel() {
    const lifetime = lifetimeRef.current;
    const isCurrent = () => !disposedRef.current && lifetimeRef.current === lifetime;
    if (!isCurrent() || !state.conversation || !selectedConversationActiveRunId || isCancellingSelectedRun) return;
    const conversationId = state.conversation.conversation.id;
    const runId = selectedConversationActiveRunId;
    dispatch({ type: "SET", key: "cancellingRunIds", value: new Set(state.cancellingRunIds).add(runId) });
    let timer = 0;
    const timedOut = new Promise<never>((_, reject) => {
      timer = window.setTimeout(() => reject(Object.assign(new Error(t("chat.stopTimedOut")), { name: "AbortError" })), CANCEL_REQUEST_TIMEOUT_MS);
    });
    let cancelError: Error | null = null;
    try {
      await Promise.race([api.cancel(runId), timedOut]);
    } catch (error) {
      cancelError = error as Error;
    } finally {
      window.clearTimeout(timer);
    }
    if (!isCurrent()) return;
    try {
      const refreshed = await api.conversation(conversationId);
      if (!isCurrent()) return;
      if (selectedConversationIdRef.current === conversationId) dispatch({ type: "SET_CONVERSATION", value: refreshed });
      const nextRun = activeRun(refreshed.runs);
      if (!nextRun || nextRun.id !== runId) {
        dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: false, runId });
        cancelError = null;
      } else {
        settleLiveAssistant(conversationId, runId);
      }
    } catch {
      if (isCurrent()) settleLiveAssistant(conversationId, runId);
    } finally {
      if (!isCurrent()) return;
      dispatch({ type: "SET", key: "cancellingRunIds", value: (() => { const next = new Set(state.cancellingRunIds); next.delete(runId); return next; })() });
      if (cancelError && selectedConversationIdRef.current === conversationId) {
        dispatch({ type: "SET", key: "notice", value: cancelError.name === "AbortError" ? t("chat.stopTimedOut") : cancelError.message });
      }
    }
  }

  return { applyApprovalUpdate, cancel, send, ensureRunWatched };
}
