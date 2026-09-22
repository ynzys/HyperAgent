import { useCallback, useState } from "react";
import { api, type Schedule } from "./api";
import { useI18n } from "./i18n";

/**
 * What can be done to one scheduled task, as the Runtime defines it.
 *
 * Every surface that shows a task (the settings list, the task dialog, the sidebar marker)
 * goes through this: one call site per action, one place that knows a toggle takes the
 * stored task back, and one place that asks before deleting. Callers only decide what to do
 * with the outcome, which is what their surfaces differ in.
 */

export type ScheduleTaskActionHandlers = {
  /** A toggle succeeded; `schedule` is the task as stored. */
  onToggled?: (schedule: Schedule) => void;
  /** A run was started on demand. */
  onStarted?: (schedule: Schedule) => void;
  /** A delete was confirmed and completed. */
  onDeleted?: (schedule: Schedule) => void;
};

export type ScheduleTaskActions = {
  /** The task with an action in flight, so its controls can ignore repeat clicks. */
  busyId: string | null;
  toggleEnabled: (schedule: Schedule) => Promise<void>;
  runNow: (schedule: Schedule) => Promise<void>;
  remove: (schedule: Schedule) => Promise<void>;
};

export function useScheduleTaskActions(handlers: ScheduleTaskActionHandlers = {}): ScheduleTaskActions {
  const { t } = useI18n();
  const [busyId, setBusyId] = useState<string | null>(null);
  const { onToggled, onStarted, onDeleted } = handlers;

  /** Failures are the caller's to present: it knows whether it has a banner or a dialog. */
  const withBusy = useCallback(async (schedule: Schedule, action: () => Promise<void>) => {
    setBusyId(schedule.id);
    try {
      await action();
    } finally {
      setBusyId(null);
    }
  }, []);

  const toggleEnabled = useCallback((schedule: Schedule) => withBusy(schedule, async () => {
    const updated = await api.updateSchedule(schedule.id, { enabled: !schedule.enabled });
    onToggled?.(updated);
  }), [withBusy, onToggled]);

  const runNow = useCallback((schedule: Schedule) => withBusy(schedule, async () => {
    await api.runScheduleNow(schedule.id);
    onStarted?.(schedule);
  }), [withBusy, onStarted]);

  const remove = useCallback((schedule: Schedule) => withBusy(schedule, async () => {
    if (!window.confirm(t("schedules.deleteConfirm"))) return;
    await api.deleteSchedule(schedule.id);
    onDeleted?.(schedule);
  }), [withBusy, onDeleted, t]);

  return { busyId, toggleEnabled, runNow, remove };
}
