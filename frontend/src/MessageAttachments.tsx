import { useState } from "react";
import { FileText } from "lucide-react";
import { api, type MessageAttachment } from "./api";
import { useI18n } from "./i18n";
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
  const { t } = useI18n();
  const [unavailableIds, setUnavailableIds] = useState<Set<string>>(() => new Set());
  if (!attachments.length) return null;
  return <div className="message-image-attachments">
    {attachments.map((attachment) => {
      const unavailable = unavailableIds.has(attachment.id);
      const kind = attachment.kind || (attachment.media_type.startsWith("image/") ? "image" : attachment.media_type.startsWith("audio/") ? "audio" : attachment.media_type.startsWith("video/") ? "video" : "file");
      const file = kind === "file";
      if (kind === "audio") return <div className="message-media-attachment" key={attachment.id}><audio className="message-audio-attachment" controls preload="none" src={api.attachmentBlobUrl(attachment.id)} aria-label={attachment.original_name} /><small>{attachment.original_name}</small></div>;
      if (kind === "video") return <div className="message-media-attachment" key={attachment.id}><video className="message-video-attachment" controls preload="metadata" src={api.attachmentBlobUrl(attachment.id)} aria-label={attachment.original_name} /><small>{attachment.original_name}</small></div>;
      const label = t(file ? "chat.openAttachment" : unavailable ? "chat.attachmentUnavailable" : "chat.previewAttachment", { name: attachment.original_name });
      return <button type="button" className={file ? "message-file-attachment" : undefined} key={attachment.id} disabled={!file && unavailable} onClick={() => onOpen?.(attachment)} title={label} aria-label={label}>
        {file ? <><FileText size={22} aria-hidden="true" /><strong>{attachment.original_name}</strong><span>{t(TEXT_ATTACHMENT_MEDIA_TYPES.has(attachment.media_type) ? "chat.aiCanReadFile" : "chat.aiCannotReadFile")}</span><small>{formatAttachmentSize(attachment.byte_size)}</small></>
          : unavailable ? <span className="message-image-attachment-unavailable">{t("chat.attachmentDataUnavailable")}</span>
          : <img src={api.attachmentBlobUrl(attachment.id)} alt={attachment.original_name} onError={() => setUnavailableIds((current) => new Set(current).add(attachment.id))} />}
      </button>;
    })}
  </div>;
}
