import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Schedule } from "./api";
import { scheduleIndex } from "./schedule-marker";
import { subscribeRuntimeEvents } from "./runtime-events";

/**
 * Every scheduled task, keyed by the chat it drives, for surfaces that only need to know
 * *that* a chat is scheduled (the sidebar marker).
 *
 * Tasks are edited in Settings, which the sidebar cannot see, so the caller passes a
 * `refreshKey` that changes when settings closes; pushed Run events cover the outcome
 * changes that happen while nobody is looking (a task starting, waiting, or last failing).
 */

export type ScheduleIndex = {
  byConversation: Map<string, Schedule>;
  /** Tasks with a toggle in flight, so their switch can show it and ignore repeat clicks. */
  toggling: Set<string>;
  toggleEnabled: (schedule: Schedule) => Promise<void>;
};

export function useScheduleIndex(refreshKey: unknown): ScheduleIndex {
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [toggling, setToggling] = useState<Set<string>>(() => new Set());

  const load = useCallback(async () => {
    try {
      setSchedules(await api.schedules());
    } catch {
      // A marker is an extra: an unreachable list leaves the last known one in place
      // instead of reporting an error over the chat list.
    }
  }, []);

  useEffect(() => { void load(); }, [load, refreshKey]);
  useEffect(() => subscribeRuntimeEvents(() => { void load(); }), [load]);

  const toggleEnabled = useCallback(async (schedule: Schedule) => {
    setToggling((current) => new Set(current).add(schedule.id));
    try {
      const updated = await api.updateSchedule(schedule.id, { enabled: !schedule.enabled });
      // The response is the task as stored, so the row shows the real outcome rather
      // than an assumption while the Runtime decides next_run_at.
      setSchedules((current) => current.map((item) => item.id === updated.id ? updated : item));
    } finally {
      setToggling((current) => {
        const next = new Set(current);
        next.delete(schedule.id);
        return next;
      });
    }
  }, []);

  return {
    byConversation: useMemo(() => scheduleIndex(schedules), [schedules]),
    toggling,
    toggleEnabled,
  };
}
