import { useEffect, useRef, type FormEvent } from "react";
import { ModalShell } from "./Modal";
import { useI18n } from "./i18n";
import "./DeleteDialog.css";

type CreateProjectDialogProps = {
  creating?: boolean;
  onCancel: () => void;
  onCreate: (name: string) => void;
};

export function CreateProjectDialog({ creating = false, onCancel, onCreate }: CreateProjectDialogProps) {
  const { t } = useI18n();
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = inputRef.current?.value.trim() || "";
    if (name) onCreate(name);
  }

  return (
    <ModalShell className="conversation-confirmation project-create-dialog" labelledBy="create-project-title" onClose={onCancel}>
      <div className="confirmation-heading">
        <span className="eyebrow">{t("workspace.projects")}</span>
        <h2 id="create-project-title">{t("workspace.newServerProject")}</h2>
      </div>
      <form onSubmit={submit}>
        <label htmlFor="create-project-name">{t("workspace.projectName")}</label>
        <input ref={inputRef} id="create-project-name" name="name" type="text" autoComplete="off" required disabled={creating} />
        <footer>
          <button type="button" onClick={onCancel} disabled={creating}>{t("common.cancel")}</button>
          <button type="submit" className="primary" disabled={creating}>{creating ? t("common.saving") : t("workspace.createProject")}</button>
        </footer>
      </form>
    </ModalShell>
  );
}
