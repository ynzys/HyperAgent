import { ATTACHMENT_MARKER_PREFIX, LEGACY_ATTACHMENT_MARKER_PREFIX } from "./product";
import { Bot, Check, Copy, FileText, Image, Pencil, User, X } from "lucide-react";
import { type FormEvent, memo, useCallback, useRef, useState } from "react";
import { toPng } from "html-to-image";
import { api, type Message, type MessageAttachment, type RunUsageCall, type RunUsageGroup, type RunUsageSummary as ApiRunUsageSummary } from "./api";
import "./MessageView.css";
import { MessageAttachments } from "./MessageAttachments";
import { useI18n } from "./i18n";
import { ChatLinkedText, type OpenChatReference } from "./ChatLinkedText";
import { ChatMarkdown } from "./ChatMarkdown";

export type RunUsageSummary = Pick<ApiRunUsageSummary, "input_tokens" | "output_tokens" | "total_tokens">
  & Partial<Omit<ApiRunUsageSummary, "input_tokens" | "output_tokens" | "total_tokens">>;

function usageRoleLabel(group: RunUsageGroup, t: ReturnType<typeof useI18n>["t"]) {
  if (group.agent_role === "parent") return t("chat.usageMainAgent");
  if (group.agent_role === "child") return group.agent_name || t("chat.usageChildAgent");
  if (group.agent_role === "other") return group.agent_name || t("chat.usageOtherAgent");
  return t("chat.usageUnassigned");
}

export function RunUsageView({ usage }: { usage: RunUsageSummary }) {
  const { t } = useI18n();
  const hasBreakdown = Boolean(usage.groups?.length);
  const format = (value: number | null | undefined) => value?.toLocaleString() ?? "-";
  const summary = usage.recorded_call_count
    ? t("chat.usageSummaryLine", {
      input: format(usage.input_tokens), output: format(usage.output_tokens), total: format(usage.total_tokens),
      count: usage.recorded_call_count,
    })
    : t("chat.usageLine", {
      input: format(usage.input_tokens), output: format(usage.output_tokens), total: format(usage.total_tokens),
    });
  const renderValues = (values: Pick<RunUsageGroup, "input_tokens" | "output_tokens" | "total_tokens">) => t("chat.usageLine", {
    input: format(values.input_tokens), output: format(values.output_tokens), total: format(values.total_tokens),
  });
  const latest = usage.latest_call as RunUsageCall | null | undefined;
  if (!hasBreakdown && !latest) return <span className="message-run-usage">{summary}</span>;
  return <details className="message-run-usage-details">
    <summary>{summary}</summary>
    <ul>
      {usage.groups?.map((group) => <li key={`${group.agent_role}:${group.agent_name || ""}`}>
        <span>{usageRoleLabel(group, t)}</span>
        <span>{renderValues(group)}</span>
      </li>)}
      {latest && (usage.recorded_call_count || 0) > 1 && <li className="message-run-usage-latest">
        <span>{t("chat.usageLatestCall", { agent: latest.agent_role === "child" ? latest.agent_name || t("chat.usageChildAgent") : latest.agent_role === "other" ? latest.agent_name || t("chat.usageOtherAgent") : latest.agent_role === "parent" ? t("chat.usageMainAgent") : t("chat.usageUnassigned") })}</span>
        <span>{renderValues(latest)}</span>
      </li>}
    </ul>
  </details>;
}

function trimLeadingBlankLines(content: string) {
  return content.replace(/^(?:[ \t]*\r?\n)+/, "");
}

const THINKING_BLOCK = /<think(?:ing)?\b[^>]*>[\s\S]*?<\/think(?:ing)?>/gi;
const INTERNAL_ATTACHMENT_MARKERS = new RegExp(`\\[\\[(?:${ATTACHMENT_MARKER_PREFIX}|${LEGACY_ATTACHMENT_MARKER_PREFIX}):[0-9a-f-]{36}\\]\\]`, "gi");

function stripThinkingBlocks(content: string) {
  return content.replace(THINKING_BLOCK, "").trim();
}

export function visibleUserMessageContent(content: string) {
  return content.replace(INTERNAL_ATTACHMENT_MARKERS, "").trim();
}

function isToolPayload(value: unknown): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  if (Array.isArray(record.entries) && typeof record.path === "string" && typeof record.truncated === "boolean") return true;
  if ("tool_calls" in record || "tool_call" in record || "tool_result" in record) return true;
  if (typeof record.name === "string" && ("args" in record || "arguments" in record)) return true;
  return false;
}

