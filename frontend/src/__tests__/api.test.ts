import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { invoke } from "@tauri-apps/api/core";
import { RUNTIME_WRITE_TOKEN_HEADER, viteEnvName } from "../product";
import { ADMIN_ACTION_FEEDBACK_EVENT } from "../api";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));

let api: (typeof import("../api"))["api"];

const runtimeToken = "test-runtime-token";
const project = { id: "project-1", canonical_path: "C:/workspace/smoke", display_name: "smoke", trust_state: "trusted", archived: false, removed: false };
const conversation = { id: "conversation-1", project_id: project.id, title: "Existing chat", lifecycle_state: "active" as const, updated_at: "2026-08-07T00:00:00Z" };
const message = { id: "message-1", run_id: "run-1", role: "user" as const, content: "", state: "complete", created_at: "2026-08-07T00:00:00Z" };
const run = { id: "run-1", trigger_message_id: message.id, status: "completed", sequence: 1, side_effect_event_count: 0 };

function runtimeTokenResponse() {
  return new Response(JSON.stringify({ token: runtimeToken }), { status: 200 });
}

function expectRuntimeToken(init: RequestInit | undefined) {
  expect(new Headers(init?.headers).get(RUNTIME_WRITE_TOKEN_HEADER)).toBe(runtimeToken);
}

beforeEach(async () => {
  vi.resetModules();
  ({ api } = await import("../api"));
});

describe("api.send", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("rejects an outdated Runtime response instead of returning an incomplete message", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ run: { id: "run-1" } }), { status: 200 })));

    await expect(api.send("conversation-1", "queued message")).rejects.toThrow("Restart the backend");
  });

  it("sends an empty capability selection for an ordinary chat", async () => {
    const sendResult = { message: { id: "message-1" }, run: { id: "run-1" }, queued: false };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(sendResult), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.send("conversation-1", "Read the project");
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/messages",
      expect.objectContaining({ body: JSON.stringify({ content: "Read the project", capability_refs: [], attachment_ids: [] }) }),
    );
  });

  it("sends the explicitly selected MCP capability references", async () => {
    const sendResult = { message: { id: "message-1" }, run: { id: "run-1" }, queued: false };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(sendResult), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.send("conversation-1", "List published pages", ["mcp:global:publisher"]);

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/messages",
      expect.objectContaining({ body: JSON.stringify({ content: "List published pages", capability_refs: ["mcp:global:publisher"], attachment_ids: [] }) }),
    );
  });

  it("sends selected image attachment IDs with the message", async () => {
    const sendResult = { message: { id: "message-1" }, run: { id: "run-1" }, queued: false };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(sendResult), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.send("conversation-1", "Describe this", [], ["attachment-1"]);

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/messages",
      expect.objectContaining({ body: JSON.stringify({ content: "Describe this", capability_refs: [], attachment_ids: ["attachment-1"] }) }),
    );
  });

  it("sends an explicit reasoning level only when selected for this run", async () => {
    const sendResult = { message: { id: "message-1" }, run: { id: "run-1" }, queued: false };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(sendResult), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.send("conversation-1", "Use low effort", [], [], undefined, undefined, "low");

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/messages",
      expect.objectContaining({ body: JSON.stringify({ content: "Use low effort", capability_refs: [], attachment_ids: [], reasoning_level: "low" }) }),
    );
  });

  it("marks API default explicitly so the server ignores saved model levels", async () => {
    const sendResult = { message: { id: "message-1" }, run: { id: "run-1" }, queued: false };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(sendResult), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.send("conversation-1", "Use the endpoint default", [], [], undefined, undefined, undefined, true);

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/messages",
      expect.objectContaining({ body: JSON.stringify({ content: "Use the endpoint default", capability_refs: [], attachment_ids: [], use_model_default: true }) }),
    );
  });
});

