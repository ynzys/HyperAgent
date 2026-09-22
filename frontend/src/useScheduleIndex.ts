import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Schedule } from "./api";
import { scheduleIndex } from "./schedule-marker";
import { subscribeRuntimeEvents } from "./runtime-events";
import { useScheduleTaskActions } from "./useScheduleTaskActions";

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
  busyIds: Set<string>;
  toggleEnabled: (schedule: Schedule) => Promise<void>;
  /** For a task the caller changed itself, so the marker follows without a refetch. */
  applyUpdated: (schedule: Schedule) => void;
  /** For callers that changed tasks themselves (creating one from a project's menu). */
  reload: () => Promise<void>;
};

export function useScheduleIndex(refreshKey: unknown): ScheduleIndex {
  const [schedules, setSchedules] = useState<Schedule[]>([]);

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

  const applyUpdated = useCallback((updated: Schedule) => {
    setSchedules((current) => current.map((item) => (item.id === updated.id ? updated : item)));
  }, []);

  // The same toggle the settings list and the dialog use, so the marker cannot drift from
  // them: the stored task comes back from the Runtime, not from a local guess.
  const { busyIds, toggleEnabled } = useScheduleTaskActions({ onToggled: applyUpdated });

  return {
    byConversation: useMemo(() => scheduleIndex(schedules), [schedules]),
    busyIds,
    toggleEnabled,
    applyUpdated,
    reload: load,
  };
}
