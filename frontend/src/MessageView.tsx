import { ATTACHMENT_MARKER_PREFIX, LEGACY_ATTACHMENT_MARKER_PREFIX } from "./product";
import { Bot, User } from "lucide-react";
import { useState } from "react";
import { api, type Message, type MessageAttachment } from "./api";
import "./MessageView.css";
import { useI18n } from "./i18n";
import { ChatLinkedText, type ChatReference } from "./ChatLinkedText";

function trimLeadingBlankLines(content: string) {
  return content.replace(/^(?:[ \t]*\r?\n)+/, "");
}

const THINKING_BLOCK = /<think(?:ing)?\b[^>]*>[\s\S]*?<\/think(?:ing)?>/gi;
const INTERNAL_ATTACHMENT_MARKERS = new RegExp(`\\[\\[(?:${ATTACHMENT_MARKER_PREFIX}|${LEGACY_ATTACHMENT_MARKER_PREFIX}):[0-9a-f-]{36}\\]\\]`, "gi");

function stripThinkingBlocks(content: string) {
  return content.replace(THINKING_BLOCK, "").trim();
}

function visibleUserContent(content: string) {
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

export function MessageView({ message, onPreviewImage, onOpenReference }: { message: Message; onPreviewImage?: (attachment: MessageAttachment) => void; onOpenReference?: (reference: ChatReference) => void }) {
  const { t, formatDateTime } = useI18n();
  const [unavailableAttachmentIds, setUnavailableAttachmentIds] = useState<Set<string>>(() => new Set());
  if (message.role === "system") {
    return <article className="message system" role="status"><div className="message-content">{message.content}</div></article>;
  }

  const assistant = message.role === "assistant";
  const content = assistant ? visibleAssistantContent(message.content) : visibleUserContent(message.content);
  const timestamp = messageTimestamp(message);
  return (
    <article className={`message ${message.role}`}>
      <div className="message-role">
        {assistant ? <Bot size={15} strokeWidth={1.8} aria-hidden="true" /> : <User size={15} strokeWidth={1.8} aria-hidden="true" />}
        <span className="message-role-label">{assistant ? t("chat.assistant") : t("chat.you")}</span>
      </div>
      <div className="message-content">
        {content ? <ChatLinkedText content={content} onOpenReference={onOpenReference} referenceLabel={(value) => t("chat.openReference", { value })} /> : message.state === "streaming" ? <span className="typing">{t("chat.thinking")}</span> : null}
        {message.attachments && message.attachments.length > 0 && <div className="message-image-attachments">
          {message.attachments.map((attachment) => {
            const unavailable = unavailableAttachmentIds.has(attachment.id);
            return <button type="button" key={attachment.id} disabled={unavailable} onClick={() => onPreviewImage?.(attachment)} title={unavailable ? t("chat.attachmentUnavailable", { name: attachment.original_name }) : t("chat.previewAttachment", { name: attachment.original_name })} aria-label={unavailable ? t("chat.attachmentUnavailable", { name: attachment.original_name }) : t("chat.previewAttachment", { name: attachment.original_name })}>
              {unavailable
                ? <span className="message-image-attachment-unavailable">{t("chat.attachmentDataUnavailable")}</span>
                : <img src={api.attachmentBlobUrl(attachment.id)} alt={attachment.original_name} onError={() => setUnavailableAttachmentIds((current) => current.has(attachment.id) ? current : new Set(current).add(attachment.id))} />}
            </button>;
          })}
        </div>}
      </div>
      {timestamp && <time className="message-timestamp" dateTime={timestamp}>{formatDateTime(timestamp, { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })}</time>}
    </article>
  );
}
