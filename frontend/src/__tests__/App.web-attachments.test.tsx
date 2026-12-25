import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { api, type Conversation, type Detail, type MessageAttachment, type Project } from "../api";
import { IMAGE_PREVIEW_MODE_STORAGE_KEY } from "../product";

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
  fireEvent.click(await screen.findByRole("button", { name: "Open clip.mp4" }));

  const dialog = await screen.findByRole("dialog");
  const choices = within(dialog).getAllByRole("button", { name: "Preview clip.mp4" });
  expect(choices).toHaveLength(2);
  expect(within(dialog).queryByText("other.mp4")).toBeNull();
  expect(projectResource).not.toHaveBeenCalled();
  fireEvent.click(choices[1]);
  expect(open).toHaveBeenCalledWith(api.attachmentPreviewUrl(first.id), "_blank", "noopener,noreferrer");
});

it("opens uploaded and generated images in the default image dialog", async () => {
  const project: Project = { id: "p1", display_name: "Demo", canonical_path: "", trust_state: "trusted", archived: false, removed: false };
  const conversation: Conversation = { id: "c1", project_id: project.id, title: "Web chat", lifecycle_state: "active", updated_at: "2026-11-29T00:00:00Z" };
  const uploaded: MessageAttachment = { id: "image-1", kind: "image", original_name: "uploaded.png", media_type: "image/png", byte_size: 100, width: 100, height: 80, created_at: conversation.updated_at };
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  vi.spyOn(api, "profiles").mockResolvedValue([]);
  vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
  vi.spyOn(api, "conversation").mockResolvedValue({
    conversation,
    messages: [
      { id: "m1", role: "user", content: "", state: "completed", created_at: uploaded.created_at, attachments: [uploaded] },
      { id: "m2", role: "assistant", content: "Generated `/output/image.png`.", state: "completed", created_at: conversation.updated_at },
    ],
    runs: [],
    approvals: [],
    artifacts: [],
  });
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "interrupt", execute: "interrupt" });
  vi.spyOn(api, "resourceMetadata").mockResolvedValue({ name: "image.png", path: "output/image.png", kind: "file" });

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Enter workspace" }));
  fireEvent.click(await screen.findByText("Web chat"));
  fireEvent.click(await screen.findByRole("button", { name: "Preview uploaded.png" }));
  expect(await screen.findByRole("dialog")).toHaveTextContent("uploaded.png");
  fireEvent.click(screen.getByRole("button", { name: "Close preview" }));

  fireEvent.click(screen.getByRole("button", { name: "Open /output/image.png" }));
  expect(await screen.findByRole("dialog")).toHaveTextContent("image.png");
  const generatedImage = screen.getByAltText("image.png");
  expect(generatedImage).toHaveAttribute("src", api.resourceBlobUrl(project.id, "output/image.png"));
  Object.defineProperties(generatedImage, { naturalWidth: { value: 1600 }, naturalHeight: { value: 900 } });
  fireEvent.load(generatedImage);
  expect(generatedImage.style.width).toBe("1600px");
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  expect(generatedImage.style.width).toBe("2000px");
  fireEvent.click(screen.getByRole("button", { name: "Close preview" }));

  fireEvent.click(screen.getByRole("button", { name: "Settings" }));
  fireEvent.click(screen.getByRole("button", { name: "Appearance" }));
  fireEvent.click(screen.getByRole("radio", { name: /Use the side panel/ }));
  await waitFor(() => expect(localStorage.getItem(IMAGE_PREVIEW_MODE_STORAGE_KEY)).toBe("panel"));
  fireEvent.click(screen.getByRole("button", { name: "Back to app" }));
  fireEvent.click(screen.getByRole("button", { name: "Open /output/image.png" }));
  await waitFor(() => expect(document.querySelector(".preview-toggle[aria-pressed='true']")).toBeInTheDocument());
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("closes an image dialog when the active conversation changes", async () => {
  const project: Project = { id: "p1", display_name: "Demo", canonical_path: "", trust_state: "trusted", archived: false, removed: false };
  const firstConversation: Conversation = { id: "c1", project_id: project.id, title: "First chat", lifecycle_state: "active", updated_at: "2026-11-29T00:00:00Z" };
  const secondConversation: Conversation = { id: "c2", project_id: project.id, title: "Second chat", lifecycle_state: "active", updated_at: "2026-11-29T01:00:00Z" };
  const firstDetail: Detail = {
    conversation: firstConversation,
    messages: [{ id: "m1", role: "assistant", content: "Generated `output/image.png`.", state: "completed", created_at: firstConversation.updated_at }],
    runs: [],
    approvals: [],
    artifacts: [],
  };
  const secondDetail: Detail = {
    conversation: secondConversation,
    messages: [{ id: "m2", role: "assistant", content: "Another conversation.", state: "completed", created_at: secondConversation.updated_at }],
    runs: [],
    approvals: [],
    artifacts: [],
  };
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  vi.spyOn(api, "profiles").mockResolvedValue([]);
  vi.spyOn(api, "conversations").mockResolvedValue([firstConversation, secondConversation]);
  vi.spyOn(api, "conversation").mockImplementation(async (id) => id === secondConversation.id ? secondDetail : firstDetail);
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "interrupt", execute: "interrupt" });

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Enter workspace" }));
  fireEvent.click(await screen.findByText("First chat"));
  fireEvent.click(await screen.findByRole("button", { name: "Open output/image.png" }));
  expect(await screen.findByRole("dialog")).toHaveTextContent("image.png");

  fireEvent.click(screen.getByText("Second chat"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(await screen.findByText("First chat"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});
