import { Fragment, type ComponentProps, type FocusEvent, type FormEvent, type MouseEvent, type MutableRefObject, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowDown, MessageCircle, Paperclip, PanelLeftOpen, PanelRightClose, PanelRightOpen, Scan, SquareMinus } from "lucide-react";
import { ConversationAttachments, locateAttachmentMessage } from "./ConversationAttachments";
import type { Approval, ApprovalDecision, Detail, ImBinding, Message, MessageAttachment, Project, Run } from "./api";
import type { ChatDensity } from "./appearance-types";
import { ApprovalCard } from "./ApprovalCard";
import { Composer } from "./Composer";
import hyperagentAppIcon from "./assets/hyperagent-app-icon.svg";
import { IS_WEB_MODE } from "./product";
import { ImBindingsPanel } from "./ImBindingsPanel";
import { type MessageKey, useI18n } from "./i18n";
import { MessageView, visibleUserMessageContent, type RunUsageSummary } from "./MessageView";
import { RunTimeline } from "./RunTimeline";
import { api } from "./api";
import "./QueuedInputControls.css";
import { anchorCorrection, captureAnchor, captureVisibleAnchor, isPinnedToBottom, isUsableAnchor, type TranscriptAnchor } from "./transcript-anchor";
import { activeRun, runAnchorMessageId } from "./useRunLifecycle";
import type { OpenChatReference } from "./ChatLinkedText";

const RUN_TIMELINE_TERMINAL_VISIBLE_STATUSES = new Set(["failed", "cancelled", "interrupted"]);
const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);

function shouldShowRunTimeline(run: Run) {
  // Subscribe while a Run is active even before its first tool event arrives.
  // The timeline owns an independent event stream; waiting for the primary
  // lifecycle stream to mark a side effect made the first tool event invisible
  // whenever that stream connected late or missed its initial frame.
  if (ACTIVE_RUN_STATUSES.has(run.status)) return true;
  if (RUN_TIMELINE_TERMINAL_VISIBLE_STATUSES.has(run.status)) return true;
  if (run.error_code || run.error_message) return true;
  if ((run.reasoning_event_count ?? 0) > 0) return true;
  if (typeof run.side_effect_event_count !== "number") return true;
  return run.side_effect_event_count > 0;
}

function runActivityDetail(status: string | null | undefined, translate: (key: MessageKey) => string) {
  if (status === "queued") return translate("chat.queuedRuntime");
  if (status === "resolving") return translate("chat.startingRuntime");
  if (status === "running") return translate("chat.modelResponding");
  if (status === "waiting_approval") return translate("chat.waitingApproval");
  if (status === "resuming") return translate("chat.resumingApproval");
  return translate("chat.runInProgress");
}

function RunActivityIndicator({ status }: { status?: string | null }) {
  const { t } = useI18n();
  return <div className="run-activity-indicator" role="status" aria-live="polite">
    <span className="pulse" aria-hidden="true" />
    <strong>{t("chat.runActive")}</strong>
    <span>{runActivityDetail(status, t)}</span>
  </div>;
}

function QueuedInputControls({
  message,
  targetRun,
  onChanged,
}: {
  message: Message;
  targetRun?: Run;
  onChanged: () => Promise<void>;
}) {
  const { t } = useI18n();
  const [editing, setEditing] = useState(false);
  const [content, setContent] = useState(message.content);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const published = message.queue_state === "pending" || message.queue_state === "claimed" || message.queue_state === "applied";

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!content.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.updateQueuedInput(message.id, content);
      setEditing(false);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("chat.queueActionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.deleteQueuedInput(message.id);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("chat.queueActionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    if (!targetRun || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.interjectQueuedInput(targetRun.id, message.id);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("chat.queueActionFailed"));
    } finally {
      setBusy(false);
    }
  }

  if (published) return <div className="queued-input-status" role="status">{t("chat.queuePublished")}</div>;
  return <div className="queued-input-controls">
    {editing ? <form className="queued-input-edit-form" onSubmit={(event) => void save(event)}>
      <textarea aria-label={t("chat.editQueuedMessage")} value={content} onChange={(event) => setContent(event.target.value)} disabled={busy} autoFocus />
      <div className="queued-input-actions">
        <button type="submit" disabled={busy || !content.trim()}>{t("chat.saveQueuedMessage")}</button>
        <button type="button" onClick={() => { setEditing(false); setContent(message.content); }} disabled={busy}>{t("chat.cancelEditMessage")}</button>
      </div>
    </form> : <div className="queued-input-actions">
      <button type="button" onClick={() => setEditing(true)} disabled={busy}>{t("chat.editQueuedMessage")}</button>
      <button type="button" onClick={() => void remove()} disabled={busy}>{t("chat.deleteQueuedMessage")}</button>
      {targetRun && !message.attachments?.length && <button type="button" onClick={() => void publish()} disabled={busy}>{t("chat.insertIntoCurrentRun")}</button>}
    </div>}
    {error && <span className="queued-input-error" role="alert">{error}</span>}
  </div>;
}

