import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { Excalidraw, exportToSvg, serializeAsJSON } from "@excalidraw/excalidraw";
import type { AppState, BinaryFiles, ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";
import type { ExcalidrawElement } from "@excalidraw/excalidraw/element/types";
import "@excalidraw/excalidraw/index.css";
import "./CanvasTab.css";

type CanvasDocument = { elements: readonly ExcalidrawElement[]; appState?: Partial<AppState>; files?: BinaryFiles };

export type CanvasTabHandle = {
  exportSvg: () => Promise<string | null>;
};

type CanvasTabProps = {
  content: string;
  readOnly?: boolean;
  onChange: (content: string) => void;
  ref?: Ref<CanvasTabHandle>;
};

function readCanvasDocument(content: string): CanvasDocument {
  try {
    const document = JSON.parse(content) as CanvasDocument;
    if (Array.isArray(document.elements)) return document;
  } catch {
    // Invalid canvas files open as a blank scene so they can be inspected and replaced.
  }
  return { elements: [], appState: {}, files: {} };
}

function canvasTheme(): AppState["theme"] {
  return document.querySelector(".shell")?.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

export function CanvasTab({ content, readOnly = false, onChange, ref }: CanvasTabProps) {
  const apiRef = useRef<ExcalidrawImperativeAPI | null>(null);
  const lastContentRef = useRef(content);
  const [theme, setTheme] = useState(canvasTheme);
  const [initialData] = useState(() => readCanvasDocument(content));

  useImperativeHandle(ref, () => ({
    async exportSvg() {
      const api = apiRef.current;
      if (!api || readOnly) return null;
      const svg = await exportToSvg({
        elements: api.getSceneElements(),
        appState: api.getAppState(),
        files: api.getFiles(),
        exportPadding: 20,
      });
      return svg.outerHTML;
    },
  }), [readOnly]);

  useEffect(() => {
    const shell = document.querySelector(".shell");
    if (!shell) return;
    const observer = new MutationObserver(() => setTheme(canvasTheme()));
    observer.observe(shell, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  function handleChange(elements: readonly ExcalidrawElement[], appState: AppState, files: BinaryFiles) {
    const serialized = serializeAsJSON(elements, appState, files, "local");
    if (serialized === lastContentRef.current) return;
    lastContentRef.current = serialized;
    onChange(serialized);
  }

  return <div className="preview-canvas-editor" data-testid="canvas-editor">
    <Excalidraw
      initialData={initialData}
      theme={theme}
      viewModeEnabled={readOnly}
      excalidrawAPI={(api) => { apiRef.current = api; }}
      onChange={handleChange}
    />
  </div>;
}