describe("IM binding APIs", () => {
  afterEach(() => vi.unstubAllGlobals());

  const endpoint = {
    provider: "feishu",
    channel_id: "bot-local",
    subject_type: "group",
    subject_id: "room-1",
    display_name: "Product room",
  };

  it("validates locally discovered endpoint ownership and location", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ endpoints: [{
      endpoint_key: JSON.stringify(["feishu", "bot-local", "group", "room-1"]),
      endpoint,
      binding: null,
      binding_conversation_title: null,
      join_error: null,
    }] }), { status: 200 })));

    await expect(api.imEndpoints()).resolves.toMatchObject({
      endpoints: [{ endpoint, binding: null, binding_conversation_title: null, join_error: null }],
    });
  });

  it("uses the local write token when it binds a discovered endpoint", async () => {
    const snapshot = {
      conversation_id: "conversation-1",
      revision: 2,
      bindings: [{
        endpoint,
        conversation_id: "conversation-1",
        generation: 1,
        state: "active",
        bound_at: "2026-09-23T00:00:00Z",
      }],
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ snapshot, join_status: "delivered", error: null }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.bindImEndpoint("conversation-1", JSON.stringify(["feishu", "bot-local", "group", "room-1"])))
      .resolves.toMatchObject({ snapshot, join_status: "delivered" });

    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/im/conversations/conversation-1/bindings",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ endpoint_key: JSON.stringify(["feishu", "bot-local", "group", "room-1"]) }) }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });

  it("accepts an in-progress IM delivery receipt", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ deliveries: [{
      conversation_id: "conversation-1",
      endpoint_key: JSON.stringify(["feishu", "bot-local", "group", "room-1"]),
      generation: 1,
      kind: "assistant_delta",
      status: "pending",
      error: null,
      created_at: "2026-09-23T00:00:00Z",
    }] }), { status: 200 })));

    await expect(api.imRunDeliveries("run-1")).resolves.toMatchObject({
      deliveries: [{ status: "pending" }],
    });
  });
});

describe("desktop Runtime startup", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(invoke).mockReset();
  });

  beforeEach(() => {
    vi.stubGlobal("__TAURI_INTERNALS__", {});
    vi.mocked(invoke).mockResolvedValue("C:/Users/test/.hyperagent-dev");
  });

  it("accepts a healthy Runtime only when it uses the expected data directory", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
      ok: true,
      data_root: "c:\\users\\test\\.hyperagent-dev\\",
      schema_version: 64,
    }), { status: 200 })));

    await api.waitForRuntime(500);

    expect(invoke).toHaveBeenCalledWith("expected_runtime_data_root");
  });

  it("rejects a healthy Runtime that serves another data directory", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
      ok: true,
      data_root: "C:/Users/test/.hyperagent",
      schema_version: 64,
    }), { status: 200 })));

    await expect(api.waitForRuntime(500)).rejects.toThrow("Runtime data directory mismatch");
  });

  it("surfaces the sidecar startup error instead of waiting for the timeout", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")));
    vi.mocked(invoke)
      .mockResolvedValueOnce("C:/Users/test/.hyperagent-dev")
      .mockResolvedValueOnce("RuntimeError: Foundation database schema version 64 is newer than this Runtime supports (62)");

    await expect(api.waitForRuntime(5_000)).rejects.toThrow("schema version 64 is newer than this Runtime supports (62)");
  });
});

describe("api response validation", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("rejects malformed project list responses before updating UI state", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify([{ id: "project-1" }]), { status: 200 })));

    await expect(api.projects()).rejects.toThrow("invalid project list response");
  });

  it("validates project resource metadata before routing a chat path", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ name: "notes.md", path: "notes.md", kind: "other" }), { status: 200 })));

    await expect(api.resourceMetadata(project.id, "notes.md")).rejects.toThrow("invalid project resource response");
  });

  it("rejects malformed chat detail responses before updating UI state", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        conversation,
        messages: [message],
        runs: [{ ...run, sequence: "1" }],
        approvals: [],
        artifacts: [],
      }), { status: 200 })));

    await expect(api.conversation(conversation.id)).rejects.toThrow("invalid chat detail runs item 1");
  });

  it("consumes the public run capability summary without exposing internal snapshots", async () => {
    const capabilitySummary = {
      version: "run_capability_summary.v1",
      snapshot_version: "capability_snapshot.v1",
      snapshot_revision: 2,
      tool_runtime_version: "native-v1",
      execution_backend: "filesystem",
      model_id: "qwen",
      model_context_window: 32768,
      model_capability_source: "manual",
      permission_preset: "controlled",
      approval_required: true,
      tool_permissions: [
        { id: "workspace.read", decision: "interrupt" },
        { id: "workspace.write", decision: "interrupt" },
      ],
    };
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        conversation,
        messages: [{ ...message, queue_state: "pending", source: {
          provider: "feishu",
          subject_type: "group",
          subject_id: "oc_room",
          display_name: "Feishu · Alice",
          sender_id: "ou_alice",
          sender_name: "Alice",
        } }],
        runs: [{
          ...run,
          side_effect_event_count: 2,
          capability_summary: capabilitySummary,
          capability_snapshot: { internal: true },
          permission_policy: { filesystem_read: "allow" },
        }],
        approvals: [],
        artifacts: [],
      }), { status: 200 })));

    const detail = await api.conversation(conversation.id);

    expect(detail.runs[0].capability_summary).toEqual(capabilitySummary);
    expect(detail.runs[0].side_effect_event_count).toBe(2);
    expect(detail.messages[0].source?.sender_name).toBe("Alice");
    expect(detail.messages[0].queue_state).toBe("pending");
    expect("capability_snapshot" in detail.runs[0]).toBe(false);
    expect("permission_policy" in detail.runs[0]).toBe(false);
  });

  it("uses structured Runtime error details without leaking object strings into notices", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({
        detail: { code: "conversation_unavailable", detail: "Archived conversations cannot start a Run" },
      }), { status: 409 })));

    await expect(api.send(conversation.id, "hello")).rejects.toThrow("Archived conversations cannot start a Run");
  });

  it("falls back to a structured Runtime error code when no detail text is provided", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: "run_not_found" } }), { status: 404, statusText: "Not Found" })));

    await expect(api.conversation(conversation.id)).rejects.toThrow("run_not_found");
  });
});

