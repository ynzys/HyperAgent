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
    const catalog = { base_url: "http://127.0.0.1:1234/v1", models: ["qwen"], capabilities: [{ model_id: "qwen", context_window: null, source: "unknown" }] };
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(catalog), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.previewProfileModels({ name: "LocalLM", model: "", base_url: "http://127.0.0.1:1234/v1", api_key: "temporary-key" })).resolves.toEqual(catalog);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8765/model-profiles/models/preview",
      expect.objectContaining({ method: "POST" }),
    );
  });
});

describe("api.saveModelCapability", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("writes a capability against one saved profile and model", async () => {
    const capability = { model_id: "qwen", context_window: 32768, source: "manual" };
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(capability), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.saveModelCapability("profile-1", {
      model_id: "qwen",
      context_window: 32768,
    })).resolves.toEqual(capability);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8765/model-profiles/profile-1/model-capabilities",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ model_id: "qwen", context_window: 32768 }),
      }),
    );
  });
});

describe("api.contextSettings", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads and writes the global automatic compaction threshold", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ auto_compact_threshold: 0.85 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ auto_compact_threshold: 0.8 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.contextSettings()).resolves.toEqual({ auto_compact_threshold: 0.85 });
    await expect(api.saveContextSettings({ auto_compact_threshold: 0.8 })).resolves.toEqual({ auto_compact_threshold: 0.8 });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8765/context-settings", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8765/context-settings", expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({ auto_compact_threshold: 0.8 }),
    }));
  });
});

describe("api.contextUsage", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends the current draft to the per-chat context endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ estimated_prompt_tokens: 12400, context_window: 32000, usage_ratio: 0.3875, is_estimate: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.contextUsage("conversation-1", "Draft message")).resolves.toMatchObject({ estimated_prompt_tokens: 12400, context_window: 32000 });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8765/conversations/conversation-1/context-usage",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ draft: "Draft message" }) }),
    );
  });
});
