import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Project } from "../api";
import { PreviewRail } from "../preview/PreviewRail";

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const secondProject: Project = {
  ...project,
  id: "project-2",
  canonical_path: "C:/workspace/second-demo",
  display_name: "Second demo",
};

describe("PreviewRail", () => {
  afterEach(() => vi.restoreAllMocks());

  it("opens one tab per file and routes its active actions to the resource API", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });
    const openExternally = vi.spyOn(api, "openResourceExternally").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    const file = await screen.findByRole("button", { name: "notes.md" });
    fireEvent.click(file);
    await screen.findByRole("tab", { name: "notes.md" });
    fireEvent.click(file);
    expect(screen.getAllByRole("tab", { name: "notes.md" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Open externally" }));
    await waitFor(() => expect(openExternally).toHaveBeenCalledWith(project.id, "notes.md"));

    fireEvent.click(screen.getByRole("button", { name: "Close notes.md" }));
    expect(screen.queryByRole("tab", { name: "notes.md" })).not.toBeInTheDocument();
  });

  it("saves an edited text file with Ctrl+S", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });
    const saveResourceContent = vi.spyOn(api, "saveResourceContent").mockResolvedValue({ path: "notes.md", revision: "2" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });
    fireEvent.click(screen.getByRole("button", { name: "Edit source" }));
    const editor = await screen.findByRole("textbox", { name: "Edit notes.md" });
    fireEvent.change(editor, { target: { value: "# Updated" } });
    fireEvent.keyDown(document, { key: "s", ctrlKey: true });

    await waitFor(() => expect(saveResourceContent).toHaveBeenCalledWith(project.id, "notes.md", "# Updated", "1"));
  });

  it("opens unsupported Office and binary files externally instead of creating preview tabs", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "report.docx", path: "report.docx", kind: "file" }, { name: "archive.bin", path: "archive.bin", kind: "file" }] });
    const openExternally = vi.spyOn(api, "openResourceExternally").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "report.docx" }));
    fireEvent.click(screen.getByRole("button", { name: "archive.bin" }));

    await waitFor(() => expect(openExternally).toHaveBeenCalledWith(project.id, "report.docx"));
    expect(openExternally).toHaveBeenCalledWith(project.id, "archive.bin");
    expect(screen.queryByRole("tab", { name: "report.docx" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "archive.bin" })).not.toBeInTheDocument();
  });

  it("shows resource-specific commands from the file tree context menu", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "docs", path: "docs", kind: "directory" }, { name: "notes.md", path: "notes.md", kind: "file" }] });
    const openExternally = vi.spyOn(api, "openResourceExternally").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: "docs" }), { clientX: 20, clientY: 20 });
    expect(screen.getByRole("menu", { name: "Actions for docs" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Open in file explorer" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Copy path" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Open externally" })).not.toBeInTheDocument();
    expect(openExternally).not.toHaveBeenCalled();

    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu", { name: "Actions for docs" })).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByRole("button", { name: "docs" }), { clientX: 20, clientY: 20 });
    fireEvent.pointerDown(document.querySelector(".resource-context-menu-canvas-dismiss")!);
    expect(screen.queryByRole("menu", { name: "Actions for docs" })).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByRole("button", { name: "docs" }), { clientX: 20, clientY: 20 });
    fireEvent.pointerDown(screen.getByRole("button", { name: "notes.md" }), { button: 2 });
    fireEvent.contextMenu(screen.getByRole("button", { name: "notes.md" }), { clientX: 20, clientY: 20 });
    expect(screen.getByRole("menu", { name: "Actions for notes.md" })).toBeInTheDocument();
    expect(screen.queryByRole("menu", { name: "Actions for docs" })).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByRole("button", { name: "docs" }), { clientX: 20, clientY: 20 });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Actions for docs" })).not.toBeInTheDocument();
    fireEvent.contextMenu(screen.getByRole("button", { name: "notes.md" }), { clientX: 20, clientY: 20 });
    expect(screen.getByRole("menu", { name: "Actions for notes.md" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Open externally" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Open in file explorer" })).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByRole("menu", { name: "Actions for notes.md" }));
    expect(screen.queryByRole("menu", { name: "Actions for notes.md" })).not.toBeInTheDocument();
  });

  it("opens local HTML from its project preview URL with scripts sandboxed", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "site/index.html", path: "site/index.html", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "site/index.html", name: "index.html", media_type: "text/html", content: "<h1>Preview</h1>", revision: "1" });
    const previewUrl = vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("about:blank#site-index");

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "site/index.html" }));
    const frame = await waitFor(() => {
      const element = document.querySelector<HTMLIFrameElement>('iframe[title="site/index.html"]');
      expect(element).toBeInTheDocument();
      return element!;
    });

    expect(previewUrl).toHaveBeenCalledWith(project.id, "site/index.html");
    expect(frame.src).toBe("about:blank#site-index");
    expect(frame.sandbox.contains("allow-scripts")).toBe(true);
    expect(frame.sandbox.contains("allow-same-origin")).toBe(false);
    expect(screen.getByRole("button", { name: "Reload preview" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(frame).toHaveStyle({ transform: "scale(1.1)" });

    fireEvent.click(screen.getByRole("button", { name: "Edit source" }));
    expect(screen.getByRole("textbox", { name: "Edit site/index.html" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reload preview" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View rendered content" }));
    expect(document.querySelector<HTMLIFrameElement>('iframe[title="site/index.html"]')).toBeInTheDocument();
  });

  it("opens web URLs through the desktop external-open endpoint", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    const address = await screen.findByRole("textbox", { name: "Web address" });
    await waitFor(() => expect(address).toHaveValue("about:blank"));
    expect(address.closest(".resource-context-bar")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Refresh page" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Go to address" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Open externally" }));

    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("about:blank"));
  });

  it("zooms the active web tab without affecting its address or other tabs", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    const frame = await waitFor(() => {
      const element = document.querySelector<HTMLIFrameElement>('iframe[title="Web"]');
      expect(element).toBeInTheDocument();
      return element!;
    });
    expect(frame).toHaveStyle({ transform: "scale(1)" });

    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(frame).toHaveStyle({ transform: "scale(1.1)" });
    expect(screen.getByRole("button", { name: "Reset zoom" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Reset zoom" }));
    expect(frame).toHaveStyle({ transform: "scale(1)" });
  });

  it("collapses the file explorer when opening or selecting a web tab", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await screen.findByRole("button", { name: "Refresh files" });
    expect(document.querySelector(".resource-explorer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    await screen.findByRole("textbox", { name: "Web address" });
    await waitFor(() => expect(document.querySelector(".resource-explorer")).not.toBeInTheDocument());
  });

  it("restores the file explorer when returning from a web tab", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    const fileTab = await screen.findByRole("tab", { name: "notes.md" });
    expect(document.querySelector(".resource-explorer")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    await waitFor(() => expect(document.querySelector(".resource-explorer")).not.toBeInTheDocument());

    fireEvent.click(fileTab);
    await waitFor(() => expect(document.querySelector(".resource-explorer")).toBeInTheDocument());
  });

  it("keeps a web frame mounted while another resource tab is active", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    const webTab = await screen.findByRole("tab", { name: "Web" });
    const frame = document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]");
    expect(frame).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show file explorer" }));
    fireEvent.click(screen.getByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });
    expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")).toBe(frame);

    fireEvent.click(webTab);
    expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")).toBe(frame);
  });

  it("keeps a web frame mounted while another project's workspace is active", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    await screen.findByRole("tab", { name: "Web" });
    const frame = document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]");
    expect(frame).toBeInTheDocument();

    view.rerender(<PreviewRail project={secondProject} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await waitFor(() => expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")).toBe(frame));
    expect(frame?.closest(".resource-tab-content")).toHaveClass("resource-content-hidden");

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")).toBe(frame);
    expect(frame?.closest(".resource-tab-content")).not.toHaveClass("resource-content-hidden");
  });

  it("keeps an opened page mounted when the preview rail is closed", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    await screen.findByRole("tab", { name: "Web" });
    const frame = document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]");
    expect(frame).toBeInTheDocument();

    view.rerender(<PreviewRail project={project} open={false} onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")).toBe(frame);

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")).toBe(frame);
  });

  it("rejects non-HTTP addresses before assigning them to the web frame", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
    const onNotice = vi.fn();

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={onNotice} />);
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    const address = await screen.findByRole("textbox", { name: "Web address" });
    fireEvent.change(address, { target: { value: "javascript:alert(1)" } });
    fireEvent.submit(address.closest("form")!);

    expect(onNotice).toHaveBeenCalledWith("Enter a complete HTTP or HTTPS address");
    expect(document.querySelector<HTMLIFrameElement>("iframe[title=\"Web\"]")?.src).toContain("about:blank");
  });

  it("clears cached directory children when refreshing the file tree", async () => {
    let rootLoads = 0;
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (!path) {
        rootLoads += 1;
        return { path: "", items: [{ name: "docs", path: "docs", kind: "directory" }] };
      }
      return { path: "docs", items: [{ name: rootLoads === 1 ? "old.md" : "fresh.md", path: rootLoads === 1 ? "docs/old.md" : "docs/fresh.md", kind: "file" }] };
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    const directory = await screen.findByRole("button", { name: "docs" });
    fireEvent.click(directory);
    expect(await screen.findByRole("button", { name: "old.md" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Refresh files" }));
    await waitFor(() => expect(api.tree).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByRole("button", { name: "docs" }));
    expect(await screen.findByRole("button", { name: "fresh.md" })).toBeInTheDocument();
  });

  it("loads subsequent pages for a large directory", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, _path = "", offset = 0) => offset === 0
      ? { path: "", items: [{ name: "first.md", path: "first.md", kind: "file" }], next_offset: 1 }
      : { path: "", items: [{ name: "second.md", path: "second.md", kind: "file" }], next_offset: null });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "first.md" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Load more files" }));
    expect(await screen.findByRole("button", { name: "second.md" })).toBeInTheDocument();
  });

  it("keeps an independent preview workspace for each project", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (projectId) => ({
      path: "",
      items: [{ name: projectId === project.id ? "first.md" : "second.md", path: projectId === project.id ? "first.md" : "second.md", kind: "file" }],
    }));
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "first.md", name: "first.md", media_type: "text/markdown", content: "# First", revision: "1" });

    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "first.md" }));
    await screen.findByRole("tab", { name: "first.md" });

    view.rerender(<PreviewRail project={secondProject} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await screen.findByRole("button", { name: "second.md" });
    expect(screen.queryByRole("tab", { name: "first.md" })).not.toBeInTheDocument();

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(await screen.findByRole("tab", { name: "first.md" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "first.md" })).toHaveAttribute("aria-selected", "true");
  });

  it("keeps preview tabs separate for chats in the same project", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    const view = render(<PreviewRail project={project} workspaceKey={`${project.id}:chat-1`} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });

    view.rerender(<PreviewRail project={project} workspaceKey={`${project.id}:chat-2`} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await screen.findByRole("button", { name: "notes.md" });
    expect(screen.queryByRole("tab", { name: "notes.md" })).not.toBeInTheDocument();

    view.rerender(<PreviewRail project={project} workspaceKey={`${project.id}:chat-1`} open onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(await screen.findByRole("tab", { name: "notes.md" })).toHaveAttribute("aria-selected", "true");
  });

  it("hides dotfiles by default and reveals them from the explorer toolbar", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "",
      items: [
        { name: ".git", path: ".git", kind: "directory" },
        { name: ".env", path: ".env", kind: "file" },
        { name: "README.md", path: "README.md", kind: "file" },
      ],
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "README.md" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: ".git" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: ".env" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show hidden files" }));
    expect(await screen.findByRole("button", { name: ".git" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: ".env" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide hidden files" })).toBeInTheDocument();
  });
});
