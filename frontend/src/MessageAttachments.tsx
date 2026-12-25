import { FileText, LoaderCircle, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, type MessageAttachment } from "./api";
import { useI18n } from "./i18n";
import { useAttachmentImageSource } from "./useAttachmentImageSource";
import { useAttachmentMediaSource } from "./useAttachmentMediaSource";
import { ConfirmDialog } from "./DeleteDialog";
import "./MessageAttachments.css";

const TEXT_ATTACHMENT_MEDIA_TYPES = new Set([
  "text/plain", "text/markdown", "text/csv", "application/json", "text/html", "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation",
]);

export function formatAttachmentSize(byteSize: number) {
  if (byteSize < 1024) return `${byteSize} B`;
  if (byteSize < 1024 * 1024) return `${(byteSize / 1024).toFixed(1)} KB`;
  return `${(byteSize / (1024 * 1024)).toFixed(1)} MB`;
}

/** Shared attachment cards and media players for Web and mobile messages. */
export function MessageAttachments({ attachments, onOpen, conversationId, onDeleted }: { attachments: MessageAttachment[]; onOpen?: (attachment: MessageAttachment) => void; conversationId?: string; onDeleted?: (attachmentId: string) => void }) {
  const { t } = useI18n();
  const [removedIds, setRemovedIds] = useState<Set<string>>(() => new Set());
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<MessageAttachment | null>(null);
  const [deleteError, setDeleteError] = useState(false);
  if (!attachments.length) return null;
  const visibleAttachments = attachments.filter((attachment) => !removedIds.has(attachment.id));
  if (!visibleAttachments.length) return null;

  async function removeAttachment() {
    if (!conversationId || !pendingDelete || deletingId) return;
    const attachment = pendingDelete;
    setDeletingId(attachment.id);
    setDeleteError(false);
    try {
      await api.deleteAttachment(conversationId, attachment.id);
      setRemovedIds((current) => new Set(current).add(attachment.id));
      onDeleted?.(attachment.id);
      setPendingDelete(null);
    } catch {
      setDeleteError(true);
      setPendingDelete(null);
    } finally {
      setDeletingId(null);
    }
  }

  return <div className="message-image-attachments">
    {visibleAttachments.map((attachment) => {
      const kind = attachment.kind || (attachment.media_type.startsWith("image/") ? "image" : attachment.media_type.startsWith("audio/") ? "audio" : attachment.media_type.startsWith("video/") ? "video" : "file");
      return <div className="message-attachment-card" key={attachment.id}>
        <MessageAttachmentCard attachment={attachment} kind={kind} onOpen={onOpen} />
        {conversationId && <button
          type="button"
          className="message-attachment-delete"
          disabled={deletingId !== null}
          onClick={() => setPendingDelete(attachment)}
          title={t("chat.deleteAttachment", { name: attachment.original_name })}
          aria-label={t("chat.deleteAttachment", { name: attachment.original_name })}
        >{deletingId === attachment.id ? <LoaderCircle size={14} className="spin" aria-hidden="true" /> : <Trash2 size={14} aria-hidden="true" />}</button>}
      </div>;
    })}
    {deleteError && <span className="message-attachment-delete-error" role="alert">{t("chat.deleteAttachmentFailed")}</span>}
    {pendingDelete && <ConfirmDialog
      title={t("chat.deleteAttachmentTitle")}
      description={t("chat.confirmDeleteAttachment", { name: pendingDelete.original_name })}
      confirmLabel={t("common.delete")}
      confirming={deletingId !== null}
      onCancel={() => { if (!deletingId) setPendingDelete(null); }}
      onConfirm={() => void removeAttachment()}
    />}
  </div>;
}

function MessageAttachmentCard({ attachment, kind, onOpen }: { attachment: MessageAttachment; kind: NonNullable<MessageAttachment["kind"]>; onOpen?: (attachment: MessageAttachment) => void }) {
  const { t } = useI18n();
  const { source, failed, onError } = useAttachmentImageSource(attachment.id, kind === "image");
  const media = kind === "audio" || kind === "video";
  const mediaSource = useAttachmentMediaSource(attachment.id, attachment.original_name, media);
  if (media && mediaSource.failed) return <p className="message-media-attachment-error" role="alert">{t("chat.attachmentUnavailable", { name: attachment.original_name })}</p>;
  if (media && !mediaSource.source) return <p className="message-media-attachment-status" role="status">{t("mobile.loading")}</p>;
  if (kind === "audio") return <div className="message-media-attachment"><audio className="message-audio-attachment" controls preload="none" src={mediaSource.source ?? undefined} aria-label={attachment.original_name} onError={mediaSource.onError} /><small>{attachment.original_name}</small></div>;
  if (kind === "video") return <div className="message-media-attachment"><video className="message-video-attachment" controls preload="metadata" src={mediaSource.source ?? undefined} aria-label={attachment.original_name} onError={mediaSource.onError} /><small>{attachment.original_name}</small></div>;
  const file = kind === "file";
  const unavailable = !file && failed;
  const label = t(file ? "chat.openAttachment" : unavailable ? "chat.attachmentUnavailable" : "chat.previewAttachment", { name: attachment.original_name });
  return <button type="button" className={`message-attachment-open${file ? " message-file-attachment" : ""}`} disabled={unavailable} onClick={() => onOpen?.(attachment)} title={label} aria-label={label}>
    {file ? <><FileText size={22} aria-hidden="true" /><strong>{attachment.original_name}</strong><span>{t(TEXT_ATTACHMENT_MEDIA_TYPES.has(attachment.media_type) ? "chat.aiCanReadFile" : "chat.aiCannotReadFile")}</span><small>{formatAttachmentSize(attachment.byte_size)}</small></>
      : unavailable ? <span className="message-image-attachment-unavailable">{t("chat.attachmentDataUnavailable")}</span>
      : source ? <img src={source} alt={attachment.original_name} onError={onError} />
      : <span className="message-image-attachment-unavailable">{t("mobile.loading")}</span>}
  </button>;
}
