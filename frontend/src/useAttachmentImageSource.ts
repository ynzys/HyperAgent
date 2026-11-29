import { useEffect, useState } from "react";
import { api } from "./api";
import { viteEnvName } from "./product";

/** WKWebView image elements cannot use the authenticated native HTTP bridge directly. */
export function useAttachmentImageSource(attachmentId: string, enabled: boolean) {
  const url = api.attachmentBlobUrl(attachmentId);
  const native = enabled && import.meta.env[viteEnvName("IOS_APP")] === "true";
  const [nativeResult, setNativeResult] = useState<{ url: string; source: string | null }>();
  const [brokenSource, setBrokenSource] = useState<string>();

  useEffect(() => {
    if (!native) return;
    let active = true;
    let objectUrl: string | undefined;
    void api.fetchBinaryUrl(url).then((blob) => {
      if (!active) return;
      objectUrl = URL.createObjectURL(blob);
      setNativeResult({ url, source: objectUrl });
    }).catch(() => {
      if (active) setNativeResult({ url, source: null });
    });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [native, url]);

  const source = native ? (nativeResult?.url === url ? nativeResult.source : undefined) : url;
  return {
    source,
    failed: source === null || (source !== undefined && source === brokenSource),
    onError: () => setBrokenSource(source ?? undefined),
  };
}
