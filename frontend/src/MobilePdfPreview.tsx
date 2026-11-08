import { useEffect, useRef, useState } from "react";
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from "pdfjs-dist/legacy/build/pdf.mjs";
import workerUrl from "pdfjs-dist/legacy/build/pdf.worker.mjs?url";
import { useI18n } from "./i18n";

GlobalWorkerOptions.workerSrc = workerUrl;

/** Render one page at a time so long documents do not exhaust phone memory. */
export default function MobilePdfPreview({ url, name }: { url: string; name: string }) {
  const { t } = useI18n();
  const [document, setDocument] = useState<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(320);

  useEffect(() => {
    let active = true;
    setLoading(true); setError(""); setPage(1); setDocument(null);
    const task = getDocument({ url, withCredentials: true });
    void task.promise.then((pdf) => { if (active) setDocument(pdf); }).catch((reason: Error) => { if (active) { setError(reason.message); setLoading(false); } });
    return () => { active = false; void task.destroy(); };
  }, [url]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const observer = new ResizeObserver(() => setWidth(Math.max(1, host.clientWidth)));
    observer.observe(host);
    setWidth(Math.max(1, host.clientWidth));
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!document) return;
    let active = true;
    let render: ReturnType<Awaited<ReturnType<PDFDocumentProxy["getPage"]>>["render"]> | undefined;
    setLoading(true); setError("");
    void document.getPage(page).then(async (pdfPage) => {
      const canvas = canvasRef.current;
      if (!active || !canvas) return;
      const base = pdfPage.getViewport({ scale: 1 });
      const cssScale = Math.min(width / base.width, 2);
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
      const viewport = pdfPage.getViewport({ scale: cssScale * pixelRatio });
      canvas.width = Math.ceil(viewport.width); canvas.height = Math.ceil(viewport.height);
      canvas.style.width = `${viewport.width / pixelRatio}px`; canvas.style.height = `${viewport.height / pixelRatio}px`;
      render = pdfPage.render({ canvas, viewport });
      await render.promise;
      if (active) setLoading(false);
    }).catch((reason: Error) => { if (active) { setError(reason.message); setLoading(false); } });
    return () => { active = false; render?.cancel(); };
  }, [document, page, width]);

  return <div className="mobile-pdf-preview" ref={hostRef}>
    {document && <div className="mobile-file-preview-toolbar">
      <button type="button" disabled={page <= 1 || loading} onClick={() => setPage((value) => value - 1)}>{t("mobile.previousPage")}</button>
      <span>{page} / {document.numPages}</span>
      <button type="button" disabled={page >= document.numPages || loading} onClick={() => setPage((value) => value + 1)}>{t("mobile.nextPage")}</button>
    </div>}
    {loading && <p role="status">{t("mobile.loadingFiles")}</p>}
    {error && <p role="alert">{t("preview.unableLoadFile")}: {error}</p>}
    <canvas ref={canvasRef} aria-label={name} hidden={Boolean(error)} />
  </div>;
}
