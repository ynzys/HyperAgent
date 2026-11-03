import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { api, type Profile } from "../api";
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

    fireEvent.click(screen.getByRole("button", { name: "Web access" }));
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
