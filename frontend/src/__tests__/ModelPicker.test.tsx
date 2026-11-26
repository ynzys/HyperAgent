import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ModelPicker } from "../ModelPicker";
import type { Profile } from "../api";

const profiles: Profile[] = [
  { id: "deepseek", name: "DeepSeek V4", provider: "openai_compatible", model: "deepseek-v4-flash", base_url: "http://localhost", api_key_env: "KEY", temperature: 1, is_default: true, api_key_configured: true },
  { id: "qwen", name: "Qwen", provider: "openai_compatible", model: "qwen-2.5-coder", base_url: "http://localhost", api_key_env: "KEY", temperature: 1, is_default: false, api_key_configured: true },
];

describe("ModelPicker", () => {
  it("shows the full selected and menu model IDs on hover", () => {
    const longModelId = "minicpm5-1b-claude-opus-fable5-thinking@long-provider-name";
    render(<ModelPicker conversationId="conversation-1" profiles={profiles} modelIdsByProfile={{ deepseek: [longModelId] }} selectedProfileId="deepseek" selectedModelId={longModelId} disabled={false} onSelect={vi.fn().mockResolvedValue(undefined)} />);

    expect(screen.getByRole("button", { name: longModelId })).toHaveAttribute("title", longModelId);
    fireEvent.click(screen.getByRole("button", { name: longModelId }));
    fireEvent.click(screen.getByRole("menuitem", { name: "DeepSeek V4" }));
    expect(screen.getByRole("menuitem", { name: longModelId })).toHaveAttribute("title", longModelId);
  });

  it("waits for a model choice before persisting a selected API profile", async () => {
    const onSelect = vi.fn().mockResolvedValue(undefined);
    render(<ModelPicker conversationId="conversation-1" profiles={profiles} modelIdsByProfile={{ deepseek: ["deepseek-v4-flash"], qwen: ["qwen-2.5-coder", "qwen-3"] }} selectedProfileId="deepseek" selectedModelId="deepseek-v4-flash" disabled={false} onSelect={onSelect} />);

    fireEvent.click(screen.getByRole("button", { name: "deepseek-v4-flash" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Qwen" }));

    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("menuitem", { name: "qwen-3" }));

    await waitFor(() => expect(onSelect).toHaveBeenCalledWith("qwen", "qwen-3"));
  });

  it("refreshes Web-authorized profiles before showing the profile menu", async () => {
    const onRefreshDirectory = vi.fn().mockResolvedValue({
      profiles: [profiles[0]],
      modelIdsByProfile: { deepseek: ["deepseek-v4-pro", "deepseek-v4-flash"] },
    });
    render(<ModelPicker
      conversationId="conversation-1"
      profiles={profiles}
      modelIdsByProfile={{ deepseek: ["deepseek-v4-flash"], qwen: ["qwen-2.5-coder"] }}
      selectedProfileId="deepseek"
      selectedModelId="deepseek-v4-flash"
      disabled={false}
      onRefreshDirectory={onRefreshDirectory}
      onSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    fireEvent.click(screen.getByRole("button", { name: "deepseek-v4-flash" }));

    expect(await screen.findByRole("menuitem", { name: "DeepSeek V4" })).toBeInTheDocument();
    expect(onRefreshDirectory).toHaveBeenCalledOnce();
    expect(screen.queryByRole("menuitem", { name: "Qwen" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: "DeepSeek V4" }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "deepseek-v4-flash",
      "deepseek-v4-pro",
    ]);
    expect(screen.getByRole("menuitem", { name: "deepseek-v4-pro" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "qwen-2.5-coder" })).not.toBeInTheDocument();
  });

  it("persists the current model's vision state from the chat control", async () => {
    const onVisionStateChange = vi.fn().mockResolvedValue(undefined);
    render(<ModelPicker
      conversationId="conversation-1"
      profiles={profiles}
      modelIdsByProfile={{ deepseek: ["deepseek-v4-flash"] }}
      selectedProfileId="deepseek"
      selectedModelId="deepseek-v4-flash"
      selectedModelCapability={{ model_id: "deepseek-v4-flash", context_window: 32768, vision_input: false, source: "manual", vision_state: "unsupported" }}
      disabled={false}
      onSelect={vi.fn().mockResolvedValue(undefined)}
      onVisionStateChange={onVisionStateChange}
    />);

    // The marker names the state it shows instead of reading as a plain off switch.
    const marker = screen.getByRole("button", { name: "Vision input: Not supported. Select to change." });
    expect(marker).toHaveClass("unsupported");
    fireEvent.click(marker);

    const unknown = screen.getByRole("menuitemradio", { name: "Unknown" });
    expect(screen.getByRole("menuitemradio", { name: "Not supported" })).toHaveAttribute("aria-checked", "true");
    expect(unknown).toHaveAttribute("aria-checked", "false");
    fireEvent.click(unknown);

    await waitFor(() => expect(onVisionStateChange).toHaveBeenCalledWith("deepseek", "deepseek-v4-flash", "unknown"));
  });
});
