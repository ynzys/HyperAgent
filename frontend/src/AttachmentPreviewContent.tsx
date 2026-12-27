import { lazy, Suspense, useEffect, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { api, type MessageAttachment } from "./api";
import { useI18n } from "./i18n";
import { Minus, Plus, RotateCcw } from "lucide-react";
import { AttachmentImageViewer } from "./AttachmentImageViewer";
import { IS_DESKTOP_MODE, viteEnvName } from "./product";
import { DesktopMedia, type MediaEvents } from "./preview/DesktopMedia";
import "./AttachmentPreviewContent.css";

const PdfPreview = lazy(() => import("./MobilePdfPreview"));
const TEXT_TYPES = new Set(["text/plain", "text/markdown", "text/csv", "text/html", "application/json"]);

export function AttachmentPreviewContent({ attachment }: { attachment: MessageAttachment }) {
  const { t } = useI18n();
  const url = api.attachmentBlobUrl(attachment.id);
  const text = TEXT_TYPES.has(attachment.media_type) && attachment.byte_size <= 2 * 1024 * 1024;
  const image = attachment.media_type.startsWith("image/");
  const audio = attachment.media_type.startsWith("audio/");
  const video = attachment.media_type.startsWith("video/");
  const pdf = attachment.media_type === "application/pdf";
  const native = import.meta.env[viteEnvName("IOS_APP")] === "true" && (text || image || audio || video || pdf);
  const nativeMedia = native && (audio || video);
  const [content, setContent] = useState<string | null>(null);
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [textZoom, setTextZoom] = useState(100);
  useEffect(() => {
    if (!text && !native) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    let dispose: (() => Promise<void>) | undefined;
    if (nativeMedia) {
      void api.downloadBinaryFile(url, attachment.original_name, controller.signal).then((download) => {
        if (controller.signal.aborted) { void download.dispose(); return; }
        dispose = download.dispose;
        setBlobUrl(download.previewUrl);
      }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
      return () => { controller.abort(); void dispose?.(); };
    }
    const response = native ? api.fetchBinaryUrl(url) : fetch(url, { credentials: "include", signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(String(response.status));
        return response.text();
      });
    void response.then(async (value) => {
      if (text) {
        const content = typeof value === "string" ? value : await value.text();
        if (!controller.signal.aborted) setContent(content);
      } else if (value instanceof Blob && !controller.signal.aborted) {
        objectUrl = URL.createObjectURL(value);
        setBlobUrl(objectUrl);
      }
    })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [url, text, native, nativeMedia, attachment.original_name]);
  if (failed) return <p role="alert">{t("chat.attachmentUnavailable", { name: attachment.original_name })}</p>;
  const previewUrl = native && !text ? blobUrl : url;
  if (!previewUrl) return <p role="status">{t("mobile.loading")}</p>;
  if (image) return <AttachmentImageViewer url={previewUrl} name={attachment.original_name} onError={() => setFailed(true)} />;
  if (audio || video) {
    const Player = audio ? "audio" : "video";
    const player = (src?: string, events?: MediaEvents) => (
      <Player {...events} key={src} controls src={src} aria-label={attachment.original_name} onError={events?.onError ?? (() => setFailed(true))} />
    );
    if (native || !IS_DESKTOP_MODE || !isTauri()) return player(previewUrl);
    return <DesktopMedia key={attachment.id} source={{ kind: "attachment", id: attachment.id, name: attachment.original_name }} fallback={url}>{player}</DesktopMedia>;
  }
  if (pdf) return <Suspense fallback={<p role="status">{t("mobile.loading")}</p>}><PdfPreview url={previewUrl} name={attachment.original_name} /></Suspense>;
  if (text) return content === null ? <p role="status">{t("mobile.loading")}</p> : <div>
    <div className="attachment-zoom-toolbar" role="group" aria-label={t("chat.textZoom")}>
      <button type="button" aria-label={t("chat.smallerAttachmentText")} disabled={textZoom <= 75} onClick={() => setTextZoom((value) => Math.max(75, value - 25))}><Minus size={18} /></button>
      <span aria-live="polite">{textZoom}%</span>
      <button type="button" aria-label={t("chat.largerAttachmentText")} disabled={textZoom >= 200} onClick={() => setTextZoom((value) => Math.min(200, value + 25))}><Plus size={18} /></button>
      <button type="button" aria-label={t("chat.resetAttachmentText")} title={t("chat.resetAttachmentText")} onClick={() => setTextZoom(100)}><RotateCcw size={18} /></button>
    </div>
    <pre className="attachment-text-content" style={{ fontSize: `calc(var(--font-size-code) * ${textZoom / 100})` }}>{content}</pre>
  </div>;
  return <p>{t("chat.attachmentFormatUnavailable")}</p>;
}
