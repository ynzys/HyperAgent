import type { Conversation, Project } from "./api";
import "./DeleteDialog.css";
import { useI18n } from "./i18n";
import { ModalShell } from "./Modal";

export type PendingDeletion = Pick<Conversation, "id" | "title" | "project_id" | "lifecycle_state">;
export type PendingProjectDeletion = Pick<Project, "id" | "display_name">;

export function ConfirmDialog({ title, description, confirmLabel, confirming, onCancel, onConfirm }: { title: string; description: string; confirmLabel: string; confirming?: boolean; onCancel: () => void; onConfirm: () => void }) {
  const { t } = useI18n();
  return (
    <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="generic-confirmation-title" onClose={onCancel}>
      <div className="confirmation-heading"><span className="eyebrow">{t("agents.title")}</span><h2 id="generic-confirmation-title">{title}</h2></div>
      <p>{description}</p>
      <footer>
        <button type="button" onClick={onCancel} disabled={confirming}>{t("common.cancel")}</button>
        <button type="button" className="danger" onClick={onConfirm} disabled={confirming}>{confirming ? t("common.saving") : confirmLabel}</button>
      </footer>
    </ModalShell>
  );
}

export function DeleteConversationDialog({ conversation, deleting, onCancel, onConfirm }: { conversation: PendingDeletion; deleting: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  const { t } = useI18n();
  return (
    <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="delete-conversation-title" onClose={onCancel}>
      <div className="confirmation-heading">
        <span className="eyebrow">{t("workspace.chats")}</span>
        <h2 id="delete-conversation-title">{t("workspace.deleteChat")}</h2>
      </div>
      <p>{t("workspace.deleteChatDescription", { name: conversation.title })}</p>
      <footer>
        <button type="button" onClick={onCancel} disabled={deleting}>{t("common.cancel")}</button>
        <button type="button" className="danger" onClick={() => void onConfirm()} disabled={deleting}>{deleting ? t("workspace.deleting") : t("common.delete")}</button>
      </footer>
    </ModalShell>
  );
}

export function DeleteProjectDialog({ project, deleting, onCancel, onConfirm }: { project: PendingProjectDeletion; deleting: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  const { t } = useI18n();
  return (
    <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="delete-project-title" onClose={onCancel}>
      <div className="confirmation-heading">
        <span className="eyebrow">{t("workspace.projects")}</span>
        <h2 id="delete-project-title">{t("workspace.deleteProjectData")}</h2>
      </div>
      <p>{t("workspace.deleteProjectDescription", { name: project.display_name })}</p>
      <p>{t("workspace.sourceFolderUnchanged")}</p>
      <footer>
        <button type="button" onClick={onCancel} disabled={deleting}>{t("common.cancel")}</button>
        <button type="button" className="danger" onClick={() => void onConfirm()} disabled={deleting}>{deleting ? t("workspace.deleting") : t("workspace.deleteData")}</button>
      </footer>
    </ModalShell>
  );
}

export function ArchiveProjectDialog({ project, archiving, onCancel, onConfirm }: { project: PendingProjectDeletion; archiving: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  const { t } = useI18n();
  return (
    <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="archive-project-title" onClose={onCancel}>
      <div className="confirmation-heading">
        <span className="eyebrow">{t("workspace.projects")}</span>
        <h2 id="archive-project-title">{t("workspace.archiveProject")}</h2>
      </div>
      <p>{t("workspace.archiveProjectDescription", { name: project.display_name })}</p>
      <footer>
        <button type="button" onClick={onCancel} disabled={archiving}>{t("common.cancel")}</button>
        <button type="button" onClick={() => void onConfirm()} disabled={archiving}>{archiving ? t("workspace.archiving") : t("workspace.archive")}</button>
      </footer>
    </ModalShell>
  );
}

export function RemoveProjectDialog({ project, removing, onCancel, onConfirm }: { project: PendingProjectDeletion; removing: boolean; onCancel: () => void; onConfirm: () => Promise<void> }) {
  const { t } = useI18n();
  return (
    <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="remove-project-title" onClose={onCancel}>
      <div className="confirmation-heading">
        <span className="eyebrow">{t("workspace.projects")}</span>
        <h2 id="remove-project-title">{t("workspace.removeProject")}</h2>
      </div>
      <p>{t("workspace.removeProjectDescription", { name: project.display_name })}</p>
      <p>{t("workspace.restoreFromRemoved")}</p>
      <footer>
        <button type="button" onClick={onCancel} disabled={removing}>{t("common.cancel")}</button>
        <button type="button" onClick={() => void onConfirm()} disabled={removing}>{removing ? t("workspace.removing") : t("common.remove")}</button>
      </footer>
    </ModalShell>
  );
}
