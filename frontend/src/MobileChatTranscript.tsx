import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, FileText, Image, LoaderCircle } from "lucide-react";
import { toPng } from "html-to-image";
import { api, type ApprovalDecision, type Detail, type MessageAttachment, type Run } from "./api";
import { ApprovalCard } from "./ApprovalCard";
import { ChatMarkdown } from "./ChatMarkdown";
import { MessageAttachments } from "./MessageAttachments";
import { MobileAttachmentPreview } from "./MobileAttachmentPreview";
import { RunUsageView, visibleAssistantMessageContent, visibleUserMessageContent } from "./MessageView";
import { runUsageFromLatest } from "./run-usage";
import { RunTimeline } from "./RunTimeline";
import { useI18n } from "./i18n";
import { runAnchorMessageId } from "./useRunLifecycle";
import { loadedInterjectionMessageIds, runTimelineOwnedInterjectionIds } from "./run-interjection-handoff";

const ACTIVE = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);

type Props = {
  detail: Detail;
  modelLabel: string;
  sending: boolean;
  formatTime: (value: string) => string;
  decidingApprovalId: string | null;
  onDecideApproval: (id: string, decision: ApprovalDecision, fullAccessForRun?: boolean) => void;
  onAttachmentDeleted?: (attachmentId: string) => void;
  onOpenExport: (projectId: string, path: string, name: string) => void;
};

