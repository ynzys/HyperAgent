import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useImperativeHandle, useRef, useState, type Ref } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CanvasTabHandle } from "../preview/CanvasTab";

const nativePreview = vi.hoisted(() => {
  const listeners = new Map<string, Set<(event: { payload: unknown }) => void>>();
  return {
    enabled: false,
    listeners,
    invoke: vi.fn().mockResolvedValue(undefined),
    controlCanvasView: vi.fn(),
    selectCanvasElements: vi.fn((elementIds: string[]) => elementIds),
    clearCanvasSelection: vi.fn(),
    commandCompleted: null as null | ((requestId: string, output: string, exitCode: number | null, truncated: boolean) => void),
    listen: vi.fn((eventName: string, handler: (event: { payload: unknown }) => void) => {
      const handlers = listeners.get(eventName) || new Set();
      handlers.add(handler);
      listeners.set(eventName, handlers);
      return Promise.resolve(() => handlers.delete(handler));
    }),
  };
});

vi.mock("@tauri-apps/api/core", () => ({
  isTauri: () => nativePreview.enabled,
  invoke: nativePreview.invoke,
}));

vi.mock("@tauri-apps/api/event", () => ({ listen: nativePreview.listen }));
vi.mock("../preview/TerminalTab", () => ({
  TerminalTab: ({ sessionId, directory, commandRequest, onCommandCompleted }: {
    sessionId: string;
    directory: string;
    commandRequest?: { command: string };
    onCommandCompleted?: (requestId: string, output: string, exitCode: number | null, truncated: boolean) => void;
  }) => {
    nativePreview.commandCompleted = onCommandCompleted || null;
    return <div data-testid="terminal-session" data-session-id={sessionId} data-directory={directory} data-command={commandRequest?.command} />;
  },
}));
vi.mock("../preview/CanvasTab", () => ({
  CanvasTab: ({ content, onChange, ref }: { content: string; onChange: (content: string) => void; ref?: Ref<CanvasTabHandle> }) => {
    const [liveDirty, setLiveDirty] = useState(false);
    const contentRef = useRef(content);
    contentRef.current = content;
    useImperativeHandle(ref, () => ({
      exportSvg: async () => "<svg/>",
      isReady: () => true,
      readScene: () => ({ total: 0, offset: 0, next_offset: null, elements: [] }),
      applyAction: () => [],
      controlView: nativePreview.controlCanvasView,
      selectElements: nativePreview.selectCanvasElements,
      clearSelection: nativePreview.clearCanvasSelection,
      serialize: () => contentRef.current === "{}" ? "{\"elements\":[],\"appState\":{},\"files\":{}}" : contentRef.current,
      hasUnsavedChanges: () => liveDirty || contentRef.current.includes(" edited"),
      markSaved: () => undefined,
    }), [content, liveDirty]);
    return <div data-testid="canvas-editor" data-content={content}>
      <button type="button" onClick={() => onChange(`${content} edited`)}>Draw test shape</button>
      <button type="button" onClick={() => setLiveDirty(true)}>Make live-only canvas edit</button>
    </div>;
  },
}));

import { ApiError, api, type Project } from "../api";
import { IS_DESKTOP_MODE } from "../product";
import * as product from "../product";
import { PreviewRail } from "../preview/PreviewRail";
import { PreviewTabActionsPopup } from "../preview/PreviewTabActionsPopup";

function clickTabAction(label: string) {
  fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
  fireEvent.click(screen.getByRole("menuitem", { name: label }));
}

function emitNativePreviewEvent(eventName: string, payload: unknown) {
  for (const handler of nativePreview.listeners.get(eventName) || []) handler({ payload });
}

function latestNativeTabActionsSessionId() {
  const call = [...nativePreview.invoke.mock.calls].reverse().find(([command]) => command === "preview_tab_actions_popup_open");
  return (call?.[1] as { sessionId?: string } | undefined)?.sessionId || "";
}

async function selectNativeTabAction(action: string) {
  fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
  await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.any(Object)));
  await waitFor(() => expect(nativePreview.listeners.has("preview-tab-actions-selected")).toBe(true));
  act(() => emitNativePreviewEvent("preview-tab-actions-selected", { sessionId: latestNativeTabActionsSessionId(), action }));
}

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
const originalClipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");

