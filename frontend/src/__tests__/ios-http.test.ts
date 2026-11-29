// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";
import { CapacitorHttp } from "@capacitor/core";
import { iosBinaryFetch, iosBinaryGet } from "../ios-http";

vi.mock("@capacitor/core", () => ({ CapacitorHttp: { request: vi.fn() } }));

// Node provides real multipart encoding, but no FileReader.
class TestFileReader {
  result = "";
  onload = () => {};
  async readAsDataURL(blob: Blob) {
    let binary = "";
    for (const byte of new Uint8Array(await blob.arrayBuffer())) binary += String.fromCharCode(byte);
    this.result = `data:${blob.type};base64,${btoa(binary)}`;
    this.onload();
  }
}
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

describe("iOS native binary requests", () => {
  it.each(["image/png", "text/markdown;charset=utf-8"])("preserves bytes for %s exports and authentication headers", async (type) => {
    vi.stubGlobal("FileReader", TestFileReader);
    vi.mocked(CapacitorHttp.request).mockResolvedValue({ status: 200, headers: {}, data: { path: "export" }, url: "https://api.test" });
    const bytes = new Uint8Array([0, 137, 255, 10, 128]);
    const response = await iosBinaryFetch("https://api.test/export", { method: "PUT", body: new Blob([bytes], { type }) }, new Headers({ "Content-Type": type, "X-HydroAgent-CSRF": "csrf", "X-HydroAgent-Native-Origin": "capacitor://localhost" }));
    const options = vi.mocked(CapacitorHttp.request).mock.calls[0][0];
    expect([...Uint8Array.from(atob(options.data), (char) => char.charCodeAt(0))]).toEqual([...bytes]);
    expect(options).toMatchObject({ dataType: "file", headers: { "Content-Type": type, "x-hydroagent-csrf": "csrf", "x-hydroagent-native-origin": "capacitor://localhost" } });
    expect(await response.json()).toEqual({ path: "export" });
  });

  it("sends a complete multipart body with its matching boundary and Unicode filename", async () => {
    vi.stubGlobal("FileReader", TestFileReader);
    vi.mocked(CapacitorHttp.request).mockResolvedValue({ status: 403, headers: { "Content-Type": "application/json" }, data: '{"detail":"CSRF validation failed"}', url: "https://api.test" });
    const form = new FormData();
    form.append("scope", "project");
    form.append("file", new Blob([new Uint8Array([0, 255, 128])], { type: "application/octet-stream" }), "附件.bin");
    const response = await iosBinaryFetch("https://api.test/upload", { method: "POST", body: form }, new Headers({ "X-HydroAgent-CSRF": "csrf" }));
    const options = vi.mocked(CapacitorHttp.request).mock.calls[0][0];
    const boundary = options.headers!["Content-Type"].split("boundary=")[1];
    expect(boundary).toBeTruthy();
    const body = Uint8Array.from(atob(options.data), (char) => char.charCodeAt(0));
    const bodyText = new TextDecoder().decode(body);
    expect(bodyText).toContain(`--${boundary}`);
    expect(bodyText).toContain('filename="附件.bin"');
    expect(bodyText).toContain('name="scope"');
    expect([...body]).toContain(255);
    expect([...body]).toContain(128);
    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ detail: "CSRF validation failed" });
  });

  it("returns binary GET responses as a Blob", async () => {
    vi.mocked(CapacitorHttp.request).mockResolvedValue({ status: 200, headers: { "Content-Type": "image/png" }, data: btoa("png-bytes"), url: "https://api.test/image" });
    const response = await iosBinaryGet("https://api.test/image", new Headers({ "X-HydroAgent-Native-Origin": "capacitor://localhost" }));
    expect(vi.mocked(CapacitorHttp.request)).toHaveBeenCalledWith(expect.objectContaining({ method: "GET", responseType: "blob", connectTimeout: 15_000, readTimeout: 30_000 }));
    expect(await response.blob()).toEqual(new Blob(["png-bytes"], { type: "image/png" }));
  });
});