type ConversationWorkbenchProps = {
  project: Project | null;
  detail: Detail | null;
  draftMode?: boolean;
  imBindings: ImBinding[];
  imConfigured: boolean;
  loading: boolean;
  hidden: boolean;
  sidebarCollapsed: boolean;
  previewOpen: boolean;
  previewMaximized: boolean;
  isRunning: boolean;
  activeRunId: string | null;
  decidingApprovalId: string | null;
  transcriptFollowRef: MutableRefObject<boolean>;
  chatDensity: ChatDensity;
  composerProps: ComponentProps<typeof Composer>;
  onOpenProject: () => void;
  onImBindingsChanged: (conversationId: string) => Promise<void>;
  onQueueChanged: (conversationId: string) => Promise<void>;
  onPreviewImage: (attachment: MessageAttachment) => void;
  onOpenReference: OpenChatReference;
  onDecideApproval: (approvalId: string, decision: ApprovalDecision, fullAccessForRun?: boolean) => void;
  onToggleSidebar: () => void;
  onTogglePreview: () => void;
  onTogglePreviewMaximized: () => void;
  onAttachmentsOpenChange?: (open: boolean) => void;
  attachmentChoices?: string[];
  onChooseAttachment?: (attachment: MessageAttachment) => void;
  onDismissAttachmentChoices?: () => void;
};

type RunNavigationItem = { messageId: string; sequence: number; prompt: string };

