import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";

describe("api.send", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("rejects an outdated Runtime response instead of returning an incomplete message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ run: { id: "run-1" } }), { status: 200 })));

    await expect(api.send("conversation-1", "queued message")).rejects.toThrow("Restart the backend");
  });
});
