import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));
vi.mock("../ios-http", () => ({ iosBinaryFetch: vi.fn() }));

let api: (typeof import("../api"))["api"];

beforeEach(async () => {
  vi.resetModules();
  ({ api } = await import("../api"));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("Web attachment API", () => {
  it("requests a persistent server session when the mobile app signs in", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-mobile" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ account: { id: "mobile-account" } }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.webAuth.login("mobile-user", "password", true)).resolves.toMatchObject({ account: { id: "mobile-account" } });

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/auth/login`,
      expect.objectContaining({ credentials: "include", method: "POST", body: JSON.stringify({ login: "mobile-user", password: "password", remember_me: true }) }),
    );
  });

  it("routes iOS binary uploads and exports through the Capacitor bridge with auth headers", async () => {
    vi.stubEnv("VITE_HYPERAGENT_IOS_APP", "true");
    vi.resetModules();
    const iosHttp = await import("../ios-http");
    const freshApi = await import("../api");
    const nativeRequest = vi.mocked(iosHttp.iosBinaryFetch);
    nativeRequest.mockResolvedValue(new Response(JSON.stringify({
      id: "ios-file", original_name: "notes.txt", media_type: "text/plain", byte_size: 4,
      kind: "file", created_at: "2026-11-29T00:00:00Z",
    }), { status: 200 }));
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ csrf_token: "ios-csrf" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(freshApi.api.uploadFileAttachment("chat-1", new File(["test"], "notes.txt", { type: "text/plain" })))
      .resolves.toMatchObject({ id: "ios-file" });
    expect(nativeRequest).toHaveBeenCalledTimes(1);
    expect(nativeRequest.mock.calls[0][0]).toBe(`${window.location.origin}/api/web/v1/conversations/chat-1/attachments/files`);
    expect(nativeRequest.mock.calls[0][1]).toMatchObject({ method: "POST", body: expect.any(FormData) });
    expect(nativeRequest.mock.calls[0][2].get("X-HyperAgent-CSRF")).toBe("ios-csrf");
    expect(nativeRequest.mock.calls[0][2].get("X-HyperAgent-Native-Origin")).toBe("capacitor://localhost");

    nativeRequest.mockResolvedValueOnce(new Response(JSON.stringify({ path: "exports/result.md", name: "result.md" }), { status: 200 }));
    await expect(freshApi.api.saveMessageExport("project-1", "message-1", "md", new Blob(["hello"])))
      .resolves.toEqual({ path: "exports/result.md", name: "result.md" });
    expect(nativeRequest.mock.calls[1][0]).toBe(`${window.location.origin}/api/web/v1/projects/project-1/message-exports?message_id=message-1&file_kind=md`);
    expect(nativeRequest.mock.calls[1][1]).toMatchObject({ method: "PUT", body: expect.any(Blob) });
    expect(nativeRequest.mock.calls[1][2].get("X-HyperAgent-CSRF")).toBe("ios-csrf");
    expect(nativeRequest.mock.calls[1][2].get("X-HyperAgent-Native-Origin")).toBe("capacitor://localhost");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("marks iOS native session requests for the backend when Origin is unavailable", async () => {
    vi.stubEnv("VITE_HYPERAGENT_IOS_APP", "true");
    vi.resetModules();
    ({ api } = await import("../api"));

    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "ios-csrf" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ account: { id: "ios-account" } }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.webAuth.login("ios-user", "password")).resolves.toMatchObject({ account: { id: "ios-account" } });

    expect(new Headers(fetchMock.mock.calls[0][1].headers).get("X-HyperAgent-Native-Origin")).toBe("capacitor://localhost");
    expect(new Headers(fetchMock.mock.calls[1][1].headers).get("X-HyperAgent-Native-Origin")).toBe("capacitor://localhost");
  });

  it("routes administrator context settings through the Web catalog", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ auto_compact_threshold: 0.85, office_document_max_size_mib: 100 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-context" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ auto_compact_threshold: 0.8, office_document_max_size_mib: 72 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.contextSettings()).resolves.toEqual({ auto_compact_threshold: 0.85, office_document_max_size_mib: 100 });
    await expect(api.saveContextSettings({ auto_compact_threshold: 0.8, office_document_max_size_mib: 72 })).resolves.toEqual({ auto_compact_threshold: 0.8, office_document_max_size_mib: 72 });

    expect(fetchMock).toHaveBeenNthCalledWith(1, `${window.location.origin}/api/web/v1/context-settings`, expect.objectContaining({ credentials: "include" }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, `${window.location.origin}/api/web/v1/context-settings`, expect.objectContaining({ method: "PUT", credentials: "include", body: JSON.stringify({ auto_compact_threshold: 0.8, office_document_max_size_mib: 72 }) }));
    expect(new Headers(fetchMock.mock.calls[2][1].headers).get("X-HyperAgent-CSRF")).toBe("csrf-context");
  });

  it("lists, creates, and revokes account access Keys through the CSRF protected Web catalog", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [] }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-create-key" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_key: "ha.key.secret", item: { id: "key" } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ item: { id: "key", scopes: ["runs:read"] } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ item: { id: "key", status: "revoked" } }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.webAuth.accessKeys()).resolves.toEqual({ items: [] });
    await expect(api.webAuth.createAccessKey({ name: "CI", password: "password", scopes: ["runs:create"], expires_in_days: 30 })).resolves.toMatchObject({ access_key: "ha.key.secret" });
    await expect(api.webAuth.updateAccessKey("key/1", { password: "password", scopes: ["runs:read"] })).resolves.toMatchObject({ item: { scopes: ["runs:read"] } });
    await expect(api.webAuth.revokeAccessKey("key/1")).resolves.toMatchObject({ item: { status: "revoked" } });

    expect(fetchMock).toHaveBeenNthCalledWith(1, `${window.location.origin}/api/web/v1/me/access-keys`, expect.objectContaining({ credentials: "include" }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, `${window.location.origin}/api/web/v1/me/access-keys`, expect.objectContaining({ method: "POST", credentials: "include" }));
    expect(fetchMock.mock.calls[2][1]?.headers).toBeInstanceOf(Headers);
    expect((fetchMock.mock.calls[2][1]?.headers as Headers).get("X-HyperAgent-CSRF")).toBe("csrf-create-key");
    expect(fetchMock).toHaveBeenNthCalledWith(4, `${window.location.origin}/api/web/v1/me/access-keys/key%2F1`, expect.objectContaining({ method: "PUT", credentials: "include", body: JSON.stringify({ password: "password", scopes: ["runs:read"] }) }));
    expect((fetchMock.mock.calls[3][1]?.headers as Headers).get("X-HyperAgent-CSRF")).toBe("csrf-create-key");
    expect(fetchMock).toHaveBeenNthCalledWith(5, `${window.location.origin}/api/web/v1/me/access-keys/key%2F1/revoke`, expect.objectContaining({ method: "POST", credentials: "include" }));
  });

  it("routes manual compaction and approval decisions through CSRF protected Web APIs", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-compact" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ compacted: true, summarized_message_count: 4 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ approval: {}, run: {} }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ approval: {}, run: {} }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.compactConversation("chat/1")).resolves.toEqual({ compacted: true, summarized_message_count: 4 });
    await expect(api.decideApproval("approval/1", "approve")).resolves.toEqual({ approval: {}, run: {} });
    await expect(api.decideApproval("approval/2", "approve", true)).resolves.toEqual({ approval: {}, run: {} });

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/conversations/chat%2F1/compact`,
      expect.objectContaining({ credentials: "include", method: "POST" }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(3,
      `${window.location.origin}/api/web/v1/approvals/approval%2F1/decision`,
      expect.objectContaining({ credentials: "include", method: "POST", body: JSON.stringify({ decision: "approve" }) }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(4,
      `${window.location.origin}/api/web/v1/approvals/approval%2F2/decision`,
      expect.objectContaining({ credentials: "include", method: "POST", body: JSON.stringify({ decision: "approve", full_access_for_run: true }) }),
    );
    expect(new Headers((fetchMock.mock.calls[2][1] as RequestInit).headers).get("X-HyperAgent-CSRF")).toBe("csrf-compact");
  });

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
    expect(new Headers(init.headers).get("X-HyperAgent-CSRF")).toBe("csrf-token");
    expect(new Headers(init.headers).has("Content-Type")).toBe(false);
  });

  it("copies an attachment into its project through the CSRF protected Web catalog", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-copy" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ path: "photo.png", revision: "1:68" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.copyAttachmentToProject("project/1", "chat/1", "attachment/1", "photo.png", "image/png"))
      .resolves.toEqual({ path: "photo.png", revision: "1:68" });

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/projects/project%2F1/resources/from-attachment`,
      expect.objectContaining({
        credentials: "include",
        method: "POST",
        body: JSON.stringify({ conversation_id: "chat/1", attachment_id: "attachment/1" }),
      }),
    );
    expect(new Headers((fetchMock.mock.calls[1][1] as RequestInit).headers).get("X-HyperAgent-CSRF")).toBe("csrf-copy");
  });

  it("uses the owner-scoped Blob URL for Web previews", () => {
    expect(api.attachmentBlobUrl("attachment/1")).toBe(
      `${window.location.origin}/api/web/v1/attachments/attachment%2F1/blob`,
    );
  });

  it("uploads Skills and Agents as authenticated ZIP archives", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-archive" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ name: "skill", scope: "global" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ name: "agent", scope: "project" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const skillFile = new File(["skill"], "skill.zip", { type: "application/zip" });
    const agentFile = new File(["agent"], "agent.zip", { type: "application/zip" });

    await expect(api.uploadSkillArchive({ scope: "global", file: skillFile })).resolves.toMatchObject({ name: "skill" });
    await expect(api.uploadAgentArchive({ scope: "project", file: agentFile, project_id: "project/1" })).resolves.toMatchObject({ name: "agent" });

    expect(fetchMock).toHaveBeenNthCalledWith(2, `${window.location.origin}/api/web/v1/admin/catalog/skills/install-upload`, expect.objectContaining({ method: "POST", body: expect.any(FormData), credentials: "include" }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, `${window.location.origin}/api/web/v1/admin/catalog/agents/install-upload`, expect.objectContaining({ method: "POST", body: expect.any(FormData), credentials: "include" }));
    for (const [, init] of fetchMock.mock.calls.filter((_, index) => index === 1 || index === 2)) {
      expect(new Headers(init.headers).has("Content-Type")).toBe(false);
      expect(new Headers(init.headers).has("X-HyperAgent-CSRF")).toBe(true);
    }
  });

  it("uses a separate safe inline URL for Web attachment previews", () => {
    expect(api.attachmentPreviewUrl("attachment/1")).toBe(
      `${window.location.origin}/api/web/v1/attachments/attachment%2F1/preview`,
    );
  });

  it("does not fall back to desktop-only filesystem and process streams in Web mode", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const streams: Array<{ url: string; options?: EventSourceInit; onopen?: (() => void) | null; onerror?: (() => void) | null; onmessage: ((event: MessageEvent) => void) | null; close: ReturnType<typeof vi.fn> }> = [];
    vi.stubGlobal("EventSource", class {
      onerror: (() => void) | null = null;
      onmessage: ((event: MessageEvent) => void) | null = null;
      onopen: (() => void) | null = null;
      close = vi.fn();
      constructor(public url: string, public options?: EventSourceInit) { streams.push(this); }
    });

    await expect(api.chooseProjectFolder()).rejects.toThrow("local project folders");
    expect(api.localPreviewUrl("C:/workspace/report.html")).toBe("");
    const onRuntimeEvent = vi.fn();
    const runtimeStream = api.runtimeEvents(onRuntimeEvent);
    expect(streams[0].url).toBe(`${window.location.origin}/api/web/v1/events`);
    expect(streams[0].options).toEqual({ withCredentials: true });
    streams[0].onopen?.();
    expect(onRuntimeEvent).toHaveBeenCalledWith({ kind: "workspace.sync" });
    streams[0].onerror?.();
    expect(onRuntimeEvent).toHaveBeenCalledTimes(2);
    expect(onRuntimeEvent).toHaveBeenLastCalledWith({ kind: "workspace.sync" });
    streams[0].onmessage?.({ data: JSON.stringify({ kind: "run.finished", conversation_id: "chat-1", status: "succeeded" }) } as MessageEvent);
    expect(onRuntimeEvent).toHaveBeenCalledWith(expect.objectContaining({ kind: "run.finished", conversation_id: "chat-1" }));
    streams[0].onmessage?.({ data: JSON.stringify({ kind: "billing.updated" }) } as MessageEvent);
    expect(onRuntimeEvent).toHaveBeenCalledWith({ kind: "billing.updated" });
    runtimeStream.close();
    expect(streams[0].close).toHaveBeenCalledOnce();
    await expect(api.imBindingsMany(["chat-1"])).resolves.toEqual([]);
    expect(api.imEvents(() => undefined)).toEqual({ close: expect.any(Function) });
    expect(fetchMock).not.toHaveBeenCalled();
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
    expect(new Headers(init.headers).get("X-HyperAgent-CSRF")).toBe("csrf-token");
  });

  it("routes project and conversation lifecycle actions through owner-scoped Web APIs", async () => {
    const project = { id: "project/1", display_name: "Project", archived: true, removed: false, created_at: null, last_opened_at: null };
    const conversation = { id: "chat-1", project_id: "project-1", title: "Renamed", lifecycle_state: "active", updated_at: null, active_run_status: null };
    const fetchMock = vi.fn();
    for (const body of [
      { csrf_token: "csrf-1" }, project, conversation, [conversation],
    ]) fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(body), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.archiveProject("project/1")).resolves.toMatchObject({ id: "project/1", archived: true });
    await expect(api.renameConversation("chat/1", "Renamed")).resolves.toMatchObject({ id: "chat-1", title: "Renamed" });
    await expect(api.reorderConversations("project/1", "active", ["chat-1"])).resolves.toMatchObject([{ id: "chat-1" }]);

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/projects/project%2F1/archive`,
      expect.objectContaining({ credentials: "include", method: "POST" }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(3,
      `${window.location.origin}/api/web/v1/conversations/chat%2F1`,
      expect.objectContaining({ credentials: "include", method: "PATCH" }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(4,
      `${window.location.origin}/api/web/v1/projects/project%2F1/conversations/order`,
      expect.objectContaining({ credentials: "include", method: "PUT" }),
    );
  });

  it("persists project ordering through the account-scoped Web catalog", async () => {
    const projects = [
      { id: "project-b", display_name: "B", archived: false, removed: false, created_at: null, last_opened_at: null },
      { id: "project-a", display_name: "A", archived: false, removed: false, created_at: null, last_opened_at: null },
    ];
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-order" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(projects), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.reorderProjects("active", ["project-b", "project-a"]))
      .resolves.toMatchObject([{ id: "project-b" }, { id: "project-a" }]);
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/projects/order`,
      expect.objectContaining({ credentials: "include", method: "PUT" }),
    );
    const init = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(init.headers).get("X-HyperAgent-CSRF")).toBe("csrf-order");
    expect(JSON.parse(String(init.body))).toEqual({ state: "active", project_ids: ["project-b", "project-a"] });
  });

  it("saves, renames, and deletes project resources through the Web catalog", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-save" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ path: "notes.md", revision: "2:12" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ path: "renamed.md", name: "renamed.md", kind: "file" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.saveResourceContent("project/1", "notes.md", "updated", "1:7"))
      .resolves.toEqual({ path: "notes.md", revision: "2:12" });
    await expect(api.renameResource("project/1", "notes.md", "renamed.md"))
      .resolves.toMatchObject({ path: "renamed.md" });
    await expect(api.deleteResource("project/1", "renamed.md")).resolves.toEqual({ ok: true });

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      `${window.location.origin}/api/web/v1/projects/project%2F1/resources/content`,
      expect.objectContaining({ credentials: "include", method: "PUT" }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(3,
      `${window.location.origin}/api/web/v1/projects/project%2F1/resources/rename`,
      expect.objectContaining({ credentials: "include", method: "POST" }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(4,
      `${window.location.origin}/api/web/v1/projects/project%2F1/resources?path=renamed.md`,
      expect.objectContaining({ credentials: "include", method: "DELETE" }),
    );
  });
});