/** Mobile layout; event parsing and approval controls stay shared with Web. */
export function MobileChatTranscript({ detail, modelLabel, sending, formatTime, decidingApprovalId, onDecideApproval, onAttachmentDeleted, onOpenExport }: Props) {
  const { t } = useI18n();
  const [preview, setPreview] = useState<{ conversationId: string; attachment: MessageAttachment } | null>(null);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [exportFeedback, setExportFeedback] = useState("");
  const [exporting, setExporting] = useState(false);
  const [interjectionMessageIds, setInterjectionMessageIds] = useState<Set<string>>(() => new Set());
  const [visibleTimelineReplyRunIds, setVisibleTimelineReplyRunIds] = useState<Set<string>>(() => new Set());
  const recordInterjectionEvents = useCallback((messageIds: string[]) => {
    const visibleIds = loadedInterjectionMessageIds(messageIds, detail.messages);
    setInterjectionMessageIds((current) => {
      if (visibleIds.every((id) => current.has(id))) return current;
      return new Set([...current, ...visibleIds]);
    });
  }, [detail.messages]);
  const recordTimelineReply = useCallback((runId: string, visible: boolean) => {
    setVisibleTimelineReplyRunIds((current) => {
      if (current.has(runId) === visible) return current;
      const next = new Set(current);
      if (visible) next.add(runId);
      else next.delete(runId);
      return next;
    });
  }, []);
  useEffect(() => {
    setInterjectionMessageIds(new Set());
    setVisibleTimelineReplyRunIds(new Set());
  }, [detail.conversation.id]);
  const messageElements = useRef(new Map<string, HTMLElement>());
  const runs = [...detail.runs].sort((a, b) => a.sequence - b.sequence);
  const runById = useMemo(() => new Map(detail.runs.map((run) => [run.id, run])), [detail.runs]);
  const lastAssistantMessageByRun = useMemo(() => {
    const result = new Map<string, string>();
    for (const message of detail.messages) {
      if (message.role === "assistant" && message.run_id) result.set(message.run_id, message.id);
    }
    return result;
  }, [detail.messages]);
  const messageIds = new Set(detail.messages.map((message) => message.id));
  const activeRunIds = useMemo(() => new Set(runs.filter((run) => ACTIVE.has(run.status)).map((run) => run.id)), [runs]);
  const runTimelineInterjectionIds = useMemo(
    () => runTimelineOwnedInterjectionIds(detail.messages, interjectionMessageIds, activeRunIds),
    [activeRunIds, detail.messages, interjectionMessageIds],
  );
  const showRun = (run: Run) => {
    if (run.error_code === "queued_input_deleted") return false;
    return ACTIVE.has(run.status)
      || detail.messages.some((message) => message.role === "user" && message.run_id === run.id && message.queue_state === "applied")
      || run.side_effect_event_count > 0 || (run.reasoning_event_count ?? 0) > 0
      || Boolean(run.usage_summary || run.latest_usage)
      || ["failed", "cancelled", "interrupted"].includes(run.status) || Boolean(run.error_message);
  };
  const renderRun = (run: Run) => {
    if (!showRun(run)) return null;
    return <Fragment key={run.id}>
      <RunTimeline run={run} approvals={detail.approvals} messages={detail.messages} onInterjectionEvents={recordInterjectionEvents} onAssistantReplyEvents={recordTimelineReply} onPreviewAttachment={(attachment) => setPreview({ conversationId: detail.conversation.id, attachment })} density="compact" showReasoning={false} />
      {run.status === "waiting_approval" && detail.approvals.filter((approval) => approval.run_id === run.id && approval.status === "pending").map((approval) => <ApprovalCard key={approval.id} approval={approval} deciding={decidingApprovalId === approval.id} onDecide={onDecideApproval} />)}
    </Fragment>;
  };

  return <>
    {detail.messages.map((message) => {
      if (runTimelineInterjectionIds.has(message.id)) return null;
      const assistantReplyInTimeline = message.role === "assistant" && visibleTimelineReplyRunIds.has(message.run_id || "");
      if (assistantReplyInTimeline && !message.attachments?.length) return null;
      const content = message.role === "assistant" ? visibleAssistantMessageContent(message) : visibleUserMessageContent(message.content);
      const displayedContent = assistantReplyInTimeline ? "" : content;
      const streamingRunAnswer = message.role === "assistant" && message.state === "streaming" && visibleTimelineReplyRunIds.has(message.run_id || "");
      const copied = copiedMessageId === message.id;
      async function copyMessage() {
        if (!content) return;
        try {
          await navigator.clipboard.writeText(content);
          setCopiedMessageId(message.id);
          window.setTimeout(() => setCopiedMessageId((current) => current === message.id ? null : current), 2_000);
        } catch { /* Clipboard access can be unavailable in an embedded surface. */ }
      }
      async function exportMessage(kind: "png" | "md") {
        if (exporting) return;
        setExporting(true);
        try {
          let data: Blob;
          if (kind === "png") {
            const contentElement = messageElements.current.get(message.id)?.querySelector<HTMLElement>(".mobile-message-body");
            if (!contentElement) throw new Error("Message content is unavailable");
            const backgroundColor = getComputedStyle(document.documentElement).getPropertyValue("--surface").trim() || "#ffffff";
            const pngDataUrl = await toPng(contentElement, { backgroundColor, pixelRatio: 2, style: { boxSizing: "border-box", padding: "24px" } });
            data = await (await fetch(pngDataUrl)).blob();
          } else {
            data = new Blob([content], { type: "text/markdown;charset=utf-8" });
          }
          const saved = await api.saveMessageExport(detail.conversation.project_id, message.id, kind, data);
          onOpenExport(detail.conversation.project_id, saved.path, saved.name);
          setExportFeedback(t("chat.messageExported"));
        } catch {
          setExportFeedback(t("chat.messageExportFailed"));
        } finally {
          setExporting(false);
        }
        window.setTimeout(() => setExportFeedback(""), 3_000);
      }
      return <Fragment key={message.id}>
      {(displayedContent || message.attachments?.length || assistantReplyInTimeline) && !streamingRunAnswer && <article ref={(element) => { if (element) messageElements.current.set(message.id, element); else messageElements.current.delete(message.id); }} className={`mobile-message ${message.role === "user" ? "is-user" : "is-assistant"}`} data-message-id={message.id} tabIndex={-1}>
        {message.role === "assistant" && <span className="mobile-assistant-label">{runs.find((run) => run.id === message.run_id)?.capability_summary?.model_id || modelLabel}</span>}
        <div className="mobile-message-body">
          {displayedContent && <ChatMarkdown content={displayedContent} streaming={message.state === "streaming"} referenceLabel={(value) => value} imageLabel={(value) => value} copyLabel={t("chat.copyCode")} copiedLabel={t("chat.copiedCode")} />}
          <MessageAttachments attachments={message.attachments || []} conversationId={detail.conversation.id} onDeleted={onAttachmentDeleted} onOpen={(attachment) => setPreview({ conversationId: detail.conversation.id, attachment })} />
        </div>
        <div className="mobile-message-meta"><time>{formatTime(message.role === "assistant" ? message.completed_at || message.created_at : message.created_at)}</time>
        {message.role === "assistant" && content && <>
            <button type="button" className="message-export" onClick={() => void copyMessage()} title={copied ? t("chat.copiedMessage") : t("chat.copyMessage")} aria-label={copied ? t("chat.copiedMessage") : t("chat.copyMessage")}>{copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}</button>
            <button type="button" className="message-export" onClick={() => void exportMessage("png")} title={t("chat.saveMessageImage")} aria-label={t("chat.saveMessageImage")} disabled={exporting}><Image size={14} aria-hidden="true" /></button>
            <button type="button" className="message-export" onClick={() => void exportMessage("md")} title={t("chat.saveMessageMarkdown")} aria-label={t("chat.saveMessageMarkdown")} disabled={exporting}><FileText size={14} aria-hidden="true" /></button>
            {exportFeedback && <span className="message-export-feedback" role="status" aria-live="polite">{exportFeedback}</span>}
            {message.run_id && lastAssistantMessageByRun.get(message.run_id) === message.id && (() => {
              const run = runById.get(message.run_id!);
              const usage = run?.usage_summary || runUsageFromLatest(run?.latest_usage);
              return usage ? <RunUsageView usage={usage} /> : null;
            })()}
          </>}
        </div>
      </article>}
      {runs.filter((run) => runAnchorMessageId(run, detail.messages) === message.id).map(renderRun)}
    </Fragment>;
    })}
    {runs.filter((run) => !messageIds.has(runAnchorMessageId(run, detail.messages))).map(renderRun)}
    {sending && <div className="mobile-inline-status" role="status" aria-live="polite"><LoaderCircle className="spin" size={16} aria-hidden="true" />{t("mobile.sendingMessage")}</div>}
    {preview?.conversationId === detail.conversation.id && <MobileAttachmentPreview key={preview.attachment.id} attachment={preview.attachment} onClose={() => setPreview(null)} />}
  </>;
}
