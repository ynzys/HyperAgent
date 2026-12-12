import { useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import { Maximize, Minus, Plus } from "lucide-react";
import { useI18n } from "./i18n";

const clamp = (value: number) => Math.max(0.1, Math.min(4, value));

export function AttachmentImageViewer({ url, name, onError }: { url: string; name: string; onError: () => void }) {
  const { t } = useI18n();
  const viewportRef = useRef<HTMLDivElement>(null);
  const [natural, setNatural] = useState({ width: 0, height: 0 });
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [zoom, setZoom] = useState<number | null>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ distance: number; scale: number; imageX: number; imageY: number } | null>(null);
  const anchor = useRef<{ x: number; y: number; imageX: number; imageY: number } | null>(null);
  const fit = natural.width && viewport.width ? Math.min(viewport.width / natural.width, viewport.height / natural.height, 1) : 1;
  const scale = zoom ?? fit;
  const scaleRef = useRef(scale);
  scaleRef.current = scale;

  useLayoutEffect(() => {
    const node = viewportRef.current;
    if (!node) return;
    const update = () => {
      const width = node.clientWidth;
      const height = node.clientHeight;
      setViewport((current) => current.width === width && current.height === height ? current : { width, height });
    };
    update();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    const node = viewportRef.current;
    const point = anchor.current;
    if (!node || !point) return;
    node.scrollLeft = point.imageX * scale + Math.max(0, (viewport.width - natural.width * scale) / 2) - point.x;
    node.scrollTop = point.imageY * scale + Math.max(0, (viewport.height - natural.height * scale) / 2) - point.y;
    anchor.current = null;
  }, [scale, viewport.width, viewport.height, natural.width, natural.height]);

  useLayoutEffect(() => {
    const node = viewportRef.current;
    if (!node) return;
    const wheel = (event: WheelEvent) => {
      if (!event.ctrlKey || !natural.width || !event.deltaY) return;
      event.preventDefault();
      const current = scaleRef.current;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? node.clientHeight : 1;
      const next = clamp(current * Math.exp(-Math.max(-100, Math.min(100, event.deltaY * unit)) * 0.002));
      if (next === current) return;
      const rect = node.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      anchor.current = { x, y, imageX: (node.scrollLeft + x - Math.max(0, (viewport.width - natural.width * current) / 2)) / current, imageY: (node.scrollTop + y - Math.max(0, (viewport.height - natural.height * current) / 2)) / current };
      scaleRef.current = next;
      setZoom(next);
    };
    // React's delegated wheel listener is passive; cancel browser page zoom locally.
    node.addEventListener("wheel", wheel, { passive: false });
    return () => node.removeEventListener("wheel", wheel);
  }, [natural.width, natural.height, viewport.width, viewport.height]);

  function changeZoom(next: number | null) {
    const node = viewportRef.current;
    if (node) anchor.current = { x: node.clientWidth / 2, y: node.clientHeight / 2, imageX: (node.scrollLeft + node.clientWidth / 2 - Math.max(0, (viewport.width - natural.width * scale) / 2)) / scale, imageY: (node.scrollTop + node.clientHeight / 2 - Math.max(0, (viewport.height - natural.height * scale) / 2)) / scale };
    setZoom(next === null ? null : clamp(next));
  }

  function beginPinch() {
    const node = viewportRef.current;
    const points = [...pointers.current.values()];
    if (!node || points.length !== 2) { gesture.current = null; return; }
    const rect = node.getBoundingClientRect();
    const x = (points[0].x + points[1].x) / 2 - rect.left;
    const y = (points[0].y + points[1].y) / 2 - rect.top;
    gesture.current = { distance: Math.max(1, Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y)), scale: scaleRef.current, imageX: (node.scrollLeft + x - Math.max(0, (viewport.width - natural.width * scaleRef.current) / 2)) / scaleRef.current, imageY: (node.scrollTop + y - Math.max(0, (viewport.height - natural.height * scaleRef.current) / 2)) / scaleRef.current };
  }

  function pointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    beginPinch();
  }

  function pointerMove(event: PointerEvent<HTMLDivElement>) {
    const previous = pointers.current.get(event.pointerId);
    if (!previous) return;
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const node = event.currentTarget;
    const points = [...pointers.current.values()];
    if (points.length === 2 && gesture.current) {
      const rect = node.getBoundingClientRect();
      const pinch = gesture.current;
      anchor.current = { x: (points[0].x + points[1].x) / 2 - rect.left, y: (points[0].y + points[1].y) / 2 - rect.top, imageX: pinch.imageX, imageY: pinch.imageY };
      setZoom(clamp(pinch.scale * Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y) / pinch.distance));
    } else if (points.length === 1) {
      node.scrollLeft -= event.clientX - previous.x;
      node.scrollTop -= event.clientY - previous.y;
    }
  }

  function pointerEnd(event: PointerEvent<HTMLDivElement>) {
    pointers.current.delete(event.pointerId);
    beginPinch();
  }

  return <div className="attachment-image-viewer">
    <div className="attachment-zoom-toolbar" role="group" aria-label={t("chat.imageZoom")}>
      <button type="button" aria-label={t("chat.zoomOut")} title={t("chat.zoomOut")} disabled={!natural.width || scale <= 0.1} onClick={() => changeZoom(scale / 1.25)}><Minus size={18} /></button>
      <span aria-live="polite">{Math.round(scale * 100)}%</span>
      <button type="button" aria-label={t("chat.zoomIn")} title={t("chat.zoomIn")} disabled={!natural.width || scale >= 4} onClick={() => changeZoom(scale * 1.25)}><Plus size={18} /></button>
      <button type="button" aria-label={t("chat.fitAttachment")} title={t("chat.fitAttachment")} aria-pressed={zoom === null} onClick={() => changeZoom(null)}><Maximize size={18} /></button>
      <button type="button" onClick={() => changeZoom(1)} aria-pressed={zoom === 1}>{t("chat.actualAttachmentSize")}</button>
    </div>
    <p className="attachment-image-wheel-hint">{t("chat.imageWheelHint")}</p>
    <div className="attachment-image-viewport" ref={viewportRef} onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerEnd} onPointerCancel={pointerEnd} onLostPointerCapture={pointerEnd}>
      <div className="attachment-image-stage" style={{ width: Math.max(viewport.width, natural.width * scale), height: Math.max(viewport.height, natural.height * scale) }}>
        <img src={url} alt={name} draggable={false} style={natural.width
          ? { width: natural.width * scale, height: natural.height * scale }
          : { width: viewport.width || "100%", height: viewport.height || "100%" }} onLoad={(event) => setNatural({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight })} onError={onError} />
      </div>
    </div>
  </div>;
}
