import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type WebAccount } from "../api";
import { WebAccountManagement } from "../WebAccountManagement";

const admin: WebAccount = { id: "admin", login: "admin", display_name: "管理员", email: "admin@example.test", role: "admin", status: "active", email_verified: true, api_enabled: true, mfa_enabled: false };
const user: WebAccount = { ...admin, id: "user", login: "zys", display_name: "测试用户", role: "user" };
const other: WebAccount = { ...user, id: "other", login: "other", display_name: "目标用户" };
beforeEach(() => {
  vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [user, admin, other] });
  vi.spyOn(api.webAuth, "accountProjects").mockResolvedValue({ items: [{ id: "project", display_name: "工程名称", owner_account_id: "user", archived: false, removed: false }] });
  vi.spyOn(api.webAuth, "adminInvitations").mockResolvedValue({ items: [] });
});
afterEach(() => vi.restoreAllMocks());

describe("Web account management", () => {
  it("filters the account status selector by name, login, or email", async () => {
    const targetAccount = { ...other, email: "target@example.test" };
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [user, admin, targetAccount] });
    render(<WebAccountManagement actorId="admin" onChanged={vi.fn()} />);

    const search = await screen.findByRole("searchbox", { name: "筛选账号" });
    const selector = screen.getByLabelText("选择账号");
    fireEvent.change(search, { target: { value: "目标用户" } });
    expect(screen.getByRole("option", { name: /目标用户/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /管理员/ })).not.toBeInTheDocument();
    expect(screen.getByText("匹配到 1 个账号")).toBeInTheDocument();

    fireEvent.change(search, { target: { value: "ZYS" } });
    expect(screen.getByRole("option", { name: /测试用户/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /目标用户/ })).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "TARGET@EXAMPLE.TEST" } });
    expect(screen.getByRole("option", { name: /目标用户/ })).toBeInTheDocument();
    fireEvent.change(selector, { target: { value: targetAccount.id } });
    await waitFor(() => expect(api.webAuth.accountProjects).toHaveBeenCalledWith(targetAccount.id));
  });

  it("creates an invitation, shows its code once, and lists only the masked value", async () => {
    const invitation = { id: "invite-1", code: "AB12CD34EF56", code_hint: "AB12...EF56", expires_at: "2026-11-13T00:00:00Z", created_at: "2026-11-10T00:00:00Z" };
    const create = vi.spyOn(api.webAuth, "createInvitation").mockResolvedValue(invitation);
    vi.spyOn(api.webAuth, "adminInvitations").mockResolvedValue({ items: [{ ...invitation, created_by: "admin", redeemed_at: null, redeemed_by: null, redeemed_display_name: null, redeemed_email: null }] });
    render(<WebAccountManagement actorId="admin" onChanged={vi.fn()} />);

    fireEvent.change(await screen.findByLabelText("有效期"), { target: { value: "168" } });
    fireEvent.click(screen.getByRole("button", { name: "生成邀请码" }));
    expect(await screen.findByText("AB12CD34EF56")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(168);
    fireEvent.click(screen.getByRole("button", { name: "完成" }));
    expect(screen.queryByText("AB12CD34EF56")).not.toBeInTheDocument();
    expect(screen.getByText("AB12...EF56")).toBeInTheDocument();
  });

  it("labels unverified accounts clearly and allows an administrator to delete them", async () => {
    const pending = { ...user, status: "pending_email", email_verified: false };
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [pending, admin] });
    const status = vi.spyOn(api.webAuth, "setAccountStatus").mockResolvedValue({ account: { ...pending, status: "deleting" }, cleanup: "pending" });
    render(<WebAccountManagement actorId="admin" onChanged={vi.fn()} />);

    expect(await screen.findByRole("option", { name: /待邮箱验证/ })).toBeInTheDocument();
    expect(screen.getAllByText(/待邮箱验证/)).toHaveLength(2);
    expect(screen.getByRole("button", { name: "停用账号" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "删除账号" }));
    fireEvent.change(screen.getByLabelText("管理员当前密码"), { target: { value: "admin-password" } });
    fireEvent.click(screen.getByRole("button", { name: "确认操作" }));

    await waitFor(() => expect(status).toHaveBeenCalledWith("user", "deleting", "admin-password"));
    expect(await screen.findByRole("status")).toHaveTextContent("后台清理");
  });

  it("confirms disable/restore and protects the current administrator", async () => {
    const status = vi.spyOn(api.webAuth, "setAccountStatus").mockResolvedValue({ account: { ...user, status: "disabled" } });
    render(<WebAccountManagement actorId="admin" onChanged={vi.fn()} />);
    await screen.findByRole("option", { name: /测试用户/ });
    fireEvent.click(screen.getByRole("button", { name: "停用账号" }));
    expect(status).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认操作" }));
    await waitFor(() => expect(status).toHaveBeenCalledWith("user", "disabled", undefined));
    await screen.findByRole("button", { name: "恢复账号" });
    status.mockResolvedValue({ account: user });
    fireEvent.click(screen.getByRole("button", { name: "恢复账号" }));
    fireEvent.click(screen.getByRole("button", { name: "确认操作" }));
    await waitFor(() => expect(status).toHaveBeenCalledWith("user", "active", undefined));
    await screen.findByRole("button", { name: "停用账号" });
    fireEvent.change(screen.getByRole("searchbox", { name: "筛选账号" }), { target: { value: "admin" } });
    fireEvent.change(screen.getByLabelText("选择账号"), { target: { value: "admin" } });
    await waitFor(() => expect(api.webAuth.accountProjects).toHaveBeenCalledWith("admin"));
    expect(screen.getByRole("button", { name: "停用账号" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "删除账号" })).toBeDisabled();
  });

  it("requires the administrator password for deletion and presents pending cleanup", async () => {
    const status = vi.spyOn(api.webAuth, "setAccountStatus").mockResolvedValue({ account: { ...user, status: "deleting" }, cleanup: "pending" });
    render(<WebAccountManagement actorId="admin" onChanged={vi.fn()} />);
    await screen.findByRole("option", { name: /测试用户/ });
    fireEvent.click(screen.getByRole("button", { name: "删除账号" }));
    expect(screen.getByRole("button", { name: "确认操作" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("管理员当前密码"), { target: { value: "admin-password" } });
    fireEvent.click(screen.getByRole("button", { name: "确认操作" }));
    await waitFor(() => expect(status).toHaveBeenCalledWith("user", "deleting", "admin-password"));
    expect(await screen.findByRole("status")).toHaveTextContent("后台清理");
    expect(screen.getByRole("button", { name: "删除账号" })).toBeDisabled();
  });

  it("lists projects by name and refreshes after a confirmed ownership transfer", async () => {
    const transfer = vi.spyOn(api.webAuth, "transferProjectOwner").mockResolvedValue({ ok: true });
    const changed = vi.fn().mockResolvedValue(undefined);
    render(<WebAccountManagement actorId="admin" onChanged={changed} />);
    await screen.findByRole("option", { name: "工程名称" });
    fireEvent.change(screen.getByLabelText("转移到"), { target: { value: "other" } });
    fireEvent.click(screen.getByRole("button", { name: "转移项目" }));
    expect(transfer).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认转移" }));
    await waitFor(() => expect(transfer).toHaveBeenCalledWith("project", "other"));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(api.webAuth.accountProjects).toHaveBeenCalledWith("user");
  });

  it("does not render a stale account's project response after switching accounts", async () => {
    let resolveOld!: (value: Awaited<ReturnType<typeof api.webAuth.accountProjects>>) => void;
    vi.mocked(api.webAuth.accountProjects).mockImplementation((id) => id === "user" ? new Promise((resolve) => { resolveOld = resolve; }) : Promise.resolve({ items: [] }));
    render(<WebAccountManagement actorId="admin" onChanged={vi.fn()} />);
    await waitFor(() => expect(api.webAuth.accountProjects).toHaveBeenCalledWith("user"));
    fireEvent.change(screen.getByRole("searchbox", { name: "筛选账号" }), { target: { value: "other" } });
    fireEvent.change(screen.getByLabelText("选择账号"), { target: { value: "other" } });
    await waitFor(() => expect(api.webAuth.accountProjects).toHaveBeenCalledWith("other"));
    await screen.findByText("该账号没有项目。");
    resolveOld({ items: [{ id: "private", display_name: "旧账号私有项目", archived: false, removed: false, owner_account_id: "user" }] });
    await waitFor(() => expect(screen.queryByText("旧账号私有项目")).not.toBeInTheDocument());
  });
});
