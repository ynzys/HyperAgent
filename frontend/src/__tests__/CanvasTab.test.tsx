import { act, render, screen } from "@testing-library/react";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const excalidraw = vi.hoisted(() => ({
  onChange: null as null | ((elements: never[], appState: never, files: never) => void),
  api: null as null | ((api: never) => void),
  exportToSvg: vi.fn(),
  serializeAsJSON: vi.fn(),
}));

vi.mock("@excalidraw/excalidraw", () => ({
  Excalidraw: (props: { onChange: typeof excalidraw.onChange; excalidrawAPI: typeof excalidraw.api; theme: string; viewModeEnabled?: boolean }) => {
    excalidraw.onChange = props.onChange;
    excalidraw.api = props.excalidrawAPI;
    props.excalidrawAPI?.({
      getSceneElements: () => [],
      getAppState: () => ({}),
      getFiles: () => ({}),
    } as never);
    return <div data-testid="excalidraw-scene" data-theme={props.theme} data-read-only={props.viewModeEnabled} />;
  },
  exportToSvg: excalidraw.exportToSvg,
  serializeAsJSON: excalidraw.serializeAsJSON,
}));

import { CanvasTab, type CanvasTabHandle } from "../preview/CanvasTab";

describe("CanvasTab", () => {
  beforeEach(() => {
    excalidraw.exportToSvg.mockReset();
    excalidraw.serializeAsJSON.mockReset();
  });

  it("saves drawing changes and exports SVG markup", async () => {
    const onChange = vi.fn();
    const editor = createRef<CanvasTabHandle>();
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.innerHTML = "<circle cx=\"5\" cy=\"5\" r=\"4\" />";
    excalidraw.exportToSvg.mockResolvedValue(svg);
    excalidraw.serializeAsJSON.mockReturnValue("updated scene");

    render(<CanvasTab ref={editor} content='{"elements":[]}' onChange={onChange} />);
    act(() => excalidraw.onChange?.([], {} as never, {} as never));
    expect(onChange).toHaveBeenCalledWith("updated scene");

    expect(screen.queryByRole("button", { name: "Export SVG" })).not.toBeInTheDocument();
    await expect(editor.current?.exportSvg()).resolves.toBe(svg.outerHTML);
  });

  it("keeps local drawings read-only", async () => {
    const editor = createRef<CanvasTabHandle>();
    render(<CanvasTab ref={editor} content='{"elements":[]}' readOnly onChange={vi.fn()} />);
    expect(screen.getByTestId("excalidraw-scene")).toHaveAttribute("data-read-only", "true");
    await expect(editor.current?.exportSvg()).resolves.toBeNull();
  });
});
