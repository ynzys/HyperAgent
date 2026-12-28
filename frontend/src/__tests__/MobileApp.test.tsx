import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MobileApp } from "../MobileApp";
import { THEME_STORAGE_KEY, viteEnvName } from "../product";
import { I18nProvider } from "../i18n";
import { LOCALE_STORAGE_KEY } from "../i18n/locale-resolver";
import { api, ApiError, type Conversation, type Detail, type Profile, type Project, type Run, type RunEvent, type RuntimeRunEvent, type SendResult, type WebAccount } from "../api";
import { startRealtimeSpeech, type RealtimeSpeechCallbacks } from "../realtime-speech";

const mobileUpdaterMocks = vi.hoisted(() => ({
  isAndroidApp: vi.fn(() => false),
  getInstalledAndroidAppInfo: vi.fn(async () => ({ version: "0.2.75", versionCode: 20075, updatesEnabled: false })),
  checkForAndroidUpdate: vi.fn(),
  downloadAndInstallAndroidUpdate: vi.fn(),
  listenForAndroidUpdateProgress: vi.fn(async () => ({ remove: vi.fn() })),
}));
const mobileCameraMocks = vi.hoisted(() => ({
  chooseFromGallery: vi.fn(),
  takePhoto: vi.fn(),
  recordVideo: vi.fn(),
}));
const mobileFilesystemMocks = vi.hoisted(() => ({ readFile: vi.fn() }));
vi.mock("../mobile-updater", () => mobileUpdaterMocks);
vi.mock("@capacitor/camera", () => ({ Camera: mobileCameraMocks, MediaTypeSelection: { Photo: 0, Video: 1 } }));
vi.mock("@capacitor/filesystem", () => ({ Filesystem: mobileFilesystemMocks }));

vi.mock("../realtime-speech", () => ({ startRealtimeSpeech: vi.fn() }));

beforeEach(() => {
  window.localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
  mobileUpdaterMocks.isAndroidApp.mockReturnValue(false);
  mobileUpdaterMocks.getInstalledAndroidAppInfo.mockResolvedValue({ version: "0.2.75", versionCode: 20075, updatesEnabled: false });
  mobileUpdaterMocks.checkForAndroidUpdate.mockReset();
  mobileUpdaterMocks.downloadAndInstallAndroidUpdate.mockReset();
  mobileUpdaterMocks.listenForAndroidUpdateProgress.mockResolvedValue({ remove: vi.fn() });
  mobileCameraMocks.chooseFromGallery.mockReset().mockResolvedValue({ results: [] });
  mobileCameraMocks.takePhoto.mockReset().mockResolvedValue({ uri: "file:///camera.jpg", metadata: { format: "jpeg" } });
  mobileCameraMocks.recordVideo.mockReset().mockResolvedValue({ uri: "file:///camera.mov", metadata: { format: "mov" } });
  mobileFilesystemMocks.readFile.mockReset().mockResolvedValue({ data: "aGVsbG8=" });
});

const account: WebAccount = {
  id: "account-1", login: "operator", email: "operator@example.test", display_name: "Operator", role: "user",
  status: "active", email_verified: true, api_enabled: true, mfa_enabled: false,
};
const project = { id: "project-1", canonical_path: "", display_name: "Demo", trust_state: "trusted", archived: false, removed: false } as Project;
const firstConversation = { id: "chat-1", project_id: project.id, title: "Running chat", lifecycle_state: "active", updated_at: "2026-11-07T00:00:00Z", active_run_status: "running" } as Conversation;
const secondConversation = { id: "chat-2", project_id: project.id, title: "Ready chat", lifecycle_state: "active", updated_at: "2026-11-07T00:00:00Z", active_run_status: null } as Conversation;
const message = { id: "message-1", role: "assistant", content: "Earlier reply", state: "complete", created_at: "2026-11-07T00:00:00Z" } as Detail["messages"][number];
const baseDetail = (conversation: Conversation): Detail => ({
  conversation,
  messages: [message],
  runs: conversation.id === firstConversation.id ? [{ id: "run-1", trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 } as Run] : [],
  approvals: [],
  artifacts: [],
});

function touch(node: Element, type: string, x: number, y: number, count = 1) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, "touches", { value: type === "touchend" || type === "touchcancel" ? [] : Array.from({ length: count }, (_, identifier) => ({ identifier, clientX: x + identifier * 20, clientY: y })) });
  fireEvent(node, event);
  return event;
}

