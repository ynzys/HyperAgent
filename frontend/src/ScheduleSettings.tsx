import { useEffect, useMemo, useState } from "react";
import { Clock, Plus, RefreshCw, SquarePen } from "lucide-react";
import { api, type Project, type Schedule } from "./api";
import { useI18n } from "./i18n";
import { subscribeRuntimeEvents } from "./runtime-events";
import { ScheduleDialog } from "./ScheduleDialog";
import { ScheduleEnabledSwitch, ScheduleTaskState } from "./ScheduleTaskState";
import { useScheduleTaskActions } from "./useScheduleTaskActions";
import "./ScheduleSettings.css";

export function ScheduleSettings({ project = null, onOpenConversation }: { project?: Project | null; onOpenConversation?: (projectId: string, conversationId: string) => void }) {
  const { t } = useI18n();
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // The task being created ("new") or edited, shown in the same dialog the rest of the app
  // uses: with many tasks, a form below the list is a form nobody finds.
  const [dialog, setDialog] = useState<Schedule | "new" | null>(null);

  // The list owns its data, so actions on a card report back here; the calls themselves are
  // the same ones the dialog and the sidebar marker make.
  const actions = useScheduleTaskActions({
    onToggled: (saved) => setSchedules((current) => current.map((item) => (item.id === saved.id ? saved : item))),
    onStarted: (started) => onOpenConversation?.(started.project_id, started.conversation_id),
    onDeleted: (deleted) => {
      setSchedules((current) => current.filter((item) => item.id !== deleted.id));
      setDialog((current) => (current !== null && current !== "new" && current.id === deleted.id ? null : current));
    },
  });

  async function load({ quiet = false }: { quiet?: boolean } = {}) {
    try {
      const [loadedSchedules, loadedProjects] = await Promise.all([api.schedules(), api.projects()]);
      setSchedules(loadedSchedules);
      setProjects(loadedProjects);
      setError(null);
    } catch (cause) {
      // A background refresh must not turn into a banner over the list.
      if (!quiet) setError(t("schedules.loadFailed", { message: (cause as Error).message }));
    } finally {
      if (!quiet) setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  // Runs start and finish inside the backend, so the list reacts to the pushed
  // lifecycle events instead of polling.
  useEffect(() => subscribeRuntimeEvents(() => {
    void load({ quiet: true });
  }), []);

  const projectNames = useMemo(() => new Map(projects.map((item) => [item.id, item.display_name])), [projects]);

  /** Created and edited tasks land in the list without a refetch. */
  function applySaved(saved: Schedule) {
    setSchedules((current) => (
      dialog !== null && dialog !== "new"
        ? current.map((item) => (item.id === saved.id ? saved : item))
        : [...current, saved]
    ));
    setError(null);
    setDialog(null);
  }

  const dialogProject = dialog !== null && dialog !== "new"
    ? projects.find((item) => item.id === dialog.project_id) ?? project
    : project ?? projects[0] ?? null;

  return <section className="settings-page schedule-settings-page">
    <header className="settings-page-header schedule-settings-header">
      <div><span className="eyebrow">{t("schedules.eyebrow")}</span><h1>{t("settings.schedules")}</h1><p>{t("schedules.description")}</p></div>
      <button type="button" className="schedule-icon-button" onClick={() => void load()} title={t("common.refresh")} aria-label={t("common.refresh")} disabled={loading}><RefreshCw size={16} /></button>
    </header>
    <p className="secret-note">{t("schedules.permissionNotice")}</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="schedule-toolbar">
      <span>{loading ? t("common.loading") : `${schedules.length}`}</span>
      <button type="button" className="primary schedule-new-button" onClick={() => setDialog("new")} disabled={loading || (!project && projects.length === 0)}><Plus size={15} aria-hidden="true" />{t("schedules.new")}</button>
    </div>
    <ul className="schedule-list">
      {!loading && schedules.length === 0 && <li className="schedule-empty">{t("schedules.empty")}</li>}
      {schedules.map((schedule) => <li key={schedule.id} className={`schedule-item${schedule.enabled ? "" : " disabled"}`}>
        <div className="schedule-item-head">
          <Clock size={16} aria-hidden="true" />
          <strong>{schedule.name}</strong>
          <span className="schedule-cron">{schedule.cron}</span>
          <span className="schedule-project">{projectNames.get(schedule.project_id) || schedule.project_id}</span>
          <ScheduleEnabledSwitch schedule={schedule} actions={actions} onError={setError} />
        </div>
        <ScheduleTaskState
          schedule={schedule}
          actions={actions}
          onError={setError}
          onOpenChat={onOpenConversation ? () => onOpenConversation(schedule.project_id, schedule.conversation_id) : undefined}
          extraActions={<button type="button" onClick={() => setDialog(schedule)} disabled={actions.busyIds.has(schedule.id)}><SquarePen size={15} aria-hidden="true" />{t("schedules.edit")}</button>}
        />
      </li>)}
    </ul>
    {dialog && dialogProject && <ScheduleDialog
      projects={projects}
      lockedProjectId={dialog === "new" ? null : dialog.project_id}
      eyebrow={t("settings.schedules")}
      schedule={dialog === "new" ? null : dialog}
      onClose={() => setDialog(null)}
      onSaved={applySaved}
      onToggled={(saved) => setSchedules((current) => current.map((item) => (item.id === saved.id ? saved : item)))}
      onDeleted={(deleted) => {
        setSchedules((current) => current.filter((item) => item.id !== deleted.id));
        setDialog(null);
      }}
      onOpenConversation={onOpenConversation}
    />}
  </section>;
}
