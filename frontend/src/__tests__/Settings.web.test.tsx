import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Profile } from "../api";
import type { WebAccount } from "../api";
import { version } from "../../package.json";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

vi.mock("../WebAuthGate", () => ({
  WebAuthGate: ({ accessKeysOnly = false, passwordOnly = false, authorizationOnly = false, configManagementOnly = false, selectedManagedAccountId = "", hideAuthorizationAccountPicker = false, hideEmbeddedHeader = false }: { accessKeysOnly?: boolean; passwordOnly?: boolean; authorizationOnly?: boolean; configManagementOnly?: boolean; selectedManagedAccountId?: string; hideAuthorizationAccountPicker?: boolean; hideEmbeddedHeader?: boolean }) => <>{!hideEmbeddedHeader && <header className="settings-page-header"><h1>{configManagementOnly ? "SMTP服务管理" : authorizationOnly ? "授权管理" : passwordOnly ? "密码管理" : accessKeysOnly ? "API Key" : "账号"}</h1></header>}<div data-testid={configManagementOnly ? "embedded-config-management-content" : authorizationOnly ? "embedded-authorization-content" : accessKeysOnly ? "embedded-access-key-content" : "embedded-account-content"} data-managed-account-id={selectedManagedAccountId} data-picker-hidden={hideAuthorizationAccountPicker}>{configManagementOnly ? "SMTP 表单" : authorizationOnly ? "授权表单" : passwordOnly ? "密码表单" : accessKeysOnly ? "密钥内容" : "账号内容"}</div></>,
}));

vi.mock("../WebAccountManagement", () => ({
  WebAccountManagement: ({ selectedAccountId, onSelectedAccountChange }: { selectedAccountId: string; onSelectedAccountChange: (id: string) => void }) => <div data-testid="combined-account-operations"><h1>用户管理</h1><label>选择账号<select aria-label="选择账号" value={selectedAccountId} onChange={(event) => onSelectedAccountChange(event.target.value)}><option value="">未选择</option><option value="user-1">User</option><option value="target-1">Target</option></select></label></div>,
}));

vi.mock("../ScheduleSettings", () => ({
  ScheduleSettings: () => <div data-testid="schedule-settings-content" />,
}));

import { Settings } from "../Settings";

afterEach(() => vi.restoreAllMocks());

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
  it("shows administrators version information without desktop update controls", () => {
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
      webAccount={{ ...account, role: "admin" }}
      startupUpdate={{ available: true, version: "99.0.0", currentVersion: version, body: null }}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Version information" }));
    expect(screen.getByRole("heading", { name: "Version information" })).toBeInTheDocument();
    expect(screen.getByText("Web interface version")).toBeInTheDocument();
    expect(screen.getByText(version)).toBeInTheDocument();
    expect(screen.getByText(/An administrator upgrades the Web service on the server/)).toBeInTheDocument();
    const downloadLink = screen.getByRole("link", { name: "Open Web release downloads" });
    expect(downloadLink).toHaveAttribute("href", "https://hdupdate.myseek.fun/hydroagent/web/download.html");
    expect(downloadLink).toHaveAttribute("target", "_blank");
    expect(downloadLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("button", { name: /check for updates|install update|restart now|save update/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByText("99.0.0")).not.toBeInTheDocument();
    expect(document.querySelector(".settings-nav-update-dot")).not.toBeInTheDocument();
  });

  it("hides version management from ordinary Web users", () => {
    render(<Settings
      profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} webAccount={account}
      onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()}
      onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()}
    />);
    expect(screen.queryByRole("button", { name: /Version information|Updates/ })).not.toBeInTheDocument();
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
    expect(screen.getByRole("button", { name: "Model configurations" })).not.toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "用户管理" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "账号管理" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "授权管理" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "SMTP服务管理" })).toBeInTheDocument();
    const navigationLabels = Array.from(document.querySelectorAll(".settings-navigation-list button"), (button) => button.textContent);
    const contextIndex = navigationLabels.indexOf("Context");
    expect(contextIndex).toBeGreaterThanOrEqual(0);
    expect(navigationLabels.slice(contextIndex, contextIndex + 3)).toEqual(["Context", "Tool permissions", "Web features"]);
    expect(screen.queryByRole("button", { name: "Environment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "IM" })).not.toBeInTheDocument();
  });

  it("shows publication link configuration to Web administrators", async () => {
    const publicationSettings = vi.spyOn(api, "webPublicationSettings").mockResolvedValue({ mode: "domain", base_url: "https://pages.example.test" });
    const publicationAddresses = vi.spyOn(api, "webPublicationAddresses").mockResolvedValue({ addresses: [{ interface: "Ethernet", address: "192.168.1.20" }] });
    const webSettings = vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    const applicationSettings = vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.test", default_project_permission_preset: "controlled" });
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
    fireEvent.click(screen.getByRole("button", { name: /web features|网页功能/i }));
    expect(await screen.findByRole("heading", { name: /published website links|网页发布链接/i })).toBeInTheDocument();
    expect(await screen.findByDisplayValue("https://pages.example.test")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: /链接类型|Link type/i }), { target: { value: "ip" } });
    fireEvent.change(await screen.findByRole("combobox", { name: /探测到的本机 IPv4|Detected local IPv4 addresses/i }), { target: { value: "192.168.1.20" } });
    expect(screen.getByLabelText(/服务器 IP 与协议|Server IP and scheme/i)).toHaveValue("http://192.168.1.20");
    expect(screen.getByLabelText(/服务器 IP 与协议|Server IP and scheme/i).parentElement?.querySelector(".web-publication-ip-control > span")).toHaveTextContent(/8770/);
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

    fireEvent.click(screen.getByRole("button", { name: "用户管理" }));

    const accountSelector = screen.getByRole("combobox", { name: "选择账号" });
    expect(screen.getByTestId("combined-account-operations")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "用户管理", level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "授权管理", level: 1 })).not.toBeInTheDocument();
    expect(screen.getByTestId("embedded-authorization-content")).toHaveAttribute("data-picker-hidden", "true");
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

    fireEvent.click(screen.getByRole("button", { name: "SMTP服务管理" }));

    expect(screen.getByRole("heading", { name: "SMTP服务管理", level: 1 })).toBeInTheDocument();
    expect(screen.getByTestId("embedded-config-management-content")).toBeInTheDocument();
  });

  it("lets ordinary users open scheduled task management while keeping service configuration hidden", () => {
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
    expect(screen.queryByRole("button", { name: "Agents" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "MCP servers" })).not.toBeInTheDocument();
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
      default_project_permission_preset: "controlled",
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
