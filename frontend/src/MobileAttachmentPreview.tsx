import { X } from "lucide-react";
import type { MessageAttachment } from "./api";
import { AttachmentPreviewContent } from "./AttachmentPreviewContent";
import { formatAttachmentSize } from "./MessageAttachments";
import { ModalShell } from "./Modal";
import { useI18n } from "./i18n";

export function MobileAttachmentPreview({ attachment, onClose }: { attachment: MessageAttachment; onClose: () => void }) {
  const { t } = useI18n();

  return <ModalShell className="mobile-rename-dialog mobile-attachment-preview" labelledBy="mobile-attachment-title" onClose={onClose}>
    <div className="mobile-rename-heading"><h2 id="mobile-attachment-title">{attachment.original_name}</h2><button className="mobile-icon-button" type="button" aria-label={t("mobile.closePreview")} onClick={onClose}><X size={18} /></button></div>
    <p className="mobile-settings-note">{formatAttachmentSize(attachment.byte_size)}</p>
    <AttachmentPreviewContent key={attachment.id} attachment={attachment} />
  </ModalShell>;
}
