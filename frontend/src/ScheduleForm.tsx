import { useEffect, useMemo, useState } from "react";
import { X } from "lucide-react";
import { api, type Conversation, type Project, type Schedule } from "./api";
import { useI18n } from "./i18n";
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
  /** Null means "give the task a chat of its own". */
  conversationId: string | null;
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

function emptyDraft(projectId: string, conversationId: string | null): Draft {
  return {
    projectId,
    conversationId,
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

export type ScheduleFormProps = {
  /** Projects a new task may belong to; a locked project's name is read from here too. */
  projects: Project[];
  /** Which project a new task starts in; the user can still switch, unless it is locked. */
  defaultProjectId?: string | null;
  /** Set when the caller decides the project: editing a task, or a project's own menu. */
  lockedProjectId?: string | null;
  /**
   * An existing chat the task must run in, and its title for display. Set when the task is
   * being added from that chat's own menu, or when editing.
   */
  lockedConversation?: { id: string; title: string } | null;
  /** Editing an existing task instead of creating one. */
  schedule?: Schedule | null;
  /** The settings page shows its own heading; a dialog frame brings its own. */
  showHeading?: boolean;
  onSaved: (schedule: Schedule) => void;
  onClose: () => void;
};

/**
 * One form for creating and editing scheduled tasks, used inline by the settings page and
 * inside the dialog a project's menu opens, so both offer exactly the same options. A new
 * task runs either in a chat made for it or in one the user already has.
 */
export function ScheduleForm({
  projects, defaultProjectId = null, lockedProjectId = null, lockedConversation = null, schedule = null, showHeading = true, onSaved, onClose,
}: ScheduleFormProps) {
  const { t, locale, formatDateTime } = useI18n();
  const editing = schedule !== null;
  const [draft, setDraft] = useState<Draft>(() => (
    schedule
      ? draftFrom(schedule)
      : emptyDraft(lockedProjectId || defaultProjectId || projects[0]?.id || "", lockedConversation?.id ?? null)
  ));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<string[] | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  // Chats a new task may be attached to: the project's active ones without a task yet.
  const [availableChats, setAvailableChats] = useState<Conversation[] | null>(null);
  const [chatsError, setChatsError] = useState<string | null>(null);

  const days = useMemo(() => weekdayLabels(locale), [locale]);
  const cron = draftCron(draft.schedule);
  const projectNames = useMemo(() => new Map(projects.map((item) => [item.id, item.display_name])), [projects]);
  const chatChoiceOffered = !editing && lockedConversation === null;

  // Only fetched when the choice is on screen, and refetched when the project changes.
  useEffect(() => {
    if (!chatChoiceOffered || !draft.projectId) return;
    let cancelled = false;
    setAvailableChats(null);
    void Promise.all([api.conversations(draft.projectId, "active"), api.schedules()])
      .then(([chats, schedules]) => {
        if (cancelled) return;
        const taken = new Set(schedules.map((item) => item.conversation_id));
        setAvailableChats(chats.filter((chat) => !taken.has(chat.id)));
        setChatsError(null);
      })
      .catch((cause: Error) => {
        if (cancelled) return;
        setAvailableChats([]);
        setChatsError(cause.message);
      });
    return () => { cancelled = true; };
    // `draft.projectId` is the only input: the fetch is about that project's chats.
  }, [chatChoiceOffered, draft.projectId]);

  // Debounced preview: the backend owns cron parsing, so the form shows the parsed
  // next runs (or the exact parse error) instead of re-implementing the rules here.
  useEffect(() => {
    if (!cron.trim()) {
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
  }, [cron, draft.timezone]);

  function localTime(instant: string) {
    return formatDateTime(instant, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  /** The user's own words for the schedule they just picked, before any cron syntax. */
  function scheduleSummary(value: ScheduleDraft) {
    const time = formatDateTime(new Date(Date.UTC(2024, 0, 7, value.hour, value.minute)), {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
    });
    switch (value.frequency) {
      case "hourly":
        return t("schedules.summary.hourly", { minute: String(value.minute).padStart(2, "0") });
      case "daily":
        return t("schedules.summary.daily", { time });
      case "weekly": {
        const chosen = value.weekdays.length ? [...value.weekdays].sort((a, b) => a - b) : [1];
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
        return t("schedules.summary.monthly", { day: String(value.dayOfMonth), time });
      case "interval":
        return t("schedules.summary.interval", { minutes: String(value.interval) });
      case "custom":
        return null;
    }
  }

  function updateSchedule(patch: Partial<ScheduleDraft>) {
    setDraft((current) => ({ ...current, schedule: { ...current.schedule, ...patch } }));
  }

  async function save() {
    if (saving) return;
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
      const saved = schedule
        ? await api.updateSchedule(schedule.id, payload)
        : await api.createSchedule({ project_id: draft.projectId, conversation_id: draft.conversationId, ...payload });
      onSaved(saved);
    } catch (cause) {
      const message = (cause as Error).message;
      const detail = message.includes("Conversation model is outside the authorized scope")
        ? t("schedules.chatModelUnauthorized")
        : message;
      setError(t("schedules.saveFailed", { message: detail }));
    } finally {
      setSaving(false);
    }
  }

  return <form className="schedule-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
    {showHeading && <div className="form-heading schedule-form-heading"><span className="eyebrow">{editing ? t("schedules.edit") : t("schedules.new")}</span><button type="button" onClick={onClose} title={t("common.close")} aria-label={t("common.close")}><X size={15} aria-hidden="true" /></button></div>}
    {lockedProjectId
      ? <div className="schedule-form-meta">
          <span>{t("schedules.project")}</span>
          <strong>{projectNames.get(draft.projectId) || draft.projectId}</strong>
          <span className="schedule-runs-hint">{t("schedules.projectLocked")}</span>
        </div>
      : <label>{t("schedules.project")}<select className="settings-select" aria-label={t("schedules.project")} value={draft.projectId} onChange={(event) => setDraft({ ...draft, projectId: event.target.value, conversationId: null })} required>{projects.map((item) => <option key={item.id} value={item.id}>{item.display_name}</option>)}</select></label>}
    {/* Where it runs: a chat of its own by default, or one the user already has. */}
    {lockedConversation
      ? <div className="schedule-form-meta">
          <span>{t("schedules.chat")}</span>
          <strong>{lockedConversation.title}</strong>
          <span className="schedule-runs-hint">{t("schedules.chatLocked")}</span>
        </div>
      : chatChoiceOffered && <label>{t("schedules.chat")}<select className="settings-select" aria-label={t("schedules.chat")} value={draft.conversationId ?? ""} onChange={(event) => setDraft({ ...draft, conversationId: event.target.value || null })}>
          <option value="">{t("schedules.chatNew")}</option>
          {(availableChats ?? []).map((chat) => <option key={chat.id} value={chat.id}>{chat.title}</option>)}
        </select>
        <small>{availableChats === null ? t("common.loading") : chatsError ?? t("schedules.chatHint")}</small>
      </label>}
    <label>{t("schedules.name")}<input aria-label={t("schedules.name")} required value={draft.name} placeholder={t("schedules.namePlaceholder")} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
    {/* Frequency and its one qualifying field share a row; a lone child fills it. */}
    <div className="schedule-form-columns">
      <label>{t("schedules.frequency")}<select className="settings-select" aria-label={t("schedules.frequency")} value={draft.schedule.frequency} onChange={(event) => updateSchedule({ frequency: event.target.value as ScheduleFrequency })}>{FREQUENCIES.map((frequency) => <option key={frequency} value={frequency}>{t(`schedules.frequency.${frequency}`)}</option>)}</select></label>
      {draft.schedule.frequency === "daily" || draft.schedule.frequency === "weekly" || draft.schedule.frequency === "monthly" ? <label>{t("schedules.atTime")}<input type="time" aria-label={t("schedules.atTime")} required value={timeFieldValue(draft.schedule)} onChange={(event) => setDraft({ ...draft, schedule: applyTimeField(draft.schedule, event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "hourly" ? <label>{t("schedules.minuteOfHour")}<input type="number" aria-label={t("schedules.minuteOfHour")} min={0} max={59} step={1} required value={draft.schedule.minute} onChange={(event) => updateSchedule({ minute: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "interval" ? <label>{t("schedules.intervalMinutes")}<input type="number" aria-label={t("schedules.intervalMinutes")} min={1} max={59} step={1} required value={draft.schedule.interval} onChange={(event) => updateSchedule({ interval: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "monthly" ? <label>{t("schedules.dayOfMonth")}<input type="number" aria-label={t("schedules.dayOfMonth")} min={1} max={31} step={1} required value={draft.schedule.dayOfMonth} onChange={(event) => updateSchedule({ dayOfMonth: Number(event.target.value) })} /></label> : null}
    </div>
    {draft.schedule.frequency === "weekly" ? <div className="schedule-weekdays" role="group" aria-label={t("schedules.weekdays")}>{days.map((label, index) => <button key={label} type="button" className={draft.schedule.weekdays.includes(index) ? "selected" : ""} aria-pressed={draft.schedule.weekdays.includes(index)} onClick={() => updateSchedule({ weekdays: draft.schedule.weekdays.includes(index) ? draft.schedule.weekdays.filter((day) => day !== index) : [...draft.schedule.weekdays, index] })}>{label}</button>)}</div> : null}
    {draft.schedule.frequency === "custom" ? <label>{t("schedules.customCron")}<input aria-label={t("schedules.customCron")} required value={draft.schedule.custom} placeholder="0 9 * * 1-5" onChange={(event) => updateSchedule({ custom: event.target.value })} /><small>{t("schedules.cronHint")}</small></label> : null}
    {/* Said back in words, then in cron syntax, on one line: it is the same answer twice. */}
    <p className="schedule-summary" role="status">
      {scheduleSummary(draft.schedule) && <span className="schedule-summary-text">{scheduleSummary(draft.schedule)}</span>}
      <span className="schedule-cron-line">{t("schedules.cronPreview", { cron })}</span>
    </p>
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
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="settings-save-footer">
      <button type="button" onClick={onClose} disabled={saving}>{t("common.cancel")}</button>
      <button type="submit" className="primary" disabled={saving || !draft.name.trim() || !draft.prompt.trim() || !cron.trim() || !!previewError}>{editing ? t("common.save") : t("schedules.create")}</button>
    </div>
  </form>;
}