describe("api IM status events", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reconciles on reconnect, sequence gaps, and backend instance changes", () => {
    let source: { onopen: (() => void) | null; onerror: (() => void) | null; onmessage: ((event: MessageEvent) => void) | null; close: ReturnType<typeof vi.fn> } | null = null;
    class MockEventSource {
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onmessage: ((event: MessageEvent) => void) | null = null;
      close = vi.fn();
      constructor() { source = this; }
    }
    vi.stubGlobal("EventSource", MockEventSource);
    const received: unknown[] = [];
    const stream = api.imEvents((event) => received.push(event));
    const current = source!;
    current.onopen?.();
    const dispatch = (sequence: number, instance_id = "instance-a") => current.onmessage?.({
      data: JSON.stringify({
        sequence,
        instance_id,
        kind: "im.bindings.changed",
        conversation_id: "conversation-1",
        snapshot: { conversation_id: "conversation-1", revision: sequence, bindings: [] },
      }),
    } as MessageEvent);
    dispatch(1);
    dispatch(3);
    dispatch(4, "instance-b");

    expect(received).toEqual([null, expect.objectContaining({ sequence: 1 }), null, expect.objectContaining({ sequence: 3 }), null, expect.objectContaining({ sequence: 4 })]);
    stream.close();
    expect(current.close).toHaveBeenCalledOnce();
  });
});

describe("api.previewProfileModels", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uses the unsaved-connection discovery endpoint", async () => {
    const catalog = { base_url: "http://127.0.0.1:1234/v1", models: ["qwen"], capabilities: [{ model_id: "qwen", context_window: null, source: "unknown" }] };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(catalog), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.previewProfileModels({ name: "LocalLM", model: "", base_url: "http://127.0.0.1:1234/v1", api_key: "temporary-key" })).resolves.toEqual(catalog);
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/model-profiles/models/preview",
      expect.objectContaining({ method: "POST" }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.saveModelCapability", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("writes a capability against one saved profile and model", async () => {
    const capability = { model_id: "qwen", context_window: 32768, vision_input: true, source: "manual", vision_state: "supported" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(capability), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.saveModelCapability("profile-1", {
      model_id: "qwen",
      context_window: 32768,
      vision_state: "supported",
    })).resolves.toEqual(capability);
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/model-profiles/profile-1/model-capabilities",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ model_id: "qwen", context_window: 32768, vision_state: "supported" }),
      }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.deleteModelCapability", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("removes one model and URL-encodes the model ID", async () => {
    const catalog = { base_url: "http://127.0.0.1:1234/v1", models: ["gpt-4o"], capabilities: [] };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(catalog), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.deleteModelCapability("profile-1", "meta-llama/Llama-3")).resolves.toEqual(catalog);
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/model-profiles/profile-1/model-capabilities?model_id=meta-llama%2FLlama-3",
      expect.objectContaining({ method: "DELETE" }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.contextSettings", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads and writes the global automatic compaction threshold", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ auto_compact_threshold: 0.85, office_document_max_size_mib: 100 }), { status: 200 }))
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ auto_compact_threshold: 0.8, office_document_max_size_mib: 64 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.contextSettings()).resolves.toEqual({ auto_compact_threshold: 0.85, office_document_max_size_mib: 100 });
    await expect(api.saveContextSettings({ auto_compact_threshold: 0.8, office_document_max_size_mib: 64 })).resolves.toEqual({ auto_compact_threshold: 0.8, office_document_max_size_mib: 64 });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/context-settings", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8865/context-settings", expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({ auto_compact_threshold: 0.8, office_document_max_size_mib: 64 }),
    }));
    expectRuntimeToken(fetchMock.mock.calls[2][1]);
  });
});

