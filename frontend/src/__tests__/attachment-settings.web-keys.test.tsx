import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AudioTranscriptionSettings } from "../AudioTranscriptionSettings";
import { OcrSettings } from "../OcrSettings";
import { VideoUnderstandingSettings } from "../VideoUnderstandingSettings";
import { api } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(), IS_WEB_MODE: true,
}));

const audioProfile = {
  id: "audio-siliconflow", name: "SiliconFlow", base_url: "https://api.siliconflow.cn/v1", model: "FunAudioLLM/SenseVoiceSmall",
  api_key_env: "HYDROAGENT_SILICONFLOW_ASR_API_KEY", language: "zh", protocol: "openai_compatible" as const, is_active: true,
  api_key_configured: true, api_key_length: 12, created_at: "2026-01-01", updated_at: "2026-01-01",
};
const videoProfile = {
  id: "video-qianwen-omni", name: "千问云视频理解", base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1", model: "qwen3.8-omni-flash",
  api_key_env: "HYDROAGENT_QIANWEN_VIDEO_API_KEY", is_active: true, api_key_configured: true, api_key_length: 14,
  created_at: "2026-01-01", updated_at: "2026-01-01",
};
const ocrProfile = {
  id: "ocr-qwen-35", name: "Qwen3.5 OCR", base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1", model: "qwen3.5-ocr",
  api_key_env: "DASHSCOPE_API_KEY", is_active: true, api_key_configured: true, api_key_length: 14,
  created_at: "2026-01-01", updated_at: "2026-01-01",
};

describe("Web attachment API key controls", () => {
  afterEach(() => vi.restoreAllMocks());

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
    const legacyAudioProfile = {
      ...audioProfile,
      id: "52ec5133-f576-4a86-9ceb-03ce47b690cb",
      name: "qwen-audio",
      base_url: "https://maas.qianwenaiapi.com",
      model: "qwen-audio-3.1-asr-flash-filetrans",
      api_key_env: "HYDROAGENT_QIANWEN_ASR_API_KEY",
      protocol: "qianwen_filetrans" as const,
    };
    vi.spyOn(api, "audioTranscriptionProfiles").mockResolvedValue([
      legacyAudioProfile,
      { ...legacyAudioProfile, id: "legacy-custom", name: "Unsupported model", model: "custom-model" },
    ]);
    const saveProfile = vi.spyOn(api, "saveAudioTranscriptionProfile").mockResolvedValue(legacyAudioProfile);

    render(<AudioTranscriptionSettings />);
    await screen.findByRole("button", { name: "Show API key" });
    expect(screen.queryByText("Unsupported model")).not.toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("zh"), { target: { value: "en" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      id: legacyAudioProfile.id,
      model: legacyAudioProfile.model,
      protocol: legacyAudioProfile.protocol,
      language: "en",
    })));
  });
});