function visibleAssistantContent(content: string) {
  const candidate = content.trimStart();
  if (!candidate.startsWith("{")) return trimLeadingBlankLines(stripThinkingBlocks(content));
  try {
    const parsed: unknown = JSON.parse(candidate);
    if (isToolPayload(parsed)) return "";
    if (!parsed || typeof parsed !== "object" || !Array.isArray((parsed as { steps?: unknown }).steps)) return trimLeadingBlankLines(content);
    const output = (parsed as { steps: unknown[] }).steps.find((step): step is { kind: "output"; value: string } => (
      Boolean(step) && typeof step === "object" && (step as { kind?: unknown }).kind === "output" && typeof (step as { value?: unknown }).value === "string"
    ));
    return trimLeadingBlankLines(stripThinkingBlocks(output?.value || ""));
  } catch {
    // Streaming structured envelopes are incomplete until the final chunk arrives.
    return stripThinkingBlocks(content).startsWith("{") ? "" : trimLeadingBlankLines(stripThinkingBlocks(content));
  }
}

export function visibleStreamingEnvelopeContent(content: string) {
  const outputStep = /"kind"\s*:\s*"output"[\s\S]*?"value"\s*:\s*"/.exec(content);
  if (!outputStep) return "";
  const start = outputStep.index + outputStep[0].length;
  let value = "";
  for (let index = start; index < content.length; index += 1) {
    const character = content[index];
    if (character === '"') break;
    if (character !== "\\") {
      value += character;
      continue;
    }
    const escape = content[index + 1];
    if (escape === undefined) break;
    const escapedCharacters: Record<string, string> = {
      '"': '"',
      "\\": "\\",
      "/": "/",
      b: "\b",
      f: "\f",
      n: "\n",
      r: "\r",
      t: "\t",
    };
    if (escape in escapedCharacters) {
      value += escapedCharacters[escape];
      index += 1;
      continue;
    }
    if (escape === "u") {
      const hex = content.slice(index + 2, index + 6);
      if (hex.length < 4 || !/^[\da-f]{4}$/i.test(hex)) break;
      value += String.fromCharCode(Number.parseInt(hex, 16));
      index += 5;
      continue;
    }
    break;
  }
  return trimLeadingBlankLines(stripThinkingBlocks(value));
}

export function visibleAssistantMessageContent(message: Message) {
  return message.state === "streaming"
    ? visibleStreamingEnvelopeContent(message.content) || visibleAssistantContent(message.content)
    : visibleAssistantContent(message.content);
}

export const AssistantMessageMarkdown = memo(function AssistantMessageMarkdown({ content, streaming = false, onOpenReference }: {
  content: string;
  streaming?: boolean;
  onOpenReference?: OpenChatReference;
}) {
  const { t } = useI18n();
  const referenceLabel = useCallback((value: string) => t("chat.openReference", { value }), [t]);
  const imageLabel = useCallback((value: string) => t("chat.openImage", { value }), [t]);

  return <ChatMarkdown content={content} streaming={streaming} onOpenReference={onOpenReference} referenceLabel={referenceLabel} imageLabel={imageLabel} copyLabel={t("chat.copyCode")} copiedLabel={t("chat.copiedCode")} />;
});

function messageTimestamp(message: Message) {
  if (message.role === "assistant") {
    return message.state === "streaming" ? null : message.completed_at || message.created_at;
  }
  return message.role === "user" ? message.created_at : null;
}

