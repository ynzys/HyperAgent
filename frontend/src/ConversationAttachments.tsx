import { useId, useMemo, useState } from "react";
import { ArrowLeft, ChevronLeft, ChevronRight, FileDown, FileText, ImageOff, LoaderCircle, Music2, Trash2, Video, X } from "lucide-react";
import { api, type Detail, type MessageAttachment } from "./api";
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
export function ConversationAttachments({ detail, onClose, onLocate, attachmentIds, onChoose, onDeleted, onSavedToProject }: { detail: Detail; onClose: () => void; onLocate: (messageId: string) => void; attachmentIds?: string[]; onChoose?: (attachment: MessageAttachment) => void; onDeleted?: (attachmentId: string) => void; onSavedToProject?: (path: string) => void }) {
  const { t, formatDateTime } = useI18n();
  const titleId = useId();
  const [removedIds, setRemovedIds] = useState<Set<string>>(() => new Set());
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<ConversationAttachmentEntry | null>(null);
  const [deleteError, setDeleteError] = useState(false);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [saveResult, setSaveResult] = useState<boolean | null>(null);
  const entries = useMemo(() => {
    const attachments = conversationAttachmentEntries(detail);
    const visible = attachments.filter(({ attachment }) => !removedIds.has(attachment.id));
    return attachmentIds ? visible.filter(({ attachment }) => attachmentIds.includes(attachment.id)) : visible;
  }, [detail.messages, attachmentIds, removedIds]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedIndex = entries.findIndex((entry) => entry.attachment.id === selectedId);
  const selected = entries[selectedIndex];

  async function deleteAttachment() {
    if (deletingId || !pendingDelete) return;
    const entry = pendingDelete;
    setDeletingId(entry.attachment.id);
    setDeleteError(false);
    try {
      await api.deleteAttachment(detail.conversation.id, entry.attachment.id);
      setRemovedIds((current) => new Set(current).add(entry.attachment.id));
      setSelectedId((current) => current === entry.attachment.id ? null : current);
      onDeleted?.(entry.attachment.id);
      setPendingDelete(null);
    } catch {
      setDeleteError(true);
      setPendingDelete(null);
    } finally {
      setDeletingId(null);
    }
  }

  async function saveAttachmentToProject(attachment: MessageAttachment) {
    if (savingId) return;
    setSavingId(attachment.id);
    setSaveResult(null);
    try {
      const saved = await api.copyAttachmentToProject(detail.conversation.project_id, detail.conversation.id, attachment.id, attachment.original_name, attachment.media_type);
      setSaveResult(true);
      onSavedToProject?.(saved.path);
    } catch {
      setSaveResult(false);
    } finally {
      setSavingId(null);
    }
  }

  const deletingAttachment = pendingDelete?.attachment;
  return <ModalShell key={deletingAttachment ? "confirm-delete" : "attachments"} className={deletingAttachment ? "conversation-confirmation" : "conversation-attachments-dialog"} role={deletingAttachment ? "alertdialog" : "dialog"} labelledBy={deletingAttachment ? "attachment-delete-title" : titleId} onClose={deletingAttachment ? () => { if (!deletingId) setPendingDelete(null); } : onClose} dismissOnBackdrop={!deletingAttachment}>
    {deletingAttachment ? <>
      <div className="confirmation-heading"><h2 id="attachment-delete-title">{t("chat.deleteAttachmentTitle")}</h2></div>
      <p>{t("chat.confirmDeleteAttachment", { name: deletingAttachment.original_name })}</p>
      <footer>
        <button type="button" onClick={() => setPendingDelete(null)} disabled={deletingId !== null}>{t("common.cancel")}</button>
        <button type="button" className="danger" onClick={() => void deleteAttachment()} disabled={deletingId !== null}>{deletingId ? t("common.saving") : t("common.delete")}</button>
      </footer>
    </> : <>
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
        <button type="button" className="conversation-attachment-save" disabled={savingId !== null} onClick={() => void saveAttachmentToProject(selected.attachment)} aria-label={t("chat.saveAttachmentToProject", { name: selected.attachment.original_name })}>
          {savingId === selected.attachment.id ? <LoaderCircle size={16} className="spin" aria-hidden="true" /> : <FileDown size={16} aria-hidden="true" />}{t("chat.saveAttachmentToProjectAction")}
        </button>
        <button type="button" className="conversation-attachment-delete" disabled={deletingId !== null} onClick={() => setPendingDelete(selected)} aria-label={t("chat.deleteAttachment", { name: selected.attachment.original_name })}>
          {deletingId === selected.attachment.id ? <LoaderCircle size={16} className="spin" aria-hidden="true" /> : <Trash2 size={16} aria-hidden="true" />}{t("chat.deleteAttachment", { name: selected.attachment.original_name })}
        </button>
      </footer>
    </> : <div className="conversation-attachments-list">
      {!entries.length && <p role="status">{t("chat.noConversationAttachments")}</p>}
      {entries.map(({ attachment, messageId }) => <div className="conversation-attachment-row" key={attachment.id}>
        <button type="button" className="conversation-attachment-open" onClick={() => onChoose ? onChoose(attachment) : setSelectedId(attachment.id)} aria-label={t("chat.previewAttachment", { name: attachment.original_name })}>
          <AttachmentThumbnail attachment={attachment} /><span className="conversation-attachment-summary"><strong>{attachment.original_name}</strong><small>{attachment.media_type} · {formatAttachmentSize(attachment.byte_size)} · <time dateTime={attachment.created_at}>{formatDateTime(attachment.created_at, { dateStyle: "short", timeStyle: "short" })}</time></small></span>
        </button>
        <button type="button" className="conversation-attachment-locate" onClick={() => onLocate(messageId)} aria-label={t("chat.locateNamedAttachment", { name: attachment.original_name })}>{t("chat.locateAttachmentMessage")}</button>
        <button type="button" className="conversation-attachment-save" disabled={savingId !== null} onClick={() => void saveAttachmentToProject(attachment)} aria-label={t("chat.saveAttachmentToProject", { name: attachment.original_name })} title={t("chat.saveAttachmentToProject", { name: attachment.original_name })}>
          {savingId === attachment.id ? <LoaderCircle size={16} className="spin" aria-hidden="true" /> : <FileDown size={16} aria-hidden="true" />}
        </button>
        <button type="button" className="conversation-attachment-delete" disabled={deletingId !== null} onClick={() => setPendingDelete({ attachment, messageId })} aria-label={t("chat.deleteAttachment", { name: attachment.original_name })} title={t("chat.deleteAttachment", { name: attachment.original_name })}>
          {deletingId === attachment.id ? <LoaderCircle size={16} className="spin" aria-hidden="true" /> : <Trash2 size={16} aria-hidden="true" />}
        </button>
      </div>)}
    </div>}
    {saveResult !== null && <p className={saveResult ? "conversation-attachment-save-status" : "conversation-attachment-delete-error"} role="status">{t(saveResult ? "chat.saveAttachmentToProjectSuccess" : "chat.saveAttachmentToProjectFailed")}</p>}
    {deleteError && <p className="conversation-attachment-delete-error" role="alert">{t("chat.deleteAttachmentFailed")}</p>}
    </>}
  </ModalShell>;
}
