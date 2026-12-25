import { type ClipboardEvent, type KeyboardEvent, type RefObject, useLayoutEffect, useRef, useState } from "react";
import { Bot, FileAudio, FileText, FileVideo, Image as ImageIcon, X } from "lucide-react";
import { api, type MessageAttachment } from "./api";
import { useI18n } from "./i18n";
import { withRealtimeSpeechPreview } from "./realtime-speech-preview";

export const delegateMentionStart = /(?:^|[\s\p{Script=Han}，。！？、；：（「『【([{,:;!?])@/u;
const delegateMentionAtCursor = new RegExp(delegateMentionStart.source + "([a-z0-9-]*)$", "iu");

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
  delegatedAgents: string[];
  pendingImageAttachments: MessageAttachment[];
  pendingDraftFiles: File[];
  attachmentUploadCount: number;
  attachmentError: string | null;
  onRemoveImage: (attachment: MessageAttachment) => void;
  onRemoveDraftFile: (file: File) => void;
};

export function ComposerInput({ draft, realtimePreview, realtimeActive, archived, runActive, textareaRef, onDraftChange, onPaste, onHistoryNavigate, delegatedAgents, pendingImageAttachments, pendingDraftFiles, attachmentUploadCount, attachmentError, onRemoveImage, onRemoveDraftFile }: ComposerInputProps) {
  const { t } = useI18n();
  const [caret, setCaret] = useState<number | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const [composing, setComposing] = useState(false);
  const completedMention = useRef<{ draft: string; caret: number } | null>(null);
  const visibleDraft = withRealtimeSpeechPreview(draft, realtimePreview);
  const mention = !dismissed && !composing && !archived && !realtimeActive && delegatedAgents.length && caret !== null
    ? delegateMentionAtCursor.exec(draft.slice(0, caret))
    : null;
  const delegateMentionCandidates = mention
    ? delegatedAgents.filter((name) => name.toLowerCase().startsWith(mention[1].toLowerCase()))
    : [];

  function trackSelection(textarea: HTMLTextAreaElement) {
    const nextCaret = textarea.selectionStart === textarea.selectionEnd ? textarea.selectionStart : null;
    if (nextCaret !== caret) setDismissed(false);
    setCaret(nextCaret);
  }

  function completeDelegateMention(agentName: string) {
    if (!mention || caret === null) return;
    const start = caret - mention[1].length - 1;
    const afterCaret = draft.slice(caret);
    const trailingName = /^[a-z0-9-]*/i.exec(afterCaret)?.[0] ?? "";
    const nameAtCaret = mention[1] + trailingName;
    const suffix = mention[1] && agentName.toLowerCase().startsWith(nameAtCaret.toLowerCase())
      ? afterCaret.slice(trailingName.length)
      : afterCaret;
    const replacement = "@" + agentName + (/^\s/.test(suffix) ? "" : " ");
    const nextDraft = draft.slice(0, start) + replacement + suffix;
    completedMention.current = { draft: nextDraft, caret: start + replacement.length };
    setCaret(completedMention.current.caret);
    setDismissed(true);
    onDraftChange(nextDraft);
  }

  useLayoutEffect(() => {
    const completion = completedMention.current;
    if (!completion || completion.draft !== draft) return;
    completedMention.current = null;
    const textarea = textareaRef.current;
    textarea?.focus();
    textarea?.setSelectionRange(completion.caret, completion.caret);
  });

  return <>
    <textarea
      ref={textareaRef}
      value={visibleDraft}
      onChange={(event) => {
        trackSelection(event.currentTarget);
        setDismissed(false);
        onDraftChange(event.currentTarget.value);
      }}
      onFocus={(event) => trackSelection(event.currentTarget)}
      onSelect={(event) => trackSelection(event.currentTarget)}
      onCompositionStart={() => setComposing(true)}
      onCompositionEnd={(event) => { setComposing(false); trackSelection(event.currentTarget); }}
      onPaste={onPaste}
      placeholder={archived ? t("chat.restoreToContinue") : runActive ? t("chat.queueReply") : t("chat.askProjectVoice")}
      title={t("chat.realtimeVoiceShortcutHint")}
      disabled={archived}
      readOnly={realtimeActive}
      rows={1}
      onKeyDown={(event) => {
        if (composing || event.nativeEvent.isComposing) return;
        if (event.key === "Escape" && delegateMentionCandidates.length > 0) {
          event.preventDefault();
          setDismissed(true);
          return;
        }
        if (onHistoryNavigate?.(event)) return;
        if (event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          event.currentTarget.form?.requestSubmit();
        }
      }}
    />
    {delegateMentionCandidates.length > 0 && <div className="composer-delegate-mention-menu" role="listbox" aria-label={t("chat.explicitDelegate")}>
      {delegateMentionCandidates.map((agentName) => <button type="button" key={agentName} role="option" aria-selected={false} onMouseDown={(event) => event.preventDefault()} onClick={() => completeDelegateMention(agentName)}>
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
