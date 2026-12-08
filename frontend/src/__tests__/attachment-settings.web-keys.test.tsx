import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AudioTranscriptionSettings } from "../AudioTranscriptionSettings";
import { OcrSettings } from "../OcrSettings";
import { VideoUnderstandingSettings } from "../VideoUnderstandingSettings";
import { api } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(), IS_WEB_MODE: true,
}));

const audioProfile = {
  id: "audio-qianwen", name: "千问云", base_url: "https://cn-beijing.maas.qianwenaiapi.com/api/v1", model: "qwen-audio-3.1-asr-flash-filetrans",
  api_key_env: "HYPERAGENT_QIANWEN_ASR_API_KEY", language: "zh", protocol: "qianwen_filetrans" as const, is_active: true,
  api_key_configured: true, api_key_length: 12, created_at: "2026-01-01", updated_at: "2026-01-01",
};
const siliconflowProfile = {
  id: "audio-siliconflow", name: "SiliconFlow", base_url: "https://api.siliconflow.cn/v1", model: "FunAudioLLM/SenseVoiceSmall",
  api_key_env: "HYPERAGENT_SILICONFLOW_ASR_API_KEY", language: "zh", protocol: "openai_compatible" as const, is_active: false,
  api_key_configured: true, api_key_length: 12, created_at: "2026-01-01", updated_at: "2026-01-01",
};
const videoProfile = {
  id: "video-qianwen-omni", name: "千问云视频理解", base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1", model: "qwen3.8-omni-flash",
  api_key_env: "HYPERAGENT_QIANWEN_VIDEO_API_KEY", is_active: true, api_key_configured: true, api_key_length: 14,
  created_at: "2026-01-01", updated_at: "2026-01-01",
};
const ocrProfile = {
  id: "ocr-qwen-35", name: "Qwen3.5 OCR", base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1", model: "qwen3.5-ocr",
  api_key_env: "DASHSCOPE_API_KEY", is_active: true, api_key_configured: true, api_key_length: 14,
  created_at: "2026-01-01", updated_at: "2026-01-01",
};

