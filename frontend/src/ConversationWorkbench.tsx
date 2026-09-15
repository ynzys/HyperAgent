import { Fragment, type ComponentProps, type MutableRefObject, useLayoutEffect, useMemo, useRef } from "react";
import { Monitor, Moon, PanelLeftOpen, PanelRightClose, PanelRightOpen, Scan, SquareMinus, Sun } from "lucide-react";
import type { Approval, ApprovalDecision, Detail, MessageAttachment, Project, Run } from "./api";
import { ApprovalCard } from "./ApprovalCard";
import { Composer } from "./Composer";
import { type MessageKey, useI18n } from "./i18n";
import { MessageView } from "./MessageView";
import { RunTimeline } from "./RunTimeline";
import { runAnchorMessageId } from "./useRunLifecycle";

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
  resolvedTheme: "dark" | "light";
  theme: "dark" | "light" | "system";
  isRunning: boolean;
  activeRunId: string | null;
  decidingApprovalId: string | null;
  transcriptFollowRef: MutableRefObject<boolean>;
  composerProps: ComponentProps<typeof Composer>;
  onCreateConversation: () => void;
  onPreviewImage: (attachment: MessageAttachment) => void;
  onDecideApproval: (approvalId: string, decision: ApprovalDecision) => void;
  onToggleSidebar: () => void;
  onTogglePreview: () => void;
  onTogglePreviewMaximized: () => void;
  onToggleTheme: () => void;
};

export function ConversationWorkbench({ project, detail, loading, hidden, sidebarCollapsed, previewOpen, previewMaximized, resolvedTheme, theme, isRunning, activeRunId, decidingApprovalId, transcriptFollowRef: shouldFollowTranscriptRef, composerProps, onCreateConversation, onPreviewImage, onDecideApproval, onToggleSidebar, onTogglePreview, onTogglePreviewMaximized, onToggleTheme }: ConversationWorkbenchProps) {
  const { t } = useI18n();
  const transcriptRef = useRef<HTMLDivElement>(null);
  const visiblePendingApprovalKeysRef = useRef(new Set<string>());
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
  const queuedMessageCount = detail?.messages.filter((message) => (
    message.role === "user" && detail.runs.some((run) => run.status === "queued" && (message.run_id === run.id || message.id === run.trigger_message_id))
  )).length || 0;
  const archived = detail?.conversation.lifecycle_state === "archived";
  const showRunActivityIndicator = isRunning && visiblePendingApprovals.length === 0 && (!currentRun || !shouldShowRunTimeline(currentRun));

  useLayoutEffect(() => {
    const pendingApprovalKeys = new Set(visiblePendingApprovals.map((approval) => approval.id));
    if ([...pendingApprovalKeys].some((id) => !visiblePendingApprovalKeysRef.current.has(id))) shouldFollowTranscriptRef.current = true;
    visiblePendingApprovalKeysRef.current = pendingApprovalKeys;
  }, [pendingApprovalKey]);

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
        <button type="button" className="theme-toggle mobile-theme-toggle" onClick={onToggleTheme} aria-label={t("workspace.switchTheme", { theme: resolvedTheme === "dark" ? t("workspace.lightTheme") : t("workspace.darkTheme") })} aria-pressed={resolvedTheme === "light"} title={t("workspace.switchTheme", { theme: resolvedTheme === "dark" ? t("workspace.lightTheme") : t("workspace.darkTheme") })}>{theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />}</button>
      </div>
    </header>
    {loading ? <section className="empty-stage" role="status"><div className="empty-index">...</div><h2>{t("chat.loadingChat")}</h2></section> : !detail ? <section className="empty-stage"><div className="empty-index">01</div><h2>{t("chat.startInProject")}</h2><p>{project ? t("chat.createChatDescription") : t("chat.welcome")}</p>{project && <button className="primary" onClick={onCreateConversation}>{t("workspace.newChat")}</button>}</section> : <>
      {archived && <div className="archived-conversation-notice" role="status">{t("chat.archivedNotice")}</div>}
      <div className="transcript" ref={transcriptRef} onScroll={(event) => updateTranscriptFollowState(event.currentTarget)}>
        {detail.messages.length
          ? detail.messages.map((message) => <Fragment key={message.id}><MessageView message={message} onPreviewImage={onPreviewImage} />{runTimelineGroups.byMessage.get(message.id)?.map((run) => <RunTimeline key={run.id} run={run} approvals={detail.approvals} />)}</Fragment>)
          : <div className="start-copy">{t("chat.ready")}</div>}
        {runTimelineGroups.orphaned.map((run) => <RunTimeline key={run.id} run={run} approvals={detail.approvals} />)}
        {showRunActivityIndicator && <RunActivityIndicator status={currentRun?.status || detail.conversation.active_run_status} />}
        {visiblePendingApprovals.map((approval: Approval) => <ApprovalCard key={approval.id} approval={approval} deciding={decidingApprovalId === approval.id} onDecide={onDecideApproval} />)}
      </div>
      <Composer {...composerProps} queueCount={queuedMessageCount} archived={archived} />
    </>}
  </section>;
}
