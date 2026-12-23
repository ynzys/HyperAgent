import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App, mergePendingConversationResults, queuedMessageCount } from "../App";
import { ACCENT_STORAGE_KEY, LAYOUT_STORAGE_KEY, THEME_STORAGE_KEY } from "../product";
import { api, ApiError, type Conversation, type Detail, type ImFeishuChannel, type ImStatusEvent, type Project, type McpServerDescriptor, type RuntimeRunEvent, type Schedule, type SendResult } from "../api";
import { createInitialState } from "../app-state";
import { RUN_REMINDERS_STORAGE_KEY, type UnreadRunReminder } from "../run-reminders";

const nativeRuntime = vi.hoisted(() => ({ enabled: false }));
const initialGetBoundingClientRect = Object.getOwnPropertyDescriptor(Element.prototype, "getBoundingClientRect");
vi.mock("@tauri-apps/api/core", async (importOriginal) => ({
  ...await importOriginal<typeof import("@tauri-apps/api/core")>(),
  isTauri: () => nativeRuntime.enabled,
}));
vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(async () => () => undefined),
}));
vi.mock("@tauri-apps/api/window", async (importOriginal) => ({
  ...await importOriginal<typeof import("@tauri-apps/api/window")>(),
  getCurrentWindow: () => ({
    setOverlayIcon: vi.fn().mockResolvedValue(undefined),
    minimize: vi.fn().mockResolvedValue(undefined),
    close: vi.fn().mockResolvedValue(undefined),
  }),
}));
vi.mock("../useStartupUpdateCheck", () => ({
  useStartupUpdateCheck: () => undefined,
  clearUpdateInstalling: vi.fn(),
  clearUpdateProgress: vi.fn(),
  getPendingUpdate: vi.fn().mockResolvedValue(null),
  installDownloaded: vi.fn().mockResolvedValue(undefined),
  onUpdateDownloaded: vi.fn().mockResolvedValue(() => {}),
}));

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const conversation: Conversation = {
  id: "conversation-1",
  project_id: project.id,
  title: "Existing chat",
  lifecycle_state: "active",
  updated_at: "2026-07-29T00:00:00Z",
};

