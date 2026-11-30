import { useEffect, useState } from "react";
import { api } from "./api";
import { viteEnvName } from "./product";

type NativeMediaSource = { url: string; source: string | null; failed: boolean };

/** iOS WebView media elements cannot attach authenticated requests to the API host. */
export function useAttachmentMediaSource(attachmentId: string, fileName: string, enabled: boolean) {
  const url = api.attachmentBlobUrl(attachmentId);
  const native = enabled && import.meta.env[viteEnvName("IOS_APP")] === "true";
  const [nativeResult, setNativeResult] = useState<NativeMediaSource>();
  const [brokenSource, setBrokenSource] = useState<string>();

  useEffect(() => {
    if (!native) return;
    let active = true;
    let dispose: (() => Promise<void>) | undefined;
    const controller = new AbortController();
    setNativeResult({ url, source: null, failed: false });
    void api.downloadBinaryFile(url, fileName, controller.signal).then((download) => {
      if (!active) {
        void download.dispose();
        return;
      }
      dispose = download.dispose;
      setNativeResult({ url, source: download.previewUrl, failed: false });
    }).catch(() => {
      if (active) setNativeResult({ url, source: null, failed: true });
    });
    return () => {
      active = false;
      controller.abort();
      void dispose?.();
    };
  }, [native, url, fileName]);

  const source = native ? (nativeResult?.url === url ? nativeResult.source : undefined) : url;
  return {
    source,
    failed: nativeResult?.url === url && nativeResult.failed || (source !== undefined && source === brokenSource),
    onError: () => setBrokenSource(source ?? undefined),
  };
}