function formatMessageTimestamp(timestamp: string) {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return timestamp;
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function imProviderLabel(provider: NonNullable<Message["source"]>["provider"], t: ReturnType<typeof useI18n>["t"]) {
  return t(provider === "feishu" ? "chat.imProviderFeishu" : provider === "dingtalk" ? "chat.imProviderDingtalk" : "chat.imProviderWecom");
}

function imSubjectName(source: NonNullable<Message["source"]>, t: ReturnType<typeof useI18n>["t"]) {
  let name = (source.subject_type === "group"
    ? source.subject_name || source.display_name || source.subject_id
    : source.sender_name || source.sender_id || source.display_name || source.subject_id).trim();
  const providerNames = [
    imProviderLabel(source.provider, t),
    source.provider === "feishu" ? "飞书" : source.provider === "dingtalk" ? "钉钉" : "企业微信",
  ];
  for (const provider of providerNames) {
    const escaped = provider.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    name = name.replace(new RegExp(`^${escaped}(?:群聊|群|私聊)?(?:\\s*·\\s*|\\s+)`), "");
  }
  return name || source.subject_id;
}

function imSourceLabel(source: NonNullable<Message["source"]>, t: ReturnType<typeof useI18n>["t"]) {
  const subjectLabel = t(source.subject_type === "group" ? "chat.imSubjectGroup" : "chat.imSubjectDirect");
  return [imProviderLabel(source.provider, t), imSubjectName(source, t), subjectLabel, source.channel_name].filter(Boolean).join(" · ");
}

/**
 * Memoized alongside its markdown body: a conversation re-render (streaming delta, theme
 * switch, state flip) must only redo the rows whose data actually changed.
 */
export const MessageView = memo(function MessageView({ message, projectId, conversationId, onPreviewImage, onAttachmentDeleted, onOpenReference, runUsage, editable = false, editing = false, hideAssistantBody = false, onStartEdit, onCancelEdit, onSubmitEdit }: { message: Message; projectId?: string | null; conversationId?: string; onPreviewImage?: (attachment: MessageAttachment) => void; onAttachmentDeleted?: (attachmentId: string) => void; onOpenReference?: OpenChatReference; runUsage?: RunUsageSummary | null; editable?: boolean; editing?: boolean; hideAssistantBody?: boolean; onStartEdit?: () => void; onCancelEdit?: () => void; onSubmitEdit?: (content: string) => Promise<void> }) {
  const { t, formatDateTime } = useI18n();
  // Stable label callbacks: the markdown body is memoized, so unstable props would force
  // every message in the conversation to re-parse on each unrelated render.
  const referenceLabel = useCallback((value: string) => t("chat.openReference", { value }), [t]);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [exportFeedback, setExportFeedback] = useState("");
  const [exporting, setExporting] = useState(false);
  const [editDraft, setEditDraft] = useState("");
  const [submittingEdit, setSubmittingEdit] = useState(false);
  const messageRef = useRef<HTMLElement>(null);
  if (message.role === "system") {
    return <article className="message system" role="status"><div className="message-content">{message.content}</div></article>;
  }

  const assistant = message.role === "assistant";
  const sourceLabel = !assistant && message.source
    ? imSourceLabel(message.source, t)
    : null;
  const content = assistant ? visibleAssistantMessageContent(message) : visibleUserMessageContent(message.content);
  const renderedContent = assistant && hideAssistantBody ? "" : content;
  const timestamp = messageTimestamp(message);
  const hasAttachments = Boolean(message.attachments?.length);
  const timelineOwnedAssistantReply = assistant && hideAssistantBody;
  const messageClassName = [
    "message",
    message.role,
    timelineOwnedAssistantReply ? "message-timeline-reply-meta" : "",
    timelineOwnedAssistantReply && !hasAttachments ? "is-meta-only" : "",
  ].filter(Boolean).join(" ");
  const copied = copiedMessageId === message.id;
  // A finished turn can legitimately carry no visible text: a persisted tool payload, a
  // thinking-only reply, or an envelope with no output step. Rendering it would leave a
  // speaker line with a bot icon attached to nothing, so the row is dropped entirely.
  if (assistant && !content && !message.attachments?.length && message.state !== "streaming") return null;
  // The RunTimeline already owns this assistant body. Avoid leaving an empty shell
  // beneath it while streaming, while retaining completed-message actions and attachments.
  if (timelineOwnedAssistantReply && !hasAttachments && !timestamp) return null;

  async function copyMessage() {
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopiedMessageId(message.id);
      window.setTimeout(() => setCopiedMessageId((current) => current === message.id ? null : current), 2_000);
    } catch {
      // Clipboard access can be unavailable in an embedded or non-secure surface.
    }
  }

  async function exportMessage(kind: "png" | "md") {
    if (!projectId || exporting) return;
    setExporting(true);
    try {
      let data: Blob;
      if (kind === "png") {
        const contentElement = messageRef.current?.querySelector<HTMLElement>(".message-content");
        if (!contentElement) throw new Error("Message content is unavailable");
        const backgroundColor = getComputedStyle(document.documentElement).getPropertyValue("--surface").trim() || "#ffffff";
        const pngDataUrl = await toPng(contentElement, { backgroundColor, pixelRatio: 2, style: { boxSizing: "border-box", padding: "24px" } });
        const response = await fetch(pngDataUrl);
        data = await response.blob();
      } else {
        data = new Blob([content], { type: "text/markdown;charset=utf-8" });
      }
      const saved = await api.saveMessageExport(projectId, message.id, kind, data);
      onOpenReference?.({ kind: "path", value: saved.path });
      setExportFeedback(t("chat.messageExported"));
    } catch {
      setExportFeedback(t("chat.messageExportFailed"));
    } finally {
      setExporting(false);
    }
    window.setTimeout(() => setExportFeedback(""), 3_000);
  }

  function startEdit() {
    setEditDraft(content);
    onStartEdit?.();
  }

  async function submitEdit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const nextContent = editDraft.trim();
    if (!nextContent || submittingEdit || !onSubmitEdit) return;
    setSubmittingEdit(true);
    try {
      await onSubmitEdit(nextContent);
    } finally {
      setSubmittingEdit(false);
    }
  }

  return (
    <article ref={messageRef} className={messageClassName} data-message-id={message.id} aria-label={timelineOwnedAssistantReply ? t("chat.assistant") : undefined} tabIndex={-1}>
      {!timelineOwnedAssistantReply && <div className="message-role">
        {assistant ? <Bot size={15} strokeWidth={1.8} aria-hidden="true" /> : <User size={15} strokeWidth={1.8} aria-hidden="true" />}
        <span className="message-role-label">{assistant ? t("chat.assistant") : t("chat.you")}</span>
        {sourceLabel && <span className="message-source-label">{sourceLabel}</span>}
      </div>}
      <div className="message-content">
        {editing
          ? <form className="message-inline-editor" onSubmit={submitEdit}>
            <textarea value={editDraft} onChange={(event) => setEditDraft(event.target.value)} aria-label={t("chat.editMessage")} autoFocus disabled={submittingEdit} rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
            <div className="message-inline-editor-actions">
              <button type="button" onClick={onCancelEdit} disabled={submittingEdit} title={t("chat.cancelEditMessage")} aria-label={t("chat.cancelEditMessage")}><X size={15} aria-hidden="true" /></button>
              <button type="submit" disabled={!editDraft.trim() || submittingEdit} title={submittingEdit ? t("chat.sendingEditedMessage") : t("chat.sendEditedMessage")} aria-label={submittingEdit ? t("chat.sendingEditedMessage") : t("chat.sendEditedMessage")}><Check size={15} aria-hidden="true" /></button>
            </div>
          </form>
          : renderedContent
            ? assistant
              ? <AssistantMessageMarkdown content={renderedContent} streaming={message.state === "streaming"} onOpenReference={onOpenReference} />
              : <ChatLinkedText content={renderedContent} onOpenReference={onOpenReference} referenceLabel={referenceLabel} />
            : message.state === "streaming" && !hideAssistantBody ? <span className="typing">{t("chat.thinking")}</span> : null}
        <MessageAttachments attachments={message.attachments || []} onOpen={onPreviewImage} conversationId={conversationId} onDeleted={onAttachmentDeleted} />
      </div>
      {timestamp && <div className="message-meta">
        <div className="message-meta-actions">
          <time className="message-timestamp" dateTime={timestamp}>{formatDateTime(timestamp, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })}</time>
          {!editing && content && <button type="button" className="message-copy" onClick={() => void copyMessage()} title={copied ? t("chat.copiedMessage") : t("chat.copyMessage")} aria-label={copied ? t("chat.copiedMessage") : t("chat.copyMessage")}>
            {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
          </button>}
          {!editing && assistant && content && projectId && <>
            <button type="button" className="message-export" onClick={() => void exportMessage("png")} title={t("chat.saveMessageImage")} aria-label={t("chat.saveMessageImage")} disabled={exporting}><Image size={14} aria-hidden="true" /></button>
            <button type="button" className="message-export" onClick={() => void exportMessage("md")} title={t("chat.saveMessageMarkdown")} aria-label={t("chat.saveMessageMarkdown")} disabled={exporting}><FileText size={14} aria-hidden="true" /></button>
            {exportFeedback && <span className="message-export-feedback" role="status" aria-live="polite">{exportFeedback}</span>}
          </>}
          {!editing && editable && content && <button type="button" className="message-edit" onClick={startEdit} title={t("chat.editMessage")} aria-label={t("chat.editMessage")}>
            <Pencil size={14} aria-hidden="true" />
          </button>}
        </div>
        {!editing && assistant && content && runUsage && <RunUsageView usage={runUsage} />}
      </div>}
    </article>
  );
});
