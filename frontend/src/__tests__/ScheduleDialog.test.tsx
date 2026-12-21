import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Project, type RuntimeRunEvent, type Schedule } from "../api";
import { ScheduleDialog } from "../ScheduleDialog";

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const task: Schedule = {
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
};

function mockApi() {
  vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: ["2026-09-23T01:00:00Z", "2026-09-24T01:00:00Z", "2026-09-25T01:00:00Z"] });
  vi.spyOn(api, "availableAgents").mockResolvedValue({ effective_agents: [] } as never);
  vi.spyOn(api, "availableSkills").mockResolvedValue({ effective_skills: [] } as never);
  vi.spyOn(api, "availableMcpServers").mockResolvedValue({ servers: [] } as never);
  vi.spyOn(api, "toolPackages").mockResolvedValue({ global_tools: [], project_tools: [] });
  vi.spyOn(api, "scheduleRuns").mockResolvedValue([
    { id: "run-1", status: "succeeded", started_at: "2026-09-22T01:00:00Z", finished_at: "2026-09-22T01:00:20Z", error_code: null, error_message: null },
  ]);
  const createSchedule = vi.spyOn(api, "createSchedule").mockResolvedValue(task);
  const updateSchedule = vi.spyOn(api, "updateSchedule").mockImplementation(async (id, input) => ({ ...task, id, ...input } as Schedule));
  const deleteSchedule = vi.spyOn(api, "deleteSchedule").mockResolvedValue({ deleted: task.id });
  const runScheduleNow = vi.spyOn(api, "runScheduleNow").mockResolvedValue({ message: {} as never, run: {} as never, queued: false });
  return { createSchedule, updateSchedule, deleteSchedule, runScheduleNow };
}

