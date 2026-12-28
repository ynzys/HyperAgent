import { ExternalLink, FileWarning, Globe2 } from "lucide-react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode, type SyntheticEvent, type WheelEvent as ReactWheelEvent, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { IS_WEB_MODE } from "../product";
import { resourceKind, type ResourceTab } from "./resource-types";
import { DesktopMedia, type DesktopMediaSource, type MediaEvents } from "./DesktopMedia";
import { useI18n } from "../i18n";

type ResourceContentViewProps = {
  projectId: string;
  projectRoot?: string;
  active?: boolean;
  tab: ResourceTab | null;
  blobUrl?: string;
  content: string;
  loading: boolean;
  error: string | null;
  encoding?: string | null;
  editing: boolean;
  imageFit?: boolean;
  imageZoom?: number;
  onContentChange: (value: string) => void;
  onImageZoom?: (zoom: number) => void;
  onOpenExternal: () => void;
  showExternalAction?: boolean;
  onWebOpenRequest?: (url: string) => void;
  onMarkdownLink?: (href: string) => void;
};

type WebContentViewProps = {
  tabId: string;
  previewKey: string;
  title: string;
  url: string;
  active: boolean;
  visible: boolean;
  layoutEpoch: number;
  reloadKey: number;
  zoom: number;
  sandbox: string;
  onWebNavigation?: (url: string) => void;
  onWebOpenRequest?: (url: string) => void;
  onWebTitleChange?: (title: string) => void;
  onNativeError?: (message: string) => void;
};

type NativePreviewEvent = { label: string; url: string };
type NativePreviewTitleEvent = { label: string; title: string };
type NativePreviewState = { label: string | null; creating: boolean; created: boolean };
type ImageContentViewProps = { src: string; alt: string; fit: boolean; zoom: number; unavailableTitle: string; unavailableDetail: string; onZoomRequest?: (zoom: number) => void };
type MediaContentProps = { src?: string; title: string; events?: MediaEvents };
type VideoContentViewProps = MediaContentProps & { t: (key: "preview.videoLoading" | "preview.videoDecodeUnavailable" | "preview.videoUnavailable") => string };
type Size = { width: number; height: number };

