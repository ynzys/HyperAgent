import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { CaptureUpdateAction, Excalidraw, exportToSvg, serializeAsJSON } from "@excalidraw/excalidraw";
import type { AppState, BinaryFiles, ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";
import type { ExcalidrawElement } from "@excalidraw/excalidraw/element/types";
import { applyCanvasAction, summarizeCanvas } from "./canvas-actions";
import type { CanvasSceneAction, CanvasViewAction } from "./canvas-tool-types";
import { useI18n } from "../i18n";
import "@excalidraw/excalidraw/index.css";
import "./CanvasTab.css";

type CanvasDocument = { elements: readonly ExcalidrawElement[]; appState?: Partial<AppState>; files?: BinaryFiles };
type CanvasDocumentLoad = { document: CanvasDocument; error: string | null };

export type CanvasTabHandle = {
  exportSvg: () => Promise<string | null>;
  isReady: () => boolean;
  readScene: (offset: number) => ReturnType<typeof summarizeCanvas>;
  applyAction: (action: CanvasSceneAction) => string[];
  controlView: (action: CanvasViewAction) => void;
  selectElements: (elementIds: string[]) => string[];
  clearSelection: () => void;
  serialize: () => string;
  hasUnsavedChanges: () => boolean;
  markSaved: (content: string) => void;
};

type CanvasTabProps = {
  content: string;
  readOnly?: boolean;
  onChange: (content: string, dirty?: boolean) => void;
  ref?: Ref<CanvasTabHandle>;
};

function readCanvasDocument(content: string): CanvasDocumentLoad {
  try {
    const parsed = JSON.parse(content) as CanvasDocument;
    if (parsed && Array.isArray(parsed.elements)) return { document: parsed, error: null };
  } catch {
    // Keep malformed project files visible without replacing them with a blank scene.
  }
  return { document: { elements: [], appState: {}, files: {} }, error: "invalid" };
}

function canvasTheme(): AppState["theme"] {
  return document.querySelector(".shell")?.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

export function CanvasTab({ content, readOnly = false, onChange, ref }: CanvasTabProps) {
  const { t } = useI18n();
  const apiRef = useRef<ExcalidrawImperativeAPI | null>(null);
  const lastContentRef = useRef(content);
  const savedContentRef = useRef<string | null>(null);
  const initializedSceneRef = useRef(false);
  const [theme, setTheme] = useState(canvasTheme);
  const [loadedDocument] = useState(() => readCanvasDocument(content));
  const initialData = loadedDocument.document;
  const loadError = loadedDocument.error ? t("preview.invalidCanvasFile") : null;

  function assertLoaded() {
    if (loadError) throw new Error(loadError);
  }

  useImperativeHandle(ref, () => ({
    isReady: () => Boolean(loadError || (apiRef.current && !apiRef.current.getAppState().isLoading)),
    readScene(offset) {
      assertLoaded();
      if (!apiRef.current) throw new Error("The canvas is still loading");
      return summarizeCanvas(apiRef.current, offset);
    },
    applyAction(action) {
      assertLoaded();
      if (!apiRef.current || readOnly) throw new Error("The canvas is not editable");
      return applyCanvasAction(apiRef.current, action);
    },
    controlView(action) {
      assertLoaded();
      const api = apiRef.current;
      if (!api) throw new Error("The canvas is still loading");
      if (action.action === "zoom_to_fit") {
        api.scrollToContent(undefined, { fitToContent: true, animate: true });
        return;
      }
      if (action.action === "zoom_to_selection" || action.action === "center_selection") {
        const selectedIds = api.getAppState().selectedElementIds;
        const selected = api.getSceneElements().filter((element) => selectedIds[element.id]);
        if (!selected.length) throw new Error("Select one or more canvas elements first");
        api.scrollToContent(selected, {
          ...(action.action === "zoom_to_selection" ? { fitToContent: true } : {}),
          animate: true,
        });
        return;
      }
      if (action.action === "center_canvas") {
        api.scrollToContent(undefined, { animate: true });
        return;
      }
      const appState = api.getAppState();
      if (action.action === "pan") {
        const zoom = appState.zoom.value;
        api.updateScene({
          appState: {
            scrollX: appState.scrollX + action.delta_x / zoom,
            scrollY: appState.scrollY + action.delta_y / zoom,
          },
          captureUpdate: CaptureUpdateAction.NEVER,
        });
        return;
      }
      if (action.action !== "zoom_in" && action.action !== "zoom_out") return;
      const factor = action.action === "zoom_in" ? 1.2 : 1 / 1.2;
      const steps = action.steps ?? 1;
      const value = Math.max(0.1, Math.min(30, appState.zoom.value * factor ** steps));
      api.updateScene({
        appState: { zoom: { ...appState.zoom, value: value as typeof appState.zoom.value } },
        captureUpdate: CaptureUpdateAction.NEVER,
      });
    },
    selectElements(elementIds) {
      assertLoaded();
      const api = apiRef.current;
      if (!api) throw new Error("The canvas is still loading");
      const availableIds = new Set(api.getSceneElements().map((element) => element.id));
      const missingIds = elementIds.filter((id) => !availableIds.has(id));
      if (missingIds.length) throw new Error(`Canvas elements not found: ${missingIds.join(", ")}`);
      api.updateScene({
        appState: { selectedElementIds: Object.fromEntries(elementIds.map((id) => [id, true])) },
        captureUpdate: CaptureUpdateAction.NEVER,
      });
      return elementIds;
    },
    clearSelection() {
      assertLoaded();
      const api = apiRef.current;
      if (!api) throw new Error("The canvas is still loading");
      api.updateScene({ appState: { selectedElementIds: {} }, captureUpdate: CaptureUpdateAction.NEVER });
    },
    serialize() {
      assertLoaded();
      const api = apiRef.current;
      if (!api) throw new Error("The canvas is still loading");
      return serializeAsJSON(api.getSceneElements(), api.getAppState(), api.getFiles(), "local");
    },
    hasUnsavedChanges() {
      if (loadError) return false;
      if (!initializedSceneRef.current || savedContentRef.current === null) return false;
      const api = apiRef.current;
      if (!api) return false;
      const currentContent = serializeAsJSON(api.getSceneElements(), api.getAppState(), api.getFiles(), "local");
      return currentContent !== savedContentRef.current;
    },
    markSaved(savedContent) {
      assertLoaded();
      savedContentRef.current = savedContent;
      lastContentRef.current = savedContent;
      initializedSceneRef.current = true;
    },
    async exportSvg() {
      const api = apiRef.current;
      if (!api || readOnly || loadError) return null;
      const svg = await exportToSvg({
        elements: api.getSceneElements(),
        appState: api.getAppState(),
        files: api.getFiles(),
        exportPadding: 20,
      });
      return svg.outerHTML;
    },
  }), [readOnly, loadError]);

  useEffect(() => {
    const shell = document.querySelector(".shell");
    if (!shell) return;
    const observer = new MutationObserver(() => setTheme(canvasTheme()));
    observer.observe(shell, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  function handleChange(elements: readonly ExcalidrawElement[], appState: AppState, files: BinaryFiles) {
    if (appState.isLoading) return;
    const serialized = serializeAsJSON(elements, appState, files, "local");
    if (!initializedSceneRef.current) {
      initializedSceneRef.current = true;
      lastContentRef.current = serialized;
      savedContentRef.current = serialized;
      onChange(content, false);
      return;
    }
    if (serialized === lastContentRef.current) return;
    lastContentRef.current = serialized;
    onChange(serialized, serialized !== savedContentRef.current);
  }

  return <div className="preview-canvas-editor" data-testid="canvas-editor">
    {loadError
      ? <div className="resource-empty" role="alert"><strong>{t("preview.unableLoadFile")}</strong><span>{loadError}</span></div>
      : <Excalidraw
        initialData={initialData}
        theme={theme}
        viewModeEnabled={readOnly}
        excalidrawAPI={(api) => { apiRef.current = api; }}
        onChange={handleChange}
      />}
  </div>;
}
