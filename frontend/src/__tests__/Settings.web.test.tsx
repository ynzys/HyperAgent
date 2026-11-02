import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { WebAccount } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

vi.mock("../WebAuthGate", () => ({
  WebAuthGate: ({ accessKeysOnly = false, passwordOnly = false }: { accessKeysOnly?: boolean; passwordOnly?: boolean }) => <><header className="settings-page-header"><h1>{passwordOnly ? "密码管理" : accessKeysOnly ? "API Key" : "账号"}</h1></header><div data-testid={passwordOnly ? "embedded-password-content" : accessKeysOnly ? "embedded-access-key-content" : "embedded-account-content"}>{passwordOnly ? "密码表单" : accessKeysOnly ? "密钥内容" : "账号内容"}</div></>,
}));

vi.mock("../ScheduleSettings", () => ({
  ScheduleSettings: () => <div data-testid="schedule-settings-content" />,
}));

import { Settings } from "../Settings";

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
    expect(screen.queryByRole("button", { name: "Environment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "IM" })).not.toBeInTheDocument();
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

  it("opens password management from a dedicated settings section", () => {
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

    fireEvent.click(screen.getByRole("button", { name: "密码管理" }));

    expect(screen.getByRole("heading", { name: "密码管理", level: 1 })).toBeInTheDocument();
    expect(screen.getByTestId("embedded-password-content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "密码管理" })).toHaveAttribute("aria-current", "page");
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

  it("keeps Web credentials write-only in the administrator settings page", async () => {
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

    fireEvent.click(screen.getByRole("button", { name: "Web access" }));
    const keyInput = await screen.findByPlaceholderText("Paste Tavily API key");
    await waitFor(() => expect(keyInput).toHaveValue("*".repeat(32)));
    expect(keyInput).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "Show Tavily API key" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Copy Tavily API key" })).toBeDisabled();
  });
});
