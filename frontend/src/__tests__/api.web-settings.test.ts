import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ADMIN_ACTION_FEEDBACK_EVENT } from "../api";
import type { api as Api } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(), IS_WEB_MODE: true,
}));

let api: typeof Api;
beforeEach(async () => {
  vi.resetModules();
  ({ api } = await import("../api"));
});
afterEach(() => vi.unstubAllGlobals());

type RouteCase = [string, string, (client: typeof Api) => Promise<unknown>];
const profile = { name: "Provider", model: "model-a" };
const attachmentProfile = { ...profile, base_url: "https://example.test/v1", api_key_env: "TEST_KEY" };
const mcp = { scope: "global" as const, server_id: "server", command: "node" };
const channel = { name: "Feishu", app_id: "app", enabled: false };
const minimalModelParameterConfig = {
  temperature_supported: false,
  temperature_min: 0,
  temperature_max: 2,
  temperature_step: 0.1,
  reasoning_levels: [],
};
const routes: RouteCase[] = [
  ["GET", "/skills?project_id=p%2F1", a => a.availableSkills("p/1")],
  ["GET", "/agents?project_id=p%2F1", a => a.availableAgents("p/1")],
  ["GET", "/mcp/servers?project_id=p%2F1", a => a.availableMcpServers("p/1")],
  ["GET", "/models/p%2F1/api-key", a => a.profileApiKey("p/1")],
  ["GET", "/admin/settings/web/tavily-api-key", a => a.tavilyApiKey()],
  ["GET", "/admin/settings/audio-profiles/p%2F1/api-key", a => a.audioTranscriptionProfileApiKey("p/1")],
  ["GET", "/admin/settings/video-profiles/p%2F1/api-key", a => a.videoUnderstandingProfileApiKey("p/1")],
  ["GET", "/admin/settings/ocr-profiles/p%2F1/api-key", a => a.ocrProfileApiKey("p/1")],
  ["GET", "/admin/settings/image-generation/image-google/api-key", a => a.imageGenerationApiKey("image-google")],
  ["GET", "/admin/accounts/u%2F1/projects", a => a.webAuth.accountProjects("u/1")],
  ["PUT", "/admin/projects/p%2F1/owner", a => a.webAuth.transferProjectOwner("p/1", "user")],
  ["PUT", "/auth/admin/accounts/u%2F1/status", a => a.webAuth.setAccountStatus("u/1", "disabled")],
  ["GET", "/auth/admin/invitations", a => a.webAuth.adminInvitations()],
  ["POST", "/auth/admin/invitations", a => a.webAuth.createInvitation(72)],
  ["DELETE", "/auth/admin/invitations/i%2F1", a => a.webAuth.deleteInvitation("i/1")],
  ["POST", "/auth/password-reset/request", a => a.webAuth.requestPasswordReset("user@example.test")],
  ["POST", "/auth/password-reset/confirm", a => a.webAuth.confirmPasswordReset("token", "long-new-password")],
  ["GET", "/context-settings", a => a.contextSettings()],
  ["PUT", "/context-settings", a => a.saveContextSettings({ auto_compact_threshold: 0.8, office_document_max_size_mib: 100 })],
  ["GET", "/reasoning-templates", a => a.reasoningTemplates()],
  ["PUT", "/admin/settings/reasoning-templates", a => a.saveReasoningTemplates([{ id: "template-1", name: "OpenAI Chat", provider: "openai_compatible", request_protocol: "chat_completions", levels: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }] }])],
  ["GET", "/admin/settings/application", a => a.applicationSettings()],
  ["PUT", "/admin/settings/application", a => a.saveApplicationSettings({ default_web_url: "https://example.test" })],
  ["GET", "/admin/settings/web", a => a.webSettings()],
  ["PUT", "/admin/settings/web", a => a.saveWebSettings({ provider: "duckduckgo", max_search_calls_per_run: 9 })],
  ["GET", "/admin/settings/publishing", a => a.webPublicationSettings()],
  ["GET", "/admin/settings/publishing/addresses", a => a.webPublicationAddresses()],
  ["PUT", "/admin/settings/publishing", a => a.saveWebPublicationSettings({ mode: "domain", base_url: "https://pages.example.test" })],
  ["GET", "/models", a => a.profiles()],
  ["POST", "/models", a => a.saveProfile(profile)],
  ["PUT", "/models/profile%2F1/parameters", a => a.saveProfileModelParameters("profile/1", {
    temperature: 0.2,
    model_parameter_config: minimalModelParameterConfig,
  })],
  ["POST", "/models/profile%2F1/default", a => a.setDefaultProfile("profile/1")],
  ["DELETE", "/models/profile%2F1", a => a.deleteProfile("profile/1")],
  ["GET", "/models/profile%2F1/catalog", a => a.profileModels("profile/1")],
  ["POST", "/models/preview", a => a.previewProfileModels(profile)],
  ["POST", "/models/detect-protocol", a => a.detectProfileProtocol(profile)],
  ["POST", "/models/profile%2F1/catalog/refresh", a => a.refreshProfileModels("profile/1")],
  ["PUT", "/models/profile%2F1/capabilities", a => a.saveModelCapability("profile/1", { model_id: "model-a", context_window: 8192 })],
  ["POST", "/models/profile%2F1/capabilities/auto", a => a.autoModelCapability("profile/1", "model-a")],
  ["DELETE", "/models/profile%2F1/capabilities?model_id=model%2Fa", a => a.deleteModelCapability("profile/1", "model/a")],
  ["GET", "/admin/settings/audio-profiles", a => a.audioTranscriptionProfiles()],
  ["POST", "/admin/settings/audio-profiles", a => a.saveAudioTranscriptionProfile(attachmentProfile)],
  ["POST", "/admin/settings/audio-profiles/profile%2F1/activate", a => a.activateAudioTranscriptionProfile("profile/1")],
  ["DELETE", "/admin/settings/audio-profiles/profile%2F1", a => a.deleteAudioTranscriptionProfile("profile/1")],
  ["GET", "/admin/settings/video-profiles", a => a.videoUnderstandingProfiles()],
  ["POST", "/admin/settings/video-profiles", a => a.saveVideoUnderstandingProfile(attachmentProfile)],
  ["POST", "/admin/settings/video-profiles/profile%2F1/activate", a => a.activateVideoUnderstandingProfile("profile/1")],
  ["DELETE", "/admin/settings/video-profiles/profile%2F1", a => a.deleteVideoUnderstandingProfile("profile/1")],
  ["GET", "/admin/settings/ocr-profiles", a => a.ocrProfiles()],
  ["POST", "/admin/settings/ocr-profiles", a => a.saveOcrProfile(attachmentProfile)],
  ["GET", "/admin/settings/image-generation", a => a.imageGenerationSettings()],
  ["PUT", "/admin/settings/image-generation", a => a.saveImageGenerationSettings({
    id: "image-google", provider: "google", name: "Google image",
    base_url: "https://generativelanguage.googleapis.com", model: "gemini-3-pro-image",
    model_ids: ["gemini-3-pro-image", "gemini-3.1-flash-image"],
    transport_mode: "system", proxy_url: "", is_active: false,
  })],
  ["GET", "/admin/settings/video-generation", a => a.videoGenerationSettings()],
  ["PUT", "/admin/settings/video-generation", a => a.saveVideoGenerationSettings({
    id: "video-bytedance", provider: "bytedance", name: "Seedance",
    base_url: "https://ark.cn-beijing.volces.com/api/v3", model: "doubao-seedance-2-5-260628",
    model_ids: ["doubao-seedance-2-5-260628", "doubao-seedance-2-5-flash-261115"],
    transport_mode: "direct", proxy_url: "", is_active: false,
  })],
  ["POST", "/admin/settings/video-generation/video%2F1/activate", a => a.activateVideoGenerationProfile("video/1")],
  ["DELETE", "/admin/settings/video-generation/video%2F1", a => a.deleteVideoGenerationProfile("video/1")],
  ["GET", "/admin/settings/video-generation/video%2F1/api-key", a => a.videoGenerationApiKey("video/1")],
  ["POST", "/admin/settings/ocr-profiles/profile%2F1/activate", a => a.activateOcrProfile("profile/1")],
  ["DELETE", "/admin/settings/ocr-profiles/profile%2F1", a => a.deleteOcrProfile("profile/1")],
  ["GET", "/admin/catalog/skills?project_id=project%2F1", a => a.skills("project/1")],
  ["GET", "/admin/catalog/skills/project/skill?project_id=project%2F1", a => a.skill("project", "skill", "project/1")],
  ["PUT", "/admin/catalog/skills/project/skill", a => a.saveSkill("project", "skill", "content", "project/1")],
  ["DELETE", "/admin/catalog/skills/project/skill?project_id=project%2F1", a => a.deleteSkill("project", "skill", "project/1")],
  ["POST", "/admin/catalog/skills/install-git", a => a.installGitSkill({ scope: "global", url: "https://example.test/skill.git" })],
  ["POST", "/admin/catalog/skills/global/skill/refresh", a => a.refreshGitSkill("global", "skill")],
  ["GET", "/admin/catalog/agents?project_id=project%2F1", a => a.agents("project/1")],
  ["GET", "/admin/catalog/agents/project/agent?project_id=project%2F1", a => a.agent("project", "agent", "project/1")],
  ["PUT", "/admin/catalog/agents/project/agent", a => a.saveAgent("project", "agent", "content", "project/1")],
  ["DELETE", "/admin/catalog/agents/project/agent?project_id=project%2F1", a => a.deleteAgent("project", "agent", "project/1")],
  ["POST", "/admin/catalog/agents/install-git", a => a.installGitAgent({ scope: "global", url: "https://example.test/agent.git" })],
  ["POST", "/admin/catalog/agents/global/agent/refresh", a => a.refreshGitAgent("global", "agent")],
  ["GET", "/admin/catalog/mcp/servers?scope=global", a => a.mcpServers(undefined, "global")],
  ["GET", "/admin/catalog/mcp/servers/global/server/settings", a => a.mcpServerSettings("global", "server")],
  ["GET", "/admin/catalog/mcp/servers/global/server/config", a => a.mcpServerConfig("global", "server")],
  ["GET", "/admin/catalog/mcp/servers/global/server/settings?reveal_sensitive=true", a => a.mcpServerSettings("global", "server", undefined, true)],
  ["GET", "/admin/catalog/mcp/servers/global/server/config?reveal_sensitive=true", a => a.mcpServerConfig("global", "server", undefined, true)],
  ["GET", "/admin/catalog/mcp/servers/project/server/settings?project_id=project%2F1&reveal_sensitive=true", a => a.mcpServerSettings("project", "server", "project/1", true)],
  ["GET", "/admin/catalog/mcp/servers/project/server/config?project_id=project%2F1&reveal_sensitive=true", a => a.mcpServerConfig("project", "server", "project/1", true)],
  ["PUT", "/admin/catalog/mcp/servers/global/server/config", a => a.saveMcpServerConfig("global", "server", { command: "node" })],
  ["POST", "/admin/catalog/mcp/servers", a => a.saveMcpServer(mcp)],
  ["PUT", "/admin/catalog/mcp/servers/global/server", a => a.updateMcpServer("global", "server", mcp)],
  ["DELETE", "/admin/catalog/mcp/servers/global/server", a => a.deleteMcpServer("global", "server")],
  ["POST", "/admin/catalog/mcp/servers/import-document", a => a.importMcpDocument({ scope: "global", document: {} })],
  ["POST", "/admin/catalog/mcp/servers/global/server/test", a => a.testMcpServer("global", "server")],
  ["POST", "/admin/catalog/mcp/servers/global/server/refresh", a => a.refreshMcpServer("global", "server")],
  ["GET", "/admin/catalog/mcp/servers/global/server/discovery", a => a.mcpServerDiscovery("global", "server")],
  ["GET", "/admin/catalog/mcp/servers/global/server/connections", a => a.mcpServerConnections("global", "server")],
  ["POST", "/admin/catalog/mcp/servers/global/server/connections/c%2F1/close", a => a.closeMcpServerConnection("global", "server", "c/1")],
  ["POST", "/admin/catalog/mcp/servers/global/server/connections/close-all", a => a.closeAllMcpServerConnections("global", "server")],
  ["GET", "/schedules", a => a.schedules()],
  ["POST", "/schedules", a => a.createSchedule({ project_id: "project", name: "Task", cron: "0 9 * * *", prompt: "hello", timezone: "UTC" })],
  ["PATCH", "/schedules/task%2F1", a => a.updateSchedule("task/1", { enabled: false })],
  ["DELETE", "/schedules/task%2F1", a => a.deleteSchedule("task/1")],
  ["POST", "/schedules/task%2F1/run", a => a.runScheduleNow("task/1")],
  ["GET", "/schedules/task%2F1/runs?limit=10", a => a.scheduleRuns("task/1")],
  ["GET", "/schedules/preview?cron=0%209%20*%20*%20*&timezone=UTC", a => a.previewSchedule("0 9 * * *", "UTC")],
  ["GET", "/admin/settings/im/channels", a => a.imChannels()],
  ["POST", "/admin/settings/im/channels/feishu", a => a.saveImFeishuChannel(null, channel)],
  ["PATCH", "/admin/settings/im/channels/feishu/c%2F1", a => a.saveImFeishuChannel("c/1", channel)],
  ["PATCH", "/admin/settings/im/channels/feishu/c%2F1/enabled", a => a.setImFeishuChannelEnabled("c/1", true)],
  ["DELETE", "/admin/settings/im/channels/feishu/c%2F1", a => a.deleteImFeishuChannel("c/1")],
];

