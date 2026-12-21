import { useEffect, useRef, type Dispatch, type MutableRefObject } from "react";
import { api, CANCEL_REQUEST_TIMEOUT_MS, type AgentMode, type Approval, type Detail, type Message, type MessageAttachment, type Run, type RunEventStream } from "./api";
import type { AppAction, AppState } from "./app-state";
import { useI18n } from "./i18n";
import { toolMayChangeWorkspace } from "./workspace-mutation";
import { IS_WEB_MODE } from "./product";
import { useChatConnectionStatus } from "./useChatConnectionStatus";
import type { RunEvent } from "./run-events";

const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const EXECUTING_RUN_STATUSES = new Set(["resolving", "running", "waiting_approval", "resuming"]);
const LIVE_SIDE_EFFECT_RUN_EVENT_KINDS = new Set(["tool.started", "tool.completed", "tool.failed", "approval_required", "approval_resolved"]);

async function readConversationForRecovery(conversationId: string): Promise<Detail> {
  const controller = new AbortController();
  // A phone can remain "online" over cellular while its LAN API is unreachable.
  const timer = window.setTimeout(() => controller.abort(), 5_000);
  try {
    return await api.conversation(conversationId, controller.signal);
  } catch (error) {
    if (controller.signal.aborted) throw new TypeError("Conversation synchronization timed out");
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

export function activeRun(runs: Run[]) {
  return runs.find((run) => EXECUTING_RUN_STATUSES.has(run.status)) || runs.find((run) => ACTIVE_RUN_STATUSES.has(run.status)) || null;
}

export function activeRunId(runs: Run[]) {
  return activeRun(runs)?.id || null;
}

export function runAnchorMessageId(run: Run, _messages: Message[]) {
  // Inbox messages render inside the Run timeline and should not move its transcript anchor.
  const runMessages = _messages.filter((message) => (
    message.role === "user"
    && message.run_id === run.id
    && !["pending", "claimed", "applied"].includes(message.queue_state || "")
  ));
  return runMessages.at(-1)?.id || run.trigger_message_id;
}

export type PendingConversationResult = {
  message: Message;
  run: Run;
};

export function mergePendingConversationResults(detail: Detail, results: PendingConversationResult[]): Detail {
  if (results.length === 0) return detail;
  const messageIds = new Set(detail.messages.map((message) => message.id));
  const runIds = new Set(detail.runs.map((run) => run.id));
  const missingMessages = results
    .filter((item) => !messageIds.has(item.message.id))
    .sort((left, right) => left.run.sequence - right.run.sequence)
    .map((item) => item.message);
  const missingRuns = results
    .filter((item) => !runIds.has(item.run.id))
    .map((item) => item.run);
  if (missingMessages.length === 0 && missingRuns.length === 0) return detail;
  return {
    ...detail,
    messages: [...detail.messages, ...missingMessages],
    runs: [...detail.runs, ...missingRuns].sort((left, right) => right.sequence - left.sequence),
  };
}

export function mergeRefreshedConversationMessages(current: Detail, refreshed: Detail): Detail {
  if (current.conversation.id !== refreshed.conversation.id) return current;
  const refreshedById = new Map(refreshed.messages.map((message) => [message.id, message]));
  const messageIds = new Set(current.messages.map((message) => message.id));
  const messages = [
    ...current.messages.map((message) => refreshedById.get(message.id) || message),
    ...refreshed.messages.filter((message) => !messageIds.has(message.id)),
  ];
  return { ...current, messages };
}

export function syncPersistedAssistantRun(current: Detail, refreshed: Detail, runId: string) {
  if (current.conversation.id !== refreshed.conversation.id) return current;
  const refreshedById = new Map(refreshed.messages.map((message) => [message.id, message]));
  let changed = false;
  const messages = current.messages.map((message) => {
    const persisted = refreshedById.get(message.id);
    const persistedTargetsRun = persisted?.role === "user"
      && persisted.queue_state !== "failed"
      && (persisted.interjection_run_id === runId
        || (persisted.queue_state === "applied" && persisted.run_id === runId));
    if (!persisted || message.role !== "user" || (!persistedTargetsRun && message.run_id !== runId)) return message;
    if (message.queue_state === persisted.queue_state
      && message.interjection_run_id === persisted.interjection_run_id
      && message.run_id === persisted.run_id) return message;
    changed = true;
    return { ...message, ...persisted };
  });
  const currentMessageIds = new Set(messages.map((message) => message.id));
  for (const message of refreshed.messages) {
    if (message.role !== "user" || currentMessageIds.has(message.id) || message.queue_state !== "applied") continue;
    if (message.run_id === runId || message.interjection_run_id === runId) {
      messages.push(message);
      currentMessageIds.add(message.id);
      changed = true;
    }
  }
  const persisted = refreshed.messages.filter((message) => message.role === "assistant" && message.run_id === runId);
  if (persisted.length === 0 && !changed) return current;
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
      messages.splice(anchorIndex + 1, 0, answer);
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
  sendMessage?: typeof api.send;
  sessionKey?: string | null;
  onRunFinished?: (conversationId: string, runId: string, status: string) => void;
  onToolCompleted?: (conversationId: string, event: Extract<RunEvent, { kind: "tool.completed" }>) => void;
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
  sendMessage = api.send,
  sessionKey,
  onRunFinished,
  onToolCompleted,
}: RunLifecycleOptions) {
  const { t } = useI18n();
  const connection = useChatConnectionStatus(state.selectedConversationId, Boolean(
    state.selectedConversationId && state.runningConversationIds.has(state.selectedConversationId)
  ));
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
        const existing = messages[assistantIndex];
        messages[assistantIndex] = { ...existing, content: existing.content.length > text.length ? existing.content : text };
      } else {
        const run = current.runs.find((item) => item.id === runId);
        const anchorIndex = run ? messages.findIndex((message) => message.id === runAnchorMessageId(run, messages)) : messages.length - 1;
        messages.splice(anchorIndex + 1, 0, { id: `stream-${runId}`, run_id: runId, role: "assistant", content: text, state: "streaming", created_at: new Date().toISOString() });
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
      const conversation = runStatus
        ? { ...current.conversation, active_run_status: ACTIVE_RUN_STATUSES.has(runStatus) ? runStatus : null }
        : current.conversation;
      return { ...current, messages, runs, conversation };
    }});
    if (runStatus) {
      dispatch({
        type: "SET_CONVERSATION_RUN_STATUS",
        conversationId,
        status: ACTIVE_RUN_STATUSES.has(runStatus) ? runStatus : null,
      });
    }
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

  function resetRunWatching() {
    lifetimeRef.current += 1;
    watchedRunIdsRef.current.clear();
    lastEventSequenceRef.current.clear();
    approvalEventVersionsRef.current.clear();
    pendingConversationResultsRef?.current.clear();
    for (const stream of activeStreamsRef.current.values()) stream.close();
    activeStreamsRef.current.clear();
    for (const timer of activeWebPollTimersRef.current.values()) window.clearTimeout(timer);
    activeWebPollTimersRef.current.clear();
  }

  // Close any still-open SSE stream when the component unmounts. Streams normally
  // self-close on the "end" event, but a Run that outlives the window would leak
  // its connection otherwise. This is also the pattern later SSE consumers copy.
  useEffect(() => {
    disposedRef.current = false;
    lifetimeRef.current += 1;
    return () => {
      disposedRef.current = true;
      resetRunWatching();
    };
  }, [sessionKey]);

  function watchRun(conversationId: string, runId: string) {
    if (disposedRef.current || watchedRunIdsRef.current.has(runId)) return;
    const lifetime = lifetimeRef.current;
    const isCurrent = () => !disposedRef.current && lifetimeRef.current === lifetime;
    watchedRunIdsRef.current.add(runId);
    dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: true, runId });
    let finished = false;
    let terminalEventReceived = false;
    let terminalRunStatus: string | undefined;
    let runFinishedReported = false;
    let rewatched = false;
    let assistantText = "";
    const finishRun = async (snapshot?: Detail) => {
      if (finished || !isCurrent()) return;
      const connectionVersion = connection.version();
      finished = true;
      if (terminalEventReceived) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: false, runId });
      if (terminalRunStatus) {
        onRunFinished?.(conversationId, runId, terminalRunStatus);
        runFinishedReported = true;
      }
      const pollTimer = activeWebPollTimersRef.current.get(runId);
      if (pollTimer !== undefined) window.clearTimeout(pollTimer);
      activeWebPollTimersRef.current.delete(runId);
      settleLiveAssistant(conversationId, runId, terminalRunStatus);
      stream.close();
      activeStreamsRef.current.delete(runId);
      watchedRunIdsRef.current.delete(runId);
      lastEventSequenceRef.current.delete(runId);
      // A Run is the last chance to notice files we could not attribute to one tool call.
      dispatch({ type: "INCREMENT_WORKSPACE_REVISION" });
      try {
        const refreshed = (IS_WEB_MODE && terminalEventReceived ? undefined : snapshot)
          || await readConversationForRecovery(conversationId).catch((error: unknown) => {
          // The terminal event has already released the composer. Retry a transient read failure once.
          if (terminalEventReceived && isCurrent() && navigator.onLine !== false && error instanceof TypeError) {
            return readConversationForRecovery(conversationId);
          }
          throw error;
        });
        if (!isCurrent()) return;
        const finishedStatus = terminalRunStatus || refreshed.runs.find((run) => run.id === runId)?.status;
        if (finishedStatus && !runFinishedReported) onRunFinished?.(conversationId, runId, finishedStatus);
        if (selectedConversationIdRef.current === conversationId) {
          dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
            if (current.conversation.id !== conversationId) return current;
            // Keep the live reply visible if the final database write lags the terminal event.
            const merged = syncPersistedAssistantRun(current, refreshed, runId);
            const runs = [
              ...current.runs.map((run) => run.id === runId ? refreshed.runs.find((item) => item.id === runId) || run : run),
              ...refreshed.runs.filter((run) => !current.runs.some((item) => item.id === run.id)),
            ].map((run) => run.id === runId && terminalRunStatus ? { ...run, status: terminalRunStatus } : run);
            return {
              ...merged, runs,
              conversation: { ...current.conversation, active_run_status: activeRun(runs)?.status || null },
              messages: merged.messages.map((message) => terminalRunStatus && message.run_id === runId && message.role === "assistant" ? { ...message, state: "complete" } : message),
            };
          } });
        }
        await refreshConversationList(refreshed.conversation.project_id);
        if (!isCurrent()) return;
        const nextRun = activeRun(refreshed.runs);
        if (nextRun && (nextRun.id !== runId || !terminalEventReceived)) {
          rewatched = true;
          if (nextRun.id === runId) {
            // A transport end is not a completed Run. Retry after a stall without locking input forever.
            activeWebPollTimersRef.current.set(runId, window.setTimeout(() => {
              activeWebPollTimersRef.current.delete(runId);
              if (isCurrent()) watchRun(conversationId, runId);
            }, 750));
          } else watchRun(conversationId, nextRun.id);
          return;
        }
      } catch (error) {
        if (!isCurrent()) return;
        if (!terminalEventReceived && (navigator.onLine === false || error instanceof TypeError)) {
          if (selectedConversationIdRef.current === conversationId) connection.failed(connectionVersion, error);
          rewatched = true;
          activeWebPollTimersRef.current.set(runId, window.setTimeout(() => {
            activeWebPollTimersRef.current.delete(runId);
            if (isCurrent()) watchRun(conversationId, runId);
          }, 750));
          return;
        }
        if (selectedConversationIdRef.current === conversationId) dispatch({ type: "SET", key: "notice", value: t("chat.runRefreshFailed", { message: (error as Error).message }) });
      } finally {
        if (isCurrent() && !rewatched) dispatch({ type: "MARK_CONVERSATION_RUN", conversationId, active: false, runId });
      }
    };
    if (IS_WEB_MODE) {
      const pollPersistedReply = async () => {
        if (finished || !isCurrent()) return;
        const connectionVersion = connection.version();
        const eventSequence = lastEventSequenceRef.current.get(runId);
        const approvalVersion = approvalEventVersionsRef.current.get(conversationId);
        try {
          const refreshed = await readConversationForRecovery(conversationId);
          if (finished || !isCurrent()) return;
          // An SSE event or local approval decision may be newer than this HTTP read.
          if (lastEventSequenceRef.current.get(runId) !== eventSequence
            || approvalEventVersionsRef.current.get(conversationId) !== approvalVersion) {
            if (selectedConversationIdRef.current === conversationId) connection.synchronized(connectionVersion);
            return;
          }
          const persistedRun = refreshed.runs.find((run) => run.id === runId);
          if (selectedConversationIdRef.current === conversationId) {
            dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
              const merged = syncPersistedAssistantRun(current, refreshed, runId);
              if (current.conversation.id !== conversationId) return current;
              let approvals = merged.approvals;
              for (const approval of refreshed.approvals.filter((item) => item.run_id === runId)) {
                const existing = approvals.find((item) => item.id === approval.id);
                // A stale pending record must never reopen a completed approval.
                if (existing && existing.status !== "pending" && approval.status === "pending") continue;
                approvals = upsertApproval(approvals, approval);
              }
              const runs = merged.runs.map((run) => {
                if (run.id !== runId || !persistedRun || !ACTIVE_RUN_STATUSES.has(run.status)) return run;
                const status = persistedRun.status === "waiting_approval" && !approvals.some((item) => item.run_id === runId && item.status === "pending")
                  ? run.status : persistedRun.status;
                return { ...run, ...persistedRun, status, side_effect_event_count: Math.max(run.side_effect_event_count || 0, persistedRun.side_effect_event_count || 0) };
              });
              return { ...merged, approvals, runs, conversation: { ...merged.conversation, active_run_status: activeRun(runs)?.status || null } };
            } });
            connection.synchronized(connectionVersion);
          }
          if (!finished && persistedRun && ["succeeded", "failed", "cancelled", "interrupted"].includes(persistedRun.status)) {
            terminalEventReceived = true;
            terminalRunStatus = persistedRun.status;
            await finishRun(refreshed);
            return;
          }
        } catch (reason) {
          if (isCurrent() && selectedConversationIdRef.current === conversationId) connection.failed(connectionVersion, reason);
          // SSE remains the primary transport; a later poll can recover transient API failures.
        } finally {
          if (!finished && isCurrent()) activeWebPollTimersRef.current.set(runId, window.setTimeout(() => void pollPersistedReply(), 750));
        }
      };
      activeWebPollTimersRef.current.set(runId, window.setTimeout(() => void pollPersistedReply(), 750));
    }
    let approvalPollStopped = false;
    const pollApprovalState = async () => {
      if (finished || !isCurrent() || approvalPollStopped) return;
      const approvalVersion = approvalEventVersionsRef.current.get(conversationId) || 0;
      try {
        const refreshed = await readConversationForRecovery(conversationId);
        if (
          finished
          || !isCurrent()
          || approvalPollStopped
          || approvalEventVersionsRef.current.get(conversationId) !== approvalVersion
        ) return;
        if (selectedConversationIdRef.current === conversationId) {
          dispatch({ type: "SET_CONVERSATION", value: refreshed });
          dispatch({ type: "SET_CONVERSATION_RUN_STATUS", conversationId, status: refreshed.conversation.active_run_status || activeRun(refreshed.runs)?.status || null });
        }
        if (!refreshed.approvals.some((approval) => approval.run_id === runId && approval.status === "pending")) {
          approvalPollStopped = true;
          return;
        }
      } catch {
        // SSE remains primary; retry the persisted check after transient failures.
      }
      if (!finished && isCurrent() && !approvalPollStopped) {
        activeWebPollTimersRef.current.set(runId, window.setTimeout(() => {
          activeWebPollTimersRef.current.delete(runId);
          void pollApprovalState();
        }, 1000));
      }
    };
    const stream = api.events(runId, (event) => {
      if (!isCurrent() || finished) return;
      const sequence = event.sequence;
      if (sequence !== null) {
        const last = lastEventSequenceRef.current.get(runId) ?? 0;
        if (sequence <= last) return;
        lastEventSequenceRef.current.set(runId, sequence);
      }
      if (event.kind === "completed" || event.kind === "cancelled" || event.kind === "error") {
        terminalEventReceived = true;
        terminalRunStatus = event.kind === "completed" ? "succeeded" : event.kind === "cancelled" ? "cancelled" : "failed";
      }
      if (!finished && !terminalEventReceived && (
        (event.kind === "run.status" && event.payload.run_id === runId && event.payload.status === "running")
        || ((event.kind === "assistant_delta" || event.kind === "assistant_reasoning") && typeof event.payload.text === "string" && event.payload.text.length > 0)
      )) {
        dispatch({ type: "ADVANCE_RUN_PROGRESS", conversationId, runId });
      }
      if (event.kind === "assistant_delta") {
        const text = event.payload.text;
        if (typeof text === "string") {
          assistantText += text;
          applyAssistantDelta(conversationId, runId, assistantText);
        }
        return;
      }
      if (event.kind === "user.interjection") {
        if (selectedConversationIdRef.current === conversationId && !event.payload.message_ids?.every((id) => (
          state.conversation?.conversation.id === conversationId && state.conversation.messages.some((message) => message.id === id)
        ))) {
          const eventVersion = lastEventSequenceRef.current.get(runId);
          void api.conversation(conversationId).then((refreshed) => {
            if (!isCurrent() || finished || selectedConversationIdRef.current !== conversationId
              || lastEventSequenceRef.current.get(runId) !== eventVersion) return;
            dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => {
              if (current.conversation.id !== conversationId) return current;
              return {
                ...mergeRefreshedConversationMessages(current, refreshed),
                runs: current.runs.map((run) => run.id === runId
                  ? refreshed.runs.find((item) => item.id === runId) || run
                  : run),
              };
            } });
          }).catch(() => {
            if (!isCurrent() || finished || selectedConversationIdRef.current !== conversationId) return;
            activeWebPollTimersRef.current.set(runId, window.setTimeout(() => {
              activeWebPollTimersRef.current.delete(runId);
              if (isCurrent() && !finished) void api.conversation(conversationId).then((refreshed) => {
                if (!isCurrent() || finished || selectedConversationIdRef.current !== conversationId) return;
                dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => mergeRefreshedConversationMessages(current, refreshed) });
              }).catch(() => undefined);
            }, 750));
          });
        }
        return;
      }
      if (LIVE_SIDE_EFFECT_RUN_EVENT_KINDS.has(event.kind)) markRunSideEffect(conversationId, runId);
      if (event.kind === "approval_required" || event.kind === "approval_resolved") {
        if (event.kind === "approval_required") settleLiveAssistant(conversationId, runId, "waiting_approval");
        applyApprovalEvent(conversationId, runId, event.kind, event.payload);
        if (!IS_WEB_MODE) {
          if (event.kind === "approval_required") void pollApprovalState();
          else {
            approvalPollStopped = true;
            const pollTimer = activeWebPollTimersRef.current.get(runId);
            if (pollTimer !== undefined) window.clearTimeout(pollTimer);
            activeWebPollTimersRef.current.delete(runId);
          }
        }
        return;
      }
      if (event.kind === "tool.completed") {
        if (toolMayChangeWorkspace(event)) dispatch({ type: "INCREMENT_WORKSPACE_REVISION" });
        onToolCompleted?.(conversationId, event);
        return;
      }
      if (event.kind === "tool.started" || event.kind === "tool.failed") return;
      if (event.kind === "error" && selectedConversationIdRef.current === conversationId) {
        const { code, message } = event.payload;
        let notice = typeof message === "string" ? message : t("chat.runFailed");
        if (code === "model_not_configured") notice = t("chat.modelNotConfigured", { message: notice });
        if (code === "runtime_error") notice = t("chat.runtimeRunError", { message: notice });
        if (code === "deepagents_unavailable" || code === "deepagents_skills_unavailable") {
          notice = t("chat.runtimeDependencyUnavailable", { message: notice });
        }
        dispatch({ type: "SET", key: "notice", value: notice });
      }
      if (terminalEventReceived || event.kind === "end") void finishRun();
    });
    activeStreamsRef.current.set(runId, stream);
  }

  function ensureRunWatched(conversationId: string, runs: Run[]) {
    const run = activeRun(runs);
    if (run && !watchedRunIdsRef.current.has(run.id) && !activeStreamsRef.current.has(run.id)) {
      watchRun(conversationId, run.id);
    }
  }

  async function send(content: string, capabilityRefs: string[] = [], attachments: MessageAttachment[] = [], agentMode?: AgentMode, explicitAgent?: string, reasoningLevel?: string, useModelDefault = false) {
    const lifetime = lifetimeRef.current;
    const isCurrent = () => !disposedRef.current && lifetimeRef.current === lifetime;
    if (!isCurrent() || !state.conversation || (!content.trim() && attachments.length === 0) || state.isLoadingConversation || isArchivedConversation) return;
    const conversationId = state.conversation.conversation.id;
    const messageContent = content.trim();
    shouldFollowTranscriptRef.current = true;
    const optimistic: Message = { id: `temp-${Date.now()}`, role: "user", content: messageContent, state: "complete", created_at: new Date().toISOString(), attachments };
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === conversationId ? { ...current, messages: [...current.messages, optimistic] } : current });
    try {
      const result = await sendMessage(conversationId, messageContent, capabilityRefs, attachments.map((attachment) => attachment.id), agentMode, explicitAgent, reasoningLevel, useModelDefault);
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
      if (selectedConversationIdRef.current === conversationId) dispatch({ type: "SET", key: "notice", value: (error as Error).message });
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

  return { applyApprovalUpdate, cancel, send, ensureRunWatched, resetRunWatching, connectionStatus: connection.status };
}