describe("Web attachment API key controls", () => {
  afterEach(() => vi.restoreAllMocks());

  it("does not show the removed SiliconFlow speech preset", async () => {
    vi.spyOn(api, "audioTranscriptionProfiles").mockResolvedValue([audioProfile, siliconflowProfile]);
    const { container } = render(<AudioTranscriptionSettings />);
    await screen.findByRole("button", { name: /千问云/ });

    expect(container.querySelector(".profile-list")?.textContent).not.toContain("SiliconFlow");
  });

  it("saves the selected video-understanding request protocol", async () => {
    vi.spyOn(api, "videoUnderstandingProfiles").mockResolvedValue([videoProfile]);
    const saveProfile = vi.spyOn(api, "saveVideoUnderstandingProfile").mockResolvedValue({
      ...videoProfile, request_protocol: "responses",
    });
    render(<VideoUnderstandingSettings />);
    const protocol = await screen.findByLabelText("Request protocol");

    fireEvent.change(protocol, { target: { value: "responses" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({ request_protocol: "responses" })));
  });

  it.each([
    {
      name: "audio transcription",
      render: () => {
        vi.spyOn(api, "audioTranscriptionProfiles").mockResolvedValue([audioProfile]);
        return render(<AudioTranscriptionSettings />);
      },
      unavailableApi: "audioTranscriptionProfileApiKey" as const,
    },
    {
      name: "video understanding",
      render: () => {
        vi.spyOn(api, "videoUnderstandingProfiles").mockResolvedValue([videoProfile]);
        return render(<VideoUnderstandingSettings />);
      },
      unavailableApi: "videoUnderstandingProfileApiKey" as const,
    },
    {
      name: "PDF OCR",
      render: () => {
        vi.spyOn(api, "ocrProfiles").mockResolvedValue([ocrProfile]);
        return render(<OcrSettings />);
      },
      unavailableApi: "ocrProfileApiKey" as const,
    },
  ])("shows safe key actions for $name", async ({ render: renderPage, unavailableApi }) => {
    const clipboardWrite = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: clipboardWrite } });
    const secretRead = vi.spyOn(api, unavailableApi).mockResolvedValue({ api_key: "saved-secret" });
    const { container } = renderPage();
    await screen.findByRole("button", { name: "Show API key" });
    expect(screen.queryByText("+")).not.toBeInTheDocument();
    expect(container.querySelectorAll(".profile-form input[readonly]").length).toBeGreaterThan(0);
    const input = container.querySelector<HTMLInputElement>(".api-key-control input")!;
    const copy = screen.getByRole("button", { name: "Copy API key" });
    const show = screen.getByRole("button", { name: "Show API key" });
    expect(input).toHaveAttribute("type", "password");
    expect(input.value).toMatch(/^\*+$/);
    expect(copy).toBeEnabled();
    expect(show).toBeEnabled();
    fireEvent.click(copy);
    await waitFor(() => expect(clipboardWrite).toHaveBeenCalledWith("saved-secret"));
    fireEvent.click(show);
    await waitFor(() => expect(input).toHaveValue("saved-secret"));
    expect(input).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Hide API key" }));
    expect(input).toHaveAttribute("type", "password");
    secretRead.mockClear();

    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: "replacement-secret" } });
    expect(copy).toBeEnabled();
    expect(show).toBeEnabled();
    fireEvent.click(show);
    expect(input).toHaveAttribute("type", "text");
    expect(input).toHaveValue("replacement-secret");
    fireEvent.click(copy);
    await waitFor(() => expect(clipboardWrite).toHaveBeenCalledWith("replacement-secret"));
    expect(secretRead).not.toHaveBeenCalled();
  });

  it("shows and saves an existing supported audio profile with a legacy ID", async () => {
    vi.spyOn(api, "realtimeSpeechProfile").mockResolvedValue({
      provider: "qianwen_cloud", endpoint: "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime",
      model: "qwen3-asr-flash-realtime", region: "cn-beijing", is_active: false, api_key_configured: false, api_key_length: 0,
    });
    const legacyAudioProfile = {
      ...audioProfile,
      id: "52ec5133-f576-4a86-9ceb-03ce47b690cb",
      name: "qwen-audio",
      base_url: "https://maas.qianwenaiapi.com",
      model: "qwen-audio-3.1-asr-flash-filetrans",
      api_key_env: "HYPERAGENT_QIANWEN_ASR_API_KEY",
      protocol: "qianwen_filetrans" as const,
    };
    vi.spyOn(api, "audioTranscriptionProfiles").mockResolvedValue([
      legacyAudioProfile,
      { ...legacyAudioProfile, id: "legacy-custom", name: "Unsupported model", model: "custom-model" },
    ]);
    const saveProfile = vi.spyOn(api, "saveAudioTranscriptionProfile").mockResolvedValue(legacyAudioProfile);

    const { container } = render(<AudioTranscriptionSettings />);
    await screen.findByRole("button", { name: "Show API key" });
    expect(screen.queryByText("Unsupported model")).not.toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("zh"), { target: { value: "en" } });
    fireEvent.click(within(container.querySelector(".profile-layout")!).getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      id: legacyAudioProfile.id,
      model: legacyAudioProfile.model,
      protocol: legacyAudioProfile.protocol,
      language: "en",
    })));
  });

  it("opens real-time speech settings from the audio profile list", async () => {
    vi.spyOn(api, "audioTranscriptionProfiles").mockResolvedValue([audioProfile]);
    vi.spyOn(api, "realtimeSpeechProfile").mockResolvedValue({
      provider: "qianwen_cloud", endpoint: "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime",
      model: "qwen3-asr-flash-realtime", region: "cn-beijing", is_active: true,
      api_key_configured: true, api_key_length: 19, audio_chunk_size_samples: 4096,
    });
    const readRealtimeKey = vi.spyOn(api, "realtimeSpeechApiKey").mockResolvedValue({ api_key: "qwen-realtime-secret" });
    const saveRealtime = vi.spyOn(api, "saveRealtimeSpeechProfile").mockResolvedValue({
      provider: "qianwen_cloud", endpoint: "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime",
      model: "qwen3-asr-flash-realtime", region: "cn-beijing", is_active: true,
      vad_silence_duration_ms: 1200, api_key_configured: true, api_key_length: 19,
      audio_chunk_size_samples: 2048,
    });
    const clipboardWrite = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: clipboardWrite } });

    render(<AudioTranscriptionSettings />);
    await screen.findByRole("button", { name: /QwenCloud real-time speech/ });
    expect(document.querySelector('.realtime-speech-form input[type="checkbox"]')).toBeNull();
    const listItems = document.querySelectorAll(".profile-list .profile-item");
    expect(listItems[listItems.length - 1]).toHaveTextContent("QwenCloud real-time speech");
    fireEvent.click(screen.getByRole("button", { name: /QwenCloud real-time speech/ }));
    expect(await screen.findByRole("heading", { name: "QwenCloud real-time speech" })).toBeInTheDocument();
    expect(document.querySelectorAll(".profile-item.selected")).toHaveLength(1);
    expect(document.querySelector(".profile-item.selected")).toHaveTextContent("QwenCloud real-time speech");
    expect(document.querySelector(".profile-list-divider")).toHaveAttribute("role", "separator");
    expect(screen.getByRole("textbox", { name: "Endpoint URL" })).toHaveAttribute("readonly");
    expect(screen.getByRole("textbox", { name: "Configuration name" })).toHaveAttribute("readonly");
    expect(screen.getByRole("textbox", { name: "API key environment variable" })).toHaveValue("HYPERAGENT_REALTIME_ASR_API_KEY");
    expect(screen.getByRole("combobox", { name: "Transcription protocol" })).toHaveValue("qianwen_realtime");
    expect(screen.getByRole("textbox", { name: "Language (optional)" })).toHaveValue("zh");
    const vadSilenceDuration = document.querySelector<HTMLInputElement>(".realtime-speech-form input[type=number]")!;
    expect(vadSilenceDuration).toHaveValue(800);
    fireEvent.change(vadSilenceDuration, { target: { value: "1200" } });
    const audioChunkSize = screen.getByRole("combobox", { name: "Real-time audio chunk size (samples)" });
    expect(audioChunkSize).toHaveValue("4096");
    fireEvent.change(audioChunkSize, { target: { value: "2048" } });
    expect(screen.queryByRole("button", { name: "QwenCloud API Key" })).not.toBeInTheDocument();
    const realtimeKey = document.querySelector<HTMLInputElement>(".realtime-speech-form .api-key-control input")!;
    expect(realtimeKey.closest("label")).toHaveClass("realtime-api-key-field");
    expect(realtimeKey).toHaveValue("*******************");
    const realtimeCopy = screen.getByRole("button", { name: "Copy API key" });
    const realtimeShow = screen.getByRole("button", { name: "Show API key" });
    expect(realtimeCopy).toBeEnabled();
    fireEvent.click(realtimeCopy);
    await waitFor(() => expect(clipboardWrite).toHaveBeenCalledWith("qwen-realtime-secret"));
    fireEvent.click(realtimeShow);
    await waitFor(() => expect(realtimeKey).toHaveValue("qwen-realtime-secret"));
    expect(readRealtimeKey).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.getByRole("button", { name: "Save configuration" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveRealtime).toHaveBeenCalledWith({
      provider: "qianwen_cloud",
      model: "qwen3-asr-flash-realtime", region: "cn-beijing",
      vad_silence_duration_ms: 1200,
      audio_chunk_size_samples: 2048,
    }));
    expect(await screen.findByRole("status")).toHaveTextContent("Saved");

    fireEvent.focus(realtimeKey);
    fireEvent.change(realtimeKey, { target: { value: "replacement-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveRealtime).toHaveBeenLastCalledWith({
      provider: "qianwen_cloud", api_key: "replacement-secret",
      model: "qwen3-asr-flash-realtime", region: "cn-beijing",
      vad_silence_duration_ms: 1200,
      audio_chunk_size_samples: 2048,
    }));
  });
});
