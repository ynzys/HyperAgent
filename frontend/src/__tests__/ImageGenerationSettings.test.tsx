import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ImageGenerationSettings } from "../ImageGenerationSettings";
import { api, type ImageGenerationSettings as ImageGenerationSettingsData } from "../api";
import { writeClipboardText } from "../clipboard";

vi.mock("../clipboard", () => ({ writeClipboardText: vi.fn().mockResolvedValue(undefined) }));

const settings: ImageGenerationSettingsData = {
  id: "image-google",
  provider: "google",
  name: "Google Gemini Image",
  base_url: "https://generativelanguage.googleapis.com",
  model: "gemini-3-pro-image-preview",
  api_key_env: "HYPERAGENT_GOOGLE_IMAGE_API_KEY",
  transport_mode: "system",
  proxy_url: "",
  is_active: false,
  api_key_configured: true,
  api_key_length: 12,
  created_at: "2026-12-04T00:00:00Z",
  updated_at: "2026-12-04T00:00:00Z",
};

describe("ImageGenerationSettings", () => {
  afterEach(() => vi.restoreAllMocks());

  it("loads the editable Google profile and exposes system, direct, and explicit proxy modes", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue(settings);
    vi.spyOn(api, "saveImageGenerationSettings").mockResolvedValue(settings);

    render(<ImageGenerationSettings />);

    expect(await screen.findByDisplayValue("gemini-3-pro-image-preview")).toBeInTheDocument();
    expect(screen.getByRole("combobox")).toHaveValue("system");
    expect(screen.getByRole("option", { name: "Use system proxy settings" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Connect directly" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Use a specific proxy" })).toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "proxy" } });
    expect(screen.getByLabelText("Proxy URL")).toBeInTheDocument();
  });

  it("saves the profile without sending a masked or stored API key", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue(settings);
    const save = vi.spyOn(api, "saveImageGenerationSettings").mockResolvedValue({
      ...settings,
      is_active: true,
    });

    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-3-pro-image-preview");
    fireEvent.click(screen.getByRole("switch", { name: "Enable image-generation tool" }));
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
      id: "image-google",
      provider: "google",
      model: "gemini-3-pro-image-preview",
      is_active: true,
    })));
    expect(save.mock.calls[0][0].api_key).toBeUndefined();
  });

  it("copies and reveals a previously saved API key only when requested", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue(settings);
    const readKey = vi.spyOn(api, "imageGenerationApiKey").mockResolvedValue({ api_key: "google-secret" });

    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-3-pro-image-preview");
    expect(screen.getByLabelText("Copy API key")).toBeInTheDocument();
    expect(screen.getByLabelText("Show API key")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("google-secret")).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Copy API key"));
    await waitFor(() => expect(writeClipboardText).toHaveBeenCalledWith("google-secret"));

    fireEvent.click(screen.getByLabelText("Show API key"));
    expect(await screen.findByDisplayValue("google-secret")).toHaveAttribute("type", "text");
    expect(readKey).toHaveBeenCalledTimes(2);
  });
});
