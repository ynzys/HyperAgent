import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PodcastGenerationSettings } from "../PodcastGenerationSettings";
import { api, type PodcastGenerationSettings as PodcastProfile } from "../api";

vi.mock("../clipboard", () => ({ writeClipboardText: vi.fn().mockResolvedValue(undefined) }));

const profile: PodcastProfile = {
  id: "podcast-qianwen-cloud",
  provider: "qianwen_cloud",
  name: "千问云播客生成",
  base_url: "https://cn-beijing.maas.qianwenaiapi.com",
  model: "qwen-audio-3.1-tts-next",
  model_ids: ["qwen-audio-3.1-tts-next"],
  api_key_env: "HYPERAGENT_QWEN_PODCAST_API_KEY",
  transport_mode: "direct",
  proxy_url: "",
  is_active: false,
  api_key_configured: true,
  api_key_length: 16,
  created_at: "2026-12-05T00:00:00Z",
  updated_at: "2026-12-05T00:00:00Z",
};

describe("PodcastGenerationSettings", () => {
  afterEach(() => vi.restoreAllMocks());

  it("loads the Qwen Cloud profile and keeps a saved key masked", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile]);
    vi.spyOn(api, "savePodcastGenerationSettings").mockResolvedValue(profile);
    render(<PodcastGenerationSettings />);

    expect(await screen.findByDisplayValue("qwen-audio-3.1-tts-next")).toBeInTheDocument();
    expect(screen.getByDisplayValue("https://cn-beijing.maas.qianwenaiapi.com")).toBeInTheDocument();
    const keyInput = screen.getByLabelText("API key");
    expect(keyInput).toHaveAttribute("type", "password");
    expect(keyInput).toHaveValue("****************");
  });

  it("reveals the saved key through the protected key endpoint and sets the profile as default", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile]);
    vi.spyOn(api, "podcastGenerationApiKey").mockResolvedValue({ api_key: "actual-podcast-key" });
    const activate = vi.spyOn(api, "activatePodcastGenerationProfile").mockResolvedValue({ ...profile, is_active: true });
    render(<PodcastGenerationSettings />);

    await screen.findByDisplayValue("qwen-audio-3.1-tts-next");
    fireEvent.click(screen.getByRole("button", { name: "Show API key" }));
    expect(await screen.findByDisplayValue("actual-podcast-key")).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Set as default" }));
    await waitFor(() => expect(activate).toHaveBeenCalledWith(profile.id));
  });
});