const secondProject: Project = {
  id: "project-2",
  canonical_path: "C:/workspace/second",
  display_name: "Second",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const secondConversation: Conversation = {
  id: "conversation-2",
  project_id: secondProject.id,
  title: "Second chat",
  lifecycle_state: "active",
  updated_at: "2026-07-29T01:00:00Z",
};

const configuredImChannel: ImFeishuChannel = {
  provider: "feishu",
  channel_id: "bot-a",
  name: "Bot A",
  app_id: "app-a",
  enabled: true,
  app_secret_configured: true,
  status: "running",
  status_error: null,
  discovered_endpoint_count: 0,
  updated_at: "2026-09-23T00:00:00Z",
};

const archivedConversation: Conversation = {
  id: "conversation-archived",
  project_id: project.id,
  title: "Archived chat",
  lifecycle_state: "archived",
  updated_at: "2026-07-29T02:00:00Z",
};

const detail: Detail = {
  conversation,
  messages: [{ id: "message-1", role: "assistant", content: "Existing response", state: "completed", created_at: "2026-07-29T00:00:00Z" }],
  runs: [],
  approvals: [],
  artifacts: [],
};

const scheduledTask: Schedule = {
  id: "schedule-1",
  project_id: project.id,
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
  next_runs: ["2026-09-23T01:00:00Z", "2026-09-24T01:00:00Z", "2026-09-25T01:00:00Z"],
  outcome: null,
  chat_active: true,
};

describe("pending conversation results", () => {
  it("merges sent messages and queued Runs into a stale conversation detail", () => {
    const merged = mergePendingConversationResults(detail, [{
      message: {
        id: "message-queued",
        run_id: "run-queued",
        role: "user",
        content: "Second pending message",
        state: "complete",
        created_at: "2026-07-29T00:01:00Z",
      },
      run: {
        id: "run-queued",
        trigger_message_id: "message-queued",
        status: "queued",
        sequence: 2,
        capability_summary: null,
        side_effect_event_count: 0,
      },
    }]);

    expect(merged.messages.map((message) => message.content)).toEqual(["Existing response", "Second pending message"]);
    expect(merged.runs.map((run) => run.id)).toEqual(["run-queued"]);
  });

  it("counts only unsent drafts while submitted messages wait for a run", () => {
    const first = { id: "message-queued-1", run_id: "run-queued", role: "user" as const, content: "First", state: "complete", created_at: "2026-07-29T00:01:00Z" };
    const second = { ...first, id: "message-queued-2", content: "Second" };
    const queuedDetail: Detail = {
      ...detail,
      messages: [...detail.messages, first, second],
      runs: [{ id: "run-queued", trigger_message_id: first.id, status: "queued", sequence: 2, capability_summary: null, side_effect_event_count: 0 }],
    };

    expect(queuedMessageCount(queuedDetail)).toBe(0);
    expect(queuedMessageCount({ ...queuedDetail, queued_input_drafts: [{
      id: "draft", conversation_id: "conversation-1", created_at: first.created_at, attachments: [],
      payload: { content: "Unsent", attachment_ids: [], capability_refs: [], use_model_default: false },
    }] })).toBe(1);
    expect(queuedMessageCount(null)).toBe(0);
  });
});

describe("App transcript scrolling", () => {
  const scrollHeight = Object.getOwnPropertyDescriptor(HTMLDivElement.prototype, "scrollHeight");
  const clientHeight = Object.getOwnPropertyDescriptor(HTMLDivElement.prototype, "clientHeight");
  const scrollTop = Object.getOwnPropertyDescriptor(HTMLDivElement.prototype, "scrollTop");

  beforeEach(() => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    });
  });

  afterEach(() => {
    nativeRuntime.enabled = false;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    window.localStorage.clear();
    if (initialGetBoundingClientRect) Object.defineProperty(Element.prototype, "getBoundingClientRect", initialGetBoundingClientRect);
    if (scrollHeight) Object.defineProperty(HTMLDivElement.prototype, "scrollHeight", scrollHeight);
    if (clientHeight) Object.defineProperty(HTMLDivElement.prototype, "clientHeight", clientHeight);
    if (scrollTop) Object.defineProperty(HTMLDivElement.prototype, "scrollTop", scrollTop);
  });

  it("restores the last available conversation and its owning project on startup", async () => {
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: secondProject.id, conversationId: secondConversation.id }));
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === secondProject.id ? [secondConversation] : [conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail, conversation: secondConversation, messages: [{ ...detail.messages[0], content: "Restored response" }] });

    render(<App />);

    expect(await screen.findByText("Restored response")).toBeInTheDocument();
    expect(screen.getByText("Second", { selector: ".conversation-title .eyebrow" })).toBeInTheDocument();
    expect(api.conversation).toHaveBeenCalledWith(secondConversation.id);
  });

  it("restores the most recently updated active conversation when no remembered conversation exists", async () => {
    nativeRuntime.enabled = true;
    vi.spyOn(api, "waitForRuntime").mockResolvedValue();
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === secondProject.id ? [secondConversation] : [conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail, conversation: secondConversation, messages: [{ ...detail.messages[0], content: "Latest response" }] });

    render(<App />);

    expect(await screen.findByText("Latest response")).toBeInTheDocument();
    expect(screen.getByText("Second", { selector: ".conversation-title .eyebrow" })).toBeInTheDocument();
  });

  it("keeps the current transcript visible and inert while another chat in the same project loads", async () => {
    const nextConversation: Conversation = { ...conversation, id: "conversation-next", title: "Next chat" };
    let resolveNextConversation!: (value: Detail) => void;
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation, nextConversation]);
    vi.spyOn(api, "conversation").mockImplementation((id) => id === conversation.id
      ? Promise.resolve(detail)
      : new Promise((resolve) => { resolveNextConversation = resolve; }));

    render(<App />);
    expect(await screen.findByText("Existing response")).toBeInTheDocument();
    fireEvent.click(await screen.findByText("Next chat"));

    expect(screen.getByText("Existing response")).toBeInTheDocument();
    expect(screen.getByText("Loading chat...")).toBeInTheDocument();
    expect(document.querySelector(".conversation-content")).toHaveAttribute("inert");

    await act(async () => resolveNextConversation({
      ...detail,
      conversation: nextConversation,
      messages: [{ ...detail.messages[0], id: "next-message", content: "Next response" }],
    }));

    expect(await screen.findByText("Next response")).toBeInTheDocument();
    expect(screen.queryByText("Existing response")).not.toBeInTheDocument();
    expect(document.querySelector(".conversation-content")).not.toHaveAttribute("inert");
  });

  it("keeps another conversation's unread completion dot when one chat is opened and the list refreshes", async () => {
    const firstUnread: Conversation = { ...conversation, id: "conversation-unread-1", title: "First unread" };
    const reminders: UnreadRunReminder[] = [
      { conversationId: conversation.id, runId: "run-current-unread", status: "succeeded" },
      { conversationId: firstUnread.id, runId: "run-unread-1", status: "succeeded" },
    ];
    vi.spyOn(document, "hasFocus").mockReturnValue(false);
    window.localStorage.setItem(RUN_REMINDERS_STORAGE_KEY, JSON.stringify(reminders));
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation, firstUnread]);
    vi.spyOn(api, "conversation").mockImplementation(async (conversationId) => ({
      ...detail,
      conversation: [conversation, firstUnread].find((item) => item.id === conversationId) || conversation,
    }));

    render(<App />);

    const firstRow = await screen.findByRole("button", { name: /First unread.*Completed · 1/ });
    expect(screen.getByRole("button", { name: /Existing chat.*Completed · 1/ })).toBeInTheDocument();
    vi.mocked(document.hasFocus).mockReturnValue(true);
    fireEvent.focus(window);
    fireEvent.click(firstRow);

    await waitFor(() => expect(screen.queryByRole("button", { name: /First unread.*Completed · 1/ })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: /Existing chat.*Completed · 1/ })).toBeInTheDocument();
    const refreshCount = vi.mocked(api.conversations).mock.calls.length;
    fireEvent.click(screen.getByRole("switch", { name: "Conversation state" }));
    await waitFor(() => expect(api.conversations).toHaveBeenCalledTimes(refreshCount + 1));
    fireEvent.click(screen.getByRole("switch", { name: "Conversation state" }));
    expect(await screen.findByRole("button", { name: /Existing chat.*Completed · 1/ })).toBeInTheDocument();
  });

  it("clears every unread reminder and persists the reset from Appearance settings", async () => {
    const firstUnread: Conversation = { ...conversation, id: "conversation-unread-1", title: "First unread" };
    const reminders: UnreadRunReminder[] = [
      { conversationId: conversation.id, runId: "run-current-unread", status: "succeeded" },
      { conversationId: firstUnread.id, runId: "run-unread-1", status: "failed" },
    ];
    vi.spyOn(document, "hasFocus").mockReturnValue(false);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.deepseek.com/",
      web_search_max_calls_per_run: 8,
    });
    window.localStorage.setItem(RUN_REMINDERS_STORAGE_KEY, JSON.stringify(reminders));
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation, firstUnread]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    expect(await screen.findByRole("button", { name: /First unread.*Failed · 1/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(await screen.findByRole("button", { name: "Appearance" }));

    const clearButton = await screen.findByRole("button", { name: "Clear all unread reminders (2)" });
    fireEvent.click(clearButton);

    await waitFor(() => expect(window.localStorage.getItem(RUN_REMINDERS_STORAGE_KEY)).toBe("[]"));
    expect(await screen.findByRole("button", { name: "No unread reminders" })).toBeDisabled();
    expect(screen.getByText("No unread task reminders.")).toBeInTheDocument();
  });

  it("keeps the previous project transcript visible until a cross-project chat is ready", async () => {
    let resolveSecondProjectConversation!: (value: Detail) => void;
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === secondProject.id ? [secondConversation] : [conversation]);
    vi.spyOn(api, "conversation").mockImplementation((id) => id === conversation.id
      ? Promise.resolve(detail)
      : new Promise((resolve) => { resolveSecondProjectConversation = resolve; }));

    render(<App />);
    expect(await screen.findByText("Existing response")).toBeInTheDocument();
    fireEvent.click(await screen.findByLabelText(/Expand chats for Second/));
    fireEvent.click(await screen.findByText("Second chat"));

    expect(screen.getByText("Existing response")).toBeInTheDocument();
    expect(screen.getByText("Demo", { selector: ".conversation-title .eyebrow" })).toBeInTheDocument();
    expect(screen.getByText("Loading chat...")).toBeInTheDocument();
    expect(document.querySelector(".conversation-content")).toHaveAttribute("inert");
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(secondConversation.id));

    await act(async () => resolveSecondProjectConversation({
      ...detail,
      conversation: secondConversation,
      messages: [{ ...detail.messages[0], id: "second-project-message", content: "Second project response" }],
    }));

    expect(await screen.findByText("Second project response")).toBeInTheDocument();
    expect(screen.getByText("Second", { selector: ".conversation-title .eyebrow" })).toBeInTheDocument();
    expect(screen.queryByText("Existing response")).not.toBeInTheDocument();
  });

  it("restores the previous project if loading a cross-project chat fails", async () => {
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === secondProject.id ? [secondConversation] : [conversation]);
    vi.spyOn(api, "conversation").mockImplementation(async (id) => {
      if (id === conversation.id) return detail;
      throw new Error("Chat could not be loaded");
    });

    render(<App />);
    expect(await screen.findByText("Existing response")).toBeInTheDocument();
    fireEvent.click(await screen.findByLabelText(/Expand chats for Second/));
    fireEvent.click(await screen.findByText("Second chat"));

    expect(await screen.findByText("Existing response")).toBeInTheDocument();
    expect(await screen.findByText("Demo", { selector: ".conversation-title .eyebrow" })).toBeInTheDocument();
    expect(screen.queryByText("Loading chat...")).not.toBeInTheDocument();
    expect(document.querySelector(".conversation-content")).not.toHaveAttribute("inert");
    expect(screen.getByRole("alert")).toHaveTextContent("Chat could not be loaded");
  });

  it("ignores an older cross-project chat response after a newer selection", async () => {
    const nextConversation: Conversation = { ...secondConversation, id: "conversation-next", title: "Next project chat" };
    let resolveOlderSelection!: (value: Detail) => void;
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === secondProject.id ? [secondConversation, nextConversation] : [conversation]);
    vi.spyOn(api, "conversation").mockImplementation((id) => {
      if (id === conversation.id) return Promise.resolve(detail);
      if (id === secondConversation.id) return new Promise((resolve) => { resolveOlderSelection = resolve; });
      return Promise.resolve({
        ...detail,
        conversation: nextConversation,
        messages: [{ ...detail.messages[0], id: "newer-project-message", content: "Latest project response" }],
      });
    });

    render(<App />);
    expect(await screen.findByText("Existing response")).toBeInTheDocument();
    fireEvent.click(await screen.findByLabelText(/Expand chats for Second/));
    fireEvent.click(await screen.findByText("Second chat"));
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(secondConversation.id));
    fireEvent.click(await screen.findByText("Next project chat"));

    expect(await screen.findByText("Latest project response")).toBeInTheDocument();
    await act(async () => resolveOlderSelection({
      ...detail,
      conversation: secondConversation,
      messages: [{ ...detail.messages[0], id: "older-project-message", content: "Stale project response" }],
    }));

    expect(screen.getByText("Latest project response")).toBeInTheDocument();
    expect(screen.queryByText("Stale project response")).not.toBeInTheDocument();
  });

  it("keeps the desktop workspace hidden until workspace bootstrap finishes", async () => {
    nativeRuntime.enabled = true;
    vi.spyOn(api, "waitForRuntime").mockResolvedValue();
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    let resolveProjects!: (value: Project[]) => void;
    vi.spyOn(api, "projects").mockReturnValue(new Promise((resolve) => { resolveProjects = resolve; }));

    render(<App />);

    expect(await screen.findByText("Starting the Runtime")).toBeInTheDocument();
    expect(document.querySelector("main.shell")).toHaveAttribute("hidden");
    expect(document.querySelector(".runtime-startup")).toHaveClass("runtime-startup");
    expect(document.querySelector(".runtime-startup")).toHaveClass("shell");
    expect(document.querySelector(".runtime-startup")).toHaveAttribute("data-accent", "mono");

    await act(async () => resolveProjects([]));
    await waitFor(() => expect(document.querySelector(".runtime-startup")).not.toBeInTheDocument());
    expect(document.querySelector("main.shell")).not.toHaveAttribute("hidden");
  });

  it("opens the first project draft when no previous conversation is available", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([]);
    const createConversation = vi.spyOn(api, "createConversation");

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(createConversation).not.toHaveBeenCalled();
  });

  it("expands a project from its name without changing the current chat", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === secondProject.id ? [] : [conversation]);
    const createConversation = vi.spyOn(api, "createConversation");

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Second" }));

    expect(await screen.findByText("No active chats.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(createConversation).not.toHaveBeenCalled();
  });

  it("does not request conversations for a previously expanded project hidden by the current project filter", async () => {
    const archivedProject = { ...secondProject, archived: true };
    let archivedProjectDeleted = false;
    vi.spyOn(api, "projects").mockImplementation(async (state = "active") => state === "archived" ? [archivedProject] : [project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    const conversationRequests = vi.spyOn(api, "conversations").mockImplementation(async (projectId) => {
      if (projectId === archivedProject.id && archivedProjectDeleted) throw new Error("Project not found");
      return [];
    });

    render(<App />);
    expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show active projects" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Show archived projects" }));
    fireEvent.click(await screen.findByLabelText("Expand chats for Second"));
    await waitFor(() => expect(conversationRequests).toHaveBeenCalledWith(archivedProject.id, "active"));

    archivedProjectDeleted = true;
    fireEvent.click(screen.getByRole("button", { name: "Show archived projects" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Show active projects" }));
    await screen.findByText("Demo", { selector: ".project-select span" });
    const previousRequestCount = conversationRequests.mock.calls.length;
    fireEvent.click(screen.getByRole("switch", { name: "Conversation state" }));

    await waitFor(() => expect(screen.getByRole("switch", { name: "Conversation state" })).toHaveAttribute("aria-checked", "false"));
    expect(conversationRequests.mock.calls.slice(previousRequestCount)).toEqual([[project.id, "archived"]]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("prompts desktop users to configure a model when none exists", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);

    render(<App />);

    const prompt = await screen.findByRole("status");
    expect(prompt).toHaveTextContent("No language model is configured yet.");
    fireEvent.click(within(prompt).getByRole("button", { name: "Configure model" }));

    expect(await screen.findByRole("heading", { name: "Model configurations" })).toBeInTheDocument();
  });

  it("opens a project draft without creating a conversation until its first send", async () => {
    const createdConversation: Conversation = { ...conversation, id: "conversation-draft", title: "Build a demo" };
    const createdDetail: Detail = { ...detail, conversation: createdConversation };
    const createConversation = vi.spyOn(api, "createConversation").mockResolvedValue(createdConversation);
    const controlledPolicy = {
      execution_backend: "local_shell" as const,
      filesystem_read: "interrupt" as const,
      filesystem_write: "interrupt" as const,
      execute: "interrupt" as const,
    };
    const fullAccessPolicy = {
      execution_backend: "local_shell" as const,
      filesystem_read: "allow" as const,
      filesystem_write: "allow" as const,
      execute: "allow" as const,
    };
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
    const projectPermissionPolicy = vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue(fullAccessPolicy);
    const saveConversationPermissionPreset = vi.spyOn(api, "saveConversationPermissionPreset");
    let resolveSend!: (value: SendResult) => void;
    const sendRequest = new Promise<SendResult>((resolve) => { resolveSend = resolve; });
    const sendMessage = vi.spyOn(api, "send").mockReturnValue(sendRequest);
    const projectsList = vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    let resolveConversationsRefresh!: (value: Conversation[]) => void;
    const conversationsRefresh = new Promise<Conversation[]>((resolve) => { resolveConversationsRefresh = resolve; });
    let delayNextConversationRefresh = false;
    let delayedConversationRefreshStarted = false;
    vi.spyOn(api, "conversations").mockImplementation(async () => {
      if (delayNextConversationRefresh) {
        delayNextConversationRefresh = false;
        delayedConversationRefreshStarted = true;
        return conversationsRefresh;
      }
      return [];
    });
    const projectRead = vi.spyOn(api, "project").mockResolvedValue({ project, conversations: [] });
    let resolveConversation!: (value: Detail) => void;
    const conversationLoad = new Promise<Detail>((resolve) => { resolveConversation = resolve; });
    const loadConversation = vi.spyOn(api, "conversation").mockImplementation((id) => id === createdConversation.id ? conversationLoad : Promise.resolve(detail));

    const view = render(<App />);
    await screen.findByRole("button", { name: "New chat in Demo" });
    fireEvent.click(screen.getByRole("button", { name: "New chat in Demo" }));

    expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(view.container.querySelector(".project-draft-stage img")).toHaveAttribute("src", expect.stringContaining("data:image/svg+xml"));
    expect(view.container.querySelector(".project-draft-name")).toHaveTextContent("Demo");
    expect(view.container.querySelectorAll(".project-draft-copy").length).toBe(2);
    expect(createConversation).not.toHaveBeenCalled();

    const draftPermissionButton = await screen.findByRole("button", { name: "This chat's tool permission: Project default: Full access" });
    expect(draftPermissionButton).toBeEnabled();
    fireEvent.click(draftPermissionButton);
    fireEvent.click(screen.getByRole("menuitemradio", { name: /Controlled access/ }));

    const composer = view.container.querySelector<HTMLTextAreaElement>(".composer textarea")!;
    const projectReadCountBeforeSend = projectRead.mock.calls.length;
    const projectsListCountBeforeSend = projectsList.mock.calls.length;
    delayNextConversationRefresh = true;
    fireEvent.change(composer, { target: { value: "Build a demo. Add a status panel." } });
    fireEvent.keyDown(composer, { key: "Enter", code: "Enter", charCode: 13 });

    await waitFor(() => expect(createConversation).toHaveBeenCalledOnce());
    expect(createConversation).toHaveBeenCalledWith(project.id, { title: "Build a demo", permission_preset: "controlled" });
    expect(saveConversationPermissionPreset).not.toHaveBeenCalled();
    await waitFor(() => expect(sendMessage).toHaveBeenCalledOnce());
    expect(delayedConversationRefreshStarted).toBe(false);
    expect(api.send).toHaveBeenCalledWith(createdConversation.id, "Build a demo. Add a status panel.", expect.any(Array), [], undefined, undefined, undefined, false);
    await waitFor(() => expect(loadConversation).toHaveBeenCalledWith(createdConversation.id));
    await act(async () => { resolveSend({
      message: { id: "first-message", run_id: "first-run", role: "user", content: "Build a demo. Add a status panel.", state: "complete", created_at: "2026-12-01T00:00:00Z" },
      run: { id: "first-run", trigger_message_id: "first-message", status: "queued", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    }); });
    await waitFor(() => expect(delayedConversationRefreshStarted).toBe(true));
    await act(async () => { resolveConversationsRefresh([createdConversation, conversation]); });
    expect(screen.getByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Start in a project." })).not.toBeInTheDocument();
    await act(async () => { await new Promise((resolve) => window.setTimeout(resolve, 20)); });
    expect(projectsList.mock.calls.length).toBe(projectsListCountBeforeSend);
    expect(projectRead.mock.calls.length).toBe(projectReadCountBeforeSend);
    expect(loadConversation.mock.calls.filter(([id]) => id === createdConversation.id)).toHaveLength(1);
    resolveConversation(createdDetail);
    expect(await screen.findByText("Existing response")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" })).toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: /New chat in Demo/ }));
    expect(await screen.findByRole("button", { name: "This chat's tool permission: Project default: Full access" })).toBeInTheDocument();
    await waitFor(() => expect(projectPermissionPolicy).toHaveBeenCalledTimes(2));
  });

  it("opens the draft page after adding a local project", async () => {
    const createConversation = vi.spyOn(api, "createConversation");
    vi.spyOn(api, "chooseProjectFolder").mockResolvedValue({ cancelled: false, project, conversations: [] });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([]);

    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Open local folder" }));

    expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(createConversation).not.toHaveBeenCalled();
  });

  it("opens shared conversation attachments from the composer menu and locates their source", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail, messages: [{ ...detail.messages[0], attachments: [{ id: "a1", original_name: "photo.png", media_type: "image/png", byte_size: 1024, width: 10, height: 10, created_at: "2026-11-08T01:00:00Z" }] }] });
    render(<App />);
    fireEvent.click(await screen.findByText("Existing chat"));
    fireEvent.click(await screen.findByRole("button", { name: "Attachment actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "View attachments" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("photo.png");
    fireEvent.click(screen.getByRole("button", { name: /Go to the message for/ }));
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-message-id", "message-1"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows project creation guidance without an empty project tree", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    const chooseProjectFolder = vi.spyOn(api, "chooseProjectFolder").mockResolvedValue({ cancelled: true });

    render(<App />);

    expect(await screen.findByText("Create or open a project first, then create a chat inside it.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show active projects" })).toBeInTheDocument();
    expect(screen.queryByText("Open a local folder to add a project.")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create or open project" }));
    await waitFor(() => expect(chooseProjectFolder).toHaveBeenCalledOnce());
  });

  it("reconciles IM snapshots after reconnect and renders the current binding state", async () => {
    let pushImEvent: ((event: ImStatusEvent | null) => void) | null = null;
    const imBindings = vi.spyOn(api, "imBindingsMany").mockResolvedValue([{ conversation_id: conversation.id, revision: 0, bindings: [] }]);
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [configuredImChannel] });
    vi.spyOn(api, "imEvents").mockImplementation((handler) => {
      pushImEvent = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    fireEvent.click(await screen.findByRole("button", { name: "Expand IM connections" }));
    expect(await screen.findByText("No IM conversations connected")).toBeInTheDocument();

    const initialCalls = imBindings.mock.calls.length;
    await act(async () => { pushImEvent?.(null); });
    await waitFor(() => expect(imBindings.mock.calls.length).toBeGreaterThan(initialCalls));

    await act(async () => {
      pushImEvent?.({
        sequence: 1,
        instance_id: "instance-a",
        kind: "im.bindings.changed",
        conversation_id: conversation.id,
        snapshot: {
          conversation_id: conversation.id,
          revision: 1,
          bindings: [{
            endpoint: { provider: "feishu", channel_id: "bot-a", subject_type: "direct", subject_id: "user-a", display_name: "User A" },
            conversation_id: conversation.id,
            generation: 1,
            state: "joining",
            bound_at: "2026-09-23T00:00:00Z",
          }],
        },
      });
    });

    const bindingToggle = await screen.findByRole("button", { name: /IM connections/ });
    if (bindingToggle.getAttribute("aria-expanded") !== "true") fireEvent.click(bindingToggle);
    expect(await screen.findByText(/User A/)).toBeInTheDocument();
    expect(screen.getByText("Connecting")).toBeInTheDocument();
    expect(screen.getByText(/Feishu · User A · Direct · bot-a/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Collapse IM connections" }));
    expect(screen.queryByText("User A")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Expand IM connections" }));
    expect(await screen.findByText(/User A/)).toBeInTheDocument();
  });

  it("hides conversation IM controls unless a channel is enabled and has configured credentials", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [
      { ...configuredImChannel, enabled: false },
      { ...configuredImChannel, channel_id: "bot-b", enabled: true, app_secret_configured: false },
    ] });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "imBindingsMany").mockResolvedValue([{ conversation_id: conversation.id, revision: 1, bindings: [{
      endpoint: { provider: "feishu", channel_id: "bot-a", subject_type: "direct", subject_id: "user-a", display_name: "User A" },
      conversation_id: conversation.id,
      generation: 1,
      state: "active",
      bound_at: "2026-09-23T00:00:00Z",
    }] }]);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    const conversationRow = (await screen.findByText("Existing chat")).closest("button");
    expect(conversationRow).not.toBeNull();
    expect(screen.queryByLabelText("Feishu · User A")).not.toBeInTheDocument();
    fireEvent.click(conversationRow!);
    await screen.findByText("Existing response");
    expect(screen.queryByRole("button", { name: "Expand IM connections" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Chat actions for Existing chat" }));
    expect(screen.queryByRole("menuitem", { name: "Manage IM connections" })).not.toBeInTheDocument();
  });

  it("edits only the latest user message in place and sends its replacement", async () => {
    const reusableDetail: Detail = {
      ...detail,
      messages: [
        { id: "message-user-1", role: "user", content: "Earlier request", state: "complete", created_at: "2026-07-29T00:00:00Z" },
        { id: "message-assistant-1", role: "assistant", content: "Earlier response", state: "complete", created_at: "2026-07-29T00:00:01Z" },
        { id: "message-user-2", role: "user", content: "Latest request", state: "complete", created_at: "2026-07-29T00:00:02Z" },
        { id: "message-assistant-2", role: "assistant", content: "Latest response", state: "complete", created_at: "2026-07-29T00:00:03Z" },
      ],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(reusableDetail);
    const events = vi.spyOn(api, "events").mockImplementation((_runId, _handler) => ({ close: vi.fn() }));
    const send = vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-user-3", role: "user", content: "Revised request", state: "complete", created_at: "2026-07-29T00:00:04Z", run_id: "run-2" },
      run: { id: "run-2", trigger_message_id: "message-user-3", status: "queued", sequence: 2, capability_summary: null, side_effect_event_count: 0 },
      queued: true,
    });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);

    const editButtons = await screen.findAllByRole("button", { name: "Edit message" });
    expect(editButtons).toHaveLength(1);
    fireEvent.click(editButtons[0]);
    const editor = screen.getByRole("textbox", { name: "Edit message" });
    expect(editor).toHaveValue("Latest request");
    fireEvent.change(editor, { target: { value: "Revised request" } });
    fireEvent.click(screen.getByRole("button", { name: "Send edited message" }));

    await waitFor(() => expect(send).toHaveBeenCalledWith(conversation.id, "Revised request", [], [], undefined, undefined, undefined, false));
    expect(screen.queryByRole("textbox", { name: "Edit message" })).not.toBeInTheDocument();
    await waitFor(() => expect(events).toHaveBeenCalledWith("run-2", expect.any(Function)));
  });

  it("notices a Run that a scheduled task started while the chat stayed open", async () => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    const before: Detail = {
      ...detail,
      runs: [],
      messages: [{ id: "message-user-1", role: "user", content: "Write one sentence.", state: "complete", created_at: "2026-07-29T00:00:00Z" }],
    };
    const after: Detail = {
      ...before,
      runs: [{ id: "run-scheduled", trigger_message_id: "message-user-1", status: "succeeded", sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
      messages: [
        ...before.messages,
        { id: "message-assistant-1", role: "assistant", content: "Scheduled reply", state: "complete", created_at: "2026-07-29T00:00:05Z" },
      ],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    const conversationSpy = vi.spyOn(api, "conversation").mockResolvedValueOnce(before).mockResolvedValue(after);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    expect(await screen.findByText("Write one sentence.")).toBeInTheDocument();
    expect(screen.queryByText("Scheduled reply")).not.toBeInTheDocument();

    // The Runtime pushes the lifecycle change; the open chat loads the new turn at once.
    await act(async () => {
      push?.({ kind: "run.started", conversation_id: conversation.id, run_id: "run-scheduled", status: "resolving" });
    });

    expect(conversationSpy.mock.calls.length).toBeGreaterThan(1);
    expect(await screen.findByText("Scheduled reply")).toBeInTheDocument();
  });

  it("adds a reminder when a background scheduled Run finishes", async () => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    const backgroundConversation: Conversation = { ...conversation, id: "conversation-background", title: "Background task" };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation, backgroundConversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));

    render(<App />);
    await screen.findByText("Existing response");

    await act(async () => {
      push?.({ kind: "run.finished", conversation_id: backgroundConversation.id, run_id: "run-background", status: "succeeded" });
    });

    await waitFor(() => expect(JSON.parse(window.localStorage.getItem(RUN_REMINDERS_STORAGE_KEY) || "[]")).toEqual([
      { conversationId: backgroundConversation.id, runId: "run-background", status: "succeeded" },
    ]));
  });

  it("speaks once when both Run and Runtime completion events arrive", async () => {
    nativeRuntime.enabled = true;
    vi.stubGlobal("__TAURI_INTERNALS__", {});
    class MockSpeechSynthesisUtterance {
      lang = "";
      constructor(readonly text: string) {}
    }
    const speak = vi.fn();
    vi.stubGlobal("SpeechSynthesisUtterance", MockSpeechSynthesisUtterance);
    vi.stubGlobal("speechSynthesis", { speak });
    const previousVisibility = Object.getOwnPropertyDescriptor(document, "visibilityState");
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    vi.spyOn(document, "hasFocus").mockReturnValue(false);

    let pushRuntimeEvent: ((event: RuntimeRunEvent) => void) | null = null;
    let pushRunEvent: ((event: import("../api").RunEvent) => void) | null = null;
    const runningDetail: Detail = {
      ...detail,
      runs: [{ id: "run-double-signal", trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(runningDetail);
    vi.spyOn(api, "waitForRuntime").mockResolvedValue();
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "about:blank",
      enable_run_completion_voice_reminder: true,
    });
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      pushRuntimeEvent = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      pushRunEvent = handler;
      return { close: vi.fn() };
    });
    window.localStorage.setItem("hyperagent.lastConversation.v1:desktop", JSON.stringify({ projectId: project.id, conversationId: conversation.id }));

    try {
      const app = render(<App />);
      await screen.findByText("Existing response");
      await waitFor(() => expect(pushRunEvent).toBeTypeOf("function"));
      await waitFor(() => expect(pushRuntimeEvent).toBeTypeOf("function"));

      await act(async () => {
        pushRunEvent?.({ kind: "completed", sequence: 2, payload: {} });
        pushRuntimeEvent?.({ kind: "run.finished", conversation_id: conversation.id, run_id: "run-double-signal", status: "succeeded" });
      });

      expect(speak).toHaveBeenCalledOnce();
      app.unmount();
    } finally {
      if (previousVisibility) Object.defineProperty(document, "visibilityState", previousVisibility);
      else Reflect.deleteProperty(document, "visibilityState");
    }
  });

  it("syncs remote catalog changes without navigating or replacing chat content", async () => {
    let push!: (event: RuntimeRunEvent) => void;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close: vi.fn() }; });
    const readProjects = vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    const getDetail = vi.spyOn(api, "conversation").mockResolvedValue(detail);
    render(<App />);
    const expander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (expander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(expander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    const reads = getDetail.mock.calls.length;
    vi.mocked(api.projects).mockResolvedValue([{ ...project, display_name: "Remote project" }]);
    vi.mocked(api.conversations).mockResolvedValue([{ ...conversation, title: "Remote name" }, { ...conversation, id: "remote-chat", title: "Remote new chat" }]);
    const projectReadsBeforeSync = readProjects.mock.calls.length;
    act(() => push({ kind: "workspace.catalog.changed", project_id: project.id }));
    await waitFor(() => expect(readProjects.mock.calls.length).toBeGreaterThan(projectReadsBeforeSync));
    await screen.findByText("Remote new chat");
    expect(screen.getAllByText("Remote name").length).toBeGreaterThan(0);
    expect(screen.getByText("Existing response")).toBeInTheDocument();
    expect(getDetail).toHaveBeenCalledTimes(reads);
    vi.mocked(api.conversations).mockResolvedValue([]);
    getDetail.mockRejectedValue(new ApiError("Gone", null, 404));
    act(() => push({ kind: "workspace.catalog.changed", project_id: project.id, conversation_id: conversation.id }));
    await screen.findByText("This conversation was archived or deleted. The conversation list is up to date.");
    expect(screen.queryByText("Existing response")).not.toBeInTheDocument();
  });

  it.each(["list", "list_open", "rename"] as const)("handles the %s canvas action without opening the right preview", async (action) => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: action === "rename"
        ? { action, path: "excalidraw/old.excalidraw", new_name: "new.excalidraw" }
        : { action },
      claim_token: `${action}-claim`, remaining_ms: 5_000,
    });
    if (action === "rename") {
      vi.spyOn(api, "resourceMetadata").mockResolvedValue({
        name: "old.excalidraw", path: "excalidraw/old.excalidraw", kind: "file",
      });
      vi.spyOn(api, "renameResource").mockResolvedValue({
        name: "new.excalidraw", path: "excalidraw/new.excalidraw", kind: "file",
      });
    }
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    expect(screen.getByRole("button", { name: "Open preview" })).toHaveAttribute("aria-pressed", "false");

    act(() => push?.({
      kind: "canvas.action",
      action,
      conversation_id: conversation.id,
      project_id: project.id,
      tool_call_id: `canvas-${action}`,
    }));

    await waitFor(() => expect(acknowledge).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Open preview" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("button", { name: "excalidraw" })).not.toBeInTheDocument();
  });

  it("refreshes and selects a project and chat created from IM", async () => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    const createdProject: Project = {
      ...secondProject,
      display_name: "Created from IM",
    };
    const createdConversation: Conversation = {
      ...secondConversation,
      title: "IM created chat",
    };
    const createdDetail: Detail = {
      ...detail,
      conversation: createdConversation,
      messages: [],
    };
    vi.spyOn(api, "imBindingsMany").mockResolvedValue([]);
    vi.spyOn(api, "projects").mockResolvedValueOnce([project]).mockResolvedValue([project, createdProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockImplementation(async (projectId) => projectId === createdProject.id ? [createdConversation] : [conversation]);
    vi.spyOn(api, "project").mockResolvedValue({ project: createdProject, conversations: [createdConversation] });
    const conversationSpy = vi.spyOn(api, "conversation").mockResolvedValue(createdDetail);

    render(<App />);
    await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);

    await act(async () => {
      push?.({ kind: "workspace.project.created", project_id: createdProject.id, source: "im" });
    });
    expect((await screen.findAllByText("Created from IM")).length).toBeGreaterThan(0);

    await act(async () => {
      push?.({ kind: "workspace.conversation.created", project_id: createdProject.id, conversation_id: createdConversation.id, source: "im" });
    });
    expect((await screen.findAllByText("IM created chat")).length).toBeGreaterThan(0);
    await waitFor(() => expect(conversationSpy).toHaveBeenCalledWith(createdConversation.id));
  });

  it("creates a chat from a project draft and moves it to the top after sending", async () => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    const createdConversation: Conversation = {
      ...conversation,
      id: "conversation-new",
      title: "Newest chat",
      updated_at: "2026-07-30T00:00:00Z",
    };
    const createdDetail: Detail = { ...detail, conversation: createdConversation, messages: [] };
    const defaultPermissionPolicy = {
      execution_backend: "local_shell" as const,
      filesystem_read: "interrupt" as const,
      filesystem_write: "interrupt" as const,
      execute: "interrupt" as const,
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue(defaultPermissionPolicy);
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(defaultPermissionPolicy);
    vi.spyOn(api, "conversations")
      .mockResolvedValueOnce([conversation])
      .mockResolvedValue([conversation, createdConversation]);
    vi.spyOn(api, "project").mockResolvedValue({ project, conversations: [conversation, createdConversation] });
    vi.spyOn(api, "createConversation").mockImplementation(async () => {
      push?.({ kind: "workspace.conversation.created", project_id: project.id, conversation_id: createdConversation.id, source: "local" });
      return createdConversation;
    });
    vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "first-message", run_id: "first-run", role: "user", content: "Start work", state: "complete", created_at: "2026-12-01T00:00:00Z" },
      run: { id: "first-run", trigger_message_id: "first-message", status: "queued", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    } satisfies SendResult);
    const conversationSpy = vi.spyOn(api, "conversation").mockResolvedValue(createdDetail);
    const reorder = vi.spyOn(api, "reorderConversations").mockResolvedValue([createdConversation, conversation]);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click(await screen.findByRole("button", { name: /New chat in Demo/ }));

    expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(api.createConversation).not.toHaveBeenCalled();
    fireEvent.change(document.querySelector<HTMLTextAreaElement>(".composer textarea")!, { target: { value: "Start work" } });
    fireEvent.keyDown(document.querySelector<HTMLTextAreaElement>(".composer textarea")!, { key: "Enter", code: "Enter", charCode: 13 });

    await waitFor(() => expect(api.createConversation).toHaveBeenCalledWith(project.id, { title: "Start work", permission_preset: "controlled" }));
    expect(api.createConversation).toHaveBeenCalledWith(project.id, { title: "Start work", permission_preset: "controlled" });
    await waitFor(() => expect(reorder).toHaveBeenCalledWith(project.id, "active", [createdConversation.id, conversation.id]));
    expect(await screen.findAllByText("Newest chat")).toHaveLength(2);
    await waitFor(() => expect(conversationSpy.mock.calls.filter(([id]) => id === createdConversation.id)).toHaveLength(1));
    expect(conversationSpy).toHaveBeenCalledWith(createdConversation.id);
  });

  it("does not leave a failed first-send draft in the conversation list", async () => {
    const failedConversation: Conversation = { ...conversation, id: "conversation-failed", title: "Failed draft" };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    });
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    });
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "project").mockResolvedValue({ project, conversations: [conversation] });
    vi.spyOn(api, "createConversation").mockResolvedValue(failedConversation);
    vi.spyOn(api, "conversation").mockResolvedValue({ ...detail, conversation: failedConversation, messages: [] });
    vi.spyOn(api, "send").mockRejectedValue(new Error("Send failed"));
    const deleteConversation = vi.spyOn(api, "deleteConversation").mockResolvedValue({ ok: true });
    const reorderConversations = vi.spyOn(api, "reorderConversations").mockResolvedValue([conversation]);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click(await screen.findByRole("button", { name: /New chat in Demo/ }));
    const composer = document.querySelector<HTMLTextAreaElement>(".composer textarea")!;
    fireEvent.change(composer, { target: { value: "Try this" } });
    fireEvent.keyDown(composer, { key: "Enter", code: "Enter", charCode: 13 });

    await waitFor(() => expect(deleteConversation).toHaveBeenCalledWith(failedConversation.id));
    expect(reorderConversations).not.toHaveBeenCalled();
    expect(screen.queryByText("Failed draft")).not.toBeInTheDocument();
  });

  it("handles another source's conversation event while a draft message is sending", async () => {
    let push: ((event: RuntimeRunEvent) => void) | null = null;
    const localConversation: Conversation = { ...conversation, id: "conversation-local", title: "Local draft" };
    const imConversation: Conversation = { ...conversation, id: "conversation-im", title: "IM chat" };
    let resolveSend!: (result: SendResult) => void;
    const sendRequest = new Promise<SendResult>((resolve) => { resolveSend = resolve; });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => {
      push = handler;
      return { close: vi.fn() };
    });
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    });
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    });
    vi.spyOn(api, "conversations").mockResolvedValue([imConversation, localConversation, conversation]);
    vi.spyOn(api, "project").mockResolvedValue({ project, conversations: [imConversation, localConversation, conversation] });
    vi.spyOn(api, "createConversation").mockImplementation(async () => {
      push?.({ kind: "workspace.conversation.created", project_id: project.id, conversation_id: localConversation.id, source: "local" });
      return localConversation;
    });
    vi.spyOn(api, "send").mockReturnValue(sendRequest);
    const conversationSpy = vi.spyOn(api, "conversation").mockImplementation(async (id) => ({
      ...detail,
      conversation: id === imConversation.id ? imConversation : localConversation,
      messages: [{ ...detail.messages[0], content: id === imConversation.id ? "Opened from IM" : "Local draft" }],
    }));

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /New chat in Demo/ }));
    const composer = document.querySelector<HTMLTextAreaElement>(".composer textarea")!;
    fireEvent.change(composer, { target: { value: "Start local work" } });
    fireEvent.keyDown(composer, { key: "Enter", code: "Enter", charCode: 13 });
    await waitFor(() => expect(api.send).toHaveBeenCalledOnce());

    await act(async () => {
      push?.({ kind: "workspace.conversation.created", project_id: project.id, conversation_id: imConversation.id, source: "im" });
    });
    await waitFor(() => expect(conversationSpy).toHaveBeenCalledWith(imConversation.id));
    expect(await screen.findByText("Opened from IM")).toBeInTheDocument();
    resolveSend({
      message: { id: "local-message", run_id: "local-run", role: "user", content: "Start local work", state: "complete", created_at: "2026-12-01T00:00:00Z" },
      run: { id: "local-run", trigger_message_id: "local-message", status: "queued", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
      queued: false,
    });
  });

  it("opens a chat link to the project root in the file manager, not the preview rail", async () => {
    const rootDetail: Detail = {
      ...detail,
      messages: [{ id: "message-1", role: "assistant", content: `The workspace is ${project.canonical_path}.`, state: "completed", created_at: "2026-07-29T00:00:00Z" }],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(rootDetail);
    const openProjectDirectory = vi.spyOn(api, "openProjectDirectory").mockResolvedValue({ ok: true });
    const tree = vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);

    fireEvent.click(await screen.findByRole("button", { name: `Open ${project.canonical_path}` }));

    await waitFor(() => expect(openProjectDirectory).toHaveBeenCalledWith(project.id));
    // The root has no tab of its own, so the rail stays shut and reads no tree.
    expect(document.querySelector(".preview-rail")?.className).not.toContain("open");
    expect(tree).not.toHaveBeenCalled();
  });

  it("keeps the reader's place when a process row above them expands", async () => {
    const scrollTo = vi.fn();
    let scrollTopValue = 0;
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 3000 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: {
        configurable: true,
        get: () => scrollTopValue,
        set: (value: number) => { scrollTopValue = value; scrollTo(value); },
      },
    });
    // An expanded disclosure pushes everything after it 200px down the page.
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const expanded = this.getAttribute("aria-expanded") === "true";
      const top = expanded ? 300 : 100;
      return { top, bottom: top + 20, left: 0, right: 100, width: 100, height: 20, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
    };
    // The transcript reacts to content resizes, which the test delivers by hand.
    const resizeObservers: Array<{ callback: ResizeObserverCallback; targets: Element[] }> = [];
    vi.stubGlobal("ResizeObserver", class {
      private observer: { callback: ResizeObserverCallback; targets: Element[] };
      constructor(callback: ResizeObserverCallback) {
        this.observer = { callback, targets: [] };
        resizeObservers.push(this.observer);
      }
      observe(target: Element) { this.observer.targets.push(target); }
      disconnect() {}
      unobserve() {}
    });
    const runDetail: Detail = {
      ...detail,
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "completed", sequence: 1, capability_summary: null, side_effect_event_count: 1 }],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(runDetail);
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "tool.completed", sequence: 1, payload: { tool_call_id: "c1", tool: { name: "read_file" } } },
    ] });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    await act(async () => {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => window.requestAnimationFrame(() => resolve())));
    });

    // The reader has scrolled away from the bottom, then opens the process above them.
    const transcript = document.querySelector<HTMLDivElement>(".transcript")!;
    scrollTopValue = 500;
    fireEvent.scroll(transcript);
    scrollTo.mockClear();
    fireEvent.click(await screen.findByRole("button", { name: "Show process" }));
    expect(document.querySelector(".run-timeline-toggle")).toHaveAttribute("aria-expanded", "true");

    // The row grew, so the reader's place is restored instead of drifting 200px down.
    for (const observer of resizeObservers.filter(({ targets }) => targets.includes(transcript))) {
      observer.callback([{ target: transcript } as unknown as ResizeObserverEntry], {} as ResizeObserver);
    }
    expect(scrollTo).toHaveBeenCalledWith(700);
  });

  it("navigates between Runs from their initiating user messages", async () => {
    let scrollTopValue = 0;
    const messageOffsets = new Map([["user-1", 200], ["user-2", 1000], ["user-3", 1800]]);
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 2000 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: {
        configurable: true,
        get: () => scrollTopValue,
        set: (value: number) => { scrollTopValue = value; },
      },
    });
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const transcriptTop = 40;
      const messageId = (this as HTMLElement).dataset?.messageId;
      const top = messageId ? transcriptTop + (messageOffsets.get(messageId) || 0) - scrollTopValue : transcriptTop;
      return { top, bottom: top + 20, left: 0, right: 100, width: 100, height: 20, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
    };
    const runDetail: Detail = {
      ...detail,
      messages: [
        { id: "user-1", role: "user", content: "First request", state: "complete", created_at: "2026-07-29T00:00:00Z", run_id: "run-1" },
        { id: "user-2", role: "user", content: "Second request", state: "complete", created_at: "2026-07-29T00:01:00Z", run_id: "run-2" },
        { id: "user-3", role: "user", content: "Third request", state: "complete", created_at: "2026-07-29T00:02:00Z", run_id: "run-3" },
        { id: "assistant-3", role: "assistant", content: "Third response", state: "completed", created_at: "2026-07-29T00:02:01Z", run_id: "run-3" },
      ],
      runs: [
        { id: "run-1", trigger_message_id: "user-1", status: "cancelled", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
        { id: "run-2", trigger_message_id: "user-2", status: "cancelled", sequence: 2, capability_summary: null, side_effect_event_count: 0 },
        { id: "run-3", trigger_message_id: "user-3", status: "succeeded", sequence: 3, capability_summary: null, side_effect_event_count: 0 },
      ],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(runDetail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("First request");

    const navigation = screen.getByRole("navigation", { name: "Run navigation" });
    expect(within(navigation).getByRole("button", { name: "Jump to Run 1: First request" })).toBeInTheDocument();
    const secondRunMarker = within(navigation).getByRole("button", { name: "Jump to Run 2: Second request" });
    expect(within(navigation).getByRole("button", { name: "Jump to Run 3: Third request" })).toBeInTheDocument();
    fireEvent.mouseEnter(secondRunMarker);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Second request");
    expect(document.querySelector("main.shell[data-theme]")).toContainElement(screen.getByRole("tooltip"));
    const transcript = document.querySelector<HTMLDivElement>(".transcript")!;
    transcript.scrollTop = 0;

    fireEvent.click(secondRunMarker);

    expect(transcript.scrollTop).toBe(920);
    fireEvent.scroll(transcript);
    expect(secondRunMarker).toHaveAttribute("aria-current", "location");
  });

  it("omits user messages without a Run from Run navigation", async () => {
    const repeatedPrompt = "理解本工程的功能，帮我制作一个视频，请用代码视频生成器来做";
    const runDetail: Detail = {
      ...detail,
      messages: [
        { id: "user-1", role: "user", content: repeatedPrompt, state: "complete", created_at: "2026-12-14T00:06:00Z", run_id: "run-1" },
        { id: "user-2", role: "user", content: repeatedPrompt, state: "complete", created_at: "2026-12-14T00:07:00Z" },
        { id: "user-3", role: "user", content: repeatedPrompt, state: "complete", created_at: "2026-12-14T00:08:00Z" },
        { id: "user-4", role: "user", content: "再次，构建预览", state: "complete", created_at: "2026-12-14T00:09:00Z", run_id: "run-2" },
      ],
      runs: [
        { id: "run-1", trigger_message_id: "user-1", status: "cancelled", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
        { id: "run-2", trigger_message_id: "user-4", status: "succeeded", sequence: 2, capability_summary: null, side_effect_event_count: 0 },
      ],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(runDetail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findAllByText(repeatedPrompt);

    const navigation = screen.getByRole("navigation", { name: "Run navigation" });
    const markers = within(navigation).getAllByRole("button");
    expect(markers).toHaveLength(2);
    expect(markers.map((marker) => marker.getAttribute("aria-label"))).toEqual([
      `Jump to Run 1: ${repeatedPrompt}`,
      "Jump to Run 2: 再次，构建预览",
    ]);
    fireEvent.click(markers[1]);
    expect(document.activeElement).toHaveAttribute("data-message-id", "user-4");
  });

  it("offers a jump to the bottom only after the reader scrolls away", async () => {
    const scrolledTo = vi.fn();
    let scrollTopValue = 0;
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 3000 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: {
        configurable: true,
        get: () => scrollTopValue,
        set: (value: number) => { scrollTopValue = value; scrolledTo(value); },
      },
    });
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      disconnect() {}
      unobserve() {}
    });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");

    // Reading at the bottom needs no affordance.
    expect(screen.queryByRole("button", { name: "Go to the latest" })).not.toBeInTheDocument();

    const transcript = document.querySelector<HTMLDivElement>(".transcript")!;
    scrollTopValue = 500;
    fireEvent.scroll(transcript);
    fireEvent.click(await screen.findByRole("button", { name: "Go to the latest" }));

    expect(scrolledTo).toHaveBeenCalledWith(3000);
  });

  it.each(["Enter", "send button"])("keeps the transcript at the latest message after submitting with %s", async (submitMethod) => {
    const scrollWrites: number[] = [];
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: (value: number) => { scrollWrites.push(value); } },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "events").mockImplementation(() => ({ close: vi.fn() }));
    const send = vi.spyOn(api, "send").mockResolvedValue({
      message: { id: "message-user-2", run_id: "run-2", role: "user", content: "Follow the latest reply", state: "complete", created_at: "2026-07-29T00:00:02Z" },
      run: { id: "run-2", trigger_message_id: "message-user-2", status: "queued", sequence: 2, capability_summary: null, side_effect_event_count: 0 },
      queued: true,
    });

    render(<App />);
    await screen.findByRole("heading", { name: "Let’s make something together in Demo." });
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    scrollWrites.length = 0;

    const input = screen.getByPlaceholderText(/Ask about this project/);
    fireEvent.change(input, { target: { value: "Follow the latest reply" } });
    if (submitMethod === "Enter") fireEvent.keyDown(input, { key: "Enter" });
    else fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(send).toHaveBeenCalledOnce());
    await waitFor(() => expect(scrollWrites).toContain(900));
    expect(screen.queryByRole("button", { name: "Go to the latest" })).not.toBeInTheDocument();

    const transcript = document.querySelector<HTMLDivElement>(".transcript")!;
    fireEvent.scroll(transcript);
    const runningJump = await screen.findByRole("button", { name: "Go to the latest" });
    expect(runningJump.querySelector("svg")).toBeNull();
    expect(runningJump.querySelectorAll(".transcript-scroll-dots > span")).toHaveLength(3);
  });

  it("keeps following the bottom when the composer resizes the transcript viewport", async () => {
    const scrollWrites: number[] = [];
    const observedTargets = new Set<Element>();
    const resizeCallbacks: ResizeObserverCallback[] = [];
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: (value: number) => { scrollWrites.push(value); } },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: ResizeObserverCallback) { resizeCallbacks.push(callback); }
      observe(target: Element) { observedTargets.add(target); }
      disconnect() {}
      unobserve() {}
    });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    scrollWrites.length = 0;

    const transcript = document.querySelector<HTMLDivElement>(".transcript")!;
    expect(observedTargets.has(transcript)).toBe(true);
    for (const callback of resizeCallbacks) callback([], {} as ResizeObserver);

    expect(scrollWrites).toContain(900);
  });

  it("starts a session with the configured network capabilities already on", async () => {
    localStorage.clear();
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "contextUsage").mockResolvedValue({});

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");

    // Web search is the factory default, so the reader does not re-enable it every session.
    expect(await screen.findByRole("button", { name: "Network capability: Web search" })).toBeInTheDocument();
  });

  it("keeps the configured network capabilities after the reader types", async () => {
    localStorage.clear();
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "contextUsage").mockResolvedValue({});

    render(<App />);
    await screen.findByRole("heading", { name: "Let’s make something together in Demo." });
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    await screen.findByRole("button", { name: "Network capability: Web search" });

    // The first keystroke materializes the session state. Seeding that write from an
    // empty state instead of the same defaults silently turned the capability back off.
    fireEvent.change(screen.getByPlaceholderText(/Ask about this project/), { target: { value: "hello" } });

    expect(screen.getByRole("button", { name: "Network capability: Web search" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Network capability: Off" })).not.toBeInTheDocument();
  });

  it("returns an existing chat to the bottom after closing settings", async () => {
    const scrollTo = vi.fn();
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: scrollTo },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    scrollTo.mockClear();

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Model configurations" });
    fireEvent.click(document.querySelector<HTMLButtonElement>(".settings-back")!);

    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(900));
  });

  it("reopens Settings on the last selected section", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Model configurations" });
    fireEvent.click(screen.getByRole("button", { name: "Appearance" }));
    expect(await screen.findByRole("heading", { name: "Language" })).toBeInTheDocument();

    fireEvent.click(document.querySelector<HTMLButtonElement>(".settings-back")!);
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));

    expect(await screen.findByRole("heading", { name: "Language" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Appearance" })).toHaveAttribute("aria-current", "page");
  });

  it("brings a newly pending approval into view after the user scrolled away", async () => {
    const scrollTo = vi.fn();
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: scrollTo },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const runningDetail: Detail = {
      ...detail,
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
    };
    const approval = {
      id: "approval-1",
      run_id: "run-1",
      status: "pending" as const,
      action_kind: "deepagents.tool-interrupt",
      action_payload: { tools: [{ name: "read_file" }] },
      requested_at: "2026-07-29T00:00:01Z",
    };
    const waitingApprovalDetail: Detail = {
      ...runningDetail,
      runs: [{ ...runningDetail.runs[0], status: "waiting_approval" }],
      approvals: [approval],
    };
    const eventHandlers: ((event: Parameters<typeof api.events>[1] extends (event: infer Event) => void ? Event : never) => void)[] = [];
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation")
      .mockResolvedValueOnce(runningDetail)
      .mockResolvedValue(waitingApprovalDetail);
    vi.spyOn(api, "events").mockImplementation((_runId, handler) => {
      eventHandlers.push(handler);
      return { close: vi.fn() };
    });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await waitFor(() => expect(eventHandlers.length).toBeGreaterThan(0));
    const transcript = document.querySelector<HTMLDivElement>(".transcript")!;
    scrollTo.mockClear();
    fireEvent.scroll(transcript);

    await act(async () => {
      for (const handler of eventHandlers) handler({ kind: "approval_required", sequence: 1, payload: { approval } });
    });

    expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("Awaiting tool approval")).toBeInTheDocument());
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(900));
  });

  it("keeps the active Web preview mounted while Settings is open", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");

    fireEvent.click(screen.getByRole("button", { name: "Open preview" }));
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Open web page" }));
    const webTab = await screen.findByRole("tab", { name: "Web" });
    const frame = await waitFor(() => {
      const element = document.querySelector<HTMLIFrameElement>('iframe[title="Web"]');
      expect(element).toBeInTheDocument();
      return element!;
    });

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Model configurations" });
    fireEvent.click(document.querySelector<HTMLButtonElement>(".settings-back")!);

    expect(await screen.findByRole("tab", { name: "Web" })).toBe(webTab);
    expect(webTab).toHaveAttribute("aria-selected", "true");
    expect(document.querySelector<HTMLIFrameElement>('iframe[title="Web"]')).toBe(frame);
  });

  it("routes chat folders to the file manager and files to the preview rail", async () => {
    vi.stubGlobal("innerWidth", 1280);
    window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify({ sidebarWidth: 280, previewWidth: 760, sidebarCollapsed: false }));
    const linkedDetail: Detail = {
      ...detail,
      messages: [{ ...detail.messages[0], content: "Open `docs/guides` or docs/readme.md" }],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(linkedDetail);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "docs/readme.md", name: "readme.md", media_type: "text/markdown", content: "# Readme", revision: "1" });
    vi.spyOn(api, "resourceMetadata").mockImplementation(async (_projectId, path) => path === "docs/guides"
      ? { name: "guides", path: "docs/guides", kind: "directory" }
      : { name: "readme.md", path: "docs/readme.md", kind: "file" });
    const openResourceExternally = vi.spyOn(api, "openResourceExternally").mockResolvedValue({ ok: true });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByRole("button", { name: "Open docs/guides" });
    await waitFor(() => expect(JSON.parse(window.localStorage.getItem(LAYOUT_STORAGE_KEY) || "{}").previewWidth).toBe(420));

    fireEvent.click(await screen.findByRole("button", { name: "Open docs/guides" }));
    await waitFor(() => expect(openResourceExternally).toHaveBeenCalledWith(project.id, "docs/guides"));
    expect(JSON.parse(window.localStorage.getItem(LAYOUT_STORAGE_KEY) || "{}")).toMatchObject({ previewWidth: 420 });

    fireEvent.click(screen.getByRole("button", { name: "Open docs/readme.md" }));
    expect(await screen.findByRole("tab", { name: "readme.md" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: "Readme" })).toBeInTheDocument();
    const shell = document.querySelector<HTMLElement>(".shell")!;
    await waitFor(() => expect(Number.parseInt(shell.style.getPropertyValue("--preview-width"), 10)).toBeGreaterThan(420));
    expect(JSON.parse(window.localStorage.getItem(LAYOUT_STORAGE_KEY) || "{}")).toMatchObject({ previewWidth: 420 });

    fireEvent.click(screen.getByRole("button", { name: "Close readme.md" }));
    await waitFor(() => expect(document.querySelector(".preview-rail")?.className).not.toContain("open"));
    fireEvent.click(screen.getByRole("button", { name: "Open preview" }));
    await waitFor(() => expect(shell.style.getPropertyValue("--preview-width")).toBe("420px"));
  });

  it("keeps the preview closed while choosing a match for a basename link", async () => {
    const linkedDetail: Detail = {
      ...detail,
      messages: [{ ...detail.messages[0], content: "Open index.html" }],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(linkedDetail);
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (path === "random") return { path, items: [{ kind: "file", name: "index.html", path: "random/index.html" }] };
      if (path === "site") return { path, items: [{ kind: "file", name: "index.html", path: "site/index.html" }] };
      return { path: "", items: [{ kind: "directory", name: "random", path: "random" }, { kind: "directory", name: "site", path: "site" }] };
    });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new ApiError("Resource not found", null, 404));
    vi.spyOn(api, "localPreviewMetadata").mockRejectedValue(new ApiError("Local path not found", null, 404));
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "random/index.html", name: "index.html", media_type: "text/html", content: "<h1>Random file</h1>", revision: "1" });
    vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("about:blank");

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);

    fireEvent.click(await screen.findByRole("button", { name: "Open index.html" }));

    const candidateDialog = await screen.findByRole("dialog", { name: "Choose a workspace file" });
    expect(candidateDialog).toBeInTheDocument();
    expect(candidateDialog.closest(".shell")).toBeInTheDocument();
    expect(document.querySelector(".preview-rail")?.className).not.toContain("open");
    fireEvent.click(screen.getByRole("button", { name: "random/index.html" }));

    expect(await screen.findByRole("tab", { name: "index.html" })).toBeInTheDocument();
    expect(document.querySelector('iframe[title="index.html"]')).toBeInTheDocument();
    await waitFor(() => expect(document.querySelector(".preview-rail")?.className).toContain("open"));
  });

  it("hides pending approvals whose runs are no longer waiting for approval", async () => {
    const staleApproval = {
      id: "approval-1",
      run_id: "run-1",
      status: "pending" as const,
      action_kind: "deepagents.tool-interrupt",
      action_payload: { tools: [{ name: "read_file" }] },
      requested_at: "2026-07-29T00:00:00Z",
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue({
      ...detail,
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "interrupted", sequence: 1, capability_summary: null, side_effect_event_count: 0, error_code: "runtime_restarted", error_message: "The local Runtime restarted before this Run completed." }],
      approvals: [staleApproval],
    });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");

    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByText("Tool approval requested")).not.toBeInTheDocument();
  });

  it("hides successful Runs without side-effect events from ordinary chat transcripts", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue({
      ...detail,
      messages: [
        { id: "message-1", role: "user", content: "挺好的，我们聊点别的。", state: "complete", created_at: "2026-07-29T00:00:00Z", run_id: "run-1" },
        { id: "message-2", role: "assistant", content: "挺好的，我们来聊点别的。", state: "complete", created_at: "2026-07-29T00:00:01Z", run_id: "run-1" },
      ],
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "succeeded", sequence: 7, capability_summary: null, side_effect_event_count: 0 }],
    });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("挺好的，我们来聊点别的。");

    expect(screen.queryByText(/Run #7/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show event log" })).not.toBeInTheDocument();
  });

  it("shows the active Run timeline before side-effect events arrive", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    const events = vi.spyOn(api, "events").mockImplementation((_runId, _handler) => ({ close: vi.fn() }));
    vi.spyOn(api, "conversation").mockResolvedValue({
      ...detail,
      messages: [
        { id: "message-1", role: "user", content: "Just chat normally", state: "complete", created_at: "2026-07-29T00:00:00Z", run_id: "run-1" },
      ],
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "running", sequence: 9, capability_summary: null, side_effect_event_count: 0 }],
    });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Just chat normally");
    await waitFor(() => expect(events).toHaveBeenCalledWith("run-1", expect.any(Function)));

    expect(screen.getByText("Thinking")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide process (0)" })).toBeInTheDocument();
    expect(document.querySelector(".run-activity-indicator")).not.toBeInTheDocument();
  });

  it("keeps the latest Run timeline mounted while conversation activity is newer than its Run summary", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    const events = vi.spyOn(api, "events").mockImplementation((_runId, _handler) => ({ close: vi.fn() }));
    vi.spyOn(api, "conversation").mockResolvedValue({
      ...detail,
      conversation: { ...detail.conversation, active_run_status: "running" },
      messages: [
        { id: "message-1", role: "user", content: "Just chat normally", state: "complete", created_at: "2026-07-29T00:00:00Z", run_id: "run-1" },
      ],
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "succeeded", sequence: 9, capability_summary: null, side_effect_event_count: 0 }],
    });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Just chat normally");

    await waitFor(() => expect(events).toHaveBeenCalledWith("run-1", expect.any(Function)));
    expect(screen.getByRole("button", { name: "Hide process (0)" })).toBeInTheDocument();
    expect(document.querySelector(".run-activity-indicator")).not.toBeInTheDocument();
  });

  it("keeps successful Runs visible when side-effect events were recorded", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue({
      ...detail,
      messages: [{ id: "message-1", role: "user", content: "读取文件", state: "complete", created_at: "2026-07-29T00:00:00Z", run_id: "run-1" }],
      runs: [{ id: "run-1", trigger_message_id: "message-1", status: "succeeded", sequence: 8, capability_summary: null, side_effect_event_count: 2 }],
    });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);

    expect(await screen.findByText("Process")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show process" })).toBeInTheDocument();
  });

  it("collapses the left sidebar into a conversation-header reopen control", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);

    render(<App />);
    await screen.findByText("HyperDesktop");

    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));

    expect(document.querySelector(".navigation-rail")).not.toBeInTheDocument();
    const expand = screen.getByRole("button", { name: "Expand sidebar" });
    expect(expand.closest(".conversation-header")).toBeInTheDocument();

    fireEvent.click(expand);
    expect(await screen.findByRole("button", { name: "Collapse sidebar" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Expand sidebar" })).not.toBeInTheDocument();
  });

  it("starts on the project draft in a full-screen mobile layout and returns to chat after selection", async () => {
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 390 });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    await screen.findByText("HyperDesktop");
    expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(document.querySelector(".shell")?.classList.contains("sidebar-collapsed")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Expand sidebar" }));
    expect(await screen.findByRole("button", { name: "Collapse sidebar" })).toBeVisible();

    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) {
      fireEvent.click(projectExpander);
    }
    fireEvent.click(await screen.findByText("Existing chat"));

    await screen.findByText("Existing response");
    expect(document.querySelector(".shell")?.classList.contains("sidebar-collapsed")).toBe(true);
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Expand sidebar" }));
    expect(await screen.findByRole("button", { name: "Collapse sidebar" })).toBeVisible();
  });

  it("persists resized shell pane widths", async () => {
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 1600 });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });

    render(<App />);
    await screen.findByText("HyperDesktop");
    const shell = document.querySelector<HTMLElement>(".shell")!;

    fireEvent.pointerDown(screen.getByRole("separator", { name: "Resize sidebar" }), { button: 0, clientX: 300, pointerId: 1 });
    fireEvent.pointerMove(document, { clientX: 380, pointerId: 1 });
    fireEvent.pointerUp(document, { pointerId: 1 });

    await waitFor(() => expect(shell.style.getPropertyValue("--sidebar-width")).toBe("400px"));
    fireEvent.click(screen.getByRole("button", { name: "Open preview" }));
    fireEvent.pointerDown(screen.getByRole("separator", { name: "Resize preview" }), { button: 0, clientX: 1200, pointerId: 2 });
    fireEvent.pointerMove(document, { clientX: 1120, pointerId: 2 });
    fireEvent.pointerUp(document, { pointerId: 2 });

    await waitFor(() => expect(shell.style.getPropertyValue("--preview-width")).toBe("500px"));
    expect(JSON.parse(window.localStorage.getItem("hyperagent-shell-layout-v1") || "{}")).toMatchObject({ sidebarWidth: 400, previewWidth: 500 });
  });

  it("restores appearance from legacy HyperAgent storage keys", async () => {
    window.localStorage.setItem("hyperagent-theme", "light");
    window.localStorage.setItem("hyperagent-accent", "neutral");
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);

    render(<App />);
    await screen.findByText("HyperDesktop");

    const shell = document.querySelector<HTMLElement>(".shell")!;
    expect(shell).toHaveAttribute("data-theme", "light");
    expect(shell).toHaveAttribute("data-accent", "neutral");
  });

  it("restores the selected theme and accent from local preferences", async () => {
    window.localStorage.setItem("hyperagent-theme", "light");
    window.localStorage.setItem("hyperagent-accent", "neutral");
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);

    render(<App />);
    await screen.findByText("HyperDesktop");

    const shell = document.querySelector<HTMLElement>(".shell")!;
    expect(shell).toHaveAttribute("data-theme", "light");
    expect(shell).toHaveAttribute("data-accent", "neutral");
    expect(createInitialState().theme).toBe("light");
    expect(createInitialState().accent).toBe("neutral");
  });

  it("writes appearance changes so a remounted app restores them", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);

    const first = render(<App />);
    await screen.findByText("HyperDesktop");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Model configurations" });
    fireEvent.click(screen.getByRole("button", { name: "Appearance" }));
    fireEvent.click(screen.getByRole("radio", { name: /^Light/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^Neutral/ }));

    await waitFor(() => {
      expect(window.localStorage.getItem("hyperagent-theme")).toBe("light");
      expect(window.localStorage.getItem("hyperagent-accent")).toBe("neutral");
    });

    first.unmount();
    render(<App />);
    await screen.findByText("HyperDesktop");
    const shell = document.querySelector<HTMLElement>(".shell")!;
    expect(shell).toHaveAttribute("data-theme", "light");
    expect(shell).toHaveAttribute("data-accent", "neutral");
  });

  it("maximizes the preview over the conversation area and restores it", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });

    render(<App />);
    await screen.findByText("HyperDesktop");
    fireEvent.click(screen.getByRole("button", { name: "Open preview" }));
    const shell = document.querySelector<HTMLElement>(".shell")!;

    fireEvent.click(screen.getByRole("button", { name: "Maximize preview" }));

    expect(shell).toHaveClass("preview-maximized");
    expect(screen.getByRole("button", { name: "Restore preview size" })).toBeInTheDocument();
    expect(screen.queryByRole("separator", { name: "Resize preview" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Restore preview size" }));

    expect(shell).not.toHaveClass("preview-maximized");
    expect(screen.getByRole("button", { name: "Maximize preview" })).toBeInTheDocument();
    expect(screen.getByRole("separator", { name: "Resize preview" })).toBeInTheDocument();
  });

  it("compacts the selected chat from the composer shortcut", async () => {
    const scrollTo = vi.fn();
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: scrollTo },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const compactedDetail: Detail = {
      ...detail,
      messages: [
        ...detail.messages,
        { id: "compact-notice-1", role: "system", content: "Context compacted manually. Full chat history is retained.", state: "complete", created_at: "2026-07-29T00:01:00Z" },
        { id: "compact-summary-1", role: "assistant", content: "Conversation summary\n\nA concise record of the earlier discussion.", state: "complete", created_at: "2026-07-29T00:01:00Z" },
      ],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValueOnce(detail).mockResolvedValueOnce(compactedDetail);
    const compactConversation = vi.spyOn(api, "compactConversation").mockResolvedValue({ compacted: true, summarized_message_count: 2 });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    scrollTo.mockClear();
    fireEvent.scroll(document.querySelector<HTMLDivElement>(".transcript")!);

    fireEvent.click(screen.getByRole("button", { name: "Compact context" }));

    await waitFor(() => expect(compactConversation).toHaveBeenCalledWith(conversation.id));
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(conversation.id));
    expect(await screen.findByText("Context compacted manually. Full chat history is retained.")).toBeInTheDocument();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(900));
  });

  it("expands from the project name without opening a chat while plus starts a draft", async () => {
    const olderConversation: Conversation = { ...secondConversation, id: "conversation-older", title: "Older chat", updated_at: "2026-07-28T00:00:00Z" };
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    const conversations = vi.spyOn(api, "conversations").mockImplementation(async (projectId) => (
      projectId === secondProject.id ? [olderConversation, secondConversation] : [conversation]
    ));
    vi.spyOn(api, "conversation").mockImplementation(async (conversationId) => ({
      ...detail,
      conversation: conversationId === secondConversation.id ? secondConversation : conversationId === olderConversation.id ? olderConversation : conversation,
      messages: [{ ...detail.messages[0], content: conversationId === secondConversation.id ? "Second response" : conversationId === olderConversation.id ? "Older response" : "Existing response" }],
    }));
    const createConversation = vi.spyOn(api, "createConversation");
    const loadConversation = vi.spyOn(api, "conversation");

    render(<App />);
    await screen.findByText("Existing chat");

    fireEvent.click(screen.getByRole("button", { name: "Second" }));
    await waitFor(() => expect(conversations).toHaveBeenCalledWith(secondProject.id, "active"));
    expect(await screen.findByText("Second chat")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
    expect(loadConversation).not.toHaveBeenCalled();
    expect(createConversation).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "New chat in Second" }));
    expect(await screen.findByRole("heading", { name: "Let’s make something together in Second." })).toBeInTheDocument();
    expect(createConversation).not.toHaveBeenCalled();

    fireEvent.click(screen.getByLabelText("Collapse chats for Second"));

    expect(screen.getByLabelText("Expand chats for Second")).toBeInTheDocument();
    expect(screen.queryByText("Second chat")).not.toBeInTheDocument();
  });

  it("moves focus into project menus and returns it to the trigger on Escape", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);

    render(<App />);
    const trigger = await screen.findByRole("button", { name: "Project actions for Demo" });
    fireEvent.click(trigger);

    const menu = await screen.findByRole("menu", { name: "Actions for Demo" });
    await waitFor(() => expect(screen.getByRole("menuitem", { name: /Open folder/ })).toHaveFocus());

    fireEvent.keyDown(menu, { key: "Escape" });

    await waitFor(() => expect(trigger).toHaveFocus());
    expect(screen.queryByRole("menu", { name: "Actions for Demo" })).not.toBeInTheDocument();
  });

  it("focuses and selects the current project name when renaming from the sidebar", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));

    const input = screen.getByRole("textbox", { name: "Project name" });
    expect(input).toHaveFocus();
    expect((input as HTMLInputElement).selectionStart).toBe(0);
    expect((input as HTMLInputElement).selectionEnd).toBe("Demo".length);
  });

  it("confirms project deletion in a controlled dialog", async () => {
    const projects = vi.spyOn(api, "projects").mockResolvedValueOnce([project]).mockResolvedValueOnce([]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    const deleteProject = vi.spyOn(api, "deleteProject").mockResolvedValue({ ok: true });

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete data" }));

    const dialog = await screen.findByRole("alertdialog", { name: "Delete project data?" });
    expect(within(dialog).getByText(/The local source folder will not be changed/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(deleteProject).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete data" }));
    fireEvent.click(within(await screen.findByRole("alertdialog", { name: "Delete project data?" })).getByRole("button", { name: "Delete data" }));

    await waitFor(() => expect(deleteProject).toHaveBeenCalledWith(project.id));
    await waitFor(() => expect(projects).toHaveBeenCalledTimes(2));
  });

  it("confirms project archive and remove in controlled dialogs without native confirms", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    const archiveProject = vi.spyOn(api, "archiveProject").mockResolvedValue({ ...project, archived: true });
    const removeProject = vi.spyOn(api, "removeProject").mockResolvedValue({ ...project, removed: true });

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Archive" }));

    const archiveDialog = await screen.findByRole("alertdialog", { name: "Archive project?" });
    fireEvent.click(within(archiveDialog).getByRole("button", { name: "Cancel" }));
    expect(archiveProject).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Archive" }));
    fireEvent.click(within(await screen.findByRole("alertdialog", { name: "Archive project?" })).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(archiveProject).toHaveBeenCalledWith(project.id));

    fireEvent.click(screen.getByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Remove" }));
    fireEvent.click(within(await screen.findByRole("alertdialog", { name: "Remove project from list?" })).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(removeProject).toHaveBeenCalledWith(project.id));
    expect(confirm).not.toHaveBeenCalled();
  });

  it("refreshes the deleted chat's owning project list", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project, secondProject]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    const conversations = vi.spyOn(api, "conversations").mockImplementation(async (projectId) => (
      projectId === secondProject.id ? [secondConversation] : [conversation]
    ));
    vi.spyOn(api, "conversation").mockImplementation(async (conversationId) => ({
      ...detail,
      conversation: conversationId === secondConversation.id ? secondConversation : conversation,
    }));
    const deleteConversation = vi.spyOn(api, "deleteConversation").mockResolvedValue({ ok: true });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click(screen.getByRole("button", { name: "Second" }));
    fireEvent.click(await screen.findByText("Second chat"));
    await screen.findByRole("heading", { name: "Second chat" });
    await screen.findByText("Existing response");

    fireEvent.click(screen.getByRole("button", { name: "Chat actions for Second chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    fireEvent.click(within(await screen.findByRole("alertdialog", { name: "Delete chat?" })).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(deleteConversation).toHaveBeenCalledWith(secondConversation.id));
    await waitFor(() => expect(conversations.mock.calls.filter(([projectId, stateFilter]) => (
      projectId === secondProject.id && stateFilter === "active"
    )).length).toBeGreaterThanOrEqual(2));
    expect(await screen.findByRole("heading", { name: "Let’s make something together in Second." })).toBeInTheDocument();
  });

  it("restores an archived chat and refreshes both archived and active lists", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    const restoredConversation: Conversation = { ...archivedConversation, lifecycle_state: "active" };
    let restored = false;
    const conversations = vi.spyOn(api, "conversations").mockImplementation(async (_projectId, stateFilter) => (
      stateFilter === "archived" ? (restored ? [] : [archivedConversation]) : [conversation, ...(restored ? [restoredConversation] : [])]
    ));
    const restoreConversation = vi.spyOn(api, "restoreConversation").mockImplementation(async () => {
      restored = true;
      return restoredConversation;
    });

    render(<App />);
    await screen.findByText("Existing chat");
    fireEvent.click(screen.getByRole("switch", { name: "Conversation state" }));
    await screen.findByText("Archived chat");

    fireEvent.click(screen.getByRole("button", { name: "Chat actions for Archived chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Restore" }));

    await waitFor(() => expect(restoreConversation).toHaveBeenCalledWith(archivedConversation.id));
    await waitFor(() => expect(screen.getByRole("switch", { name: "Conversation state" })).toHaveAttribute("aria-checked", "true"));
    await screen.findByText("Archived chat");
    await waitFor(() => expect(conversations.mock.calls.some(([projectId, stateFilter]) => projectId === project.id && stateFilter === "archived")).toBe(true));
    await waitFor(() => expect(conversations.mock.calls.some(([projectId, stateFilter]) => projectId === project.id && stateFilter === "active")).toBe(true));
  });
});

describe("App scheduled chat markers", () => {
  it("marks a chat a scheduled task drives and opens that task from the row menu", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "schedules").mockResolvedValue([scheduledTask]);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);

    const marker = await waitFor(() => {
      const element = document.querySelector<HTMLElement>(".conversation-schedule");
      expect(element).toBeInTheDocument();
      return element!;
    });
    expect(marker).toHaveClass("idle");
    expect(marker.getAttribute("title")).toContain("Daily digest");

    fireEvent.click(screen.getByRole("button", { name: "Chat actions for Existing chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "View scheduled task" }));

    // The task opens in place: no trip to Settings, and the settings page stays closed.
    expect(await screen.findByRole("dialog", { name: "Daily digest" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Scheduled tasks" })).not.toBeInTheDocument();
  });

  it("saves a task edited from its chat menu into the sidebar marker", async () => {
    // The Runtime owns the task list, so the mock hands back what was saved: the marker
    // has to follow the refetched list, not a local guess.
    let stored = scheduledTask;
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "schedules").mockImplementation(async () => [stored]);
    const updateSchedule = vi.spyOn(api, "updateSchedule").mockImplementation(async (id, input) => {
      stored = { ...stored, ...input } as Schedule;
      return stored;
    });
    vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: ["2026-09-23T01:00:00Z"] });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click(await screen.findByRole("button", { name: "Chat actions for Existing chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "View scheduled task" }));

    const dialog = await screen.findByRole("dialog", { name: "Daily digest" });
    fireEvent.change(within(dialog).getByLabelText("Task name"), { target: { value: "Daily digest v2" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateSchedule).toHaveBeenCalledWith("schedule-1", expect.objectContaining({ name: "Daily digest v2" })));
    await waitFor(() => expect(document.querySelector(".conversation-schedule")?.getAttribute("title")).toContain("Daily digest v2"));
    expect(screen.queryByRole("dialog", { name: "Daily digest" })).not.toBeInTheDocument();
  });

  it("turns a task off and back on from its chat marker", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "schedules").mockResolvedValue([scheduledTask]);
    const updateSchedule = vi.spyOn(api, "updateSchedule")
      .mockResolvedValueOnce({ ...scheduledTask, enabled: false })
      .mockResolvedValueOnce({ ...scheduledTask, enabled: true });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);

    fireEvent.click(await screen.findByRole("button", { name: /Click to turn off/ }));

    await waitFor(() => expect(updateSchedule).toHaveBeenCalledWith("schedule-1", { enabled: false }));
    const paused = await screen.findByRole("button", { name: /Click to enable/ });
    expect(paused).toHaveClass("disabled");

    fireEvent.click(paused);

    await waitFor(() => expect(updateSchedule).toHaveBeenLastCalledWith("schedule-1", { enabled: true }));
    expect(await screen.findByRole("button", { name: /Click to turn off/ })).toHaveClass("idle");
  });

  it("opens an archived task chat and shows it under the archived chats", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    // The task's chat is out of the workspace, so the task says it cannot run unattended.
    vi.spyOn(api, "schedules").mockResolvedValue([{ ...scheduledTask, enabled: false, chat_active: false }]);
    const loadConversation = vi.spyOn(api, "conversation").mockResolvedValue({
      ...detail,
      conversation: { ...conversation, lifecycle_state: "archived" },
    });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click(await screen.findByRole("button", { name: "Chat actions for Existing chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "View scheduled task" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open the task chat" }));

    await waitFor(() => expect(loadConversation).toHaveBeenCalledWith(conversation.id));
    // The chat list is showing the list the row lives in: the switch is off when the
    // sidebar shows archived chats.
    await waitFor(() => expect(screen.getByRole("switch", { name: "Conversation state" })).toHaveAttribute("aria-checked", "false"));
  });

  it("adds a task to an existing chat from that chat's menu", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "schedules").mockResolvedValue([]);
    vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: ["2026-09-23T01:00:00Z"] });
    const createSchedule = vi.spyOn(api, "createSchedule").mockResolvedValue({ ...scheduledTask, conversation_id: conversation.id });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click(await screen.findByRole("button", { name: "Chat actions for Existing chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Add scheduled task" }));

    // The chat is the one the menu was opened from, so it is stated rather than chosen.
    const dialog = await screen.findByRole("dialog", { name: "New scheduled task" });
    expect(within(dialog).queryByLabelText("Which chat it runs in")).not.toBeInTheDocument();
    expect(within(dialog).getByText("Existing chat")).toBeInTheDocument();

    fireEvent.change(within(dialog).getByLabelText("Task name"), { target: { value: "Nightly check" } });
    fireEvent.change(within(dialog).getByLabelText("What should the agent do"), { target: { value: "Check the nightly build." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(createSchedule).toHaveBeenCalledWith(expect.objectContaining({
      conversation_id: conversation.id,
      project_id: project.id,
    })));
  });

  it("explains that a chat's model must be changed when it is outside the user's grant", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "schedules").mockResolvedValue([]);
    vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: ["2026-09-23T01:00:00Z"] });
    vi.spyOn(api, "createSchedule").mockRejectedValue(new Error("Conversation model is outside the authorized scope"));

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click(await screen.findByRole("button", { name: "Chat actions for Existing chat" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Add scheduled task" }));
    const dialog = await screen.findByRole("dialog", { name: "New scheduled task" });
    fireEvent.change(within(dialog).getByLabelText("Task name"), { target: { value: "Nightly check" } });
    fireEvent.change(within(dialog).getByLabelText("What should the agent do"), { target: { value: "Check the nightly build." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Switch to an authorized provider and model in the chat");
  });

  it("creates a scheduled task from a project's menu without leaving the workspace", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    const conversations = vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "schedules").mockResolvedValue([]);
    vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: ["2026-09-23T01:00:00Z"] });
    const createSchedule = vi.spyOn(api, "createSchedule").mockResolvedValue({ ...scheduledTask, name: "Nightly check" });

    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Project actions for Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "New scheduled task" }));

    const dialog = await screen.findByRole("dialog", { name: "New scheduled task" });
    expect(within(dialog).queryByLabelText("Project")).not.toBeInTheDocument();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    fireEvent.change(within(dialog).getByLabelText("Task name"), { target: { value: "Nightly check" } });
    fireEvent.change(within(dialog).getByLabelText("What should the agent do"), { target: { value: "Check the nightly build." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create task" }));

    await waitFor(() => expect(createSchedule).toHaveBeenCalledWith(expect.objectContaining({ project_id: project.id, name: "Nightly check" })));
    // The dialog steps out of the way and says where the task went.
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New scheduled task" })).not.toBeInTheDocument());
    expect(await screen.findByText(/Nightly check/)).toBeInTheDocument();
    await waitFor(() => expect(conversations.mock.calls.length).toBeGreaterThan(1));
  });
});
