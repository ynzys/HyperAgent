import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { WebPasswordRecovery } from "../WebPasswordRecovery";

afterEach(() => { vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

describe("Web password recovery", () => {
  it("requests a reset without confirming whether the account exists", async () => {
    const request = vi.spyOn(api.webAuth, "requestPasswordReset").mockResolvedValue({ message: "如果账号符合条件，重置邮件已发送。" });
    window.history.replaceState(null, "", "/#/forgot-password");
    const back = vi.fn();
    render(<WebPasswordRecovery onBack={back} />);
    fireEvent.change(screen.getByLabelText("注册邮箱"), { target: { value: "someone@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "发送重置邮件" }));
    await screen.findByRole("status");
    expect(request).toHaveBeenCalledWith("someone@example.com");
    expect(screen.queryByLabelText("注册邮箱")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "返回登录" }));
    expect(back).toHaveBeenCalled();
  });

  it("confirms matching passwords using the mail token and removes it from the URL", async () => {
    window.history.replaceState(null, "", "/#/reset-password?token=mail-token");
    const confirm = vi.spyOn(api.webAuth, "confirmPasswordReset").mockResolvedValue({ message: "密码已重置。" });
    render(<WebPasswordRecovery onBack={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("新密码"), { target: { value: "new-password-123" } });
    fireEvent.change(screen.getByLabelText("确认新密码"), { target: { value: "another-password" } });
    fireEvent.submit(screen.getByRole("button", { name: "重置密码" }).closest("form")!);
    expect(screen.getByRole("alert")).toHaveTextContent("两次输入的密码不一致");
    expect(confirm).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("确认新密码"), { target: { value: "new-password-123" } });
    fireEvent.submit(screen.getByRole("button", { name: "重置密码" }).closest("form")!);
    await waitFor(() => expect(confirm).toHaveBeenCalledWith("mail-token", "new-password-123"));
    await screen.findByRole("status");
    expect(window.location.hash).toBe("#/reset-password");
    expect(screen.queryByLabelText("新密码")).not.toBeInTheDocument();
  });

  it("shows expired-link errors and keeps a retry entry", async () => {
    window.history.replaceState(null, "", "/#/reset-password?token=expired-token");
    vi.spyOn(api.webAuth, "confirmPasswordReset").mockRejectedValue(new Error("链接已过期"));
    render(<WebPasswordRecovery onBack={vi.fn()} />);
    for (const name of ["新密码", "确认新密码"]) fireEvent.change(screen.getByLabelText(name), { target: { value: "new-password-123" } });
    fireEvent.submit(screen.getByRole("button", { name: "重置密码" }).closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("链接已过期");
    expect(screen.getByRole("link", { name: "重新申请重置链接" })).toHaveAttribute("href", "#/forgot-password");
  });
});
