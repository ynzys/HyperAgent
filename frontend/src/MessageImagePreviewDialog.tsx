import { useId, useState } from "react";
import { X } from "lucide-react";
import { api, type MessageAttachment } from "./api";
import { AttachmentImageViewer } from "./AttachmentImageViewer";
import { AttachmentPreviewContent } from "./AttachmentPreviewContent";
import { ModalShell } from "./Modal";
import { useI18n } from "./i18n";
import "./MessageImagePreviewDialog.css";

type ProjectImage = { projectId: string; path: string; name: string };

export function MessageImagePreviewDialog({ attachment, projectImage, onClose }: {
  attachment?: MessageAttachment;
  projectImage?: ProjectImage;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const titleId = useId();
  const [projectImageFailed, setProjectImageFailed] = useState(false);
  const name = attachment?.original_name || projectImage?.name || "";

  return <ModalShell className="message-image-preview-dialog" labelledBy={titleId} onClose={onClose} dismissOnBackdrop>
    <header>
      <h2 id={titleId}>{name}</h2>
      <button type="button" aria-label={t("mobile.closePreview")} onClick={onClose}><X size={20} aria-hidden="true" /></button>
    </header>
    <div className="message-image-preview-content">
      {attachment && <AttachmentPreviewContent attachment={attachment} />}
      {projectImage && !projectImageFailed && <AttachmentImageViewer
        url={api.resourceBlobUrl(projectImage.projectId, projectImage.path)}
        name={projectImage.name}
        onError={() => setProjectImageFailed(true)}
      />}
      {projectImageFailed && <p role="alert">{t("preview.imageCouldNotLoad")}</p>}
    </div>
  </ModalShell>;
}
