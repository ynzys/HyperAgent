import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { api, type ApprovalDecision, type Conversation, type Detail } from "./api";
import { appReducer, createInitialState } from "./app-state";
import { activeRun, mergePendingConversationResults, useRunLifecycle, type PendingConversationResult } from "./useRunLifecycle";

/** Conversation selection adapter; message/run transitions are shared with Web. */
export function useConversationChat(sessionKey: string | null, projectId: string) {
  const [state, dispatch] = useReducer(appReducer, undefined, createInitialState);
  const [sendingIds, setSendingIds] = useState<Set<string>>(new Set());
  const [decidingApprovalId, setDecidingApprovalId] = useState<string | null>(null);
  const decidingRef = useRef<string | null>(null);
  const pendingSends = useRef(new Set<string>());
  const selectedConversationIdRef = useRef<string | null>(null);
  const watchedRunIdsRef = useRef(new Set<string>());
  const shouldFollowTranscriptRef = useRef(true);
  const pendingConversationResultsRef = useRef(new Map<string, PendingConversationResult[]>());
  const selectionVersion = useRef(0);
  const lifetime = useRef(0);
  const listVersion = useRef(0);
  const projectRef = useRef(projectId);
  projectRef.current = projectId;
  const setError = useCallback((value: string) => dispatch({ type: "SET", key: "notice", value }), []);
  const setConversations = useCallback((value: Conversation[] | ((current: Conversation[]) => Conversation[])) => dispatch({ type: "SET_CONVERSATIONS", value }), []);
  const refreshConversationList = useCallback(async (id: string) => {
    const version = ++listVersion.current;
    const generation = lifetime.current;
    if (!id) { setConversations([]); return; }
    const items = await api.conversations(id, "active");
    if (generation === lifetime.current && version === listVersion.current && projectRef.current === id) setConversations(items);
  }, [setConversations]);
  const selectedId = state.selectedConversationId;
  const runId = selectedId ? state.activeRunIdsByConversation[selectedId] || null : null;
  const lifecycle = useRunLifecycle({
    state, dispatch, selectedConversationIdRef, watchedRunIdsRef, shouldFollowTranscriptRef,
    pendingConversationResultsRef, refreshConversationList, sessionKey,
    isArchivedConversation: state.conversation?.conversation.lifecycle_state === "archived",
    selectedConversationActiveRunId: runId,
    isCancellingSelectedRun: Boolean(runId && state.cancellingRunIds.has(runId)),
  });

  function leaveConversation() {
    selectionVersion.current++;
    selectedConversationIdRef.current = null;
    dispatch({ type: "SET", key: "selectedConversationId", value: null });
    dispatch({ type: "SET", key: "isLoadingConversation", value: false });
    dispatch({ type: "SET_CONVERSATION", value: null });
  }

  function reset() {
    lifetime.current++;
    listVersion.current++;
    lifecycle.resetRunWatching();
    pendingSends.current.clear();
    setSendingIds(new Set());
    decidingRef.current = null;
    setDecidingApprovalId(null);
    leaveConversation();
    setConversations([]);
    setError("");
    dispatch({ type: "SET", key: "runningConversationIds", value: new Set<string>() });
    dispatch({ type: "SET", key: "activeRunIdsByConversation", value: {} });
    dispatch({ type: "SET", key: "cancellingRunIds", value: new Set<string>() });
  }

  useEffect(() => {
    reset();
    return () => { lifetime.current++; selectionVersion.current++; };
  }, [sessionKey]);

  async function selectConversation(conversation: Conversation) {
    const version = ++selectionVersion.current;
    const generation = lifetime.current;
    selectedConversationIdRef.current = conversation.id;
    dispatch({ type: "SET", key: "selectedConversationId", value: conversation.id });
    dispatch({ type: "SET", key: "isLoadingConversation", value: true });
    dispatch({ type: "SET_CONVERSATION", value: null });
    setError("");
    try {
      const loaded = await api.conversation(conversation.id);
      if (version !== selectionVersion.current || generation !== lifetime.current) return null;
      // A send may have resolved while this detail request was in flight.
      const detail = mergePendingConversationResults(loaded, pendingConversationResultsRef.current.get(conversation.id) || []);
      pendingConversationResultsRef.current.delete(conversation.id);
      dispatch({ type: "SET_CONVERSATION", value: detail });
      const run = activeRun(detail.runs);
      dispatch({ type: "MARK_CONVERSATION_RUN", conversationId: conversation.id, active: Boolean(run), runId: run?.id });
      lifecycle.ensureRunWatched(conversation.id, detail.runs);
      return detail;
    } catch (error) {
      if (version === selectionVersion.current && generation === lifetime.current) throw error;
      return null;
    } finally {
      if (version === selectionVersion.current && generation === lifetime.current) dispatch({ type: "SET", key: "isLoadingConversation", value: false });
    }
  }

  async function send(...args: Parameters<typeof lifecycle.send>) {
    const id = selectedConversationIdRef.current;
    if (!id || pendingSends.current.has(id) || state.isLoadingConversation) return false;
    const generation = lifetime.current;
    pendingSends.current.add(id);
    setSendingIds(new Set(pendingSends.current));
    try { await lifecycle.send(...args); return generation === lifetime.current; }
    finally {
      if (generation === lifetime.current) {
        pendingSends.current.delete(id);
        setSendingIds(new Set(pendingSends.current));
      }
    }
  }

  function updateDetail(id: string, update: (current: Detail) => Detail) {
    dispatch({ type: "SET_CONVERSATION", value: null, transform: (current) => current.conversation.id === id ? update(current) : current });
  }

  async function decideApproval(approvalId: string, decision: ApprovalDecision, fullAccessForRun = false) {
    const id = selectedConversationIdRef.current;
    const approval = state.conversation?.approvals.find((item) => item.id === approvalId && item.status === "pending");
    if (!id || !approval || decidingRef.current) return;
    const generation = lifetime.current;
    decidingRef.current = approvalId;
    setDecidingApprovalId(approvalId);
    try {
      const result = fullAccessForRun
        ? await api.decideApproval(approvalId, decision, true)
        : await api.decideApproval(approvalId, decision);
      if (generation !== lifetime.current) return;
      lifecycle.applyApprovalUpdate(id, result.approval);
      updateDetail(id, (current) => ({
        ...current,
        runs: current.runs.some((run) => run.id === result.run.id)
          ? current.runs.map((run) => run.id === result.run.id ? result.run : run)
          : [result.run, ...current.runs],
        conversation: { ...current.conversation, active_run_status: activeRun([result.run])?.status || null },
      }));
      lifecycle.ensureRunWatched(id, [result.run]);
      await refreshConversationList(projectRef.current);
    } catch (error) {
      if (generation === lifetime.current && selectedConversationIdRef.current === id) setError((error as Error).message);
    } finally {
      if (generation === lifetime.current) {
        decidingRef.current = null;
        setDecidingApprovalId(null);
      }
    }
  }

  return {
    detail: state.conversation, conversations: state.conversations, error: state.notice || "", setError,
    setConversations, updateDetail, refreshConversationList, selectConversation, leaveConversation, reset, send,
    decideApproval, decidingApprovalId,
    sending: Boolean(selectedId && sendingIds.has(selectedId)),
    cancel: lifecycle.cancel, loading: state.isLoadingConversation,
    connectionStatus: lifecycle.connectionStatus,
    isSelectedConversation: (id: string) => selectedConversationIdRef.current === id,
    running: Boolean(selectedId && (sendingIds.has(selectedId) || state.runningConversationIds.has(selectedId))),
  };
}
