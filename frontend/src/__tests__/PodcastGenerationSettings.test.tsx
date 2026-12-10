import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PodcastGenerationSettings } from "../PodcastGenerationSettings";
import { api, type PodcastGenerationSettings as PodcastProfile } from "../api";

vi.mock("../clipboard", () => ({ writeClipboardText: vi.fn().mockResolvedValue(undefined) }));

const profile: PodcastProfile = {
  id: "podcast-volcengine",
  provider: "bytedance",
  name: "火山引擎 Seed-Audio",
  base_url: "https://ark.cn-beijing.volces.com/api/v3",
  model: "doubao-seed-audio-1-5-261128",
  model_ids: ["doubao-seed-audio-1-5-261128"],
  api_key_env: "HYPERAGENT_VOLCENGINE_PODCAST_API_KEY",
  transport_mode: "direct",
  proxy_url: "",
  tos_bucket: "hyperagent-video-test",
  tos_prefix: "hyperagent/podcasts/",
  is_active: true,
  api_key_configured: true,
  api_key_length: 16,
  created_at: "2026-12-05T00:00:00Z",
  updated_at: "2026-12-05T00:00:00Z",
};
const qwenProfile: PodcastProfile = {
  ...profile,
  id: "audio-qwen3-tts",
  provider: "qwen3_tts",
  name: "Qwen3-TTS local",
  base_url: "https://llm.strata.remindlog.com/v1",
  model: "Qwen3-TTS-12Hz-1.7B-Base-8bit",
  model_ids: ["Qwen3-TTS-12Hz-1.7B-Base-8bit"],
  api_key_env: "HYPERAGENT_QWEN3_TTS_API_KEY",
  tos_bucket: "",
  tos_prefix: "",
  is_active: false,
  api_key_configured: false,
  api_key_length: 0,
};
describe("PodcastGenerationSettings", () => {
  afterEach(() => vi.restoreAllMocks());

  it("loads the Seed-Audio profile and keeps a saved key masked", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile]);
    vi.spyOn(api, "savePodcastGenerationSettings").mockResolvedValue(profile);
    render(<PodcastGenerationSettings />);

    expect(await screen.findByDisplayValue("doubao-seed-audio-1-5-261128")).toBeInTheDocument();
    expect(screen.getByDisplayValue("https://ark.cn-beijing.volces.com/api/v3")).toBeInTheDocument();
    expect(screen.getByDisplayValue("hyperagent-video-test")).toBeInTheDocument();
    expect(screen.getByDisplayValue("hyperagent/podcasts/")).toBeInTheDocument();
    const keyInput = screen.getByLabelText("API key");
    expect(keyInput).toHaveAttribute("type", "password");
    expect(keyInput).toHaveValue("****************");
  });

  it("reveals the saved key and treats the sole Seed-Audio endpoint as the default", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile]);
    vi.spyOn(api, "podcastGenerationApiKey").mockResolvedValue({ api_key: "actual-podcast-key" });
    render(<PodcastGenerationSettings />);

    await screen.findByDisplayValue("doubao-seed-audio-1-5-261128");
    fireEvent.click(screen.getByRole("button", { name: "Show API key" }));
    expect(await screen.findByDisplayValue("actual-podcast-key")).toHaveAttribute("type", "text");
    expect(screen.queryByRole("button", { name: "Set as default" })).not.toBeInTheDocument();
    expect(screen.getByText(/Default/)).toBeInTheDocument();
  });

  it("shows only the Seed-Audio profile and its Ark endpoint settings", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile]);
    render(<PodcastGenerationSettings />);

    expect(await screen.findByDisplayValue("doubao-seed-audio-1-5-261128")).toBeInTheDocument();
    expect(screen.getByDisplayValue("https://ark.cn-beijing.volces.com/api/v3")).toBeInTheDocument();
    expect(screen.getByLabelText("Provider")).toHaveValue("Volcengine Seed-Audio");
    expect(screen.getByPlaceholderText("Saved. Leave blank to keep the current key.")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("Enter Ark endpoint ID, e.g. doubao-seed-audio-1-5-261128")).toBeInTheDocument();
  });

  it("configures Qwen3-TTS as an optional-key narration engine", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile, qwenProfile]);
    const activate = vi.spyOn(api, "activatePodcastGenerationProfile").mockResolvedValue({ ...qwenProfile, is_active: true });
    render(<PodcastGenerationSettings />);

    fireEvent.click(await screen.findByRole("button", { name: /Qwen3-TTS local/ }));
    expect(screen.getByLabelText("Provider")).toHaveValue("Qwen3-TTS (MLX Audio)");
    expect(screen.getByDisplayValue("https://llm.strata.remindlog.com/v1")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("Usually not required for a local service")).toBeInTheDocument();
    expect(screen.queryByLabelText("TOS bucket")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Set as default" }));
    await waitFor(() => expect(activate).toHaveBeenCalledWith(qwenProfile.id));
  });

  it("explains TOS setup and opens the bucket and Ark authorization guides", async () => {
    vi.spyOn(api, "podcastGenerationSettings").mockResolvedValue([profile]);
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    render(<PodcastGenerationSettings />);

    expect(await screen.findByText(/private bucket in Beijing/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Create or manage bucket"));
    fireEvent.click(screen.getByText("View Ark authorization steps"));

    expect(openExternalUrl).toHaveBeenNthCalledWith(1, "https://console.volcengine.com/tos/bucket");
    expect(openExternalUrl).toHaveBeenNthCalledWith(
      2,
      "https://console.volcengine.com/ark/region:cn-beijing/docs/project-configuration#4eb1b277",
    );
  });
});
