import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { WebInvitationManagement } from "../WebInvitationManagement";

describe("Web invitation management", () => {
  beforeEach(() => {
    vi.spyOn(api.webAuth, "adminInvitations").mockResolvedValue({ items: [] });
  });

  afterEach(() => vi.restoreAllMocks());

  it("creates an invitation, shows its code once, and lists only the masked value", async () => {
    const invitation = { id: "invite-1", code: "AB12CD34EF56", code_hint: "AB12...EF56", expires_at: "2026-11-13T00:00:00Z", created_at: "2026-11-10T00:00:00Z" };
    const create = vi.spyOn(api.webAuth, "createInvitation").mockResolvedValue(invitation);
    vi.spyOn(api.webAuth, "adminInvitations").mockResolvedValue({ items: [{ ...invitation, created_by: "admin", redeemed_at: null, redeemed_by: null, redeemed_display_name: null, redeemed_email: null }] });
    render(<WebInvitationManagement />);

    fireEvent.change(await screen.findByLabelText("有效期"), { target: { value: "168" } });
    fireEvent.click(screen.getByRole("button", { name: "生成邀请码" }));
    expect(await screen.findByText("AB12CD34EF56")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(168);
    fireEvent.click(screen.getByRole("button", { name: "完成" }));
    expect(screen.queryByText("AB12CD34EF56")).not.toBeInTheDocument();
    expect(screen.getByText("AB12...EF56")).toBeInTheDocument();
  });
});
