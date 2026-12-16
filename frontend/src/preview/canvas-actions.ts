import { CaptureUpdateAction, convertToExcalidrawElements } from "@excalidraw/excalidraw";
import type { ExcalidrawElementSkeleton } from "@excalidraw/excalidraw/data/transform";
import type { ExcalidrawElement, ExcalidrawFreeDrawElement } from "@excalidraw/excalidraw/element/types";
import type { ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";
import type { CanvasSceneAction, NewCanvasElement } from "./canvas-tool-types";

const PAGE_SIZE = 25;
const STROKE_WIDTH_PRESETS = { thin: 1, bold: 2, extra_bold: 4 } as const;
const ROUGHNESS_PRESETS = { architect: 0, artist: 1, cartoonist: 2 } as const;
type CanvasStyleOptions = Pick<NewCanvasElement,
  "stroke_style" | "stroke_width" | "stroke_width_preset" | "roughness" | "roughness_preset" | "opacity"
>;

function styleProperties(input: Partial<CanvasStyleOptions>) {
  const strokeWidth = input.stroke_width
    ?? (input.stroke_width_preset ? STROKE_WIDTH_PRESETS[input.stroke_width_preset] : undefined);
  const roughness = input.roughness
    ?? (input.roughness_preset ? ROUGHNESS_PRESETS[input.roughness_preset] : undefined);
  return {
    ...(input.stroke_style ? { strokeStyle: input.stroke_style } : {}),
    ...(strokeWidth !== undefined ? { strokeWidth } : {}),
    ...(roughness !== undefined ? { roughness } : {}),
    ...(input.opacity !== undefined ? { opacity: input.opacity } : {}),
  };
}

function createElement(input: NewCanvasElement): ExcalidrawElementSkeleton {
  const { type, x, y, stroke, fill } = input;
  if (type === "freedraw") {
    const points = input.points || [];
    const minX = Math.min(...points.map(([pointX]) => pointX));
    const minY = Math.min(...points.map(([, pointY]) => pointY));
    const maxX = Math.max(...points.map(([pointX]) => pointX));
    const maxY = Math.max(...points.map(([, pointY]) => pointY));
    const localPoints = points.map(([pointX, pointY]) => [pointX - minX, pointY - minY]);
    const pressures = input.pressures || points.map(() => 0.5);
    const simulatePressure = input.pressures
      ? false
      : input.simulate_pressure ?? input.pressure_mode !== "constant";
    const freeDrawElement = {
      id: crypto.randomUUID(),
      type,
      x: x + minX,
      y: y + minY,
      width: Math.max(1, maxX - minX),
      height: Math.max(1, maxY - minY),
      angle: 0,
      strokeColor: stroke || "#1e1e1e",
      backgroundColor: "transparent",
      fillStyle: "solid",
      strokeWidth: input.stroke_width
        ?? (input.stroke_width_preset ? STROKE_WIDTH_PRESETS[input.stroke_width_preset] : 2),
      strokeStyle: input.stroke_style ?? "solid",
      roundness: null,
      roughness: input.roughness
        ?? (input.roughness_preset ? ROUGHNESS_PRESETS[input.roughness_preset] : 1),
      opacity: input.opacity ?? 100,
      seed: Math.floor(Math.random() * 2 ** 31),
      version: 1,
      versionNonce: Math.floor(Math.random() * 2 ** 31),
      index: null,
      isDeleted: false,
      groupIds: [],
      frameId: null,
      boundElements: null,
      updated: Date.now(),
      link: null,
      locked: false,
      points: localPoints as ExcalidrawFreeDrawElement["points"],
      pressures,
      simulatePressure,
      lastCommittedPoint: null,
    };
    return freeDrawElement as unknown as ExcalidrawElementSkeleton;
  }
  const style = {
    x, y,
    ...(stroke ? { strokeColor: stroke } : {}),
    ...(fill ? { backgroundColor: fill, fillStyle: "solid" as const } : {}),
    ...styleProperties(input),
  };
  if (type === "text") return { ...style, type, text: input.text! };
  if (type === "line" || type === "arrow") {
    return { ...style, type, points: [[0, 0], [input.end_x! - x, input.end_y! - y]] } as ExcalidrawElementSkeleton;
  }
  return { ...style, type, width: input.width ?? 140, height: input.height ?? 80 };
}

function hasLinks(element: ExcalidrawElement) {
  return element.groupIds.length > 0 || element.frameId || element.boundElements?.length
    || element.type === "frame" || element.type === "magicframe"
    || (element.type === "text" && element.containerId)
    || ((element.type === "arrow" || element.type === "line") && (element.startBinding || element.endBinding));
}

export function summarizeCanvas(api: ExcalidrawImperativeAPI, offset: number) {
  const elements = api.getSceneElements();
  return {
    total: elements.length,
    offset,
    next_offset: offset + PAGE_SIZE < elements.length ? offset + PAGE_SIZE : null,
    elements: elements.slice(offset, offset + PAGE_SIZE).map((element) => {
      const points = "points" in element ? element.points : null;
      return {
        id: element.id, type: element.type,
        x: element.x, y: element.y, width: element.width, height: element.height, angle: element.angle,
        stroke: element.strokeColor, fill: element.backgroundColor,
        locked: element.locked,
        linked: Boolean(hasLinks(element)),
        selected: Boolean(api.getAppState().selectedElementIds[element.id]),
        ...(element.type === "text" ? { text: element.text.slice(0, 500) } : {}),
        ...(points ? {
          point_count: points.length,
          // Retain the endpoints and evenly sample longer hand-drawn strokes.
          points: Array.from({ length: Math.min(points.length, 12) }, (_, index) => {
            const point = points[Math.round(index * (points.length - 1) / Math.max(1, Math.min(points.length, 12) - 1))];
            return point.map((coordinate: number) => Math.round(coordinate * 10) / 10);
          }),
        } : {}),
      };
    }),
  };
}

export function applyCanvasAction(api: ExcalidrawImperativeAPI, action: CanvasSceneAction) {
  const scene = api.getSceneElementsIncludingDeleted();
  const changed: string[] = [];
  let elements: readonly ExcalidrawElement[];

  if (action.action === "add") {
    const added = convertToExcalidrawElements(action.elements.map(createElement));
    changed.push(...added.map((element) => element.id));
    elements = [...scene, ...added];
  } else {
    const updates = new Map(action.action === "update" ? action.updates.map((update) => [update.id, update]) : []);
    const ids = new Set(action.action === "delete" ? action.element_ids : updates.keys());
    elements = scene.map((element) => {
      if (element.isDeleted || !ids.has(element.id)) return element;
      if (element.locked) throw new Error(`Canvas element ${element.id} is locked`);
      const update = updates.get(element.id);
      if (hasLinks(element) && (!update || update.x !== undefined || update.y !== undefined || update.text !== undefined)) {
        throw new Error(`Canvas element ${element.id} belongs to a group, frame, or binding`);
      }
      const version = {
        version: element.version + 1,
        versionNonce: Math.floor(Math.random() * 2 ** 31),
        updated: Date.now(),
      };
      changed.push(element.id);
      if (!update) return { ...element, ...version, isDeleted: true };
      const style = {
        ...(update.x !== undefined ? { x: update.x } : {}),
        ...(update.y !== undefined ? { y: update.y } : {}),
        ...(update.stroke ? { strokeColor: update.stroke } : {}),
        ...(update.fill ? { backgroundColor: update.fill, fillStyle: "solid" as const } : {}),
        ...styleProperties(update),
      };
      if (update.text === undefined) return { ...element, ...version, ...style };
      if (element.type !== "text") throw new Error(`Canvas element ${element.id} is not text`);
      const [measured] = convertToExcalidrawElements([{
        type: "text", x: 0, y: 0, text: update.text,
        fontFamily: element.fontFamily, fontSize: element.fontSize, lineHeight: element.lineHeight,
      }]);
      return {
        ...element, ...version, ...style, width: measured.width, height: measured.height,
        text: update.text, originalText: update.text, autoResize: true,
      };
    });
    if (changed.length !== ids.size) throw new Error("Some canvas elements are missing. Read the canvas again.");
  }

  api.updateScene({ elements, captureUpdate: CaptureUpdateAction.IMMEDIATELY });
  return changed;
}
