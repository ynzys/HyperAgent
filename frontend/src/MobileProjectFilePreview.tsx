import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { useI18n } from "./i18n";
import { AttachmentImageViewer } from "./AttachmentImageViewer";
import { viteEnvName } from "./product";
import "./AttachmentPreviewContent.css";
import { ResourceContentView } from "./preview/ResourceContentView";
import { resourceKind } from "./preview/resource-types";
import "./preview/PreviewRail.css";

const MobilePdfPreview = lazy(() => import("./MobilePdfPreview"));

export type MobileProjectFile = { projectId: string; path: string; name: string };

export function MobileProjectFilePreview({ file, htmlSource }: { file: MobileProjectFile; htmlSource: boolean }) {
  const { t } = useI18n();
  const kind = resourceKind(file.path);
  const text = ["text", "markdown", "html"].includes(kind);
  const binary = ["image", "audio", "video", "pdf"].includes(kind);
  const nativeMedia = import.meta.env[viteEnvName("IOS_APP")] === "true" && (kind === "audio" || kind === "video");
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [state, setState] = useState<{ content: string; loading: boolean; error: string | null; encoding?: string }>({ content: "", loading: text || binary, error: null });
  const htmlDocument = useMemo(() => {
    if (kind !== "html") return "";
    const document = new DOMParser().parseFromString(state.content, "text/html");
    const base = document.createElement("base");
    base.href = api.resourcePreviewUrl(file.projectId, file.path);
    document.head.prepend(base);
    return `<!doctype html>${document.documentElement.outerHTML}`;
  }, [kind, state.content, file.projectId, file.path]);

  useEffect(() => {
    if (!binary) return;
    let active = true;
    let objectUrl: string | null = null;
    setBlobUrl(null);
    setState({ content: "", loading: true, error: null });
    const url = api.resourceBlobUrl(file.projectId, file.path);
    if (nativeMedia) {
      const controller = new AbortController();
      let dispose: (() => Promise<void>) | undefined;
      void api.downloadBinaryFile(url, file.name, controller.signal).then((download) => {
        if (controller.signal.aborted) { void download.dispose(); return; }
        dispose = download.dispose;
        setBlobUrl(download.previewUrl);
        setState({ content: "", loading: false, error: null });
      }).catch((error: Error) => {
        if (!controller.signal.aborted) setState({ content: "", loading: false, error: error.message });
      });
      return () => { controller.abort(); void dispose?.(); };
    }
    void api.fetchBinaryUrl(url)
      .then((content) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(content);
        setBlobUrl(objectUrl);
        setState({ content: "", loading: false, error: null });
      })
      .catch((error: Error) => { if (active) setState({ content: "", loading: false, error: error.message }); });
    return () => { active = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [binary, nativeMedia, file.projectId, file.path, file.name]);

  useEffect(() => {
    if (!text) return;
    let active = true;
    setState({ content: "", loading: true, error: null });
    void api.resourceContent(file.projectId, file.path)
      .then((result) => { if (active) setState({ content: result.content, encoding: result.encoding || undefined, loading: false, error: null }); })
      .catch((error: Error) => { if (active) setState({ content: "", loading: false, error: error.message }); });
    return () => { active = false; };
  }, [file.projectId, file.path, text]);

  if (binary && state.error) return <p role="alert">{t("preview.unableLoadFile")}: {state.error}</p>;
  if (binary && !blobUrl) return <p role="status">{t("mobile.loadingFiles")}</p>;
  if (kind === "pdf") return <Suspense fallback={<p role="status">{t("mobile.loadingFiles")}</p>}><MobilePdfPreview url={blobUrl!} name={file.name} /></Suspense>;
  if (kind === "image") return <AttachmentImageViewer url={blobUrl!} name={file.name} onError={() => setState({ content: "", loading: false, error: t("preview.imageCouldNotLoad") })} />;
  return <>
    {kind === "html" && !htmlSource && !state.loading && !state.error
      ? <div className="mobile-html-preview"><iframe className="resource-html" title={file.name} srcDoc={htmlDocument} sandbox="" /></div>
      : <ResourceContentView projectId={file.projectId} tab={{ id: file.path, kind: "file", path: file.path, name: file.name }} blobUrl={blobUrl || undefined} content={state.content} loading={state.loading} error={state.error} encoding={state.encoding} editing={false} onContentChange={() => undefined} onOpenExternal={() => undefined} showExternalAction={false} />}
  </>;
}
