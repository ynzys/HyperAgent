import type { Schedule } from "./api";

/**
 * The one thing a chat list can say about a scheduled chat: whether its task is fine, or
 * whether it wants the user. Everything else (cron, next run) lives in the task itself and
 * only shows up in the tooltip.
 *
 * "running" does not get its own colour — a task that is on and running is still on, and
 * the row already says "Running" next to the marker; the state stays separate so the
 * tooltip can be specific.
 */
export type ScheduleMarkerState = "idle" | "running" | "attention" | "disabled";

export function scheduleMarkerState(schedule: Schedule): ScheduleMarkerState {
  if (!schedule.enabled) return "disabled";
  if (schedule.outcome === "running") return "running";
  // A task can stop on a tool approval or fail while nobody is looking, so both have to
  // read as "this one wants you" rather than as ordinary metadata.
  if (schedule.outcome === "needs_approval" || schedule.outcome === "failed") return "attention";
  return "idle";
}

/**
 * Chat id -> task, for the sidebar. A chat owns a single task; if it somehow owns more,
 * the enabled one wins so a row never advertises a task that cannot run.
 */
export function scheduleIndex(schedules: Schedule[]): Map<string, Schedule> {
  const index = new Map<string, Schedule>();
  for (const schedule of schedules) {
    const existing = index.get(schedule.conversation_id);
    if (!existing || (!existing.enabled && schedule.enabled)) index.set(schedule.conversation_id, schedule);
  }
  return index;
}
