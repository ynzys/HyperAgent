import { Fragment, useState } from "react";
import { LoaderCircle } from "lucide-react";
import type { ApprovalDecision, Detail, MessageAttachment, Run } from "./api";
import { ApprovalCard } from "./ApprovalCard";
import { ChatMarkdown } from "./ChatMarkdown";
import { MessageAttachments } from "./MessageAttachments";
import { MobileAttachmentPreview } from "./MobileAttachmentPreview";
import { visibleAssistantMessageContent, visibleUserMessageContent } from "./MessageView";
import { RunTimeline } from "./RunTimeline";
import { useI18n } from "./i18n";
import { runAnchorMessageId } from "./useRunLifecycle";

const ACTIVE = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);

type Props = {
  detail: Detail;
  modelLabel: string;
  sending: boolean;
  formatTime: (value: string) => string;
  decidingApprovalId: string | null;
  onDecideApproval: (id: string, decision: ApprovalDecision) => void;
};

/** Mobile layout; event parsing and approval controls stay shared with Web. */
export function MobileChatTranscript({ detail, modelLabel, sending, formatTime, decidingApprovalId, onDecideApproval }: Props) {
  const { t } = useI18n();
  const [preview, setPreview] = useState<{ conversationId: string; attachment: MessageAttachment } | null>(null);
  const runs = [...detail.runs].sort((a, b) => a.sequence - b.sequence);
  const messageIds = new Set(detail.messages.map((message) => message.id));
  const showRun = (run: Run) => ACTIVE.has(run.status) || run.side_effect_event_count > 0 || ["failed", "cancelled", "interrupted"].includes(run.status) || Boolean(run.error_message);
  const renderRun = (run: Run) => {
    if (!showRun(run)) return null;
    const hasReply = detail.messages.some((message) => message.run_id === run.id && message.role === "assistant" && message.content.trim());
    return <Fragment key={run.id}>
      <RunTimeline run={run} approvals={detail.approvals} density="compact" showCapabilitySummary={false} showReasoning={false} activity={hasReply ? "responding" : "thinking"} />
      {run.status === "waiting_approval" && detail.approvals.filter((approval) => approval.run_id === run.id && approval.status === "pending").map((approval) => <ApprovalCard key={approval.id} approval={approval} deciding={decidingApprovalId === approval.id} onDecide={onDecideApproval} />)}
    </Fragment>;
  };

  return <>
    {detail.messages.map((message) => {
      const content = message.role === "assistant" ? visibleAssistantMessageContent(message) : visibleUserMessageContent(message.content);
      return <Fragment key={message.id}>
      {(content || message.attachments?.length) && <article className={`mobile-message ${message.role === "user" ? "is-user" : "is-assistant"}`} data-message-id={message.id} tabIndex={-1}>
        {message.role === "assistant" && <span className="mobile-assistant-label">{runs.find((run) => run.id === message.run_id)?.capability_summary?.model_id || modelLabel}</span>}
        <div className="mobile-message-body">
          {content && <ChatMarkdown content={content} streaming={message.state === "streaming"} referenceLabel={(value) => value} imageLabel={(value) => value} copyLabel={t("chat.copyCode")} copiedLabel={t("chat.copiedCode")} />}
          <MessageAttachments attachments={message.attachments || []} onOpen={(attachment) => setPreview({ conversationId: detail.conversation.id, attachment })} />
        </div>
        <time>{formatTime(message.created_at)}</time>
      </article>}
      {runs.filter((run) => runAnchorMessageId(run, detail.messages) === message.id).map(renderRun)}
    </Fragment>;
    })}
    {runs.filter((run) => !messageIds.has(runAnchorMessageId(run, detail.messages))).map(renderRun)}
    {sending && <div className="mobile-inline-status" role="status" aria-live="polite"><LoaderCircle className="spin" size={16} aria-hidden="true" />{t("mobile.sendingMessage")}</div>}
    {preview?.conversationId === detail.conversation.id && <MobileAttachmentPreview key={preview.attachment.id} attachment={preview.attachment} onClose={() => setPreview(null)} />}
  </>;
}
