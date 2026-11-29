import { CapacitorHttp } from "@capacitor/core";

function responseBlob(data: unknown, contentType: string): Blob {
  if (data instanceof Blob) return data;
  if (typeof data !== "string") throw new Error("Native HTTP returned an invalid binary response");
  const encoded = data.startsWith("data:") ? data.slice(data.indexOf(",") + 1) : data;
  const binary = atob(encoded);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  return new Blob([bytes], { type: contentType });
}

function blobBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(reader.error || new Error("Unable to read upload content"));
    reader.readAsDataURL(blob);
  });
}

/** Preserve binary bytes and the multipart boundary across the iOS HTTP bridge. */
export async function iosBinaryFetch(url: string, init: RequestInit, headers: Headers): Promise<Response> {
  if (init.signal?.aborted) throw new DOMException("Request aborted", "AbortError");
  const encoded = new Response(init.body);
  const blob = await encoded.blob();
  const nativeHeaders = Object.fromEntries(headers.entries());
  // The native request builder requires a Content-Type, including for FormData.
  delete nativeHeaders["content-type"];
  nativeHeaders["Content-Type"] = init.body instanceof FormData
    ? encoded.headers.get("Content-Type")!
    : headers.get("Content-Type") || blob.type || "application/octet-stream";
  const result = await CapacitorHttp.request({
    url, method: init.method || "POST", headers: nativeHeaders,
    data: await blobBase64(blob), dataType: "file", responseType: "text",
  });
  if (init.signal?.aborted) throw new DOMException("Request aborted", "AbortError");
  return new Response(result.status === 204 ? null : typeof result.data === "string" ? result.data : JSON.stringify(result.data), {
    status: result.status, headers: result.headers,
  });
}

/** Fetch authenticated binary content through the iOS cookie store. */
export async function iosBinaryGet(url: string, headers: Headers): Promise<Response> {
  const result = await CapacitorHttp.request({
    url,
    method: "GET",
    headers: Object.fromEntries(headers.entries()),
    connectTimeout: 15_000,
    readTimeout: 30_000,
    responseType: "blob",
  });
  const contentType = result.headers?.["content-type"] || result.headers?.["Content-Type"] || "application/octet-stream";
  return new Response(responseBlob(result.data, contentType), { status: result.status, headers: result.headers });
}
