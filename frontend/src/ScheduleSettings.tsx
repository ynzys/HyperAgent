import { useEffect, useMemo, useRef, useState } from "react";
import { Clock, History, MessageSquare, Play, Plus, RefreshCw, SquarePen, Trash2, X } from "lucide-react";
import { api, type Project, type Schedule, type ScheduleRun } from "./api";
import { useI18n } from "./i18n";
import { subscribeRuntimeEvents } from "./runtime-events";
import {
  applyTimeField,
  DEFAULT_SCHEDULE_DRAFT,
  draftCron,
  scheduleDraftFromCron,
  timeFieldValue,
  weekdayLabels,
  type ScheduleDraft,
  type ScheduleFrequency,
} from "./schedule-presets";
import "./ScheduleSettings.css";

const WEB_ACCESS_REF = "builtin:web-access";
const WEB_RESEARCH_REF = "builtin:web-research";
const PREVIEW_DEBOUNCE_MS = 350;
const FREQUENCIES: ScheduleFrequency[] = ["daily", "weekly", "monthly", "hourly", "interval", "custom"];

type Draft = {
  projectId: string;
  conversationId: string;
  name: string;
  prompt: string;
  timezone: string;
  catchUp: boolean;
  capabilityRefs: string[];
  schedule: ScheduleDraft;
};

/** A new task defaults to the zone the window is in, matching what the user sees. */
function browserTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function emptyDraft(project: Project | null): Draft {
  return {
    projectId: project?.id || "",
    conversationId: "",
    name: "",
    prompt: "",
    timezone: browserTimezone(),
    catchUp: true,
    capabilityRefs: [],
    schedule: DEFAULT_SCHEDULE_DRAFT,
  };
}

function draftFrom(schedule: Schedule): Draft {
  return {
    projectId: schedule.project_id,
    conversationId: schedule.conversation_id,
    name: schedule.name,
    prompt: schedule.prompt,
    timezone: schedule.timezone,
    catchUp: schedule.catch_up,
    capabilityRefs: schedule.capability_refs,
    schedule: scheduleDraftFromCron(schedule.cron),
  };
}

