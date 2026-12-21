import { describe, expect, it } from "vitest";
import type { Schedule } from "../api";
import { scheduleIndex, scheduleMarkerState } from "../schedule-marker";

function makeSchedule(overrides: Partial<Schedule> = {}): Schedule {
  return {
    id: "schedule-1",
    project_id: "project-1",
    conversation_id: "conversation-1",
    name: "Morning briefing",
    prompt: "Summarize yesterday.",
    cron: "0 9 * * *",
    timezone: "Asia/Shanghai",
    enabled: true,
    catch_up: true,
    capability_refs: [],
    agent_mode: null,
    skill_ref: null,
    next_run_at: "2026-09-23T01:00:00Z",
    last_run_at: null,
    last_run_id: null,
    last_status: null,
    last_error: null,
    consecutive_failures: 0,
    created_at: "2026-09-22T00:00:00Z",
    updated_at: "2026-09-22T00:00:00Z",
    next_runs: [],
    outcome: null,
    chat_active: true,
    ...overrides,
  };
}

describe("scheduleMarkerState", () => {
  it("keeps an ordinary task quiet", () => {
    expect(scheduleMarkerState(makeSchedule())).toBe("idle");
    expect(scheduleMarkerState(makeSchedule({ outcome: "ok" }))).toBe("idle");
  });

  it("calls out the states that want the user", () => {
    expect(scheduleMarkerState(makeSchedule({ outcome: "running" }))).toBe("running");
    expect(scheduleMarkerState(makeSchedule({ outcome: "needs_approval" }))).toBe("attention");
    expect(scheduleMarkerState(makeSchedule({ outcome: "failed" }))).toBe("attention");
  });

  it("reads a turned-off task as off, never as running or waiting", () => {
    expect(scheduleMarkerState(makeSchedule({ enabled: false, outcome: "running" }))).toBe("disabled");
    expect(scheduleMarkerState(makeSchedule({ enabled: false, outcome: "needs_approval" }))).toBe("disabled");
  });
});

describe("scheduleIndex", () => {
  it("keys tasks by the chat they drive", () => {
    const index = scheduleIndex([makeSchedule(), makeSchedule({ id: "schedule-2", conversation_id: "conversation-2" })]);

    expect([...index.keys()]).toEqual(["conversation-1", "conversation-2"]);
    expect(index.get("conversation-2")?.id).toBe("schedule-2");
  });

  it("prefers the enabled task when a chat somehow holds two", () => {
    const off = makeSchedule({ id: "schedule-off", enabled: false });
    const on = makeSchedule({ id: "schedule-on" });

    expect(scheduleIndex([off, on]).get("conversation-1")?.id).toBe("schedule-on");
    expect(scheduleIndex([on, off]).get("conversation-1")?.id).toBe("schedule-on");
  });
});
