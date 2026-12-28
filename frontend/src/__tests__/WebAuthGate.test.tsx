import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type WebAccessKey, type WebAccount, type WebPermissionRequest } from "../api";
import { WebAuthGate } from "../WebAuthGate";

vi.mock("../api", () => ({ api: { availableAgents: vi.fn(), profiles: vi.fn(), profileModels: vi.fn(), projects: vi.fn(), webAuth: {
  me: vi.fn(), register: vi.fn(), login: vi.fn(), loginMfa: vi.fn(), permissions: vi.fn(), billing: vi.fn(), adminBillingPrice: vi.fn(), saveAdminBillingPrice: vi.fn(), adminAccountBilling: vi.fn(), adjustAdminAccountBalance: vi.fn(), defaultModel: vi.fn(), saveDefaultModel: vi.fn(), changePassword: vi.fn(), accessKeys: vi.fn(), createAccessKey: vi.fn(), updateAccessKey: vi.fn(), revokeAccessKey: vi.fn(), smtpSettings: vi.fn(), testSmtpSettings: vi.fn(), adminPermissionRequests: vi.fn(), adminAccounts: vi.fn(), adminAuthorization: vi.fn(), saveAuthorization: vi.fn(), reviewPermission: vi.fn(), adminMfaStatus: vi.fn(), beginAdminMfaEnrollment: vi.fn(), confirmAdminMfaEnrollment: vi.fn(), disableAdminMfa: vi.fn(),
  logout: vi.fn(), verifyEmail: vi.fn(),
} } }));

const account = (role: "admin" | "user"): WebAccount => ({ id: "account-1", login: "tester", email: "tester@example.com", display_name: "Tester", role, status: "active", email_verified: true, api_enabled: true, mfa_enabled: false });
const permissions = { account: account("user"), grant: { account_id: "account-1", api_enabled: true, service_enabled: false, all_agents: false, allowed_agents: [], allowed_models: [], concurrency_limit: 1, revision: 1 }, projects: [], effective: { api_access: true, service_grant: false }, requests: [] };
const request = (id: string, status: string, kind: WebPermissionRequest["kind"] = "api_access"): WebPermissionRequest => ({ id, account_id: id, kind, payload: {}, status, created_at: "2026-10-29T00:00:00Z", reviewed_by: status === "pending" ? null : "admin", reviewed_at: status === "pending" ? null : "2026-10-29T00:01:00Z" });
const accessKey: WebAccessKey = { id: "key_123", name: "CI", display_prefix: "ha.key_123.", scopes: ["runs:create"], allowed_agents: null, project_ids: null, status: "active", created_at: "2026-10-29T00:00:00Z", expires_at: "2027-01-27T00:00:00Z", last_used_at: null, revoked_at: null };

