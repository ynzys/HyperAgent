import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Profile } from "../api";
import type { WebAccount } from "../api";
import { version } from "../../package.json";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

vi.mock("../WebAuthGate", () => ({
  WebAuthGate: ({ accessKeysOnly = false, passwordOnly = false, authorizationOnly = false, configManagementOnly = false, selectedManagedAccountId = "", hideEmbeddedHeader = false }: { accessKeysOnly?: boolean; passwordOnly?: boolean; authorizationOnly?: boolean; configManagementOnly?: boolean; selectedManagedAccountId?: string; hideEmbeddedHeader?: boolean }) => <>{!hideEmbeddedHeader && <header className="settings-page-header"><h1>{configManagementOnly ? "SMTP服务管理" : authorizationOnly ? "授权管理" : passwordOnly ? "密码管理" : accessKeysOnly ? "API Key" : "账号"}</h1></header>}<div data-testid={configManagementOnly ? "embedded-config-management-content" : authorizationOnly ? "embedded-authorization-content" : accessKeysOnly ? "embedded-access-key-content" : "embedded-account-content"} data-managed-account-id={selectedManagedAccountId}>{configManagementOnly ? "SMTP 表单" : authorizationOnly ? "授权表单" : passwordOnly ? "密码表单" : accessKeysOnly ? "密钥内容" : "账号内容"}</div></>,
}));

vi.mock("../WebAccountManagement", () => ({
  WebAccountManagement: ({ selectedAccountId, onSelectedAccountChange }: { selectedAccountId: string; onSelectedAccountChange: (id: string) => void }) => <div data-testid="combined-account-operations"><h1>用户管理</h1><label>选择账号<select aria-label="选择账号" value={selectedAccountId} onChange={(event) => onSelectedAccountChange(event.target.value)}><option value="">未选择</option><option value="user-1">User</option><option value="target-1">Target</option></select></label></div>,
}));

vi.mock("../WebInvitationManagement", () => ({
  WebInvitationManagement: () => <div data-testid="invitation-management-content">邀请码表单</div>,
}));

vi.mock("../ScheduleSettings", () => ({
  ScheduleSettings: () => <div data-testid="schedule-settings-content" />,
}));

import { Settings } from "../Settings";

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const account: WebAccount = {
  id: "user-1",
  login: "user",
  email: "user@example.com",
  display_name: "User",
  role: "user",
  status: "active",
  email_verified: true,
  api_enabled: true,
  mfa_enabled: false,
};