describe("Web configuration transport boundary", () => {
  it("announces successful admin writes while leaving previews quiet", async () => {
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => new Response(JSON.stringify(
      url.endsWith("/auth/csrf") ? { csrf_token: "csrf-settings" } : { provider: "duckduckgo" },
    ), { status: 200 }));
    const feedback = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    window.addEventListener(ADMIN_ACTION_FEEDBACK_EVENT, feedback);
    try {
      await api.saveWebSettings({ provider: "duckduckgo", max_search_calls_per_run: 8 });
      expect(feedback).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ detail: "saved" }));
      feedback.mockClear();

      await api.saveProfileModelParameters("profile/1", {
        temperature: 0.2,
        model_parameter_config: minimalModelParameterConfig,
      });
      expect(feedback).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ detail: "saved" }));
      feedback.mockClear();

      await api.saveOcrProfile({ name: "Qwen OCR", base_url: "https://example.test/v1", model: "qwen3.5-ocr", api_key_env: "OCR_KEY" });
      expect(feedback).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ detail: "saved" }));
      feedback.mockClear();

      await api.createSchedule({ project_id: "project", name: "Task", cron: "0 9 * * *", prompt: "hello", timezone: "UTC" });
      expect(feedback).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ detail: "saved" }));
      feedback.mockClear();

      await api.previewProfileModels(profile);
      expect(feedback).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener(ADMIN_ACTION_FEEDBACK_EVENT, feedback);
    }
  });

  it("saves message exports with their binary media type instead of JSON", async () => {
    const image = new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" });
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => new Response(JSON.stringify(
      url.endsWith("/auth/csrf") ? { csrf_token: "csrf-settings" } : { path: "hydrogen-expert/hyperagent-message-a1.png", name: "hyperagent-message-a1.png" },
    ), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await api.saveMessageExport("project/1", "a1", "png", image);

    const [url, init] = fetchMock.mock.calls.at(-1)!;
    expect(url).toBe(`${window.location.origin}/api/web/v1/projects/project%2F1/message-exports?message_id=a1&file_kind=png`);
    expect(new Headers(init?.headers).get("Content-Type")).toBe("image/png");
    expect(init?.body).toBe(image);
  });

  it.each(routes)("%s %s uses Web session APIs exclusively", async (method, path, invoke) => {
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => new Response(JSON.stringify(
      url.endsWith("/auth/csrf") ? { csrf_token: "csrf-settings" } : { schedules: [], runs: [] },
    ), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await invoke(api);

    const calls = fetchMock.mock.calls;
    const [url, init] = calls.at(-1)!;
    expect(url).toBe(`${window.location.origin}/api/web/v1${path}`);
    expect(init?.method || "GET").toBe(method);
    expect(init?.credentials).toBe("include");
    expect(new Headers(init?.headers).has("X-HyperAgent-Runtime-Token")).toBe(false);
    if (path.endsWith("api-key")) expect(init?.cache).toBe("no-store");
    if (path.includes("/mcp/servers/") && /\/(settings|config)(\?|$)/.test(path) && method === "GET") {
      expect(init?.cache).toBe("no-store");
    }
    if (method !== "GET") {
      expect(new Headers(init?.headers).get("X-HyperAgent-CSRF")).toBe("csrf-settings");
      expect(calls).toHaveLength(2);
    } else expect(calls).toHaveLength(1);
    expect(calls.every(([target]) => target.startsWith(`${window.location.origin}/api/web/v1/`))).toBe(true);
  });

  it("retries legacy Web conversation schemas while preserving the draft permission", async () => {
    const created = { id: "chat-1", project_id: "project-1", title: "New chat", lifecycle_state: "active", updated_at: "2026-11-20T00:00:00Z" };
    const renamed = { ...created, title: "新对话" };
    const controlledPolicy = { execution_backend: "filesystem", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "deny" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-settings" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: [{ loc: ["body", "title"], msg: "Extra inputs are not permitted" }] }), { status: 422 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: [{ loc: ["body", "permission_preset"], msg: "Extra inputs are not permitted" }] }), { status: 422 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ conversation: created }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(controlledPolicy), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(renamed), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.createConversation("project-1", { title: "新对话", permission_preset: "controlled" })).resolves.toMatchObject({ title: "新对话" });

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      `${window.location.origin}/api/web/v1/auth/csrf`,
      `${window.location.origin}/api/web/v1/projects/project-1/conversations`,
      `${window.location.origin}/api/web/v1/projects/project-1/conversations`,
      `${window.location.origin}/api/web/v1/projects/project-1/conversations`,
      `${window.location.origin}/api/web/v1/conversations/chat-1/permission-policy`,
      `${window.location.origin}/api/web/v1/conversations/chat-1`,
    ]);
    expect(JSON.parse(fetchMock.mock.calls[1][1]?.body as string)).toEqual({ title: "新对话", permission_preset: "controlled" });
    expect(JSON.parse(fetchMock.mock.calls[2][1]?.body as string)).toEqual({ permission_preset: "controlled" });
    expect(JSON.parse(fetchMock.mock.calls[3][1]?.body as string)).toEqual({});
    expect(JSON.parse(fetchMock.mock.calls[4][1]?.body as string)).toEqual({ preset: "controlled" });
    expect(JSON.parse(fetchMock.mock.calls[5][1]?.body as string)).toEqual({ title: "新对话" });
  });

  it("never fetches desktop secrets or operates the server's local UI", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    for (const operation of [
      () => api.environmentSettings(), () => api.environmentVariableValue("KEY"),
      () => api.saveEnvironmentVariable("KEY", "value"), () => api.deleteEnvironmentVariable("KEY"),
      () => api.openSkillDirectory("global", "skill"), () => api.openAgentDirectory("global", "agent"),
      () => api.openMcpServerConfig("global", "server"),
      () => api.readMcpImportFile("C:/private.json"),
    ]) await expect(operation()).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
