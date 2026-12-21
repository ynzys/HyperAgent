import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConversationRow, type ConversationRowProps } from "../ConversationRow";
import { I18nProvider } from "../i18n";
import { LOCALE_STORAGE_KEY } from "../i18n/locale-resolver";
import type { Conversation, ImBinding, Schedule } from "../api";

beforeEach(() => window.localStorage.setItem(LOCALE_STORAGE_KEY, "en-US"));
afterEach(() => window.localStorage.clear());

const conversation: Conversation = {
  id: "conversation-1",
  project_id: "project-1",
  title: "Morning briefing",
  lifecycle_state: "active",
  updated_at: "2026-09-22T01:00:00Z",
};

function makeSchedule(overrides: Partial<Schedule> = {}): Schedule {
  return {
    id: "schedule-1",
    project_id: "project-1",
    conversation_id: conversation.id,
    name: "Daily digest",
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

function renderRow(props: Partial<ConversationRowProps> = {}) {
  const merged: ConversationRowProps = {
    item: conversation,
    selected: false,
    runActive: false,
    runStatus: null,
    schedule: null,
    scheduleBusy: false,
    onOpenSchedule: vi.fn(),
    onToggleSchedule: vi.fn(),
    menuOpen: false,
    renaming: false,
    renameValue: "",
    busy: false,
    onSelect: vi.fn(async () => {}),
    onToggleMenu: vi.fn(),
    onOpenMenu: vi.fn(),
    onBeginRename: vi.fn(),
    onRename: vi.fn(async () => {}),
    onRenameValueChange: vi.fn(),
    onCancelRename: vi.fn(),
    onArchive: vi.fn(async () => {}),
    onRestore: vi.fn(async () => {}),
    onDelete: vi.fn(),
    onPinToTop: vi.fn(),
    ...props,
  };
  return { ...render(<I18nProvider><ConversationRow {...merged} /></I18nProvider>), props: merged };
}

describe("ConversationRow IM binding marker", () => {
  const binding: ImBinding = {
    endpoint: { provider: "feishu", channel_id: "bot-a", subject_type: "group", subject_id: "chat-a", display_name: "Product group" },
    conversation_id: conversation.id,
    generation: 1,
    state: "active",
    bound_at: "2026-09-22T00:00:00Z",
  };

  it("shows a localized channel and endpoint label for one binding", () => {
    renderRow({ imBindings: [binding] });
    const marker = screen.getByLabelText("Feishu · Product group");
    expect(marker).toBeInTheDocument();
    expect(marker).toHaveTextContent("");
    expect(marker).toHaveAttribute("title", "Feishu · Product group");
  });

  it("shows the endpoint count for multiple bindings", () => {
    renderRow({ imBindings: [binding, { ...binding, endpoint: { ...binding.endpoint, provider: "dingtalk", channel_id: "bot-b" } }] });
    const marker = screen.getByLabelText("Feishu + DingTalk · 2");
    expect(marker).toHaveTextContent("");
    expect(marker).toHaveAttribute("title", "Feishu + DingTalk · 2");
  });

  it("hides the marker when no IM endpoint is bound", () => {
    renderRow();
    expect(document.querySelector(".conversation-im-status")).toBeNull();
  });

  it("hides IM status and management when IM is not configured", () => {
    renderRow({ imConfigured: false, imBindings: [binding], menuOpen: true, onManageImBindings: vi.fn() });

    expect(document.querySelector(".conversation-im-status")).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Manage IM connections" })).not.toBeInTheDocument();
  });
});

describe("ConversationRow saved title", () => {
  it("shows a saved title verbatim after the UI locale changes", () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
    renderRow({ item: { ...conversation, title: "New chat" } });

    expect(screen.getByText("New chat")).toBeInTheDocument();
  });
});

describe("ConversationRow unread run reminder", () => {
  it("shows a brand-colored completion dot and keeps the count available to the user", () => {
    renderRow({ unreadRunCount: 2, unreadRunStatus: "succeeded" });

    const row = screen.getByRole("button", { name: /Completed · 2/ });
    expect(row.querySelector(".conversation-unread-completion")).toBeInTheDocument();
    expect(row.querySelector(".conversation-unread-completion")).toHaveAttribute("title", "Completed · 2");
  });

  it("shows failed runs distinctly and keeps an active state in front", () => {
    const { rerender, props } = renderRow({ unreadRunCount: 1, unreadRunStatus: "failed" });
    expect(screen.getByText("Failed · 1")).toHaveClass("failed");

    rerender(<I18nProvider><ConversationRow {...props} runActive unreadRunCount={1} unreadRunStatus="failed" /></I18nProvider>);
    expect(screen.getByText("Running")).toBeInTheDocument();
    expect(screen.queryByText("Failed · 1")).not.toBeInTheDocument();
  });
});

describe("ConversationRow rename input", () => {
  it("focuses and selects the current conversation name", () => {
    renderRow({ renaming: true, renameValue: conversation.title });

    const input = screen.getByRole("textbox", { name: "Chat name" });
    expect(input).toHaveFocus();
    expect((input as HTMLInputElement).selectionStart).toBe(0);
    expect((input as HTMLInputElement).selectionEnd).toBe(conversation.title.length);
  });
});

describe("ConversationRow scheduled task marker", () => {
  it("leaves an ordinary chat unmarked", () => {
    renderRow();

    expect(document.querySelector(".conversation-schedule")).toBeNull();
    expect(screen.queryByRole("button", { name: "View scheduled task" })).not.toBeInTheDocument();
  });

  it("marks a scheduled chat and names the task, its next run and its state", () => {
    renderRow({ schedule: makeSchedule({ outcome: "needs_approval" }) });

    const marker = screen.getByRole("button", { name: /Waiting for your approval/ });
    expect(marker).toHaveClass("attention");
    expect(marker.getAttribute("title")).toContain("Daily digest");
    expect(marker.getAttribute("title")).toContain("Waiting for your approval");
    // The marker is the task's switch, so the label says what a click does.
    expect(marker.getAttribute("title")).toContain("Click to turn off");
    expect(marker).toHaveAttribute("aria-pressed", "true");
  });

  it("keeps the marker separate from the Run status beside it", () => {
    renderRow({ schedule: makeSchedule({ outcome: "running" }), runActive: true, runStatus: "running" });

    expect(screen.getByRole("button", { name: /Scheduled task/ })).toHaveClass("running");
    expect(document.querySelector(".conversation-schedule")?.getAttribute("title")).toContain("Running now");
    expect(screen.getByText("Running")).toBeInTheDocument();
  });

  it("reads a turned-off task as off and offers to turn it back on", () => {
    const onToggleSchedule = vi.fn();
    renderRow({ schedule: makeSchedule({ enabled: false }), onToggleSchedule });

    const marker = screen.getByRole("button", { name: /Scheduled task/ });
    expect(marker).toHaveClass("disabled");
    expect(marker.getAttribute("title")).toContain("turned off");
    expect(marker.getAttribute("title")).toContain("Click to enable");
    expect(marker).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(marker);

    expect(onToggleSchedule).toHaveBeenCalledWith(conversation, expect.objectContaining({ id: "schedule-1" }));
    // Clicking the switch must not also open the chat.
    expect(screen.getByRole("button", { name: /Morning briefing, updated/ })).toBeInTheDocument();
  });

  it("turns a running task off from its marker", () => {
    const onToggleSchedule = vi.fn();
    renderRow({ schedule: makeSchedule(), onToggleSchedule });

    fireEvent.click(screen.getByRole("button", { name: /Click to turn off/ }));

    expect(onToggleSchedule).toHaveBeenCalledTimes(1);
  });

  it("blocks the marker while the toggle is in flight and while the chat is gone", () => {
    const onToggleSchedule = vi.fn();
    const { unmount } = renderRow({ schedule: makeSchedule(), scheduleBusy: true, onToggleSchedule });
    expect(screen.getByRole("button", { name: /Scheduled task/ })).toBeDisabled();
    expect(onToggleSchedule).not.toHaveBeenCalled();
    unmount();

    renderRow({ schedule: makeSchedule({ enabled: false, chat_active: false }), onToggleSchedule });
    const marker = screen.getByRole("button", { name: /Scheduled task/ });
    expect(marker).toBeDisabled();
    expect(marker.getAttribute("title")).toContain("Its chat or project is archived");
    fireEvent.click(marker);
    expect(onToggleSchedule).not.toHaveBeenCalled();
  });

  it("opens the task's settings from the row menu", () => {
    const onOpenSchedule = vi.fn();
    renderRow({ schedule: makeSchedule(), menuOpen: true, onOpenSchedule });

    fireEvent.click(screen.getByRole("menuitem", { name: "View scheduled task" }));

    expect(onOpenSchedule).toHaveBeenCalledWith(conversation);
  });

  it("offers to add a task to a chat that has none", () => {
    const onAddSchedule = vi.fn();
    renderRow({ menuOpen: true, onAddSchedule });

    fireEvent.click(screen.getByRole("menuitem", { name: "Add scheduled task" }));

    expect(onAddSchedule).toHaveBeenCalledWith(conversation);
    expect(screen.queryByRole("menuitem", { name: "View scheduled task" })).not.toBeInTheDocument();
  });

  it("opens the selected chat's IM binding controls from its action menu", () => {
    const onManageImBindings = vi.fn();
    renderRow({ menuOpen: true, onManageImBindings });

    fireEvent.click(screen.getByRole("menuitem", { name: "Manage IM connections" }));

    expect(onManageImBindings).toHaveBeenCalledWith(conversation);
  });

  it("offers the view instead of the add once a chat has a task", () => {
    renderRow({ schedule: makeSchedule(), menuOpen: true });

    expect(screen.getByRole("menuitem", { name: "View scheduled task" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Add scheduled task" })).not.toBeInTheDocument();
  });

  it("does not offer to schedule an archived chat", () => {
    renderRow({ item: { ...conversation, lifecycle_state: "archived" }, menuOpen: true, onAddSchedule: vi.fn() });

    expect(screen.queryByRole("menuitem", { name: "Add scheduled task" })).not.toBeInTheDocument();
  });
});
