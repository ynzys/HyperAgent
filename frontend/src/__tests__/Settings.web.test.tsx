import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { WebAccount } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

vi.mock("../WebAuthGate", () => ({
  WebAuthGate: () => <><header className="settings-page-header"><h1>账号</h1></header><div data-testid="embedded-account-content">账号内容</div></>,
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
};

describe("Web Settings", () => {
  it("opens ordinary users on the shared account page with the standard page header", () => {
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

    expect(screen.getByRole("heading", { name: "账号", level: 1 })).toBeInTheDocument();
    expect(screen.getByTestId("embedded-account-content")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "账号" })).toHaveAttribute("aria-current", "page");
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
  });
});
