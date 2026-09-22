/**
 * Turns the schedule a user actually thinks in ("every day at 09:00", "every 15 minutes")
 * into the five-field expression the backend stores, and back again when editing.
 *
 * Cron stays the stored format — it is what the runtime validates and what the task list
 * shows — but nobody has to type it: a preset writes it, and a task saved as one of the
 * preset shapes reopens as that preset.
 */

export type ScheduleFrequency = "hourly" | "daily" | "weekly" | "monthly" | "interval" | "custom";

export type ScheduleDraft = {
  frequency: ScheduleFrequency;
  /** Minute of the hour, 0-59. */
  minute: number;
  /** Hour of the day, 0-23. */
  hour: number;
  /** 0 = Sunday … 6 = Saturday; only used by `weekly`. */
  weekdays: number[];
  /** 1-31; only used by `monthly`. */
  dayOfMonth: number;
  /** Minutes between runs; only used by `interval`. */
  interval: number;
  /** The raw expression; only used by `custom`. */
  custom: string;
};

export const DEFAULT_SCHEDULE_DRAFT: ScheduleDraft = {
  frequency: "daily",
  minute: 0,
  hour: 9,
  weekdays: [1],
  dayOfMonth: 1,
  interval: 15,
  custom: "",
};

const INTEGER_FIELD = /^\d{1,2}$/;
const STEP_FIELD = /^\*\/(\d{1,2})$/;
const WEEKDAY_LIST = /^[0-7](?:,[0-7])*$/;

function clamp(value: number, low: number, high: number) {
  if (!Number.isFinite(value)) return low;
  return Math.min(high, Math.max(low, Math.round(value)));
}

function fieldValue(field: string, low: number, high: number): number | null {
  if (!INTEGER_FIELD.test(field)) return null;
  const value = Number(field);
  return value >= low && value <= high ? value : null;
}

export function draftCron(draft: ScheduleDraft): string {
  const minute = clamp(draft.minute, 0, 59);
  const hour = clamp(draft.hour, 0, 23);
  switch (draft.frequency) {
    case "hourly":
      return `${minute} * * * *`;
    case "daily":
      return `${minute} ${hour} * * *`;
    case "weekly": {
      const days = draft.weekdays.length ? draft.weekdays : [1];
      const ordered = [...new Set(days.map((day) => clamp(day, 0, 6)))].sort((a, b) => a - b);
      return `${minute} ${hour} * * ${ordered.join(",")}`;
    }
    case "monthly":
      return `${minute} ${hour} ${clamp(draft.dayOfMonth, 1, 31)} * *`;
    case "interval":
      return `*/${clamp(draft.interval, 1, 59)} * * * *`;
    case "custom":
      return draft.custom.trim();
  }
}

/** The preset behind an expression, or `null` when it is not one of the preset shapes. */
export function presetFromCron(cron: string): ScheduleDraft | null {
  const fields = (cron || "").trim().split(/\s+/);
  if (fields.length !== 5) return null;
  const [minuteField, hourField, dayField, monthField, weekdayField] = fields;
  if (monthField !== "*") return null;

  const step = STEP_FIELD.exec(minuteField);
  if (step && hourField === "*" && dayField === "*" && weekdayField === "*") {
    const interval = Number(step[1]);
    return interval >= 1 && interval <= 59
      ? { ...DEFAULT_SCHEDULE_DRAFT, frequency: "interval", interval }
      : null;
  }

  const minute = fieldValue(minuteField, 0, 59);
  if (hourField === "*") {
    return minute !== null && dayField === "*" && weekdayField === "*"
      ? { ...DEFAULT_SCHEDULE_DRAFT, frequency: "hourly", minute }
      : null;
  }
  const hour = fieldValue(hourField, 0, 23);
  if (minute === null || hour === null) return null;

  if (dayField === "*" && weekdayField === "*") {
    return { ...DEFAULT_SCHEDULE_DRAFT, frequency: "daily", minute, hour };
  }
  if (dayField === "*" && WEEKDAY_LIST.test(weekdayField)) {
    const weekdays = [...new Set(weekdayField.split(",").map((day) => Number(day) % 7))].sort((a, b) => a - b);
    return { ...DEFAULT_SCHEDULE_DRAFT, frequency: "weekly", minute, hour, weekdays };
  }
  const dayOfMonth = fieldValue(dayField, 1, 31);
  if (dayOfMonth !== null && weekdayField === "*") {
    return { ...DEFAULT_SCHEDULE_DRAFT, frequency: "monthly", minute, hour, dayOfMonth };
  }
  return null;
}

/** Reopen a stored task in the preset UI, falling back to the raw expression. */
export function scheduleDraftFromCron(cron: string): ScheduleDraft {
  return presetFromCron(cron) ?? { ...DEFAULT_SCHEDULE_DRAFT, frequency: "custom", custom: (cron || "").trim() };
}

/** "09:05" for a `<input type="time">`, from the preset's hour and minute. */
export function timeFieldValue(draft: ScheduleDraft): string {
  return `${String(clamp(draft.hour, 0, 23)).padStart(2, "0")}:${String(clamp(draft.minute, 0, 59)).padStart(2, "0")}`;
}

export function applyTimeField(draft: ScheduleDraft, value: string): ScheduleDraft {
  const match = /^(\d{1,2}):(\d{1,2})$/.exec(value.trim());
  if (!match) return draft;
  return { ...draft, hour: clamp(Number(match[1]), 0, 23), minute: clamp(Number(match[2]), 0, 59) };
}

/** Weekday labels in the active locale, indexed 0 = Sunday. */
export function weekdayLabels(locale: string): string[] {
  return Array.from({ length: 7 }, (_, index) => {
    // 2024-01-07 is a Sunday, so index 0 lands on Sunday.
    const date = new Date(Date.UTC(2024, 0, 7 + index));
    return new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" }).format(date);
  });
}