function noopProps() {
  return { onClose: vi.fn(), onSaved: vi.fn(), onToggled: vi.fn(), onDeleted: vi.fn() };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ScheduleDialog", () => {
  it("creates the task in the project whose menu opened it", async () => {
    const { createSchedule } = mockApi();
    const props = noopProps();
    const systemTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" {...props} />);

    // The daily default is enough for the expression; the dialog names the project it locks.
    expect(screen.getByRole("dialog", { name: "New scheduled task" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Project")).not.toBeInTheDocument();
    expect(document.querySelector(".schedule-form-meta strong")).toHaveTextContent("demo");
    expect(screen.getByText(/bound to this project and chat/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Nightly check" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Check the nightly build." } });
    expect(screen.getByRole("button", { name: "Create task" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(createSchedule).toHaveBeenCalledWith(expect.objectContaining({
      project_id: project.id,
      name: "Nightly check",
      prompt: "Check the nightly build.",
      timezone: systemTimezone,
      catch_up: true,
      capability_refs: [],
    })));
    expect(props.onSaved).toHaveBeenCalledWith(task);
  });

  it("closes without creating anything when cancelled", () => {
    const { createSchedule } = mockApi();
    const props = noopProps();

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" {...props} />);
    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Nightly check" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Check the nightly build." } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(props.onClose).toHaveBeenCalledOnce();
    expect(createSchedule).not.toHaveBeenCalled();
  });

  it("gives a new task a chat of its own unless one is picked", async () => {
    const { createSchedule } = mockApi();
    vi.spyOn(api, "schedules").mockResolvedValue([task]);
    vi.spyOn(api, "conversations").mockResolvedValue([
      { id: "chat-free", project_id: project.id, title: "Release checklist", lifecycle_state: "active", updated_at: "2026-09-22T00:00:00Z" },
      // Already carries the task above, so it cannot take another.
      { id: task.conversation_id, project_id: project.id, title: "Morning briefing", lifecycle_state: "active", updated_at: "2026-09-22T00:00:00Z" },
    ]);

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" {...noopProps()} />);

    const chatField = await screen.findByLabelText("Which chat it runs in");
    await waitFor(() => expect(within(chatField).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "A new chat (default)",
      "Release checklist",
    ]));

    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Release reminder" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Remind about the release." } });
    fireEvent.change(chatField, { target: { value: "chat-free" } });
    fireEvent.click(screen.getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(createSchedule).toHaveBeenCalledWith(expect.objectContaining({
      project_id: project.id,
      conversation_id: "chat-free",
    })));
  });

  it("asks for a new chat when no chat is picked", async () => {
    const { createSchedule } = mockApi();
    vi.spyOn(api, "schedules").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([]);

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" {...noopProps()} />);
    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Fresh chat" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Do the thing." } });
    fireEvent.click(screen.getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(createSchedule).toHaveBeenCalledWith(expect.objectContaining({ conversation_id: null })));
  });

  it("locks the chat when the task is added from that chat", async () => {
    const { createSchedule } = mockApi();
    const conversations = vi.spyOn(api, "conversations").mockResolvedValue([]);

    render(<ScheduleDialog
      projects={[project]}
      lockedProjectId={project.id}
      lockedConversation={{ id: "chat-1", title: "Release checklist" }}
      eyebrow="demo"
      {...noopProps()}
    />);

    // The chat is stated, not chosen: the entry point already decided it.
    expect(screen.queryByLabelText("Which chat it runs in")).not.toBeInTheDocument();
    expect(screen.getByText("Release checklist")).toBeInTheDocument();
    expect(screen.getByText(/runs in this chat/)).toBeInTheDocument();
    expect(conversations).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Release reminder" } });
    fireEvent.change(screen.getByLabelText("What should the agent do"), { target: { value: "Remind about the release." } });
    fireEvent.click(screen.getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(createSchedule).toHaveBeenCalledWith(expect.objectContaining({ conversation_id: "chat-1" })));
  });

  it("shows the state of the task a chat's menu opened", () => {
    mockApi();

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={task} {...noopProps()} />);

    // The header names the task, and the line under it answers "when does it run next?".
    expect(screen.getByRole("dialog", { name: "Morning briefing" })).toBeInTheDocument();
    expect(screen.getByText(/Next run:/)).toBeInTheDocument();
    expect(screen.getByText("Has not run yet")).toBeInTheDocument();
    // The form is the same one, already filled with the stored task.
    expect(screen.getByLabelText("Task name")).toHaveValue("Morning briefing");
    expect(screen.getByText("Runs on 0 9 * * *")).toBeInTheDocument();
  });

  it("pauses and resumes the task in place", async () => {
    const { updateSchedule } = mockApi();
    const props = noopProps();

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={task} {...props} />);
    fireEvent.click(screen.getByRole("switch", { name: "Morning briefing" }));

    await waitFor(() => expect(updateSchedule).toHaveBeenCalledWith("schedule-1", { enabled: false }));
    expect(props.onToggled).toHaveBeenCalledWith(expect.objectContaining({ enabled: false }));
    // The dialog stays open on the same task, now saying it is off.
    expect(screen.getByRole("switch", { name: "Morning briefing" })).toHaveAttribute("aria-checked", "false");
  });

  it("runs the task now and opens the chat it runs in", async () => {
    const { runScheduleNow } = mockApi();
    const onOpenConversation = vi.fn();

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={task} {...noopProps()} onOpenConversation={onOpenConversation} />);
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));

    await waitFor(() => expect(runScheduleNow).toHaveBeenCalledWith("schedule-1"));
    expect(onOpenConversation).toHaveBeenCalledWith(project.id, "conversation-1");

    fireEvent.click(screen.getByRole("button", { name: "Open the task chat" }));
    expect(onOpenConversation).toHaveBeenCalledTimes(2);
  });

  it("saves edits and reports the task it deleted", async () => {
    const { updateSchedule, deleteSchedule } = mockApi();
    const props = noopProps();
    vi.stubGlobal("confirm", vi.fn(() => true));

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={task} {...props} />);
    fireEvent.change(screen.getByLabelText("Task name"), { target: { value: "Morning briefing v2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateSchedule).toHaveBeenCalledWith("schedule-1", expect.objectContaining({ name: "Morning briefing v2" })));
    expect(props.onSaved).toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(deleteSchedule).toHaveBeenCalledWith("schedule-1"));
    expect(props.onDeleted).toHaveBeenCalledWith(task);
  });

  it("loads the run record on demand", async () => {
    mockApi();

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={task} {...noopProps()} />);
    expect(api.scheduleRuns).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Run history" }));

    await waitFor(() => expect(api.scheduleRuns).toHaveBeenCalledWith("schedule-1"));
    expect(await screen.findByText("Succeeded")).toBeInTheDocument();
  });

  it("refuses to run a task whose chat is archived", () => {
    const { runScheduleNow, updateSchedule } = mockApi();

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={{ ...task, enabled: false, chat_active: false }} {...noopProps()} />);

    expect(screen.getByText(/This task's chat is archived/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Morning briefing" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Run now" })).toBeDisabled();
    expect(runScheduleNow).not.toHaveBeenCalled();
    expect(updateSchedule).not.toHaveBeenCalled();
  });

  it("blocks Run now while a run is going, and follows the task until it can run again", async () => {
    const { runScheduleNow } = mockApi();
    let stored: Schedule = { ...task, outcome: "running" };
    vi.spyOn(api, "schedules").mockImplementation(async () => [stored]);
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });

    render(<ScheduleDialog projects={[project]} lockedProjectId={project.id} eyebrow="demo" schedule={stored} {...noopProps()} />);

    const runNow = screen.getByRole("button", { name: "Run now" });
    expect(runNow).toBeDisabled();
    expect(runNow).toHaveAttribute("title", expect.stringContaining("A Run is still going"));
    expect(runScheduleNow).not.toHaveBeenCalled();

    // The Run finishes: the dialog hears about it and the button comes back.
    stored = { ...task, outcome: "ok" };
    await act(async () => {
      push?.({ kind: "run.finished", conversation_id: task.conversation_id, run_id: "run-1", status: "succeeded" });
      await Promise.resolve();
    });

    await waitFor(() => expect(screen.getByRole("button", { name: "Run now" })).toBeEnabled());
  });
});
