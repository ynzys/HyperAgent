import { ATTACHMENT_MARKER_PREFIX, LEGACY_ATTACHMENT_MARKER_PREFIX } from "./product";
import { Bot, Check, Copy, FileText, Pencil, User, X } from "lucide-react";
import { type FormEvent, memo, useCallback, useState } from "react";
import { api, type Message, type MessageAttachment } from "./api";
import "./MessageView.css";
import { useI18n } from "./i18n";
import { ChatLinkedText, type ChatReference } from "./ChatLinkedText";
import { ChatMarkdown } from "./ChatMarkdown";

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
export const MessageView = memo(function MessageView({ message, onPreviewImage, onOpenReference, editable = false, editing = false, onStartEdit, onCancelEdit, onSubmitEdit }: { message: Message; onPreviewImage?: (attachment: MessageAttachment) => void; onOpenReference?: (reference: ChatReference) => void; editable?: boolean; editing?: boolean; onStartEdit?: () => void; onCancelEdit?: () => void; onSubmitEdit?: (content: string) => Promise<void> }) {
  const { t, formatDateTime } = useI18n();
  // Stable label callbacks: the markdown body is memoized, so unstable props would force
  // every message in the conversation to re-parse on each unrelated render.
  const referenceLabel = useCallback((value: string) => t("chat.openReference", { value }), [t]);
  const imageLabel = useCallback((value: string) => t("chat.openImage", { value }), [t]);
  const [unavailableAttachmentIds, setUnavailableAttachmentIds] = useState<Set<string>>(() => new Set());
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [submittingEdit, setSubmittingEdit] = useState(false);
  if (message.role === "system") {
    return <article className="message system" role="status"><div className="message-content">{message.content}</div></article>;
  }

  const assistant = message.role === "assistant";
  const sourceLabel = !assistant && message.source
    ? imSourceLabel(message.source, t)
    : null;
  const content = assistant ? visibleAssistantMessageContent(message) : visibleUserMessageContent(message.content);
  const timestamp = messageTimestamp(message);
  const copied = copiedMessageId === message.id;
  // A finished turn can legitimately carry no visible text: a persisted tool payload, a
  // thinking-only reply, or an envelope with no output step. Rendering it would leave a
  // speaker line with a bot icon attached to nothing, so the row is dropped entirely.
  if (assistant && !content && !message.attachments?.length && message.state !== "streaming") return null;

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
    <article className={`message ${message.role}`}>
      <div className="message-role">
        {assistant ? <Bot size={15} strokeWidth={1.8} aria-hidden="true" /> : <User size={15} strokeWidth={1.8} aria-hidden="true" />}
        <span className="message-role-label">{assistant ? t("chat.assistant") : t("chat.you")}</span>
        {sourceLabel && <span className="message-source-label">{sourceLabel}</span>}
      </div>
      <div className="message-content">
        {editing
          ? <form className="message-inline-editor" onSubmit={submitEdit}>
            <textarea value={editDraft} onChange={(event) => setEditDraft(event.target.value)} aria-label={t("chat.editMessage")} autoFocus disabled={submittingEdit} rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
            <div className="message-inline-editor-actions">
              <button type="button" onClick={onCancelEdit} disabled={submittingEdit} title={t("chat.cancelEditMessage")} aria-label={t("chat.cancelEditMessage")}><X size={15} aria-hidden="true" /></button>
              <button type="submit" disabled={!editDraft.trim() || submittingEdit} title={submittingEdit ? t("chat.sendingEditedMessage") : t("chat.sendEditedMessage")} aria-label={submittingEdit ? t("chat.sendingEditedMessage") : t("chat.sendEditedMessage")}><Check size={15} aria-hidden="true" /></button>
            </div>
          </form>
          : content
            ? assistant
              ? <ChatMarkdown content={content} streaming={message.state === "streaming"} onOpenReference={onOpenReference} referenceLabel={referenceLabel} imageLabel={imageLabel} copyLabel={t("chat.copyCode")} copiedLabel={t("chat.copiedCode")} />
              : <ChatLinkedText content={content} onOpenReference={onOpenReference} referenceLabel={referenceLabel} />
            : message.state === "streaming" ? <span className="typing">{t("chat.thinking")}</span> : null}
        {message.attachments && message.attachments.length > 0 && <div className="message-image-attachments">
          {message.attachments.map((attachment) => {
            const unavailable = unavailableAttachmentIds.has(attachment.id);
            const file = attachment.kind === "file";
            const textReadable = file && TEXT_ATTACHMENT_MEDIA_TYPES.has(attachment.media_type);
            if (attachment.kind === "audio") return <div className="message-media-attachment" key={attachment.id}><audio className="message-audio-attachment" controls preload="none" src={api.attachmentBlobUrl(attachment.id)} aria-label={attachment.original_name} /><small>{attachment.original_name}</small></div>;
            if (attachment.kind === "video") return <div className="message-media-attachment" key={attachment.id}><video className="message-video-attachment" controls preload="metadata" src={api.attachmentBlobUrl(attachment.id)} aria-label={attachment.original_name} /><small>{attachment.original_name}</small></div>;
            return <button type="button" className={file ? "message-file-attachment" : undefined} key={attachment.id} disabled={!file && unavailable} onClick={() => onPreviewImage?.(attachment)} title={file ? t("chat.openAttachment", { name: attachment.original_name }) : unavailable ? t("chat.attachmentUnavailable", { name: attachment.original_name }) : t("chat.previewAttachment", { name: attachment.original_name })} aria-label={file ? t("chat.openAttachment", { name: attachment.original_name }) : unavailable ? t("chat.attachmentUnavailable", { name: attachment.original_name }) : t("chat.previewAttachment", { name: attachment.original_name })}>
              {file
                ? <><FileText size={22} aria-hidden="true" /><strong>{attachment.original_name}</strong><span>{t(textReadable ? "chat.aiCanReadFile" : "chat.aiCannotReadFile")}</span><small>{formatAttachmentSize(attachment.byte_size)}</small></>
                : unavailable
                  ? <span className="message-image-attachment-unavailable">{t("chat.attachmentDataUnavailable")}</span>
                  : <img src={api.attachmentBlobUrl(attachment.id)} alt={attachment.original_name} onError={() => setUnavailableAttachmentIds((current) => current.has(attachment.id) ? current : new Set(current).add(attachment.id))} />}
            </button>;
          })}
        </div>}
      </div>
      {timestamp && <div className="message-meta">
        <time className="message-timestamp" dateTime={timestamp}>{formatDateTime(timestamp, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })}</time>
        {!editing && content && <button type="button" className="message-copy" onClick={() => void copyMessage()} title={copied ? t("chat.copiedMessage") : t("chat.copyMessage")} aria-label={copied ? t("chat.copiedMessage") : t("chat.copyMessage")}>
          {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
        </button>}
        {!editing && editable && content && <button type="button" className="message-edit" onClick={startEdit} title={t("chat.editMessage")} aria-label={t("chat.editMessage")}>
          <Pencil size={14} aria-hidden="true" />
        </button>}
      </div>}
    </article>
  );
});

const TEXT_ATTACHMENT_MEDIA_TYPES = new Set([
  "text/plain",
  "text/markdown",
  "text/csv",
  "application/json",
  "text/html",
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation",
]);

function formatAttachmentSize(byteSize: number) {
  if (byteSize < 1024) return `${byteSize} B`;
  if (byteSize < 1024 * 1024) return `${(byteSize / 1024).toFixed(1)} KB`;
  return `${(byteSize / (1024 * 1024)).toFixed(1)} MB`;
}
