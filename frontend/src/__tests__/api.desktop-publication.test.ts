import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RUNTIME_WRITE_TOKEN_HEADER } from "../product";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: false,
}));

let api: (typeof import("../api"))["api"];

beforeEach(async () => {
  vi.resetModules();
  ({ api } = await import("../api"));
});

afterEach(() => vi.unstubAllGlobals());

describe("Desktop publication settings transport", () => {
  it("uses Runtime routes and the write token for publication settings", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ token: "runtime-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ mode: "ip", base_url: "http://192.168.1.20" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.saveWebPublicationSettings({ mode: "ip", base_url: "http://192.168.1.20" });

    expect(fetchMock).toHaveBeenNthCalledWith(1, expect.stringMatching(/\/runtime\/request-token$/));
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toMatch(/\/publication-settings$/);
    expect(init).toMatchObject({ method: "PUT", body: JSON.stringify({ mode: "ip", base_url: "http://192.168.1.20" }) });
    expect(new Headers(init?.headers).get(RUNTIME_WRITE_TOKEN_HEADER)).toBe("runtime-token");
  });
});
