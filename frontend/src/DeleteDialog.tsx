import type { Conversation, Project } from "./api";
import "./DeleteDialog.css";

export type PendingDeletion = Pick<Conversation, "id" | "title" | "project_id" | "lifecycle_state">;
export type PendingProjectDeletion = Pick<Project, "id" | "display_name">;

export function DeleteConversationDialog({ conversation, deleting, onCancel, onConfirm }: { conversation: PendingDeletion; deleting: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="conversation-confirmation" role="alertdialog" aria-modal="true" aria-labelledby="delete-conversation-title">
        <div className="confirmation-heading">
          <span className="eyebrow">CHAT</span>
          <h2 id="delete-conversation-title">Delete chat?</h2>
        </div>
        <p><strong>{conversation.title}</strong> and its local chat history will be permanently removed.</p>
        <footer>
          <button type="button" onClick={onCancel} disabled={deleting}>Cancel</button>
          <button type="button" className="danger" onClick={() => void onConfirm()} disabled={deleting}>{deleting ? "Deleting..." : "Delete"}</button>
        </footer>
      </section>
    </div>
  );
}

export function DeleteProjectDialog({ project, deleting, onCancel, onConfirm }: { project: PendingProjectDeletion; deleting: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="conversation-confirmation" role="alertdialog" aria-modal="true" aria-labelledby="delete-project-title">
        <div className="confirmation-heading">
          <span className="eyebrow">PROJECT</span>
          <h2 id="delete-project-title">Delete project data?</h2>
        </div>
        <p><strong>{project.display_name}</strong> and all HyperAgent chats, runs, approvals, artifacts, and runtime history for this project will be permanently removed.</p>
        <p>The local source folder will not be changed.</p>
        <footer>
          <button type="button" onClick={onCancel} disabled={deleting}>Cancel</button>
          <button type="button" className="danger" onClick={() => void onConfirm()} disabled={deleting}>{deleting ? "Deleting..." : "Delete data"}</button>
        </footer>
      </section>
    </div>
  );
}

export function ArchiveProjectDialog({ project, archiving, onCancel, onConfirm }: { project: PendingProjectDeletion; archiving: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="conversation-confirmation" role="alertdialog" aria-modal="true" aria-labelledby="archive-project-title">
        <div className="confirmation-heading">
          <span className="eyebrow">PROJECT</span>
          <h2 id="archive-project-title">Archive project?</h2>
        </div>
        <p><strong>{project.display_name}</strong> will move out of the active project list. Its chats and files remain available if you restore it.</p>
        <footer>
          <button type="button" onClick={onCancel} disabled={archiving}>Cancel</button>
          <button type="button" onClick={() => void onConfirm()} disabled={archiving}>{archiving ? "Archiving..." : "Archive"}</button>
        </footer>
      </section>
    </div>
  );
}

export function RemoveProjectDialog({ project, removing, onCancel, onConfirm }: { project: PendingProjectDeletion; removing: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="conversation-confirmation" role="alertdialog" aria-modal="true" aria-labelledby="remove-project-title">
        <div className="confirmation-heading">
          <span className="eyebrow">PROJECT</span>
          <h2 id="remove-project-title">Remove project from list?</h2>
        </div>
        <p><strong>{project.display_name}</strong> will be removed from the active project list. Its chats and local data will be kept.</p>
        <p>You can restore it from the Removed list.</p>
        <footer>
          <button type="button" onClick={onCancel} disabled={removing}>Cancel</button>
          <button type="button" onClick={() => void onConfirm()} disabled={removing}>{removing ? "Removing..." : "Remove"}</button>
        </footer>
      </section>
    </div>
  );
}