describe("api.applicationSettings", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads and writes the global default Web address", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ default_web_url: "https://www.baidu.com" }), { status: 200 }))
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ default_web_url: "https://example.com" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.applicationSettings()).resolves.toEqual({ default_web_url: "https://www.baidu.com" });
    await expect(api.saveApplicationSettings({ default_web_url: "https://example.com" })).resolves.toEqual({ default_web_url: "https://example.com" });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/application-settings", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8865/application-settings", expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({ default_web_url: "https://example.com" }),
    }));
    expectRuntimeToken(fetchMock.mock.calls[2][1]);
  });
});

describe("api.saveProjectPermissionPreset", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("writes only the selected permission level, not native policy fields", async () => {
    const savedPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "allow",
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(savedPolicy), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.saveProjectPermissionPreset("project-1", "full_access")).resolves.toEqual(savedPolicy);
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/projects/project-1/permission-policy",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ preset: "full_access" }),
      }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.contextUsage", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends the current draft to the per-chat context endpoint", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ estimated_prompt_tokens: 12400, context_window: 32000, usage_ratio: 0.3875, is_estimate: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.contextUsage("conversation-1", "Draft message")).resolves.toMatchObject({ estimated_prompt_tokens: 12400, context_window: 32000 });
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/context-usage",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ draft: "Draft message" }) }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.compactConversation", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("posts a manual compaction request for the selected chat", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ compacted: true, summarized_message_count: 12 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.compactConversation("conversation-1")).resolves.toEqual({ compacted: true, summarized_message_count: 12 });
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/conversations/conversation-1/compact",
      expect.objectContaining({ method: "POST" }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.chooseProjectFolder", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("uses the build-time smoke workspace instead of opening a native dialog", async () => {
    vi.stubEnv(viteEnvName("SMOKE_PROJECT_PATH"), "C:/workspace/smoke");
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({
        project,
        conversations: [],
      }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    vi.resetModules();
    const { api: smokeApi } = await import("../api");

    await expect(smokeApi.chooseProjectFolder()).resolves.toMatchObject({ cancelled: false, project: { id: "project-1" } });
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/projects/open",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ path: "C:/workspace/smoke" }) }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api.webSettings", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads Web Access state and writes a Tavily key through the protected local endpoint", async () => {
    const response = { provider: "tavily", max_search_calls_per_run: 4, tavily_api_key_configured: true };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false }), { status: 200 }))
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(response), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.webSettings()).resolves.toEqual({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false });
    await expect(api.saveWebSettings({ provider: "tavily", max_search_calls_per_run: 4, tavily_api_key: "local-key" })).resolves.toEqual(response);
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/web-settings", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8865/web-settings", expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({ provider: "tavily", max_search_calls_per_run: 4, tavily_api_key: "local-key" }),
    }));
    expectRuntimeToken(fetchMock.mock.calls[2][1]);
  });
});

describe("api.environmentSettings", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads and writes masked local Runtime environment variables", async () => {
    const response = { variables: [{ name: "MCP_TOKEN", configured: true }], storage: "local_runtime_env" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ variables: [], storage: "local_runtime_env" }), { status: 200 }))
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify(response), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.environmentSettings()).resolves.toEqual({ variables: [], storage: "local_runtime_env" });
    await expect(api.saveEnvironmentVariable("MCP_TOKEN", "secret")).resolves.toEqual(response);
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/environment-settings", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8865/environment-settings", expect.objectContaining({
      method: "PUT",
      body: JSON.stringify({ name: "MCP_TOKEN", value: "secret" }),
    }));
    expectRuntimeToken(fetchMock.mock.calls[2][1]);
  });

  it("uses the protected local endpoint only when a generic variable value is explicitly requested", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ value: "secret" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.environmentVariableValue("MCP_TOKEN")).resolves.toEqual({ value: "secret" });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8865/environment-settings/MCP_TOKEN/value", expect.anything());
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("admin action feedback", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("announces OCR and scheduled task saves in desktop mode", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ id: "ocr-qwen-35" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        id: "schedule-1", project_id: "project-1", conversation_id: "conversation-1", name: "Task", prompt: "hello",
        cron: "0 9 * * *", timezone: "Asia/Shanghai", enabled: true, catch_up: false, next_run_at: "2026-11-14T01:00:00Z",
        consecutive_failures: 0, created_at: "2026-11-13T00:00:00Z", updated_at: "2026-11-13T00:00:00Z", next_runs: [],
      }), { status: 200 }));
    const feedback = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    window.addEventListener(ADMIN_ACTION_FEEDBACK_EVENT, feedback);
    try {
      await api.saveOcrProfile({ name: "Qwen OCR", base_url: "https://example.test/v1", model: "qwen3.5-ocr", api_key_env: "OCR_KEY" });
      expect(feedback).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ detail: "saved" }));
      feedback.mockClear();

      await api.createSchedule({ project_id: "project-1", name: "Task", cron: "0 9 * * *", prompt: "hello", timezone: "Asia/Shanghai" });
      expect(feedback).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ detail: "saved" }));
    } finally {
      window.removeEventListener(ADMIN_ACTION_FEEDBACK_EVENT, feedback);
    }
  });
});

