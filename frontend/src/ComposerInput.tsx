import type { ClipboardEvent, KeyboardEvent, RefObject } from "react";
import { Bot, FileAudio, FileText, FileVideo, Image as ImageIcon, X } from "lucide-react";
import { api, type MessageAttachment } from "./api";
import { useI18n } from "./i18n";
import { withRealtimeSpeechPreview } from "./realtime-speech-preview";

type ComposerInputProps = {
  draft: string;
  realtimePreview: string;
  realtimeActive: boolean;
  archived: boolean;
  runActive: boolean;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  onDraftChange: (value: string) => void;
  onPaste: (event: ClipboardEvent<HTMLTextAreaElement>) => void;
  onHistoryNavigate?: (event: KeyboardEvent<HTMLTextAreaElement>) => boolean;
  delegateMentionCandidates: string[];
  onCompleteDelegateMention: (agentName: string) => void;
  pendingImageAttachments: MessageAttachment[];
  pendingDraftFiles: File[];
  attachmentUploadCount: number;
  attachmentError: string | null;
  onRemoveImage: (attachment: MessageAttachment) => void;
  onRemoveDraftFile: (file: File) => void;
};

export function ComposerInput({ draft, realtimePreview, realtimeActive, archived, runActive, textareaRef, onDraftChange, onPaste, onHistoryNavigate, delegateMentionCandidates, onCompleteDelegateMention, pendingImageAttachments, pendingDraftFiles, attachmentUploadCount, attachmentError, onRemoveImage, onRemoveDraftFile }: ComposerInputProps) {
  const { t } = useI18n();
  const visibleDraft = withRealtimeSpeechPreview(draft, realtimePreview);
  return <>
    <textarea ref={textareaRef} value={visibleDraft} onChange={(event) => onDraftChange(event.target.value)} onPaste={onPaste} placeholder={archived ? t("chat.restoreToContinue") : runActive ? t("chat.queueReply") : t("chat.askProjectVoice")} title={t("chat.realtimeVoiceShortcutHint")} disabled={archived} readOnly={realtimeActive} rows={1} onKeyDown={(event) => { if (event.key === "Escape" && delegateMentionCandidates.length > 0) { event.preventDefault(); onDraftChange(draft.replace(/(?:^|\s)@[a-z0-9-]*$/i, (match) => match.startsWith(" ") ? " " : "")); return; } if (onHistoryNavigate?.(event)) return; if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
    {delegateMentionCandidates.length > 0 && <div className="composer-delegate-mention-menu" role="listbox" aria-label={t("chat.explicitDelegate")}>
      {delegateMentionCandidates.map((agentName) => <button type="button" key={agentName} role="option" aria-selected={false} onMouseDown={(event) => event.preventDefault()} onClick={() => onCompleteDelegateMention(agentName)}>
        <Bot size={16} aria-hidden="true" />
        <span>@{agentName}</span>
        <small>{t("chat.explicitDelegate")}</small>
      </button>)}
    </div>}
    {(pendingImageAttachments.length > 0 || pendingDraftFiles.length > 0 || attachmentUploadCount > 0 || attachmentError) && <div className="composer-image-attachments" aria-live="polite">
      {pendingImageAttachments.map((attachment) => <div className="composer-image-attachment" key={attachment.id}>
        {attachment.kind === "image" || !attachment.kind
          ? <img src={api.attachmentBlobUrl(attachment.id)} alt={attachment.original_name} />
          : attachment.kind === "audio"
            ? <FileAudio size={20} data-testid="composer-audio-icon" aria-hidden="true" />
            : attachment.kind === "video"
              ? <FileVideo size={20} data-testid="composer-video-icon" aria-hidden="true" />
              : <FileText size={20} aria-hidden="true" />}
        <span title={attachment.original_name}>{attachment.original_name}</span>
        <button type="button" onClick={() => onRemoveImage(attachment)} title={t("chat.removeAttachment", { name: attachment.original_name })} aria-label={t("chat.removeAttachment", { name: attachment.original_name })}><X size={13} /></button>
      </div>)}
      {pendingDraftFiles.map((file, index) => <div className="composer-image-attachment" key={`${file.name}-${index}`}>
        {file.type.startsWith("image/") ? <ImageIcon size={20} aria-hidden="true" />
          : /\.(?:aac|flac|m4a|mp3|oga|ogg|opus|wav|weba)$/i.test(file.name) ? <FileAudio size={20} aria-hidden="true" />
            : /\.(?:avi|mkv|mov|mp4|mpeg|mpg|webm)$/i.test(file.name) ? <FileVideo size={20} aria-hidden="true" />
              : <FileText size={20} aria-hidden="true" />}
        <span title={file.name}>{file.name}</span>
        <button type="button" onClick={() => onRemoveDraftFile(file)} title={t("chat.removeAttachment", { name: file.name })} aria-label={t("chat.removeAttachment", { name: file.name })}><X size={13} /></button>
      </div>)}
      {attachmentUploadCount > 0 && <span className="composer-image-uploading">{t("chat.addingImage")}</span>}
      {attachmentError && <span className="composer-image-error" role="alert">{attachmentError}</span>}
    </div>}
  </>;
}
