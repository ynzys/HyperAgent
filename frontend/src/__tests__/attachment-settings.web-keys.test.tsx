import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AudioTranscriptionSettings } from "../AudioTranscriptionSettings";
import { VideoUnderstandingSettings } from "../VideoUnderstandingSettings";
import { api } from "../api";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(), IS_WEB_MODE: true,
}));

const audioProfile = {
  id: "audio-1", name: "ASR", base_url: "https://example.test/v1", model: "whisper-1",
  api_key_env: "ASR_KEY", language: "", protocol: "auto" as const, is_active: true,
  api_key_configured: true, api_key_length: 12, created_at: "2026-01-01", updated_at: "2026-01-01",
};
const videoProfile = {
  id: "video-1", name: "Video", base_url: "https://example.test/v1", model: "vision-1",
  api_key_env: "VIDEO_KEY", is_active: true, api_key_configured: true, api_key_length: 14,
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
  ])("shows safe key actions for $name", async ({ render: renderPage, unavailableApi }) => {
    const clipboardWrite = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: clipboardWrite } });
    const secretRead = vi.spyOn(api, unavailableApi).mockResolvedValue({ api_key: "saved-secret" });
    const { container } = renderPage();
    await screen.findByRole("button", { name: "Show API key" });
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
});
