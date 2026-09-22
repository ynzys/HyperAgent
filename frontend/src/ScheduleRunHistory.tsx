import { useEffect, useState } from "react";
import { api, type Schedule, type ScheduleRun } from "./api";
import { useI18n } from "./i18n";
import { scheduleRunStatusLabel, scheduleRunTime } from "./schedule-labels";

/**
 * The task's run record: the newest Runs of the chat it runs in. It loads when it appears,
 * so the surface that owns it only has to decide whether it is open.
 */
export function ScheduleRunHistory({ schedule }: { schedule: Schedule }) {
  const { t, formatDateTime } = useI18n();
  const [runs, setRuns] = useState<ScheduleRun[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setRuns(null);
    setError(null);
    void api.scheduleRuns(schedule.id)
      .then((loaded) => { if (!cancelled) setRuns(loaded); })
      .catch((cause: Error) => { if (!cancelled) setError(cause.message); });
    return () => { cancelled = true; };
  }, [schedule.id]);

  return <div className="schedule-runs">
    <span className="eyebrow">{t("schedules.runs")}</span>
    <p className="schedule-runs-hint">{t("schedules.runsHint")}</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    {!error && (runs === null
      ? <p className="schedule-runs-hint">{t("common.loading")}</p>
      : runs.length === 0
        ? <p className="schedule-runs-hint">{t("schedules.runsEmpty")}</p>
        : <ul>{runs.map((run) => <li key={run.id}>
          <span className={`schedule-run-status ${run.status}`}>{scheduleRunStatusLabel(run.status, t)}</span>
          {scheduleRunTime(run, formatDateTime) && <time>{scheduleRunTime(run, formatDateTime)}</time>}
          {run.error_message && <span className="schedule-run-error">{run.error_message}</span>}
        </li>)}</ul>)}
  </div>;
}
