import type { ClipboardEvent, KeyboardEvent, RefObject } from "react";
import { Bot, FileAudio, FileText, FileVideo, X } from "lucide-react";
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
  attachmentUploadCount: number;
  attachmentError: string | null;
  onRemoveImage: (attachment: MessageAttachment) => void;
};

export function ComposerInput({ draft, realtimePreview, realtimeActive, archived, runActive, textareaRef, onDraftChange, onPaste, onHistoryNavigate, delegateMentionCandidates, onCompleteDelegateMention, pendingImageAttachments, attachmentUploadCount, attachmentError, onRemoveImage }: ComposerInputProps) {
  const { t } = useI18n();
  const visibleDraft = withRealtimeSpeechPreview(draft, realtimePreview);
  return <>
    <textarea ref={textareaRef} value={visibleDraft} onChange={(event) => onDraftChange(event.target.value)} onPaste={onPaste} placeholder={archived ? t("chat.restoreToContinue") : runActive ? t("chat.queueReply") : t("chat.askProject")} title={t("chat.realtimeVoiceShortcutHint")} disabled={archived} readOnly={realtimeActive} rows={1} onKeyDown={(event) => { if (onHistoryNavigate?.(event)) return; if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
    {delegateMentionCandidates.length > 0 && <div className="composer-delegate-mention-menu" role="listbox" aria-label={t("chat.explicitDelegate")}>
      {delegateMentionCandidates.map((agentName) => <button type="button" key={agentName} role="option" aria-selected={false} onMouseDown={(event) => event.preventDefault()} onClick={() => onCompleteDelegateMention(agentName)}>
        <Bot size={16} aria-hidden="true" />
        <span>@{agentName}</span>
        <small>{t("chat.explicitDelegate")}</small>
      </button>)}
    </div>}
    {(pendingImageAttachments.length > 0 || attachmentUploadCount > 0 || attachmentError) && <div className="composer-image-attachments" aria-live="polite">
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
      {attachmentUploadCount > 0 && <span className="composer-image-uploading">{t("chat.addingImage")}</span>}
      {attachmentError && <span className="composer-image-error" role="alert">{attachmentError}</span>}
    </div>}
  </>;
}