describe("PreviewRail", () => {
  afterEach(() => {
    nativePreview.enabled = false;
    nativePreview.invoke.mockReset().mockResolvedValue(undefined);
    nativePreview.listen.mockClear();
    nativePreview.listeners.clear();
    nativePreview.commandCompleted = null;
    nativePreview.controlCanvasView.mockClear();
    nativePreview.selectCanvasElements.mockClear();
    nativePreview.clearCanvasSelection.mockClear();
    vi.restoreAllMocks();
    if (originalClipboardDescriptor) Object.defineProperty(navigator, "clipboard", originalClipboardDescriptor);
    else Reflect.deleteProperty(navigator, "clipboard");
  });

  it("exports SVG into the open output directory without a success notice", async () => {
    const content = JSON.stringify({ type: "excalidraw", version: 2, source: "hyperagent", elements: [], appState: {}, files: {} });
    const createResourceFile = vi.spyOn(api, "createResourceFile").mockImplementation(async (_projectId, path) => ({ path, revision: "1" }));
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (!path) return { path, items: [{ name: "excalidraw", path: "excalidraw", kind: "directory" }] };
      if (path === "excalidraw") return { path, items: [{ name: "output-svg", path: "excalidraw/output-svg", kind: "directory" }] };
      if (path === "excalidraw/output-svg") {
        const exportedPath = String(createResourceFile.mock.calls.at(-1)?.[1] || "");
        return { path, items: [{ name: exportedPath.split("/").at(-1) || "", path: exportedPath, kind: "file" }] };
      }
      return { path, items: [] };
    });
    const loadResourceContent = vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({ path, name: path, media_type: "application/octet-stream", content, revision: "1" }));
    const onNotice = vi.fn();

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={onNotice} />);
    clickTabAction("New canvas");

    const tab = await screen.findByRole("tab", { name: /canvas-\d+\.excalidraw/ });
    expect(tab).toHaveAttribute("aria-selected", "true");
    expect(createResourceFile).toHaveBeenCalledWith(project.id, expect.stringMatching(/^excalidraw\/canvas-\d+\.excalidraw$/), content);
    expect(await screen.findByTestId("canvas-editor")).toHaveAttribute("data-content", content);
    expect(loadResourceContent).toHaveBeenCalledWith(project.id, expect.stringMatching(/^excalidraw\/canvas-\d+\.excalidraw$/));
    const saveButton = screen.getByRole("button", { name: "Save file" });
    expect(saveButton).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Draw test shape" }));
    await waitFor(() => expect(saveButton).toBeEnabled());
    expect(screen.queryByRole("button", { name: "Open externally" })).not.toBeInTheDocument();
    expect(onNotice).not.toHaveBeenCalled();

    const exportButton = screen.getByRole("button", { name: "Export SVG" });
    expect(saveButton.nextElementSibling).toBe(exportButton);
    expect(screen.getByTestId("canvas-editor")).not.toContainElement(exportButton);
    fireEvent.click(exportButton);
    await waitFor(() => expect(createResourceFile).toHaveBeenCalledTimes(2));
    expect(createResourceFile).toHaveBeenLastCalledWith(project.id, expect.stringMatching(/^excalidraw\/output-svg\/canvas-\d+-\d+\.svg$/), "<svg/>");
    const exportedPath = String(createResourceFile.mock.calls.at(-1)?.[1]);
    await screen.findByRole("button", { name: exportedPath.split("/").at(-1) });
    expect(screen.getByRole("button", { name: "excalidraw" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "output-svg" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: exportedPath.split("/").at(-1) })).toBeInTheDocument();
    expect(onNotice).not.toHaveBeenCalled();
  });

  it("preserves unrelated expanded folders when deleting a file or directory", async () => {
    const removedPaths = new Set<string>();
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      const items = path === ""
        ? [{ name: "docs", path: "docs", kind: "directory" as const }, { name: "assets", path: "assets", kind: "directory" as const }]
        : path === "docs"
          ? [...(!removedPaths.has("docs/nested") ? [{ name: "nested", path: "docs/nested", kind: "directory" as const }] : []), { name: "readme.md", path: "docs/readme.md", kind: "file" as const }]
          : path === "docs/nested"
            ? [...(!removedPaths.has("docs/nested/delete-me.md") ? [{ name: "delete-me.md", path: "docs/nested/delete-me.md", kind: "file" as const }] : []), { name: "keep.md", path: "docs/nested/keep.md", kind: "file" as const }]
            : path === "assets"
              ? [{ name: "asset.md", path: "assets/asset.md", kind: "file" as const }]
              : [];
      return { path, items };
    });
    const deleteResource = vi.spyOn(api, "deleteResource").mockImplementation(async (_projectId, path) => {
      removedPaths.add(path);
      return { ok: true };
    });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "docs" }));
    fireEvent.click(await screen.findByRole("button", { name: "nested" }));
    fireEvent.click(await screen.findByRole("button", { name: "assets" }));
    expect(await screen.findByRole("button", { name: "asset.md" })).toBeInTheDocument();

    fireEvent.contextMenu(screen.getByRole("button", { name: "delete-me.md" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    expect(deleteResource).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Confirm deletion" })).toHaveTextContent('Delete file "delete-me.md"? This cannot be undone.');
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(deleteResource).toHaveBeenCalledWith(project.id, "docs/nested/delete-me.md"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "delete-me.md" })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "keep.md" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "asset.md" })).toBeInTheDocument();

    fireEvent.contextMenu(screen.getByRole("button", { name: "nested" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(deleteResource).toHaveBeenCalledWith(project.id, "docs/nested"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "nested" })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "docs" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "asset.md" })).toBeInTheDocument();
  });

  it("opens a terminal tab in the selected project directory on desktop", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const { container } = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    clickTabAction("Open terminal");

    expect(screen.getByRole("tab", { name: "Terminal 1" })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(container.querySelector("[data-testid='terminal-session']")).toHaveAttribute("data-directory", project.canonical_path));
  });

  it("opens and selects a terminal tab from a preview request", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "terminal", action: "open", requestId: "terminal:tool-call-1" }} />);

    expect(await screen.findByRole("tab", { name: "Terminal 1" })).toHaveAttribute("aria-selected", "true");
  });

  it("switches from a terminal to the requested canvas before reading it", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockResolvedValue({
      name: "canvas.excalidraw", path: "excalidraw/canvas.excalidraw", kind: "file",
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "excalidraw/canvas.excalidraw", name: "canvas.excalidraw",
      media_type: "application/json", content: "{}", encoding: "utf-8", revision: "1",
    });
    const claim = vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "read", path: "excalidraw/canvas.excalidraw", offset: 0 },
      claim_token: "claim-1", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    clickTabAction("Open terminal");
    expect(await screen.findByRole("tab", { name: "Terminal 1" })).toHaveAttribute("aria-selected", "true");

    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "action-1", projectId: project.id, conversationId: "conversation-1" }}
    />);

    expect(await screen.findByRole("tab", { name: "canvas.excalidraw" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByTestId("canvas-editor")).toBeInTheDocument();
    await waitFor(() => expect(claim).toHaveBeenCalledWith("action-1", project.id, "conversation-1"));
    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      { actionId: "action-1", projectId: project.id, conversationId: "conversation-1", claimToken: "claim-1" },
      { output: { total: 0, offset: 0, next_offset: null, elements: [] } },
    ));
  });

  it("acknowledges canvas creation once the new editor is ready", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "createResourceFile").mockImplementation(async (_projectId, path) => ({ path, revision: "1" }));
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({
      path, name: path.split("/").at(-1)!, media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    }));
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "create" }, claim_token: "claim-create", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });

    render(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "create-1", projectId: project.id, conversationId: "conversation-1" }}
    />);

    const tab = await screen.findByRole("tab", { name: /canvas-\d+\.excalidraw/ });
    expect(tab).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "create-1", claimToken: "claim-create" }),
      expect.objectContaining({
        output: expect.objectContaining({ path: expect.stringMatching(/^excalidraw\/canvas-\d+\.excalidraw$/), created: true, saved: true }),
      }),
    ));
  });

  it("opens and closes a canvas tab without creating a terminal", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockResolvedValue({
      name: "canvas.excalidraw", path: "excalidraw/canvas.excalidraw", kind: "file",
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "excalidraw/canvas.excalidraw", name: "canvas.excalidraw",
      media_type: "application/json", content: "{}", encoding: "utf-8", revision: "1",
    });
    const claim = vi.spyOn(api, "claimCanvasAction");
    claim.mockResolvedValueOnce({
      action: { action: "open", path: "excalidraw/canvas.excalidraw" },
      claim_token: "open-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "canvas-open", projectId: project.id, conversationId: "conversation-1" }}
    />);

    expect(await screen.findByRole("tab", { name: "canvas.excalidraw" })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "canvas-open" }),
      { output: { path: "excalidraw/canvas.excalidraw", opened: true } },
    ));
    expect(screen.queryByTestId("terminal-session")).not.toBeInTheDocument();

    claim.mockResolvedValueOnce({
      action: { action: "close", path: "excalidraw/canvas.excalidraw" },
      claim_token: "close-claim", remaining_ms: 5_000,
    });
    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "canvas-close", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
    await waitFor(() => expect(acknowledge).toHaveBeenLastCalledWith(
      expect.objectContaining({ actionId: "canvas-close" }),
      { output: { path: "excalidraw/canvas.excalidraw", closed: true, discarded_unsaved_changes: false } },
    ));
    expect(screen.queryByTestId("terminal-session")).not.toBeInTheDocument();
  });

  it("does not warn when manually closing an untouched canvas opened by the AI tool", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockResolvedValue({
      name: "canvas.excalidraw", path: "excalidraw/canvas.excalidraw", kind: "file",
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "excalidraw/canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "open", path: "excalidraw/canvas.excalidraw" },
      claim_token: "open-untouched-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    render(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "open-untouched-canvas", projectId: project.id, conversationId: "conversation-1" }}
    />);
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "open-untouched-canvas" }),
      { output: { path: "excalidraw/canvas.excalidraw", opened: true } },
    ));

    fireEvent.click(screen.getByRole("button", { name: "Close canvas.excalidraw" }));

    expect(screen.queryByRole("dialog", { name: "Unsaved changes" })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
  });

  it("lists project canvases for chat without opening the file tree or any canvas", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (path === "") return {
        path, items: [
          { name: "excalidraw", path: "excalidraw", kind: "directory" },
          { name: "notes", path: "notes", kind: "directory" },
        ],
      };
      if (path === "excalidraw") return {
        path, items: [{ name: "flow.excalidraw", path: "excalidraw/flow.excalidraw", kind: "file" }],
      };
      if (path === "notes") return {
        path, items: [{ name: "other.excalidraw", path: "notes/other.excalidraw", kind: "file" }],
      };
      return { path, items: [] };
    });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "list" }, claim_token: "list-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("Open terminal");
    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "canvas-list", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "canvas-list" }),
      { output: { canvases: [
        { name: "flow.excalidraw", path: "excalidraw/flow.excalidraw" },
        { name: "other.excalidraw", path: "notes/other.excalidraw" },
      ], truncated: false } },
    ));
    expect(screen.queryByRole("tab", { name: "flow.excalidraw" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "excalidraw" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Terminal 1" })).toBeInTheDocument();
  });

  it("lists currently open canvas tabs without scanning or opening the file tree", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const tree = vi.mocked(api.tree);
    const createResourceFile = vi.spyOn(api, "createResourceFile")
      .mockImplementation(async (_projectId, path) => ({ path, revision: "1" }));
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({
      path, name: path.split("/").at(-1)!, media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    }));
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "list_open" }, claim_token: "list-open-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("New canvas");
    const canvasTab = await screen.findByRole("tab", { name: /canvas-.*\.excalidraw/ });
    const canvasPath = String(createResourceFile.mock.calls[0][1]);
    const canvasName = canvasPath.split("/").at(-1)!;
    tree.mockClear();

    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "list-open-canvases", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "list-open-canvases" }),
      { output: { canvases: [{
        name: canvasName, path: canvasPath, active: true,
      }], active_path: canvasPath } },
    ));
    expect(tree).not.toHaveBeenCalled();
    expect(canvasTab).toBeInTheDocument();
  });

  it("renames a canvas file and updates its open tab without changing tree visibility", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const tree = vi.mocked(api.tree);
    const createResourceFile = vi.spyOn(api, "createResourceFile")
      .mockImplementation(async (_projectId, path) => ({ path, revision: "1" }));
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({
      path, name: path.split("/").at(-1)!, media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    }));
    const resourceMetadata = vi.spyOn(api, "resourceMetadata").mockImplementation(async (_projectId, path) => ({
      name: path.split("/").at(-1)!, path, kind: "file",
    }));
    const renameResource = vi.spyOn(api, "renameResource").mockResolvedValue({
      name: "renamed.excalidraw", path: "excalidraw/renamed.excalidraw", kind: "file",
    });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "rename", path: "excalidraw/canvas.excalidraw", new_name: "renamed.excalidraw" },
      claim_token: "rename-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("New canvas");
    await screen.findByRole("tab", { name: /canvas-.*\.excalidraw/ });
    const canvasPath = String(createResourceFile.mock.calls[0][1]);
    resourceMetadata.mockResolvedValue({ name: canvasPath.split("/").at(-1)!, path: canvasPath, kind: "file" });
    renameResource.mockResolvedValue({
      name: "renamed.excalidraw", path: "excalidraw/renamed.excalidraw", kind: "file",
    });
    tree.mockClear();

    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "rename-canvas", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "rename-canvas" }),
      { output: {
        old_path: canvasPath, path: "excalidraw/renamed.excalidraw", name: "renamed.excalidraw", renamed: true,
      } },
    ));
    expect(resourceMetadata).toHaveBeenCalledWith(project.id, "excalidraw/canvas.excalidraw");
    expect(renameResource).toHaveBeenCalledWith(project.id, canvasPath, "renamed.excalidraw");
    expect(await screen.findByRole("tab", { name: "renamed.excalidraw" })).toBeInTheDocument();
    expect(tree).toHaveBeenCalled();
  });

  it.each([
    { action: { action: "zoom_in" }, output: { path: "canvas.excalidraw", action: "zoom_in", changed_content: false } },
    { action: { action: "center_canvas" }, output: { path: "canvas.excalidraw", action: "center_canvas", changed_content: false } },
    { action: { action: "center_selection" }, output: { path: "canvas.excalidraw", action: "center_selection", changed_content: false } },
    { action: { action: "select", element_ids: ["element-1"] }, output: { path: "canvas.excalidraw", selected_ids: ["element-1"] } },
  ])("routes canvas viewport and selection actions to the active editor", async ({ action, output }) => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: action as never, claim_token: "canvas-view-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    await screen.findByRole("tab", { name: "canvas.excalidraw" });

    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "canvas-view", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "canvas-view" }), { output },
    ));
    if (action.action === "select") expect(nativePreview.selectCanvasElements).toHaveBeenCalledWith(["element-1"]);
    else expect(nativePreview.controlCanvasView).toHaveBeenCalledWith(action);
  });

  it("closes all canvas tabs while preserving non-canvas tabs", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (path === "") return { path, items: [{ name: "excalidraw", path: "excalidraw", kind: "directory" }] };
      if (path === "excalidraw") return { path, items: [
        { name: "first.excalidraw", path: "excalidraw/first.excalidraw", kind: "file" },
        { name: "second.excalidraw", path: "excalidraw/second.excalidraw", kind: "file" },
      ] };
      return { path, items: [] };
    });
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({
      path, name: path.split("/").at(-1)!, media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    }));
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "close_all" }, claim_token: "close-all-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "excalidraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "first.excalidraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "second.excalidraw" }));
    clickTabAction("Open terminal");
    expect(await screen.findByRole("tab", { name: "Terminal 1" })).toBeInTheDocument();
    expect(screen.getAllByRole("tab")).toHaveLength(3);

    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "close-all-canvases", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "close-all-canvases" }),
      { output: { closed: ["excalidraw/first.excalidraw", "excalidraw/second.excalidraw"], closed_count: 2, discarded_unsaved_changes: false } },
    ));
    expect(screen.getAllByRole("tab")).toHaveLength(1);
    expect(screen.getByRole("tab", { name: "Terminal 1" })).toBeInTheDocument();
  });

  it("closes the preview when close-all removes the last open tab", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "close_all" }, claim_token: "last-canvas-claim", remaining_ms: 5_000,
    });
    vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const onClose = vi.fn();
    const view = render(<PreviewRail project={project} open onClose={onClose} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    expect(await screen.findByRole("tab", { name: "canvas.excalidraw" })).toBeInTheDocument();

    view.rerender(<PreviewRail
      project={project}
      open
      onClose={onClose}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "close-last-canvas", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("keeps every canvas tab open when close-all encounters unsaved changes", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => path === ""
      ? { path, items: [{ name: "first.excalidraw", path: "first.excalidraw", kind: "file" }] }
      : { path, items: [] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "first.excalidraw", name: "first.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "close_all" }, claim_token: "close-all-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "first.excalidraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Draw test shape" }));
    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "close-all-dirty", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "close-all-dirty" }),
      { error: expect.stringContaining("Save open canvas files") },
    ));
    expect(screen.getByRole("tab", { name: "first.excalidraw" })).toBeInTheDocument();
  });

  it("closes a dirty canvas without saving only when the AI tool explicitly requests discard", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockResolvedValue({
      name: "canvas.excalidraw", path: "excalidraw/canvas.excalidraw", kind: "file",
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "excalidraw/canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    const claim = vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "open", path: "excalidraw/canvas.excalidraw" },
      claim_token: "open-dirty-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const save = vi.spyOn(api, "saveResourceContent");
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "open-dirty-canvas", projectId: project.id, conversationId: "conversation-1" }}
    />);
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith(
      expect.objectContaining({ actionId: "open-dirty-canvas" }),
      { output: { path: "excalidraw/canvas.excalidraw", opened: true } },
    ));
    fireEvent.click(await screen.findByRole("button", { name: "Draw test shape" }));

    claim.mockResolvedValueOnce({
      action: { action: "close", path: "excalidraw/canvas.excalidraw", discard_unsaved_changes: true },
      claim_token: "discard-close-claim", remaining_ms: 5_000,
    });
    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "discard-dirty-canvas", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenLastCalledWith(
      expect.objectContaining({ actionId: "discard-dirty-canvas" }),
      { output: {
        path: "excalidraw/canvas.excalidraw", closed: true, discarded_unsaved_changes: true,
      } },
    ));
    expect(save).not.toHaveBeenCalled();
    expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument();
  });

  it("closes all dirty canvases without saving only when explicitly requested by the AI tool", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "first.excalidraw", path: "first.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "first.excalidraw", name: "first.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    const claim = vi.spyOn(api, "claimCanvasAction").mockResolvedValue({
      action: { action: "close_all", discard_unsaved_changes: true },
      claim_token: "discard-close-all-claim", remaining_ms: 5_000,
    });
    const acknowledge = vi.spyOn(api, "acknowledgeCanvasAction").mockResolvedValue({ ok: true });
    const save = vi.spyOn(api, "saveResourceContent");
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "first.excalidraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Draw test shape" }));
    claim.mockResolvedValueOnce({
      action: { action: "close_all", discard_unsaved_changes: true },
      claim_token: "discard-close-all-claim", remaining_ms: 5_000,
    });
    view.rerender(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={vi.fn()}
      canvasActionRequest={{ actionId: "discard-all-dirty", projectId: project.id, conversationId: "conversation-1" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenLastCalledWith(
      expect.objectContaining({ actionId: "discard-all-dirty" }),
      { output: {
        closed: ["first.excalidraw"], closed_count: 1, discarded_unsaved_changes: true,
      } },
    ));
    expect(save).not.toHaveBeenCalled();
    expect(screen.queryByRole("tab", { name: "first.excalidraw" })).not.toBeInTheDocument();
  });

  it("asks before closing a manually edited canvas tab", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    fireEvent.click(await screen.findByRole("button", { name: "Draw test shape" }));
    const close = await screen.findByRole("button", { name: "Close canvas.excalidraw" });

    fireEvent.click(close);

    expect(await screen.findByRole("dialog", { name: "Unsaved changes" })).toBeInTheDocument();
    expect(screen.getByText("Discard unsaved changes to canvas.excalidraw?")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "canvas.excalidraw" })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
  });

  it("closes an untouched canvas without showing an unsaved-changes prompt", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    fireEvent.click(await screen.findByRole("button", { name: "Close canvas.excalidraw" }));

    expect(screen.queryByRole("dialog", { name: "Unsaved changes" })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
  });

  it("saves a manually edited canvas before closing when requested", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    const save = vi.spyOn(api, "saveResourceContent").mockResolvedValue({
      path: "canvas.excalidraw", revision: "2",
    });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    fireEvent.click(await screen.findByRole("button", { name: "Draw test shape" }));
    fireEvent.click(await screen.findByRole("button", { name: "Close canvas.excalidraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save and close" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith(project.id, "canvas.excalidraw", "{} edited", "1"));
    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
  });

  it("keeps a canvas open when it changes while Save and close is in flight", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({
      path: "", items: [{ name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" }],
    });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "canvas.excalidraw", name: "canvas.excalidraw", media_type: "application/json",
      content: "{}", encoding: "utf-8", revision: "1",
    });
    let finishFirstSave!: (result: { path: string; revision: string }) => void;
    const save = vi.spyOn(api, "saveResourceContent")
      .mockImplementationOnce(() => new Promise((resolve) => { finishFirstSave = resolve; }))
      .mockResolvedValueOnce({ path: "canvas.excalidraw", revision: "3" });
    const onNotice = vi.fn();

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={onNotice} />);
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    fireEvent.click(await screen.findByRole("button", { name: "Draw test shape" }));
    fireEvent.click(await screen.findByRole("button", { name: "Close canvas.excalidraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: "Draw test shape" }));
    await act(async () => finishFirstSave({ path: "canvas.excalidraw", revision: "2" }));

    expect(screen.getByRole("tab", { name: "canvas.excalidraw" })).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Unsaved changes" })).toBeInTheDocument();
    expect(onNotice).toHaveBeenCalledWith("The canvas changed while saving. Save it again before closing.");

    fireEvent.click(screen.getByRole("button", { name: "Save and close" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect(save).toHaveBeenLastCalledWith(project.id, "canvas.excalidraw", "{} edited edited", "2");
    await waitFor(() => expect(screen.queryByRole("tab", { name: "canvas.excalidraw" })).not.toBeInTheDocument());
  });

  it("creates a terminal and forwards a requested command when none is open", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const acknowledge = vi.spyOn(api, "acknowledgeTerminalCommand").mockResolvedValue({ ok: true });
    const { container } = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "terminal", action: "run", command: "Get-ChildItem", requestId: "terminal:run-first" }} />);

    expect(await screen.findByRole("tab", { name: "Terminal 1" })).toHaveAttribute("aria-selected", "true");
    expect(container.querySelector("[data-testid='terminal-session']")).toHaveAttribute("data-command", "Get-ChildItem");
    await act(async () => nativePreview.commandCompleted?.("terminal:run-first", "result", 0, false));
    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith("terminal:run-first", true, undefined, {
      output: "result",
      exitCode: 0,
      truncated: false,
    }));
  });

  it("rejects a command request for a terminal number that is not open", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const acknowledge = vi.spyOn(api, "acknowledgeTerminalCommand").mockResolvedValue({ ok: true });
    const onNotice = vi.fn();
    render(<PreviewRail
      project={project}
      open
      onClose={vi.fn()}
      onNotice={onNotice}
      previewOpenRequest={{ kind: "terminal", action: "run", terminalIndex: 7, command: "echo hello", requestId: "terminal:missing" }}
    />);

    await waitFor(() => expect(acknowledge).toHaveBeenCalledWith("terminal:missing", false, "Terminal 7 does not exist."));
    expect(onNotice).toHaveBeenCalledWith("Terminal 7 does not exist.");
  });

  it("keeps terminal numbers stable after closing, switches, and continues numbering after all close", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("Open terminal");
    clickTabAction("Open terminal");
    expect(await screen.findByRole("tab", { name: "Terminal 2" })).toHaveAttribute("aria-selected", "true");

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "terminal", action: "close", terminalIndex: 1, requestId: "terminal:close-1" }} />);
    await waitFor(() => expect(screen.queryByRole("tab", { name: "Terminal 1" })).not.toBeInTheDocument());
    expect(screen.getByRole("tab", { name: "Terminal 2" })).toHaveAttribute("aria-selected", "true");

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "terminal", action: "switch", terminalIndex: 2, requestId: "terminal:switch-2" }} />);
    expect(await screen.findByRole("tab", { name: "Terminal 2" })).toHaveAttribute("aria-selected", "true");

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "terminal", action: "close", terminalIndex: 2, requestId: "terminal:close-2" }} />);
    await waitFor(() => expect(screen.queryByRole("tab", { name: "Terminal 2" })).not.toBeInTheDocument());

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "terminal", action: "open", requestId: "terminal:open-3" }} />);
    expect(await screen.findByRole("tab", { name: "Terminal 3" })).toHaveAttribute("aria-selected", "true");
  });

  it("re-reads the explorer when a tool may have changed files, keeping folders open", async () => {
    const tree = vi.spyOn(api, "tree").mockImplementation(async (_projectId, path?: string) => (
      path
        ? { path, items: [{ name: "index.ts", path: `${path}/index.ts`, kind: "file" as const }] }
        : { path: "", items: [{ name: "src", path: "src", kind: "directory" as const }] }
    ));
    const { rerender } = render(<PreviewRail project={project} open workspaceRevision={0} onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "src" }));
    await screen.findByRole("button", { name: "index.ts" });
    const rootReads = () => tree.mock.calls.filter(([, path]) => !path).length;
    expect(rootReads()).toBe(1);

    rerender(<PreviewRail project={project} open workspaceRevision={1} onClose={vi.fn()} onNotice={vi.fn()} />);

    await waitFor(() => expect(rootReads()).toBe(2));
    // The open folder is re-read in place rather than collapsed by the refresh.
    expect(tree.mock.calls.filter(([, path]) => path === "src")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "index.ts" })).toBeInTheDocument();
  });

  it("refreshes and highlights a newly saved workspace file", async () => {
    const tree = vi.spyOn(api, "tree")
      .mockResolvedValueOnce({ path: "", items: [] })
      .mockResolvedValue({ path: "", items: [{ name: "photo.png", path: "photo.png", kind: "file" as const }] });
    const { rerender } = render(<PreviewRail project={project} open workspaceRevision={0} onClose={vi.fn()} onNotice={vi.fn()} />);
    await waitFor(() => expect(tree).toHaveBeenCalledTimes(1));

    rerender(<PreviewRail project={project} open workspaceRevision={0} resourceRevealRequest={{ projectId: project.id, path: "photo.png", requestId: "saved-photo" }} onClose={vi.fn()} onNotice={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "photo.png" })).toHaveClass("revealed");
    expect(tree).toHaveBeenCalledTimes(2);
  });

  it("never overwrites a buffer the reader is editing when files change underneath", async () => {
    const tree = vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    const content = vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });
    const { rerender } = render(<PreviewRail project={project} open workspaceRevision={0} onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });
    fireEvent.click(screen.getByRole("button", { name: "Edit source" }));
    fireEvent.change(await screen.findByRole("textbox"), { target: { value: "# Notes edited by hand" } });
    const readsBefore = content.mock.calls.length;

    rerender(<PreviewRail project={project} open workspaceRevision={1} onClose={vi.fn()} onNotice={vi.fn()} />);
    await waitFor(() => expect(tree.mock.calls.filter(([, path]) => !path)).toHaveLength(2));

    expect(screen.getByRole("textbox")).toHaveValue("# Notes edited by hand");
    expect(content.mock.calls).toHaveLength(readsBefore);
  });

  it("picks up a rewritten file in an untouched tab", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    const content = vi.spyOn(api, "resourceContent")
      .mockResolvedValueOnce({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" })
      .mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes rewritten by the model", revision: "2" });
    const { rerender } = render(<PreviewRail project={project} open workspaceRevision={0} onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("heading", { name: "Notes" });

    rerender(<PreviewRail project={project} open workspaceRevision={1} onClose={vi.fn()} onNotice={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "Notes rewritten by the model" })).toBeInTheDocument();
  });

  it("opens relative Markdown links in the file preview", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockImplementation(async (_projectId, path) => ({
      kind: "file",
      name: path.split("/").at(-1) || path,
      path,
    }));
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({
      path,
      name: path.split("/").at(-1) || path,
      media_type: "text/markdown",
      content: path === "docs/index.md" ? "[Open target](target.md)" : "# Target document",
      revision: "1",
    }));
    vi.spyOn(api, "localPreviewMetadata").mockRejectedValue(new Error("Local path not found"));

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "docs/index.md", requestId: "markdown-link" }} />);
    fireEvent.click(await screen.findByRole("link", { name: "Open target" }));

    expect(await screen.findByRole("heading", { name: "Target document" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "target.md" })).toHaveAttribute("aria-selected", "true");
  });

  it("opens one tab per file and routes its active actions to the resource API", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });
    const openExternally = vi.spyOn(api, "openResourceExternally").mockResolvedValue({ ok: true });
    const onClose = vi.fn();

    render(<PreviewRail project={project} open onClose={onClose} onNotice={vi.fn()} />);
    const file = await screen.findByRole("button", { name: "notes.md" });
    fireEvent.click(file);
    await screen.findByRole("tab", { name: "notes.md" });
    fireEvent.click(file);
    expect(screen.getAllByRole("tab", { name: "notes.md" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Open externally" }));
    await waitFor(() => expect(openExternally).toHaveBeenCalledWith(project.id, "notes.md"));

    fireEvent.click(screen.getByRole("button", { name: "Close notes.md" }));
    expect(screen.queryByRole("tab", { name: "notes.md" })).not.toBeInTheDocument();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("keeps the preview open while another tab remains", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "first.md", path: "first.md", kind: "file" }, { name: "second.md", path: "second.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "first.md", name: "first.md", media_type: "text/markdown", content: "# First", revision: "1" });
    const onClose = vi.fn();

    render(<PreviewRail project={project} open onClose={onClose} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "first.md" }));
    fireEvent.click(screen.getByRole("button", { name: "second.md" }));
    await screen.findByRole("tab", { name: "second.md" });

    fireEvent.click(screen.getByRole("button", { name: "Close second.md" }));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close first.md" }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("closes all open tabs from the persistent tab-bar control", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [
      { name: "first.md", path: "first.md", kind: "file" },
      { name: "second.md", path: "second.md", kind: "file" },
    ] });
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({ path, name: path, media_type: "text/markdown", content: `# ${path}`, revision: "1" }));
    const onClose = vi.fn();
    const onFileTabsCleared = vi.fn();

    render(<PreviewRail project={project} open onClose={onClose} onFileTabsCleared={onFileTabsCleared} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "first.md" }));
    fireEvent.click(await screen.findByRole("button", { name: "second.md" }));
    expect(await screen.findAllByRole("tab")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Close all tabs" }));

    expect(screen.queryAllByRole("tab")).toHaveLength(0);
    expect(onFileTabsCleared).toHaveBeenCalledWith(false);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("keeps tab actions at the left edge before the scrollable tabs", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    const actionsButton = screen.getByRole("button", { name: "Tab actions" });
    const tabList = screen.getByRole("tablist", { name: "Open resources" });
    expect(actionsButton.parentElement?.nextElementSibling).toBe(tabList);

    fireEvent.click(actionsButton);
    expect(screen.getByRole("menu")).toBeVisible();
    expect(screen.getByRole("menuitem", { name: "New canvas" })).toBeEnabled();
  });

  it("asks before closing all tabs when a file has unsaved changes", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [
      { name: "first.md", path: "first.md", kind: "file" },
      { name: "second.md", path: "second.md", kind: "file" },
    ] });
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({ path, name: path, media_type: "text/markdown", content: `# ${path}`, revision: "1" }));
    const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
    Object.defineProperty(window, "confirm", { configurable: true, value: confirm });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "first.md" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit source" }));
    fireEvent.change(await screen.findByRole("textbox"), { target: { value: "# edited" } });
    fireEvent.click(await screen.findByRole("button", { name: "second.md" }));
    expect(await screen.findAllByRole("tab")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    const closeAllButton = screen.getByRole("menuitem", { name: "Close all tabs" });
    fireEvent.click(closeAllButton);
    expect(screen.getAllByRole("tab")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Close all tabs" }));
    expect(screen.queryAllByRole("tab")).toHaveLength(0);
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it("checks the active canvas editor before closing all tabs", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [
      { name: "notes.md", path: "notes.md", kind: "file" },
      { name: "canvas.excalidraw", path: "canvas.excalidraw", kind: "file" },
    ] });
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({
      path,
      name: path,
      media_type: path.endsWith(".excalidraw") ? "application/json" : "text/markdown",
      content: path.endsWith(".excalidraw") ? "{}" : "notes",
      revision: "1",
    }));
    const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
    Object.defineProperty(window, "confirm", { configurable: true, value: confirm });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    fireEvent.click(await screen.findByRole("button", { name: "canvas.excalidraw" }));
    await screen.findByRole("tab", { name: "canvas.excalidraw" });
    fireEvent.click(await screen.findByRole("button", { name: "Make live-only canvas edit" }));

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    const closeAllButton = screen.getByRole("menuitem", { name: "Close all tabs" });
    fireEvent.click(closeAllButton);
    expect(screen.getAllByRole("tab")).toHaveLength(2);
    expect(confirm).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Close all tabs" }));
    expect(screen.queryAllByRole("tab")).toHaveLength(0);
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it("only exposes opening the project root from the files toolbar on desktop", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const openProjectDirectory = vi.spyOn(api, "openProjectDirectory").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    if (!IS_DESKTOP_MODE) {
      expect(await screen.findByRole("button", { name: "Refresh files" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Open project folder" })).not.toBeInTheDocument();
      expect(openProjectDirectory).not.toHaveBeenCalled();
      return;
    }

    fireEvent.click(await screen.findByRole("button", { name: "Open project folder" }));

    await waitFor(() => expect(openProjectDirectory).toHaveBeenCalledWith(project.id));
  });

  it("uses the whole preview body for the file explorer until a tab is opened", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    const body = document.querySelector<HTMLElement>(".resource-body")!;
    expect(body).toHaveClass("resource-body-explorer-only");
    expect(document.querySelector(".resource-canvas")).toHaveClass("resource-canvas-hidden");
    expect(document.querySelector(".resource-context-bar .resource-breadcrumb")).toBeNull();
    expect(document.querySelector(".resource-explorer header strong")).toHaveTextContent("Files");
    expect(document.querySelector(".resource-explorer header")).toContainElement(screen.getByRole("button", { name: "Hide file explorer" }));
    expect(document.querySelector(".resource-context-bar .resource-actions")).not.toContainElement(screen.getByRole("button", { name: "Hide file explorer" }));
    expect(screen.queryByRole("separator", { name: "Resize file explorer" })).not.toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });
    expect(document.querySelector(".resource-context-bar .resource-breadcrumb")).toBeInTheDocument();
    expect(body).not.toHaveClass("resource-body-explorer-only");
    expect(document.querySelector(".resource-canvas")).not.toHaveClass("resource-canvas-hidden");
    expect(screen.getByRole("separator", { name: "Resize file explorer" })).toBeInTheDocument();
    expect(document.querySelector(".resource-context-bar .resource-actions")).toContainElement(screen.getByRole("button", { name: "Hide file explorer" }));
    expect(document.querySelector(".resource-explorer header")).not.toContainElement(screen.getByRole("button", { name: "Hide file explorer" }));
  });

  it("shows the file list when reopening a collapsed preview with no tabs", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    const { rerender } = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await screen.findByRole("button", { name: "Refresh files" });
    fireEvent.click(screen.getByRole("button", { name: "Hide file explorer" }));
    expect(document.querySelector(".preview-rail")).toHaveClass("explorer-hidden");
    fireEvent.click(screen.getByRole("button", { name: "Show file explorer" }));
    expect(document.querySelector(".preview-rail")).not.toHaveClass("explorer-hidden");
    fireEvent.click(screen.getByRole("button", { name: "Hide file explorer" }));

    rerender(<PreviewRail project={project} open={false} onClose={vi.fn()} onNotice={vi.fn()} />);
    rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    await waitFor(() => expect(document.querySelector(".preview-rail")).not.toHaveClass("explorer-hidden"));
    expect(await screen.findByRole("button", { name: "notes.md" })).toBeInTheDocument();
  });

  it("preserves the file list visibility when reopening a preview that has a tab", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });
    const { rerender } = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });
    fireEvent.click(screen.getByRole("button", { name: "Hide file explorer" }));

    rerender(<PreviewRail project={project} open={false} onClose={vi.fn()} onNotice={vi.fn()} />);
    rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    await waitFor(() => expect(document.querySelector(".preview-rail")).toHaveClass("explorer-hidden"));
    expect(screen.getByRole("tab", { name: "notes.md" })).toBeInTheDocument();
  });

  it("resizes the file explorer only within the preview workspace bounds", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    await screen.findByRole("tab", { name: "notes.md" });
    await screen.findByRole("button", { name: "Refresh files" });
    const body = document.querySelector<HTMLDivElement>(".resource-body")!;
    vi.spyOn(body, "getBoundingClientRect").mockReturnValue({ left: 0, right: 600, top: 0, bottom: 400, width: 600, height: 400, x: 0, y: 0, toJSON: () => ({}) } as DOMRect);
    const explorer = document.querySelector<HTMLElement>(".resource-explorer")!;
    const resizer = screen.getByRole("separator", { name: "Resize file explorer" });

    expect(explorer.style.getPropertyValue("--resource-explorer-width")).toBe("190px");

    fireEvent.pointerDown(resizer, { button: 0, pointerId: 1 });
    fireEvent.pointerMove(resizer, { pointerId: 1, clientX: 100 });
    await waitFor(() => expect(explorer.style.getPropertyValue("--resource-explorer-width")).toBe("400px"));

    fireEvent.pointerMove(resizer, { pointerId: 1, clientX: 599 });
    await waitFor(() => expect(explorer.style.getPropertyValue("--resource-explorer-width")).toBe("190px"));
    fireEvent.pointerUp(resizer, { pointerId: 1 });

    fireEvent.keyDown(resizer, { key: "ArrowLeft", shiftKey: true });
    await waitFor(() => expect(explorer.style.getPropertyValue("--resource-explorer-width")).toBe("230px"));
    fireEvent.keyDown(resizer, { key: "ArrowRight", shiftKey: true });
    await waitFor(() => expect(explorer.style.getPropertyValue("--resource-explorer-width")).toBe("190px"));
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

  it("zooms image previews and returns them to fit mode", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "photo.png", path: "photo.png", kind: "file" }] });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "photo.png" }));
    await screen.findByRole("tab", { name: "photo.png" });
    const viewer = screen.getByAltText("photo.png").closest(".resource-image-viewer") as HTMLElement;
    const stage = viewer.querySelector<HTMLElement>(".resource-image-stage")!;

    expect(viewer).toHaveClass("fit");
    expect(screen.getByRole("button", { name: "Fit image to view" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(viewer).toHaveClass("zoomed");
    expect(stage.style.getPropertyValue("--image-zoom")).toBe("1.05");
    expect(screen.getByLabelText("Image zoom")).toHaveTextContent("105%");
    expect(screen.getByRole("button", { name: "Fit image to view" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Reset zoom" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Fit image to view" }));
    expect(viewer).toHaveClass("fit");

    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(viewer).toHaveClass("zoomed");
    expect(stage.style.getPropertyValue("--image-zoom")).toBe("0.95");
    expect(screen.getByLabelText("Image zoom")).toHaveTextContent("95%");

    fireEvent.wheel(viewer, { deltaY: -100 });
    expect(stage.style.getPropertyValue("--image-zoom")).toBe("1");
    expect(screen.getByLabelText("Image zoom")).toHaveTextContent("100%");
  });

  it("opens a message attachment as a preview-only image tab and collapses the file explorer", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} messageImagePreview={{ id: "attachment-1", name: "chat-image.png", url: "http://127.0.0.1:8865/attachments/attachment-1/blob", requestId: "request-1" }} />);

    expect(await screen.findByRole("tab", { name: "chat-image.png" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByAltText("chat-image.png")).toHaveAttribute("src", "http://127.0.0.1:8865/attachments/attachment-1/blob");
    expect(screen.getByText("Chat attachment")).toBeInTheDocument();
    expect(screen.queryByText("Demo")).not.toBeInTheDocument();
    expect(document.querySelector(".resource-explorer")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open externally" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reveal in file explorer" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show file explorer" }));
    expect(document.querySelector(".resource-explorer")).toBeInTheDocument();
  });

  it("opens generic project file and web requests with the existing preview renderers", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    vi.spyOn(api, "resourceMetadata").mockResolvedValue({ kind: "file", path: "notes.md", name: "notes.md" });
    const { rerender } = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "notes.md", requestId: "file-request" }} />);
    expect(await screen.findByRole("tab", { name: "notes.md" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: "Notes" })).toBeInTheDocument();
    expect(document.querySelector(".resource-explorer")).not.toBeInTheDocument();

    rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "web", url: "https://example.com/docs", requestId: "web-request" }} />);
    expect(await screen.findByRole("tab", { name: "example.com" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("textbox", { name: "Web address" })).toHaveValue("https://example.com/docs");
  });

  it("asks which loaded workspace file to open when a partial path matches multiple files", async () => {
    let anchorBounds = { left: 130, right: 210, top: 120, bottom: 150, width: 80, height: 30, x: 130, y: 120, toJSON: () => ({}) } as DOMRect;
    const anchor = document.createElement("button");
    document.body.append(anchor);
    vi.spyOn(anchor, "getBoundingClientRect").mockImplementation(() => anchorBounds);
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (path === "src") return { path, items: [{ kind: "file", name: "notes.md", path: "src/notes.md" }] };
      if (path === "docs") return { path, items: [{ kind: "file", name: "notes.md", path: "docs/notes.md" }] };
      return { path: "", items: [{ kind: "directory", name: "src", path: "src" }, { kind: "directory", name: "docs", path: "docs" }] };
    });
    const resourceMetadata = vi.spyOn(api, "resourceMetadata").mockImplementation(async (_projectId, path) => {
      if (path === "docs/notes.md") return { kind: "file", name: "notes.md", path };
      throw new Error("Project or path not found");
    });
    const resourceContent = vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "docs/notes.md", name: "notes.md", media_type: "text/markdown", content: "# Docs", revision: "1" });
    vi.spyOn(api, "localPreviewMetadata").mockRejectedValue(new Error("Local path not found"));
    const onFileOpened = vi.fn();

    const { rerender } = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} onFileOpened={onFileOpened} />);
    await screen.findByRole("button", { name: "src" });

    rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} onFileOpened={onFileOpened} previewOpenRequest={{ kind: "path", path: "notes.md", requestId: "partial-path", anchor }} />);

    expect(await screen.findByRole("dialog", { name: "Choose a workspace file" })).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Choose a workspace file" })).toHaveStyle({ left: "130px", top: "158px" });
    expect(screen.getByRole("dialog", { name: "Choose a workspace file" })).toHaveStyle({ width: "400px" });
    expect(onFileOpened).not.toHaveBeenCalled();
    anchorBounds = { ...anchorBounds, left: 240, right: 320, top: 210, bottom: 240, x: 240, y: 210 };
    fireEvent.scroll(window);
    await waitFor(() => expect(screen.getByRole("dialog", { name: "Choose a workspace file" })).toHaveStyle({ left: "240px", top: "248px" }));
    fireEvent.click(screen.getByRole("button", { name: "docs/notes.md" }));
    expect(onFileOpened).toHaveBeenCalledOnce();
    expect(await screen.findByRole("tab", { name: "notes.md" })).toHaveAttribute("aria-selected", "true");
    expect(resourceMetadata).toHaveBeenCalledWith(project.id, "notes.md");
    expect(await screen.findByRole("heading", { name: "Docs" })).toBeInTheDocument();
    expect(resourceContent).toHaveBeenCalledWith(project.id, "docs/notes.md");
    expect(api.tree).toHaveBeenCalledWith(project.id, "docs", 0);
    anchor.remove();
  });

  it("opens the only workspace file matching a filename directly", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => path
      ? { path, items: [{ kind: "file", name: "target.md", path: "elsewhere/src/target.md" }] }
      : { path: "", items: [{ kind: "directory", name: "elsewhere", path: "elsewhere" }] });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new ApiError("Resource not found", null, 404));
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "elsewhere/src/target.md", name: "target.md", media_type: "text/markdown", content: "# Target", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "target.md", requestId: "single-filename-match" }} />);

    expect(await screen.findByRole("tab", { name: "target.md" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: "Target" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Choose a workspace file" })).not.toBeInTheDocument();
  });

  it("opens the only match found when another directory listing fails", async () => {
    vi.spyOn(api, "tree").mockImplementation(async (_projectId, path = "") => {
      if (path === "unavailable") throw new Error("Directory listing failed");
      if (path === "available") return { path, items: [{ kind: "file", name: "notes.md", path: "available/notes.md" }] };
      return { path: "", items: [
        { kind: "directory", name: "unavailable", path: "unavailable" },
        { kind: "directory", name: "available", path: "available" },
      ] };
    });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new ApiError("Resource not found", null, 404));
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "available/notes.md", name: "notes.md", media_type: "text/markdown", content: "# Available", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "notes.md", requestId: "partial-directory-failure" }} />);

    expect(await screen.findByRole("tab", { name: "notes.md" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: "Available" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Choose a workspace file" })).not.toBeInTheDocument();
  });

  it("does not let a slower earlier path request replace the latest request", async () => {
    let resolveOldPath!: (resource: { kind: "file"; path: string; name: string }) => void;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockImplementation(async (_projectId, path) => {
      if (path === "old.md") return new Promise((resolve) => { resolveOldPath = resolve; });
      return { kind: "file", path, name: path };
    });
    vi.spyOn(api, "resourceContent").mockImplementation(async (_projectId, path) => ({ path, name: path, media_type: "text/markdown", content: `# ${path}`, revision: "1" }));

    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "old.md", requestId: "old-request" }} />);
    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "new.md", requestId: "new-request" }} />);
    expect(await screen.findByRole("tab", { name: "new.md" })).toHaveAttribute("aria-selected", "true");

    await act(async () => resolveOldPath({ kind: "file", path: "old.md", name: "old.md" }));
    expect(screen.queryByRole("tab", { name: "old.md" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "new.md" })).toHaveAttribute("aria-selected", "true");
  });

  it("shows a localized notice when a referenced workspace resource does not exist", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new ApiError("Resource not found", null, 404));
    const onNotice = vi.fn();

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={onNotice} previewOpenRequest={{ kind: "path", path: "missing.html", requestId: "missing-resource" }} />);

    await waitFor(() => expect(onNotice).toHaveBeenCalledWith('Could not find resource “missing.html”.'));
  });

  it("uses the independent local preview source without enabling project editing", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new Error("Project or path not found"));
    vi.spyOn(api, "localPreviewMetadata").mockResolvedValue({ kind: "file", path: "C:\\Users\\me\\notes.md", name: "notes.md" });
    vi.spyOn(api, "localPreviewContent").mockResolvedValue({ path: "C:\\Users\\me\\notes.md", name: "notes.md", media_type: "text/markdown", content: "# External notes", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "C:\\Users\\me\\notes.md", requestId: "local-file-request" }} />);

    expect(await screen.findByRole("tab", { name: "notes.md" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("heading", { name: "External notes" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit source" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy path" })).toBeInTheDocument();
  });

  it("previews GBK project text from chat and keeps editing available", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockResolvedValue({ kind: "file", path: "urls.txt", name: "urls.txt" });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "urls.txt",
      name: "urls.txt",
      media_type: "text/plain",
      content: "四信水利演示网站\nhttp://example.com",
      revision: "1",
      encoding: "gbk",
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "urls.txt", requestId: "gbk-file" }} />);

    expect(await screen.findByRole("tab", { name: "urls.txt" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText(/四信水利演示网站/)).toBeInTheDocument();
    expect(screen.getByText("This file is gbk-encoded. Saving keeps the original encoding.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit source" })).toBeEnabled();
  });

  it("accepts slash-prefixed project-relative paths from chat messages", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const resourceMetadata = vi.spyOn(api, "resourceMetadata").mockImplementation(async (_projectId, path) => {
      if (path === "html-slides/china-ess-integrator-landscape-2025-2026/index.html") {
        return { kind: "file", path, name: "index.html" };
      }
      throw new Error("Project or path not found");
    });
    vi.spyOn(api, "localPreviewMetadata").mockRejectedValue(new Error("Local path not found"));
    vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("about:blank");
    const resourceContent = vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "html-slides/china-ess-integrator-landscape-2025-2026/index.html",
      name: "index.html",
      media_type: "text/html",
      content: "<h1>China ESS</h1>",
      revision: "1",
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "/html-slides/china-ess-integrator-landscape-2025-2026/index.html", requestId: "slash-prefixed-project-path" }} />);

    expect(await screen.findByRole("tab", { name: "index.html" })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(resourceMetadata).toHaveBeenNthCalledWith(2, project.id, "html-slides/china-ess-integrator-landscape-2025-2026/index.html"));
    await waitFor(() => expect(resourceContent).toHaveBeenCalledWith(project.id, "html-slides/china-ess-integrator-landscape-2025-2026/index.html"));
  });

  it("prefers POSIX local paths before trying the project-relative fallback", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const resourceMetadata = vi.spyOn(api, "resourceMetadata").mockRejectedValue(new Error("Project or path not found"));
    vi.spyOn(api, "localPreviewMetadata").mockResolvedValue({ kind: "file", path: "/Users/me/notes.md", name: "notes.md" });
    vi.spyOn(api, "localPreviewContent").mockResolvedValue({ path: "/Users/me/notes.md", name: "notes.md", media_type: "text/markdown", content: "# POSIX note", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "/Users/me/notes.md", requestId: "posix-local-path" }} />);

    expect(await screen.findByRole("heading", { name: "POSIX note" })).toBeInTheDocument();
    expect(resourceMetadata).not.toHaveBeenCalledWith(project.id, "Users/me/notes.md");
  });

  it("opens a windows project folder from an absolute chat path", async () => {
    const dailyProject: Project = { ...project, canonical_path: "C:\\workspace\\work\\daily" };
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new Error("Project or path not found"));
    vi.spyOn(api, "localPreviewMetadata").mockRejectedValue(new Error("Local path not found"));
    const openProjectDirectory = vi.spyOn(api, "openProjectDirectory").mockResolvedValue({ ok: true });

    render(<PreviewRail project={dailyProject} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "C:\\workspace\\work\\daily", requestId: "project-root-dir" }} />);

    await waitFor(() => expect(openProjectDirectory).toHaveBeenCalledWith(dailyProject.id));
  });

  it("opens a basename html file through the project-root local fallback", async () => {
    const dailyProject: Project = { ...project, canonical_path: "C:\\workspace\\work\\daily" };
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new Error("Project or path not found"));
    vi.spyOn(api, "localPreviewMetadata").mockImplementation(async (path) => {
      if (path === "C:\\workspace\\work\\daily\\test.html") return { kind: "file", path, name: "test.html" };
      throw new Error("Local path not found");
    });
    vi.spyOn(api, "localPreviewContent").mockResolvedValue({
      path: "C:\\workspace\\work\\daily\\test.html",
      name: "test.html",
      media_type: "text/html",
      content: "<h1>Saved</h1>",
      revision: "1",
    });
    vi.spyOn(api, "localPreviewUrl").mockReturnValue("about:blank");

    render(<PreviewRail project={dailyProject} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "test.html", requestId: "html-basename" }} />);

    expect(await screen.findByRole("tab", { name: "test.html" })).toHaveAttribute("aria-selected", "true");
  });

  it("opens independent local directories with the system file manager", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "resourceMetadata").mockRejectedValue(new Error("Project or path not found"));
    vi.spyOn(api, "localPreviewMetadata").mockResolvedValue({ kind: "directory", path: "C:\\Users\\me\\documents", name: "documents" });
    const openLocalPathExternally = vi.spyOn(api, "openLocalPathExternally").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} previewOpenRequest={{ kind: "path", path: "C:\\Users\\me\\documents", requestId: "local-directory-request" }} />);

    await waitFor(() => expect(openLocalPathExternally).toHaveBeenCalledWith("C:\\Users\\me\\documents"));
    expect(screen.queryByRole("tab", { name: "documents" })).not.toBeInTheDocument();
  });

  it("shows a clear status when a chat attachment preview can no longer load", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} messageImagePreview={{ id: "missing-attachment", name: "missing.png", url: "http://127.0.0.1:8865/attachments/missing-attachment/blob", requestId: "missing-request" }} />);
    fireEvent.error(await screen.findByAltText("missing.png"));

    expect(screen.getByText("Attachment data is no longer available")).toBeInTheDocument();
    expect(screen.getByText("The original image file is no longer in local attachment storage.")).toBeInTheDocument();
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

  it.each(["web", "windows", "macOS"])("shows files already added when a later %s file collides", async (platform) => {
    const web = platform === "web";
    vi.spyOn(product, "IS_WEB_MODE", "get").mockReturnValue(web);
    vi.spyOn(product, "IS_DESKTOP_MODE", "get").mockReturnValue(!web);
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(platform === "windows" ? "Windows NT 10.0" : "Macintosh");
    nativePreview.enabled = !web;
    const notice = vi.fn();
    let copied = false;
    vi.spyOn(api, "tree").mockImplementation(async (_, path = "") => path === "docs"
      ? { path, items: copied ? [{ name: "first.txt", path: "docs/first.txt", kind: "file" }] : [] }
      : { path, items: [{ name: "docs", path: "docs", kind: "directory" }] });
    vi.spyOn(api, "uploadProjectResource").mockImplementationOnce(async () => {
      copied = true;
      return { path: "docs/first.txt", revision: "1" };
    }).mockRejectedValueOnce(new ApiError("Duplicate name", null, 409));
    nativePreview.invoke.mockImplementation(async (command) => {
      if (command === "read_clipboard_file_paths") return ["C:/first.txt", "C:/duplicate.txt"];
      if (command === "copy_clipboard_files_to_directory") {
        copied = true;
        throw "destination_exists";
      }
    });
    const { container } = render(<PreviewRail project={project} open onNotice={notice} />);
    const folder = await screen.findByRole("button", { name: "docs" });
    fireEvent.click(folder);
    await waitFor(() => expect(api.tree).toHaveBeenCalledWith(project.id, "docs"));
    fireEvent.contextMenu(folder, { clientX: 20, clientY: 20 });
    const action = await screen.findByRole("menuitem", { name: web ? "Upload files here" : "Paste files" });
    await waitFor(() => expect(action).toBeEnabled());
    fireEvent.click(action);
    if (web) {
      expect(screen.queryByRole("menuitem", { name: "Paste files" })).toBeNull();
      fireEvent.keyDown(folder, { key: "v", metaKey: true });
      fireEvent.paste(folder);
      expect(nativePreview.invoke).not.toHaveBeenCalledWith("read_clipboard_file_paths");
      const files = [new File(["a"], "first.txt"), new File(["b"], "duplicate.txt")];
      fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files } });
    }
    expect(await screen.findByRole("button", { name: "first.txt" })).toHaveAttribute("title", "docs/first.txt");
    expect(notice).toHaveBeenCalledWith(expect.stringContaining("already exists"));
  });

  it.each([
    ["Macintosh", "/Users/test/项目 A", true],
    ["Windows NT 10.0", "C:/项目 A", false],
  ] as const)("scopes file paste shortcuts to the focused tree destination on %s", async (ua, root, mac) => {
    vi.spyOn(product, "IS_DESKTOP_MODE", "get").mockReturnValue(true);
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(ua);
    nativePreview.enabled = true;
    const paths = [root + "/源文件/图片 1.png"];
    nativePreview.invoke.mockImplementation(async (command) => command === "read_clipboard_file_paths" ? paths : undefined);
    vi.spyOn(api, "tree").mockImplementation(async (_, path = "") => ({ path, items: path ? [] : [
      { name: "资料", path: "资料", kind: "directory" },
      { name: "notes.md", path: "notes.md", kind: "file" },
    ] }));
    const shortcut = { key: "v", metaKey: mac, ctrlKey: !mac };
    render(<PreviewRail project={{ ...project, canonical_path: root }} open onNotice={vi.fn()} />);
    const folder = await screen.findByRole("button", { name: "资料" });
    const file = screen.getByRole("button", { name: "notes.md" });
    const tree = folder.closest("nav")!;
    fireEvent.keyDown(file, shortcut);
    fireEvent.contextMenu(file);
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    const input = screen.getByRole("textbox", { name: "Name" });
    expect(fireEvent.keyDown(input, shortcut)).toBe(true);
    fireEvent.paste(input);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByText("资料"));
    expect(folder).toHaveFocus();
    fireEvent.keyDown(folder, { key: "v", metaKey: !mac, ctrlKey: mac });
    fireEvent.keyDown(folder, { ...shortcut, shiftKey: true });
    expect(nativePreview.invoke).not.toHaveBeenCalledWith("read_clipboard_file_paths");
    expect(fireEvent.keyDown(folder, shortcut)).toBe(false);
    fireEvent.keyDown(folder, { ...shortcut, repeat: true });
    fireEvent.paste(folder);
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("copy_clipboard_files_to_directory", { paths, directory: root + "/资料" }));
    fireEvent.click(tree);
    expect(tree).toHaveFocus();
    fireEvent.keyDown(tree, shortcut);
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("copy_clipboard_files_to_directory", { paths, directory: root + "/" }));
    expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "copy_clipboard_files_to_directory")).toHaveLength(2);
  });

  it("checks Finder files when the root menu opens and re-reads the clipboard on paste", async () => {
    vi.spyOn(product, "IS_DESKTOP_MODE", "get").mockReturnValue(true);
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)");
    nativePreview.enabled = true;
    let paths: string[] = [];
    nativePreview.invoke.mockImplementation(async (command) => command === "read_clipboard_file_paths" ? paths : undefined);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const notice = vi.fn();
    const { container } = render(<PreviewRail project={{ ...project, canonical_path: "/Users/test/My Project/" }} open onNotice={notice} />);
    const tree = container.querySelector(".resource-explorer nav")!;
    fireEvent.contextMenu(tree);
    const paste = screen.getByRole("menuitem", { name: "Paste files" });
    expect(paste).toBeDisabled();
    paths = ["/tmp/previous.txt"];
    fireEvent.focus(window);
    await waitFor(() => expect(paste).toBeEnabled());
    paths = ["/tmp/中文 文件.png", "/tmp/100% #2.txt"];
    fireEvent.click(paste);
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("copy_clipboard_files_to_directory", { paths, directory: "/Users/test/My Project/" }));
    paths = [];
    fireEvent.paste(tree);
    await waitFor(() => expect(notice).toHaveBeenCalledWith(expect.stringContaining("Finder")));
    expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "copy_clipboard_files_to_directory")).toHaveLength(1);
  });

  it("copies the absolute or relative resource path and inserts the same path into chat", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "docs/notes.md", kind: "file" }] });
    const onInsertPath = vi.fn();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} onInsertPath={onInsertPath} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: "notes.md" }), { clientX: 20, clientY: 20 });
    fireEvent.click(screen.getByRole("menuitem", { name: "Copy path" }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith("C:/workspace/demo/docs/notes.md"));
    expect(onInsertPath).toHaveBeenLastCalledWith("C:/workspace/demo/docs/notes.md");

    fireEvent.contextMenu(screen.getByRole("button", { name: "notes.md" }), { clientX: 20, clientY: 20 });
    fireEvent.click(screen.getByRole("menuitem", { name: "Copy relative path" }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith("docs/notes.md"));
    expect(onInsertPath).toHaveBeenLastCalledWith("docs/notes.md");
  });

  it("renames resources in an application dialog instead of a native prompt", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    const renameResource = vi.spyOn(api, "renameResource").mockResolvedValue({ name: "renamed.md", path: "renamed.md", kind: "file" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: "notes.md" }), { clientX: 20, clientY: 20 });
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));

    const dialog = screen.getByRole("dialog", { name: "Rename notes.md" });
    const input = screen.getByRole("textbox", { name: "Name" });
    expect(input).toHaveValue("notes.md");
    expect(input).toHaveFocus();
    expect((input as HTMLInputElement).selectionStart).toBe(0);
    expect((input as HTMLInputElement).selectionEnd).toBe("notes.md".length);

    fireEvent.change(input, { target: { value: "renamed.md" } });
    fireEvent.submit(dialog);

    await waitFor(() => expect(renameResource).toHaveBeenCalledWith(project.id, "notes.md", "renamed.md"));
    expect(screen.queryByRole("dialog", { name: "Rename notes.md" })).not.toBeInTheDocument();
  });

  it("keeps the fallback local HTML preview mounted while editing its source", async () => {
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
    expect(document.querySelector<HTMLIFrameElement>('iframe[title="site/index.html"]')).toBe(frame);
    expect(screen.queryByRole("button", { name: "Reload preview" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View rendered content" }));
    expect(document.querySelector<HTMLIFrameElement>('iframe[title="site/index.html"]')).toBe(frame);
  });

  it("opens web URLs through the desktop external-open endpoint", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("Open web page");
    const address = await screen.findByRole("textbox", { name: "Web address" });
    await waitFor(() => expect(address).toHaveValue("about:blank"));
    expect(address.closest(".resource-context-bar")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Refresh page" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Go to address" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Open externally" }));

    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("about:blank"));
  });

  it("keeps native web navigation in the originating tab without a second navigation", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.com/start" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await selectNativeTabAction("open-web");
    const address = await screen.findByRole("textbox", { name: "Web address" });
    const createCall = await waitFor(() => {
      const call = nativePreview.invoke.mock.calls.find(([command]) => command === "preview_webview_create");
      expect(call).toBeDefined();
      return call!;
    });
    const label = (createCall[1] as { label: string }).label;
    await waitFor(() => expect(nativePreview.listeners.get("preview-webview-navigation")?.size).toBe(1));
    for (const handler of nativePreview.listeners.get("preview-webview-navigation") || []) {
      handler({ payload: { label, url: "https://example.com/next" } });
    }
    await waitFor(() => expect(address).toHaveValue("https://example.com/next"));
    expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "preview_webview_navigate")).toHaveLength(0);
    expect(document.querySelector('iframe[title="example.com"]')).not.toBeInTheDocument();
  });

  it("opens native page link requests in a new web tab", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.com/start" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await selectNativeTabAction("open-web");
    const address = await screen.findByRole("textbox", { name: "Web address" });
    const createCall = await waitFor(() => {
      const call = nativePreview.invoke.mock.calls.find(([command]) => command === "preview_webview_create");
      expect(call).toBeDefined();
      return call!;
    });
    const label = (createCall[1] as { label: string }).label;
    await waitFor(() => expect(nativePreview.listeners.get("preview-webview-open-request")?.size).toBe(1));

    for (const handler of nativePreview.listeners.get("preview-webview-open-request") || []) {
      handler({ payload: { label, url: "https://example.com/next" } });
    }

    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_create", expect.objectContaining({ url: "https://example.com/next" })));
    expect(screen.getAllByRole("tab", { name: "example.com" })).toHaveLength(2);
    expect(address).toHaveValue("https://example.com/next");

    fireEvent.click(screen.getAllByRole("tab", { name: "example.com" })[0]);
    expect(address).toHaveValue("https://example.com/start");
  });

  it("opens one tab when the native bridge reports the same link request twice", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.com/start" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await selectNativeTabAction("open-web");
    const createCall = await waitFor(() => {
      const call = nativePreview.invoke.mock.calls.find(([command]) => command === "preview_webview_create");
      expect(call).toBeDefined();
      return call!;
    });
    const label = (createCall[1] as { label: string }).label;
    await waitFor(() => expect(nativePreview.listeners.get("preview-webview-open-request")?.size).toBe(1));

    act(() => {
      for (const handler of nativePreview.listeners.get("preview-webview-open-request") || []) {
        handler({ payload: { label, url: "https://example.com/next" } });
        handler({ payload: { label, url: "https://example.com/next" } });
      }
    });

    await waitFor(() => expect(screen.getAllByRole("tab", { name: "example.com" })).toHaveLength(2));
    await waitFor(() => expect(nativePreview.invoke.mock.calls.filter(([command, args]) => command === "preview_webview_create" && (args as { url?: string }).url === "https://example.com/next")).toHaveLength(1));
  });

  it("opens Markdown web links in a new web tab instead of navigating the application", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({
      path: "notes.md",
      name: "notes.md",
      media_type: "text/markdown",
      content: "[Open documentation](https://example.com/docs)",
      revision: "1",
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
    fireEvent.click(await screen.findByRole("link", { name: "Open documentation" }));

    const webTab = await screen.findByRole("tab", { name: "example.com" });
    expect(webTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "notes.md" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Web address" })).toHaveValue("https://example.com/docs");
  });

  it("creates a native webview after an empty address is filled", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await selectNativeTabAction("open-web");
    const address = await screen.findByRole("textbox", { name: "Web address" });
    fireEvent.change(address, { target: { value: "https://example.com/filled" } });
    fireEvent.submit(address.closest("form")!);

    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_create", expect.objectContaining({ url: "https://example.com/filled" })));
  });

  it("keeps native webviews resident while the preview yields to overlays", async () => {
    nativePreview.enabled = true;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return this.getAttribute("aria-label") === "Tab actions"
        ? { x: 12, y: 8, left: 12, bottom: 36, width: 28, height: 28 } as DOMRect
        : { x: 480, y: 160, left: 480, top: 160, right: 800, bottom: 580, width: 320, height: 420 } as DOMRect;
    });
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.com/start" });

    const view = render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await selectNativeTabAction("open-web");
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_create", expect.any(Object)));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: true })));
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.objectContaining({ hasTabs: true })));
    expect(nativePreview.invoke).not.toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: false }));
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_close", { sessionId: expect.any(String) }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: true })));
    const closeCountBeforeHiding = nativePreview.invoke.mock.calls.filter(([command]) => command === "preview_webview_close").length;

    view.rerender(<PreviewRail project={project} open={false} onClose={vi.fn()} onNotice={vi.fn()} />);
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: false })));
    expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "preview_webview_close")).toHaveLength(closeCountBeforeHiding);

    view.rerender(<PreviewRail project={project} open occluded onClose={vi.fn()} onNotice={vi.fn()} />);
    expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "preview_webview_create")).toHaveLength(1);

    view.rerender(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: true })));
    expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "preview_webview_create")).toHaveLength(1);
  });

  it("keeps browser-backed web and HTML tabs visible while tab actions are open", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "index.html", path: "index.html", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "index.html", name: "index.html", media_type: "text/html", content: "<h1>Preview</h1>", revision: "1" });
    vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("about:blank#html-preview");
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "index.html" }));
    await waitFor(() => expect(document.querySelector('iframe[title="index.html"]')).toBeInTheDocument());
    const htmlFrame = document.querySelector<HTMLIFrameElement>('iframe[title="index.html"]')!;
    expect(htmlFrame.closest(".resource-web")).not.toHaveClass("resource-content-hidden");
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    expect(screen.getByRole("menu", { name: "Tab actions" })).toBeInTheDocument();
    expect(htmlFrame.closest(".resource-web")).not.toHaveClass("resource-content-hidden");

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    clickTabAction("Open web page");
    await waitFor(() => expect(document.querySelector('iframe[title="Web"]')).toBeInTheDocument());
    const webFrame = document.querySelector<HTMLIFrameElement>('iframe[title="Web"]')!;
    expect(webFrame.closest(".resource-web")).not.toHaveClass("resource-content-hidden");
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    expect(webFrame.closest(".resource-web")).not.toHaveClass("resource-content-hidden");
  });

  it("keeps the native HTML preview visible while a resource context menu is open", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "index.html", path: "index.html", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "index.html", name: "index.html", media_type: "text/html", content: "<h1>Preview</h1>", revision: "1" });
    vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("https://preview.example/index.html");
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return this.classList.contains("resource-web")
        ? { x: 480, y: 160, width: 320, height: 420 } as DOMRect
        : { x: 0, y: 0, width: 320, height: 420 } as DOMRect;
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "index.html" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: true })));
    nativePreview.invoke.mockClear();

    fireEvent.contextMenu(document.querySelector<HTMLButtonElement>('.resource-tree-row[title="index.html"]')!);

    expect(await screen.findByRole("menu", { name: "Actions for index.html" })).toBeInTheDocument();
    expect(nativePreview.invoke).not.toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: false }));
  });

  it("keeps the native HTML preview visible behind the native tab actions popup", async () => {
    nativePreview.enabled = true;
    let resolveVisibleLayout: (() => void) | undefined;
    nativePreview.invoke.mockImplementation((command, args) => {
      if (command === "preview_webview_layout" && (args as { visible?: boolean }).visible) {
        return new Promise<void>((resolve) => { resolveVisibleLayout = resolve; });
      }
      return Promise.resolve(undefined);
    });
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "index.html", path: "index.html", kind: "file" }] });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "index.html", name: "index.html", media_type: "text/html", content: "<h1>Preview</h1>", revision: "1" });
    vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("https://preview.example/index.html");
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.classList.contains("resource-web")) return { x: 480, y: 160, left: 480, top: 160, right: 800, bottom: 580, width: 320, height: 420 } as DOMRect;
      if (this.getAttribute("aria-label") === "Tab actions") return { x: 20, y: 8, left: 20, top: 8, right: 48, bottom: 36, width: 28, height: 28 } as DOMRect;
      return { x: 0, y: 0, left: 0, top: 0, right: 320, bottom: 420, width: 320, height: 420 } as DOMRect;
    });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "index.html" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: true })));
    const host = document.querySelector(".resource-native-web")!;
    expect(host).not.toHaveClass("resource-content-hidden");

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));

    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.objectContaining({
      x: 20,
      y: 40,
      width: 190,
      height: 200,
      hasProject: true,
      hasTabs: true,
    })));
    expect(host).not.toHaveClass("resource-content-hidden");
    expect(screen.queryByRole("menu", { name: "Tab actions" })).not.toBeInTheDocument();
    expect(nativePreview.invoke).not.toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: false }));
    resolveVisibleLayout?.();
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_webview_layout", expect.objectContaining({ visible: true })));
  });

  it("routes native tab action selections back to the preview rail", async () => {
    nativePreview.enabled = true;
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.any(Object)));
    await waitFor(() => expect(nativePreview.listeners.has("preview-tab-actions-selected")).toBe(true));

    const firstSessionId = latestNativeTabActionsSessionId();
    act(() => emitNativePreviewEvent("preview-tab-actions-selected", { sessionId: firstSessionId, action: "open-terminal" }));

    expect(await screen.findByRole("tab", { name: "Terminal 1" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("menu", { name: "Tab actions" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke.mock.calls.filter(([command]) => command === "preview_tab_actions_popup_open")).toHaveLength(2));
    const secondSessionId = latestNativeTabActionsSessionId();
    act(() => emitNativePreviewEvent("preview-tab-actions-closed", { sessionId: secondSessionId }));
    expect(screen.getByRole("button", { name: "Tab actions" })).toHaveAttribute("aria-expanded", "false");
    act(() => emitNativePreviewEvent("preview-tab-actions-closed", { sessionId: firstSessionId }));
    expect(screen.getByRole("button", { name: "Tab actions" })).toHaveAttribute("aria-expanded", "false");
  });

  it("dismisses the native tab actions popup with clicks outside and allows reopening", async () => {
    nativePreview.enabled = true;
    render(<><PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} /><div data-testid="outside-preview" /></>);

    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.any(Object)));
    await waitFor(() => expect(nativePreview.listeners.has("preview-tab-actions-closed")).toBe(true));
    const firstSessionId = latestNativeTabActionsSessionId();
    act(() => emitNativePreviewEvent("preview-tab-actions-closed", { sessionId: firstSessionId }));
    expect(screen.getByRole("button", { name: "Tab actions" })).toHaveAttribute("aria-expanded", "false");

    nativePreview.invoke.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.any(Object)));
    const secondSessionId = latestNativeTabActionsSessionId();
    fireEvent.pointerDown(screen.getByTestId("outside-preview"));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_close", { sessionId: secondSessionId }));
    expect(screen.getByRole("button", { name: "Tab actions" })).toHaveAttribute("aria-expanded", "false");

    nativePreview.invoke.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
    await waitFor(() => expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_open", expect.any(Object)));
    act(() => emitNativePreviewEvent("preview-tab-actions-closed", { sessionId: secondSessionId }));
    expect(screen.getByRole("button", { name: "Tab actions" })).toHaveAttribute("aria-expanded", "true");
  });

  it("lets the native tab actions popup be dismissed with its Cancel button", () => {
    render(<PreviewTabActionsPopup />);
    nativePreview.invoke.mockClear();

    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.blur(window);
    expect(nativePreview.invoke).not.toHaveBeenCalledWith("preview_tab_actions_popup_close", expect.any(Object));

    fireEvent.click(screen.getByRole("menuitem", { name: "Cancel" }));

    expect(nativePreview.invoke).toHaveBeenCalledWith("preview_tab_actions_popup_close", { sessionId: "" });
  });

  it("zooms the active web tab without affecting its address or other tabs", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("Open web page");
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
    clickTabAction("Open web page");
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

    clickTabAction("Open web page");
    await waitFor(() => expect(document.querySelector(".resource-explorer")).not.toBeInTheDocument());

    fireEvent.click(fileTab);
    await waitFor(() => expect(document.querySelector(".resource-explorer")).toBeInTheDocument());
  });

  it("keeps a web frame mounted while another resource tab is active", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ name: "notes.md", path: "notes.md", kind: "file" }] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "# Notes", revision: "1" });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
    clickTabAction("Open web page");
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
    clickTabAction("Open web page");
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
    clickTabAction("Open web page");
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
    clickTabAction("Open web page");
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