export function ScheduleSettings({ project = null, onOpenConversation, focusScheduleId = null }: { project?: Project | null; onOpenConversation?: (projectId: string, conversationId: string) => void; focusScheduleId?: string | null }) {
  const { t, locale, formatDateTime } = useI18n();
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const focusRef = useRef<HTMLLIElement | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [preview, setPreview] = useState<string[] | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [openRunsId, setOpenRunsId] = useState<string | null>(null);
  const [runs, setRuns] = useState<ScheduleRun[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);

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

  // Arriving from a chat's marker: bring that task into view once the list has it.
  // `schedules.length` re-runs this when a loading list fills in, without re-scrolling on
  // every quiet refresh (which keeps the same length).
  useEffect(() => {
    const node = focusRef.current;
    if (!focusScheduleId || !node || typeof node.scrollIntoView !== "function") return;
    node.scrollIntoView({ block: "nearest" });
  }, [focusScheduleId, schedules.length]);

  const projectNames = useMemo(() => new Map(projects.map((item) => [item.id, item.display_name])), [projects]);
  const days = useMemo(() => weekdayLabels(locale), [locale]);
  const cron = draft ? draftCron(draft.schedule) : "";

  // Debounced preview: the backend owns cron parsing, so the form shows the parsed
  // next runs (or the exact parse error) instead of re-implementing the rules here.
  useEffect(() => {
    if (!draft || !cron.trim()) {
      setPreview(null);
      setPreviewError(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void api.previewSchedule(cron, draft.timezone)
        .then((result) => {
          if (cancelled) return;
          setPreview(result.next_runs);
          setPreviewError(null);
        })
        .catch((cause: Error) => {
          if (cancelled) return;
          setPreview(null);
          setPreviewError(cause.message);
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [cron, draft?.timezone]);

  function startCreate() {
    setEditingId(null);
    setDraft(emptyDraft(project || projects[0] || null));
    setError(null);
  }

  function startEdit(schedule: Schedule) {
    setEditingId(schedule.id);
    setDraft(draftFrom(schedule));
    setError(null);
  }

  function closeDraft() {
    setDraft(null);
    setEditingId(null);
    setPreview(null);
    setPreviewError(null);
  }

  async function save() {
    if (!draft || saving) return;
    setSaving(true);
    try {
      const payload = {
        name: draft.name,
        cron,
        prompt: draft.prompt,
        timezone: draft.timezone,
        catch_up: draft.catchUp,
        capability_refs: draft.capabilityRefs,
      };
      const saved = editingId
        ? await api.updateSchedule(editingId, payload)
        : await api.createSchedule({ project_id: draft.projectId, ...payload });
      setSchedules((current) => editingId
        ? current.map((item) => (item.id === saved.id ? saved : item))
        : [...current, saved]);
      closeDraft();
      setError(null);
    } catch (cause) {
      setError(t("schedules.saveFailed", { message: (cause as Error).message }));
    } finally {
      setSaving(false);
    }
  }

  async function toggleEnabled(schedule: Schedule) {
    setBusyId(schedule.id);
    try {
      const saved = await api.updateSchedule(schedule.id, { enabled: !schedule.enabled });
      setSchedules((current) => current.map((item) => (item.id === saved.id ? saved : item)));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusyId(null);
    }
  }

  async function runNow(schedule: Schedule) {
    setBusyId(schedule.id);
    try {
      await api.runScheduleNow(schedule.id);
      if (onOpenConversation) onOpenConversation(schedule.project_id, schedule.conversation_id);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusyId(null);
    }
  }

  async function remove(schedule: Schedule) {
    if (!window.confirm(t("schedules.deleteConfirm"))) return;
    setBusyId(schedule.id);
    try {
      await api.deleteSchedule(schedule.id);
      setSchedules((current) => current.filter((item) => item.id !== schedule.id));
      if (editingId === schedule.id) closeDraft();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusyId(null);
    }
  }

  function statusLabel(schedule: Schedule) {
    if (!schedule.last_status) return t("schedules.neverRun");
    return t(`schedules.status.${schedule.last_status}`);
  }

  /** Runs happen while nobody is watching, so anything that needs the user is said out loud. */
  function attentionLabel(schedule: Schedule) {
    if (schedule.outcome === "needs_approval") return t("schedules.outcome.needsApproval");
    if (schedule.outcome === "failed") return t("schedules.outcome.failed");
    if (schedule.outcome === "running") return t("schedules.outcome.running");
    return null;
  }

  function runStatusLabel(status: string) {
    if (status === "succeeded") return t("schedules.runSucceeded");
    if (status === "failed") return t("chat.turnProcessFailed");
    if (status === "cancelled") return t("chat.turnProcessStopped");
    if (status === "interrupted") return t("chat.turnProcessInterrupted");
    if (status === "waiting_approval") return t("chat.waitingApproval");
    return t("chat.turnProcessActive");
  }

  function runTime(run: ScheduleRun) {
    const instant = run.finished_at || run.started_at;
    return instant ? localTime(instant) : null;
  }

  async function toggleRuns(schedule: Schedule) {
    if (openRunsId === schedule.id) {
      setOpenRunsId(null);
      return;
    }
    setOpenRunsId(schedule.id);
    setRunsLoading(true);
    try {
      setRuns(await api.scheduleRuns(schedule.id));
    } catch (cause) {
      setRuns([]);
      setError((cause as Error).message);
    } finally {
      setRunsLoading(false);
    }
  }

  function localTime(instant: string) {
    return formatDateTime(instant, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  /** The user's own words for the schedule they just picked, before any cron syntax. */
  function scheduleSummary(schedule: ScheduleDraft) {
    const time = formatDateTime(new Date(Date.UTC(2024, 0, 7, schedule.hour, schedule.minute)), {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
    });
    switch (schedule.frequency) {
      case "hourly":
        return t("schedules.summary.hourly", { minute: String(schedule.minute).padStart(2, "0") });
      case "daily":
        return t("schedules.summary.daily", { time });
      case "weekly": {
        const chosen = schedule.weekdays.length ? [...schedule.weekdays].sort((a, b) => a - b) : [1];
        const names = chosen.map((day) => days[day]);
        // Locale-aware list punctuation: "Mon, Wed" in English, "周一、周三" in Chinese.
        let weekdays: string;
        try {
          weekdays = new Intl.ListFormat(locale, { style: "short", type: "conjunction" }).format(names);
        } catch {
          weekdays = names.join(", ");
        }
        return t("schedules.summary.weekly", { weekdays, time });
      }
      case "monthly":
        return t("schedules.summary.monthly", { day: String(schedule.dayOfMonth), time });
      case "interval":
        return t("schedules.summary.interval", { minutes: String(schedule.interval) });
      case "custom":
        return null;
    }
  }

  function updateSchedule(patch: Partial<ScheduleDraft>) {
    setDraft((current) => (current ? { ...current, schedule: { ...current.schedule, ...patch } } : current));
  }

  return <section className="settings-page schedule-settings-page">
    <header className="settings-page-header schedule-settings-header">
      <div><span className="eyebrow">{t("schedules.eyebrow")}</span><h1>{t("settings.schedules")}</h1><p>{t("schedules.description")}</p></div>
      <button type="button" className="schedule-icon-button" onClick={() => void load()} title={t("common.refresh")} aria-label={t("common.refresh")} disabled={loading}><RefreshCw size={16} /></button>
    </header>
    <p className="secret-note">{t("schedules.permissionNotice")}</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="schedule-toolbar">
      <span>{loading ? t("common.loading") : `${schedules.length}`}</span>
      <button type="button" className="primary schedule-new-button" onClick={startCreate} disabled={loading || (!project && projects.length === 0)}><Plus size={15} aria-hidden="true" />{t("schedules.new")}</button>
    </div>
    <ul className="schedule-list">
      {!loading && schedules.length === 0 && <li className="schedule-empty">{t("schedules.empty")}</li>}
      {schedules.map((schedule) => <li key={schedule.id} ref={schedule.id === focusScheduleId ? focusRef : undefined} className={`schedule-item${schedule.enabled ? "" : " disabled"}${schedule.id === focusScheduleId ? " focused" : ""}`}>
        <div className="schedule-item-head">
          <Clock size={16} aria-hidden="true" />
          <strong>{schedule.name}</strong>
          <span className="schedule-cron">{schedule.cron}</span>
          <span className="schedule-project">{projectNames.get(schedule.project_id) || schedule.project_id}</span>
          <button type="button" className={`settings-toggle${schedule.enabled ? " enabled" : ""}`} role="switch" aria-checked={schedule.enabled} aria-label={schedule.name} title={!schedule.chat_active ? t("schedules.chatInactiveHint") : schedule.enabled ? t("common.enabled") : t("common.disabled")} onClick={() => void toggleEnabled(schedule)} disabled={busyId === schedule.id || !schedule.chat_active}><span /></button>
        </div>
        <div className="schedule-item-meta">
          <span>{t("schedules.nextRun", { time: localTime(schedule.next_run_at) })}</span>
          <span className={`schedule-status ${schedule.last_status || "none"}`}>{statusLabel(schedule)}{schedule.last_run_at ? ` · ${localTime(schedule.last_run_at)}` : ""}</span>
          {attentionLabel(schedule) && <span className={`schedule-attention ${schedule.outcome}`} role="status">{attentionLabel(schedule)}</span>}
        </div>
        {!schedule.chat_active && <p className="schedule-reason" role="status">{t("schedules.chatInactive")}</p>}
        {schedule.last_error && <p className="schedule-reason">{schedule.last_error}</p>}
        <div className="schedule-item-actions">
          <button type="button" onClick={() => void runNow(schedule)} disabled={busyId === schedule.id || !schedule.chat_active} title={schedule.chat_active ? undefined : t("schedules.chatInactiveHint")}><Play size={15} aria-hidden="true" />{t("schedules.runNow")}</button>
          <button type="button" onClick={() => void toggleRuns(schedule)} aria-expanded={openRunsId === schedule.id}><History size={15} aria-hidden="true" />{t("schedules.runs")}</button>
          <button type="button" onClick={() => onOpenConversation?.(schedule.project_id, schedule.conversation_id)} disabled={!onOpenConversation}><MessageSquare size={15} aria-hidden="true" />{t("schedules.openChat")}</button>
          <button type="button" onClick={() => (editingId === schedule.id ? closeDraft() : startEdit(schedule))} disabled={busyId === schedule.id} aria-expanded={editingId === schedule.id}><SquarePen size={15} aria-hidden="true" />{editingId === schedule.id ? t("schedules.collapse") : t("schedules.edit")}</button>
          <button type="button" className="danger" onClick={() => void remove(schedule)} disabled={busyId === schedule.id}><Trash2 size={15} aria-hidden="true" />{t("common.delete")}</button>
        </div>
        {openRunsId === schedule.id && <div className="schedule-runs">
          <span className="eyebrow">{t("schedules.runs")}</span>
          <p className="schedule-runs-hint">{t("schedules.runsHint")}</p>
          {runsLoading
            ? <p className="schedule-runs-hint">{t("common.loading")}</p>
            : runs.length === 0
              ? <p className="schedule-runs-hint">{t("schedules.runsEmpty")}</p>
              : <ul>{runs.map((run) => <li key={run.id}>
                <span className={`schedule-run-status ${run.status}`}>{runStatusLabel(run.status)}</span>
                {runTime(run) && <time>{runTime(run)}</time>}
                {run.error_message && <span className="schedule-run-error">{run.error_message}</span>}
              </li>)}</ul>}
        </div>}
      </li>)}
    </ul>
    {draft && <form className="schedule-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <div className="form-heading schedule-form-heading"><span className="eyebrow">{editingId ? t("schedules.edit") : t("schedules.new")}</span><button type="button" onClick={closeDraft} title={t("common.close")} aria-label={t("common.close")}><X size={15} aria-hidden="true" /></button></div>
      {!editingId && <label>{t("schedules.project")}<select className="settings-select" aria-label={t("schedules.project")} value={draft.projectId} onChange={(event) => setDraft({ ...draft, projectId: event.target.value })} required>{projects.map((item) => <option key={item.id} value={item.id}>{item.display_name}</option>)}</select></label>}
      {editingId && <div className="schedule-form-meta">
        <span>{t("schedules.project")}</span>
        <strong>{projectNames.get(draft.projectId) || draft.projectId}</strong>
        <span className="schedule-runs-hint">{t("schedules.projectLocked")}</span>
      </div>}
      <label>{t("schedules.name")}<input aria-label={t("schedules.name")} required value={draft.name} placeholder={t("schedules.namePlaceholder")} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
      <label>{t("schedules.frequency")}<select className="settings-select" aria-label={t("schedules.frequency")} value={draft.schedule.frequency} onChange={(event) => updateSchedule({ frequency: event.target.value as ScheduleFrequency })}>{FREQUENCIES.map((frequency) => <option key={frequency} value={frequency}>{t(`schedules.frequency.${frequency}`)}</option>)}</select></label>
      {draft.schedule.frequency === "daily" || draft.schedule.frequency === "weekly" || draft.schedule.frequency === "monthly" ? <label>{t("schedules.atTime")}<input type="time" aria-label={t("schedules.atTime")} required value={timeFieldValue(draft.schedule)} onChange={(event) => setDraft({ ...draft, schedule: applyTimeField(draft.schedule, event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "hourly" ? <label>{t("schedules.minuteOfHour")}<input type="number" aria-label={t("schedules.minuteOfHour")} min={0} max={59} step={1} required value={draft.schedule.minute} onChange={(event) => updateSchedule({ minute: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "interval" ? <label>{t("schedules.intervalMinutes")}<input type="number" aria-label={t("schedules.intervalMinutes")} min={1} max={59} step={1} required value={draft.schedule.interval} onChange={(event) => updateSchedule({ interval: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "monthly" ? <label>{t("schedules.dayOfMonth")}<input type="number" aria-label={t("schedules.dayOfMonth")} min={1} max={31} step={1} required value={draft.schedule.dayOfMonth} onChange={(event) => updateSchedule({ dayOfMonth: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "weekly" ? <div className="schedule-weekdays" role="group" aria-label={t("schedules.weekdays")}>{days.map((label, index) => <button key={label} type="button" className={draft.schedule.weekdays.includes(index) ? "selected" : ""} aria-pressed={draft.schedule.weekdays.includes(index)} onClick={() => updateSchedule({ weekdays: draft.schedule.weekdays.includes(index) ? draft.schedule.weekdays.filter((day) => day !== index) : [...draft.schedule.weekdays, index] })}>{label}</button>)}</div> : null}
      {draft.schedule.frequency === "custom" ? <label>{t("schedules.customCron")}<input aria-label={t("schedules.customCron")} required value={draft.schedule.custom} placeholder="0 9 * * 1-5" onChange={(event) => updateSchedule({ custom: event.target.value })} /><small>{t("schedules.cronHint")}</small></label> : null}
      {scheduleSummary(draft.schedule) && <p className="schedule-summary" role="status">{scheduleSummary(draft.schedule)}</p>}
      <p className="schedule-cron-line">{t("schedules.cronPreview", { cron })}</p>
      <label>{t("schedules.prompt")}<textarea aria-label={t("schedules.prompt")} required rows={3} value={draft.prompt} placeholder={t("schedules.promptPlaceholder")} onChange={(event) => setDraft({ ...draft, prompt: event.target.value })} /></label>
      <div className="schedule-form-row">
        <button type="button" className={`settings-toggle${draft.catchUp ? " enabled" : ""}`} role="switch" aria-checked={draft.catchUp} aria-label={t("schedules.catchUp")} onClick={() => setDraft({ ...draft, catchUp: !draft.catchUp })}><span /></button>
        <span>{t("schedules.catchUp")}</span>
      </div>
      <small className="schedule-form-hint">{t("schedules.catchUpHint")}</small>
      <div className="schedule-form-row">
        {[[WEB_ACCESS_REF, t("schedules.capabilityWebAccess")], [WEB_RESEARCH_REF, t("schedules.capabilityWebResearch")]].map(([ref, label]) => <button key={ref} type="button" className={draft.capabilityRefs.includes(ref) ? "selected" : ""} aria-pressed={draft.capabilityRefs.includes(ref)} onClick={() => setDraft({ ...draft, capabilityRefs: draft.capabilityRefs.includes(ref) ? draft.capabilityRefs.filter((item) => item !== ref) : [...draft.capabilityRefs, ref] })}>{label}</button>)}
      </div>
      <div className="schedule-preview">
        <span className="eyebrow">{t("schedules.preview")}</span>
        {previewError && <p className="form-error" role="alert">{previewError}</p>}
        {!previewError && (preview?.length
          ? <ul>{preview.map((instant) => <li key={instant}>{localTime(instant)}</li>)}</ul>
          : <p className="schedule-preview-pending">{t("schedules.previewPending")}</p>)}
      </div>
      <div className="settings-save-footer">
        <button type="button" onClick={closeDraft} disabled={saving}>{t("common.cancel")}</button>
        <button type="submit" className="primary" disabled={saving || !draft.name.trim() || !draft.prompt.trim() || !cron.trim() || !!previewError}>{editingId ? t("common.save") : t("schedules.create")}</button>
      </div>
    </form>}
  </section>;
}
