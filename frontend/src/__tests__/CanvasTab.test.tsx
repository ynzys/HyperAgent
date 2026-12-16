import { act, render, screen } from "@testing-library/react";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const excalidraw = vi.hoisted(() => ({
  onChange: null as null | ((elements: never[], appState: never, files: never) => void),
  api: null as null | ((api: never) => void),
  exportToSvg: vi.fn(),
  serializeAsJSON: vi.fn(),
  updateScene: vi.fn(),
  scrollToContent: vi.fn(),
  getSceneElements: vi.fn(() => [] as Array<{ id: string }>),
  getAppState: vi.fn(() => ({
    zoom: { value: 1 }, scrollX: 0, scrollY: 0, selectedElementIds: {} as Record<string, true>,
  })),
}));

vi.mock("@excalidraw/excalidraw", () => ({
  Excalidraw: (props: { onChange: typeof excalidraw.onChange; excalidrawAPI: typeof excalidraw.api; theme: string; viewModeEnabled?: boolean }) => {
    excalidraw.onChange = props.onChange;
    excalidraw.api = props.excalidrawAPI;
    props.excalidrawAPI?.({
      getSceneElements: excalidraw.getSceneElements,
      getAppState: excalidraw.getAppState,
      getFiles: () => ({}),
      getSceneElementsIncludingDeleted: excalidraw.getSceneElements,
      updateScene: excalidraw.updateScene,
      scrollToContent: excalidraw.scrollToContent,
    } as never);
    return <div data-testid="excalidraw-scene" data-theme={props.theme} data-read-only={props.viewModeEnabled} />;
  },
  exportToSvg: excalidraw.exportToSvg,
  serializeAsJSON: excalidraw.serializeAsJSON,
  CaptureUpdateAction: { NEVER: "never" },
}));

import { CanvasTab, type CanvasTabHandle } from "../preview/CanvasTab";

