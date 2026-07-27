import { Conversation } from "./api";
import "./DeleteDialog.css";

export type PendingDeletion = Pick<Conversation, "id" | "title">;

export function DeleteConversationDialog({ conversation, deleting, onCancel, onConfirm }: { conversation: PendingDeletion; deleting: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="conversation-confirmation" role="alertdialog" aria-modal="true" aria-labelledby="delete-conversation-title">
        <div className="confirmation-heading">
          <span className="eyebrow">CONVERSATION</span>
          <h2 id="delete-conversation-title">Delete conversation?</h2>
        </div>
        <p><strong>{conversation.title}</strong> and its local conversation history will be permanently removed.</p>
        <footer>
          <button type="button" onClick={onCancel} disabled={deleting}>Cancel</button>
          <button type="button" className="danger" onClick={() => void onConfirm()} disabled={deleting}>{deleting ? "Deleting..." : "Delete"}</button>
        </footer>
      </section>
    </div>
  );
}
