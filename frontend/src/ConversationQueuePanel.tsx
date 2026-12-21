import { Check, ChevronDown, ChevronUp, Pencil, Send, Trash2, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { ApiError, api, type QueuedInputDraft } from "./api";
import { useI18n } from "./i18n";
import "./QueuedInputControls.css";

type ConversationQueuePanelProps = {
  conversationId: string;
  stagedDrafts: QueuedInputDraft[];
  queuedMessages?: Array<{ id: string; content: string }>;
  onSending: (id: string) => void;
  onSendFailed: (id: string) => void;
  onChanged: () => Promise<void>;
};

export function ConversationQueuePanel({ conversationId, stagedDrafts, queuedMessages = [], onSending, onSendFailed, onChanged }: ConversationQueuePanelProps) {
  const { t } = useI18n();
  const queueSize = stagedDrafts.length + queuedMessages.length;
  const [expanded, setExpanded] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingContent, setEditingContent] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (queueSize === 0 && !error) return null;
  const visibleItems = expanded ? stagedDrafts : stagedDrafts.slice(0, 1);

  async function saveDraft(draft: QueuedInputDraft) {
    if (!editingContent.trim() || busyId) return;
    setBusyId(draft.id);
    setError(null);
    try {
      await api.updateQueuedInputDraft(conversationId, draft.id, editingContent);
      setEditingId(null);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("chat.queueActionFailed"));
      try {
        await onChanged();
      } catch {
        // Keep the original action error visible when the refresh also fails.
      }
    } finally {
      setBusyId(null);
    }
  }

  async function removeDraft(draft: QueuedInputDraft) {
    if (busyId) return;
    setBusyId(draft.id);
    setError(null);
    try {
      await api.deleteQueuedInputDraft(conversationId, draft.id);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("chat.queueActionFailed"));
      try {
        await onChanged();
      } catch {
        // Keep the original action error visible when the refresh also fails.
      }
    } finally {
      setBusyId(null);
    }
  }

  async function removeQueuedMessage(message: { id: string; content: string }) {
    if (busyId) return;
    setBusyId(message.id);
    setError(null);
    try {
      await api.deleteQueuedMessage(conversationId, message.id);
      await onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("chat.queueActionFailed"));
      try {
        await onChanged();
      } catch {
        // Keep the original action error visible when the refresh also fails.
      }
    } finally {
      setBusyId(null);
    }
  }

  async function sendDraft(draft: QueuedInputDraft) {
    if (busyId) return;
    setBusyId(draft.id);
    setError(null);
    try {
      onSending(draft.id);
      try {
        await api.sendQueuedInputDraft(conversationId, draft.id);
      } catch (cause) {
        onSendFailed(draft.id);
        throw cause;
      }
      await onChanged();
    } catch (cause) {
      const message = cause instanceof ApiError && cause.status === 429 && cause.message === "Service concurrency limit reached"
        ? t("chat.queueConcurrencyLimitReached")
        : cause instanceof Error ? cause.message : t("chat.queueActionFailed");
      setError(message);
      try {
        await onChanged();
      } catch {
        // Keep the original action error visible when the refresh also fails.
      }
    } finally {
      setBusyId(null);
    }
  }

  function beginEdit(id: string, content: string) {
    setEditingId(id);
    setEditingContent(content);
    setError(null);
  }

  function action(label: string, icon: ReactNode, onClick: () => void, disabled = false) {
    return <button className="queue-panel-action" type="button" aria-label={label} title={label} onClick={onClick} disabled={disabled}>{icon}</button>;
  }

  return <section className="conversation-queue-panel" aria-label={t("chat.queuePanelLabel")}>
    {queueSize > 1 && <button
      type="button"
      className="queue-panel-expand"
      aria-expanded={expanded}
      onClick={() => setExpanded((current) => !current)}
    >
      <span>{t(expanded ? "chat.hideQueuedMessages" : "chat.showQueuedMessages", { count: queueSize })}</span>
      {expanded ? <ChevronUp size={15} aria-hidden="true" /> : <ChevronDown size={15} aria-hidden="true" />}
    </button>}
    <div className="queue-panel-items">
      {queuedMessages.map((message) => <div key={message.id} className="queue-panel-item">
        <div className="queue-panel-content">
          <small>{t("chat.queuedRunInput")}</small>
          <span>{message.content || t("chat.queuedMessageHasAttachments")}</span>
        </div>
        <div className="queue-panel-actions">
          {action(t("chat.deleteQueuedMessage"), <Trash2 size={15} aria-hidden="true" />, () => void removeQueuedMessage(message), busyId !== null)}
        </div>
      </div>)}
      {visibleItems.map((draft) => {
        const { id, attachments = [] } = draft;
        const isBusy = busyId !== null;
        const content = draft.payload.content;
        const editing = editingId === id;
        return <div key={id} className="queue-panel-item">
          {editing ? <div className="queue-panel-edit-form">
            <textarea aria-label={t("chat.editQueuedMessage")} value={editingContent} onChange={(event) => setEditingContent(event.target.value)} disabled={isBusy} autoFocus />
            <div className="queue-panel-actions">
              <button className="queue-panel-action" type="button" aria-label={t("chat.saveQueuedMessage")} title={t("chat.saveQueuedMessage")} disabled={isBusy || !editingContent.trim()} onClick={() => void saveDraft(draft)}><Check size={15} aria-hidden="true" /></button>
              {action(t("chat.cancelEditMessage"), <X size={15} aria-hidden="true" />, () => setEditingId(null), isBusy)}
            </div>
          </div> : <>
            <div className="queue-panel-content">
              <span>{content || attachments.map((attachment) => attachment.original_name).join(", ")}</span>
              {attachments.length > 0 && content && <small>{attachments.map((attachment) => attachment.original_name).join(", ")}</small>}
            </div>
            <div className="queue-panel-actions">
              {action(t("chat.editQueuedMessage"), <Pencil size={15} aria-hidden="true" />, () => beginEdit(id, content), isBusy)}
              {action(t("chat.sendQueuedMessage"), <Send size={15} aria-hidden="true" />, () => void sendDraft(draft), isBusy)}
              {action(t("chat.deleteQueuedMessage"), <Trash2 size={15} aria-hidden="true" />, () => void removeDraft(draft), isBusy)}
            </div>
          </>}
        </div>;
      })}
    </div>
    {error && <div className="queue-panel-error" role="alert">{error}</div>}
  </section>;
}
