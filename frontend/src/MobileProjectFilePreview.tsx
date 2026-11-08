import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { useI18n } from "./i18n";
import { ResourceContentView } from "./preview/ResourceContentView";
import { resourceKind } from "./preview/resource-types";
import "./preview/PreviewRail.css";

const MobilePdfPreview = lazy(() => import("./MobilePdfPreview"));

export type MobileProjectFile = { projectId: string; path: string; name: string };

export function MobileProjectFilePreview({ file }: { file: MobileProjectFile }) {
  const { t } = useI18n();
  const kind = resourceKind(file.path);
  const text = ["text", "markdown", "html"].includes(kind);
  const [state, setState] = useState<{ content: string; loading: boolean; error: string | null; encoding?: string }>({ content: "", loading: text, error: null });
  const [htmlSource, setHtmlSource] = useState(false);
  const htmlDocument = useMemo(() => {
    if (kind !== "html") return "";
    const document = new DOMParser().parseFromString(state.content, "text/html");
    const base = document.createElement("base");
    base.href = api.resourcePreviewUrl(file.projectId, file.path);
    document.head.prepend(base);
    return `<!doctype html>${document.documentElement.outerHTML}`;
  }, [kind, state.content, file.projectId, file.path]);

  useEffect(() => {
    if (!text) return;
    let active = true;
    setState({ content: "", loading: true, error: null });
    void api.resourceContent(file.projectId, file.path)
      .then((result) => { if (active) setState({ content: result.content, encoding: result.encoding || undefined, loading: false, error: null }); })
      .catch((error: Error) => { if (active) setState({ content: "", loading: false, error: error.message }); });
    return () => { active = false; };
  }, [file.projectId, file.path, text]);

  if (kind === "pdf") return <Suspense fallback={<p role="status">{t("mobile.loadingFiles")}</p>}><MobilePdfPreview url={api.resourceBlobUrl(file.projectId, file.path)} name={file.name} /></Suspense>;
  return <>
    {kind === "html" && <div className="mobile-file-preview-toolbar" role="group" aria-label={t("mobile.fileView")}>
      <button type="button" aria-pressed={!htmlSource} onClick={() => setHtmlSource(false)}>{t("mobile.renderedPreview")}</button>
      <button type="button" aria-pressed={htmlSource} onClick={() => setHtmlSource(true)}>{t("mobile.sourceCode")}</button>
    </div>}
    {kind === "html" && !htmlSource && !state.loading && !state.error
      ? <iframe className="resource-html" title={file.name} srcDoc={htmlDocument} sandbox="" />
      : <ResourceContentView projectId={file.projectId} tab={{ id: file.path, kind: "file", path: file.path, name: file.name }} content={state.content} loading={state.loading} error={state.error} encoding={state.encoding} editing={false} onContentChange={() => undefined} onOpenExternal={() => undefined} showExternalAction={false} />}
  </>;
}
