import { Capacitor, registerPlugin } from "@capacitor/core";
import { Directory, Filesystem } from "@capacitor/filesystem";

type TransferResponse = { status: number; headers: Record<string, string>; text?: string; uri?: string };
type NativeTransfers = {
  upload(options: { id: string; url: string; method: string; headers: Record<string, string> }): Promise<TransferResponse>;
  download(options: { id: string; url: string; fileName: string }): Promise<TransferResponse>;
  cancel(options: { id: string }): Promise<void>;
};

const transfers = registerPlugin<NativeTransfers>("HyperAgentTransfers");
const TRANSFER_DIRECTORY = "mobile-transfers";
const CHUNK_SIZE = 512 * 1024;
const abortError = () => new DOMException("Request aborted", "AbortError");

function blobBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).slice(String(reader.result).indexOf(",") + 1));
    reader.onerror = () => reject(reader.error || new Error("Unable to read upload content"));
    reader.readAsDataURL(blob);
  });
}

function multipartBody(form: FormData): Blob {
  const boundary = "hyperagent-" + crypto.randomUUID();
  const parts: BlobPart[] = [];
  const quote = (value: string) => value.replace(/\r\n|\r|\n/g, "%0D%0A").replace(/"/g, "%22");
  for (const [name, value] of form.entries()) {
    const disposition = '--' + boundary + '\r\nContent-Disposition: form-data; name="' + quote(name) + '"';
    if (typeof value === "string") {
      parts.push(disposition + "\r\n\r\n", value.replace(/\r\n|\r|\n/g, "\r\n"), "\r\n");
    } else {
      parts.push(disposition + '; filename="' + quote(value.name) + '"\r\nContent-Type: ' +
        (value.type || "application/octet-stream") + "\r\n\r\n", value, "\r\n");
    }
  }
  parts.push("--" + boundary + "--\r\n");
  return new Blob(parts, { type: "multipart/form-data; boundary=" + boundary });
}

function transferResponse(result: TransferResponse): Response {
  return new Response([204, 205, 304].includes(result.status) ? null : result.text ?? "", {
    status: result.status, headers: result.headers,
  });
}

function discardTransfer(id: string): Promise<void> {
  return Filesystem.rmdir({ path: TRANSFER_DIRECTORY + "/" + id, directory: Directory.Cache, recursive: true })
    .catch(() => undefined);
}

/** Stage bounded chunks on disk and let URLSession send the file using the native cookie jar. */
export async function iosBinaryFetch(url: string, init: RequestInit, headers: Headers): Promise<Response> {
  const { signal } = init;
  if (signal?.aborted) throw abortError();
  const id = crypto.randomUUID();
  const path = TRANSFER_DIRECTORY + "/" + id + "/request";
  const body = init.body instanceof FormData ? multipartBody(init.body) : init.body;
  if (!(body instanceof Blob)) throw new Error("Invalid iOS binary upload body");
  const requestHeaders = new Headers(headers);
  if (init.body instanceof FormData || !requestHeaders.has("Content-Type")) {
    requestHeaders.set("Content-Type", body.type || "application/octet-stream");
  }
  const cancel = () => { void transfers.cancel({ id }).catch(() => undefined); };

  try {
    for (let start = 0; start < Math.max(body.size, 1); start += CHUNK_SIZE) {
      const data = await blobBase64(body.slice(start, start + CHUNK_SIZE));
      if (signal?.aborted) throw abortError();
      const options = { path, data, directory: Directory.Cache };
      if (start === 0) await Filesystem.writeFile({ ...options, recursive: true });
      else await Filesystem.appendFile(options);
    }
    if (signal?.aborted) throw abortError();
    signal?.addEventListener("abort", cancel, { once: true });
    const result = await transfers.upload({
      id, url, method: init.method || "POST", headers: Object.fromEntries(requestHeaders),
    });
    if (signal?.aborted) throw abortError();
    return transferResponse(result);
  } catch (error) {
    if (signal?.aborted) throw abortError();
    throw error;
  } finally {
    signal?.removeEventListener("abort", cancel);
    await discardTransfer(id);
  }
}

/** Capacitor's GET interceptor preserves the original response bytes and status. */
export function iosBinaryGet(url: string, headers: Headers, signal?: AbortSignal): Promise<Response> {
  return fetch(url, { headers, credentials: "include", signal });
}

export async function iosDownloadFile(url: string, fileName: string, signal?: AbortSignal) {
  if (signal?.aborted) throw abortError();
  const id = crypto.randomUUID();
  const cancel = () => { void transfers.cancel({ id }).catch(() => undefined); };
  signal?.addEventListener("abort", cancel, { once: true });
  try {
    const result = await transfers.download({ id, url, fileName });
    if (signal?.aborted) throw abortError();
    return {
      response: transferResponse(result),
      uri: result.uri,
      previewUrl: result.uri ? Capacitor.convertFileSrc(result.uri) : undefined,
      dispose: () => discardTransfer(id),
    };
  } catch (error) {
    await discardTransfer(id);
    if (signal?.aborted) throw abortError();
    throw error;
  } finally {
    signal?.removeEventListener("abort", cancel);
  }
}
