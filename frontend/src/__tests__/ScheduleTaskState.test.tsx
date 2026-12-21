import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Project, type Schedule } from "../api";
import { ScheduleEnabledSwitch, ScheduleTaskState } from "../ScheduleTaskState";
import { useScheduleTaskActions } from "../useScheduleTaskActions";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

function makeSchedule(overrides: Partial<Schedule> = {}): Schedule {
  return {
    id: "schedule-1",
    project_id: project.id,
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
    next_runs: ["2026-09-23T01:00:00Z"],
    outcome: null,
    chat_active: true,
    ...overrides,
  };
}

/** Two cards sharing one actions instance, which is how the settings list uses it. */
function TwoTasksHarness({ resolve }: { resolve: (value: Schedule) => void }) {
  const actions = useScheduleTaskActions({});
  const first = makeSchedule();
  const second = makeSchedule({ id: "schedule-2", name: "Nightly check" });

  return <>
    <ScheduleEnabledSwitch schedule={first} actions={actions} />
    <button type="button" onClick={() => void actions.toggleEnabled(second)}>toggle second</button>
    <span data-testid="busy-first">{actions.busyIds.has(first.id) ? "busy" : "idle"}</span>
    <span data-testid="busy-second">{actions.busyIds.has(second.id) ? "busy" : "idle"}</span>
    <output onClick={() => resolve(second)} />
  </>;
}

describe("schedule task actions", () => {
  it("keeps one task's in-flight action from unblocking another's", async () => {
    let release: (value: Schedule) => void = () => undefined;
    vi.spyOn(api, "updateSchedule").mockImplementation(() => new Promise((resolve) => { release = resolve; }));

    render(<TwoTasksHarness resolve={() => undefined} />);
    // Task A's switch starts a request that does not settle yet.
    fireEvent.click(screen.getByRole("switch", { name: "Morning briefing" }));
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByTestId("busy-first")).toHaveTextContent("busy");

    // Task B is toggled while A is still in flight.
    fireEvent.click(screen.getByRole("button", { name: "toggle second" }));
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByTestId("busy-second")).toHaveTextContent("busy");

    // B settling must leave A marked busy: the bug this test pins.
    await act(async () => { release(makeSchedule({ id: "schedule-2", name: "Nightly check", enabled: false })); });
    expect(screen.getByTestId("busy-second")).toHaveTextContent("idle");
    expect(screen.getByTestId("busy-first")).toHaveTextContent("busy");
  });

  it("asks before deleting and reports a confirmed delete", async () => {
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    const deleteSchedule = vi.spyOn(api, "deleteSchedule").mockResolvedValue({ deleted: "schedule-1" });
    const onDeleted = vi.fn();

    function Harness() {
      const actions = useScheduleTaskActions({ onDeleted });
      const schedule = makeSchedule();
      return <ScheduleTaskState schedule={schedule} actions={actions} />;
    }

    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await act(async () => { await Promise.resolve(); });
    expect(confirm).toHaveBeenCalledOnce();
    expect(deleteSchedule).toHaveBeenCalledWith("schedule-1");
    expect(onDeleted).toHaveBeenCalledWith(expect.objectContaining({ id: "schedule-1" }));
  });

  it("does nothing when the delete confirmation is declined", async () => {
    vi.stubGlobal("confirm", vi.fn(() => false));
    const deleteSchedule = vi.spyOn(api, "deleteSchedule").mockResolvedValue({ deleted: "schedule-1" });

    function Harness() {
      const actions = useScheduleTaskActions({});
      return <ScheduleTaskState schedule={makeSchedule()} actions={actions} />;
    }

    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await act(async () => { await Promise.resolve(); });

    expect(deleteSchedule).not.toHaveBeenCalled();
  });

  it("lets a task whose chat is archived be opened, and says so on the button", () => {
    const onOpenChat = vi.fn();
    vi.spyOn(api, "deleteSchedule");
    function Harness() {
      const actions = useScheduleTaskActions({});
      return <ScheduleTaskState schedule={makeSchedule({ enabled: false, chat_active: false })} actions={actions} onOpenChat={onOpenChat} />;
    }

    render(<Harness />);
    const openChat = screen.getByRole("button", { name: "Open the task chat" });

    // Archived is readable: the reason it is out of the workspace is stated, not a dead button.
    expect(screen.getByText(/This task's chat is archived/)).toBeInTheDocument();
    expect(openChat).toBeEnabled();
    fireEvent.click(openChat);
    expect(onOpenChat).toHaveBeenCalledOnce();
  });

  it("keeps an action's error until the next action, not until the next refresh", async () => {
    vi.spyOn(api, "updateSchedule").mockRejectedValue(new Error("That chat is archived"));
    vi.stubGlobal("confirm", vi.fn(() => false));
    const states: (string | null)[] = [];

    function Harness({ schedule }: { schedule: Schedule }) {
      const actions = useScheduleTaskActions({});
      return <ScheduleTaskState schedule={schedule} actions={actions} showSwitch onError={(message) => states.push(message)} />;
    }

    const { rerender } = render(<Harness schedule={makeSchedule()} />);
    fireEvent.click(screen.getByRole("switch", { name: "Morning briefing" }));
    await act(async () => { await Promise.resolve(); });
    expect(states.at(-1)).toBe("That chat is archived");

    // A background refresh replaces the task object; the message the click produced stays.
    states.length = 0;
    rerender(<Harness schedule={makeSchedule({ outcome: "ok" })} />);
    expect(states).toEqual([]);

    // Starting another action is what clears it.
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(states).toEqual([null]);
  });

  it("says a paused task will not run instead of showing a stale next run", () => {
    function Harness() {
      const actions = useScheduleTaskActions({});
      return <ScheduleTaskState schedule={makeSchedule({ enabled: false, next_run_at: "2020-01-01T00:00:00Z" })} actions={actions} />;
    }

    render(<Harness />);

    expect(screen.getByText("Turned off; it will not run on its own")).toBeInTheDocument();
    expect(screen.queryByText(/Next run:/)).not.toBeInTheDocument();
  });

  it("shows the next run while the task can run", () => {
    function Harness() {
      const actions = useScheduleTaskActions({});
      return <ScheduleTaskState schedule={makeSchedule()} actions={actions} />;
    }

    render(<Harness />);

    expect(screen.getByText(/Next run:/)).toBeInTheDocument();
    expect(screen.queryByText("Turned off; it will not run on its own")).not.toBeInTheDocument();
  });
});