function previewWebviewLabel(previewKey: string) {
  const encoded = new TextEncoder().encode(previewKey);
  return `preview-${Array.from(encoded, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

export function WebContentView({ tabId, previewKey, title, url, active, visible, layoutEpoch, reloadKey, zoom, sandbox, onWebNavigation, onWebOpenRequest, onWebTitleChange, onNativeError }: WebContentViewProps) {
  const { t } = useI18n();
  const hostRef = useRef<HTMLDivElement>(null);
  const layoutCommandQueueRef = useRef<Promise<void>>(Promise.resolve());
  const navigationCallbackRef = useRef(onWebNavigation);
  const openRequestCallbackRef = useRef(onWebOpenRequest);
  const titleCallbackRef = useRef(onWebTitleChange);
  const errorCallbackRef = useRef(onNativeError);
  const requestedUrlRef = useRef(url);
  const appliedReloadRef = useRef(reloadKey);
  const nativeStateRef = useRef<NativePreviewState>({ label: null, creating: false, created: false });
  const recoveryAttemptsRef = useRef(0);
  const usingNativeWebview = isTauri();
  const nativeLabel = useMemo(() => previewWebviewLabel(previewKey), [previewKey]);
  const [nativeReady, setNativeReady] = useState(false);
  const [nativeError, setNativeError] = useState<string | null>(null);
  const [recoveryKey, setRecoveryKey] = useState(0);
  const frameScale = `${zoom}`;
  const frameSize = `${100 / zoom}%`;

  function recoverUnavailableNativeWebview(message: string) {
    if (!/preview webview is no longer available/i.test(message) || recoveryAttemptsRef.current >= 2) return false;
    recoveryAttemptsRef.current += 1;
    nativeStateRef.current = { label: null, creating: false, created: false };
    setNativeReady(false);
    setNativeError(null);
    setRecoveryKey((current) => current + 1);
    return true;
  }

  useEffect(() => {
    navigationCallbackRef.current = onWebNavigation;
    openRequestCallbackRef.current = onWebOpenRequest;
    titleCallbackRef.current = onWebTitleChange;
    errorCallbackRef.current = onNativeError;
  }, [onNativeError, onWebNavigation, onWebOpenRequest, onWebTitleChange]);

  useEffect(() => {
    if (!usingNativeWebview || !url) return;
    const currentState = nativeStateRef.current;
    if (currentState.label === nativeLabel && (currentState.creating || currentState.created)) return;
    nativeStateRef.current = { label: nativeLabel, creating: true, created: false };
    setNativeReady(false);
    setNativeError(null);

    void invoke("preview_webview_create", { label: nativeLabel, url })
      .then(async () => {
        if (nativeStateRef.current.label !== nativeLabel) {
          await invoke("preview_webview_close", { label: nativeLabel }).catch(() => undefined);
          return;
        }
        nativeStateRef.current = { label: nativeLabel, creating: false, created: true };
        recoveryAttemptsRef.current = 0;
        requestedUrlRef.current = url;
        appliedReloadRef.current = reloadKey;
        setNativeReady(true);
      })
      .catch((error: unknown) => {
        if (nativeStateRef.current.label !== nativeLabel) return;
        nativeStateRef.current = { label: null, creating: false, created: false };
        const message = error instanceof Error ? error.message : String(error);
        setNativeError(message);
        errorCallbackRef.current?.(t("preview.nativeStartFailed", { message }));
      });
  }, [nativeLabel, recoveryKey, url, usingNativeWebview]);

  useEffect(() => {
    if (!usingNativeWebview) return;
    return () => {
      if (nativeStateRef.current.label !== nativeLabel) return;
      nativeStateRef.current = { label: null, creating: false, created: false };
      setNativeReady(false);
      void invoke("preview_webview_close", { label: nativeLabel }).catch(() => undefined);
    };
  }, [nativeLabel, usingNativeWebview]);

  useEffect(() => {
    if (!usingNativeWebview) return;
    // Use a cancelled flag so async unlisten calls made before the Promise resolves
    // are still executed — necessary because React StrictMode runs effects twice and
    // cleanup fires synchronously before Promise.all resolves.
    let cancelled = false;
    const unlisteners: (() => void)[] = [];

    void Promise.all([
      listen<NativePreviewEvent>("preview-webview-navigation", (event) => {
        if (event.payload.label !== nativeLabel) return;
        requestedUrlRef.current = event.payload.url;
        navigationCallbackRef.current?.(event.payload.url);
      }),
      listen<NativePreviewEvent>("preview-webview-open-request", (event) => {
        if (event.payload.label !== nativeLabel) return;
        openRequestCallbackRef.current?.(event.payload.url);
      }),
      listen<NativePreviewTitleEvent>("preview-webview-title", (event) => {
        if (event.payload.label !== nativeLabel) return;
        titleCallbackRef.current?.(event.payload.title);
      }),
    ]).then(([navigation, popup, titleListener]) => {
      if (cancelled) {
        // Cleanup already ran — remove listeners immediately.
        navigation();
        popup();
        titleListener();
        return;
      }
      unlisteners.push(navigation, popup, titleListener);
    });

    return () => {
      cancelled = true;
      unlisteners.forEach((fn) => fn());
    };
  }, [nativeLabel, usingNativeWebview]);

  useEffect(() => {
    if (!usingNativeWebview || !nativeReady || !url || requestedUrlRef.current === url) return;
    requestedUrlRef.current = url;
    void invoke("preview_webview_navigate", { label: nativeLabel, url }).catch((error: unknown) => {
      const message = error instanceof Error ? error.message : String(error);
      if (recoverUnavailableNativeWebview(message)) return;
      setNativeError(message);
      errorCallbackRef.current?.(t("preview.nativeNavigateFailed", { message }));
    });
  }, [nativeLabel, nativeReady, url, usingNativeWebview]);

  useEffect(() => {
    if (!usingNativeWebview || !nativeReady || appliedReloadRef.current === reloadKey) return;
    appliedReloadRef.current = reloadKey;
    void invoke("preview_webview_reload", { label: nativeLabel }).catch((error: unknown) => {
      const message = error instanceof Error ? error.message : String(error);
      if (recoverUnavailableNativeWebview(message)) return;
      setNativeError(message);
      errorCallbackRef.current?.(t("preview.nativeReloadFailed", { message }));
    });
  }, [nativeLabel, nativeReady, reloadKey, usingNativeWebview]);

  useLayoutEffect(() => {
    if (!usingNativeWebview || !nativeReady) return;
    const host = hostRef.current;
    if (!host) return;
    let animationFrame = 0;
    let previousLayout = "";
    const syncLayout = () => {
      const bounds = host.getBoundingClientRect();
      const shouldShow = visible && bounds.width > 0 && bounds.height > 0;
      const layout = {
        label: nativeLabel,
        x: bounds.x,
        y: bounds.y,
        width: Math.max(bounds.width, 1),
        height: Math.max(bounds.height, 1),
        visible: shouldShow,
        zoom,
        epoch: layoutEpoch,
        viewportHeight: window.innerHeight,
      };
      const signature = JSON.stringify(layout);
      if (signature === previousLayout) return;
      previousLayout = signature;
      layoutCommandQueueRef.current = layoutCommandQueueRef.current
        .catch(() => undefined)
        .then(() => invoke("preview_webview_layout", layout))
        .then(() => undefined)
        .catch((error: unknown) => {
          const message = error instanceof Error ? error.message : String(error);
          if (recoverUnavailableNativeWebview(message)) return;
          setNativeError(message);
          errorCallbackRef.current?.(t("preview.nativeLayoutFailed", { message }));
        });
    };
    const scheduleLayout = () => {
      cancelAnimationFrame(animationFrame);
      animationFrame = requestAnimationFrame(syncLayout);
    };
    const observer = new ResizeObserver(scheduleLayout);
    observer.observe(host);
    window.addEventListener("resize", scheduleLayout);
    syncLayout();
    return () => {
      cancelAnimationFrame(animationFrame);
      observer.disconnect();
      window.removeEventListener("resize", scheduleLayout);
    };
  }, [layoutEpoch, nativeLabel, nativeReady, usingNativeWebview, visible, zoom]);

  const fallbackFrame = url && (!IS_WEB_MODE || active)
    ? <iframe key={`${tabId}:${reloadKey}`} title={title} src={url} sandbox={sandbox} style={{ width: frameSize, height: frameSize, transform: `scale(${frameScale})` }} />
    : <div className="resource-empty"><Globe2 size={24} /><strong>{t("preview.enterWebAddress")}</strong><span>{t("preview.webAddressHint")}</span></div>;

  if (!usingNativeWebview) {
    const contentVisible = active && visible;
    return <div className={`resource-web${contentVisible ? "" : " resource-content-hidden"}`} aria-hidden={!contentVisible}>{fallbackFrame}</div>;
  }

  const contentVisible = active && visible;
  return <div ref={hostRef} className={`resource-web resource-native-web${contentVisible ? "" : " resource-content-hidden"}`} aria-hidden={!contentVisible}>{nativeError && <div className="resource-empty"><FileWarning size={24} /><strong>{t("preview.nativeUnavailable")}</strong><span>{nativeError}</span></div>}</div>;
}

type PanState = { pointerId: number; originX: number; originY: number; scrollLeft: number; scrollTop: number };

function ImageContentView({ src, alt, fit, zoom, unavailableTitle, unavailableDetail, onZoomRequest }: ImageContentViewProps) {
  const { t } = useI18n();
  const viewportRef = useRef<HTMLDivElement>(null);
  const panStateRef = useRef<PanState | null>(null);
  const [viewportSize, setViewportSize] = useState<Size>({ width: 0, height: 0 });
  const [naturalSize, setNaturalSize] = useState<Size | null>(null);
  const [panning, setPanning] = useState(false);
  const [failedSource, setFailedSource] = useState<string | null>(null);
  const effectiveZoom = fit ? 1 : zoom;
  const imageStyle = useMemo<CSSProperties | undefined>(() => {
    if (!naturalSize || !viewportSize.width || !viewportSize.height) return undefined;
    const fitScale = Math.min(viewportSize.width / naturalSize.width, viewportSize.height / naturalSize.height, 1);
    return {
      width: Math.max(1, Math.round(naturalSize.width * fitScale * effectiveZoom)),
      height: Math.max(1, Math.round(naturalSize.height * fitScale * effectiveZoom)),
    };
  }, [effectiveZoom, naturalSize, viewportSize.height, viewportSize.width]);
  const stageStyle = useMemo<CSSProperties>(() => {
    const imageWidth = typeof imageStyle?.width === "number" ? imageStyle.width : 0;
    const imageHeight = typeof imageStyle?.height === "number" ? imageStyle.height : 0;
    return {
      "--image-zoom": `${effectiveZoom}`,
      width: Math.max(viewportSize.width, imageWidth),
      height: Math.max(viewportSize.height, imageHeight),
    } as CSSProperties;
  }, [effectiveZoom, imageStyle?.height, imageStyle?.width, viewportSize.height, viewportSize.width]);

  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;
    const updateViewportSize = () => setViewportSize({ width: viewport.clientWidth, height: viewport.clientHeight });
    const observer = new ResizeObserver(updateViewportSize);
    observer.observe(viewport);
    updateViewportSize();
    return () => observer.disconnect();
  }, []);

  const imageWidth = typeof imageStyle?.width === "number" ? imageStyle.width : 0;
  const imageHeight = typeof imageStyle?.height === "number" ? imageStyle.height : 0;
  const pannable = imageWidth > viewportSize.width + 1 || imageHeight > viewportSize.height + 1;

  function zoomImageWithWheel(event: ReactWheelEvent<HTMLDivElement>) {
    if (!onZoomRequest) return;
    event.preventDefault();
    const direction = event.deltaY < 0 ? 1 : -1;
    const baseZoom = fit ? 1 : zoom;
    onZoomRequest(baseZoom + direction * 0.05);
  }

  const startPan = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const viewport = viewportRef.current;
    if (!viewport || event.button !== 0 || !pannable) return;
    viewport.setPointerCapture(event.pointerId);
    panStateRef.current = {
      pointerId: event.pointerId,
      originX: event.clientX,
      originY: event.clientY,
      scrollLeft: viewport.scrollLeft,
      scrollTop: viewport.scrollTop,
    };
    setPanning(true);
  }, [pannable]);

  const movePan = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const viewport = viewportRef.current;
    const pan = panStateRef.current;
    if (!viewport || !pan || pan.pointerId !== event.pointerId) return;
    event.preventDefault();
    viewport.scrollLeft = pan.scrollLeft - (event.clientX - pan.originX);
    viewport.scrollTop = pan.scrollTop - (event.clientY - pan.originY);
  }, []);

  const endPan = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const viewport = viewportRef.current;
    const pan = panStateRef.current;
    if (!pan || pan.pointerId !== event.pointerId) return;
    viewport?.releasePointerCapture(event.pointerId);
    panStateRef.current = null;
    setPanning(false);
  }, []);

  const viewerClass = `resource-media resource-image-viewer${fit ? " fit" : " zoomed"}`;
  const scrollClass = `resource-image-scroll${pannable ? " pannable" : ""}${panning ? " panning" : ""}`;

  if (failedSource === src) {
    return <div className="resource-empty" role="status"><FileWarning size={24} /><strong>{unavailableTitle}</strong><span>{unavailableDetail}</span></div>;
  }

  return <div className={viewerClass} onWheel={zoomImageWithWheel}><div ref={viewportRef} className={scrollClass} onPointerDown={startPan} onPointerMove={movePan} onPointerUp={endPan} onPointerCancel={endPan}><div className="resource-image-stage" style={stageStyle}><img src={src} alt={alt} draggable={false} style={imageStyle} onLoad={(event) => {
    const { naturalWidth, naturalHeight } = event.currentTarget;
    if (!naturalWidth || !naturalHeight) return;
    setNaturalSize((current) => current?.width === naturalWidth && current.height === naturalHeight ? current : { width: naturalWidth, height: naturalHeight });
  }} onError={() => setFailedSource(src)} /></div></div><div className="resource-image-zoom-badge" aria-label={t("preview.imageZoom")}>{Math.round(effectiveZoom * 100)}%</div></div>;
}

function AudioContentView({ src, title, events }: MediaContentProps) {
  const { t } = useI18n();
  const [startedAt] = useState(() => performance.now());
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");

  function handleStage(stage: "metadata" | "canplay" | "error", audio: HTMLAudioElement) {
    console.debug("[HyperAgent] audio preview", {
      stage,
      title,
      elapsed_ms: Math.round(performance.now() - startedAt),
      ready_state: audio.readyState,
      network_state: audio.networkState,
      error_code: audio.error?.code ?? null,
    });
    setState(stage === "error" ? "error" : "ready");
  }

  return <div className="resource-media resource-audio">
    <audio
      {...events}
      controls
      preload="metadata"
      src={src}
      aria-label={title}
      onLoadedMetadata={(event) => handleStage("metadata", event.currentTarget)}
      onCanPlay={(event) => handleStage("canplay", event.currentTarget)}
      onError={events?.onError ?? ((event) => handleStage("error", event.currentTarget))}
    >{t("preview.audioUnavailable")}</audio>
    {state === "loading" && <div className="resource-audio-status" role="status">{t("preview.audioLoading")}</div>}
    {state === "error" && <div className="resource-audio-status error" role="alert"><FileWarning size={16} />{t("preview.audioLoadFailed")}</div>}
  </div>;
}

function VideoContentView({ src, title, t, events }: VideoContentViewProps) {
  const startedAt = useRef<number | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    startedAt.current = performance.now();
    setState("loading");
  }, [src]);

  function logStage(stage: "metadata" | "loadeddata" | "canplay" | "error", video: HTMLVideoElement) {
    const elapsed = startedAt.current === null ? null : Math.round(performance.now() - startedAt.current);
    console.debug("[HyperAgent] video preview", {
      stage,
      title,
      elapsed_ms: elapsed,
      ready_state: video.readyState,
      network_state: video.networkState,
      width: video.videoWidth || null,
      height: video.videoHeight || null,
      error_code: video.error?.code ?? null,
    });
  }

  function markReady() {
    setState((current) => (current === "error" ? current : "ready"));
  }

  function handleLoadedMetadata(event: SyntheticEvent<HTMLVideoElement>) {
    logStage("metadata", event.currentTarget);
    markReady();
  }

  function handleLoadedData(event: SyntheticEvent<HTMLVideoElement>) {
    logStage("loadeddata", event.currentTarget);
    markReady();
  }

  function handleCanPlay(event: SyntheticEvent<HTMLVideoElement>) {
    logStage("canplay", event.currentTarget);
    markReady();
  }

  function handleError(event: SyntheticEvent<HTMLVideoElement>) {
    logStage("error", event.currentTarget);
    setState("error");
  }

  return <div className="resource-media resource-video">
    <video {...events} controls preload={events ? "auto" : "metadata"} src={src} aria-label={title} onLoadedMetadata={handleLoadedMetadata} onLoadedData={handleLoadedData} onCanPlay={handleCanPlay} onError={events?.onError ?? handleError}>{t("preview.videoUnavailable")}</video>
    {state === "loading" && <div className="resource-video-status" role="status">{t("preview.videoLoading")}</div>}
    {state === "error" && <div className="resource-video-status error" role="alert"><FileWarning size={16} />{t("preview.videoDecodeUnavailable")}</div>}
  </div>;
}

export function ResourceContentView({ projectId, projectRoot, active = true, tab, blobUrl: suppliedBlobUrl, content, loading, error, encoding, editing, imageFit = true, imageZoom = 1, onContentChange, onImageZoom, onOpenExternal, showExternalAction = true, onWebOpenRequest, onMarkdownLink }: ResourceContentViewProps) {
  const { t } = useI18n();
  const encodingNote = encoding && encoding !== "utf-8" && encoding !== "utf-8-sig" ? <p className="resource-encoding-note">{t("preview.encodingKeptOnSave", { encoding })}</p> : null;
  const wrapDocument = (body: ReactNode) => encodingNote ? <div className="resource-document">{encodingNote}{body}</div> : body;
  if (!tab) return <div className="resource-empty"><Globe2 size={24} /><strong>{t("preview.selectFile")}</strong><span>{t("preview.tabsHint")}</span></div>;
  if (tab.kind === "web") return null;
  const kind = resourceKind(tab.path);
  const blobUrl = tab.previewUrl || suppliedBlobUrl || api.resourceBlobUrl(projectId, tab.path);
  const mediaUrl = kind === "audio" || kind === "video"
    ? tab.previewUrl || (tab.source === "attachment"
      ? blobUrl
      : tab.source === "local"
        ? api.localPreviewUrl(tab.path)
        : suppliedBlobUrl || api.resourcePreviewUrl(projectId, tab.path))
    : blobUrl;
  if (kind === "image") {
    const isMessageAttachment = Boolean(tab.previewUrl);
    return <ImageContentView src={blobUrl} alt={tab.name} fit={imageFit} zoom={imageZoom} unavailableTitle={isMessageAttachment ? t("preview.attachmentUnavailable") : t("preview.imageUnavailable")} unavailableDetail={isMessageAttachment ? t("preview.originalAttachmentMissing") : t("preview.imageCouldNotLoad")} onZoomRequest={onImageZoom} />;
  }
  if (kind === "audio" || kind === "video") {
    const player = (src?: string, events?: MediaEvents) => kind === "audio"
      ? <AudioContentView key={src} src={src} title={tab.name} events={events} />
      : <VideoContentView key={src} src={src} title={tab.name} events={events} t={(key) => t(key)} />;
    if (IS_WEB_MODE || !isTauri() || mediaUrl.startsWith("blob:")) return player(mediaUrl);
    let source: DesktopMediaSource;
    if (tab.source === "attachment" && tab.id.startsWith("attachment:")) {
      source = { kind: "attachment", id: tab.id.slice("attachment:".length), name: tab.name };
    } else if (tab.source === "local") {
      source = { kind: "local", path: tab.path };
    } else if (!tab.previewUrl && !suppliedBlobUrl && tab.source !== "attachment") {
      source = { kind: "project", root: projectRoot ?? "", path: tab.path };
    } else {
      return player(mediaUrl);
    }
    return <DesktopMedia key={mediaUrl} source={source} active={active} fallback={mediaUrl}>{player}</DesktopMedia>;
  }
  if (kind === "pdf") return <iframe className="resource-pdf" title={tab.name} src={blobUrl} />;
  if (kind === "office" || kind === "unknown") return <div className="resource-empty"><FileWarning size={24} /><strong>{kind === "office" ? t("preview.officeExternal") : t("preview.fileTypeUnavailable")}</strong><span>{kind === "office" ? t("preview.officeHint") : t("preview.fileTypeHint")}</span>{showExternalAction && <button type="button" onClick={onOpenExternal}><ExternalLink size={15} /> {t("preview.openExternally")}</button>}</div>;
  if (loading) return <div className="resource-empty">{t("preview.loadingFile")}</div>;
  if (error) return <div className="resource-empty"><FileWarning size={24} /><strong>{t("preview.unableLoadFile")}</strong><span>{error}</span></div>;
  if (editing) return <textarea className="resource-editor" aria-label={t("preview.editFile", { name: tab.name })} value={content} onChange={(event) => onContentChange(event.target.value)} spellCheck={false} />;
  if (kind === "markdown") return wrapDocument(<article className="resource-markdown" onClickCapture={(event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!(event.target instanceof Element)) return;
    const link = event.target.closest<HTMLAnchorElement>("a[href]");
    if (!link) return;
    const href = link.getAttribute("href") || "";
    if (/\.md(?:$|[?#])/i.test(href) && !/^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(href)) {
      event.preventDefault();
      onMarkdownLink?.(href);
      return;
    }
    event.preventDefault();
    try {
      const url = new URL(link.href);
      if (url.protocol === "http:" || url.protocol === "https:") onWebOpenRequest?.(url.toString());
    } catch {
      // Markdown links must never navigate the application shell.
    }
  }}><ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown></article>);
  return wrapDocument(<pre className="resource-text"><code>{content}</code></pre>);
}
