import { describe, expect, it, vi } from "vitest";
import type { ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";

vi.mock("@excalidraw/excalidraw", () => ({
  CaptureUpdateAction: { IMMEDIATELY: "immediately" },
  convertToExcalidrawElements: (elements: unknown[]) => elements,
}));

import { applyCanvasAction } from "../preview/canvas-actions";

describe("applyCanvasAction", () => {
  it("applies supported stroke settings to regular Excalidraw shapes too", () => {
    const updateScene = vi.fn();
    const api = {
      getSceneElementsIncludingDeleted: () => [],
      updateScene,
    } as unknown as ExcalidrawImperativeAPI;

    applyCanvasAction(api, {
      action: "add",
      elements: [{
        type: "ellipse",
        x: 40,
        y: 60,
        stroke_style: "dotted",
        stroke_width_preset: "extra_bold",
        roughness_preset: "architect",
        opacity: 65,
      }],
    });

    expect(updateScene).toHaveBeenCalledWith(expect.objectContaining({
      elements: [expect.objectContaining({
        type: "ellipse",
        strokeStyle: "dotted",
        strokeWidth: 4,
        roughness: 0,
        opacity: 65,
      })],
    }));
  });

  it("updates stroke settings on an existing element", () => {
    const updateScene = vi.fn();
    const api = {
      getSceneElementsIncludingDeleted: () => [{
        id: "shape-1", type: "rectangle", x: 0, y: 0, width: 100, height: 60,
        groupIds: [], frameId: null, boundElements: null, locked: false,
        isDeleted: false, version: 1, versionNonce: 2, updated: 3,
      }],
      updateScene,
    } as unknown as ExcalidrawImperativeAPI;

    applyCanvasAction(api, {
      action: "update",
      updates: [{
        id: "shape-1",
        stroke_style: "dashed",
        stroke_width_preset: "bold",
        roughness_preset: "artist",
        opacity: 75,
      }],
    });

    expect(updateScene).toHaveBeenCalledWith(expect.objectContaining({
      elements: [expect.objectContaining({
        id: "shape-1",
        strokeStyle: "dashed",
        strokeWidth: 2,
        roughness: 1,
        opacity: 75,
      })],
    }));
  });

  it("creates a freehand stroke from local points and brush settings", () => {
    const updateScene = vi.fn();
    const api = {
      getSceneElementsIncludingDeleted: () => [],
      updateScene,
    } as unknown as ExcalidrawImperativeAPI;

    const changed = applyCanvasAction(api, {
      action: "add",
      elements: [{
        type: "freedraw",
        x: 300,
        y: 200,
        points: [[0, 0], [12, 8], [24, 18]],
        pressure_mode: "variable",
        stroke: "#1e1e1e",
        stroke_style: "dashed",
        stroke_width_preset: "bold",
        roughness_preset: "cartoonist",
        opacity: 80,
      }],
    });

    expect(changed).toHaveLength(1);
    expect(updateScene).toHaveBeenCalledWith(expect.objectContaining({
      captureUpdate: "immediately",
      elements: [expect.objectContaining({
        type: "freedraw",
        x: 300,
        y: 200,
        points: [[0, 0], [12, 8], [24, 18]],
        pressures: [0.5, 0.5, 0.5],
        simulatePressure: true,
        strokeColor: "#1e1e1e",
        strokeStyle: "dashed",
        strokeWidth: 2,
        roughness: 2,
        opacity: 80,
      })],
    }));
  });
});