describe("Web Settings", () => {
  it("lets admins cancel current and upcoming subscriptions after confirmation", async () => {
    const { WebBillingSettings } = await import("../WebBillingSettings");
    const billing = {
      account_id: account.id, balance_units: 0,
      current_subscription: { id: "sub-current", plan_name: "Standard", price_fen: 9900, starts_at: "2026-11-01T00:00:00Z", expires_at: "2026-12-01T00:00:00Z" },
      upcoming_subscriptions: [{ id: "sub-upcoming", plan_name: "Standard", price_fen: 9900, monthly_quota_fen: 12000, period_kind: "none" as const, period_quota_fen: 0, starts_at: "2026-12-01T00:00:00Z", expires_at: "2027-01-01T00:00:00Z" }],
      transactions: [],
    };
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [account] });
    vi.spyOn(api.webAuth, "adminAccountBilling").mockResolvedValue(billing);
    vi.spyOn(api.webAuth, "adminBillingPrice").mockResolvedValue({ input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY", unit: "per_million_tokens" });
    vi.spyOn(api.webAuth, "adminPayHydroSettings").mockResolvedValue({ api_key: "", api_key_configured: false, base_url: "https://pay.hydrocoder.com/api/v1", managed_settings_available: true });
    vi.spyOn(api.webAuth, "adminSubscriptionPlans").mockResolvedValue({ items: [] });
    const cancel = vi.spyOn(api.webAuth, "adminCancelSubscription").mockResolvedValue({
      billing: { account_id: account.id, balance_units: 0, current_subscription: null, upcoming_subscriptions: [], transactions: [] },
      cancelled_subscriptions: 2,
    });

    render(<WebBillingSettings admin />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel subscription now" }));
    const confirmation = screen.getByRole("alertdialog", { name: "Cancel subscription now" });
    expect(within(confirmation).getByText(/unused amounts are not refunded/i)).toBeInTheDocument();
    fireEvent.click(within(confirmation).getByRole("button", { name: "Cancel subscription now" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith(account.id));
    expect(await screen.findByText("Cancelled 2 current or upcoming subscriptions.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel subscription now" })).not.toBeInTheDocument();
  });

  it("assigns the first newly created plan to an account without a subscription", async () => {
    const { WebBillingSettings } = await import("../WebBillingSettings");
    const billing = { account_id: account.id, balance_units: 0, current_subscription: null, transactions: [] };
    const plan = { id: "first-plan", name: "First plan", price_fen: 100, monthly_quota_fen: 500, period_kind: "none" as const, period_quota_fen: 0, active: true };
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [account] });
    vi.spyOn(api.webAuth, "adminAccountBilling").mockResolvedValue(billing);
    vi.spyOn(api.webAuth, "adminBillingPrice").mockResolvedValue({ input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY", unit: "per_million_tokens" });
    vi.spyOn(api.webAuth, "adminPayHydroSettings").mockResolvedValue({ api_key: "", api_key_configured: false, base_url: "https://pay.hydrocoder.com/api/v1", managed_settings_available: true });
    vi.spyOn(api.webAuth, "adminSubscriptionPlans").mockResolvedValue({ items: [] });
    const createPlan = vi.spyOn(api.webAuth, "createAdminSubscriptionPlan").mockResolvedValue({ plan });
    const assignPlan = vi.spyOn(api.webAuth, "adminAssignSubscription").mockResolvedValue({ ...billing, current_subscription: { id: "first-sub", plan_name: plan.name, price_fen: 100, starts_at: "2026-11-16T00:00:00Z", expires_at: "2026-12-16T00:00:00Z" } });
    render(<WebBillingSettings admin />);
    const assignButton = await screen.findByRole("button", { name: "Assign and replace plan" });
    expect(assignButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Plan name"), { target: { value: plan.name } });
    fireEvent.change(screen.getByLabelText("Monthly price (CNY)"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Monthly usage allowance (CNY)"), { target: { value: "5" } });
    fireEvent.submit(screen.getByRole("button", { name: "Create plan" }).closest("form")!);
    await waitFor(() => expect(createPlan).toHaveBeenCalledOnce());
    await waitFor(() => expect(assignButton).toBeEnabled());
    expect(screen.getByRole("combobox", { name: "Choose the subscription plan to assign" })).toHaveValue(plan.id);
    fireEvent.click(assignButton);
    const confirmation = screen.getByRole("alertdialog");
    expect(within(confirmation).getByText(/No active plan.*First plan/)).toBeInTheDocument();
    fireEvent.click(within(confirmation).getByRole("button", { name: "Assign and replace plan" }));
    await waitFor(() => expect(assignPlan).toHaveBeenCalledWith(account.id, plan.id));
    expect(await screen.findByText(/Current plan: First plan/)).toBeInTheDocument();
  });

  it.each([false, true])("paginates history without changing the account summary (admin=%s)", async (admin) => {
    const { WebBillingSettings } = await import("../WebBillingSettings");
    const tx = { id: "tx-page-one", amount_units: 100_000_000, kind: "adjustment" as const, tokens: 0, token_price_fen_per_million: 0, run_id: null, note: "First page record", input_tokens: null, output_tokens: null, input_price_fen_per_million: 0, output_price_fen_per_million: 0, input_amount_units: null, output_amount_units: null, created_at: "2026-11-15T10:00:00Z" };
    const first = { account_id: account.id, balance_units: 300_000_000, transactions: [tx], transactions_pagination: { page: 1, page_size: 10, total: 11, pages: 2 }, input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY" as const, balance_unit: "1e-8 CNY" };
    const second = { ...first, transactions: [{ ...tx, id: "tx-page-two", note: "Second page record" }], transactions_pagination: { ...first.transactions_pagination, page: 2 } };
    const userRead = vi.spyOn(api.webAuth, "billing").mockResolvedValueOnce(first).mockResolvedValueOnce(second).mockResolvedValueOnce(first);
    const adminRead = vi.spyOn(api.webAuth, "adminAccountBilling").mockResolvedValueOnce(first).mockResolvedValueOnce(second).mockResolvedValueOnce(first);
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [account] });
    vi.spyOn(api.webAuth, "adminBillingPrice").mockResolvedValue({ input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY", unit: "per_million_tokens" });
    vi.spyOn(api.webAuth, "adminSubscriptionPlans").mockResolvedValue({ items: [] });
    vi.spyOn(api.webAuth, "adminPayHydroSettings").mockResolvedValue({ api_key: "", api_key_configured: false, base_url: "https://pay.hydrocoder.com/api/v1", managed_settings_available: true });
    render(<WebBillingSettings admin={admin} />);
    fireEvent.click(await screen.findByRole("button", { name: "Balance history (11)" }));
    expect(screen.getByText("First page record")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Second page record")).toBeInTheDocument();
    if (admin) expect(adminRead).toHaveBeenLastCalledWith(account.id, 2);
    else expect(userRead).toHaveBeenLastCalledWith(2);
    expect(screen.queryByText("First page record")).not.toBeInTheDocument();
    expect(screen.getByText("Page 2 / 2 · 11 records")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("First page record")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Balance history (11)" })).toHaveAttribute("aria-expanded", "true");
  });

  it.each([false, true])("shows paid future subscriptions with dates and allowance (admin=%s)", async (admin) => {
    const { WebBillingSettings } = await import("../WebBillingSettings");
    const billing = {
      account_id: account.id, balance_units: 0, transactions: [], input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY" as const, balance_unit: "1e-8 CNY",
      current_subscription: { id: "current", plan_name: "Current Standard", price_fen: 9900, starts_at: "2026-11-15T08:00:00Z", expires_at: "2026-12-15T08:00:00Z" },
      upcoming_subscriptions: [
        { id: "future-one", plan_name: "Next Basic", price_fen: 100, monthly_quota_fen: 500, period_kind: "day" as const, period_quota_fen: 100, starts_at: "2026-12-15T08:00:00Z", expires_at: "2027-01-15T08:00:00Z" },
        { id: "future-two", plan_name: "Later Standard", price_fen: 9900, monthly_quota_fen: 9900, period_kind: "none" as const, period_quota_fen: 0, starts_at: "2027-01-15T08:00:00Z", expires_at: "2027-02-15T08:00:00Z" },
      ],
    };
    vi.spyOn(api.webAuth, "billing").mockResolvedValue(billing);
    vi.spyOn(api.webAuth, "adminAccountBilling").mockResolvedValue(billing);
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [account] });
    vi.spyOn(api.webAuth, "adminBillingPrice").mockResolvedValue({ input_price_fen_per_million: 100, output_price_fen_per_million: 200, currency: "CNY", unit: "per_million_tokens" });
    vi.spyOn(api.webAuth, "adminSubscriptionPlans").mockResolvedValue({ items: [] });
    vi.spyOn(api.webAuth, "adminPayHydroSettings").mockResolvedValue({ api_key: "", api_key_configured: false, base_url: "https://pay.hydrocoder.com/api/v1", managed_settings_available: true });
    render(<WebBillingSettings admin={admin} />);
    const region = await screen.findByRole("region", { name: "Upcoming subscriptions" });
    expect(within(region).getAllByText(/Next Basic|Later Standard/).map((item) => item.textContent)).toEqual(["Next Basic", "Later Standard"]);
    expect(within(region).getByText(/Period allowance: ¥5.00.*Daily limit: ¥1.00/)).toBeInTheDocument();
    expect(within(region).getByText("¥99.00")).toBeInTheDocument();
    expect(within(region).getAllByText(/ends at expiry/)).toHaveLength(2);
    expect(screen.getByText(/Current plan: Current Standard/)).toHaveTextContent(/current period:/);
    expect(screen.queryByText(/allowance this month/)).not.toBeInTheDocument();
  });

  it("provides token pricing on a dedicated administrator page", async () => {
    const onSectionChange = vi.fn();
    const getPrice = vi.spyOn(api.webAuth, "adminBillingPrice").mockResolvedValue({
      input_price_fen_per_million: 100, output_price_fen_per_million: 200,
      web_search_price_fen_per_1000_calls: 6000, web_fetch_price_fen_per_1000_calls: 1000,
      web_research_price_fen_per_call: 100, audio_price_fen_per_minute: 2,
      video_price_fen_per_100_frames: 10, ocr_price_fen_per_page: 5,
      image_generation_price_fen_per_image: 30, video_generation_price_fen_per_second: 40,
      currency: "CNY", unit: "per_million_tokens",
    });
    const savePrice = vi.spyOn(api.webAuth, "saveAdminBillingPrice").mockResolvedValue({
      input_price_fen_per_million: 125, output_price_fen_per_million: 250,
      web_search_price_fen_per_1000_calls: 6000, web_fetch_price_fen_per_1000_calls: 1000,
      web_research_price_fen_per_call: 100, audio_price_fen_per_minute: 2,
      video_price_fen_per_100_frames: 10, ocr_price_fen_per_page: 5,
      image_generation_price_fen_per_image: 30, video_generation_price_fen_per_second: 40,
      currency: "CNY", unit: "per_million_tokens", message: "saved",
    });
    const getPayHydroSettings = vi.spyOn(api.webAuth, "adminPayHydroSettings").mockResolvedValue({ api_key: "configured-key", api_key_configured: true, base_url: "https://pay.hydrocoder.com/api/v1", managed_settings_available: true });
    const savePayHydroSettings = vi.spyOn(api.webAuth, "saveAdminPayHydroSettings")
      .mockResolvedValueOnce({ api_key: "new-secret", api_key_configured: true, base_url: "https://pay.example.test/api/v1", managed_settings_available: true, message: "PayHydro saved" })
      .mockResolvedValueOnce({ api_key: "", api_key_configured: false, base_url: "https://pay.example.test/api/v1", managed_settings_available: true, message: "PayHydro saved" });
    vi.spyOn(api.webAuth, "adminAccounts").mockResolvedValue({ items: [account] });
    const plan = { id: "plan-standard", name: "Standard", price_fen: 9900, monthly_quota_fen: 12000, period_kind: "day" as const, period_quota_fen: 1000, active: true };
    vi.spyOn(api.webAuth, "adminSubscriptionPlans").mockResolvedValue({ items: [plan] });
    const assignSubscription = vi.spyOn(api.webAuth, "adminAssignSubscription").mockResolvedValue({
      account_id: account.id, balance_units: 250_000_000,
      current_subscription: { id: "sub-new", plan_name: plan.name, price_fen: plan.price_fen, starts_at: "2026-11-15T00:00:00Z", expires_at: "2026-12-15T00:00:00Z" },
      monthly_subscription: { month_key: "sub:sub-new:0", quota_fen: plan.monthly_quota_fen, used_units: 0, reserved_units: 0, remaining_units: plan.monthly_quota_fen * 1_000_000, period_kind: plan.period_kind, period_quota_fen: plan.period_quota_fen, period_used_units: 0, period_reserved_units: 0, period_remaining_units: plan.period_quota_fen * 1_000_000 },
      transactions: [{ id: "tx-admin", amount_units: -100_000_000, kind: "usage", tokens: 1000, token_price_fen_per_million: 100, input_tokens: 1000, output_tokens: 0, input_price_fen_per_million: 100, output_price_fen_per_million: 200, input_amount_units: 100_000, output_amount_units: 0, run_id: "run-1", note: "模型 Token 用量", created_at: "2026-11-14T10:00:00Z" }],
    });
    const getBilling = vi.spyOn(api.webAuth, "adminAccountBilling").mockResolvedValue({ account_id: account.id, balance_units: 250_000_000, current_subscription: { id: "sub-1", plan_name: "Standard", price_fen: 9900, starts_at: "2026-11-01T00:00:00Z", expires_at: "2026-12-01T00:00:00Z" }, monthly_subscription: { month_key: "2026-11", quota_fen: 1000, used_units: 250_000_000, reserved_units: 0, remaining_units: 750_000_000 }, transactions: [{ id: "tx-admin", amount_units: -100_000_000, kind: "usage", tokens: 1000, token_price_fen_per_million: 100, input_tokens: 1000, output_tokens: 0, input_price_fen_per_million: 100, output_price_fen_per_million: 200, input_amount_units: 100_000, output_amount_units: 0, run_id: "run-1", note: "模型 Token 用量", created_at: "2026-11-14T10:00:00Z" }] });
    const adjustBalance = vi.spyOn(api.webAuth, "adjustAdminAccountBalance").mockResolvedValue({ account_id: account.id, balance_units: 350_000_000, transactions: [] });
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={{ ...account, role: "admin" }}
      onSectionChange={onSectionChange}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "用户与计费" }));
    fireEvent.click(screen.getByRole("button", { name: "订阅管理" }));
    expect(onSectionChange).toHaveBeenCalledWith("billing");
    expect(await screen.findByLabelText("Input Token price")).toHaveValue(1);
    expect(await screen.findByLabelText("Output Token price")).toHaveValue(2);
    expect(await screen.findByLabelText("Web search / 1,000 calls")).toHaveValue(60);
    expect(screen.getByLabelText("Web fetch / 1,000 calls")).toHaveValue(10);
    expect(screen.getByLabelText("Deep research / call")).toHaveValue(1);
    expect(screen.getByLabelText("Speech recognition / minute")).toHaveValue(0.02);
    expect(screen.getByLabelText("Video understanding / 100 frames")).toHaveValue(0.1);
    expect(screen.getByLabelText("PDF OCR / page")).toHaveValue(0.05);
    expect(screen.getByLabelText("Text-to-image / image")).toHaveValue(0.3);
    expect(screen.getByLabelText("Text-to-video / second")).toHaveValue(0.4);
    expect(screen.getByLabelText("Podcast generation / minute")).toHaveValue(0);
    expect(await screen.findByLabelText("PayHydro payment service HTTPS address")).toHaveValue("https://pay.hydrocoder.com/api/v1");
    expect(screen.getByDisplayValue("configured-key")).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show key" }));
    expect(screen.getByDisplayValue("configured-key")).toHaveAttribute("type", "text");
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "Copy key" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("configured-key"));
    expect(screen.getByText("Key configured")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("PayHydro payment service HTTPS address"), { target: { value: "https://pay.example.test/api/v1" } });
    fireEvent.change(screen.getByDisplayValue("configured-key"), { target: { value: "new-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save top-up settings" }));
    await waitFor(() => expect(savePayHydroSettings).toHaveBeenNthCalledWith(1, { api_key: "new-secret", base_url: "https://pay.example.test/api/v1" }));
    expect(await screen.findByText("Key configured")).toBeInTheDocument();
    expect(screen.getByDisplayValue("new-secret")).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Clear key" }));
    await waitFor(() => expect(savePayHydroSettings).toHaveBeenNthCalledWith(2, { clear_api_key: true, base_url: "https://pay.example.test/api/v1" }));
    expect(await screen.findByText("Key not configured; users cannot top up")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Input Token price"), { target: { value: "1.25" } });
    fireEvent.change(screen.getByLabelText("Output Token price"), { target: { value: "2.50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save prices" }));
    await waitFor(() => expect(savePrice).toHaveBeenCalledWith(125, 250, {
      web_search_price_fen_per_1000_calls: 6000, web_fetch_price_fen_per_1000_calls: 1000,
      web_research_price_fen_per_call: 100,
      audio_price_fen_per_minute: 2, video_price_fen_per_100_frames: 10, ocr_price_fen_per_page: 5,
      image_generation_price_fen_per_image: 30, video_generation_price_fen_per_second: 40,
      podcast_generation_price_fen_per_minute: 0,
    }));
    expect(await screen.findByText("Professional model prices were saved.")).toBeInTheDocument();
    expect(await screen.findByText(/Current plan: Standard/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Monthly subscription amount (CNY)")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Balance adjustment amount (CNY)")).toBeInTheDocument();
    const nativeConfirm = vi.fn();
    vi.stubGlobal("confirm", nativeConfirm);
    fireEvent.click(screen.getByRole("button", { name: "Assign and replace plan" }));
    const confirmation = screen.getByRole("alertdialog", { name: "Assign and replace plan" });
    expect(within(confirmation).getByText(/Standard.*Standard/)).toBeInTheDocument();
    expect(assignSubscription).not.toHaveBeenCalled();
    fireEvent.click(within(confirmation).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(assignSubscription).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Assign and replace plan" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Assign and replace plan" }));
    await waitFor(() => expect(assignSubscription).toHaveBeenCalledWith(account.id, plan.id));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(nativeConfirm).not.toHaveBeenCalled();
    expect(await screen.findByText(/Current plan: Standard/)).toBeInTheDocument();
    expect(screen.getByText("¥2.50")).toBeInTheDocument();
    const historyToggle = screen.getByRole("button", { name: "Balance history (1)" });
    expect(historyToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("模型 Token 用量")).not.toBeInTheDocument();
    fireEvent.click(historyToggle);
    expect(screen.getByRole("button", { name: "Balance history (1)" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/模型 Token 用量/)).toBeInTheDocument();
    expect(getBilling).toHaveBeenCalledOnce();
    expect(getPrice).toHaveBeenCalledOnce();
    expect(getPayHydroSettings).toHaveBeenCalledOnce();
    const balanceGroup = screen.getByRole("region", { name: "Pay as you go" });
    const amountInput = within(balanceGroup).getByLabelText("Balance adjustment amount (CNY)");
    expect(within(balanceGroup).getByLabelText("Balance adjustment reason (optional)")).not.toBeRequired();
    fireEvent.change(amountInput, { target: { value: "1" } });
    expect(amountInput).toHaveValue(1);
    expect(within(balanceGroup).getByRole("button", { name: "Adjust balance" })).toBeEnabled();
    fireEvent.submit(amountInput.closest("form")!);
    await waitFor(() => expect(adjustBalance).toHaveBeenCalledWith(account.id, 100, ""));

  });

  it("shows usage and balance in a separate settings page for regular users", async () => {
    vi.spyOn(api.webAuth, "billing").mockResolvedValue({ account_id: account.id, balance_units: 125_000_000, input_price_fen_per_million: 100, output_price_fen_per_million: 200, web_search_price_fen_per_1000_calls: 6000, web_fetch_price_fen_per_1000_calls: 1000, web_research_price_fen_per_call: 100, audio_price_fen_per_minute: 2, video_price_fen_per_100_frames: 10, ocr_price_fen_per_page: 5, currency: "CNY", balance_unit: "1e-8 CNY", topup_enabled: true, topup_amounts_fen: [1000, 2000], monthly_subscription: { month_key: "2026-11", quota_fen: 200, used_units: 75_000_000, reserved_units: 0, remaining_units: 125_000_000 }, transactions: [
      { id: "tx-web-search", amount_units: 0, subscription_amount_units: 6_000_000, unpaid_amount_units: 0, kind: "usage", tokens: 0, token_price_fen_per_million: 100, input_tokens: null, output_tokens: null, input_price_fen_per_million: 100, output_price_fen_per_million: 200, input_amount_units: null, output_amount_units: null, native_amount_units: 6_000_000, reservation_id: "search-reservation", service_category: "web_search", meter_unit: "call", meter_quantity: 1, provider: "tavily", model: "search", native_rate_fen: 6000, native_rate_denominator: 1000, parent_run_id: "run-search", run_id: "run-search", note: "网页搜索用量", created_at: "2026-11-14T10:01:00Z" },
      { id: "tx-user", amount_units: -100_000_000, kind: "usage", tokens: 1000, token_price_fen_per_million: 100, input_tokens: 1000, output_tokens: 0, input_price_fen_per_million: 100, output_price_fen_per_million: 200, input_amount_units: 100_000, output_amount_units: 0, run_id: "run-1", note: "模型 Token 用量", created_at: "2026-11-14T10:00:00Z" },
      { id: "tx-recharge", amount_units: 500_000_000, kind: "adjustment", tokens: 0, token_price_fen_per_million: 0, input_tokens: null, output_tokens: null, input_price_fen_per_million: 0, output_price_fen_per_million: 0, input_amount_units: null, output_amount_units: null, run_id: null, note: "充值 5 元", created_at: "2026-11-13T10:00:00Z" },
    ] });
    const createTopUp = vi.spyOn(api.webAuth, "createBillingTopUp").mockResolvedValue({ order: { id: "topup-1", amount_fen: 1000, status: "pending", qr_data: "data:image/png;base64,cXJjb2Rl", created_at: "2026-11-14T10:00:00Z" } });
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("button", { name: "用量与余额" }));
    expect(await screen.findByRole("heading", { name: "Usage and balance", level: 1 })).toBeInTheDocument();
    expect(await screen.findByText("Web search / 1,000 calls")).toBeInTheDocument();
    expect(screen.getByText("¥60.00")).toBeInTheDocument();
    expect(screen.getByText("PDF OCR / page")).toBeInTheDocument();
    expect(screen.getByText("¥0.05")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton", { name: "Web search / 1,000 calls" })).not.toBeInTheDocument();
    expect((await screen.findAllByText("¥1.25")).length).toBeGreaterThan(0);
    fireEvent.change(screen.getByRole("spinbutton", { name: /Top-up amount/ }), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: "Create payment QR code" }));
    await waitFor(() => expect(createTopUp).toHaveBeenCalledWith(1000));
    expect(await screen.findByAltText("WeChat Pay QR code")).toHaveAttribute("src", "data:image/png;base64,cXJjb2Rl");
    expect(screen.getByRole("button", { name: "Balance history (3)" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("模型 Token 用量")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Balance history (3)" }));
    expect(await screen.findByText(/input 1,000 Tokens/)).toBeInTheDocument();
    expect(screen.getByText(/cost ¥0\.06; subscription credit ¥0\.06, balance charged ¥0\.00/)).toBeInTheDocument();
    expect(screen.getByText("-¥0.06")).toBeInTheDocument();
    expect(screen.getByText("充值 5 元")).toBeInTheDocument();
    expect(screen.getByText("¥5.00")).toBeInTheDocument();
    expect(screen.queryByText(/0 Tokens \(historical total\)/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "用量与余额" })).toHaveAttribute("aria-current", "page");
  });

  it("resumes a pending top-up order when the user returns to billing", async () => {
    vi.spyOn(api.webAuth, "billing").mockResolvedValue({
      account_id: account.id,
      balance_units: 0,
      input_price_fen_per_million: 100,
      output_price_fen_per_million: 200,
      currency: "CNY",
      balance_unit: "1e-8 CNY",
      topup_enabled: true,
      topup_amounts_fen: [500],
      pending_topup_order: { id: "pending-topup", amount_fen: 500, status: "pending", qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z" },
      transactions: [],
    });
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "用量与余额" }));
    expect(await screen.findByAltText("WeChat Pay QR code")).toHaveAttribute("src", "data:image/png;base64,cGF5");
    expect(screen.getByText("Waiting for payment")).toBeInTheDocument();
    expect(screen.getByRole("spinbutton", { name: /Top-up amount/ })).toHaveValue(5);
  });

  it("refreshes the top-up and balance when a billing event is pushed", async () => {
    const pendingBilling = {
      account_id: account.id,
      balance_units: 0,
      input_price_fen_per_million: 100,
      output_price_fen_per_million: 200,
      currency: "CNY" as const,
      balance_unit: "1e-8 CNY",
      topup_enabled: true,
      topup_amounts_fen: [500],
      pending_topup_order: { id: "pending-topup", amount_fen: 500, status: "pending" as const, qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z" },
      transactions: [],
    };
    const paidBilling = { ...pendingBilling, balance_units: 500_000_000, pending_topup_order: null, transactions: [
      { id: "top-up-1", amount_units: 500_000_000, kind: "adjustment" as const, tokens: 0, token_price_fen_per_million: 0, input_tokens: null, output_tokens: null, input_price_fen_per_million: 0, output_price_fen_per_million: 0, input_amount_units: null, output_amount_units: null, run_id: null, payment_order_id: "pending-topup", note: "充值 5 元", created_at: "2026-11-15T10:00:00Z" },
    ] };
    vi.spyOn(api.webAuth, "billing").mockResolvedValueOnce(pendingBilling).mockResolvedValueOnce(paidBilling);
    const getOrder = vi.spyOn(api.webAuth, "billingTopUpOrder").mockResolvedValue({ order: { id: "pending-topup", amount_fen: 500, status: "paid", qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z" } });
    let push!: (event: { kind: string }) => void;
    let reportStatus!: (status: "connected" | "reconnecting" | "disconnected") => void;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler, onStatus) => { push = handler; reportStatus = onStatus!; return { close: vi.fn() }; });
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "用量与余额" }));
    expect(await screen.findByText("Waiting for payment")).toBeInTheDocument();
    await act(async () => { reportStatus("connected"); });
    expect(screen.getByText(/Billing notifications connected/)).toBeInTheDocument();
    await act(async () => { reportStatus("reconnecting"); });
    expect(screen.getByText(/disconnected; reconnecting/)).toBeInTheDocument();
    await act(async () => { reportStatus("connected"); });
    expect(getOrder).not.toHaveBeenCalled();
    await act(async () => { push({ kind: "billing.updated" }); });
    expect(await screen.findByText("Paid")).toBeInTheDocument();
    expect(await screen.findByText("Top-up received.")).toBeInTheDocument();
    expect(screen.getAllByText("¥5.00").length).toBeGreaterThan(0);
    expect(getOrder).toHaveBeenCalledOnce();
  });

  it("recovers a missed top-up event when the SSE connection opens or reconnects", async () => {
    const pendingBilling = {
      account_id: account.id,
      balance_units: 0,
      input_price_fen_per_million: 100,
      output_price_fen_per_million: 200,
      currency: "CNY" as const,
      balance_unit: "1e-8 CNY",
      topup_enabled: true,
      topup_amounts_fen: [500],
      pending_topup_order: { id: "pending-topup", amount_fen: 500, status: "pending" as const, qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z" },
      transactions: [],
    };
    const paidBilling = { ...pendingBilling, balance_units: 500_000_000, pending_topup_order: null, transactions: [
      { id: "top-up-1", amount_units: 500_000_000, kind: "adjustment" as const, tokens: 0, token_price_fen_per_million: 0, input_tokens: null, output_tokens: null, input_price_fen_per_million: 0, output_price_fen_per_million: 0, input_amount_units: null, output_amount_units: null, run_id: null, payment_order_id: "pending-topup", note: "充值 5 元", created_at: "2026-11-15T10:00:00Z" },
    ] };
    vi.spyOn(api.webAuth, "billing").mockResolvedValueOnce(pendingBilling).mockResolvedValueOnce(paidBilling);
    const getOrder = vi.spyOn(api.webAuth, "billingTopUpOrder").mockResolvedValue({ order: { id: "pending-topup", amount_fen: 500, status: "paid", qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z" } });
    let push!: (event: { kind: string }) => void;
    vi.spyOn(api, "runtimeEvents").mockImplementation((handler) => { push = handler; return { close: vi.fn() }; });
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "用量与余额" }));
    expect(await screen.findByText("Waiting for payment")).toBeInTheDocument();
    await act(async () => { push({ kind: "workspace.sync" }); });
    expect(await screen.findByText("Paid")).toBeInTheDocument();
    expect(await screen.findByText("Top-up received.")).toBeInTheDocument();
    expect(screen.getAllByText("¥5.00").length).toBeGreaterThan(0);
    expect(getOrder).toHaveBeenCalledOnce();
  });

  it("uses low-frequency polling as a fallback while the event stream is connected", async () => {
    vi.useFakeTimers();
    vi.spyOn(api.webAuth, "billing").mockResolvedValue({
      account_id: account.id,
      balance_units: 0,
      input_price_fen_per_million: 100,
      output_price_fen_per_million: 200,
      currency: "CNY",
      balance_unit: "1e-8 CNY",
      topup_enabled: true,
      topup_amounts_fen: [500],
      pending_topup_order: { id: "pending-topup", amount_fen: 500, status: "pending", qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z" },
      transactions: [],
    });
    const getOrder = vi.spyOn(api.webAuth, "billingTopUpOrder").mockResolvedValue({ order: {
      id: "pending-topup", amount_fen: 500, status: "pending", qr_data: "data:image/png;base64,cGF5", created_at: "2026-11-15T10:00:00Z",
    } });
    let reportStatus!: (status: "connected" | "reconnecting" | "disconnected") => void;
    vi.spyOn(api, "runtimeEvents").mockImplementation((_handler, onStatus) => {
      reportStatus = onStatus!;
      return { close: vi.fn() };
    });
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("button", { name: "用量与余额" }));
    act(() => { reportStatus("disconnected"); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getByText("Waiting for payment")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(getOrder).toHaveBeenCalledOnce();
    await act(async () => { reportStatus("connected"); });
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(getOrder).toHaveBeenCalledTimes(2);
  });

  it("shows administrators version information without desktop update controls", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: async () => ({ channel: "android", artifact: { version: "0.2.86" } }),
    } as Response);
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      startupUpdate={{ available: true, version: "99.0.0", currentVersion: version, body: null }}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("button", { name: "扩展与工作区" }));
    fireEvent.click(screen.getByRole("button", { name: "Version information" }));
    expect(screen.getByRole("heading", { name: "Version information" })).toBeInTheDocument();
    const webVersion = screen.getByText("Web interface version").parentElement!;
    const androidVersion = (await screen.findByText("Android app version")).parentElement!;
    expect(within(webVersion).getByText(version)).toBeInTheDocument();
    expect(await within(androidVersion).findByText("0.2.86")).toBeInTheDocument();
    expect(screen.getByText(/An administrator upgrades the Web service on the server/)).toBeInTheDocument();
    const downloadLink = screen.getByRole("link", { name: "Open Web release downloads" });
    expect(downloadLink).toHaveAttribute("href", "https://hdupdate.myseek.fun/hyperagent/web/download.html");
    expect(downloadLink).toHaveAttribute("target", "_blank");
    expect(downloadLink).toHaveAttribute("rel", "noopener noreferrer");
    const mobileDownloadLink = screen.getByRole("link", { name: "Open Android app download page" });
    expect(mobileDownloadLink).toHaveAttribute("href", "https://hdupdate.myseek.fun/hyperagent/app/android/download.html");
    expect(mobileDownloadLink).toHaveAttribute("target", "_blank");
    expect(mobileDownloadLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("button", { name: /check for updates|install update|restart now|save update/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByText("99.0.0")).not.toBeInTheDocument();
    expect(document.querySelector(".settings-nav-update-dot")).not.toBeInTheDocument();
  });

  it("shows ordinary Web users version information and only the mobile download", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: async () => ({ channel: "android", artifact: { version: "0.2.86" } }),
    } as Response);
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    const navigation = within(screen.getByRole("navigation", { name: "Settings sections" }));
    const navigationLabels = navigation.getAllByRole("button").map((button) => button.textContent?.trim());
    expect(navigationLabels.indexOf("Version information")).toBe(navigationLabels.indexOf("Appearance") + 1);
    fireEvent.click(screen.getByRole("button", { name: "Version information" }));
    expect(screen.getByRole("heading", { name: "Version information" })).toBeInTheDocument();
    const webVersion = screen.getByText("Web interface version").parentElement!;
    const androidVersion = (await screen.findByText("Android app version")).parentElement!;
    expect(within(webVersion).getByText(version)).toBeInTheDocument();
    expect(await within(androidVersion).findByText("0.2.86")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open Web release downloads" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Android app download page" })).toHaveAttribute("href", "https://hdupdate.myseek.fun/hyperagent/app/android/download.html");
  });

  it("opens ordinary users on the shared account page with the standard page header", () => {
    const onLogout = vi.fn();
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={account}
      onLogout={onLogout}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    expect(screen.getByRole("heading", { name: "账号", level: 1 })).toBeInTheDocument();
    expect(screen.getByTestId("embedded-account-content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "账号" })).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("button", { name: "Environment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "用户管理" })).not.toBeInTheDocument();
    const logoutButton = screen.getByRole("button", { name: "Log out" });
    expect(logoutButton).toHaveClass("settings-logout-icon");
    fireEvent.click(logoutButton);
    expect(onLogout).toHaveBeenCalledOnce();
  });

  it("opens administrators on the account page instead of model configuration", () => {
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    expect(screen.getByRole("button", { name: "账号" })).toHaveAttribute("aria-current", "page");
    const administrationToggle = screen.getByRole("button", { name: "用户与计费" });
    expect(administrationToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "用户管理" })).not.toBeInTheDocument();
    fireEvent.click(administrationToggle);
    expect(administrationToggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "用户管理" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "邀请码管理" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "账号管理" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "授权管理" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "SMTP服务管理" })).toBeInTheDocument();
    expect(Array.from(document.querySelectorAll("#settings-nav-administration button:not(.settings-navigation-group-toggle)"), (button) => button.textContent))
      .toEqual(["用户管理", "订阅管理", "邀请码管理", "SMTP服务管理"]);
    fireEvent.click(administrationToggle);
    expect(administrationToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "用户管理" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Model configurations" })).not.toBeInTheDocument();
    const serviceToggle = screen.getByRole("button", { name: "服务设置" });
    expect(serviceToggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(serviceToggle);
    expect(serviceToggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Model configurations" })).not.toHaveAttribute("aria-current", "page");
    const navigationLabels = Array.from(document.querySelectorAll("#settings-nav-service button"), (button) => button.textContent);
    const contextIndex = navigationLabels.indexOf("Context");
    expect(contextIndex).toBeGreaterThanOrEqual(0);
    expect(navigationLabels.slice(contextIndex, contextIndex + 3)).toEqual(["Context", "Tool permissions", "Web features"]);
    expect(screen.queryByRole("button", { name: "Environment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "IM" })).not.toBeInTheDocument();
  });

  it("opens invitation management as a separate page under administration", () => {
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("button", { name: "用户与计费" }));
    fireEvent.click(screen.getByRole("button", { name: "邀请码管理" }));
    expect(screen.getByRole("heading", { name: "邀请码管理" })).toBeInTheDocument();
    expect(screen.getByTestId("invitation-management-content")).toBeInTheDocument();
    expect(screen.queryByTestId("combined-account-operations")).not.toBeInTheDocument();
  });

  it("restores a previously selected administrator section with its group expanded", () => {
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }} initialSection="users"
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);

    expect(screen.getByRole("button", { name: "用户管理" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "用户与计费" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("heading", { name: "用户管理", level: 1 })).toBeInTheDocument();
  });

  it("shows publication link configuration to Web administrators", async () => {
    const publicationSettings = vi.spyOn(api, "webPublicationSettings").mockResolvedValue({ mode: "domain", base_url: "https://pages.example.test" });
    const publicationAddresses = vi.spyOn(api, "webPublicationAddresses").mockResolvedValue({ addresses: [{ interface: "Ethernet", address: "192.168.1.20" }] });
    const webSettings = vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    const applicationSettings = vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.test" });
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("button", { name: "服务设置" }));
    fireEvent.click(screen.getByRole("button", { name: /web features|网页功能/i }));
    expect(await screen.findByRole("heading", { name: /website publishing service|网页发布服务/i })).toBeInTheDocument();
    expect(await screen.findByDisplayValue("https://pages.example.test")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: /链接类型|Link type/i }), { target: { value: "ip" } });
    fireEvent.change(await screen.findByRole("combobox", { name: /探测到的本机 IPv4|Detected local IPv4 addresses/i }), { target: { value: "192.168.1.20" } });
    expect(screen.getByLabelText(/服务器 IP 与协议|Server IP and scheme/i)).toHaveValue("http://192.168.1.20");
    expect(screen.getByLabelText(/服务器 IP 与协议|Server IP and scheme/i).parentElement?.querySelector(".web-publication-ip-control > span")).toHaveTextContent(/8870/);
    expect(publicationSettings).toHaveBeenCalledOnce();
    expect(publicationAddresses).toHaveBeenCalledOnce();
    publicationSettings.mockRestore();
    publicationAddresses.mockRestore();
    webSettings.mockRestore();
    applicationSettings.mockRestore();
  });

  it("opens API Key management from its own settings section for regular users", () => {
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={account}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "API Key" }));

    expect(screen.getByRole("heading", { name: "API Key", level: 1 })).toBeInTheDocument();
    expect(screen.getByTestId("embedded-access-key-content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "API Key" })).toHaveAttribute("aria-current", "page");
  });

  it("keeps password management inside the account settings section", () => {
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={account}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    expect(screen.queryByRole("button", { name: "密码管理" })).not.toBeInTheDocument();
    expect(screen.getByTestId("embedded-account-content")).toBeInTheDocument();
  });

  it("combines account operations and authorization behind one account selector", () => {
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "用户与计费" }));
    fireEvent.click(screen.getByRole("button", { name: "用户管理" }));

    const accountSelector = screen.getByRole("combobox", { name: "选择账号" });
    expect(screen.getByTestId("combined-account-operations")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "用户管理", level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "授权管理", level: 1 })).not.toBeInTheDocument();
    fireEvent.change(accountSelector, { target: { value: "target-1" } });
    expect(screen.getByTestId("embedded-authorization-content")).toHaveAttribute("data-managed-account-id", "target-1");
    expect(screen.getAllByLabelText("选择账号")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "用户管理" })).toHaveAttribute("aria-current", "page");
  });

  it("opens system configuration in its own administrator section", () => {
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "用户与计费" }));
    fireEvent.click(screen.getByRole("button", { name: "SMTP服务管理" }));

    expect(screen.getByRole("heading", { name: "SMTP服务管理", level: 1 })).toBeInTheDocument();
    expect(screen.getByTestId("embedded-config-management-content")).toBeInTheDocument();
  });

  it("lets ordinary users manage project resources while keeping global service configuration hidden", () => {
    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={account}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Scheduled tasks" }));

    expect(screen.getByTestId("schedule-settings-content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scheduled tasks" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Agents" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "MCP servers" })).toBeInTheDocument();
  });

  it("enables saved credential actions in the administrator settings page", async () => {
    vi.spyOn(api, "webSettings").mockResolvedValue({
      provider: "tavily",
      max_search_calls_per_run: 8,
      tavily_api_key_configured: true,
      tavily_api_key_length: 32,
    });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.baidu.com",
      web_search_max_calls_per_run: 8,
    });

    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      onClose={vi.fn()}
      onThemeChange={vi.fn()}
      onAccentChange={vi.fn()}
      onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
      onPermissionSaved={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "服务设置" }));
    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    const keyInput = await screen.findByPlaceholderText("Paste Tavily API key");
    await waitFor(() => expect(keyInput).toHaveValue("*".repeat(32)));
    expect(keyInput).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "Show Tavily API key" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Copy Tavily API key" })).toBeEnabled();
  });

  it("never copies a model key mask on failure, and revealing a key does not replace it on save", async () => {
    const profile: Profile = { id: "model-provider", name: "Provider", provider: "openai_compatible", base_url: "https://provider.example/v1", model: "model-a", temperature: 0.2, api_key_env: "MODEL_TEST_KEY", api_key_configured: true, api_key_length: 12, is_default: true };
    vi.spyOn(api, "profileModels").mockResolvedValue({ base_url: profile.base_url, models: ["model-a"], capabilities: [] });
    const read = vi.spyOn(api, "profileApiKey").mockRejectedValue(new Error("Credential read denied"));
    const save = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    render(<Settings profiles={[profile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={{ ...account, role: "admin" }} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()} onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "服务设置" }));
    fireEvent.click(screen.getByRole("button", { name: "Model configurations" }));
    fireEvent.click(await screen.findByRole("button", { name: "Copy API key" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Credential read denied");
    expect(writeText).not.toHaveBeenCalled();
    read.mockResolvedValue({ api_key: "saved-model-secret" });
    fireEvent.click(screen.getByRole("button", { name: "Show API key" }));
    await screen.findByDisplayValue("saved-model-secret");
    fireEvent.click(screen.getByRole("button", { name: "Hide API key" }));
    expect(screen.getByDisplayValue("saved-model-secret")).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({ id: profile.id, api_key: undefined })));
  });
});
