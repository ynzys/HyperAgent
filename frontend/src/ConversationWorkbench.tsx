import { Fragment, type ComponentProps, type MutableRefObject, useLayoutEffect, useMemo, useRef, useState } from "react";
import { PanelLeftOpen, PanelRightClose, PanelRightOpen, Scan, SquareMinus } from "lucide-react";
import type { Approval, ApprovalDecision, Detail, Message, MessageAttachment, Project, Run } from "./api";
import { ApprovalCard } from "./ApprovalCard";
import { Composer } from "./Composer";
import { type MessageKey, useI18n } from "./i18n";
import { MessageView, visibleUserMessageContent } from "./MessageView";
import { RunTimeline } from "./RunTimeline";
import { runAnchorMessageId } from "./useRunLifecycle";
import type { ChatReference } from "./ChatLinkedText";

const RUN_TIMELINE_TERMINAL_VISIBLE_STATUSES = new Set(["failed", "cancelled", "interrupted"]);

function shouldShowRunTimeline(run: Run) {
  if (RUN_TIMELINE_TERMINAL_VISIBLE_STATUSES.has(run.status)) return true;
  if (run.error_code || run.error_message) return true;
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

type ConversationWorkbenchProps = {
  project: Project | null;
  detail: Detail | null;
  loading: boolean;
  hidden: boolean;
  sidebarCollapsed: boolean;
  previewOpen: boolean;
  previewMaximized: boolean;
  isRunning: boolean;
  activeRunId: string | null;
  decidingApprovalId: string | null;
  transcriptFollowRef: MutableRefObject<boolean>;
  composerProps: ComponentProps<typeof Composer>;
  onCreateConversation: () => void;
  onPreviewImage: (attachment: MessageAttachment) => void;
  onOpenReference: (reference: ChatReference) => void;
  onDecideApproval: (approvalId: string, decision: ApprovalDecision) => void;
  onToggleSidebar: () => void;
  onTogglePreview: () => void;
  onTogglePreviewMaximized: () => void;
};

export function ConversationWorkbench({ project, detail, loading, hidden, sidebarCollapsed, previewOpen, previewMaximized, isRunning, activeRunId, decidingApprovalId, transcriptFollowRef: shouldFollowTranscriptRef, composerProps, onCreateConversation, onPreviewImage, onOpenReference, onDecideApproval, onToggleSidebar, onTogglePreview, onTogglePreviewMaximized }: ConversationWorkbenchProps) {
  const { t } = useI18n();
  const transcriptRef = useRef<HTMLDivElement>(null);
  const visiblePendingApprovalKeysRef = useRef(new Set<string>());
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null);
  const approvableRunIds = useMemo(() => new Set(
    detail?.runs.filter((run) => run.status === "waiting_approval").map((run) => run.id) || [],
  ), [detail?.runs]);
  const visiblePendingApprovals = useMemo(() => detail?.approvals.filter(
    (approval) => approval.status === "pending" && approvableRunIds.has(approval.run_id),
  ) || [], [approvableRunIds, detail?.approvals]);
  const pendingApprovalKey = visiblePendingApprovals.map((approval) => approval.id).sort().join("\u0000");
  const currentRun = detail && activeRunId ? detail.runs.find((run) => run.id === activeRunId) : undefined;
  const runTimelineGroups = useMemo(() => {
    const byMessage = new Map<string, Run[]>();
    const orphaned: Run[] = [];
    if (!detail) return { byMessage, orphaned };
    const messageIds = new Set(detail.messages.map((message) => message.id));
    for (const run of [...detail.runs].sort((a, b) => a.sequence - b.sequence)) {
      if (!shouldShowRunTimeline(run)) continue;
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
  const queuedMessageCount = detail?.messages.filter((message) => (
    message.role === "user" && detail.runs.some((run) => run.status === "queued" && (message.run_id === run.id || message.id === run.trigger_message_id))
  )).length || 0;
  const archived = detail?.conversation.lifecycle_state === "archived";
  const showRunActivityIndicator = isRunning && visiblePendingApprovals.length === 0 && (!currentRun || !shouldShowRunTimeline(currentRun));
  const latestUserMessage = [...(detail?.messages || [])].reverse().find((message) => message.role === "user");
  const messageHistory = useMemo(() => [...(detail?.messages || [])]
    .reverse()
    .filter((message) => message.role === "user")
    .map((message) => visibleUserMessageContent(message.content))
    .filter(Boolean), [detail?.messages]);
  const editableMessageId = !isRunning && !archived && latestUserMessage && visibleUserMessageContent(latestUserMessage.content)
    ? latestUserMessage.id
    : undefined;

  useLayoutEffect(() => {
    const pendingApprovalKeys = new Set(visiblePendingApprovals.map((approval) => approval.id));
    if ([...pendingApprovalKeys].some((id) => !visiblePendingApprovalKeysRef.current.has(id))) shouldFollowTranscriptRef.current = true;
    visiblePendingApprovalKeysRef.current = pendingApprovalKeys;
  }, [pendingApprovalKey]);

  useLayoutEffect(() => {
    setEditingMessageId(null);
  }, [detail?.conversation.id]);

  useLayoutEffect(() => {
    if (hidden || !detail || !shouldFollowTranscriptRef.current) return;
    const frame = window.requestAnimationFrame(() => {
      const transcript = transcriptRef.current;
      if (transcript) transcript.scrollTop = transcript.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [hidden, detail?.conversation.id, detail?.messages.length, detail?.messages.at(-1)?.content, isRunning, pendingApprovalKey]);

  function updateTranscriptFollowState(transcript: HTMLDivElement) {
    shouldFollowTranscriptRef.current = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight <= 48;
  }

  return <section className="workbench">
    <header className={`conversation-header${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
      {sidebarCollapsed && <button type="button" className="sidebar-expand-button" onClick={onToggleSidebar} title={t("chat.expandSidebar")} aria-label={t("chat.expandSidebar")}><PanelLeftOpen size={17} /></button>}
      <div className="conversation-title"><span className="eyebrow">{project ? project.display_name : t("chat.localWorkspace")}</span><h1>{detail?.conversation.title || t("chat.workspaceChats")}</h1></div>
      <div className="header-actions">
        {previewOpen && <button type="button" className="preview-maximize-toggle" onClick={onTogglePreviewMaximized} title={previewMaximized ? t("chat.restorePreviewSize") : t("chat.maximizePreview")} aria-label={previewMaximized ? t("chat.restorePreviewSize") : t("chat.maximizePreview")} aria-pressed={previewMaximized}>{previewMaximized ? <SquareMinus size={16} /> : <Scan size={16} />}</button>}
        <button type="button" className="preview-toggle" onClick={onTogglePreview} title={previewOpen ? t("chat.closePreview") : t("chat.openPreview")} aria-label={previewOpen ? t("chat.closePreview") : t("chat.openPreview")} aria-pressed={previewOpen}>{previewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}</button>
      </div>
    </header>
    {loading ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>{t("chat.loadingChat")}</h2></section> : !detail ? <section className="empty-stage"><div className="empty-index">01</div><h2>{t("chat.startInProject")}</h2><p>{project ? t("chat.createChatDescription") : t("chat.welcome")}</p>{project && <button className="primary" onClick={onCreateConversation}>{t("workspace.newChat")}</button>}</section> : <>
      {archived && <div className="archived-conversation-notice" role="status">{t("chat.archivedNotice")}</div>}
      <div className="transcript" ref={transcriptRef} onScroll={(event) => updateTranscriptFollowState(event.currentTarget)}>
        {detail.messages.length
          ? detail.messages.map((message) => {
            if (turnsByMessage.owned.has(message.id)) return null;
            const turns = turnsByMessage.map.get(message.id) || [];
            return <Fragment key={message.id}>
              <MessageView message={message} onPreviewImage={onPreviewImage} onOpenReference={onOpenReference} editable={message.id === editableMessageId} editing={message.id === editingMessageId} onStartEdit={() => setEditingMessageId(message.id)} onCancelEdit={() => setEditingMessageId(null)} onSubmitEdit={async (content) => { await composerProps.onSend(content); setEditingMessageId(null); }} />
              {turns.map(({ run, answers }) => <Fragment key={run.id}>
                <RunTimeline run={run} approvals={detail.approvals} onOpenPath={(path) => onOpenReference({ kind: "path", value: path })} />
                {answers.map((answer) => <MessageView key={answer.id} message={answer} onPreviewImage={onPreviewImage} onOpenReference={onOpenReference} />)}
              </Fragment>)}
            </Fragment>;
          })
          : <div className="start-copy">{t("chat.ready")}</div>}
          {runTimelineGroups.orphaned.map((run) => <RunTimeline key={run.id} run={run} approvals={detail.approvals} onOpenPath={(path) => onOpenReference({ kind: "path", value: path })} />)}
        {showRunActivityIndicator && <RunActivityIndicator status={currentRun?.status || detail.conversation.active_run_status} />}
        {visiblePendingApprovals.map((approval: Approval) => <ApprovalCard key={approval.id} approval={approval} deciding={decidingApprovalId === approval.id} onDecide={onDecideApproval} />)}
      </div>
      <Composer {...composerProps} queueCount={queuedMessageCount} archived={archived} messageHistory={messageHistory} />
    </>}
  </section>;
}
