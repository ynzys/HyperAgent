import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { api, type Conversation, type MessageAttachment, type Project } from "../api";

vi.mock("../product", async (original) => ({ ...await original<typeof import("../product")>(), IS_WEB_MODE: true }));
vi.mock("../WebAuthGate", () => ({
  WebAuthGate: ({ onEnterWorkspace }: { onEnterWorkspace: () => void }) => <button onClick={onEnterWorkspace}>Enter workspace</button>,
}));

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

it("lets the user choose between same-named attachments referenced in a reply", async () => {
  const project: Project = { id: "p1", display_name: "Demo", canonical_path: "", trust_state: "trusted", archived: false, removed: false };
  const conversation: Conversation = { id: "c1", project_id: project.id, title: "Web chat", lifecycle_state: "active", updated_at: "2026-11-29T00:00:00Z" };
  const first: MessageAttachment = { id: "older", kind: "video", original_name: "clip.mp4", media_type: "video/mp4", byte_size: 100, width: 0, height: 0, created_at: "2026-11-10T00:00:00Z" };
  const newer = { ...first, id: "newer", created_at: "2026-11-17T00:00:00Z" };
  const unrelated = { ...first, id: "other", original_name: "other.mp4" };
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  vi.spyOn(api, "profiles").mockResolvedValue([]);
  vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
  vi.spyOn(api, "conversation").mockResolvedValue({
    conversation,
    messages: [
      { id: "m1", role: "user", content: "", state: "completed", created_at: first.created_at, attachments: [first, unrelated] },
      { id: "m2", role: "user", content: "", state: "completed", created_at: newer.created_at, attachments: [newer] },
      { id: "m3", role: "assistant", content: "The clip is `clip.mp4`.", state: "completed", created_at: conversation.updated_at },
    ],
    runs: [],
    approvals: [],
    artifacts: [],
  });
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "interrupt", execute: "interrupt" });
  const projectResource = vi.spyOn(api, "resourceMetadata");
  const open = vi.spyOn(window, "open").mockImplementation(() => null);

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Enter workspace" }));
  fireEvent.click(await screen.findByText("Web chat"));
  fireEvent.click(await screen.findByRole("button", { name: /clip\.mp4/ }));

  const dialog = await screen.findByRole("dialog");
  const choices = within(dialog).getAllByRole("button", { name: "Preview clip.mp4" });
  expect(choices).toHaveLength(2);
  expect(within(dialog).queryByText("other.mp4")).toBeNull();
  expect(projectResource).not.toHaveBeenCalled();
  fireEvent.click(choices[1]);
  expect(open).toHaveBeenCalledWith(api.attachmentPreviewUrl(first.id), "_blank", "noopener,noreferrer");
});
