import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { api, type Project, type Schedule } from "./api";
import { useI18n } from "./i18n";
import { subscribeRuntimeEvents } from "./runtime-events";
import { ScheduleForm } from "./ScheduleForm";
import { ScheduleTaskState } from "./ScheduleTaskState";
import { useScheduleTaskActions, type ScheduleTaskActionHandlers } from "./useScheduleTaskActions";
import "./ScheduleSettings.css";

export type ScheduleDialogProps = {
  /** Projects a new task may be created in; one of them may be locked by the caller. */
  projects: Project[];
  /** Set when the caller already decided the project (a project's own menu). */
  lockedProjectId?: string | null;
  /**
   * An existing chat the task must run in, with its title. Set from that chat's own menu,
   * and when editing a task (which already has a chat).
   */
  lockedConversation?: { id: string; title: string } | null;
  /** The line above the title: the settings section, or the project the task belongs to. */
  eyebrow: string;
  /** Absent to create a task; present to view and edit an existing one. */
  schedule?: Schedule | null;
  onClose: () => void;
  /** The form saved: create or edit, so the caller can land it and step aside. */
  onSaved: (schedule: Schedule) => void;
  /** The switch flipped: the caller only has to catch up, the dialog stays open. */
  onToggled: (schedule: Schedule) => void;
  onDeleted: (schedule: Schedule) => void;
  onOpenConversation?: (projectId: string, conversationId: string) => void;
};

/**
 * Every way of creating, editing and inspecting a task, in one place: the same form the
 * settings page uses, plus the same state block and actions as its card. Callers differ
 * only in which project is locked and what the header says.
 */
export function ScheduleDialog({
  projects, lockedProjectId = null, lockedConversation = null, eyebrow, schedule = null, onClose, onSaved, onToggled, onDeleted, onOpenConversation,
}: ScheduleDialogProps) {
  const { t } = useI18n();
  // The task as last known, so an action updates the header without closing the dialog.
  const [current, setCurrent] = useState<Schedule | null>(schedule);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setCurrent(schedule);
    setError(null);
  }, [schedule]);

  const handlers: ScheduleTaskActionHandlers = {
    onToggled: (updated) => {
      setCurrent(updated);
      onToggled(updated);
    },
    onDeleted,
    // A run started on demand is best watched where it happens.
    onStarted: (started) => onOpenConversation?.(started.project_id, started.conversation_id),
  };
  const actions = useScheduleTaskActions(handlers);

  // Runs start and finish inside the Runtime, so a dialog left open keeps following the
  // task it shows: "running" has to become "finished" (and the button it blocks come back)
  // without closing and reopening it.
  useEffect(() => {
    if (!schedule) return;
    return subscribeRuntimeEvents(() => {
      void api.schedules()
        .then((list) => list.find((item) => item.id === schedule.id))
        .then((fresh) => { if (fresh) setCurrent(fresh); })
        .catch(() => undefined);
    });
    // The dialog shows one task; a different one remounts through the caller instead.
  }, [schedule]);

  // A modal that cannot be left by keyboard is a trap; the settings page it opens over has
  // its own Escape handling, so this only listens while it is on screen.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return <div className="modal-backdrop" role="presentation">
    <section className="schedule-dialog" role="dialog" aria-modal="true" aria-labelledby="schedule-dialog-title">
      <div className="confirmation-heading schedule-dialog-heading">
        <div>
          <span className="eyebrow">{eyebrow}</span>
          <h2 id="schedule-dialog-title">{current ? current.name : t("workspace.newSchedule")}</h2>
        </div>
        <button type="button" className="schedule-dialog-close" onClick={onClose} title={t("common.close")} aria-label={t("common.close")}><X size={15} aria-hidden="true" /></button>
      </div>
      {current && <ScheduleTaskState
        schedule={current}
        actions={actions}
        onError={setError}
        error={error}
        showSwitch
        onOpenChat={onOpenConversation ? () => onOpenConversation(current.project_id, current.conversation_id) : undefined}
      />}
      <ScheduleForm
        projects={projects}
        defaultProjectId={current?.project_id ?? lockedProjectId ?? projects[0]?.id ?? null}
        lockedProjectId={current ? current.project_id : lockedProjectId}
        lockedConversation={current ? null : lockedConversation}
        schedule={current}
        showHeading={false}
        onSaved={onSaved}
        onClose={onClose}
      />
    </section>
  </div>;
}
