import { type ReactNode, useState } from "react";
import { History, MessageSquare, Play, Trash2 } from "lucide-react";
import type { Schedule } from "./api";
import { useI18n } from "./i18n";
import { ScheduleRunHistory } from "./ScheduleRunHistory";
import { scheduleAttentionLabel, scheduleStatusLabel, scheduleTime } from "./schedule-labels";
import type { ScheduleTaskActions } from "./useScheduleTaskActions";
import "./ScheduleSettings.css";

type SwitchProps = {
  schedule: Schedule;
  actions: ScheduleTaskActions;
  onError?: (message: string | null) => void;
  /** The dialog says "Enabled / Disabled" beside it; the list leaves the switch to speak. */
  label?: boolean;
};

/** The on/off control: the same one wherever a task is shown. */
export function ScheduleEnabledSwitch({ schedule, actions, onError, label = false }: SwitchProps) {
  const { t } = useI18n();

  async function toggle() {
    onError?.(null);
    try {
      await actions.toggleEnabled(schedule);
    } catch (cause) {
      onError?.((cause as Error).message);
    }
  }

  return <div className={label ? "schedule-dialog-switch" : "schedule-switch"}>
    <button
      type="button"
      className={`settings-toggle${schedule.enabled ? " enabled" : ""}`}
      role="switch"
      aria-checked={schedule.enabled}
      aria-label={schedule.name}
      title={!schedule.chat_active ? t("schedules.chatInactiveHint") : schedule.enabled ? t("common.enabled") : t("common.disabled")}
      onClick={() => void toggle()}
      disabled={actions.busyIds.has(schedule.id) || !schedule.chat_active}
    ><span /></button>
    {label && <span>{schedule.enabled ? t("common.enabled") : t("common.disabled")}</span>}
  </div>;
}

type TaskStateProps = {
  schedule: Schedule;
  actions: ScheduleTaskActions;
  /** What the task is doing, and what can be done to it. Null clears the message. */
  onError?: (message: string | null) => void;
  onOpenChat?: () => void;
  /** The list adds the one action the dialog makes pointless: open the editor. */
  extraActions?: ReactNode;
  /** Where the switch belongs; the list puts it in the card's title row instead. */
  showSwitch?: boolean;
  error?: string | null;
};

export function ScheduleTaskState({
  schedule, actions, onError, onOpenChat, extraActions, showSwitch = false, error = null,
}: TaskStateProps) {
  const { t, formatDateTime } = useI18n();
  const [showRuns, setShowRuns] = useState(false);
  const busy = actions.busyIds.has(schedule.id);
  const attention = scheduleAttentionLabel(schedule, t);
  // "Run now" is off while this task's chat is busy: a second run would only queue behind
  // the one in flight, which is not what the button promises.
  const runInFlight = schedule.outcome === "running" || schedule.outcome === "needs_approval";
  const runNowTitle = !schedule.chat_active
    ? t("schedules.chatInactiveHint")
    : runInFlight ? t("schedules.runNowBlocked") : undefined;

  /** One place decides that an action's failure is worth saying out loud.
   *
   * The message is cleared when the next action starts, not when the task is refetched: a
   * background refresh must not take away the reason a click just failed.
   */
  async function guard(action: () => Promise<void>) {
    onError?.(null);
    try {
      await action();
    } catch (cause) {
      onError?.((cause as Error).message);
    }
  }

  return <>
    <div className="schedule-item-meta">
      {/* "Next run" only means something while the task can run: a paused task keeps its
          last computed instant, which would otherwise read as a past due time. */}
      {schedule.enabled
        ? <span>{t("schedules.nextRun", { time: scheduleTime(schedule.next_run_at, formatDateTime) })}</span>
        : <span>{t("schedules.nextRunOff")}</span>}
      <span className={`schedule-status ${schedule.last_status || "none"}`}>{scheduleStatusLabel(schedule, t)}{schedule.last_run_at ? ` · ${scheduleTime(schedule.last_run_at, formatDateTime)}` : ""}</span>
      {attention && <span className={`schedule-attention ${schedule.outcome}`} role="status">{attention}</span>}
    </div>
    {!schedule.chat_active && <p className="schedule-reason" role="status">{t("schedules.chatInactive")}</p>}
    {schedule.last_error && <p className="schedule-reason">{schedule.last_error}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {showSwitch && <ScheduleEnabledSwitch schedule={schedule} actions={actions} onError={onError} label />}
    <div className="schedule-item-actions">
      <button type="button" onClick={() => void guard(() => actions.runNow(schedule))} disabled={busy || !schedule.chat_active || runInFlight} title={runNowTitle}><Play size={15} aria-hidden="true" />{t("schedules.runNow")}</button>
      <button type="button" onClick={() => setShowRuns((open) => !open)} aria-expanded={showRuns}><History size={15} aria-hidden="true" />{t("schedules.runs")}</button>
      {/* An archived chat is still readable, so this opens it rather than pretending it is
          unreachable; the caller lists it under the archived chats. */}
      {onOpenChat && <button type="button" onClick={onOpenChat}><MessageSquare size={15} aria-hidden="true" />{t("schedules.openChat")}</button>}
      {extraActions}
      <button type="button" className="danger" onClick={() => void guard(() => actions.remove(schedule))} disabled={busy}><Trash2 size={15} aria-hidden="true" />{t("common.delete")}</button>
    </div>
    {showRuns && <ScheduleRunHistory schedule={schedule} />}
  </>;
}