describe("embedded Web account settings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.profiles).mockResolvedValue([]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "", models: [], capabilities: [] });
    vi.mocked(api.projects).mockResolvedValue([]);
    vi.mocked(api.webAuth.permissions).mockResolvedValue(permissions);
    vi.mocked(api.webAuth.billing).mockResolvedValue({ account_id: "account-1", balance_units: 125_000_000, input_price_fen_per_million: 125, output_price_fen_per_million: 375, currency: "CNY", balance_unit: "1e-8 CNY", transactions: [] });
    vi.mocked(api.webAuth.adminBillingPrice).mockResolvedValue({ input_price_fen_per_million: 125, output_price_fen_per_million: 375, currency: "CNY", unit: "per_million_tokens" });
    vi.mocked(api.webAuth.saveAdminBillingPrice).mockResolvedValue({ input_price_fen_per_million: 250, output_price_fen_per_million: 500, currency: "CNY", unit: "per_million_tokens", message: "saved" });
    vi.mocked(api.webAuth.adminAccountBilling).mockResolvedValue({ account_id: "account-1", balance_units: 125_000_000, transactions: [] });
    vi.mocked(api.webAuth.adjustAdminAccountBalance).mockResolvedValue({ account_id: "account-1", balance_units: 125_000_000, transactions: [] });
    vi.mocked(api.webAuth.defaultModel).mockResolvedValue({ default_model: null });
    vi.mocked(api.webAuth.saveDefaultModel).mockResolvedValue({ default_model: { model_profile_id: "profile-b", model_id: "model-b" } });
    vi.mocked(api.webAuth.changePassword).mockResolvedValue({ message: "Password changed. Please sign in again." });
    vi.mocked(api.webAuth.accessKeys).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.createAccessKey).mockResolvedValue({ access_key: "ha.key_123.secret-once", item: accessKey });
    vi.mocked(api.webAuth.revokeAccessKey).mockResolvedValue({ item: { ...accessKey, status: "revoked", revoked_at: "2026-10-29T01:00:00Z" } });
    vi.mocked(api.webAuth.updateAccessKey).mockResolvedValue({ item: { ...accessKey, scopes: ["runs:create", "sessions:read"] } });
    vi.mocked(api.webAuth.smtpSettings).mockResolvedValue({ host: "", port: 465, tls: "implicit", from_address: "", username: "", password: "", password_configured: false });
    vi.mocked(api.webAuth.adminMfaStatus).mockResolvedValue({ enabled: false });
    vi.mocked(api.webAuth.adminPermissionRequests).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.reviewPermission).mockResolvedValue({ request: request("request-1", "approved", "service_grant") });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({ account: account("admin"), grant: permissions.grant });
    vi.mocked(api.webAuth.saveAuthorization).mockImplementation(async (_id, grant) => ({ grant: { ...permissions.grant, ...grant, account_id: "account-1", revision: 2 } }));
    vi.mocked(api.availableAgents).mockResolvedValue({ effective_agents: [] } as never);
  });

  it("shows account permissions in the shared settings surface without exposing admin forms", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(screen.getByRole("heading", { name: "我的权限与资源" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "邮件服务（SMTP）" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "修改登录密码" })).toBeInTheDocument();
    expect(api.webAuth.billing).not.toHaveBeenCalled();
    expect(screen.queryByText("¥1.250000")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Web 后台导航")).not.toBeInTheDocument();
    expect(api.webAuth.me).not.toHaveBeenCalled();
  });

  it("keeps token price configuration out of authorization management", async () => {
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);

    expect(screen.queryByLabelText("输入 Token 单价")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("输出 Token 单价")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("月订阅额度（元）")).not.toBeInTheDocument();
    expect(api.webAuth.adminBillingPrice).not.toHaveBeenCalled();
  });

  it("shows password management and administrator MFA in the account settings", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("heading", { name: "修改登录密码" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "管理员 MFA" })).toBeInTheDocument();
  });

  it("keeps one default-model selector and saves only a model authorized for the account", async () => {
    const profileA = { id: "profile-a", name: "Provider A", provider: "openai_compatible" as const, model: "model-a", base_url: "https://a.example/v1", api_key_env: "KEY_A", temperature: 0.2, is_default: true, api_key_configured: true };
    const profileB = { id: "profile-b", name: "Provider B", provider: "anthropic" as const, model: "model-b", base_url: "https://b.example", api_key_env: "KEY_B", temperature: 0.2, is_default: false, api_key_configured: true };
    const authorizedScope = "profile:v1:profile-b:model-b";
    vi.mocked(api.profiles).mockResolvedValue([profileA, profileB]);
    vi.mocked(api.profileModels).mockImplementation(async (id) => ({
      base_url: id === profileA.id ? profileA.base_url : profileB.base_url,
      models: [id === profileA.id ? "model-a" : "model-b"],
      capabilities: [],
    }));
    vi.mocked(api.webAuth.permissions).mockResolvedValue({
      ...permissions,
      grant: { ...permissions.grant, service_enabled: true, allowed_models: [authorizedScope] },
      effective: { api_access: true, service_grant: true },
    });

    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    const selector = await screen.findByRole("combobox", { name: "个人默认模型" });
    expect(screen.getAllByLabelText("个人默认模型")).toHaveLength(1);
    expect(within(selector).getByRole("option", { name: "model-b" })).toBeInTheDocument();
    expect(within(selector).queryByRole("option", { name: "model-a" })).not.toBeInTheDocument();
    fireEvent.change(selector, { target: { value: authorizedScope } });
    fireEvent.click(screen.getByRole("button", { name: "保存默认模型" }));

    await waitFor(() => expect(api.webAuth.saveDefaultModel).toHaveBeenCalledWith({ model_profile_id: profileB.id, model_id: "model-b" }));
  });

  it("logs out from the account settings icon", async () => {
    const onAuthenticated = vi.fn();
    render(<WebAuthGate embedded embeddedAccount={account("user")} onAuthenticated={onAuthenticated} />);

    fireEvent.click(await screen.findByRole("button", { name: "退出登录" }));

    await waitFor(() => expect(api.webAuth.logout).toHaveBeenCalledOnce());
    expect(onAuthenticated).toHaveBeenCalledWith(null);
  });

  it("changes the current user's password and returns them to login", async () => {
    const onAuthenticated = vi.fn();
    render(<WebAuthGate embedded passwordOnly embeddedAccount={account("admin")} onAuthenticated={onAuthenticated} />);

    fireEvent.change(screen.getByLabelText("当前登录密码"), { target: { value: "current-password-123" } });
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "replacement-password-123" } });
    fireEvent.change(screen.getByLabelText("确认新密码"), { target: { value: "replacement-password-123" } });
    fireEvent.click(screen.getByRole("button", { name: "修改密码" }));

    await waitFor(() => expect(api.webAuth.changePassword).toHaveBeenCalledWith({
      current_password: "current-password-123",
      new_password: "replacement-password-123",
      new_password_confirm: "replacement-password-123",
    }));
    expect(onAuthenticated).toHaveBeenCalledWith(null);
    expect(await screen.findByLabelText("登录名")).toBeInTheDocument();
    expect(api.webAuth.permissions).not.toHaveBeenCalled();
    expect(api.webAuth.accessKeys).not.toHaveBeenCalled();
    expect(api.availableAgents).not.toHaveBeenCalled();
    expect(screen.queryByRole("heading", { name: "待处理授权申请" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "管理员 MFA" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "邮件服务（SMTP）" })).not.toBeInTheDocument();
  });

  it("shows the MFA challenge returned for an administrator login", async () => {
    vi.mocked(api.webAuth.me).mockRejectedValue(new Error("not logged in"));
    vi.mocked(api.webAuth.login).mockResolvedValue({ mfa_required: true, challenge_token: "challenge-token" });
    vi.mocked(api.webAuth.loginMfa).mockResolvedValue({ account: account("admin") });
    render(<WebAuthGate />);

    fireEvent.change(await screen.findByLabelText("登录名"), { target: { value: "admin" } });
    fireEvent.change(document.querySelector('input[type="password"]')!, { target: { value: "admin-password" } });
    fireEvent.click(screen.getAllByRole("button", { name: "登录" })[1]);
    expect(await screen.findByLabelText("验证器验证码或恢复码")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("验证器验证码或恢复码"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "验证并登录" }));
    await waitFor(() => expect(api.webAuth.loginMfa).toHaveBeenCalledWith("challenge-token", "123456"));
  });

  it("shows demo credentials only on the login screen", async () => {
    vi.mocked(api.webAuth.me).mockRejectedValue(new Error("not logged in"));
    render(<WebAuthGate />);

    expect(await screen.findByText("demouser")).toBeInTheDocument();
    expect(screen.getByText("Demouser@123")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "注册" })[0]);
    expect(screen.queryByText("demouser")).not.toBeInTheDocument();
    expect(screen.queryByText("Demouser@123")).not.toBeInTheDocument();
  });

  it("enrolls administrator MFA from the shared account settings page", async () => {
    vi.mocked(api.webAuth.beginAdminMfaEnrollment).mockResolvedValue({ secret: "JBSWY3DPEHPK3PXP", recovery_codes: ["ABC123"], otpauth_uri: "otpauth://totp/HyperAgent" });
    vi.mocked(api.webAuth.confirmAdminMfaEnrollment).mockResolvedValue({ enabled: true, message: "MFA enabled" });
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    fireEvent.change(await screen.findByLabelText("当前密码"), { target: { value: "admin-password" } });
    fireEvent.click(screen.getByRole("button", { name: "启用 MFA" }));
    expect(await screen.findByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("输入验证器验证码"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "确认并启用" }));
    await waitFor(() => expect(api.webAuth.confirmAdminMfaEnrollment).toHaveBeenCalledWith("123456"));
  });

  it("creates a permanent all-scope access Key on its dedicated page and shows plaintext once", async () => {
    vi.mocked(api.webAuth.permissions).mockResolvedValue({
      ...permissions,
      grant: { ...permissions.grant, service_enabled: true },
      effective: { api_access: true, service_grant: true },
    });
    render(<WebAuthGate embedded accessKeysOnly embeddedAccount={account("user")} />);

    fireEvent.change(await screen.findByLabelText("名称"), { target: { value: "CI" } });
    fireEvent.change(screen.getByLabelText("当前密码"), { target: { value: "current-password" } });
    const workspaceWrite = screen.getByRole("checkbox", { name: /写入工作区/ });
    expect(workspaceWrite).not.toBeChecked();
    fireEvent.click(workspaceWrite);
    fireEvent.click(screen.getByRole("button", { name: "创建 API Key" }));

    expect(await screen.findByText("ha.key_123.secret-once")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "复制 API Key" })).toBeInTheDocument();
    expect(screen.getByText("ha.key_123.…")).toBeInTheDocument();
    expect(api.webAuth.createAccessKey).toHaveBeenCalledWith(expect.objectContaining({
      name: "CI", password: "current-password", expires_in_days: null,
      scopes: ["catalog:read", "sessions:read", "sessions:create", "sessions:update", "sessions:delete", "runs:create", "runs:read", "runs:cancel", "approvals:decide", "attachments:read", "attachments:write", "agent-service:sync", "workspace:write"],
    }));
  });

  it("revokes an active access Key from its dedicated page", async () => {
    vi.mocked(api.webAuth.accessKeys).mockResolvedValue({ items: [accessKey] });
    render(<WebAuthGate embedded accessKeysOnly embeddedAccount={account("user")} />);

    fireEvent.click(await screen.findByRole("button", { name: "撤销" }));
    await waitFor(() => expect(api.webAuth.revokeAccessKey).toHaveBeenCalledWith("key_123"));
    expect(await screen.findByText("已撤销")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "撤销" })).not.toBeInTheDocument();
  });

  it("edits permissions on an active access Key after password confirmation", async () => {
    vi.mocked(api.webAuth.accessKeys).mockResolvedValue({ items: [accessKey] });
    render(<WebAuthGate embedded accessKeysOnly embeddedAccount={account("user")} />);

    fireEvent.click(await screen.findByRole("button", { name: "修改权限" }));
    fireEvent.click(screen.getAllByRole("checkbox", { name: /读取会话/ }).at(-1)!);
    fireEvent.change(screen.getAllByLabelText("当前密码").at(-1)!, { target: { value: "current-password" } });
    fireEvent.click(screen.getByRole("button", { name: "保存权限" }));

    await waitFor(() => expect(api.webAuth.updateAccessKey).toHaveBeenCalledWith("key_123", expect.objectContaining({
      password: "current-password",
      scopes: ["runs:create", "sessions:read"],
    })));
  });

  it("offers authorized global and owned-project Agents when narrowing a user's Key", async () => {
    vi.mocked(api.projects).mockResolvedValue([{ id: "owned", display_name: "我的工程", canonical_path: "", trust_state: "trusted", archived: false, removed: false }]);
    vi.mocked(api.availableAgents).mockImplementation(async (id) => ({ effective_agents: [{ name: id ? "project-agent" : "shared-agent", status: "ready" }] } as never));
    vi.mocked(api.webAuth.permissions).mockResolvedValue({ ...permissions, effective: { api_access: true, service_grant: true } });
    render(<WebAuthGate embedded accessKeysOnly embeddedAccount={account("user")} />);
    fireEvent.click(await screen.findByLabelText("限制到指定 Agent"));
    fireEvent.click(await screen.findByLabelText("project-agent"));
    expect(screen.getByLabelText("shared-agent")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "Scoped client" } });
    fireEvent.change(screen.getByLabelText("当前密码"), { target: { value: "current-password" } });
    fireEvent.click(screen.getByRole("button", { name: "创建 API Key" }));
    await waitFor(() => expect(api.webAuth.createAccessKey).toHaveBeenCalledWith(expect.objectContaining({ allowed_agents: ["project-agent"] })));
    expect(api.availableAgents).toHaveBeenCalledWith("owned");
  });

  it("keeps API Key management out of the account permissions page", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(await screen.findByRole("heading", { name: "我的权限与资源" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "API Key" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "创建 API Key" })).not.toBeInTheDocument();
  });

  it("shows an explicit all-Agent grant in the account summary", async () => {
    vi.mocked(api.webAuth.permissions).mockResolvedValue({
      ...permissions,
      grant: { ...permissions.grant, service_enabled: true, all_agents: true },
      effective: { api_access: true, service_grant: true },
    });
    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(await screen.findByText("全部内置与全局 Agent")).toBeInTheDocument();
    expect(screen.queryByText("暂无已授权 Agent")).not.toBeInTheDocument();
  });

  it("shows a same-named model only under its specifically authorized provider profile", async () => {
    const deepseekScope = "profile:v1:deepseek-profile:deepseek-chat";
    vi.mocked(api.webAuth.permissions).mockResolvedValue({
      ...permissions,
      grant: { ...permissions.grant, service_enabled: true, allowed_models: [deepseekScope] },
      effective: { api_access: true, service_grant: true },
    });
    vi.mocked(api.profiles).mockResolvedValue([
      { id: "deepseek-profile", name: "DeepSeek", provider: "openai_compatible", model: "deepseek-chat", base_url: "https://deepseek.example/v1", api_key_env: "DEEPSEEK_KEY", temperature: 0.2, is_default: true, api_key_configured: true },
      { id: "other-profile", name: "Other Provider", provider: "openai_compatible", model: "deepseek-chat", base_url: "https://other.example/v1", api_key_env: "OTHER_KEY", temperature: 0.2, is_default: false, api_key_configured: true },
    ]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "", models: ["deepseek-chat"], capabilities: [] });

    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(await screen.findByText("OpenAI 兼容 · DeepSeek")).toBeInTheDocument();
    expect(screen.queryByText("OpenAI 兼容 · Other Provider")).not.toBeInTheDocument();
  });

  it("does not treat a bare model ID as an authorization scope", async () => {
    vi.mocked(api.webAuth.permissions).mockResolvedValue({
      ...permissions,
      grant: { ...permissions.grant, service_enabled: true, allowed_models: ["deepseek-chat"] },
      effective: { api_access: true, service_grant: true },
    });
    vi.mocked(api.profiles).mockResolvedValue([
      { id: "deepseek-profile", name: "DeepSeek", provider: "openai_compatible", model: "deepseek-chat", base_url: "https://deepseek.example/v1", api_key_env: "DEEPSEEK_KEY", temperature: 0.2, is_default: true, api_key_configured: true },
    ]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "", models: ["deepseek-chat"], capabilities: [] });

    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(await screen.findByText("暂无已授权模型，请联系管理员开通服务权限。")).toBeInTheDocument();
    expect(screen.queryByText("OpenAI 兼容 · DeepSeek")).not.toBeInTheDocument();
  });

  it("keeps account information separate from administrator authorization management", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("heading", { name: "我的权限与资源" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "账号授权管理" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "邮件服务（SMTP）" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Web 后台导航")).not.toBeInTheDocument();
    expect(api.webAuth.smtpSettings).not.toHaveBeenCalled();
  });

  it("loads authorization for the account selected by the combined account page", async () => {
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [account("user")] });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({ account: account("user"), grant: permissions.grant });
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("button", { name: "保存账号授权" })).toBeInTheDocument();
    expect(api.webAuth.adminAuthorization).toHaveBeenCalledWith("account-1");
    expect(screen.queryByRole("combobox", { name: "选择账号" })).not.toBeInTheDocument();
  });

  it("ignores an older authorization response after switching the selected account", async () => {
    const accountA = { ...account("user"), id: "account-a" };
    const accountB = { ...account("user"), id: "account-b" };
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [accountA, accountB] });
    let resolveA!: (value: Awaited<ReturnType<typeof api.webAuth.adminAuthorization>>) => void;
    let resolveB!: (value: Awaited<ReturnType<typeof api.webAuth.adminAuthorization>>) => void;
    vi.mocked(api.webAuth.adminAuthorization).mockImplementation((id) => new Promise((resolve) => {
      if (id === "account-a") resolveA = resolve;
      else resolveB = resolve;
    }));
    const view = render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-a" embeddedAccount={account("admin")} />);

    await waitFor(() => expect(api.webAuth.adminAuthorization).toHaveBeenCalledWith("account-a"));
    view.rerender(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-b" embeddedAccount={account("admin")} />);
    await waitFor(() => expect(api.webAuth.adminAuthorization).toHaveBeenCalledWith("account-b"));

    resolveB({ account: accountB, grant: { ...permissions.grant, account_id: "account-b", monthly_quota_fen: 222 } });
    expect(await screen.findByRole("button", { name: "保存账号授权" })).toBeEnabled();
    resolveA({ account: accountA, grant: { ...permissions.grant, account_id: "account-a", monthly_quota_fen: 111 } });

    await waitFor(() => expect(screen.queryByLabelText("月订阅额度（元）")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "保存账号授权" })).toBeEnabled();
  });

  it("shows SMTP only on the dedicated configuration management page", async () => {
    render(<WebAuthGate embedded configManagementOnly embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("heading", { name: "SMTP服务管理" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "邮件服务（SMTP）" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "修改登录密码" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "管理员 MFA" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "我的权限与资源" })).not.toBeInTheDocument();
    expect(api.webAuth.smtpSettings).toHaveBeenCalledOnce();
  });

  it("lets administrators reveal and copy the saved SMTP authorization code and requires it before testing", async () => {
    vi.mocked(api.webAuth.smtpSettings).mockResolvedValue({
      host: "smtp.example.com", port: 465, tls: "implicit", from_address: "admin@example.com",
      username: "admin@example.com", password: "saved-secret", password_configured: true,
    });
    render(<WebAuthGate embedded configManagementOnly embeddedAccount={account("admin")} />);

    const password = await screen.findByLabelText("SMTP 授权码", { selector: "input" }) as HTMLInputElement;
    const testButton = screen.getByRole("button", { name: "测试连接" });
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveValue("saved-secret");
    expect(testButton).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "显示 SMTP 授权码" }));
    expect(password).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "隐藏 SMTP 授权码" }));
    expect(password).toHaveAttribute("type", "password");
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "复制 SMTP 授权码" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("saved-secret"));

    fireEvent.change(password, { target: { value: "" } });
    expect(testButton).toBeDisabled();
    expect(api.webAuth.testSmtpSettings).not.toHaveBeenCalled();
  });

  it("uses the selected account and makes model scopes collapsible", async () => {
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [account("user")] });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({
      account: account("user"),
      grant: { ...permissions.grant, service_enabled: true },
    });
    vi.mocked(api.profiles).mockResolvedValue([{
      id: "profile-1", name: "DeepSeek", provider: "openai_compatible", model: "deepseek-chat",
      base_url: "https://example.test/v1", api_key_env: "KEY", temperature: 0.2, is_default: true,
      api_key_configured: true,
    }]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "https://example.test/v1", models: ["deepseek-chat"], capabilities: [] });
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);

    const saveButton = await screen.findByRole("button", { name: "保存账号授权" });
    const grantForm = document.querySelector(".web-auth-grant-form");
    expect(screen.queryByRole("combobox", { name: "选择账号" })).not.toBeInTheDocument();
    expect(saveButton.compareDocumentPosition(grantForm!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const modelDetails = screen.getByText("授权模型").closest("details");
    const agentToggle = screen.getByText("授权Agent选择").closest("label");
    expect(modelDetails).toBeInTheDocument();
    expect(agentToggle).toBeInTheDocument();
    expect(agentToggle!.compareDocumentPosition(modelDetails!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(modelDetails).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("授权模型"));
    expect(modelDetails).toHaveAttribute("open");
    const providerDetails = screen.getByText(/OpenAI 兼容 · DeepSeek/).closest("details");
    expect(providerDetails).toBeInTheDocument();
    expect(providerDetails).not.toHaveAttribute("open");
  });

  it("lists platform Agents as checkboxes and saves only selected platform Agents", async () => {
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [account("user")] });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({
      account: account("user"),
      grant: { ...permissions.grant, service_enabled: true, allowed_agents: ["legacy-project-agent"] },
    });
    vi.mocked(api.availableAgents).mockResolvedValue({ effective_agents: [
      { name: "built-in-agent", status: "ready" },
      { name: "global-agent", status: "ready" },
    ] } as never);
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);

    const builtIn = await screen.findByRole("checkbox", { name: "built-in-agent" });
    const global = screen.getByRole("checkbox", { name: "global-agent" });
    expect(screen.queryByLabelText("搜索内置或全局 Agent")).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "授权Agent选择" })).toBeChecked();
    expect(builtIn.compareDocumentPosition(builtIn.parentElement!.querySelector("span")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText(/旧授权中包含当前不属于内置或全局范围的 Agent/)).toBeInTheDocument();
    fireEvent.click(builtIn);
    fireEvent.click(screen.getByRole("button", { name: "保存账号授权" }));

    await waitFor(() => expect(api.webAuth.saveAuthorization).toHaveBeenCalledWith("account-1", expect.objectContaining({
      allowed_agents: ["built-in-agent"],
    })));
    expect(global).not.toBeChecked();
  });

  it("counts an admin's default model scope as all models and accepts the service grant", async () => {
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [account("admin")] });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({
      account: account("admin"),
      grant: { ...permissions.grant, service_enabled: true },
    });
    vi.mocked(api.profiles).mockResolvedValue([{
      id: "profile-1", name: "DeepSeek", provider: "openai_compatible", model: "deepseek-chat",
      base_url: "https://example.test/v1", api_key_env: "KEY", temperature: 0.2, is_default: true,
      api_key_configured: true,
    }]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "https://example.test/v1", models: ["deepseek-chat"], capabilities: [] });
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);

    const saveButton = await screen.findByRole("button", { name: "保存账号授权" });
    expect(await screen.findByText("已选 1 / 1")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "授权Agent选择" })).not.toBeInTheDocument();
    expect(screen.getByText("管理员角色始终可使用全部内置与全局 Agent，账号 Agent 范围不限制管理员。")).toBeInTheDocument();
    expect(saveButton).toBeEnabled();
    fireEvent.click(saveButton);
    await waitFor(() => expect(api.webAuth.saveAuthorization).toHaveBeenCalledWith("account-1", expect.objectContaining({
      allowed_models: [],
      service_enabled: true,
    })));
  });

  it("saves authorization by profile and model when model IDs collide across providers", async () => {
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [account("user")] });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({ account: account("user"), grant: { ...permissions.grant, service_enabled: true } });
    vi.mocked(api.profiles).mockResolvedValue([
      { id: "deepseek-profile", name: "DeepSeek", provider: "openai_compatible", model: "deepseek-chat", base_url: "https://deepseek.example/v1", api_key_env: "DEEPSEEK_KEY", temperature: 0.2, is_default: true, api_key_configured: true },
      { id: "other-profile", name: "Other Provider", provider: "anthropic", model: "deepseek-chat", base_url: "https://other.example/v1", api_key_env: "OTHER_KEY", temperature: 0.2, is_default: false, api_key_configured: true },
    ]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "", models: ["deepseek-chat"], capabilities: [] });
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);
    const provider = await screen.findByText("OpenAI 兼容 · DeepSeek");
    fireEvent.click(within(provider.closest("details")!).getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "保存账号授权" }));

    await waitFor(() => expect(api.webAuth.saveAuthorization).toHaveBeenCalledWith("account-1", expect.objectContaining({
      allowed_models: ["profile:v1:deepseek-profile:deepseek-chat"],
    })));
  });

  it("keeps approved and rejected requests out of the admin review queue", async () => {
    vi.mocked(api.webAuth.adminPermissionRequests).mockResolvedValue({ items: [request("pending-account", "pending", "service_grant"), request("approved-history", "approved"), request("rejected-history", "rejected")] });
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [] });
    render(<WebAuthGate embedded authorizationOnly embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("heading", { name: "待处理授权申请" })).toBeInTheDocument();
    expect(screen.getByText("pending-account")).toBeInTheDocument();
    expect(screen.getByLabelText("授权 Agent（pending-account）")).toBeInTheDocument();
    expect(screen.getByLabelText("并发上限（pending-account）")).toHaveValue(3);
    expect(screen.getByRole("button", { name: "批准" })).toBeEnabled();
    expect(screen.queryByText("approved-history")).not.toBeInTheDocument();
    expect(screen.queryByText("rejected-history")).not.toBeInTheDocument();
  });

  it("refreshes the selected account grant after approving its service request", async () => {
    const pending = request("account-1", "pending", "service_grant");
    const updatedGrant = { ...permissions.grant, service_enabled: true, all_agents: true };
    vi.mocked(api.webAuth.adminPermissionRequests).mockResolvedValue({ items: [pending] });
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [account("admin")] });
    vi.mocked(api.webAuth.adminAuthorization)
      .mockResolvedValueOnce({ account: account("admin"), grant: permissions.grant })
      .mockResolvedValueOnce({ account: account("admin"), grant: updatedGrant });
    render(<WebAuthGate embedded authorizationOnly selectedManagedAccountId="account-1" embeddedAccount={account("admin")} />);
    await waitFor(() => expect(api.webAuth.adminAuthorization).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("checkbox", { name: "全部平台 Agent（Tester（tester））" }));
    fireEvent.click(screen.getByRole("button", { name: "批准" }));

    await waitFor(() => expect(api.webAuth.adminAuthorization).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByLabelText("服务权限（Agent / 并发）")).toBeChecked());
    expect(screen.queryByRole("checkbox", { name: "授权Agent选择" })).not.toBeInTheDocument();
    expect(screen.getByText("管理员角色始终可使用全部内置与全局 Agent，账号 Agent 范围不限制管理员。")).toBeInTheDocument();
  });

  it("does not duplicate request statuses in a separate history list", async () => {
    vi.mocked(api.webAuth.permissions).mockResolvedValue({ ...permissions, requests: [request("pending-service", "pending", "service_grant"), request("approved-history", "approved"), request("rejected-history", "rejected")] });
    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(await screen.findByRole("heading", { name: "我的权限与资源" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "服务权限审核中" })).toBeDisabled();
    expect(screen.queryByRole("heading", { name: "权限申请" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "待处理申请" })).not.toBeInTheDocument();
    expect(screen.queryByText("已批准")).not.toBeInTheDocument();
    expect(screen.queryByText("已拒绝")).not.toBeInTheDocument();
  });
});