describe("CanvasTab", () => {
  beforeEach(() => {
    excalidraw.exportToSvg.mockReset();
    excalidraw.serializeAsJSON.mockReset();
    excalidraw.updateScene.mockReset();
    excalidraw.scrollToContent.mockReset();
    excalidraw.getSceneElements.mockReset().mockReturnValue([]);
    excalidraw.getAppState.mockReset().mockReturnValue({
      zoom: { value: 1 }, scrollX: 0, scrollY: 0, selectedElementIds: {},
    });
  });

  it("uses the initial loaded scene as its save baseline and exports SVG markup", async () => {
    const onChange = vi.fn();
    const editor = createRef<CanvasTabHandle>();
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.innerHTML = "<circle cx=\"5\" cy=\"5\" r=\"4\" />";
    excalidraw.exportToSvg.mockResolvedValue(svg);
    excalidraw.serializeAsJSON.mockReturnValueOnce("loaded baseline").mockReturnValue("updated scene");

    render(<CanvasTab ref={editor} content='{"elements":[]}' onChange={onChange} />);
    act(() => excalidraw.onChange?.([], { isLoading: true } as never, {} as never));
    expect(excalidraw.serializeAsJSON).not.toHaveBeenCalled();
    act(() => excalidraw.onChange?.([], { isLoading: false } as never, {} as never));
    expect(onChange).toHaveBeenCalledWith('{"elements":[]}', false);
    act(() => excalidraw.onChange?.([], { isLoading: false } as never, {} as never));
    expect(onChange).toHaveBeenLastCalledWith("updated scene", true);

    expect(screen.queryByRole("button", { name: "Export SVG" })).not.toBeInTheDocument();
    await expect(editor.current?.exportSvg()).resolves.toBe(svg.outerHTML);
  });

  it("keeps local drawings read-only", async () => {
    const editor = createRef<CanvasTabHandle>();
    render(<CanvasTab ref={editor} content='{"elements":[]}' readOnly onChange={vi.fn()} />);
    expect(screen.getByTestId("excalidraw-scene")).toHaveAttribute("data-read-only", "true");
    await expect(editor.current?.exportSvg()).resolves.toBeNull();
  });

  it("shows invalid canvas files without mounting a blank editable scene", () => {
    const editor = createRef<CanvasTabHandle>();
    render(<CanvasTab ref={editor} content="not an Excalidraw document" onChange={vi.fn()} />);

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByTestId("excalidraw-scene")).not.toBeInTheDocument();
    expect(editor.current?.isReady()).toBe(true);
    expect(() => editor.current?.serialize()).toThrow();
  });

  it("tracks edits against the loaded scene instead of comparing serialized and disk text", () => {
    const editor = createRef<CanvasTabHandle>();
    const onChange = vi.fn();
    let currentSerialized = "normalized loaded scene";
    excalidraw.serializeAsJSON.mockImplementation(() => currentSerialized);
    render(<CanvasTab ref={editor} content='{"elements":[]}' onChange={onChange} />);

    act(() => excalidraw.onChange?.([], { isLoading: false } as never, {} as never));
    expect(editor.current?.hasUnsavedChanges()).toBe(false);

    currentSerialized = "edited scene";
    act(() => excalidraw.onChange?.([], { isLoading: false } as never, {} as never));
    expect(onChange).toHaveBeenLastCalledWith("edited scene", true);
    expect(editor.current?.hasUnsavedChanges()).toBe(true);

    currentSerialized = "normalized loaded scene";
    act(() => excalidraw.onChange?.([], { isLoading: false } as never, {} as never));
    expect(onChange).toHaveBeenLastCalledWith("normalized loaded scene", false);
    expect(editor.current?.hasUnsavedChanges()).toBe(false);

    editor.current?.markSaved("edited scene");
    currentSerialized = "edited scene";
    expect(editor.current?.hasUnsavedChanges()).toBe(false);
  });

  it("controls the viewport and selection without editing canvas elements", () => {
    const editor = createRef<CanvasTabHandle>();
    const onChange = vi.fn();
    excalidraw.getAppState.mockReturnValue({
      zoom: { value: 2 }, scrollX: 10, scrollY: -4, selectedElementIds: { "element-1": true },
    });
    excalidraw.getSceneElements.mockReturnValue([{ id: "element-1" }, { id: "element-2" }]);
    render(<CanvasTab ref={editor} content='{"elements":[]}' onChange={onChange} />);

    act(() => {
      editor.current?.controlView({ action: "zoom_in", steps: 2 });
      editor.current?.controlView({ action: "pan", delta_x: 100, delta_y: -60 });
      expect(editor.current?.selectElements(["element-1", "element-2"])).toEqual(["element-1", "element-2"]);
      editor.current?.controlView({ action: "zoom_to_selection" });
      editor.current?.controlView({ action: "center_canvas" });
      editor.current?.controlView({ action: "center_selection" });
      editor.current?.clearSelection();
    });

    expect(excalidraw.updateScene).toHaveBeenNthCalledWith(1, {
      appState: { zoom: { value: 2 * 1.2 ** 2 } }, captureUpdate: "never",
    });
    expect(excalidraw.updateScene).toHaveBeenNthCalledWith(2, {
      appState: { scrollX: 60, scrollY: -34 }, captureUpdate: "never",
    });
    expect(excalidraw.updateScene).toHaveBeenNthCalledWith(3, {
      appState: { selectedElementIds: { "element-1": true, "element-2": true } }, captureUpdate: "never",
    });
    expect(excalidraw.scrollToContent).toHaveBeenCalledWith(
      [{ id: "element-1" }], { fitToContent: true, animate: true },
    );
    expect(excalidraw.scrollToContent).toHaveBeenNthCalledWith(2, undefined, { animate: true });
    expect(excalidraw.scrollToContent).toHaveBeenNthCalledWith(3, [{ id: "element-1" }], { animate: true });
    expect(excalidraw.updateScene).toHaveBeenNthCalledWith(4, {
      appState: { selectedElementIds: {} }, captureUpdate: "never",
    });
    expect(onChange).not.toHaveBeenCalled();
  });
});
