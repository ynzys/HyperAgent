import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.doUnmock("../product");
  vi.resetModules();
});

describe("web run transport", () => {
  it("preserves persisted process event counts in completed Web conversation details", async () => {
    vi.resetModules();
    vi.doMock("../product", async (importOriginal) => ({
      ...(await importOriginal<typeof import("../product")>()),
      IS_WEB_MODE: true,
    }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/web/v1/auth/csrf")) return new Response(JSON.stringify({ csrf_token: "csrf" }));
      return new Response(JSON.stringify({
        conversation: { id: "chat-1", project_id: "project-1", title: "Chat", lifecycle_state: "active" },
        messages: [],
        runs: [{
          id: "run-1", trigger_message_id: "message-1", sequence: 1, status: "completed", side_effect_event_count: 4,
          capability_summary: {
            version: "run_capability_summary.v1", snapshot_version: "capability_snapshot.v1", snapshot_revision: 2,
            tool_runtime_version: "native-v1", execution_backend: "filesystem", model_id: "model-a",
            model_context_window: 32768, model_capability_source: "manual", permission_preset: "controlled",
            approval_required: true, tool_permissions: [{ id: "workspace.read", decision: "interrupt" }],
          },
        }],
        approvals: [],
        artifacts: [],
        queued_input_drafts: [{
          id: "draft-1",
          conversation_id: "chat-1",
          payload: { content: "Save this for later", capability_refs: [], attachment_ids: [], use_model_default: false },
          attachments: [],
          created_at: "2026-12-17T10:00:00Z",
        }],
      }));
    }));

    const { api } = await import("../api");
    const detail = await api.conversation("chat-1");

    expect(detail.runs[0].side_effect_event_count).toBe(4);
    expect(detail.runs[0].capability_summary?.model_id).toBe("model-a");
    expect(detail.runs[0].capability_summary?.permission_preset).toBe("controlled");
    expect(detail.queued_input_drafts).toHaveLength(1);
    expect(detail.queued_input_drafts?.[0].payload.content).toBe("Save this for later");
  });

  it("uses authenticated Web API routes for run events, event logs, and cancellation", async () => {
    vi.resetModules();
    vi.doMock("../product", async (importOriginal) => ({
      ...(await importOriginal<typeof import("../product")>()),
      IS_WEB_MODE: true,
    }));

    const urls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      urls.push(url);
      if (url.endsWith("/api/web/v1/auth/csrf")) {
        return new Response(JSON.stringify({ csrf_token: "csrf" }));
      }
      return new Response(JSON.stringify({ events: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);
    let sourceUrl = "";
    let sourceOptions: EventSourceInit | undefined;
    class FakeEventSource {
      readyState = EventSource.CONNECTING;
      constructor(url: string, options?: EventSourceInit) { sourceUrl = url; sourceOptions = options; }
      addEventListener() {}
      close() {}
    }
    vi.stubGlobal("EventSource", FakeEventSource);

    const { api } = await import("../api");
    const stream = api.events("run/1", () => {});
    await api.runEventLog("run/1");
    await api.cancel("run/1");
    await api.projectPermissionPolicy("project/1");
    await api.saveProjectPermissionPreset("project/1", "controlled");
    stream.close();

    expect(sourceUrl).toContain("/api/web/v1/runs/run%2F1/events");
    expect(sourceOptions).toEqual({ withCredentials: true });
    expect(urls.some((url) => url.includes("/api/web/v1/runs/run%2F1/event-log"))).toBe(true);
    expect(urls.some((url) => url.includes("/api/web/v1/runs/run%2F1/cancel"))).toBe(true);
    expect(urls.some((url) => url.includes("/api/web/v1/projects/project%2F1/permission-policy"))).toBe(true);
    expect(urls.filter((url) => url.includes("/runs/run%2F1/")).every((url) => url.includes("/api/web/v1/runs/"))).toBe(true);
  });

  it("reuses one CSRF token across concurrent writes", async () => {
    vi.resetModules();
    vi.doMock("../product", async (importOriginal) => ({
      ...(await importOriginal<typeof import("../product")>()),
      IS_WEB_MODE: true,
    }));

    const csrfToken = "stable-csrf-token";
    const writeHeaders: Array<Headers> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/web/v1/auth/csrf")) {
        return new Response(JSON.stringify({ csrf_token: csrfToken }));
      }
      if (init?.method === "POST") writeHeaders.push(new Headers(init.headers));
      if (url.endsWith("/messages")) {
        return new Response(JSON.stringify({
          message: { id: "message-1" },
          run: { id: "run-1" },
          queued: false,
        }));
      }
      return new Response(JSON.stringify({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { api } = await import("../api");
    await Promise.all([
      api.send("conversation-1", "Mobile PoC SSE check"),
      api.contextUsage("conversation-1", "Mobile PoC SSE check"),
    ]);

    expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/api/web/v1/auth/csrf"))).toHaveLength(1);
    expect(writeHeaders).toHaveLength(2);
    expect(writeHeaders.map((headers) => headers.get("X-HyperAgent-CSRF"))).toEqual([csrfToken, csrfToken]);
  });
});
