import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ImSettings } from "../ImSettings";
import { api, type ImFeishuChannel } from "../api";

const channel: ImFeishuChannel = {
  provider: "feishu",
  channel_id: "bot-local-1",
  name: "Ops bot",
  app_id: "cli_ops",
  enabled: false,
  app_secret_configured: true,
  status: "disabled",
  status_error: null,
  discovered_endpoint_count: 2,
  updated_at: "2026-09-23T00:00:00Z",
};

const applicationSettings = { default_web_url: "https://www.baidu.com", persist_im_bindings: false };

describe("IM channel settings", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows the trust warning and saves credentials without revealing a saved secret", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [channel] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue(applicationSettings);
    const save = vi.spyOn(api, "saveImFeishuChannel").mockResolvedValue({ ...channel, enabled: true });
    const toggle = vi.spyOn(api, "setImFeishuChannelEnabled").mockResolvedValue({ ...channel, enabled: true, status: "running" });
    render(<ImSettings />);

    expect(await screen.findByRole("heading", { name: "Feishu bots" })).toBeInTheDocument();
    expect(screen.getByText(/Any Feishu identity that can interact with the enabled bot/)).toBeInTheDocument();
    expect(screen.queryByLabelText("App Secret")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Expand Ops bot" }));
    await screen.findByText(/2 chats discovered/);
    const secret = screen.getByLabelText(/App Secret/);
    expect(secret).toHaveAttribute("type", "password");
    expect(secret).toHaveValue("");

    const name = screen.getByLabelText("Bot name");
    fireEvent.change(name, { target: { value: "Ops bot updated" } });
    expect(name).toHaveValue("Ops bot updated");
    fireEvent.change(screen.getByLabelText("App ID"), { target: { value: "cli_ops_updated" } });
    fireEvent.change(secret, { target: { value: "replacement-secret" } });
    fireEvent.click(screen.getByRole("switch", { name: "Enable channel" }));
    await waitFor(() => expect(toggle).toHaveBeenCalledWith("bot-local-1", true));
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith("bot-local-1", {
      name: "Ops bot updated",
      app_id: "cli_ops_updated",
      app_secret: "replacement-secret",
      enabled: true,
    }));
    expect(secret).toHaveValue("");
    expect(screen.getByText(/2 chats discovered/)).toBeInTheDocument();
  });

  it("creates and removes a Feishu bot configuration", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue(applicationSettings);
    const save = vi.spyOn(api, "saveImFeishuChannel").mockResolvedValue(channel);
    const remove = vi.spyOn(api, "deleteImFeishuChannel").mockResolvedValue({ deleted: channel.channel_id });
    vi.stubGlobal("confirm", vi.fn(() => true));
    render(<ImSettings />);

    await screen.findByText("No Feishu bots configured.");
    fireEvent.click(await screen.findByRole("button", { name: "Add Feishu bot" }));
    fireEvent.change(screen.getByLabelText("Bot name"), { target: { value: "Ops bot" } });
    fireEvent.change(screen.getByLabelText("App ID"), { target: { value: "cli_ops" } });
    fireEvent.change(screen.getByLabelText(/App Secret/), { target: { value: "local-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith(null, {
      name: "Ops bot", app_id: "cli_ops", app_secret: "local-secret", enabled: false,
    }));
    fireEvent.click(await screen.findByRole("button", { name: "Delete bot" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith(channel.channel_id));
    expect(screen.queryByText(channel.channel_id)).not.toBeInTheDocument();
  });

  it("keeps saved bots collapsed and puts a new form before the bot list", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [channel] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue(applicationSettings);
    const { container } = render(<ImSettings />);

    await screen.findByRole("button", { name: "Expand Ops bot" });
    expect(screen.queryByLabelText("App ID")).not.toBeInTheDocument();
    expect(screen.queryByText(channel.channel_id)).not.toBeInTheDocument();
    expect(screen.queryByText(channel.app_id)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add Feishu bot" }));
    expect(screen.getByRole("heading", { name: "Feishu bot configuration" })).toBeInTheDocument();
    const editors = container.querySelectorAll(".im-channel-editor");
    expect(editors[0]?.querySelector("h3")).toHaveTextContent("Feishu bot configuration");
    expect(editors).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Collapse Ops bot" })).not.toBeInTheDocument();
  });

  it("cancels an unsaved bot form", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue(applicationSettings);
    render(<ImSettings />);

    await screen.findByText("No Feishu bots configured.");
    fireEvent.click(screen.getByRole("button", { name: "Add Feishu bot" }));
    expect(screen.getByRole("heading", { name: "Feishu bot configuration" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("heading", { name: "Feishu bot configuration" })).not.toBeInTheDocument();
    expect(screen.getByText("No Feishu bots configured.")).toBeInTheDocument();
  });

  it("saves the binding restore preference immediately", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue(applicationSettings);
    const save = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({ ...applicationSettings, persist_im_bindings: true });
    render(<ImSettings />);

    const toggle = await screen.findByRole("switch", { name: "Restore IM bindings after restart" });
    fireEvent.click(toggle);
    await waitFor(() => expect(save).toHaveBeenCalledWith({ persist_im_bindings: true }));
    expect(toggle).toHaveAttribute("aria-checked", "true");
  });
});
