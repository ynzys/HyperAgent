import { describe, expect, it } from "vitest";
import {
  applyTimeField,
  DEFAULT_SCHEDULE_DRAFT,
  draftCron,
  presetFromCron,
  scheduleDraftFromCron,
  timeFieldValue,
  weekdayLabels,
} from "../schedule-presets";

describe("schedule presets", () => {
  it("writes the expression a user's choice means", () => {
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "daily", hour: 9, minute: 0 })).toBe("0 9 * * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "daily", hour: 7, minute: 30 })).toBe("30 7 * * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "hourly", minute: 15 })).toBe("15 * * * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "weekly", hour: 9, minute: 0, weekdays: [1, 3, 5] })).toBe("0 9 * * 1,3,5");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "monthly", hour: 8, minute: 5, dayOfMonth: 1 })).toBe("5 8 1 * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "interval", interval: 15 })).toBe("*/15 * * * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "custom", custom: " 0 9 * * 1-5 " })).toBe("0 9 * * 1-5");
  });

  it("falls back to a weekday rather than producing an expression that never runs", () => {
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "weekly", weekdays: [], hour: 9, minute: 0 })).toBe("0 9 * * 1");
  });

  it("reopens a preset-shaped task as that preset", () => {
    expect(presetFromCron("0 9 * * *")).toMatchObject({ frequency: "daily", hour: 9, minute: 0 });
    expect(presetFromCron("15 * * * *")).toMatchObject({ frequency: "hourly", minute: 15 });
    expect(presetFromCron("*/20 * * * *")).toMatchObject({ frequency: "interval", interval: 20 });
    expect(presetFromCron("0 9 * * 1,5")).toMatchObject({ frequency: "weekly", weekdays: [1, 5] });
    expect(presetFromCron("0 9 * * 7")).toMatchObject({ frequency: "weekly", weekdays: [0] });
    expect(presetFromCron("5 8 1 * *")).toMatchObject({ frequency: "monthly", dayOfMonth: 1 });
  });

  it("keeps anything the presets cannot express as a raw expression", () => {
    for (const cron of ["0 9 * * 1-5", "0 9,18 * * *", "0 9 1 * 1", "0 0 29 2 *"]) {
      expect(presetFromCron(cron)).toBeNull();
      expect(scheduleDraftFromCron(cron)).toEqual({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "custom", custom: cron });
    }
  });

  it("round-trips every preset through the expression", () => {
    const drafts = [
      { ...DEFAULT_SCHEDULE_DRAFT, frequency: "daily" as const, hour: 23, minute: 59 },
      { ...DEFAULT_SCHEDULE_DRAFT, frequency: "hourly" as const, minute: 5 },
      { ...DEFAULT_SCHEDULE_DRAFT, frequency: "interval" as const, interval: 1 },
      { ...DEFAULT_SCHEDULE_DRAFT, frequency: "weekly" as const, hour: 0, minute: 0, weekdays: [0, 6] },
      { ...DEFAULT_SCHEDULE_DRAFT, frequency: "monthly" as const, hour: 12, minute: 30, dayOfMonth: 28 },
    ];
    for (const draft of drafts) {
      expect(scheduleDraftFromCron(draftCron(draft))).toEqual(draft);
    }
  });

  it("clamps what a number input can overshoot", () => {
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "hourly", minute: 99 })).toBe("59 * * * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "interval", interval: 0 })).toBe("*/1 * * * *");
    expect(draftCron({ ...DEFAULT_SCHEDULE_DRAFT, frequency: "monthly", dayOfMonth: 40 })).toBe("0 9 31 * *");
  });

  it("moves a time input value in and out of the draft", () => {
    const draft = { ...DEFAULT_SCHEDULE_DRAFT, hour: 7, minute: 5 };
    expect(timeFieldValue(draft)).toBe("07:05");
    expect(applyTimeField(draft, "18:45")).toMatchObject({ hour: 18, minute: 45 });
    expect(applyTimeField(draft, "")).toEqual(draft);
  });

  it("names the weekdays in the active locale, starting on Sunday", () => {
    expect(weekdayLabels("en-US")[0]).toMatch(/^Sun/);
    expect(weekdayLabels("zh-CN")[1]).toMatch(/^周/);
    expect(weekdayLabels("en-US")).toHaveLength(7);
  });
});
