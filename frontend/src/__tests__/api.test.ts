import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";

describe("api.send", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("rejects an outdated Runtime response instead of returning an incomplete message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ run: { id: "run-1" } }), { status: 200 })));

    await expect(api.send("conversation-1", "queued message")).rejects.toThrow("Restart the backend");
  });
});

describe("api.previewProfileModels", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uses the unsaved-connection discovery endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ base_url: "http://127.0.0.1:1234/v1", models: ["qwen"] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.previewProfileModels({ name: "LocalLM", model: "", base_url: "http://127.0.0.1:1234/v1", api_key: "temporary-key" })).resolves.toEqual({ base_url: "http://127.0.0.1:1234/v1", models: ["qwen"] });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8765/model-profiles/models/preview",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