describe("Web registration messages", () => {
  it("shows a prominent localized email verification reminder after registration", async () => {
    vi.mocked(api.webAuth.me).mockRejectedValue(new Error("not logged in"));
    vi.mocked(api.webAuth.register).mockResolvedValue({ message: "server response text" });
    render(<WebAuthGate />);

    fireEvent.click(await screen.findByRole("button", { name: "注册" }));
    expect(screen.getByText("zhangyuesheng@hydrocoder.com")).toHaveAttribute("href", "mailto:zhangyuesheng@hydrocoder.com");
    fireEvent.change(screen.getByLabelText("登录名"), { target: { value: "new-user" } });
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "new-user@example.com" } });
    fireEvent.change(screen.getByLabelText("显示名称"), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText("邀请码"), { target: { value: "AB12CD34EF56" } });
    fireEvent.change(document.querySelector('input[autocomplete="new-password"]')!, { target: { value: "a-long-registration-password" } });
    fireEvent.change(screen.getByLabelText("确认密码"), { target: { value: "a-long-registration-password" } });
    fireEvent.click(screen.getByRole("button", { name: "提交注册" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Registration submitted. Check your email and follow the verification link to activate your account.");
    expect(api.webAuth.register).toHaveBeenCalledWith(expect.objectContaining({ invite_code: "AB12CD34EF56" }));
  });

  it("keeps the registration form open and asks for a different username when it is taken", async () => {
    vi.mocked(api.webAuth.me).mockRejectedValue(new Error("not logged in"));
    vi.mocked(api.webAuth.register).mockResolvedValue({ code: "username_exists", message: "Login name is already in use." });
    render(<WebAuthGate />);

    fireEvent.click(await screen.findByRole("button", { name: "注册" }));
    fireEvent.change(screen.getByLabelText("登录名"), { target: { value: "existing-user" } });
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "new@example.com" } });
    fireEvent.change(screen.getByLabelText("显示名称"), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText("邀请码"), { target: { value: "AB12CD34EF56" } });
    fireEvent.change(document.querySelector('input[autocomplete="new-password"]')!, { target: { value: "a-long-registration-password" } });
    fireEvent.change(screen.getByLabelText("确认密码"), { target: { value: "a-long-registration-password" } });
    fireEvent.click(screen.getByRole("button", { name: "提交注册" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("That username is already in use. Change it and submit again.");
    expect(screen.getByLabelText("登录名")).toHaveValue("existing-user");
    expect(screen.getByRole("button", { name: "提交注册" })).toBeInTheDocument();
  });

  it("verifies an email only once when StrictMode replays the effect", async () => {
    window.history.replaceState({}, "", "/#/verify-email?token=one-time-token");
    vi.mocked(api.webAuth.verifyEmail).mockResolvedValue({ account: account("user"), message: "verified" });

    render(<StrictMode><WebAuthGate /></StrictMode>);

    expect(await screen.findByText("Email verified. API and service access are ready. Sign in to get started.")).toBeInTheDocument();
    expect(api.webAuth.verifyEmail).toHaveBeenCalledTimes(1);
    window.history.replaceState({}, "", "/");
  });
});
