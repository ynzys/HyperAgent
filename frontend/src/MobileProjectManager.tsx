import { useEffect, useRef, useState, type FormEvent } from "react";
import { Archive, ArchiveRestore, Check, MoreHorizontal, Pencil, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { api, type Project } from "./api";
import { ArchiveProjectDialog, DeleteProjectDialog } from "./DeleteDialog";
import { CreateProjectDialog } from "./CreateProjectDialog";
import { ModalShell } from "./Modal";
import { useI18n } from "./i18n";
import { useWorkspaceSync } from "./useWorkspaceSync";
import "./MobileProjectManager.css";

type Action = { kind: "create" } | { kind: "rename" | "archive" | "delete"; project: Project };

export function MobileProjectManager({ selectedId, onChanged, onClose, sessionKey }: {
  sessionKey?: string;
  selectedId: string;
  onChanged: (preferredId?: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [status, setStatus] = useState<"active" | "archived">("active");
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [menuId, setMenuId] = useState<string | null>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const mounted = useRef(true);
  useWorkspaceSync(sessionKey || null, status, async (current) => {
    if (current() && !pending.current) setRevision((value) => value + 1);
  });
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    let active = true;
    setLoading(true); setProjects([]); setMenuId(null);
    void api.projects(status).then((items) => { if (active) setProjects(items); })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : t("mobile.requestFailed")); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [status, revision, t]);

  function closeAction() { if (!pending.current) setAction(null); }
  function begin(next: Action) {
    setMenuId(null); setError(""); setName(next.kind === "rename" ? next.project.display_name : ""); setAction(next);
  }
  async function mutate(operation: () => Promise<unknown>, preferredId?: string | (() => string | undefined)) {
    if (pending.current) return false;
    pending.current = true; setBusy(true); setError("");
    try {
      await operation();
      if (!mounted.current) return false;
      // A successful write is never repeated just because refreshing the list fails.
      setAction(null); setMenuId(null); setRevision((value) => value + 1);
      await onChanged(typeof preferredId === "function" ? preferredId() : preferredId);
      return true;
    } catch (reason) {
      if (mounted.current) { setAction(null); setError(reason instanceof Error ? reason.message : t("mobile.requestFailed")); }
      return false;
    } finally {
      pending.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  async function create(value: string) {
    let createdId: string | undefined;
    const saved = await mutate(async () => { const result = await api.createWebProject(value.trim()); createdId = result.project.id; }, () => createdId);
    if (saved && mounted.current) onClose();
  }
  async function select(id: string) {
    if (await mutate(async () => {}, id)) onClose();
  }
  function rename(event: FormEvent) {
    event.preventDefault();
    if (action?.kind === "rename" && name.trim()) void mutate(() => api.renameProject(action.project.id, name.trim()));
  }

  return <>
    <ModalShell className="mobile-project-manager" labelledBy="mobile-project-manager-title" onClose={() => { if (!pending.current) { if (action) setAction(null); else if (menuId) setMenuId(null); else onClose(); } }}>
      <header><h2 id="mobile-project-manager-title">{t("mobile.manageProjects")}</h2><button className="mobile-icon-button" type="button" aria-label={t("mobile.dismiss")} disabled={busy} onClick={onClose}><X size={20} /></button></header>
      <div className="mobile-project-manager-toolbar">
        <div className="mobile-project-status" role="group" aria-label={t("workspace.projects")}>
          <button type="button" aria-pressed={status === "active"} disabled={busy} onClick={() => { setError(""); setStatus("active"); }}>{t("mobile.activeProjects")}</button>
          <button type="button" aria-pressed={status === "archived"} disabled={busy} onClick={() => { setError(""); setStatus("archived"); }}>{t("mobile.archivedProjects")}</button>
        </div>
        <button type="button" className="mobile-icon-button" aria-label={t("mobile.refreshProjects")} disabled={busy || loading} onClick={() => void mutate(async () => {})}><RefreshCw size={18} /></button>
        <button type="button" className="mobile-icon-button" aria-label={t("workspace.newServerProject")} disabled={busy} onClick={() => begin({ kind: "create" })}><Plus size={20} /></button>
      </div>
      {loading && <p role="status">{t("mobile.loading")}</p>}
      {!loading && !projects.length && <p className="mobile-settings-note">{t(status === "active" ? "mobile.noActiveProjects" : "mobile.noArchivedProjects")}</p>}
      <div className="mobile-project-manager-list">
        {projects.map((project) => <div className="mobile-managed-project" key={project.id}>
          <div className="mobile-managed-project-heading">
            <button type="button" className="mobile-managed-project-name" disabled={busy || status === "archived"} onClick={() => void select(project.id)}><span>{project.display_name}</span>{selectedId === project.id && <Check size={18} />}</button>
            <button type="button" className="mobile-icon-button" aria-label={t("mobile.projectActions", { name: project.display_name })} aria-expanded={menuId === project.id} aria-haspopup="menu" disabled={busy} onClick={() => setMenuId(menuId === project.id ? null : project.id)}><MoreHorizontal size={20} /></button>
          </div>
          {menuId === project.id && <div className="mobile-project-actions" role="menu" aria-label={t("mobile.projectActions", { name: project.display_name })}>
            <button type="button" role="menuitem" disabled={busy} onClick={() => begin({ kind: "rename", project })}><Pencil size={17} />{t("workspace.rename")}</button>
            {status === "active" ? <button type="button" role="menuitem" disabled={busy} onClick={() => begin({ kind: "archive", project })}><Archive size={17} />{t("workspace.archive")}</button> : <button type="button" role="menuitem" disabled={busy} onClick={() => void mutate(() => api.restoreProject(project.id), project.id)}><ArchiveRestore size={17} />{t("workspace.restore")}</button>}
            <button type="button" role="menuitem" className="danger-text" disabled={busy} onClick={() => begin({ kind: "delete", project })}><Trash2 size={17} />{t("common.delete")}</button>
          </div>}
        </div>)}
      </div>
      {error && <p role="alert" className="danger-text">{error}</p>}
      {busy && <p role="status">{t("common.saving")}</p>}
    </ModalShell>
    {action?.kind === "create" && <CreateProjectDialog creating={busy} onCancel={closeAction} onCreate={(value) => void create(value)} />}
    {action?.kind === "rename" && <ModalShell className="mobile-rename-dialog" labelledBy="mobile-project-rename-title" focusInput onClose={closeAction}>
      <div className="mobile-rename-heading"><h2 id="mobile-project-rename-title">{t("mobile.renameProject")}</h2></div>
      <form onSubmit={rename}><label>{t("workspace.projectName")}<input autoFocus value={name} onFocus={(event) => event.currentTarget.select()} onChange={(event) => setName(event.target.value)} disabled={busy} required maxLength={200} /></label><footer><button type="button" disabled={busy} onClick={closeAction}>{t("common.cancel")}</button><button type="submit" className="primary" disabled={busy || !name.trim()}>{t("common.save")}</button></footer></form>
    </ModalShell>}
    {action?.kind === "archive" && <ArchiveProjectDialog project={action.project} archiving={busy} onCancel={closeAction} onConfirm={async () => { await mutate(() => api.archiveProject(action.project.id)); }} />}
    {action?.kind === "delete" && <DeleteProjectDialog project={action.project} deleting={busy} onCancel={closeAction} onConfirm={async () => { await mutate(() => api.deleteProject(action.project.id)); }} />}
  </>;
}