describe("api MCP sensitive values", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uses the Runtime token only when revealing MCP settings or JSON", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ env: { MCP_TOKEN: "***" }, headers: {}, masked_env_keys: ["MCP_TOKEN"], masked_header_keys: [] }), { status: 200 }))
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ env: { MCP_TOKEN: "secret" }, headers: {}, masked_env_keys: ["MCP_TOKEN"], masked_header_keys: [] }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ server_id: "publisher", scope: "global", source: "managed", config: { env: { MCP_TOKEN: "secret" } }, masked_env_keys: ["MCP_TOKEN"], masked_header_keys: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.mcpServerSettings("global", "publisher");
    await api.mcpServerSettings("global", "publisher", undefined, true);
    await api.mcpServerConfig("global", "publisher", undefined, true);

    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/mcp/servers/global/publisher/settings?", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8865/runtime/request-token");
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8865/mcp/servers/global/publisher/settings?reveal_sensitive=true", expect.anything());
    expectRuntimeToken(fetchMock.mock.calls[2][1]);
    expect(fetchMock).toHaveBeenNthCalledWith(4, "http://127.0.0.1:8865/mcp/servers/global/publisher/config?reveal_sensitive=true", expect.anything());
    expectRuntimeToken(fetchMock.mock.calls[3][1]);
  });
});

describe("api.chooseSkillDirectory", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uses the Runtime folder picker outside the Tauri desktop shell", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ path: "C:/Skills/release-notes" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.chooseSkillDirectory()).resolves.toBe("C:/Skills/release-notes");
    expect(fetchMock).toHaveBeenNthCalledWith(2,
      "http://127.0.0.1:8865/skills/choose-directory",
      expect.objectContaining({ method: "POST" }),
    );
    expectRuntimeToken(fetchMock.mock.calls[1][1]);
  });
});

describe("api runtime request tokens", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("refreshes its token once after a Runtime restart rejects a write", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ token: "before-restart" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Runtime request token is required" }), { status: 403 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ token: "after-restart" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ default_web_url: "https://example.com" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.saveApplicationSettings({ default_web_url: "https://example.com" })).resolves.toEqual({ default_web_url: "https://example.com" });
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8865/runtime/request-token");
    expect(new Headers((fetchMock.mock.calls[3][1] as RequestInit).headers).get(RUNTIME_WRITE_TOKEN_HEADER)).toBe("after-restart");
  });
});

describe("api reasoning templates", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("loads and saves desktop templates through the Runtime API", async () => {
    const templates = [{
      id: "template-1",
      name: "OpenAI Chat",
      provider: "openai_compatible" as const,
      request_protocol: "chat_completions" as const,
      levels: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
    }];
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ templates }), { status: 200 }))
      .mockResolvedValueOnce(runtimeTokenResponse())
      .mockResolvedValueOnce(new Response(JSON.stringify({ templates }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.reasoningTemplates()).resolves.toEqual({ templates });
    await expect(api.saveReasoningTemplates(templates)).resolves.toEqual({ templates });

    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8865/reasoning-templates", undefined);
    expect(fetchMock).toHaveBeenNthCalledWith(3,
      "http://127.0.0.1:8865/reasoning-templates",
      expect.objectContaining({ method: "PUT", body: JSON.stringify({ templates }) }),
    );
    expect(new Headers((fetchMock.mock.calls[2][1] as RequestInit).headers).get("Content-Type")).toBe("application/json");
    expectRuntimeToken(fetchMock.mock.calls[2][1]);
  });
});
