import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../product", async () => {
  const actual = await vi.importActual<typeof import("../product")>("../product");
  return { ...actual, IS_DESKTOP_MODE: false, IS_WEB_MODE: true };
});

import { ApiError, api, type Project } from "../api";
import { PreviewRail } from "../preview/PreviewRail";

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

describe("PreviewRail Web mode", () => {
  afterEach(() => vi.restoreAllMocks());

  it("opens the fallback homepage without a notice when admin settings return 403", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockRejectedValue(new ApiError("Administrator authentication required", null, 403));
    const onNotice = vi.fn();

    const { container } = render(<PreviewRail project={project} open onNotice={onNotice} />);
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Open web page" }));

    expect(await screen.findByRole("tab", { name: "www.deepseek.com" })).toHaveAttribute("aria-selected", "true");
    expect(container.querySelector("iframe")).toHaveAttribute("src", "https://www.deepseek.com/");
    expect(onNotice).not.toHaveBeenCalled();
  });

  it("does not show the server-side project folder button", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const openProjectDirectory = vi.spyOn(api, "openProjectDirectory").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "Refresh files" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open terminal" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open project folder" })).not.toBeInTheDocument();
    expect(openProjectDirectory).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Refresh files" }));
    expect(openProjectDirectory).not.toHaveBeenCalled();
  });

  it("opens a web tab in a browser tab while keeping server-side local resource actions hidden", async () => {
    const publishedUrl = "https://webpub.myseek.fun/published/eddcea48b3eaee02/index.html";
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: publishedUrl });
    const openWindow = vi.spyOn(window, "open").mockReturnValue(null);

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Open web page" }));

    const address = await screen.findByRole("textbox", { name: "Web address" });
    await waitFor(() => expect(address).toHaveValue(publishedUrl));
    const openExternally = screen.getByRole("button", { name: "Open externally" });
    expect(screen.queryByRole("button", { name: "Open project folder" })).not.toBeInTheDocument();
    fireEvent.click(openExternally);

    await waitFor(() => expect(openWindow).toHaveBeenCalledWith(publishedUrl, "_blank", "noopener,noreferrer"));
  });

  it("uses loaded workspace files to resolve partial paths in Web mode", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (path === "src") return { path, items: [{ kind: "file", name: "notes.md", path: "src/notes.md" }] };
      if (path === "docs") return { path, items: [{ kind: "file", name: "notes.md", path: "docs/notes.md" }] };
      return { path: "", items: [{ kind: "directory", name: "src", path: "src" }, { kind: "directory", name: "docs", path: "docs" }] };
    });
    const resourceMetadata = vi.spyOn(api, "resourceMetadata").mockRejectedValue(new Error("Project or path not found"));
    const resourceContent = vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "docs/notes.md", name: "notes.md", media_type: "text/markdown", content: "# Docs", revision: "1" });
    const localPreviewMetadata = vi.spyOn(api, "localPreviewMetadata");

    const { rerender } = render(<PreviewRail project={project} open onNotice={vi.fn()} />);
    await screen.findByRole("button", { name: "src" });

    rerender(<PreviewRail project={project} open onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "notes.md", requestId: "web-partial-path" }} />);
    expect(await screen.findByRole("dialog", { name: "Choose a workspace file" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "docs/notes.md" }));

    expect(await screen.findByRole("heading", { name: "Docs" })).toBeInTheDocument();
    expect(resourceMetadata).toHaveBeenCalledWith(project.id, "notes.md");
    expect(resourceContent).toHaveBeenCalledWith(project.id, "docs/notes.md");
    expect(api.tree).toHaveBeenCalledWith(project.id, "docs", 0);
    expect(localPreviewMetadata).not.toHaveBeenCalled();
  });
});
