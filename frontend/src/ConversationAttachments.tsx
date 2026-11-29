import { useId, useMemo, useState } from "react";
import { ArrowLeft, ChevronLeft, ChevronRight, FileText, ImageOff, Music2, Video, X } from "lucide-react";
import type { Detail, MessageAttachment } from "./api";
import { AttachmentPreviewContent } from "./AttachmentPreviewContent";
import { formatAttachmentSize } from "./MessageAttachments";
import { ModalShell } from "./Modal";
import { useI18n } from "./i18n";
import { useAttachmentImageSource } from "./useAttachmentImageSource";
import "./ConversationAttachments.css";

export type ConversationAttachmentEntry = { attachment: MessageAttachment; messageId: string };

function AttachmentThumbnail({ attachment }: { attachment: MessageAttachment }) {
  const image = attachment.media_type.startsWith("image/");
  const { source, failed, onError } = useAttachmentImageSource(attachment.id, image);
  if (image && source && !failed) return <img className="conversation-attachment-thumbnail" src={source} alt="" loading="lazy" decoding="async" width={64} height={64} onError={onError} />;
  if (image && !failed) return <span className="conversation-attachment-thumbnail-placeholder" aria-hidden="true" />;
  const Icon = image ? ImageOff : attachment.media_type.startsWith("video/") ? Video : attachment.media_type.startsWith("audio/") ? Music2 : FileText;
  return <span className="conversation-attachment-thumbnail-placeholder" aria-hidden="true"><Icon size={24} /></span>;
}

export function conversationAttachmentEntries(detail: Detail): ConversationAttachmentEntry[] {
  const seen = new Set<string>();
  return detail.messages.flatMap((message) => (message.attachments || []).flatMap((attachment) => {
    if (seen.has(attachment.id)) return [];
    seen.add(attachment.id);
    return [{ attachment, messageId: message.id }];
  })).sort((a, b) => b.attachment.created_at.localeCompare(a.attachment.created_at));
}

export function locateAttachmentMessage(container: HTMLElement | null, messageId: string) {
  const message = [...(container?.querySelectorAll<HTMLElement>("[data-message-id]") || [])].find((node) => node.dataset.messageId === messageId);
  if (!message) return false;
  message.focus({ preventScroll: true });
  message.scrollIntoView?.({ block: "center", behavior: "instant" });
  return true;
}

/** Mount with a conversation key: selection cannot leak into another chat/account. */
export function ConversationAttachments({ detail, onClose, onLocate, attachmentIds, onChoose }: { detail: Detail; onClose: () => void; onLocate: (messageId: string) => void; attachmentIds?: string[]; onChoose?: (attachment: MessageAttachment) => void }) {
  const { t, formatDateTime } = useI18n();
  const titleId = useId();
  const entries = useMemo(() => {
    const attachments = conversationAttachmentEntries(detail);
    return attachmentIds ? attachments.filter(({ attachment }) => attachmentIds.includes(attachment.id)) : attachments;
  }, [detail.messages, attachmentIds]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedIndex = entries.findIndex((entry) => entry.attachment.id === selectedId);
  const selected = entries[selectedIndex];
  return <ModalShell className="conversation-attachments-dialog" labelledBy={titleId} onClose={onClose} dismissOnBackdrop>
    <header>
      {selected && <button type="button" className="attachment-icon-button" aria-label={t("chat.backToAttachments")} onClick={() => setSelectedId(null)}><ArrowLeft size={20} /></button>}
      <h2 id={titleId}>{selected?.attachment.original_name || t("chat.conversationAttachments")}</h2>
      <button type="button" className="attachment-icon-button" aria-label={t("mobile.closePreview")} onClick={onClose}><X size={20} /></button>
    </header>
    {selected ? <>
      <div className="attachment-preview-stage" role="group" aria-label={t("chat.attachmentNavigation")}>
        <button type="button" className="attachment-icon-button attachment-preview-arrow" aria-label={t("chat.previousAttachment")} title={t("chat.previousAttachment")} disabled={selectedIndex <= 0} onClick={() => setSelectedId(entries[selectedIndex - 1].attachment.id)}><ChevronLeft size={24} aria-hidden="true" /></button>
        <div className="conversation-attachment-preview" key={selected.attachment.id}><AttachmentPreviewContent attachment={selected.attachment} /></div>
        <button type="button" className="attachment-icon-button attachment-preview-arrow" aria-label={t("chat.nextAttachment")} title={t("chat.nextAttachment")} disabled={selectedIndex >= entries.length - 1} onClick={() => setSelectedId(entries[selectedIndex + 1].attachment.id)}><ChevronRight size={24} aria-hidden="true" /></button>
      </div>
      <footer>
        <span className="attachment-preview-position" role="status" aria-live="polite" aria-label={t("chat.attachmentPosition", { current: selectedIndex + 1, total: entries.length })}>{selectedIndex + 1} / {entries.length}</span>
        <button type="button" onClick={() => onLocate(selected.messageId)}>{t("chat.locateAttachmentMessage")}</button>
      </footer>
    </> : <div className="conversation-attachments-list">
      {!entries.length && <p role="status">{t("chat.noConversationAttachments")}</p>}
      {entries.map(({ attachment, messageId }) => <div className="conversation-attachment-row" key={attachment.id}>
        <button type="button" className="conversation-attachment-open" onClick={() => onChoose ? onChoose(attachment) : setSelectedId(attachment.id)} aria-label={t("chat.previewAttachment", { name: attachment.original_name })}>
          <AttachmentThumbnail attachment={attachment} /><span className="conversation-attachment-summary"><strong>{attachment.original_name}</strong><small>{attachment.media_type} · {formatAttachmentSize(attachment.byte_size)} · <time dateTime={attachment.created_at}>{formatDateTime(attachment.created_at, { dateStyle: "short", timeStyle: "short" })}</time></small></span>
        </button>
        <button type="button" className="conversation-attachment-locate" onClick={() => onLocate(messageId)} aria-label={t("chat.locateNamedAttachment", { name: attachment.original_name })}>{t("chat.locateAttachmentMessage")}</button>
      </div>)}
    </div>}
  </ModalShell>;
}
