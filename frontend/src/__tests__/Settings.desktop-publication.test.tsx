import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: false,
}));

import { Settings } from "../Settings";

afterEach(() => vi.restoreAllMocks());

describe("Desktop publication settings", () => {
  it("shows publication origin settings and lets the user select a detected IP", async () => {
    const publicationSettings = vi.spyOn(api, "webPublicationSettings").mockResolvedValue({ mode: "local", base_url: "" });
    const publicationAddresses = vi.spyOn(api, "webPublicationAddresses").mockResolvedValue({
      addresses: [{ interface: "Ethernet", address: "192.168.1.20" }],
    });
    vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.test", default_project_permission_preset: "controlled" });

    render(<Settings
      profiles={[]}
      theme="dark"
      resolvedTheme="dark"
      accent="neutral"
      chatDensity="standard"
      webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }}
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
    fireEvent.change(screen.getByRole("combobox", { name: /link type|链接类型/i }), { target: { value: "ip" } });
    fireEvent.change(await screen.findByRole("combobox", { name: /detected local ipv4|探测到的本机 ipv4/i }), { target: { value: "192.168.1.20" } });
    expect(screen.getByLabelText(/server ip and scheme|服务器 ip 与协议/i)).toHaveValue("http://192.168.1.20");
    expect(publicationSettings).toHaveBeenCalledOnce();
    expect(publicationAddresses).toHaveBeenCalledOnce();
  });
});
