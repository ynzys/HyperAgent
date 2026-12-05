import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { VideoGenerationSettings } from "../VideoGenerationSettings";
import { api, type VideoGenerationSettings as VideoSettingsData } from "../api";

vi.mock("../clipboard", () => ({ writeClipboardText: vi.fn().mockResolvedValue(undefined) }));

const profiles: VideoSettingsData[] = [
  {
    id: "video-google",
    provider: "google",
    name: "Google Gemini Omni Flash",
    base_url: "https://generativelanguage.googleapis.com",
    model: "gemini-omni-1.2-flash",
    model_ids: ["gemini-omni-1.2-flash"],
    api_key_env: "HYPERAGENT_GOOGLE_VIDEO_API_KEY",
    transport_mode: "system",
    proxy_url: "",
    is_active: false,
    api_key_configured: true,
    api_key_length: 12,
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
  },
  {
    id: "video-qianwen-cloud",
    provider: "qianwen_cloud",
    name: "千问云 Wan 视频生成",
    base_url: "https://cn-beijing.maas.qianwenaiapi.com",
    model: "wan3.0-video-prime",
    model_ids: ["wan3.0-video-prime", "wan3.0-video"],
    api_key_env: "HYPERAGENT_VIDEO_PROFILE_VIDEO_QIANWEN_CLOUD_API_KEY",
    transport_mode: "direct",
    proxy_url: "",
    is_active: false,
    api_key_configured: false,
    api_key_length: 0,
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
  },
  {
    id: "video-bytedance",
    provider: "bytedance",
    name: "火山引擎 Seedance",
    base_url: "https://ark.cn-beijing.volces.com/api/v3",
    model: "doubao-seedance-2-5-260628",
    model_ids: ["doubao-seedance-2-5-260628", "doubao-seedance-2-5-flash-261115"],
    api_key_env: "HYPERAGENT_VIDEO_PROFILE_VIDEO_BYTEDANCE_API_KEY",
    transport_mode: "direct",
    proxy_url: "",
    is_active: false,
    api_key_configured: false,
    api_key_length: 0,
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
  },
];

describe("VideoGenerationSettings", () => {
  afterEach(() => vi.restoreAllMocks());

  it("loads the three provider profiles and keeps their default model lists", async () => {
    vi.spyOn(api, "videoGenerationSettings").mockResolvedValue(profiles);
    vi.spyOn(api, "saveVideoGenerationSettings").mockResolvedValue(profiles[0]);

    render(<VideoGenerationSettings />);

    expect(await screen.findByDisplayValue("gemini-omni-1.2-flash")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /火山引擎 Seedance/ }));
    expect(screen.getByRole("option", { name: "doubao-seedance-2-5-260628" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "doubao-seedance-2-5-flash-261115" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /千问云 Wan/ }));
    expect(screen.getByRole("option", { name: "wan3.0-video-prime" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "wan3.0-video" })).toBeInTheDocument();
  });

  it("uses default terminology and the API-key application links", async () => {
    vi.spyOn(api, "videoGenerationSettings").mockResolvedValue(profiles);
    const activate = vi.spyOn(api, "activateVideoGenerationProfile").mockResolvedValue({ ...profiles[0], is_active: true });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });

    render(<VideoGenerationSettings />);
    await screen.findByDisplayValue("gemini-omni-1.2-flash");

    fireEvent.click(screen.getByRole("button", { name: "Set as default" }));
    await waitFor(() => expect(activate).toHaveBeenCalledWith("video-google"));
    expect(await screen.findByText(/Default/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Set as default" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Apply for API key" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /千问云 Wan/ }));
    fireEvent.click(screen.getByRole("button", { name: "Apply for API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenLastCalledWith("https://platform.qianwenai.com/home/api-keys"));

    fireEvent.click(screen.getByRole("button", { name: /火山引擎 Seedance/ }));
    expect(screen.getByRole("button", { name: "Get an API key and enable model service" })).toBeInTheDocument();
    expect(screen.getByText("Enable the service and add sufficient funds according to Volcengine requirements before use.")).toBeInTheDocument();
  });

  it("saves a profile without resending its masked key", async () => {
    vi.spyOn(api, "videoGenerationSettings").mockResolvedValue([profiles[0]]);
    const save = vi.spyOn(api, "saveVideoGenerationSettings").mockResolvedValue(profiles[0]);

    render(<VideoGenerationSettings />);
    await screen.findByDisplayValue("gemini-omni-1.2-flash");
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
      id: "video-google",
      provider: "google",
      model: "gemini-omni-1.2-flash",
      model_ids: ["gemini-omni-1.2-flash"],
      is_active: false,
    })));
    expect(save.mock.calls[0][0].api_key).toBeUndefined();
  });

  it("retrieves a saved key only when the user reveals or copies it", async () => {
    vi.spyOn(api, "videoGenerationSettings").mockResolvedValue([profiles[0]]);
    const readKey = vi.spyOn(api, "videoGenerationApiKey").mockResolvedValue({ api_key: "google-video-secret" });

    render(<VideoGenerationSettings />);
    await screen.findByDisplayValue("gemini-omni-1.2-flash");
    expect(readKey).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Copy API key")).toBeInTheDocument();
    expect(screen.getByLabelText("Show API key")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Show API key"));
    expect(await screen.findByDisplayValue("google-video-secret")).toBeInTheDocument();
    expect(readKey).toHaveBeenCalledWith("video-google");
  });
});
