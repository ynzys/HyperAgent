import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

let api: (typeof import("../api"))["api"];

beforeEach(async () => {
  vi.resetModules();
  ({ api } = await import("../api"));
});

afterEach(() => vi.unstubAllGlobals());

describe("Web attachment API", () => {
  it("uploads multipart content through the session API with CSRF and cookies", async () => {
    const attachment = {
      id: "attachment-1",
      original_name: "pixel.png",
      media_type: "image/png",
      byte_size: 68,
      kind: "image",
      width: 4,
      height: 3,
      created_at: "2026-10-30T00:00:00Z",
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(attachment), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const uploaded = await api.uploadImageAttachment("chat/1", new File(["image"], "pixel.png", { type: "image/png" }));

    expect(uploaded).toMatchObject(attachment);
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/conversations/chat%2F1/attachments/images`,
      expect.objectContaining({ credentials: "include", method: "POST", body: expect.any(FormData) }),
    );
    const init = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(init.headers).get("X-HydroAgent-CSRF")).toBe("csrf-token");
    expect(new Headers(init.headers).has("Content-Type")).toBe(false);
  });

  it("uses the owner-scoped Blob URL for Web previews", () => {
    expect(api.attachmentBlobUrl("attachment/1")).toBe(
      `${window.location.origin}/api/web/v1/attachments/attachment%2F1/blob`,
    );
  });

  it("deletes attachment drafts through the session API", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.deleteImageAttachment("chat/1", "attachment/1")).resolves.toEqual({ ok: true });
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/conversations/chat%2F1/attachments/attachment%2F1`,
      expect.objectContaining({ credentials: "include", method: "DELETE" }),
    );
    const init = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(init.headers).get("X-HydroAgent-CSRF")).toBe("csrf-token");
  });
});
