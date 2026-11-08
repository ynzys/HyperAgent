import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => {
  vi.resetModules();
  vi.doMock("../product", async (original) => ({ ...await original<object>(), IS_WEB_MODE: true }));
});
afterEach(() => { vi.unstubAllGlobals(); vi.doUnmock("../product"); vi.resetModules(); });

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe("shared Web and App CSRF recovery", () => {
  it.each(["catalog", "auth"])("refreshes a rotated token and retries the %s write once", async (kind) => {
    let seeds = 0;
    const writes: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/csrf")) return json({ csrf_token: ++seeds === 1 ? "old" : "new" });
      const token = new Headers(init?.headers).get("X-HydroAgent-CSRF")!;
      writes.push(token);
      return token === "old" ? json({ detail: "CSRF validation failed" }, 403) : json({ ok: true });
    }));
    const { api } = await import("../api");
    const result = kind === "catalog"
      ? await api.saveProjectPermissionPreset("p1", "controlled")
      : await api.webAuth.saveDefaultModel({ model_profile_id: "profile", model_id: "model" });
    expect(result).toEqual({ ok: true });
    expect(seeds).toBe(2);
    expect(writes).toEqual(["old", "new"]);
  });

  it("shares a single refresh between concurrent rejected writes", async () => {
    let seeds = 0;
    const writes: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/csrf")) return json({ csrf_token: ++seeds === 1 ? "old" : "new" });
      const token = new Headers(init?.headers).get("X-HydroAgent-CSRF")!;
      writes.push(token);
      return token === "old" ? json({ detail: "CSRF validation failed" }, 403) : json({ ok: true });
    }));
    const { api } = await import("../api");
    await Promise.all([api.saveProjectPermissionPreset("p1", "controlled"), api.saveProjectPermissionPreset("p2", "controlled")]);
    expect(seeds).toBe(2);
    expect(writes.filter((token) => token === "old")).toHaveLength(2);
    expect(writes.filter((token) => token === "new")).toHaveLength(2);
  });

  it("surfaces a persistent CSRF failure after one retry", async () => {
    let seeds = 0;
    let writes = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/auth/csrf")) return json({ csrf_token: `token-${++seeds}` });
      writes++;
      return json({ detail: "CSRF validation failed" }, 403);
    }));
    const { api } = await import("../api");
    await expect(api.saveProjectPermissionPreset("p1", "controlled")).rejects.toMatchObject({ status: 403, message: "CSRF validation failed" });
    expect(seeds).toBe(2);
    expect(writes).toBe(2);
  });

  it.each([401, 403, 500])("does not retry unrelated HTTP %s failures", async (status) => {
    let seeds = 0;
    let writes = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/auth/csrf")) return json({ csrf_token: `token-${++seeds}` });
      writes++;
      return json({ detail: "Access denied" }, status);
    }));
    const { api } = await import("../api");
    await expect(api.saveProjectPermissionPreset("p1", "controlled")).rejects.toMatchObject({ status });
    expect(seeds).toBe(1);
    expect(writes).toBe(1);
  });
});