export function ConversationWorkbench({ project, detail, draftMode = false, imBindings, imConfigured, loading, hidden, sidebarCollapsed, previewOpen, previewMaximized, isRunning, activeRunId, decidingApprovalId, transcriptFollowRef: shouldFollowTranscriptRef, chatDensity, composerProps, onOpenProject, onImBindingsChanged, onQueueChanged, onPreviewImage, onOpenReference, onDecideApproval, onToggleSidebar, onTogglePreview, onTogglePreviewMaximized, onAttachmentsOpenChange, attachmentChoices, onChooseAttachment, onDismissAttachmentChoices }: ConversationWorkbenchProps) {
  const { t } = useI18n();
  const draftPrompt = project ? t("chat.projectDraftPrompt", { project: project.display_name }) : "";
  const draftProjectStart = project ? draftPrompt.indexOf(project.display_name) : -1;
  const transcriptRef = useRef<HTMLDivElement>(null);
  const transcriptContentRef = useRef<HTMLDivElement>(null);
  const runNavigationRailRef = useRef<HTMLElement>(null);
  const activeRunNavigationMarkerRef = useRef<HTMLButtonElement>(null);
  const runNavigationPreviewCloseTimerRef = useRef<number | null>(null);
  const clickedAnchorRef = useRef<TranscriptAnchor | null>(null);
  const readerAnchorRef = useRef<TranscriptAnchor | null>(null);
  const smoothScrollRef = useRef(false);
  const lastScrollTopRef = useRef(0);
  /** The browser quantizes scrollTop to whole device pixels, so a fractional
   *  correction applied alone is silently lost; carry it into the next one. */
  const correctionRemainderRef = useRef(0);
  const [atBottom, setAtBottom] = useState(true);
  const [imBindingsOpen, setImBindingsOpen] = useState(false);
  useEffect(() => {
    if (!imConfigured) setImBindingsOpen(false);
  }, [imConfigured]);
  const [attachmentsConversationId, setAttachmentsConversationId] = useState<string | null>(null);
  const attachmentsOpen = !hidden && !loading && Boolean(detail && (attachmentChoices || attachmentsConversationId === detail.conversation.id));
  useEffect(() => {
    onAttachmentsOpenChange?.(attachmentsOpen);
    return () => onAttachmentsOpenChange?.(false);
  }, [attachmentsOpen, onAttachmentsOpenChange]);
  const visiblePendingApprovalKeysRef = useRef(new Set<string>());
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null);
  const [interjectionMessageIds, setInterjectionMessageIds] = useState<Set<string>>(() => new Set());
  const [visibleTimelineReplyRunIds, setVisibleTimelineReplyRunIds] = useState<Set<string>>(() => new Set());
  const [runUsageById, setRunUsageById] = useState<Map<string, RunUsageSummary>>(() => new Map());
  const [activeRunNavigationMessageId, setActiveRunNavigationMessageId] = useState<string | null>(null);
  const [hoveredRunNavigation, setHoveredRunNavigation] = useState<{ item: RunNavigationItem; left: number; top: number } | null>(null);
  const recordInterjectionEvents = useCallback((messageIds: string[]) => {
    setInterjectionMessageIds((current) => {
      if (messageIds.every((id) => current.has(id))) return current;
      return new Set([...current, ...messageIds]);
    });
  }, []);
  const recordTimelineReply = useCallback((runId: string, visible: boolean) => {
    setVisibleTimelineReplyRunIds((current) => {
      if (current.has(runId) === visible) return current;
      const next = new Set(current);
      if (visible) next.add(runId);
      else next.delete(runId);
      return next;
    });
  }, []);
  const recordRunUsage = useCallback((runId: string, usage: RunUsageSummary | null) => {
    setRunUsageById((current) => {
      const previous = current.get(runId);
      if (usage && previous
        && previous.input_tokens === usage.input_tokens
        && previous.output_tokens === usage.output_tokens
        && previous.total_tokens === usage.total_tokens) return current;
      if (!usage && !previous) return current;
      const next = new Map(current);
      if (usage) next.set(runId, usage);
      else next.delete(runId);
      return next;
    });
  }, []);
  useLayoutEffect(() => {
    setInterjectionMessageIds(new Set());
    setVisibleTimelineReplyRunIds(new Set());
    setRunUsageById(new Map());
    setActiveRunNavigationMessageId(null);
    setHoveredRunNavigation(null);
  }, [detail?.conversation.id]);
  useEffect(() => () => {
    if (runNavigationPreviewCloseTimerRef.current !== null) window.clearTimeout(runNavigationPreviewCloseTimerRef.current);
  }, []);
  const approvableRunIds = useMemo(() => new Set(
    detail?.runs.filter((run) => run.status === "waiting_approval").map((run) => run.id) || [],
  ), [detail?.runs]);
  const visiblePendingApprovals = useMemo(() => detail?.approvals.filter(
    (approval) => approval.status === "pending" && approvableRunIds.has(approval.run_id),
  ) || [], [approvableRunIds, detail?.approvals]);
  const pendingApprovalKey = visiblePendingApprovals.map((approval) => approval.id).sort().join("\u0000");
  const selectedRunId = activeRunId || (detail ? activeRun(detail.runs)?.id : null);
  const currentRun = detail && selectedRunId ? detail.runs.find((run) => run.id === selectedRunId) : undefined;
  const latestRun = detail?.runs.reduce<Run | undefined>(
    (latest, run) => !latest || run.sequence > latest.sequence ? run : latest,
    undefined,
  );
  // A conversation can report an active Run before its Run summary refreshes.
  // Keep the known Run mounted in that window so its timeline can replay and
  // subscribe to tool events instead of falling back to the generic activity pill.
  const fallbackRun = isRunning ? currentRun || latestRun : undefined;
  const currentRunId = selectedRunId || fallbackRun?.id || null;
  const timelineRun = currentRun && (!isRunning || ACTIVE_RUN_STATUSES.has(currentRun.status))
    ? currentRun
    : detail && isRunning && fallbackRun
      ? { ...fallbackRun, status: detail.conversation.active_run_status || "running" }
      : detail && isRunning && currentRunId
        ? {
          id: currentRunId,
          trigger_message_id: [...detail.messages].reverse().find((message) => message.role === "user")?.id || "",
          status: detail.conversation.active_run_status || "running",
          sequence: Math.max(0, ...detail.runs.map((run) => run.sequence)) + 1,
          capability_summary: null,
          side_effect_event_count: 0,
        } satisfies Run
        : currentRun;
  const runTimelineGroups = useMemo(() => {
    const byMessage = new Map<string, Run[]>();
    const orphaned: Run[] = [];
    if (!detail) return { byMessage, orphaned };
    const messageIds = new Set(detail.messages.map((message) => message.id));
    for (const run of [...detail.runs].sort((a, b) => a.sequence - b.sequence)) {
      const hasAppliedInterjection = detail.messages.some((message) => (
        message.role === "user" && message.run_id === run.id && message.queue_state === "applied"
      ));
      if (!shouldShowRunTimeline(run) && !hasAppliedInterjection) continue;
      const anchorId = runAnchorMessageId(run, detail.messages);
      if (messageIds.has(anchorId)) byMessage.set(anchorId, [...(byMessage.get(anchorId) || []), run]);
      else orphaned.push(run);
    }
    return { byMessage, orphaned };
  }, [detail]);
  // A Run owns its own answer: the assistant text it produced reads directly
  // under the Run's process line instead of as an unrelated transcript row.
  const turnsByMessage = useMemo(() => {
    const map = new Map<string, { run: Run; answers: Message[] }[]>();
    const owned = new Set<string>();
    if (!detail) return { map, owned };
    const answersByRun = new Map<string, Message[]>();
    for (const message of detail.messages) {
      if (message.role !== "assistant" || !message.run_id) continue;
      answersByRun.set(message.run_id, [...(answersByRun.get(message.run_id) || []), message]);
    }
    for (const [anchorId, runs] of runTimelineGroups.byMessage) {
      const turns = runs.map((run) => {
        const answers = answersByRun.get(run.id) || [];
        for (const answer of answers) owned.add(answer.id);
        return { run, answers };
      });
      map.set(anchorId, turns);
    }
    return { map, owned };
  }, [detail, runTimelineGroups]);
  const queuedMessageIds = useMemo(() => {
    if (!detail) return new Set<string>();
    const inboxStates = ["pending", "claimed", "applied"];
    return new Set(detail.messages.filter((message) => {
      if (message.role !== "user") return false;
      const isInRunInbox = inboxStates.includes(message.queue_state || "")
        && detail.runs.some((run) => run.id === message.run_id);
      if (isInRunInbox) return false;
      return ["pending", "claimed", "applied", "failed"].includes(message.queue_state || "")
        || detail.runs.some((run) => run.status === "queued" && (message.run_id === run.id || message.id === run.trigger_message_id));
    }).map((message) => message.id));
  }, [detail?.messages, detail?.runs]);
  const queuedMessageCount = queuedMessageIds.size;
  const runNavigationSourceKey = JSON.stringify((detail?.messages || [])
    .filter((message) => message.role === "user")
    .map((message) => [message.id, message.run_id, message.queue_state, message.content.slice(0, 120)]));
  const runNavigationItems = useMemo<RunNavigationItem[]>(() => {
    if (!detail) return [];
    const runByAnchor = new Map<string, Run>();
    const runById = new Map(detail.runs.map((run) => [run.id, run]));
    for (const run of [...detail.runs].sort((left, right) => left.sequence - right.sequence)) {
      const messageId = runAnchorMessageId(run, detail.messages);
      if (messageId) runByAnchor.set(messageId, run);
    }
    return detail.messages.flatMap((message) => {
      if (message.role !== "user") return [];
      const isAppliedInterjection = message.queue_state === "applied" || interjectionMessageIds.has(message.id);
      const run = (isAppliedInterjection && message.run_id ? runById.get(message.run_id) : undefined)
        || runByAnchor.get(message.id);
      if (!run) return [];
      const prompt = visibleUserMessageContent(message.content).trim();
      return [{
        messageId: message.id,
        sequence: run.sequence,
        prompt: prompt.slice(0, 120) || t("chat.runNavigationFallback", { sequence: run.sequence }),
      }];
    });
  }, [runNavigationSourceKey, detail?.runs, interjectionMessageIds, t]);
  const archived = detail?.conversation.lifecycle_state === "archived";
  const showRunActivityIndicator = isRunning && visiblePendingApprovals.length === 0 && (!timelineRun || !shouldShowRunTimeline(timelineRun));
  const latestUserMessage = [...(detail?.messages || [])].reverse().find((message) => message.role === "user");
  const messageHistory = useMemo(() => [...(detail?.messages || [])]
    .reverse()
    .filter((message) => message.role === "user")
    .map((message) => visibleUserMessageContent(message.content))
    .filter(Boolean), [detail?.messages]);
  const editableMessageId = !isRunning && !archived && latestUserMessage && !queuedMessageIds.has(latestUserMessage.id) && visibleUserMessageContent(latestUserMessage.content)
    ? latestUserMessage.id
    : undefined;

  useLayoutEffect(() => {
    const pendingApprovalKeys = new Set(visiblePendingApprovals.map((approval) => approval.id));
    if ([...pendingApprovalKeys].some((id) => !visiblePendingApprovalKeysRef.current.has(id))) shouldFollowTranscriptRef.current = true;
    visiblePendingApprovalKeysRef.current = pendingApprovalKeys;
  }, [pendingApprovalKey]);

  // One handler set per message id, reused across renders: the message rows are memoized,
  // and fresh closures for every row would defeat that on every conversation update.
  const messageEditHandlersRef = useRef(new Map<string, {
    onStartEdit: () => void;
    onCancelEdit: () => void;
    onSubmitEdit: (content: string) => Promise<void>;
  }>());
  const sendEditedMessageRef = useRef(composerProps.onSend);
  sendEditedMessageRef.current = composerProps.onSend;
  function editHandlersFor(messageId: string) {
    const cache = messageEditHandlersRef.current;
    const cached = cache.get(messageId);
    if (cached) return cached;
    const handlers = {
      onStartEdit: () => setEditingMessageId(messageId),
      onCancelEdit: () => setEditingMessageId(null),
      onSubmitEdit: async (content: string) => {
        await sendEditedMessageRef.current(content);
        setEditingMessageId(null);
      },
    };
    cache.set(messageId, handlers);
    return handlers;
  }

  useLayoutEffect(() => {
    messageEditHandlersRef.current.clear();
  }, [detail?.conversation.id]);

  useLayoutEffect(() => {
    setEditingMessageId(null);
  }, [detail?.conversation.id]);

  useLayoutEffect(() => {
    setImBindingsOpen(false);
  }, [detail?.conversation.id]);

  useLayoutEffect(() => {
    clickedAnchorRef.current = null;
    readerAnchorRef.current = null;
    correctionRemainderRef.current = 0;
  }, [detail?.conversation.id]);

  useLayoutEffect(() => {
    if (hidden || !detail || !shouldFollowTranscriptRef.current) return;
    const frame = window.requestAnimationFrame(() => {
      const transcript = transcriptRef.current;
      if (!transcript) return;
      transcript.scrollTop = transcript.scrollHeight;
      setFollowState(true);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [hidden, detail?.conversation.id, detail?.messages.length, detail?.messages.at(-1)?.content, isRunning, pendingApprovalKey]);

  // Content height changes must be caught by the layout, not by this component's own
  // render: expanding a tool row re-renders RunTimeline alone, so a commit-time effect
  // here never runs. The observer also covers growth below a following reader.
  useLayoutEffect(() => {
    const transcript = transcriptRef.current;
    const content = transcriptContentRef.current;
    if (!transcript || !content) return;
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (hidden) return;
      // A just-clicked control outranks following: the reader asked to open that row.
      if (!isUsableAnchor(clickedAnchorRef.current)) clickedAnchorRef.current = null;
      const anchor = clickedAnchorRef.current;
      if (anchor) {
        const correction = anchorCorrection(transcript, anchor);
        if (!correction) return;
        applyCorrection(transcript, correction);
        setFollowState(isPinnedToBottom(transcript));
        if (anchor === clickedAnchorRef.current) clickedAnchorRef.current = null;
        return;
      }
      if (shouldFollowTranscriptRef.current) {
        transcript.scrollTop = transcript.scrollHeight;
        return;
      }
      const correction = anchorCorrection(transcript, readerAnchorRef.current);
      if (!correction) return;
      applyCorrection(transcript, correction);
      setFollowState(isPinnedToBottom(transcript));
    });
    observer.observe(transcript);
    observer.observe(content);
    return () => observer.disconnect();
  }, [hidden, detail?.conversation.id]);

  useLayoutEffect(() => {
    const rail = runNavigationRailRef.current;
    const marker = activeRunNavigationMarkerRef.current;
    if (!rail || !marker) return;
    const markerTop = marker.offsetTop;
    const markerBottom = markerTop + marker.offsetHeight;
    if (markerTop < rail.scrollTop) rail.scrollTop = markerTop;
    else if (markerBottom > rail.scrollTop + rail.clientHeight) rail.scrollTop = markerBottom - rail.clientHeight;
  }, [activeRunNavigationMessageId]);

  /** The reader's place is decided in two places at once: a ref shared with the run
   *  lifecycle, and render state that decides whether the "to the bottom" button shows. */
  function setFollowState(following: boolean) {
    shouldFollowTranscriptRef.current = following;
    setAtBottom((current) => (current === following ? current : following));
  }

  /** Keeps the reader where they were. Corrections are whole pixels, and the fraction
   *  carries over so repeated streaming growth cannot creep the view. */
  function applyCorrection(transcript: HTMLDivElement, correction: number) {
    if (!correction) return;
    const total = correction + correctionRemainderRef.current;
    const whole = Math.trunc(total);
    correctionRemainderRef.current = total - whole;
    if (whole) transcript.scrollTop += whole;
  }

  // One stable opener for every process row: the rows are memoized, and an inline arrow
  // per row would re-render all of them on each conversation update.
  const openProcessPath = useCallback(
    (path: string, anchor?: HTMLElement) => onOpenReference({ kind: "path", value: path }, anchor),
    [onOpenReference],
  );

  function updateTranscriptFollowState(transcript: HTMLDivElement) {
    const pinned = isPinnedToBottom(transcript);
    // A smooth jump to the bottom passes through "not at the bottom": keep following
    // until it lands, and let a scroll back up abandon it.
    if (pinned || (smoothScrollRef.current && transcript.scrollTop < lastScrollTopRef.current)) smoothScrollRef.current = false;
    lastScrollTopRef.current = transcript.scrollTop;
    const following = pinned || smoothScrollRef.current;
    setFollowState(following);
    clickedAnchorRef.current = null;
    const content = transcriptContentRef.current;
    readerAnchorRef.current = !following && content ? captureVisibleAnchor(content, transcript) : null;
    const focusLine = transcript.getBoundingClientRect().top + Math.min(120, transcript.clientHeight * 0.25);
    const navigationMessageIds = new Set(runNavigationItems.map((item) => item.messageId));
    let closestDistance = Number.POSITIVE_INFINITY;
    let activeMessageId: string | null = null;
    for (const element of content?.querySelectorAll<HTMLElement>("[data-message-id]") || []) {
      const messageId = element.dataset.messageId;
      if (!messageId || !navigationMessageIds.has(messageId)) continue;
      const distance = Math.abs(element.getBoundingClientRect().top - focusLine);
      if (distance < closestDistance) {
        closestDistance = distance;
        activeMessageId = messageId;
      }
    }
    setActiveRunNavigationMessageId((current) => current === activeMessageId ? current : activeMessageId);
  }

  function locateRunNavigationMessage(messageId: string) {
    const transcript = transcriptRef.current;
    const message = Array.from(transcript?.querySelectorAll<HTMLElement>("[data-message-id]") || [])
      .find((element) => element.dataset.messageId === messageId);
    if (!transcript || !message) return;
    smoothScrollRef.current = false;
    clickedAnchorRef.current = null;
    const messageTop = transcript.scrollTop
      + message.getBoundingClientRect().top
      - transcript.getBoundingClientRect().top;
    transcript.scrollTop = Math.max(0, messageTop - transcript.clientHeight * 0.2);
    setActiveRunNavigationMessageId(messageId);
    message.focus({ preventScroll: true });
  }

  function showRunNavigationPreview(event: FocusEvent<HTMLButtonElement> | MouseEvent<HTMLButtonElement>, item: RunNavigationItem) {
    if (runNavigationPreviewCloseTimerRef.current !== null) window.clearTimeout(runNavigationPreviewCloseTimerRef.current);
    runNavigationPreviewCloseTimerRef.current = null;
    const bounds = event.currentTarget.getBoundingClientRect();
    const width = Math.min(360, window.innerWidth - 56);
    const left = Math.max(8, Math.min(bounds.right + 10, window.innerWidth - width - 8));
    const top = Math.max(8, Math.min(bounds.top + bounds.height / 2 - 72, window.innerHeight - 152));
    setHoveredRunNavigation({ item, left, top });
  }

  function scheduleHideRunNavigationPreview() {
    if (runNavigationPreviewCloseTimerRef.current !== null) window.clearTimeout(runNavigationPreviewCloseTimerRef.current);
    runNavigationPreviewCloseTimerRef.current = window.setTimeout(() => {
      runNavigationPreviewCloseTimerRef.current = null;
      setHoveredRunNavigation(null);
    }, 180);
  }

  function scrollTranscriptToBottom() {
    const transcript = transcriptRef.current;
    if (!transcript) return;
    smoothScrollRef.current = true;
    setFollowState(true);
    if (typeof transcript.scrollTo === "function") transcript.scrollTo({ top: transcript.scrollHeight, behavior: "smooth" });
    else transcript.scrollTop = transcript.scrollHeight;
  }

  // The clicked control stays under the pointer, so a toggle never yanks the row away.
  function rememberClickedAnchor(event: MouseEvent<HTMLDivElement>) {
    clickedAnchorRef.current = captureAnchor(event.currentTarget, event.target as Element | null);
  }

  return <section className="workbench" aria-busy={loading}>
    <header className={`conversation-header${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
      {sidebarCollapsed && <button type="button" className="sidebar-expand-button" onClick={onToggleSidebar} title={t("chat.expandSidebar")} aria-label={t("chat.expandSidebar")}><PanelLeftOpen size={17} /></button>}
      <div className="conversation-title"><span className="eyebrow">{project ? project.display_name : t("chat.localWorkspace")}</span><div className="conversation-title-row"><h1>{detail?.conversation.title || t("chat.workspaceChats")}</h1>{!IS_WEB_MODE && imConfigured && detail && <button type="button" className={`conversation-im-toggle${imBindings.length > 0 ? " has-bindings" : ""}`} onClick={() => setImBindingsOpen((open) => !open)} title={imBindingsOpen ? t("chat.imCollapseBindings") : t("chat.imExpandBindings")} aria-label={imBindingsOpen ? t("chat.imCollapseBindings") : t("chat.imExpandBindings")} aria-expanded={imBindingsOpen} disabled={loading}><MessageCircle size={12} aria-hidden="true" /></button>}</div></div>
      <div className="header-actions">
        {previewOpen && <button type="button" className="preview-maximize-toggle" onClick={onTogglePreviewMaximized} title={previewMaximized ? t("chat.restorePreviewSize") : t("chat.maximizePreview")} aria-label={previewMaximized ? t("chat.restorePreviewSize") : t("chat.maximizePreview")} aria-pressed={previewMaximized}>{previewMaximized ? <SquareMinus size={16} /> : <Scan size={16} />}</button>}
        {detail && <button type="button" className="preview-toggle" aria-label={t("chat.conversationAttachments")} title={t("chat.conversationAttachments")} onClick={() => setAttachmentsConversationId(detail.conversation.id)} disabled={loading}><Paperclip size={17} /></button>}
        <button type="button" className="preview-toggle" onClick={onTogglePreview} title={previewOpen ? t("chat.closePreview") : t("chat.openPreview")} aria-label={previewOpen ? t("chat.closePreview") : t("chat.openPreview")} aria-pressed={previewOpen}>{previewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</button>
      </div>
    </header>
    {loading && !draftMode && !detail ? <section className="project-transition-stage" role="status" aria-live="polite" aria-busy="true"><span className="project-transition-indicator" aria-hidden="true" /><h2>{t("chat.loadingChat")}</h2></section> : !detail ? draftMode && project ? <section className="project-draft-stage" aria-label={draftPrompt}><img src={hyperagentAppIcon} alt="" /><h2 aria-label={draftPrompt}>{draftProjectStart >= 0 ? <><span className="project-draft-copy">{draftPrompt.slice(0, draftProjectStart)}</span><span className="project-draft-name">{project.display_name}</span><span className="project-draft-copy">{draftPrompt.slice(draftProjectStart + project.display_name.length)}</span></> : draftPrompt}</h2></section> : !project ? <section className="project-draft-stage empty-project-stage"><img src={hyperagentAppIcon} alt="" /><h2>{t("chat.startInProject")}</h2><p>{t("chat.welcome")}</p><button type="button" className="primary" onClick={onOpenProject}>{t("chat.createOrOpenProject")}</button></section> : null : <>
      {loading && <div className="conversation-loading-status" role="status" aria-live="polite"><span className="project-transition-indicator" aria-hidden="true" />{t("chat.loadingChat")}</div>}
      <div className="conversation-content" inert={loading}>
      {archived && <div className="archived-conversation-notice" role="status">{t("chat.archivedNotice")}</div>}
      {!IS_WEB_MODE && imConfigured && imBindingsOpen && <ImBindingsPanel
          conversationId={detail.conversation.id}
          canBind={detail.conversation.lifecycle_state === "active"}
          bindings={imBindings}
          run={detail.runs[0] || null}
          onBindingsChanged={onImBindingsChanged}
        />}
      <div className="transcript-shell">
        {runNavigationItems.length > 0 && <nav
          ref={runNavigationRailRef}
          className="run-navigation-rail"
          aria-label={t("chat.runNavigation")}
          onScroll={() => {
            if (runNavigationPreviewCloseTimerRef.current !== null) window.clearTimeout(runNavigationPreviewCloseTimerRef.current);
            runNavigationPreviewCloseTimerRef.current = null;
            setHoveredRunNavigation(null);
          }}
        >
          <div className="run-navigation-list">
            {runNavigationItems.map((item) => <button
              key={item.messageId}
              ref={activeRunNavigationMessageId === item.messageId ? activeRunNavigationMarkerRef : undefined}
              type="button"
              className="run-navigation-marker"
              aria-label={t("chat.jumpToRun", { sequence: item.sequence, prompt: item.prompt })}
              aria-current={activeRunNavigationMessageId === item.messageId ? "location" : undefined}
              data-active={activeRunNavigationMessageId === item.messageId || undefined}
              onFocus={(event) => showRunNavigationPreview(event, item)}
              onBlur={scheduleHideRunNavigationPreview}
              onMouseEnter={(event) => showRunNavigationPreview(event, item)}
              onMouseLeave={scheduleHideRunNavigationPreview}
              onClick={() => { setActiveRunNavigationMessageId(item.messageId); locateRunNavigationMessage(item.messageId); }}
            ><span aria-hidden="true" /></button>)}
          </div>
        </nav>}
        <div className="transcript" ref={transcriptRef} onScroll={(event) => updateTranscriptFollowState(event.currentTarget)} onClickCapture={rememberClickedAnchor}>
          <div className="transcript-content" ref={transcriptContentRef}>
          {detail.messages.length
            ? detail.messages.map((message) => {
              if (interjectionMessageIds.has(message.id)) return null;
              if (turnsByMessage.owned.has(message.id)) return null;
              const turns = turnsByMessage.map.get(message.id) || [];
              return <Fragment key={message.id}>
                <MessageView message={message} projectId={project?.id} onPreviewImage={onPreviewImage} onOpenReference={onOpenReference} editable={message.id === editableMessageId} editing={message.id === editingMessageId} {...editHandlersFor(message.id)} />
                {!IS_WEB_MODE && message.role === "user" && queuedMessageIds.has(message.id) && <QueuedInputControls
                  message={message}
                  targetRun={detail.runs.find((run) => run.id === currentRunId && Boolean(run.capability_summary?.model_id) && (run.status === "resolving" || run.status === "running"))}
                  onChanged={() => onQueueChanged(detail.conversation.id)}
                />}
                {turns.map(({ run, answers }) => {
                  const visibleAnswers = answers.filter((answer) => !(visibleTimelineReplyRunIds.has(run.id) && !answer.attachments?.length));
                  return <Fragment key={run.id}>
                  <RunTimeline run={run} approvals={detail.approvals} messages={detail.messages} onInterjectionEvents={recordInterjectionEvents} onAssistantReplyEvents={recordTimelineReply} onRunUsage={recordRunUsage} density={chatDensity} onOpenPath={openProcessPath} onOpenReference={onOpenReference} activity={isRunning && run.id === currentRunId ? "thinking" : undefined} />
                  {visibleAnswers.map((answer, index) => <MessageView key={answer.id} message={answer} projectId={project?.id} onPreviewImage={onPreviewImage} onOpenReference={onOpenReference} hideAssistantBody={visibleTimelineReplyRunIds.has(run.id)} runUsage={index === visibleAnswers.length - 1 ? runUsageById.get(run.id) || run.latest_usage : undefined} />)}
                  </Fragment>;
                })}
              </Fragment>;
            })
            : <div className="start-copy">{t("chat.ready")}</div>}
          {runTimelineGroups.orphaned.map((run) => <RunTimeline key={run.id} run={run} approvals={detail.approvals} messages={detail.messages} onInterjectionEvents={recordInterjectionEvents} onAssistantReplyEvents={recordTimelineReply} onRunUsage={recordRunUsage} density={chatDensity} onOpenPath={openProcessPath} onOpenReference={onOpenReference} activity={isRunning && run.id === currentRunId ? "thinking" : undefined} />)}
          {timelineRun && ![...runTimelineGroups.byMessage.values()].some((runs) => runs.some((run) => run.id === timelineRun.id)) && !runTimelineGroups.orphaned.some((run) => run.id === timelineRun.id) && <RunTimeline run={timelineRun} approvals={detail.approvals} messages={detail.messages} onInterjectionEvents={recordInterjectionEvents} onAssistantReplyEvents={recordTimelineReply} onRunUsage={recordRunUsage} density={chatDensity} onOpenPath={openProcessPath} onOpenReference={onOpenReference} activity={isRunning ? "thinking" : undefined} />}
          {showRunActivityIndicator && <RunActivityIndicator status={currentRun?.status || detail.conversation.active_run_status} />}
          {visiblePendingApprovals.map((approval: Approval) => <ApprovalCard key={approval.id} approval={approval} deciding={decidingApprovalId === approval.id} onDecide={onDecideApproval} />)}
          </div>
        </div>
        {!atBottom && <button type="button" className="transcript-scroll-bottom" onClick={scrollTranscriptToBottom} title={t("chat.scrollToBottom")} aria-label={t("chat.scrollToBottom")}>
          {isRunning
            ? <span className="transcript-scroll-dots" aria-hidden="true"><span /><span /><span /></span>
            : <ArrowDown size={16} aria-hidden="true" />}
        </button>}
      </div>
      {hoveredRunNavigation && createPortal(
        <div
          className="run-navigation-preview"
          role="tooltip"
          style={{ left: hoveredRunNavigation.left, top: hoveredRunNavigation.top }}
          onMouseEnter={() => {
            if (runNavigationPreviewCloseTimerRef.current !== null) window.clearTimeout(runNavigationPreviewCloseTimerRef.current);
            runNavigationPreviewCloseTimerRef.current = null;
          }}
          onMouseLeave={scheduleHideRunNavigationPreview}
        >
          <span className="run-navigation-preview-text">{hoveredRunNavigation.item.prompt}</span>
        </div>,
        document.querySelector("main.shell[data-theme]") || document.body,
      )}
      {attachmentsOpen && <ConversationAttachments key={detail.conversation.id} detail={detail} attachmentIds={attachmentChoices} onChoose={attachmentChoices ? onChooseAttachment : undefined} onClose={() => {
        onDismissAttachmentChoices?.();
        setAttachmentsConversationId(null);
      }} onLocate={(messageId) => {
        onDismissAttachmentChoices?.();
        setAttachmentsConversationId(null);
        setFollowState(false);
        smoothScrollRef.current = false;
        clickedAnchorRef.current = null;
        requestAnimationFrame(() => {
          locateAttachmentMessage(transcriptRef.current, messageId);
          if (transcriptRef.current && transcriptContentRef.current) readerAnchorRef.current = captureVisibleAnchor(transcriptContentRef.current, transcriptRef.current);
        });
      }} />}
      </div>
    </>}
    {!loading && (detail || draftMode) && <Composer {...composerProps} queueCount={queuedMessageCount} archived={archived} messageHistory={messageHistory} />}
  </section>;
}
