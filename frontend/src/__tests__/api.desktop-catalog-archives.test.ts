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

describe("Desktop resource archive API", () => {
  it("uploads Skill and Agent ZIP files through the desktop runtime", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ token: "runtime-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ name: "skill", scope: "project" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ name: "agent", scope: "project" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const skillFile = new File(["skill"], "skill.zip", { type: "application/zip" });
    const agentFile = new File(["agent"], "agent.zip", { type: "application/zip" });
    await expect(api.uploadSkillArchive({ scope: "project", file: skillFile, project_id: "project-1" }))
      .resolves.toMatchObject({ name: "skill" });
    await expect(api.uploadAgentArchive({ scope: "project", file: agentFile, project_id: "project-1" }))
      .resolves.toMatchObject({ name: "agent" });

    expect(fetchMock).toHaveBeenNthCalledWith(1, expect.stringContaining("/runtime/request-token"));
    expect(fetchMock).toHaveBeenNthCalledWith(2, expect.stringContaining("/skills/install/upload"), expect.objectContaining({ method: "POST", body: expect.any(FormData) }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, expect.stringContaining("/agents/install/upload"), expect.objectContaining({ method: "POST", body: expect.any(FormData) }));
    for (const [, init] of fetchMock.mock.calls.slice(1)) {
      const headers = new Headers(init?.headers);
      expect(headers.get(RUNTIME_WRITE_TOKEN_HEADER)).toBe("runtime-token");
      expect(headers.has("Content-Type")).toBe(false);
    }
  });
});
