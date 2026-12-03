import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { App } from "../App";

const account = {
  id: "account-1",
  login: "reader",
  email: "reader@example.test",
  display_name: "Reader",
  role: "user",
  status: "active",
  email_verified: true,
  api_enabled: true,
  mfa_enabled: false,
};

const project = {
  id: "project-1",
  canonical_path: "web://project-1",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const conversation = {
  id: "conversation-1",
  project_id: project.id,
  title: "Saved chat",
  lifecycle_state: "active" as const,
  updated_at: "2026-12-03T00:00:00Z",
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((complete) => { resolve = complete; });
  return { promise, resolve };
}

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

vi.mock("../WebAuthGate", () => ({
  WebAuthGate: ({ onAuthenticated }: { onAuthenticated: (value: typeof account) => void }) => (
    <button type="button" onClick={() => onAuthenticated(account)}>Sign in</button>
  ),
}));

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

it("keeps the Web workspace covered until the remembered conversation is restored", async () => {
  window.localStorage.setItem(
    `hyperagent.lastConversation.v1:web:${account.id}`,
    JSON.stringify({ projectId: project.id, conversationId: conversation.id }),
  );
  const detailRequest = deferred<any>();
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  vi.spyOn(api, "profiles").mockResolvedValue([]);
  vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
  vi.spyOn(api, "conversation").mockReturnValue(detailRequest.promise);
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({
    execution_backend: "local_shell",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "interrupt",
  });

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

  const restoringMessage = await screen.findByText("Restoring your workspace");
  const restoringStatus = restoringMessage.closest('[role="status"]');
  expect(restoringStatus).not.toBeNull();
  await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(conversation.id));
  expect(restoringStatus).toHaveAttribute("aria-busy", "true");
  expect(document.querySelector("main.shell")).toHaveAttribute("aria-hidden", "true");

  detailRequest.resolve({
    conversation,
    messages: [{ id: "message-1", role: "assistant", content: "Restored response", state: "completed", created_at: "2026-12-03T00:00:01Z" }],
    runs: [],
    approvals: [],
    artifacts: [],
  });

  expect(await screen.findByText("Restored response")).toBeInTheDocument();
  expect(screen.queryByText("Restoring your workspace")).not.toBeInTheDocument();
  expect(document.querySelector("main.shell")).not.toHaveAttribute("aria-hidden", "true");
  expect(document.querySelector(".project-draft-stage")).not.toBeInTheDocument();
});

it("opens a new Web project directly into its draft instead of flashing the empty-chat stage", async () => {
  let projectCreated = false;
  const projectListAfterCreate = deferred<typeof project[]>();
  const createdConversation = { ...conversation, id: "conversation-created", title: "Build a sample" };
  const detailAfterSend = deferred<any>();
  const permissionPolicy = {
    execution_backend: "local_shell" as const,
    filesystem_read: "interrupt" as const,
    filesystem_write: "interrupt" as const,
    execute: "interrupt" as const,
  };
  vi.spyOn(api, "projects").mockImplementation(async () => projectCreated ? projectListAfterCreate.promise : []);
  vi.spyOn(api, "profiles").mockResolvedValue([]);
  vi.spyOn(api, "conversations").mockResolvedValue([]);
  vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue(permissionPolicy);
  vi.spyOn(api, "saveConversationPermissionPreset").mockResolvedValue(permissionPolicy);
  vi.spyOn(api, "createConversation").mockResolvedValue(createdConversation);
  vi.spyOn(api, "send").mockResolvedValue({
    message: { id: "first-message", run_id: "first-run", role: "user", content: "Build a sample", state: "complete", created_at: "2026-12-03T00:00:01Z" },
    run: { id: "first-run", trigger_message_id: "first-message", status: "queued", sequence: 1, capability_summary: null, side_effect_event_count: 0 },
    queued: false,
  } as any);
  vi.spyOn(api, "conversation").mockReturnValue(detailAfterSend.promise);
  const createProjectRequest = vi.spyOn(api, "createWebProject").mockImplementation(async () => {
    projectCreated = true;
    return { project, conversations: [] };
  });
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({
    execution_backend: "local_shell",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "interrupt",
  });

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await waitFor(() => expect(document.querySelector(".runtime-startup")).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: /New server project|新建服务端项目/ }));
  fireEvent.change(await screen.findByLabelText(/Project name|项目名称/), { target: { value: "Demo" } });

  let emptyChatStageAppeared = false;
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node instanceof Element && (node.matches(".empty-stage") || node.querySelector(".empty-stage"))) {
          emptyChatStageAppeared = true;
        }
      }
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });
  fireEvent.click(screen.getByRole("button", { name: /Create project|创建项目/ }));
  await waitFor(() => expect(createProjectRequest).toHaveBeenCalledWith("Demo"));
  projectListAfterCreate.resolve([project]);

  expect(await screen.findByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
  const composer = document.querySelector<HTMLTextAreaElement>(".composer textarea");
  expect(composer).not.toBeNull();
  fireEvent.change(composer!, { target: { value: "Build a sample" } });
  fireEvent.keyDown(composer!, { key: "Enter", code: "Enter", charCode: 13 });
  await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(createdConversation.id));
  expect(screen.getByRole("heading", { name: "Let’s make something together in Demo." })).toBeInTheDocument();
  expect(emptyChatStageAppeared).toBe(false);
  detailAfterSend.resolve({
    conversation: createdConversation,
    messages: [{ id: "first-message", role: "user", content: "Build a sample", state: "completed", created_at: "2026-12-03T00:00:01Z" }],
    runs: [],
    approvals: [],
    artifacts: [],
  });
  await waitFor(() => expect(document.querySelector(".project-draft-stage")).not.toBeInTheDocument());
  observer.disconnect();
  expect(emptyChatStageAppeared).toBe(false);
});
