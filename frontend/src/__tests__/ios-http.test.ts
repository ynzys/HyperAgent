// @vitest-environment node
import { afterEach, expect, it, vi } from "vitest";
import { iosBinaryFetch, iosBinaryGet, iosDownloadFile } from "../ios-http";

const native = vi.hoisted(() => ({
  upload: vi.fn(), download: vi.fn(), cancel: vi.fn(),
  writeFile: vi.fn(), appendFile: vi.fn(), rmdir: vi.fn(),
}));
vi.mock("@capacitor/core", () => ({
  registerPlugin: () => native,
  Capacitor: { convertFileSrc: (uri: string) => uri.replace("file://", "capacitor://localhost/_capacitor_file_") },
}));
vi.mock("@capacitor/filesystem", () => ({ Directory: { Cache: "CACHE" }, Filesystem: native }));

class TestFileReader {
  result = "";
  onload = () => {};
  async readAsDataURL(blob: Blob) {
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 8192) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
    }
    this.result = "data:application/octet-stream;base64," + btoa(binary);
    this.onload();
  }
}

const url = "https://api.test/api/web/v1/file";
function startUpload() {
  vi.stubGlobal("FileReader", TestFileReader);
  native.writeFile.mockResolvedValue({});
  native.appendFile.mockResolvedValue(undefined);
  native.rmdir.mockResolvedValue(undefined);
  native.upload.mockResolvedValue({ status: 200, headers: {}, text: '{"ok":true}' });
}
afterEach(() => { vi.unstubAllGlobals(); vi.resetAllMocks(); });

it("stages a binary upload in bounded chunks and cleans up after the native request", async () => {
  startUpload();
  const bytes = new Uint8Array(1024 * 1024 + 7).fill(255);
  const response = await iosBinaryFetch(url, { method: "PUT", body: new Blob([bytes]) }, new Headers({ "X-HydroAgent-CSRF": "csrf" }));
  expect(await response.json()).toEqual({ ok: true });
  const calls = [...native.writeFile.mock.calls, ...native.appendFile.mock.calls];
  const chunks = calls.map(([{ data }]) => atob(data));
  expect(chunks.map((chunk) => chunk.length)).toEqual([512 * 1024, 512 * 1024, 7]);
  expect(chunks.join("")).toBe("\xff".repeat(bytes.length));
  const [{ id }] = native.upload.mock.calls[0];
  expect(native.upload).toHaveBeenCalledWith({ id, url, method: "PUT", headers: { "content-type": "application/octet-stream", "x-hydroagent-csrf": "csrf" } });
  expect(native.rmdir).toHaveBeenCalledWith({ path: "mobile-transfers/" + id, directory: "CACHE", recursive: true });
});

it("uses the same multipart boundary in staged bytes and headers", async () => {
  startUpload();
  const form = new FormData();
  form.append("scope", "project");
  form.append("file", new Blob([new Uint8Array([0, 255, 128])]), "附件.bin");
  await iosBinaryFetch(url, { body: form }, new Headers());
  const boundary = native.upload.mock.calls[0][0].headers["content-type"].split("boundary=")[1];
  const binary = atob(native.writeFile.mock.calls[0][0].data);
  const decoded = new TextDecoder().decode(Uint8Array.from(binary, (char) => char.charCodeAt(0)));
  expect(decoded).toContain('--' + boundary + '\r\n');
  expect(decoded).toContain('filename="附件.bin"');
  expect(decoded).toContain('name="scope"');
  expect(binary).toContain(String.fromCharCode(0, 255, 128));
});

it("cleans up staged chunks when canceled before native upload", async () => {
  startUpload();
  const controller = new AbortController();
  native.writeFile.mockImplementation(async () => controller.abort());
  await expect(iosBinaryFetch(url, { body: new Blob(["x"]), signal: controller.signal }, new Headers())).rejects.toMatchObject({ name: "AbortError" });
  expect(native.upload).not.toHaveBeenCalled();
  expect(native.rmdir).toHaveBeenCalledOnce();
});

it("reads JSON response bytes unchanged for previews", async () => {
  const raw = '{ "a" : "dGVzdA==" }\n';
  const fetch = vi.fn().mockResolvedValue(new Response(raw, { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  const headers = new Headers({ "X-HydroAgent-Native-Origin": "capacitor://localhost" });
  expect(await (await iosBinaryGet(url, headers)).text()).toBe(raw);
  expect(fetch).toHaveBeenCalledWith(url, { headers, credentials: "include", signal: undefined });
});

it("returns a native file URL for downloads and supports disposal", async () => {
  const uri = "file:///cache/report.json";
  native.download.mockResolvedValue({ status: 200, headers: { "Content-Type": "application/json" }, uri });
  native.rmdir.mockResolvedValue(undefined);
  const download = await iosDownloadFile(url, "report.json");
  expect(download.uri).toBe(uri);
  expect(download.previewUrl).toBe("capacitor://localhost/_capacitor_file_/cache/report.json");
  await download.dispose();
  expect(native.rmdir).toHaveBeenCalledOnce();
  expect(native.writeFile).not.toHaveBeenCalled();
});
