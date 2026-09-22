import type { Schedule, ScheduleRun } from "./api";
import type { MessageKey } from "./i18n";
import type { MessageValues } from "./i18n/types";

type Translate = (key: MessageKey, values?: MessageValues) => string;
type FormatDateTime = (value: Date | string | number, options?: Intl.DateTimeFormatOptions) => string;

/**
 * The words a task's state is said in, shared by the settings list and the dialog so one
 * task never reads two ways depending on where it is looked at.
 */

export function scheduleStatusLabel(schedule: Schedule, t: Translate) {
  if (!schedule.last_status) return t("schedules.neverRun");
  return t(`schedules.status.${schedule.last_status}`);
}

/** Runs happen while nobody is watching, so anything that needs the user is said out loud. */
export function scheduleAttentionLabel(schedule: Schedule, t: Translate) {
  if (schedule.outcome === "needs_approval") return t("schedules.outcome.needsApproval");
  if (schedule.outcome === "failed") return t("schedules.outcome.failed");
  if (schedule.outcome === "running") return t("schedules.outcome.running");
  return null;
}

export function scheduleRunStatusLabel(status: string, t: Translate) {
  if (status === "succeeded") return t("schedules.runSucceeded");
  if (status === "failed") return t("chat.turnProcessFailed");
  if (status === "cancelled") return t("chat.turnProcessStopped");
  if (status === "interrupted") return t("chat.turnProcessInterrupted");
  if (status === "waiting_approval") return t("chat.waitingApproval");
  return t("chat.turnProcessActive");
}

/** An instant as the user reads it: "09/23 09:00". */
export function scheduleTime(instant: string, formatDateTime: FormatDateTime) {
  return formatDateTime(instant, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function scheduleRunTime(run: ScheduleRun, formatDateTime: FormatDateTime) {
  const instant = run.finished_at || run.started_at;
  return instant ? scheduleTime(instant, formatDateTime) : null;
}
