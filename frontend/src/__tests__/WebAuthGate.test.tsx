import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type WebAccessKey, type WebAccount, type WebPermissionRequest } from "../api";
import { WebAuthGate } from "../WebAuthGate";

vi.mock("../api", () => ({ api: { agents: vi.fn(), profiles: vi.fn(), profileModels: vi.fn(), projects: vi.fn(), webAuth: {
  me: vi.fn(), login: vi.fn(), loginMfa: vi.fn(), permissions: vi.fn(), accessKeys: vi.fn(), createAccessKey: vi.fn(), revokeAccessKey: vi.fn(), smtpSettings: vi.fn(), adminPermissionRequests: vi.fn(), adminAccounts: vi.fn(), adminAuthorization: vi.fn(), reviewPermission: vi.fn(), adminMfaStatus: vi.fn(), beginAdminMfaEnrollment: vi.fn(), confirmAdminMfaEnrollment: vi.fn(), disableAdminMfa: vi.fn(),
  logout: vi.fn(),
} } }));

const account = (role: "admin" | "user"): WebAccount => ({ id: "account-1", login: "tester", email: "tester@example.com", display_name: "Tester", role, status: "active", email_verified: true, api_enabled: true, mfa_enabled: false });
const permissions = { account: account("user"), grant: { account_id: "account-1", api_enabled: true, service_enabled: false, all_agents: false, allowed_agents: [], allowed_models: [], monthly_quota: 0, concurrency_limit: 1, revision: 1 }, projects: [], effective: { api_access: true, service_grant: false }, requests: [] };
const request = (id: string, status: string, kind: WebPermissionRequest["kind"] = "api_access"): WebPermissionRequest => ({ id, account_id: id, kind, payload: {}, status, created_at: "2026-10-29T00:00:00Z", reviewed_by: status === "pending" ? null : "admin", reviewed_at: status === "pending" ? null : "2026-10-29T00:01:00Z" });
const accessKey: WebAccessKey = { id: "key_123", name: "CI", display_prefix: "ha.key_123.", scopes: ["runs:create"], allowed_agents: null, project_ids: null, status: "active", created_at: "2026-10-29T00:00:00Z", expires_at: "2027-01-27T00:00:00Z", last_used_at: null, revoked_at: null };

describe("embedded Web account settings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.profiles).mockResolvedValue([]);
    vi.mocked(api.profileModels).mockResolvedValue({ base_url: "", models: [], capabilities: [] });
    vi.mocked(api.projects).mockResolvedValue([]);
    vi.mocked(api.webAuth.permissions).mockResolvedValue(permissions);
    vi.mocked(api.webAuth.accessKeys).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.createAccessKey).mockResolvedValue({ access_key: "ha.key_123.secret-once", item: accessKey });
    vi.mocked(api.webAuth.revokeAccessKey).mockResolvedValue({ item: { ...accessKey, status: "revoked", revoked_at: "2026-10-29T01:00:00Z" } });
    vi.mocked(api.webAuth.smtpSettings).mockResolvedValue({ host: "", port: 465, tls: "implicit", from_address: "", username: "", password_configured: false });
    vi.mocked(api.webAuth.adminMfaStatus).mockResolvedValue({ enabled: false });
    vi.mocked(api.webAuth.adminPermissionRequests).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.reviewPermission).mockResolvedValue({ request: request("request-1", "approved", "service_grant") });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({ account: account("admin"), grant: permissions.grant });
    vi.mocked(api.agents).mockResolvedValue({ effective_agents: [] } as never);
  });

  it("shows account permissions in the shared settings surface without exposing admin forms", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(screen.getByRole("heading", { name: "我的权限与资源" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "邮件服务（SMTP）" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Web 后台导航")).not.toBeInTheDocument();
    expect(api.webAuth.me).not.toHaveBeenCalled();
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

  it("enrolls administrator MFA from the shared account settings page", async () => {
    vi.mocked(api.webAuth.beginAdminMfaEnrollment).mockResolvedValue({ secret: "JBSWY3DPEHPK3PXP", recovery_codes: ["ABC123"], otpauth_uri: "otpauth://totp/HydroAgent" });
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
    fireEvent.click(screen.getByRole("button", { name: "创建 API Key" }));

    expect(await screen.findByText("ha.key_123.secret-once")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "复制 API Key" })).toBeInTheDocument();
    expect(screen.getByText("ha.key_123.…")).toBeInTheDocument();
    expect(api.webAuth.createAccessKey).toHaveBeenCalledWith(expect.objectContaining({
      name: "CI", password: "current-password", expires_in_days: null,
      scopes: ["catalog:read", "sessions:read", "sessions:create", "sessions:update", "sessions:delete", "runs:create", "runs:read", "runs:cancel", "approvals:decide", "attachments:read", "attachments:write", "agent-service:sync"],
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

    expect(await screen.findByText("全部 Agent")).toBeInTheDocument();
    expect(screen.queryByText("暂无已授权 Agent")).not.toBeInTheDocument();
  });

  it("reuses the existing admin authorization and SMTP forms inside the shared settings surface", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("heading", { name: "账号授权管理" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "邮件服务（SMTP）" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Web 后台导航")).not.toBeInTheDocument();
    expect(api.webAuth.smtpSettings).toHaveBeenCalledOnce();
  });

  it("keeps account saving near the selector and makes model scopes collapsible", async () => {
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
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    const select = await screen.findByRole("combobox", { name: "选择账号" });
    fireEvent.change(select, { target: { value: "account-1" } });
    const saveButton = await screen.findByRole("button", { name: "保存账号授权" });
    const accountPicker = select.closest(".web-auth-account-picker");
    const grantForm = document.querySelector(".web-auth-grant-form");
    expect(accountPicker).toContainElement(saveButton);
    expect(accountPicker!.compareDocumentPosition(grantForm!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const modelDetails = screen.getByText("授权模型").closest("details");
    const agentToggle = screen.getByText("全部 Agent").closest("label");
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

  it("keeps approved and rejected requests out of the admin review queue", async () => {
    vi.mocked(api.webAuth.adminPermissionRequests).mockResolvedValue({ items: [request("pending-account", "pending", "service_grant"), request("approved-history", "approved"), request("rejected-history", "rejected")] });
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [] });
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    expect(await screen.findByRole("heading", { name: "待处理授权申请" })).toBeInTheDocument();
    expect(screen.getByText("pending-account")).toBeInTheDocument();
    expect(screen.getByLabelText("授权 Agent（pending-account）")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "批准" })).toBeDisabled();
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
    render(<WebAuthGate embedded embeddedAccount={account("admin")} />);

    const selector = await screen.findByRole("combobox", { name: "选择账号" });
    fireEvent.change(selector, { target: { value: "account-1" } });
    await waitFor(() => expect(api.webAuth.adminAuthorization).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("checkbox", { name: "全部 Agent（Tester（tester））" }));
    fireEvent.click(screen.getByRole("button", { name: "批准" }));

    await waitFor(() => expect(api.webAuth.adminAuthorization).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByLabelText("服务权限（Agent / 额度 / 并发）")).toBeChecked());
    expect(screen.getByRole("checkbox", { name: "全部 Agent" })).toBeChecked();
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
