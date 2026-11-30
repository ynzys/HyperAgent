import { FileText } from "lucide-react";
import { api, type MessageAttachment } from "./api";
import { useI18n } from "./i18n";
import { useAttachmentImageSource } from "./useAttachmentImageSource";
import { useAttachmentMediaSource } from "./useAttachmentMediaSource";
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
export function MessageAttachments({ attachments, onOpen }: { attachments: MessageAttachment[]; onOpen?: (attachment: MessageAttachment) => void }) {
  if (!attachments.length) return null;
  return <div className="message-image-attachments">
    {attachments.map((attachment) => {
      const kind = attachment.kind || (attachment.media_type.startsWith("image/") ? "image" : attachment.media_type.startsWith("audio/") ? "audio" : attachment.media_type.startsWith("video/") ? "video" : "file");
      return <MessageAttachmentCard key={attachment.id} attachment={attachment} kind={kind} onOpen={onOpen} />;
    })}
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
  return <button type="button" className={file ? "message-file-attachment" : undefined} disabled={unavailable} onClick={() => onOpen?.(attachment)} title={label} aria-label={label}>
    {file ? <><FileText size={22} aria-hidden="true" /><strong>{attachment.original_name}</strong><span>{t(TEXT_ATTACHMENT_MEDIA_TYPES.has(attachment.media_type) ? "chat.aiCanReadFile" : "chat.aiCannotReadFile")}</span><small>{formatAttachmentSize(attachment.byte_size)}</small></>
      : unavailable ? <span className="message-image-attachment-unavailable">{t("chat.attachmentDataUnavailable")}</span>
      : source ? <img src={source} alt={attachment.original_name} onError={onError} />
      : <span className="message-image-attachment-unavailable">{t("mobile.loading")}</span>}
  </button>;
}
