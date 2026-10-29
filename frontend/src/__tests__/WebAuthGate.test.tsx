import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type WebAccount, type WebPermissionRequest } from "../api";
import { WebAuthGate } from "../WebAuthGate";

vi.mock("../api", () => ({ api: { agents: vi.fn(), webAuth: {
  me: vi.fn(), permissions: vi.fn(), smtpSettings: vi.fn(), adminPermissionRequests: vi.fn(), adminAccounts: vi.fn(), adminAuthorization: vi.fn(), reviewPermission: vi.fn(),
  logout: vi.fn(),
} } }));

const account = (role: "admin" | "user"): WebAccount => ({ id: "account-1", login: "tester", email: "tester@example.com", display_name: "Tester", role, status: "active", email_verified: true, api_enabled: true });
const permissions = { account: account("user"), grant: { account_id: "account-1", api_enabled: true, service_enabled: false, all_agents: false, allowed_agents: [], allowed_models: [], monthly_quota: 0, concurrency_limit: 1, revision: 1 }, projects: [], effective: { api_access: true, service_grant: false }, requests: [] };
const request = (id: string, status: string, kind: WebPermissionRequest["kind"] = "api_access"): WebPermissionRequest => ({ id, account_id: id, kind, payload: {}, status, created_at: "2026-10-29T00:00:00Z", reviewed_by: status === "pending" ? null : "admin", reviewed_at: status === "pending" ? null : "2026-10-29T00:01:00Z" });

describe("embedded Web account settings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.webAuth.permissions).mockResolvedValue(permissions);
    vi.mocked(api.webAuth.smtpSettings).mockResolvedValue({ host: "", port: 465, tls: "implicit", from_address: "", username: "", password_configured: false });
    vi.mocked(api.webAuth.adminPermissionRequests).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.adminAccounts).mockResolvedValue({ items: [] });
    vi.mocked(api.webAuth.reviewPermission).mockResolvedValue({ request: request("request-1", "approved", "service_grant") });
    vi.mocked(api.webAuth.adminAuthorization).mockResolvedValue({ account: account("admin"), grant: permissions.grant });
    vi.mocked(api.agents).mockResolvedValue({ effective_agents: [] } as never);
  });

  it("shows account permissions in the shared settings surface without exposing admin forms", async () => {
    render(<WebAuthGate embedded embeddedAccount={account("user")} />);

    expect(await screen.findByRole("heading", { name: "账号与权限" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "我的权限与资源" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "邮件服务（SMTP）" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Web 后台导航")).not.toBeInTheDocument();
    expect(api.webAuth.me).not.toHaveBeenCalled();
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