describe("MobileApp", () => {
  it("configures session capabilities and sends agent delegation with web, MCP, and skill selections", async () => {
    prepareApi();
    vi.mocked(api.availableAgents).mockResolvedValue({ effective_agents: [{ name: "writer", description: "Research and draft", status: "ready" }] } as never);
    vi.mocked(api.availableSkills).mockResolvedValue({ effective_skills: [{ name: "research", scope: "project", status: "ready" }] } as never);
    vi.mocked(api.availableMcpServers).mockResolvedValue({ servers: [{ server_id: "sources", scope: "project", status: "ready", enabled: true, trusted: true, transport: "http" }] } as never);
    const send = vi.spyOn(api, "send").mockImplementation(() => new Promise(() => {}));

    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.click(screen.getByRole("button", { name: "能力" }));

    const dialog = await screen.findByRole("dialog", { name: "能力" });
    fireEvent.click(within(dialog).getByRole("button", { name: "委派" }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /writer/ }));
    fireEvent.change(within(dialog).getByRole("combobox", { name: "技能" }), { target: { value: "project/research" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /sources/ }));
    expect(within(dialog).getByRole("checkbox", { name: /网页搜索/ })).toBeChecked();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /深度研究/ }));
    fireEvent.click(dialog.querySelector(".mobile-capabilities-done")!);

    fireEvent.change(screen.getByRole("textbox", { name: "发送消息给HyperAgent" }), { target: { value: "@writer Draft a source summary" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(send).toHaveBeenCalledWith(
      secondConversation.id,
      "/skill project/research\n@writer Draft a source summary",
      ["mcp:project:sources", "agent:writer", "builtin:web-access", "builtin:web-research"],
      [],
      "delegate",
      "writer",
      undefined,
      false,
    );
    expect(localStorage.getItem("hyperagent.mobile.session-capabilities.v1:chat-2")).toContain('"agentMode":"delegate"');
  });

  it("enables web search by default for a new conversation", async () => {
    prepareApi();
    vi.spyOn(api, "send").mockResolvedValue({} as SendResult);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.click(screen.getByRole("button", { name: "能力" }));

    const dialog = await screen.findByRole("dialog", { name: "能力" });
    expect(within(dialog).getByRole("checkbox", { name: /网页搜索/ })).toBeChecked();
    expect(within(dialog).getByRole("checkbox", { name: /深度研究/ })).not.toBeChecked();
  });

  it("uses the in-app source menu and uploads photos selected from the gallery or camera", async () => {
    prepareApi();
    const upload = vi.spyOn(api, "uploadImageAttachment").mockResolvedValue({
      id: "photo-draft", original_name: "photo.jpg", media_type: "image/jpeg", byte_size: 5,
      width: null, height: null, created_at: "2026-12-09T00:00:00Z",
    } as never);
    mobileCameraMocks.chooseFromGallery.mockResolvedValueOnce({
      results: [{ uri: "file:///gallery.jpg", metadata: { format: "jpeg" } }],
    });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });

    fireEvent.click(screen.getByRole("button", { name: "上传文件" }));
    let menu = await screen.findByRole("menu", { name: "上传文件" });
    expect(within(menu).getByRole("menuitem", { name: "图片" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "选择视频" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "文件" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "拍照" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "录视频" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "添加附件" })).not.toBeInTheDocument();
    fireEvent.pointerDown(screen.getByRole("textbox", { name: "发送消息给HyperAgent" }));
    expect(screen.queryByRole("menu", { name: "上传文件" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "上传文件" }));
    menu = await screen.findByRole("menu", { name: "上传文件" });
    fireEvent.click(within(menu).getByRole("menuitem", { name: "图片" }));

    await waitFor(() => expect(mobileCameraMocks.chooseFromGallery).toHaveBeenCalledOnce());
    await waitFor(() => expect(upload).toHaveBeenCalledOnce());
    expect(mobileCameraMocks.chooseFromGallery).toHaveBeenCalledWith({
      mediaType: 0, allowMultipleSelection: true, limit: 8, includeMetadata: true,
    });
    expect(mobileFilesystemMocks.readFile).toHaveBeenCalledWith({ path: "file:///gallery.jpg" });
    expect(upload.mock.calls[0][1]).toMatchObject({ name: expect.stringMatching(/^photo-\d+-1\.jpg$/), type: "image/jpeg" });

    fireEvent.click(screen.getByRole("button", { name: "上传文件" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "拍照" }));
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(2));
    expect(mobileCameraMocks.takePhoto).toHaveBeenCalledWith({ quality: 90, includeMetadata: true });
  });

  it("selects and records video through direct mobile camera actions", async () => {
    prepareApi();
    const upload = vi.spyOn(api, "uploadFileAttachment").mockResolvedValue({
      id: "video-draft", original_name: "video.mov", media_type: "video/quicktime", byte_size: 5,
      width: null, height: null, kind: "video", created_at: "2026-12-09T00:00:00Z",
    } as never);
    mobileCameraMocks.chooseFromGallery.mockResolvedValueOnce({
      results: [{ uri: "file:///gallery.mov", metadata: { format: "mov" } }],
    });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });

    fireEvent.click(screen.getByRole("button", { name: "上传文件" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "选择视频" }));
    await waitFor(() => expect(upload).toHaveBeenCalledOnce());
    expect(mobileCameraMocks.chooseFromGallery).toHaveBeenCalledWith({
      mediaType: 1, allowMultipleSelection: true, limit: 8, includeMetadata: true,
    });
    expect(upload.mock.calls[0][1]).toMatchObject({ name: expect.stringMatching(/\.mov$/), type: "video/quicktime" });

    fireEvent.click(screen.getByRole("button", { name: "上传文件" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "录视频" }));
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(2));
    expect(mobileCameraMocks.recordVideo).toHaveBeenCalledWith({ includeMetadata: true, isPersistent: false });
  });

  it("opens the file picker without including video types that trigger the native camera menu", async () => {
    prepareApi();
    const { container } = render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    const fileInput = container.querySelector<HTMLInputElement>(".mobile-file-input")!;
    const openPicker = vi.spyOn(fileInput, "click");

    fireEvent.click(screen.getByRole("button", { name: "上传文件" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "文件" }));

    expect(openPicker).toHaveBeenCalledOnce();
    expect(fileInput.accept).not.toMatch(/image/i);
    expect(fileInput.accept).not.toMatch(/video|\.mp4|\.mov/i);
  });

  it("requests a persistent login session and carries it through MFA", async () => {
    prepareApi();
    vi.mocked(api.webAuth.me).mockRejectedValue(new ApiError("Unauthorized", null, 401));
    const login = vi.spyOn(api.webAuth, "login").mockResolvedValue({ mfa_required: true, challenge_token: "challenge-token" });
    const loginMfa = vi.spyOn(api.webAuth, "loginMfa").mockResolvedValue({ account });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.change(await screen.findByLabelText("账号"), { target: { value: "mobile-user" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "mobile-password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));
    await waitFor(() => expect(login).toHaveBeenCalledWith("mobile-user", "mobile-password", true));

    fireEvent.change(await screen.findByLabelText("验证码"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "继续" }));
    await waitFor(() => expect(loginMfa).toHaveBeenCalledWith("challenge-token", "123456", true));
  });

  it("retries the workspace when the network returns without discarding the verified session", async () => {
    prepareApi();
    vi.mocked(api.projects).mockRejectedValueOnce(new TypeError("offline"));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    expect(await screen.findByRole("button", { name: "重试连接" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "登录" })).not.toBeInTheDocument();
    act(() => { window.dispatchEvent(new Event("online")); });
    expect(await screen.findByRole("button", { name: /Ready chat/ })).toBeInTheDocument();
    expect(api.webAuth.me).toHaveBeenCalledOnce();
  });

  it("waits for sign-out confirmation and allows retrying a network failure", async () => {
    prepareApi();
    const logout = vi.spyOn(api.webAuth, "logout").mockRejectedValueOnce(new TypeError("offline")).mockResolvedValueOnce({ ok: true });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("退出登录未完成");
    expect(screen.queryByRole("heading", { name: "登录" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
    expect(await screen.findByRole("heading", { name: "登录" })).toBeInTheDocument();
    expect(logout).toHaveBeenCalledTimes(2);
  });

  it("loads the next directory page and keeps the first page visible", async () => {
    prepareApi();
    const tree = vi.spyOn(api, "tree")
      .mockResolvedValueOnce({ path: "", items: [{ name: "first.txt", path: "first.txt", kind: "file" }], next_offset: 250 })
      .mockResolvedValueOnce({ path: "", items: [{ name: "last.txt", path: "last.txt", kind: "file" }], next_offset: null });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "文件" }));
    fireEvent.click(await screen.findByRole("button", { name: "加载更多文件" }));
    expect(await screen.findByRole("button", { name: "last.txt" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "first.txt" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "加载更多文件" })).not.toBeInTheDocument();
    expect(tree).toHaveBeenLastCalledWith(project.id, "", 250);
  });

  it("ignores errors from a directory request after leaving Files", async () => {
    prepareApi();
    let fail!: (reason: unknown) => void;
    vi.spyOn(api, "tree").mockReturnValue(new Promise((_resolve, reject) => { fail = reject; }));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "文件" }));
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    await act(async () => { fail(new Error("late file error")); });
    expect(screen.getByRole("heading", { name: "账号" })).toBeInTheDocument();
    expect(screen.queryByText("late file error")).not.toBeInTheDocument();
  });

  it("opens Settings on the Account tab by default", async () => {
    prepareApi();
    render(<I18nProvider><MobileApp /></I18nProvider>);

    fireEvent.click(await screen.findByRole("button", { name: "设置" }));

    expect(screen.getByRole("button", { name: "账号" })).toHaveClass("selected");
    expect(screen.getByRole("heading", { name: "账号" })).toBeInTheDocument();
  });

  it("shows the account usage and balance page to a mobile user", async () => {
    prepareApi();
    const billing = vi.spyOn(api.webAuth, "billing").mockResolvedValue({
      account_id: account.id, balance_units: 125_000_000, debt_units: 0,
      monthly_subscription: { month_key: "2026-11", quota_fen: 200, used_units: 75_000_000, reserved_units: 0, remaining_units: 125_000_000 },
      input_price_fen_per_million: 100, output_price_fen_per_million: 200,
      transactions: [], currency: "CNY", balance_unit: "1e-8 CNY",
    });
    const adminPrice = vi.spyOn(api.webAuth, "adminBillingPrice");
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));

    fireEvent.click(screen.getByRole("button", { name: "用量" }));
    expect(await screen.findByRole("heading", { name: "用量与余额" })).toBeInTheDocument();
    expect(await screen.findByText("可用余额")).toBeInTheDocument();
    expect(billing).toHaveBeenCalledExactlyOnceWith();
    expect(adminPrice).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "计费管理" })).not.toBeInTheDocument();
  });

  it("lets mobile admins use the same subscription page as regular users", async () => {
    prepareApi();
    const admin = { ...account, role: "admin" as const };
    vi.mocked(api.webAuth.me).mockResolvedValue({ account: admin });
    const grant = {
      account_id: account.id, api_enabled: true, service_enabled: true, all_agents: false,
      allowed_agents: ["writer"], allowed_models: [], monthly_quota_fen: 1000,
      concurrency_limit: 2, revision: 1,
    };
    vi.spyOn(api.webAuth, "adminAuthorization").mockResolvedValue({ account, grant });
    const billing = vi.spyOn(api.webAuth, "billing").mockResolvedValue({
      account_id: admin.id, balance_units: 125_000_000, debt_units: 0, transactions: [],
      monthly_subscription: { month_key: "2026-11", quota_fen: 1000, used_units: 0, reserved_units: 0, remaining_units: 1_000_000_000 },
      input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY", balance_unit: "1e-8 CNY",
      topup_enabled: true, topup_amounts_fen: [1000],
      subscription_plans: [{ id: "plan-1", name: "Standard", price_fen: 9900, monthly_quota_fen: 12000, period_kind: "none", period_quota_fen: 0, active: true }],
    });
    const createSubscription = vi.spyOn(api.webAuth, "createBillingSubscription").mockResolvedValue({
      order: { id: "subscription-order-1", amount_fen: 9900, status: "pending", product_kind: "subscription", plan_name: "Standard", qr_data: "data:image/png;base64,cXJjb2Rl", created_at: "2026-11-16T00:00:00Z" },
    });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));

    expect(screen.queryByRole("button", { name: "计费管理" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "用量" }));
    expect(await screen.findByRole("heading", { name: "用量与余额" })).toBeInTheDocument();
    expect(billing).toHaveBeenCalledExactlyOnceWith();
    fireEvent.click(await screen.findByRole("button", { name: "扫码订阅 / 续费" }));
    await waitFor(() => expect(createSubscription).toHaveBeenCalledWith("plan-1"));
    expect(await screen.findByAltText("微信支付收款二维码")).toHaveAttribute("src", "data:image/png;base64,cXJjb2Rl");
  });

  it("checks Android releases and opens the system installer for a verified update", async () => {
    prepareApi();
    mobileUpdaterMocks.isAndroidApp.mockReturnValue(true);
    mobileUpdaterMocks.getInstalledAndroidAppInfo.mockResolvedValue({ version: "0.2.75", versionCode: 20075, updatesEnabled: true });
    mobileUpdaterMocks.checkForAndroidUpdate.mockResolvedValue({
      version: "0.2.75", versionCode: 20075, updatesEnabled: true, available: true,
      latestVersion: "0.2.76", latestVersionCode: 20076, downloadUrl: "HyperAgentApp.apk", sha256: "a".repeat(64), size: 1024,
    });
    mobileUpdaterMocks.downloadAndInstallAndroidUpdate.mockResolvedValue(undefined);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "账号" }));
    expect(await screen.findByText("v0.2.75")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "检查更新" }));
    expect(await screen.findByText("发现新版本 0.2.76。", { selector: "p" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下载并升级" }));
    await waitFor(() => expect(mobileUpdaterMocks.downloadAndInstallAndroidUpdate).toHaveBeenCalledWith(expect.objectContaining({ downloadUrl: "HyperAgentApp.apk" })));
    expect(await screen.findByText("安装程序已打开，请确认安装。", { selector: "p" })).toBeInTheDocument();
  });

  it("registers with an invitation code and directs the user to email verification", async () => {
    vi.spyOn(api.webAuth, "me").mockRejectedValue(new ApiError("Unauthorized", null, 401));
    const register = vi.spyOn(api.webAuth, "register").mockResolvedValue({ message: "submitted" });
    render(<I18nProvider><MobileApp /></I18nProvider>);

    fireEvent.click(await screen.findByRole("button", { name: "注册新账号" }));
    expect(screen.getByText("zhangyuesheng@hydrocoder.com")).toHaveAttribute("href", "mailto:zhangyuesheng@hydrocoder.com");
    fireEvent.change(screen.getByLabelText("账号"), { target: { value: "new-user" } });
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "new-user@example.test" } });
    fireEvent.change(screen.getByLabelText("显示名称"), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText("邀请码"), { target: { value: " ab12cd34ef56 " } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "long-registration-password" } });
    fireEvent.change(screen.getByLabelText("确认密码"), { target: { value: "long-registration-password" } });
    fireEvent.click(screen.getByRole("button", { name: "创建账号" }));

    expect(await screen.findByRole("status")).toHaveTextContent("请查收邮箱");
    expect(register).toHaveBeenCalledWith({ login: "new-user", email: "new-user@example.test", display_name: "New User", password: "long-registration-password", password_confirm: "long-registration-password", invite_code: "ab12cd34ef56" });
    expect(screen.queryByLabelText("邀请码")).not.toBeInTheDocument();
  });

  it("blocks iOS auth swipes at the page and form edges while allowing the form to scroll", async () => {
    vi.stubEnv(viteEnvName("IOS_APP"), "true");
    try {
      vi.spyOn(api.webAuth, "me").mockRejectedValue(new ApiError("Unauthorized", null, 401));
      const { container } = render(<I18nProvider><MobileApp /></I18nProvider>);
      await screen.findByRole("heading", { name: "登录" });
      const panel = container.querySelector<HTMLElement>(".mobile-auth-panel")!;
      const brand = container.querySelector(".mobile-brand")!;
      const swipe = (node: Element, from: number, to: number) => {
        touch(node, "touchstart", 100, from);
        return touch(node, "touchmove", 100, to).defaultPrevented;
      };
      Object.defineProperties(panel, { clientHeight: { value: 240 }, scrollHeight: { value: 480 } });
      expect(swipe(brand, 100, 80)).toBe(true);
      expect(swipe(panel, 100, 120)).toBe(true);
      expect(swipe(panel, 100, 80)).toBe(false);
      panel.scrollTop = 240;
      expect(swipe(panel, 100, 80)).toBe(true);
      expect(swipe(panel, 100, 120)).toBe(false);
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("hides the legacy voice-to-text controls and exposes one real-time voice button", async () => {
    prepareApi();
    vi.mocked(api.realtimeSpeechStatus).mockResolvedValue({ enabled: true });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));

    const voiceButton = await screen.findByRole("button", { name: "按住开始实时语音" });
    expect(voiceButton).toHaveClass("mobile-icon-button", "realtime-voice-button");
    expect(voiceButton.querySelector(".lucide-mic")).toBeInTheDocument();
    expect(document.querySelectorAll(".realtime-voice-button")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "语音输入" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "按住说话" })).not.toBeInTheDocument();
  });

  it("starts live speech while held and finishes it on release", async () => {
    prepareApi();
    vi.mocked(api.realtimeSpeechStatus).mockResolvedValue({ enabled: true });
    let callbacks!: RealtimeSpeechCallbacks;
    const stop = vi.fn().mockResolvedValue(undefined);
    vi.mocked(startRealtimeSpeech).mockImplementation(async (_id, receivedCallbacks) => {
      callbacks = receivedCallbacks;
      return { stop };
    });
    const transcribe = vi.spyOn(api, "transcribeVoiceInput");
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const input = await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(input, { target: { value: "已有文字" } });
    const button = await screen.findByRole("button", { name: "按住开始实时语音" });
    await waitFor(() => expect(api.realtimeSpeechStatus).toHaveBeenCalledWith(secondConversation.id));
    fireEvent.pointerDown(button, { pointerId: 1, button: 0, isPrimary: true });
    await waitFor(() => expect(startRealtimeSpeech).toHaveBeenCalledWith(secondConversation.id, expect.any(Object), expect.any(AbortSignal)));
    act(() => callbacks.onInterim("实时识别中"));
    expect(input).toHaveValue("已有文字 实时识别中");
    act(() => callbacks.onFinal("实时文本"));

    const releaseButton = await screen.findByRole("button", { name: "松开结束实时语音" });
    expect(releaseButton).toHaveAttribute("aria-pressed", "true");
    fireEvent.pointerUp(releaseButton, { pointerId: 1 });
    await waitFor(() => expect(stop).toHaveBeenCalledWith(false));
    expect(screen.getByRole("textbox")).toHaveValue("已有文字 实时文本");
    expect(transcribe).not.toHaveBeenCalled();
  });

  it("explains that real-time speech must be enabled before using its mobile button", async () => {
    prepareApi();
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });

    await waitFor(() => expect(screen.getByRole("button", { name: "请先在设置中启用千问云实时语音" })).toBeDisabled());
  });

  it.each(["tap", "move", "cancel"])("keeps text input separate from a %s voice gesture", async (gesture) => {
    prepareApi();
    vi.mocked(startRealtimeSpeech).mockClear();
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const input = await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.pointerDown(input, { pointerId: 1, button: 0, isPrimary: true, clientX: 30, clientY: 30 });
    if (gesture === "tap") fireEvent.pointerUp(input, { pointerId: 1 });
    if (gesture === "move") fireEvent.pointerMove(input, { pointerId: 1, clientX: 60, clientY: 30 });
    if (gesture === "cancel") fireEvent.pointerCancel(input, { pointerId: 1 });
    expect(startRealtimeSpeech).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { value: "正常输入" } });
    expect(screen.getByRole("textbox")).toHaveValue("正常输入");
  });

  it("opens settings on the account tab and shows the app version", async () => {
    prepareApi();
    render(<I18nProvider><MobileApp /></I18nProvider>);

    fireEvent.click(await screen.findByRole("button", { name: "设置" }));

    expect(screen.getByRole("button", { name: "账号" })).toHaveClass("selected");
    expect(screen.getByRole("heading", { name: "账号" })).toBeInTheDocument();
  });

  it("checks Android releases and opens the system installer for a verified update", async () => {
    prepareApi();
    mobileUpdaterMocks.isAndroidApp.mockReturnValue(true);
    mobileUpdaterMocks.getInstalledAndroidAppInfo.mockResolvedValue({ version: "0.2.75", versionCode: 20075, updatesEnabled: true });
    mobileUpdaterMocks.checkForAndroidUpdate.mockResolvedValue({
      version: "0.2.75", versionCode: 20075, updatesEnabled: true, available: true,
      latestVersion: "0.2.76", latestVersionCode: 20076, downloadUrl: "HyperAgentApp.apk", sha256: "a".repeat(64), size: 1024,
    });
    mobileUpdaterMocks.downloadAndInstallAndroidUpdate.mockResolvedValue(undefined);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));
    expect(await screen.findByText("v0.2.75")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "检查更新" }));
    expect(await screen.findByText("发现新版本 0.2.76。", { selector: "p" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下载并升级" }));
    await waitFor(() => expect(mobileUpdaterMocks.downloadAndInstallAndroidUpdate).toHaveBeenCalledWith(expect.objectContaining({ downloadUrl: "HyperAgentApp.apk" })));
    expect(await screen.findByText("安装程序已打开，请确认安装。", { selector: "p" })).toBeInTheDocument();
  });

  it("automatically dismisses informational notices after three seconds", async () => {
    prepareApi();
    const profile: Profile = { id: "gemini-profile", name: "Gemini", model: "gemini-model", is_default: true, provider: "google_genai", base_url: "", api_key_env: "", temperature: 0, api_key_configured: true };
    vi.mocked(api.profiles).mockResolvedValue([profile]);
    vi.spyOn(api.webAuth, "saveDefaultModel").mockResolvedValue({ default_model: { model_profile_id: profile.id, model_id: profile.model } });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "模型" }));
    const model = await screen.findByRole("button", { name: /gemini-model Gemini/ });
    vi.useFakeTimers();
    try {
      await act(async () => { fireEvent.click(model); await Promise.resolve(); });
      expect(screen.getByRole("status")).toHaveTextContent("模型选择已保存");

      await act(async () => { await vi.advanceTimersByTimeAsync(2999); });
      expect(screen.getByRole("status")).toHaveTextContent("模型选择已保存");
      await act(async () => { await vi.advanceTimersByTimeAsync(1); });
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("persists the mobile theme independently and follows system changes", async () => {
    prepareApi();
    let changed: (() => void) | undefined;
    const media = { matches: false, addEventListener: vi.fn((_event, callback) => { changed = callback; }), removeEventListener: vi.fn() };
    vi.stubGlobal("matchMedia", vi.fn(() => media));
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    const view = render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "账号" }));
    fireEvent.change(screen.getByLabelText("主题偏好"), { target: { value: "dark" } });
    expect(document.querySelector(".mobile-app")).toHaveAttribute("data-theme", "dark");
    view.unmount();
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    expect(document.querySelector(".mobile-app")).toHaveAttribute("data-theme", "dark");
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "账号" }));
    fireEvent.change(screen.getByLabelText("主题偏好"), { target: { value: "system" } });
    expect(document.querySelector(".mobile-app")).toHaveAttribute("data-theme", "light");
    act(() => { media.matches = true; changed?.(); });
    expect(document.querySelector(".mobile-app")).toHaveAttribute("data-theme", "dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    vi.unstubAllGlobals();
  });

  it("reports incorrect credentials instead of workspace expiry on rejected login", async () => {
    prepareApi();
    vi.mocked(api.webAuth.me).mockRejectedValue(new ApiError("Unauthorized", null, 401));
    vi.spyOn(api.webAuth, "login").mockRejectedValue(new ApiError("Invalid credentials", null, 401));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.change(await screen.findByLabelText("账号"), { target: { value: "wrong" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("账号或密码错误");
    expect(screen.getByRole("alert")).not.toHaveTextContent("工作区");
  });

  it("clears the selected project before another account authenticates, without reading the previous account project", async () => {
    prepareApi();
    const other = { ...account, id: "account-2", login: "other" };
    const otherProject = { ...project, id: "project-2", display_name: "Other workspace" };
    let currentAccount = account.id;
    vi.spyOn(api.webAuth, "logout").mockResolvedValue({ ok: true });
    vi.spyOn(api.webAuth, "login").mockImplementation(async () => {
      currentAccount = other.id;
      return { account: other };
    });
    vi.mocked(api.projects).mockImplementation(async () => currentAccount === account.id ? [project] : [otherProject]);
    const deniedReads: string[] = [];
    vi.mocked(api.conversations).mockImplementation(async (id) => {
      if (currentAccount === other.id && id !== otherProject.id) {
        deniedReads.push(id);
        throw new ApiError("Project not found", null, 404);
      }
      return currentAccount === account.id ? [secondConversation] : [];
    });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "账号" }));
    fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
    fireEvent.change(await screen.findByLabelText("账号"), { target: { value: "other" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "password" } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));
    await screen.findByRole("option", { name: "Other workspace" });
    await waitFor(() => expect(screen.getByRole("combobox", { name: "项目" })).toHaveValue(otherProject.id));
    expect(deniedReads).toEqual([]);
    expect(screen.queryByRole("option", { name: "Demo" })).not.toBeInTheDocument();
    expect(screen.queryByText("Project not found")).not.toBeInTheDocument();
  });

  it("does not send Enter while composing Chinese, including legacy keyCode 229", async () => {
    prepareApi();
    const send = vi.spyOn(api, "send").mockImplementation(() => new Promise(() => {}));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const input = await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(input, { target: { value: "zhongwen" } });
    fireEvent.compositionStart(input);
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    expect(send).not.toHaveBeenCalled();
    expect(input).toHaveValue("zhongwen");
    fireEvent.compositionEnd(input);
    fireEvent.change(input, { target: { value: "中文" } });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 229 });
    expect(send).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(send).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(send).toHaveBeenCalledWith(secondConversation.id, "中文", ["builtin:web-access"], [], undefined, undefined, undefined, false);
  });

  it("sends the selected reasoning level as a per-Run override", async () => {
    prepareApi();
    const profile: Profile = {
      id: "reasoning-profile",
      name: "OpenAI compatible",
      provider: "openai_compatible",
      model: "reasoning-model",
      base_url: "https://models.example.test/v1",
      api_key_env: "API_KEY",
      temperature: 0.2,
      request_protocol: "chat_completions",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [
            { id: "low", label: "Low", parameters: { reasoning_effort: "low" } },
            { id: "high", label: "High", parameters: { reasoning_effort: "high" } },
          ],
        },
      },
      is_default: true,
      api_key_configured: true,
    };
    const conversation = { ...secondConversation, model_profile_id: profile.id, model_id: profile.model };
    vi.mocked(api.profiles).mockResolvedValue([profile]);
    vi.mocked(api.webAuth.defaultModel).mockResolvedValue({ default_model: { model_profile_id: profile.id, model_id: profile.model } });
    vi.mocked(api.profileModels).mockResolvedValue({
      base_url: profile.base_url,
      models: [profile.model],
      capabilities: [{
        model_id: profile.model,
        reasoning_levels_by_protocol: { chat_completions: "low" },
        reasoning_level_exclusions_by_protocol: {},
      } as never],
    });
    vi.mocked(api.conversation).mockResolvedValue(baseDetail(conversation));
    const send = vi.spyOn(api, "send").mockImplementation(() => new Promise(() => {}));

    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const reasoningPicker = await screen.findByRole("combobox", { name: "推理强度" });
    expect(reasoningPicker).toHaveDisplayValue("Low");
    fireEvent.change(reasoningPicker, { target: { value: "high" } });
    fireEvent.change(screen.getByRole("textbox", { name: "发送消息给HyperAgent" }), { target: { value: "Think carefully" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(send).toHaveBeenCalledWith(conversation.id, "Think carefully", ["builtin:web-access"], [], undefined, undefined, "high", false);
  });

  it("keeps the reasoning selection with its conversation on mobile", async () => {
    prepareApi();
    const profile: Profile = {
      id: "reasoning-profile",
      name: "OpenAI compatible",
      provider: "openai_compatible",
      model: "reasoning-model",
      base_url: "https://models.example.test/v1",
      api_key_env: "API_KEY",
      temperature: 0.2,
      request_protocol: "chat_completions",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [
            { id: "low", label: "Low", parameters: { reasoning_effort: "low" } },
            { id: "high", label: "High", parameters: { reasoning_effort: "high" } },
          ],
        },
      },
      is_default: true,
      api_key_configured: true,
    };
    const readyConversation = { ...secondConversation, model_profile_id: profile.id, model_id: profile.model };
    const otherConversation = { ...secondConversation, id: "chat-3", title: "Other chat", model_profile_id: profile.id, model_id: profile.model };
    vi.mocked(api.profiles).mockResolvedValue([profile]);
    vi.mocked(api.webAuth.defaultModel).mockResolvedValue({ default_model: { model_profile_id: profile.id, model_id: profile.model } });
    vi.mocked(api.profileModels).mockResolvedValue({
      base_url: profile.base_url,
      models: [profile.model],
      capabilities: [{ model_id: profile.model, reasoning_levels_by_protocol: { chat_completions: "low" }, reasoning_level_exclusions_by_protocol: {} } as never],
    });
    vi.mocked(api.conversations).mockResolvedValue([readyConversation, otherConversation]);
    vi.mocked(api.conversation).mockImplementation(async (id) => baseDetail(id === otherConversation.id ? otherConversation : readyConversation));
    const send = vi.spyOn(api, "send").mockImplementation(() => new Promise(() => {}));

    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const reasoningPicker = await screen.findByRole("combobox", { name: "推理强度" });
    expect(reasoningPicker).toHaveDisplayValue("Low");
    fireEvent.change(reasoningPicker, { target: { value: "high" } });
    expect(reasoningPicker).toHaveDisplayValue("High");

    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Other chat/ }));
    expect(await screen.findByRole("combobox", { name: "推理强度" })).toHaveDisplayValue("Low");

    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    expect(await screen.findByRole("combobox", { name: "推理强度" })).toHaveDisplayValue("High");

    const currentReasoningPicker = screen.getByRole("combobox", { name: "推理强度" });
    fireEvent.change(currentReasoningPicker, { target: { value: "" } });
    expect(currentReasoningPicker).toHaveDisplayValue("默认");
    fireEvent.change(screen.getByRole("textbox", { name: "发送消息给HyperAgent" }), { target: { value: "Use API default" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(send).toHaveBeenCalledWith(readyConversation.id, "Use API default", ["builtin:web-access"], [], undefined, undefined, undefined, true);
  });

  it("keeps the previous folder and breadcrumb together when navigation fails", async () => {
    prepareApi();
    vi.spyOn(api, "tree").mockResolvedValueOnce({ items: [{ name: "folder", path: "folder", kind: "directory" }, { name: "root.txt", path: "root.txt", kind: "file" }] } as never)
      .mockRejectedValueOnce(new Error("Directory offline"))
      .mockResolvedValueOnce({ items: [{ name: "nested.txt", path: "folder/nested.txt", kind: "file" }] } as never)
      .mockRejectedValueOnce(new Error("Root offline"));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "文件" }));
    fireEvent.click(await screen.findByRole("button", { name: "folder" }));
    await screen.findByText("Directory offline");
    expect(document.querySelector(".mobile-file-breadcrumb")).not.toHaveTextContent("folder");
    expect(screen.getByRole("button", { name: "root.txt" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "folder" }));
    await screen.findByRole("button", { name: "nested.txt" });
    expect(document.querySelector(".mobile-file-breadcrumb")).toHaveTextContent("folder");
    expect(screen.queryByRole("button", { name: "root.txt" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "文件" }));
    await screen.findByText("Root offline");
    expect(document.querySelector(".mobile-file-breadcrumb")).toHaveTextContent("folder");
    expect(screen.getByRole("button", { name: "nested.txt" })).toBeInTheDocument();
  });

  it("discards all three previous project capability catalogs after switching projects", async () => {
    prepareApi();
    const other = { ...project, id: "project-other", display_name: "Other" };
    vi.mocked(api.projects).mockResolvedValue([project, other]);
    let resolveAgents!: (value: Awaited<ReturnType<typeof api.availableAgents>>) => void;
    let resolveSkills!: (value: Awaited<ReturnType<typeof api.availableSkills>>) => void;
    let resolveMcp!: (value: Awaited<ReturnType<typeof api.availableMcpServers>>) => void;
    const oldAgents = new Promise<Awaited<ReturnType<typeof api.availableAgents>>>((resolve) => { resolveAgents = resolve; });
    const oldSkills = new Promise<Awaited<ReturnType<typeof api.availableSkills>>>((resolve) => { resolveSkills = resolve; });
    const oldMcp = new Promise<Awaited<ReturnType<typeof api.availableMcpServers>>>((resolve) => { resolveMcp = resolve; });
    vi.mocked(api.availableAgents).mockImplementation((id) => id === project.id ? oldAgents : Promise.resolve({ effective_agents: [{ name: "new-agent", status: "ready" }] } as never));
    vi.mocked(api.availableSkills).mockImplementation((id) => id === project.id ? oldSkills : Promise.resolve({ effective_skills: [{ name: "new-skill", scope: "project", status: "ready" }] } as never));
    vi.mocked(api.availableMcpServers).mockImplementation((id) => id === project.id ? oldMcp : Promise.resolve({ servers: [{ server_id: "new-mcp", scope: "project", status: "ready", enabled: true, trusted: true }] } as never));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.change(screen.getByRole("combobox", { name: "项目" }), { target: { value: other.id } });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "工具与能力" }));
    await screen.findByRole("option", { name: "new-agent" });
    await act(async () => {
      resolveAgents({ effective_agents: [{ name: "old-agent", status: "ready" }] } as never);
      resolveSkills({ effective_skills: [{ name: "old-skill", scope: "project", status: "ready" }] } as never);
      resolveMcp({ servers: [{ server_id: "old-mcp", scope: "project", status: "ready", enabled: true, trusted: true }] } as never);
    });
    expect(screen.getByRole("option", { name: "new-agent" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "new-skill" })).toBeInTheDocument();
    expect(screen.getByText("new-mcp")).toBeInTheDocument();
    expect(screen.queryByText(/old-agent|old-skill|old-mcp/)).not.toBeInTheDocument();
  });

  it.each([false, true])("does not reopen an obsolete new chat after project navigation (return=%s)", async (returnToOriginal) => {
    prepareApi();
    const other = { ...project, id: "project-other", display_name: "Other" };
    vi.mocked(api.projects).mockResolvedValue([project, other]);
    let resolveCreate!: (value: Conversation) => void;
    vi.spyOn(api, "createConversation").mockReturnValue(new Promise((resolve) => { resolveCreate = resolve; }));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "新建会话" }));
    fireEvent.change(screen.getByRole("combobox", { name: "项目" }), { target: { value: other.id } });
    if (returnToOriginal) fireEvent.change(screen.getByRole("combobox", { name: "项目" }), { target: { value: project.id } });
    await act(async () => { resolveCreate(secondConversation); });
    expect(screen.getByRole("combobox", { name: "项目" })).toHaveValue(returnToOriginal ? project.id : other.id);
    expect(screen.queryByRole("button", { name: "会话操作" })).not.toBeInTheDocument();
    expect(api.conversation).not.toHaveBeenCalled();
  });

  it("keeps successful attachments when another upload fails, even if success arrives later", async () => {
    prepareApi();
    const attachment = { id: "good-upload", original_name: "good.txt", media_type: "text/plain", byte_size: 2, kind: "file", width: null, height: null, created_at: "now" } as const;
    let resolveUpload!: (value: typeof attachment) => void;
    vi.spyOn(api, "uploadFileAttachment").mockImplementation((_id, file) => file.name === "bad.txt"
      ? Promise.reject(new Error("File rejected"))
      : new Promise((resolve) => { resolveUpload = resolve; }));
    vi.spyOn(api, "send").mockImplementation(() => new Promise(() => {}));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [new File(["ok"], "good.txt", { type: "text/plain" }), new File(["bad"], "bad.txt", { type: "text/plain" })] } });
    await act(async () => {});
    expect(screen.getByRole("button", { name: "发送消息" })).toBeDisabled();
    await act(async () => { resolveUpload(attachment); });
    expect(screen.getByText("good.txt")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("bad.txt");
    expect(screen.getByRole("alert")).toHaveTextContent("File rejected");
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(api.send).toHaveBeenCalledWith(secondConversation.id, "", ["builtin:web-access"], [attachment.id], undefined, undefined, undefined, false);
  });

  it("pauses transcript following while reading history and resumes when scrolled to the bottom", async () => {
    prepareApi();
    const handlers: Array<(event: RunEvent) => void> = [];
    vi.mocked(api.events).mockImplementation((_id, handler) => { handlers.push(handler); return { close: vi.fn() }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Running chat/ }));
    await screen.findByRole("button", { name: "会话操作" });
    const transcript = document.querySelector<HTMLElement>(".mobile-transcript")!;
    Object.defineProperty(transcript, "scrollHeight", { configurable: true, value: 2000 });
    Object.defineProperty(transcript, "clientHeight", { configurable: true, value: 600 });
    transcript.scrollTop = 100; fireEvent.scroll(transcript);
    await act(async () => { handlers[0]({ kind: "assistant_delta", sequence: 1, payload: { text: "First token" } }); });
    expect(transcript.scrollTop).toBe(100);
    transcript.scrollTop = 1400; fireEvent.scroll(transcript);
    Object.defineProperty(transcript, "scrollHeight", { configurable: true, value: 2100 });
    await act(async () => { handlers[0]({ kind: "assistant_delta", sequence: 2, payload: { text: " second token" } }); });
    expect(transcript.scrollTop).toBe(2100);
  });

  it("does not let a previous conversation's upload finish or clear a newer upload", async () => {
    prepareApi();
    const other = { ...secondConversation, id: "other-ready", title: "Other ready" };
    vi.mocked(api.conversations).mockResolvedValue([secondConversation, other]);
    vi.mocked(api.conversation).mockImplementation(async (id) => baseDetail(id === other.id ? other : secondConversation));
    type Attachment = Awaited<ReturnType<typeof api.uploadFileAttachment>>;
    let resolveFirst!: (value: Attachment) => void;
    let resolveSecond!: (value: Attachment) => void;
    vi.spyOn(api, "uploadFileAttachment").mockImplementation((id) => new Promise((resolve) => {
      if (id === secondConversation.id) resolveFirst = resolve;
      else resolveSecond = resolve;
    }));
    const attachment = { id: "upload-a", original_name: "a.txt", media_type: "text/plain", byte_size: 1, kind: "file", width: null, height: null, created_at: "now" } as const;
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [new File(["a"], "a.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Other ready/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [new File(["b"], "b.txt", { type: "text/plain" })] } });
    await act(async () => { resolveFirst(attachment); });
    expect(screen.getByText("正在上传...")).toBeInTheDocument();
    expect(screen.queryByText("a.txt")).not.toBeInTheDocument();
    await act(async () => { resolveSecond({ ...attachment, id: "upload-b", original_name: "b.txt" }); });
    expect(screen.getByText("b.txt")).toBeInTheDocument();
    expect(screen.queryByText("正在上传...")).not.toBeInTheDocument();
  });

  it("syncs remote names and new chats without replacing a running reply or draft", async () => {
    prepareApi();
    let push!: (event: RuntimeRunEvent) => void;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close: vi.fn() }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const input = await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(input, { target: { value: "Unsent draft" } });
    const renamed = { ...secondConversation, title: "Renamed on Web" };
    vi.mocked(api.projects).mockResolvedValue([{ ...project, display_name: "Renamed project" }]);
    vi.mocked(api.conversations).mockResolvedValue([firstConversation, renamed, { ...secondConversation, id: "web-new", title: "Created on Web" }]);
    act(() => push({ kind: "workspace.catalog.changed", project_id: project.id }));
    await screen.findByText("Renamed on Web", { selector: ".mobile-topbar-title strong" });
    expect(input).toHaveValue("Unsent draft");
    expect(screen.getByText("Earlier reply")).toBeInTheDocument();
    expect(api.conversation).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    expect(await screen.findByRole("button", { name: /Created on Web/ })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "项目" })).toHaveTextContent("Renamed project");
  });

  it("leaves a remotely deleted selected conversation and reconciles project deletion on focus", async () => {
    prepareApi();
    let push!: (event: RuntimeRunEvent) => void;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close: vi.fn() }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    vi.mocked(api.conversations).mockResolvedValue([firstConversation]);
    vi.mocked(api.conversation).mockRejectedValue(new ApiError("Gone", null, 404));
    act(() => push({ kind: "workspace.catalog.changed", project_id: project.id, conversation_id: secondConversation.id }));
    await screen.findByText("当前会话已被归档或删除，会话列表已同步。");
    expect(screen.queryByRole("textbox", { name: "发送消息给HyperAgent" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Ready chat/ })).not.toBeInTheDocument();
    vi.mocked(api.projects).mockResolvedValue([]);
    vi.spyOn(api, "project").mockRejectedValue(new ApiError("Gone", null, 404));
    act(() => window.dispatchEvent(new Event("focus")));
    await screen.findByText("当前项目已被归档、移除或删除，项目列表已同步。");
    expect(screen.getByRole("combobox", { name: "项目" })).toHaveValue("");
    expect(screen.queryByRole("button", { name: /Running chat/ })).not.toBeInTheDocument();
  });

  it("creates a server project from an empty workspace and selects it", async () => {
    prepareApi();
    let created = false;
    vi.spyOn(api, "projects").mockImplementation(async () => created ? [project] : []);
    const create = vi.spyOn(api, "createWebProject").mockImplementation(async () => { created = true; return { project, conversations: [] }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "项目管理" }));
    await screen.findByText("暂无活跃项目，可点击 + 新建服务端项目。");
    fireEvent.click(screen.getByRole("button", { name: "新建服务端项目" }));
    fireEvent.change(screen.getByRole("textbox", { name: "项目名称" }), { target: { value: " Demo " } });
    fireEvent.submit(screen.getByRole("textbox", { name: "项目名称" }).closest("form")!);
    await waitFor(() => expect(create).toHaveBeenCalledWith("Demo"));
    await waitFor(() => expect(document.querySelector("#mobile-project")).toHaveValue(project.id));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Ready chat/ })).toBeInTheDocument();
  });

  it("renames, archives and restores a project while synchronizing the picker", async () => {
    prepareApi();
    let current = project;
    vi.spyOn(api, "projects").mockImplementation(async (status) => status === "archived" ? current.archived ? [current] : [] : current.archived ? [] : [current]);
    const rename = vi.spyOn(api, "renameProject").mockImplementation(async (_id, name) => current = { ...current, display_name: name });
    const archive = vi.spyOn(api, "archiveProject").mockImplementation(async () => current = { ...current, archived: true });
    const restore = vi.spyOn(api, "restoreProject").mockImplementation(async () => current = { ...current, archived: false });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "项目管理" }));
    fireEvent.click(await screen.findByRole("button", { name: "项目操作：Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "重命名" }));
    const renameInput = screen.getByRole("textbox", { name: "项目名称" });
    expect(renameInput).toHaveFocus();
    expect((renameInput as HTMLInputElement).selectionStart).toBe(0);
    expect((renameInput as HTMLInputElement).selectionEnd).toBe("Demo".length);
    fireEvent.change(renameInput, { target: { value: "Renamed" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(rename).toHaveBeenCalledWith(project.id, "Renamed"));
    fireEvent.click(await screen.findByRole("button", { name: "项目操作：Renamed" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "归档" }));
    expect(archive).not.toHaveBeenCalled();
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "归档" }));
    await waitFor(() => expect(document.querySelector("#mobile-project")).toHaveValue(""));
    expect(screen.queryByRole("button", { name: /Ready chat/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "已归档" }));
    fireEvent.click(await screen.findByRole("button", { name: "项目操作：Renamed" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "恢复" }));
    await waitFor(() => expect(restore).toHaveBeenCalledWith(project.id));
    await waitFor(() => expect(document.querySelector("#mobile-project")).toHaveValue(project.id));
    await waitFor(() => expect(screen.queryByText("Renamed", { selector: ".mobile-managed-project-name span" })).not.toBeInTheDocument());
  });

  it("confirms project deletion, preserves the selection on failure, and selects another project on success", async () => {
    prepareApi();
    const other = { ...project, id: "project-2", display_name: "Other" };
    let deleted = false;
    vi.spyOn(api, "projects").mockImplementation(async () => deleted ? [other] : [project, other]);
    const remove = vi.spyOn(api, "deleteProject").mockRejectedValueOnce(new Error("Project has an active run"))
      .mockImplementationOnce(async () => { deleted = true; return { ok: true }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "项目管理" }));
    fireEvent.click(await screen.findByRole("button", { name: "项目操作：Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("永久删除");
    expect(screen.getByRole("alertdialog")).toHaveTextContent("本地源文件夹不会被更改");
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "取消" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "项目操作：Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "删除数据" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Project has an active run");
    expect(document.querySelector("#mobile-project")).toHaveValue(project.id);
    fireEvent.click(screen.getByRole("button", { name: "项目操作：Demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "删除数据" }));
    await waitFor(() => expect(document.querySelector("#mobile-project")).toHaveValue(other.id));
    expect(remove).toHaveBeenCalledTimes(2);
  });

  it("refreshes the current folder and goes back through preview, parent folder and chat list", async () => {
    prepareApi();
    vi.spyOn(api, "tree").mockImplementation(async (_id, path) => ({ items: path ? [{ name: "photo.png", path: "folder/photo.png", kind: "file" }] : [{ name: "folder", path: "folder", kind: "directory" }, { name: ".hyperagent", path: ".hyperagent", kind: "directory" }] }) as never);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: /^文件$/ }));
    expect(screen.queryByRole("button", { name: ".hyperagent" })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "folder" }));
    await screen.findByRole("button", { name: "photo.png" });
    const list = document.querySelector(".mobile-file-list")!;
    vi.mocked(api.tree).mockClear();
    touch(list, "touchstart", 150, 100); touch(list, "touchmove", 150, 260); touch(list, "touchend", 150, 260);
    await waitFor(() => expect(api.tree).toHaveBeenCalledWith(project.id, "folder"));
    await waitFor(() => expect(list).toHaveAttribute("aria-busy", "false"));
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 1000);
    fireEvent.click(screen.getByRole("button", { name: "photo.png" }));
    fireEvent(window, new Event("hyperagent:back", { cancelable: true }));
    expect(screen.getByRole("button", { name: "photo.png" })).toBeInTheDocument();
    fireEvent(window, new Event("hyperagent:back", { cancelable: true }));
    await waitFor(() => expect(api.tree).toHaveBeenLastCalledWith(project.id, ""));
    await screen.findByRole("button", { name: "folder" });
    fireEvent(window, new Event("hyperagent:back", { cancelable: true }));
    expect(screen.getByRole("button", { name: /Ready chat/ })).toBeInTheDocument();
  });

  it("reveals project file deletion on left swipe and deletes only after confirmation", async () => {
    prepareApi();
    let deleted = false;
    vi.spyOn(api, "tree").mockImplementation(async () => ({ items: deleted ? [] : [{ name: "report.txt", path: "report.txt", kind: "file" }] }) as never);
    const remove = vi.spyOn(api, "deleteResource").mockImplementation(async () => { deleted = true; return { ok: true }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: /^文件$/ }));
    const row = await screen.findByRole("button", { name: "report.txt" });
    touch(row, "touchstart", 250, 200);
    touch(row, "touchmove", 140, 203);
    touch(row, "touchend", 140, 203);
    expect(row.style.transform).toBe("translateX(-88px)");
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 1000);
    const deleteButton = screen.getByRole("button", { name: "删除项目文件：report.txt" });
    fireEvent.click(deleteButton);
    expect(screen.getByRole("alertdialog")).toHaveTextContent("report.txt");
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(deleteButton);
    fireEvent.click(screen.getByRole("button", { name: /^删除$/ }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith(project.id, "report.txt"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "report.txt" })).not.toBeInTheDocument());
    clock.mockRestore();
  });

  it("keeps vertical scrolling and multitouch out of row actions and edge navigation", async () => {
    prepareApi();
    render(<I18nProvider><MobileApp /></I18nProvider>);
    const row = await screen.findByRole("button", { name: /Ready chat/ });
    touch(row, "touchstart", 200, 200);
    const vertical = touch(row, "touchmove", 204, 120);
    touch(row, "touchend", 204, 120);
    expect(vertical.defaultPrevented).toBe(false);
    expect(row.style.transform).toBe("translateX(0px)");
    touch(row, "touchstart", 250, 200); touch(row, "touchmove", 170, 200);
    touch(row, "touchmove", 140, 200, 2); touch(row, "touchend", 140, 200);
    expect(row.style.transform).toBe("translateX(0px)");
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 1000);
    fireEvent.click(row);
    await screen.findByRole("button", { name: "会话操作" });
    const transcript = document.querySelector(".mobile-transcript")!;
    touch(transcript, "touchstart", 10, 200); touch(transcript, "touchmove", 130, 200); touch(transcript, "touchcancel", 130, 200);
    expect(screen.getByRole("button", { name: "会话操作" })).toBeInTheDocument();
    touch(transcript, "touchstart", 10, 200, 2); touch(transcript, "touchmove", 130, 200, 2); touch(transcript, "touchend", 130, 200);
    expect(screen.getByRole("button", { name: "会话操作" })).toBeInTheDocument();
  });

  it("reveals a row action without opening the chat and deletes only after confirmation", async () => {
    prepareApi();
    const remove = vi.spyOn(api, "deleteConversation").mockResolvedValue({ ok: true });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    const row = await screen.findByRole("button", { name: /Ready chat/ });
    touch(row, "touchstart", 250, 200);
    touch(row, "touchmove", 140, 203);
    touch(row, "touchend", 140, 203);
    expect(row.style.transform).toBe("translateX(-88px)");
    fireEvent.click(row);
    expect(screen.queryByRole("button", { name: "会话操作" })).not.toBeInTheDocument();
    expect(remove).not.toHaveBeenCalled();
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 1000);
    fireEvent.click(screen.getByRole("button", { name: "删除会话：Ready chat" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("Ready chat");
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "删除会话：Ready chat" }));
    fireEvent.click(screen.getByRole("button", { name: /^删除$/ }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith(secondConversation.id));
    expect(screen.queryByRole("button", { name: /Ready chat/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Running chat/ })).toBeInTheDocument();
    clock.mockRestore();
  });

  it("refreshes only on release past the threshold at the top and handles cancellation", async () => {
    prepareApi();
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    const list = document.querySelector<HTMLElement>(".mobile-chat-list")!;
    vi.mocked(api.conversations).mockClear();
    touch(list, "touchstart", 150, 100);
    touch(list, "touchmove", 152, 150);
    touch(list, "touchend", 152, 150);
    expect(api.conversations).not.toHaveBeenCalled();
    list.scrollTop = 40;
    touch(list, "touchstart", 150, 100); touch(list, "touchmove", 150, 260); touch(list, "touchend", 150, 260);
    expect(api.conversations).not.toHaveBeenCalled();
    list.scrollTop = 0;
    touch(list, "touchstart", 150, 100); touch(list, "touchmove", 150, 260);
    expect(screen.getByText("松开刷新")).toBeInTheDocument();
    touch(list, "touchcancel", 150, 260);
    expect(api.conversations).not.toHaveBeenCalled();
    let finish!: (value: Conversation[]) => void;
    vi.mocked(api.conversations).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    touch(list, "touchstart", 150, 100); touch(list, "touchmove", 150, 260); touch(list, "touchend", 150, 260);
    expect(screen.getByText("正在刷新…")).toBeInTheDocument();
    touch(list, "touchstart", 150, 100); touch(list, "touchmove", 150, 260); touch(list, "touchend", 150, 260);
    expect(api.conversations).toHaveBeenCalledTimes(1);
    await act(async () => finish([firstConversation, secondConversation]));
    expect(screen.queryByText("正在刷新…")).not.toBeInTheDocument();
  });

  it("uses the same hierarchy for edge gestures and Android back, dismissing dialogs first", async () => {
    prepareApi();
    vi.spyOn(api, "tree").mockResolvedValue({ items: [{ name: "photo.png", path: "folder/photo.png", kind: "file" }] } as never);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    fireEvent.click(await screen.findByRole("button", { name: "会话操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "修改会话名称" }));
    const modalBack = new Event("hyperagent:back", { cancelable: true });
    fireEvent(window, modalBack);
    expect(modalBack.defaultPrevented).toBe(true);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "会话操作" })).toBeInTheDocument();
    const transcript = document.querySelector(".mobile-transcript")!;
    touch(transcript, "touchstart", 100, 200); touch(transcript, "touchmove", 220, 200); touch(transcript, "touchend", 220, 200);
    expect(screen.getByRole("button", { name: "会话操作" })).toBeInTheDocument();
    touch(transcript, "touchstart", 10, 200); touch(transcript, "touchmove", 120, 201); touch(transcript, "touchend", 120, 201);
    expect(await screen.findByRole("button", { name: /Ready chat/ })).toBeInTheDocument();
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 1000);
    fireEvent.click(screen.getByRole("button", { name: /^文件$/ }));
    fireEvent.click(await screen.findByRole("button", { name: "photo.png" }));
    fireEvent(window, new Event("hyperagent:back", { cancelable: true }));
    expect(screen.getByRole("button", { name: "photo.png" })).toBeInTheDocument();
    vi.mocked(api.tree).mockClear();
    const files = document.querySelector(".mobile-file-list")!;
    touch(files, "touchstart", 150, 100); touch(files, "touchmove", 150, 260); touch(files, "touchend", 150, 260);
    await waitFor(() => expect(api.tree).toHaveBeenCalledWith(project.id, ""));
    fireEvent(window, new Event("hyperagent:back", { cancelable: true }));
    expect(await screen.findByRole("button", { name: /Ready chat/ })).toBeInTheDocument();
    const rootBack = new Event("hyperagent:back", { cancelable: true });
    fireEvent(window, rootBack);
    expect(rootBack.defaultPrevented).toBe(false);
  });

  it("opens conversation attachments from the menu and locates the original message", async () => {
    prepareApi();
    const attachment = { id: "a1", original_name: "notes.png", media_type: "image/png", byte_size: 12, width: 10, height: 10, created_at: "2026-11-08T01:00:00Z" };
    vi.spyOn(api, "conversation").mockResolvedValue({ ...baseDetail(secondConversation), messages: [{ ...message, attachments: [attachment] }] });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const menuTrigger = await screen.findByRole("button", { name: "会话操作" });
    fireEvent.click(menuTrigger);
    fireEvent.pointerDown(screen.getByRole("region", { name: "会话消息" }), { pointerType: "touch" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    fireEvent.click(menuTrigger);
    fireEvent.blur(menuTrigger, { relatedTarget: null });
    fireEvent.click(screen.getByRole("menuitem", { name: "会话附件" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("notes.png");
    fireEvent.click(screen.getByRole("dialog").parentElement!);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(menuTrigger);
    fireEvent.click(screen.getByRole("menuitem", { name: "会话附件" }));
    fireEvent.click(screen.getByRole("button", { name: /定位附件/ }));
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-message-id", message.id));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("refreshes the mobile file list and highlights an attachment saved to the project", async () => {
    prepareApi();
    const attachment = { id: "a1", original_name: "notes.png", media_type: "image/png", byte_size: 12, width: 10, height: 10, created_at: "2026-11-08T01:00:00Z" };
    vi.spyOn(api, "conversation").mockResolvedValue({ ...baseDetail(secondConversation), messages: [{ ...message, attachments: [attachment] }] });
    const copy = vi.spyOn(api, "copyAttachmentToProject").mockResolvedValue({ path: "notes.png", revision: "1:11" });
    const tree = vi.spyOn(api, "tree").mockResolvedValue({ items: [{ name: "notes.png", path: "notes.png", kind: "file" }] } as never);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    fireEvent.click(await screen.findByRole("button", { name: "会话操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "会话附件" }));
    fireEvent.click(screen.getByRole("button", { name: "保存附件 notes.png 到当前工程" }));

    const savedFile = await screen.findByRole("button", { name: "notes.png" });
    expect(copy).toHaveBeenCalledWith(project.id, secondConversation.id, attachment.id, attachment.original_name, attachment.media_type);
    expect(tree).toHaveBeenCalledWith(project.id, "");
    expect(savedFile).toHaveClass("revealed");
  });

  it("opens a project image without reading it as text and returns to its folder", async () => {
    prepareApi();
    vi.spyOn(api, "tree").mockResolvedValue({ items: [{ name: "photo.png", path: "photo.png", kind: "file" }] } as never);
    vi.spyOn(api, "fetchBinaryUrl").mockResolvedValue(new Blob(["image-bytes"], { type: "image/png" }));
    const content = vi.spyOn(api, "resourceContent");
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "文件" }));
    fireEvent.click(await screen.findByRole("button", { name: "photo.png" }));
    expect(await screen.findByRole("img", { name: "photo.png" })).toBeInTheDocument();
    expect(content).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "关闭预览" }));
    expect(screen.getByRole("button", { name: "photo.png" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "photo.png" }));
    fireEvent.click(screen.getByRole("button", { name: "返回文件列表" }));
    expect(screen.getByRole("button", { name: "photo.png" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Ready chat/ })).not.toBeInTheDocument();
  });

  it("places HTML view controls in the file header", async () => {
    prepareApi();
    vi.spyOn(api, "tree").mockResolvedValue({ items: [{ name: "index.html", path: "index.html", kind: "file" }] } as never);
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "index.html", name: "index.html", media_type: "text/html", content: "<h1>Preview</h1>", revision: "r1", encoding: "utf-8" });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "文件" }));
    const fileList = await screen.findByRole("button", { name: "index.html" }).then(() => document.querySelector<HTMLElement>(".mobile-file-list")!);
    fileList.scrollTop = 240;
    fireEvent.click(await screen.findByRole("button", { name: "index.html" }));

    expect(document.querySelector<HTMLElement>(".mobile-file-preview")).not.toBe(fileList);
    expect(document.querySelector<HTMLElement>(".mobile-file-preview")?.scrollTop).toBe(0);
    const header = document.querySelector<HTMLElement>(".mobile-topbar")!;
    expect(within(header).getByRole("button", { name: "预览" })).toHaveAttribute("aria-pressed", "true");
    expect(within(header).getByRole("button", { name: "源码" })).toHaveAttribute("aria-pressed", "false");
    expect(Array.from(header.querySelectorAll("button")).map((button) => button.getAttribute("aria-label"))).toEqual([
      "返回文件列表", "下载文件", "预览", "源码", "关闭预览",
    ]);

    fireEvent.click(within(header).getByRole("button", { name: "源码" }));
    expect(await screen.findByText("<h1>Preview</h1>")).toBeInTheDocument();
    fireEvent.click(within(header).getByRole("button", { name: "预览" }));
    expect(await screen.findByTitle("index.html")).toBeInTheDocument();
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  function prepareApi() {
    vi.spyOn(api.webAuth, "me").mockResolvedValue({ account });
    vi.spyOn(api.webAuth, "defaultModel").mockResolvedValue({ default_model: null });
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "profileModels").mockResolvedValue({ base_url: "", models: [], capabilities: [] });
    vi.spyOn(api, "conversations").mockResolvedValue([firstConversation, secondConversation]);
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "interrupt", execute: "interrupt" });
    vi.spyOn(api, "availableAgents").mockResolvedValue({ effective_agents: [] } as never);
    vi.spyOn(api, "availableSkills").mockResolvedValue({ effective_skills: [] } as never);
    vi.spyOn(api, "availableMcpServers").mockResolvedValue({ servers: [] } as never);
    vi.spyOn(api, "conversation").mockImplementation(async (id) => baseDetail(id === firstConversation.id ? firstConversation : secondConversation));
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    vi.spyOn(api, "realtimeSpeechStatus").mockResolvedValue({ enabled: false });
  }

  it.each([null, { model_profile_id: "cached-profile", model_id: "cached-model" }])("lets the server resolve the default model after visiting an existing conversation (%j)", async (defaultModel) => {
    prepareApi();
    vi.mocked(api.webAuth.defaultModel).mockResolvedValue({ default_model: defaultModel });
    const created = { ...secondConversation, id: "new-chat", model_profile_id: "server-profile", model_id: "server-model" };
    const create = vi.spyOn(api, "createConversation").mockResolvedValue(created);
    vi.mocked(api.conversation).mockImplementation(async (id) => baseDetail(id === created.id ? created : secondConversation));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: "新建会话" }));
    await waitFor(() => expect(create).toHaveBeenCalledExactlyOnceWith(project.id, { title: "新对话" }));
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(created.id));
    expect(await screen.findByRole("textbox", { name: "发送消息给HyperAgent" })).toBeInTheDocument();
    expect(screen.queryByText("请先选择模型")).not.toBeInTheDocument();
  });

  it("preserves the account default after leaving a conversation instead of selecting the global default", async () => {
    prepareApi();
    const gemini: Profile = { id: "gemini-profile", name: "Gemini", model: "gemini-model", is_default: true, provider: "google_genai", base_url: "", api_key_env: "", temperature: 0, api_key_configured: true };
    const deepseek: Profile = { ...gemini, id: "deepseek-profile", name: "DeepSeek", model: "deepseek-flash", is_default: false, provider: "openai_compatible" };
    vi.mocked(api.profiles).mockResolvedValue([gemini, deepseek]);
    vi.mocked(api.webAuth.defaultModel).mockResolvedValue({ default_model: { model_profile_id: deepseek.id, model_id: deepseek.model } });
    vi.mocked(api.conversation).mockResolvedValue(baseDetail({ ...secondConversation, model_profile_id: gemini.id, model_id: gemini.model }));
    const save = vi.spyOn(api.webAuth, "saveDefaultModel").mockRejectedValueOnce(new Error("Save failed"))
      .mockResolvedValueOnce({ default_model: { model_profile_id: gemini.id, model_id: gemini.model } });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "模型" }));
    const deepseekRow = await screen.findByRole("button", { name: /deepseek-flash DeepSeek/ });
    const geminiRow = screen.getByRole("button", { name: /gemini-model Gemini/ });
    expect(deepseekRow).toHaveClass("selected");
    expect(geminiRow).not.toHaveClass("selected");
    fireEvent.click(geminiRow);
    await screen.findByText("Save failed");
    expect(deepseekRow).toHaveClass("selected");
    expect(geminiRow).not.toHaveClass("selected");
    fireEvent.click(geminiRow);
    await waitFor(() => expect(geminiRow).toHaveClass("selected"));
    expect(deepseekRow).not.toHaveClass("selected");
    expect(save).toHaveBeenLastCalledWith({ model_profile_id: gemini.id, model_id: gemini.model });
  });

  it("changes only the selected conversation model from chat and blocks changes during a run", async () => {
    prepareApi();
    const deepseek: Profile = { id: "deepseek-profile", name: "DeepSeek", model: "deepseek-flash", is_default: true, provider: "openai_compatible", base_url: "", api_key_env: "", temperature: 0, api_key_configured: true };
    const gemini: Profile = { ...deepseek, id: "gemini-profile", name: "Gemini", model: "gemini-model", is_default: false, provider: "google_genai" };
    let persistedModel = { model_profile_id: gemini.id, model_id: gemini.model };
    vi.mocked(api.profiles).mockResolvedValue([deepseek, gemini]);
    vi.mocked(api.webAuth.defaultModel).mockResolvedValue({ default_model: { model_profile_id: deepseek.id, model_id: deepseek.model } });
    vi.mocked(api.conversation).mockImplementation(async (id) => id === firstConversation.id
      ? baseDetail({ ...firstConversation, model_profile_id: deepseek.id, model_id: deepseek.model })
      : baseDetail({ ...secondConversation, ...persistedModel }));
    const update = vi.spyOn(api, "setConversationModel").mockImplementation(async (_id, model) => {
      persistedModel = { model_profile_id: model.model_profile_id || gemini.id, model_id: model.model_id || gemini.model };
      return { ...secondConversation, ...persistedModel } as Conversation;
    });
    const saveDefault = vi.spyOn(api.webAuth, "saveDefaultModel");
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.click(screen.getByRole("button", { name: "当前模型：gemini-model" }));
    fireEvent.click(await screen.findByRole("button", { name: /deepseek-flash DeepSeek/ }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(secondConversation.id, { model_profile_id: deepseek.id, model_id: deepseek.model }));
    expect(await screen.findByRole("button", { name: "当前模型：deepseek-flash" })).toBeInTheDocument();
    expect(saveDefault).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Running chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    expect(screen.getByRole("button", { name: "当前模型：deepseek-flash" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    expect(screen.getByRole("button", { name: "当前模型：deepseek-flash" })).toBeInTheDocument();
  });

  it("does not check the global default when the account default cannot be read", async () => {
    prepareApi();
    vi.mocked(api.profiles).mockResolvedValue([{ id: "gemini-profile", name: "Gemini", model: "gemini-model", is_default: true, provider: "google_genai", base_url: "", api_key_env: "", temperature: 0, api_key_configured: true }]);
    vi.mocked(api.webAuth.defaultModel).mockRejectedValue(new Error("Unavailable"));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "模型" }));
    expect(await screen.findByRole("button", { name: /gemini-model Gemini/ })).not.toHaveClass("selected");
  });

  it("keeps a delayed send response out of another conversation", async () => {
    prepareApi();
    let resolveSend!: (result: SendResult) => void;
    vi.spyOn(api, "send").mockReturnValue(new Promise((resolve) => { resolveSend = resolve; }));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const input = await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(input, { target: { value: "Only for ready chat" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Running chat/ }));
    await screen.findByText("Running chat", { selector: ".mobile-topbar-title strong" });
    await act(async () => resolveSend({ message: { ...message, id: "sent", role: "user", content: "Only for ready chat" }, run: { id: "new-run", status: "running", trigger_message_id: "sent", sequence: 1 } as Run, queued: false }));
    expect(document.querySelector(".mobile-transcript")).not.toHaveTextContent("Only for ready chat");
    expect(screen.getByRole("textbox", { name: "发送消息给HyperAgent" })).toBeEnabled();
  });

  it("shows connection feedback above the composer without hiding the reply", async () => {
    prepareApi();
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Running chat/ }));
    await screen.findByRole("button", { name: "停止回复" });
    await act(async () => window.dispatchEvent(new Event("offline")));
    expect(screen.getByText(/网络连接已中断/)).toHaveAttribute("role", "status");
    expect(screen.getByText("Earlier reply")).toBeInTheDocument();
    act(() => window.dispatchEvent(new Event("online")));
    expect(screen.getByText(/正在同步回复/)).toHaveAttribute("role", "status");
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    await screen.findByRole("button", { name: "会话操作" });
    expect(screen.queryByText(/正在同步回复/)).not.toBeInTheDocument();
  });

  it("settles a failed run even when no end event follows", async () => {
    prepareApi();
    const listeners = new Set<(event: RunEvent) => void>();
    vi.spyOn(api, "events").mockImplementation((_id, handler) => { listeners.add(handler); return { close: () => listeners.delete(handler) }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Running chat/ }));
    await screen.findByRole("button", { name: "停止回复" });
    vi.spyOn(api, "conversation").mockResolvedValue({ ...baseDetail(firstConversation), conversation: { ...firstConversation, active_run_status: null }, runs: [] });
    act(() => [...listeners].forEach((listener) => listener({ kind: "error", sequence: 1, payload: { message: "Model failed" } })));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "发送消息给HyperAgent" })).toBeEnabled());
    expect(screen.getByRole("alert")).toHaveTextContent("Model failed");
  });

  it("clears the expired session and returns to login when sending is unauthorized", async () => {
    prepareApi();
    vi.spyOn(api, "send").mockRejectedValue(new ApiError("Authentication required", null, 401));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const input = await screen.findByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(input, { target: { value: "Keep my draft" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("登录状态已失效");
    expect(await screen.findByLabelText("账号")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "发送消息给HyperAgent" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Ready chat/ })).not.toBeInTheDocument();
  });

  it("clears the local session when the server logout request fails", async () => {
    prepareApi();
    vi.spyOn(api.webAuth, "logout").mockRejectedValue(new ApiError("Authentication required", null, 401));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "账号" }));
    fireEvent.click(screen.getByRole("button", { name: "退出登录" }));
    expect(await screen.findByLabelText("账号")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Ready chat/ })).not.toBeInTheDocument();
  });

  it("ignores duplicate replay frames and keeps streamed output after completion refresh fails", async () => {
    prepareApi();
    const listeners = new Set<(event: RunEvent) => void>();
    vi.spyOn(api, "events").mockImplementation((_id, handler) => { listeners.add(handler); return { close: () => listeners.delete(handler) }; });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Running chat/ }));
    await screen.findByRole("button", { name: "停止回复" });
    const delta: RunEvent = { kind: "assistant_delta", sequence: 1, payload: { text: "Unique reply" } };
    act(() => [...listeners].forEach((listener) => { listener(delta); listener(delta); }));
    expect(document.querySelector(".mobile-transcript")).not.toHaveTextContent("Unique replyUnique reply");
    vi.spyOn(api, "conversation").mockRejectedValue(new Error("Offline"));
    act(() => [...listeners].forEach((listener) => listener({ kind: "completed", sequence: 2, payload: {} })));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "发送消息给HyperAgent" })).toBeEnabled());
    expect(screen.getByText("Unique reply")).toBeInTheDocument();
  });

  it("defaults to Chinese, lets the user switch language, and unlocks input in another chat", async () => {
    prepareApi();
    const send = vi.spyOn(api, "send").mockImplementation(() => new Promise(() => {}));
    render(<I18nProvider><MobileApp /></I18nProvider>);

    expect(await screen.findByRole("button", { name: /Running chat/ })).toBeInTheDocument();
    expect(screen.getAllByText("会话").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /Running chat/ }));
    expect(await screen.findByRole("textbox", { name: "发送消息给HyperAgent" })).toBeEnabled();
    const followUp = screen.getByRole("textbox", { name: "发送消息给HyperAgent" });
    fireEvent.change(followUp, { target: { value: "补充要求" } });
    expect(document.querySelector(".mobile-composer button[type=submit]")).toBeEnabled();
    expect(document.querySelector(".mobile-composer .stop")).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(send).toHaveBeenCalledWith(firstConversation.id, "补充要求", ["builtin:web-access"], [], undefined, undefined, undefined, false);
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));

    expect(await screen.findByRole("textbox", { name: "发送消息给HyperAgent" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "返回会话列表" }));
    fireEvent.click(screen.getAllByRole("button", { name: "设置" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "English" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Account" })).toBeInTheDocument());
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("en-US");
  });

  it("renders formulas in both message roles while preserving literal formulas in code", async () => {
    prepareApi();
    vi.spyOn(api, "conversation").mockResolvedValue({
      ...baseDetail(secondConversation),
      messages: [
        { ...message, id: "math-user", role: "user", content: "求解 $x^2$\n\n$$\n\\frac{1}{2}+x=3\n$$" },
        { ...message, id: "math-assistant", content: "结果 $x=2.5$\n\n$$\n\\int_0^1 x^2\\,dx=\\frac{1}{3}\n$$\n\n```text\n$x$ and $$y$$\n```" },
      ],
    });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));

    await waitFor(() => {
      for (const role of ["is-user", "is-assistant"]) {
        const bubble = document.querySelector(`.mobile-message.${role}`);
        expect(bubble?.querySelectorAll(".katex")).toHaveLength(2);
        expect(bubble?.querySelectorAll(".katex-display")).toHaveLength(1);
      }
    });
    const code = document.querySelector(".mobile-message pre code");
    expect(code).toHaveTextContent("$x$ and $$y$$");
    expect(code?.querySelector(".katex")).toBeNull();
  });

  it("offers rename, scheduled task, and delete actions from the conversation header", async () => {
    prepareApi();
    const rename = vi.spyOn(api, "renameConversation").mockResolvedValue({ ...secondConversation, title: "Renamed chat" });
    const schedules = vi.spyOn(api, "schedules").mockResolvedValue([]);
    vi.spyOn(api, "previewSchedule").mockResolvedValue({ next_runs: [] });
    const remove = vi.spyOn(api, "deleteConversation").mockResolvedValue({ ok: true });
    render(<I18nProvider><MobileApp /></I18nProvider>);

    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    fireEvent.click(await screen.findByRole("button", { name: "会话操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "修改会话名称" }));
    const renameInput = screen.getByLabelText("会话名称");
    expect(renameInput).toHaveFocus();
    expect((renameInput as HTMLInputElement).selectionStart).toBe(0);
    expect((renameInput as HTMLInputElement).selectionEnd).toBe(secondConversation.title.length);
    fireEvent.change(renameInput, { target: { value: "Renamed chat" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    await waitFor(() => expect(rename).toHaveBeenCalledWith(secondConversation.id, "Renamed chat"));
    expect(await screen.findByText("Renamed chat")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "会话操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "定时任务" }));
    await waitFor(() => expect(schedules).toHaveBeenCalled());
    expect(document.querySelector(".schedule-dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "关闭" }));
    await waitFor(() => expect(document.querySelector(".schedule-dialog")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "会话操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "删除" }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith(secondConversation.id));
    expect(await screen.findByRole("button", { name: /Running chat/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Renamed chat/ })).not.toBeInTheDocument();
  });

  it("keeps a saved default title unchanged after the locale is set", async () => {
    prepareApi();
    const defaultChat = { ...secondConversation, title: "New chat" };
    vi.spyOn(api, "conversations").mockResolvedValue([defaultChat]);
    vi.spyOn(api, "conversation").mockResolvedValue({ ...baseDetail(defaultChat), messages: [] });
    render(<I18nProvider><MobileApp /></I18nProvider>);

    fireEvent.click(await screen.findByRole("button", { name: /New chat/ }));
    await screen.findByRole("button", { name: "会话操作" });
    expect(screen.getByText("New chat", { selector: ".mobile-topbar-title strong" })).toBeInTheDocument();
  });

  it("restores full file access from Web policy after reconnecting, despite denied host commands", async () => {
    prepareApi();
    const fullPolicy = { execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "allow", execute: "deny" } as const;
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue(fullPolicy);
    const first = render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "工具与能力" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /完全访问/ })).toHaveAttribute("aria-checked", "true"));
    first.unmount();

    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "工具与能力" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /完全访问/ })).toHaveAttribute("aria-checked", "true"));
    expect(screen.getByText("deny")).toBeInTheDocument();
  });

  it("keeps the previous policy on save failure and displays the server policy on success", async () => {
    prepareApi();
    const save = vi.spyOn(api, "saveProjectPermissionPreset").mockRejectedValueOnce(new Error("Save failed"));
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    fireEvent.click(screen.getByRole("button", { name: "设置" }));
    fireEvent.click(screen.getByRole("button", { name: "工具与能力" }));
    const full = screen.getByRole("radio", { name: /完全访问/ });
    await waitFor(() => expect(full).toBeEnabled());
    fireEvent.click(full);
    expect(await screen.findByRole("alert")).toHaveTextContent("Save failed");
    expect(full).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("radio", { name: /受控访问/ })).toHaveAttribute("aria-checked", "true");

    save.mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "allow", execute: "deny" });
    fireEvent.click(full);
    await waitFor(() => expect(full).toHaveAttribute("aria-checked", "true"));
    expect(save).toHaveBeenLastCalledWith(project.id, "full_access");
  });

  it("lets a chat switch the current project's tool access preset", async () => {
    prepareApi();
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    const save = vi.spyOn(api, "saveConversationPermissionPreset").mockResolvedValue({ execution_backend: "filesystem", filesystem_read: "allow", filesystem_write: "allow", execute: "deny" });
    render(<I18nProvider><MobileApp /></I18nProvider>);
    fireEvent.click(await screen.findByRole("button", { name: /Ready chat/ }));
    const accessControl = await screen.findByRole("button", { name: "本会话权限: 受控访问" });
    expect(accessControl.querySelector("svg")).toHaveClass("lucide-hand");
    expect(accessControl.textContent).toBe("");
    fireEvent.click(accessControl);
    expect(screen.getByText("此设置只影响当前会话后续发起的运行。")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "完全访问" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(secondConversation.id, "full_access"));
    await waitFor(() => expect(accessControl).toHaveAttribute("aria-label", "本会话权限: 完全访问"));
    expect(accessControl).toHaveClass("full-access");
    expect(accessControl.querySelector("svg")).toHaveClass("lucide-shield-alert");
  });

  it("fetches conversations created on the web when the list refresh button is pressed", async () => {
    prepareApi();
    const chats = vi.mocked(api.conversations);
    render(<I18nProvider><MobileApp /></I18nProvider>);
    await screen.findByRole("button", { name: /Ready chat/ });
    chats.mockResolvedValue([firstConversation, secondConversation, { ...secondConversation, id: "web-chat", title: "Created on web" }]);
    const before = chats.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "刷新会话列表" }));
    expect(await screen.findByRole("button", { name: /Created on web/ })).toBeInTheDocument();
    expect(chats.mock.calls.length).toBe(before + 1);
    expect(chats).toHaveBeenLastCalledWith(project.id, "active");
  });
});
