import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScheduleSettings } from "../ScheduleSettings";
import { api, type Project, type RuntimeRunEvent, type Schedule } from "../api";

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
    next_run_at: "2026-09-23T01:00:00Z",
    last_run_at: null,
    last_run_id: null,
    last_status: null,
    last_error: null,
    consecutive_failures: 0,
    created_at: "2026-09-22T00:00:00Z",
    updated_at: "2026-09-22T00:00:00Z",
    next_runs: ["2026-09-23T01:00:00Z", "2026-09-24T01:00:00Z", "2026-09-25T01:00:00Z"],
    outcome: null,
    chat_active: true,
    ...overrides,
  };
}

function mockApi(schedules: Schedule[] = []) {
  vi.spyOn(api, "schedules").mockResolvedValue(schedules);
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: ["2026-09-23T01:00:00Z", "2026-09-24T01:00:00Z", "2026-09-25T01:00:00Z"] });
  vi.spyOn(api, "createSchedule").mockImplementation(async (input) => makeSchedule({ id: "created", name: input.name, cron: input.cron, capability_refs: input.capability_refs || [] }));
  vi.spyOn(api, "updateSchedule").mockImplementation(async (id, input) => makeSchedule({ id, ...input } as Partial<Schedule>));
  vi.spyOn(api, "deleteSchedule").mockResolvedValue({ deleted: "schedule-1" });
  vi.spyOn(api, "runScheduleNow").mockResolvedValue({ message: {} as never, run: {} as never, queued: false });
  vi.spyOn(api, "scheduleRuns").mockResolvedValue([
    { id: "run-2", status: "succeeded", started_at: "2026-09-22T08:05:00Z", finished_at: "2026-09-22T08:05:30Z", error_code: null, error_message: null },
    { id: "run-1", status: "failed", started_at: "2026-09-22T08:00:00Z", finished_at: "2026-09-22T08:00:10Z", error_code: "model_error", error_message: "Set OPENAI_API_KEY to run Test." },
  ]);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ScheduleSettings", () => {
  it("lists tasks with their next run, status and reason", async () => {
    mockApi([
      makeSchedule(),
      makeSchedule({
        id: "schedule-2",
        name: "Nightly check",
        enabled: false,
        last_status: "skipped",
        last_run_at: "2026-09-22T00:00:00Z",
        last_error: "The previous Run of this task was still going, so this occurrence was skipped.",
      }),
    ]);

    render(<ScheduleSettings project={project} />);

    expect(await screen.findByText("Morning briefing")).toBeInTheDocument();
    expect(screen.getByText("Nightly check")).toBeInTheDocument();
    expect(screen.getByText("Has not run yet")).toBeInTheDocument();
    expect(screen.getByText(/Skipped/)).toBeInTheDocument();
    expect(screen.getByText(/still going/)).toBeInTheDocument();
    expect(api.schedules).toHaveBeenCalled();
  });

  it("renders the permission notice so an unattended task is never a surprise", async () => {
    mockApi();

    render(<ScheduleSettings project={project} />);

    expect(await screen.findByText(/uses its project's permissions/)).toBeInTheDocument();
    expect(screen.getByText("No scheduled tasks yet.")).toBeInTheDocument();
  });

  it("previews the next runs for the schedule the user picked", async () => {
    mockApi();
    const { container } = render(<ScheduleSettings project={project} />);
    await screen.findByText("No scheduled tasks yet.");

    fireEvent.click(screen.getByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Weekly digest" } });
    fireEvent.change(screen.getByLabelText("How often"), { target: { value: "interval" } });
    fireEvent.change(screen.getByLabelText("Every (minutes)"), { target: { value: "15" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Write the digest." } });

    await waitFor(() => expect(api.previewSchedule).toHaveBeenCalledWith("*/15 * * * *", expect.any(String)), { timeout: 2000 });
    expect(await screen.findByText("Next three runs")).toBeInTheDocument();
    await waitFor(() => expect(container.querySelectorAll(".schedule-preview li")).toHaveLength(3));
  });

  it("says the schedule back in the user's own words", async () => {
    mockApi();
    render(<ScheduleSettings project={project} />);
    await screen.findByText("No scheduled tasks yet.");

    fireEvent.click(screen.getByRole("button", { name: "New task" }));
    // Default: every day at 09:00.
    expect(await screen.findByText("Every day at 09:00 AM")).toBeInTheDocument();
    expect(screen.getByText("Runs on 0 9 * * *")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("How often"), { target: { value: "weekly" } });
    fireEvent.change(screen.getByLabelText("At what time"), { target: { value: "07:30" } });
    fireEvent.click(screen.getByRole("button", { name: "Wed" }));

    // The weekday list punctuation is locale-owned (Intl.ListFormat), so assert the parts.
    const summary = await screen.findByText(/Every Mon/);
    expect(summary.textContent).toContain("Wed");
    expect(summary.textContent).toContain("07:30");
    expect(screen.getByText("Runs on 30 7 * * 1,3")).toBeInTheDocument();
  });

  it("blocks saving while a custom expression cannot be parsed", async () => {
    mockApi();
    vi.spyOn(api, "previewSchedule").mockRejectedValue(new Error("day of week: 'MONDAY' is not supported"));
    render(<ScheduleSettings project={project} />);
    await screen.findByText("No scheduled tasks yet.");

    fireEvent.click(screen.getByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Broken" } });
    fireEvent.change(screen.getByLabelText("How often"), { target: { value: "custom" } });
    fireEvent.change(screen.getByLabelText("Time expression"), { target: { value: "0 9 * * MONDAY" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Never runs." } });

    expect(await screen.findByText(/is not supported/, undefined, { timeout: 2000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create task" })).toBeDisabled();
  });

  it("creates a task with the project, zone and catch-up choice", async () => {
    mockApi();
    render(<ScheduleSettings project={project} />);
    await screen.findByText("No scheduled tasks yet.");

    fireEvent.click(screen.getByRole("button", { name: "New task" }));
    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Weekly digest" } });
    fireEvent.change(screen.getByLabelText("At what time"), { target: { value: "07:30" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Write the digest." } });
    fireEvent.click(screen.getByRole("button", { name: "Web search" }));
    fireEvent.click(screen.getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(api.createSchedule).toHaveBeenCalledWith(expect.objectContaining({
      project_id: project.id,
      name: "Weekly digest",
      cron: "30 7 * * *",
      prompt: "Write the digest.",
      catch_up: true,
      capability_refs: ["builtin:web-access"],
    })));
    expect(await screen.findByText("Weekly digest")).toBeInTheDocument();
  });

  it("reopens an existing task as the preset it was created from", async () => {
    mockApi([makeSchedule({ cron: "0 9 * * 1,5" })]);
    render(<ScheduleSettings project={project} />);
    await screen.findByText("Morning briefing");

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    expect(await screen.findByLabelText("How often")).toHaveValue("weekly");
    expect(screen.getByLabelText("At what time")).toHaveValue("09:00");
    expect(screen.getByRole("button", { name: "Mon" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Fri" })).toHaveAttribute("aria-pressed", "true");

    // The close button in the form heading collapses it too.
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(document.querySelector(".schedule-form")).toBeNull());
  });

  it("says out loud when an unattended run needs the user", async () => {
    mockApi([
      makeSchedule({ id: "needs-approval", name: "Needs approval", outcome: "needs_approval" }),
      makeSchedule({ id: "failed", name: "Failed task", outcome: "failed" }),
      makeSchedule({ id: "ok", name: "Fine task", outcome: "ok" }),
    ]);

    render(<ScheduleSettings project={project} />);

    expect(await screen.findByText("Waiting for your approval")).toBeInTheDocument();
    expect(screen.getByText("Last run failed")).toBeInTheDocument();
    // A healthy run needs no badge: the status line already says what happened.
    expect(screen.queryByText("Ran on schedule")).not.toBeInTheDocument();
  });

  it("shows the run record inside the card and the bound project while editing", async () => {
    mockApi([makeSchedule()]);
    render(<ScheduleSettings project={project} />);
    await screen.findByText("Morning briefing");

    // The record is one click away, so "did it run?" never needs the sidebar.
    fireEvent.click(screen.getByRole("button", { name: "Run history" }));
    expect(await screen.findByText("The most recent runs in this task's chat.")).toBeInTheDocument();
    expect(api.scheduleRuns).toHaveBeenCalledWith("schedule-1");
    expect(await screen.findByText("Succeeded")).toBeInTheDocument();
    expect(screen.getByText("Run failed")).toBeInTheDocument();
    expect(screen.getByText("Set OPENAI_API_KEY to run Test.")).toBeInTheDocument();

    // Editing names the workspace the task is bound to instead of hiding it.
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const meta = await waitFor(() => {
      const row = document.querySelector(".schedule-form-meta");
      expect(row).not.toBeNull();
      return row as HTMLElement;
    });
    expect(meta.textContent).toContain("Project");
    expect(meta.textContent).toContain("demo");
    expect(meta.textContent).toContain("bound to this project and chat");

    // The card itself collapses the form, so nobody has to scroll to the footer button.
    fireEvent.click(screen.getByRole("button", { name: "Collapse" }));
    await waitFor(() => expect(document.querySelector(".schedule-form")).toBeNull());
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
  });

  it("reacts to a pushed Run event so a scheduler-started run shows up", async () => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    mockApi([makeSchedule()]);
    render(<ScheduleSettings project={project} />);
    const before = vi.mocked(api.schedules).mock.calls.length;

    await act(async () => {
      push?.({ kind: "run.finished", conversation_id: "conversation-1", run_id: "run-1", status: "succeeded" });
    });

    expect(vi.mocked(api.schedules).mock.calls.length).toBeGreaterThan(before);
    expect(screen.getByText("Morning briefing")).toBeInTheDocument();
  });

  it("keeps the record collapsed until it is asked for", async () => {
    mockApi([makeSchedule()]);
    render(<ScheduleSettings project={project} />);
    await screen.findByText("Morning briefing");

    expect(api.scheduleRuns).not.toHaveBeenCalled();
  });

  it("toggles, deletes and opens the task chat", async () => {
    const schedule = makeSchedule();
    mockApi([schedule]);
    const onOpenConversation = vi.fn();
    render(<ScheduleSettings project={project} onOpenConversation={onOpenConversation} />);
    await screen.findByText("Morning briefing");

    fireEvent.click(screen.getByRole("switch", { name: "Morning briefing" }));
    await waitFor(() => expect(api.updateSchedule).toHaveBeenCalledWith("schedule-1", { enabled: false }));

    fireEvent.click(screen.getByRole("button", { name: "Open the task chat" }));
    expect(onOpenConversation).toHaveBeenCalledWith(project.id, "conversation-1");

    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await waitFor(() => expect(api.runScheduleNow).toHaveBeenCalledWith("schedule-1"));

    vi.stubGlobal("confirm", vi.fn(() => true));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(api.deleteSchedule).toHaveBeenCalledWith("schedule-1"));
    await waitFor(() => expect(screen.queryByText("Morning briefing")).not.toBeInTheDocument());
  });

  it("highlights the task a chat's marker asked for", async () => {
    mockApi([makeSchedule(), makeSchedule({ id: "schedule-2", name: "Nightly check", conversation_id: "conversation-2" })]);
    render(<ScheduleSettings project={project} focusScheduleId="schedule-2" />);

    await screen.findByText("Nightly check");
    const items = [...document.querySelectorAll(".schedule-item")];
    expect(items.map((item) => item.classList.contains("focused"))).toEqual([false, true]);
  });

  it("pauses the controls of a task whose chat is archived", async () => {
    mockApi([makeSchedule({ name: "Archived chat task", enabled: false, chat_active: false })]);
    render(<ScheduleSettings project={project} />);
    await screen.findByText("Archived chat task");

    expect(screen.getByText(/This task's chat is archived/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Archived chat task" })).toBeDisabled();

    const runNow = screen.getByRole("button", { name: "Run now" });
    expect(runNow).toBeDisabled();
    expect(runNow).toHaveAttribute("title", "Its chat or project is archived, so this task can neither be enabled nor run on demand.");
    fireEvent.click(runNow);

    expect(api.runScheduleNow).not.toHaveBeenCalled();
    expect(api.updateSchedule).not.toHaveBeenCalled();
  });
});
