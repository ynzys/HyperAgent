import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
  model: "gemini-nano-banana-2.1",
  model_ids: ["gemini-nano-banana-2.1"],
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
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([settings]);
    vi.spyOn(api, "saveImageGenerationSettings").mockResolvedValue(settings);

    render(<ImageGenerationSettings />);

    expect(await screen.findByDisplayValue("gemini-nano-banana-2.1")).toBeInTheDocument();
    expect(screen.getAllByRole("combobox")[1]).toHaveValue("system");
    expect(screen.getByRole("option", { name: "Use system proxy settings" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Connect directly" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Use a specific proxy" })).toBeInTheDocument();

    fireEvent.change(screen.getAllByRole("combobox")[1], { target: { value: "proxy" } });
    expect(screen.getByLabelText("Proxy URL")).toBeInTheDocument();
  });

  it("saves the profile without sending a masked or stored API key", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([settings]);
    const save = vi.spyOn(api, "saveImageGenerationSettings").mockResolvedValue({
      ...settings,
      is_active: true,
    });

    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-nano-banana-2.1");
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
      id: "image-google",
      provider: "google",
      model: "gemini-nano-banana-2.1",
      model_ids: settings.model_ids,
      is_active: false,
    })));
    expect(save.mock.calls[0][0].api_key).toBeUndefined();
  });

  it("describes the selected provider as the default rather than active", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([{ ...settings, is_active: true }]);

    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-nano-banana-2.1");

    expect(await screen.findByText(/Default/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Set as default" })).not.toBeInTheDocument();
  });

  it("copies and reveals a previously saved API key only when requested", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([settings]);
    const readKey = vi.spyOn(api, "imageGenerationApiKey").mockResolvedValue({ api_key: "google-secret" });

    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-nano-banana-2.1");
    expect(screen.getByLabelText("Copy API key")).toBeInTheDocument();
    expect(screen.getByLabelText("Show API key")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("google-secret")).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Copy API key"));
    await waitFor(() => expect(writeClipboardText).toHaveBeenCalledWith("google-secret"));

    fireEvent.click(screen.getByLabelText("Show API key"));
    expect(await screen.findByDisplayValue("google-secret")).toHaveAttribute("type", "text");
    expect(readKey).toHaveBeenCalledTimes(2);
  });

  it("lists the built-in providers and switches between their fixed profiles", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([
      settings,
      { ...settings, id: "image-qianwen-cloud", provider: "qianwen_cloud", name: "千问云图像生成", model: "qwen-image-3.0-pro", base_url: "https://cn-beijing.maas.qianwenaiapi.com", model_ids: ["qwen-image-3.0", "qwen-image-3.0-pro"], transport_mode: "direct", api_key_env: "HYPERAGENT_IMAGE_PROFILE_IMAGE_QIANWEN_CLOUD_API_KEY", api_key_configured: false, api_key_length: 0 },
      { ...settings, id: "image-bytedance", provider: "bytedance", name: "字节 Seedream", model: "doubao-seedream-5-5-261028", model_ids: ["doubao-seedream-5-5-261028", "doubao-seedream-5-0-pro-260628", "doubao-seedream-5-0-260128", "doubao-seedream-5-0-flash-260915"], transport_mode: "direct", api_key_env: "HYPERAGENT_IMAGE_PROFILE_IMAGE_BYTEDANCE_API_KEY", api_key_configured: false, api_key_length: 0 },
      { ...settings, id: "image-mlx", provider: "mlx", name: "MLX-Serve 图像生成", base_url: "https://llm.strata.remindlog.com/v1", model: "FLUX2-klein-9B-mlx-4bit", model_ids: ["FLUX2-klein-9B-mlx-4bit", "FLUX2-dev-mlx-8bit", "Krea-2-Turbo-MLX-Serve-mixed-4-8", "flux2-klein-base-9b-mlx-4bit", "Qwen-Image-2.1-MLX-Serve-8bit"], transport_mode: "direct", api_key_env: "HYPERAGENT_IMAGE_PROFILE_IMAGE_MLX_API_KEY", api_key_configured: false, api_key_length: 0 },
    ]);
    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-nano-banana-2.1");
    expect(screen.getByRole("button", { name: /Google Gemini Image/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /千问云图像生成/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /字节 Seedream/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /MLX-Serve 图像生成/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add model configuration" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /千问云图像生成/ }));
    expect(screen.getByRole("combobox", { name: "Model ID" })).toHaveValue("qwen-image-3.0-pro");
    expect(screen.getByRole("option", { name: "qwen-image-3.0" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "qwen-image-2.0" })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "qwen-image-2.0-pro" })).not.toBeInTheDocument();
    expect(screen.getAllByRole("combobox")[1]).toHaveValue("direct");
    fireEvent.click(screen.getByRole("button", { name: /字节 Seedream/ }));
    expect(screen.getByDisplayValue("doubao-seedream-5-5-261028")).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "doubao-seedream-5-0-260128" })).toBeInTheDocument();
    expect(screen.getByDisplayValue("ByteDance Volcengine")).toBeInTheDocument();
    expect(screen.getAllByRole("combobox")[1]).toHaveValue("direct");
    fireEvent.click(screen.getByRole("button", { name: /MLX-Serve 图像生成/ }));
    expect(screen.getByDisplayValue("https://llm.strata.remindlog.com/v1")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Model ID" })).toHaveValue("FLUX2-klein-9B-mlx-4bit");
    expect(screen.getByRole("option", { name: "FLUX2-dev-mlx-8bit" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "FLUX2-klein-9B-mlx-4bit" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Krea-2-Turbo-MLX-Serve-mixed-4-8" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "flux2-klein-base-9b-mlx-4bit" })).toBeInTheDocument();
    expect(screen.getByPlaceholderText("API key optional")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply for API key" })).not.toBeInTheDocument();
  });

  it("opens each provider console and tells ByteDance users to enable the model service", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([
      settings,
      { ...settings, id: "image-qianwen-cloud", provider: "qianwen_cloud", name: "千问云图像生成", model: "qwen-image-3.0-pro", base_url: "https://cn-beijing.maas.qianwenaiapi.com", model_ids: ["qwen-image-3.0-pro"], transport_mode: "direct", api_key_env: "HYPERAGENT_IMAGE_PROFILE_IMAGE_QIANWEN_CLOUD_API_KEY", api_key_configured: false, api_key_length: 0 },
      { ...settings, id: "image-bytedance", provider: "bytedance", name: "字节 Seedream", model: "doubao-seedream-5-5-261028", base_url: "https://ark.cn-beijing.volces.com/api/v3", model_ids: ["doubao-seedream-5-5-261028", "doubao-seedream-5-0-pro-260628", "doubao-seedream-5-0-260128", "doubao-seedream-5-0-flash-260915"], transport_mode: "direct", api_key_env: "HYPERAGENT_IMAGE_PROFILE_IMAGE_BYTEDANCE_API_KEY", api_key_configured: false, api_key_length: 0 },
    ]);
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });

    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-nano-banana-2.1");

    fireEvent.click(screen.getByRole("button", { name: "Apply for API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenLastCalledWith("https://aistudio.google.com/apikey"));

    fireEvent.click(screen.getByRole("button", { name: /千问云图像生成/ }));
    fireEvent.click(screen.getByRole("button", { name: "Apply for API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenLastCalledWith("https://platform.qianwenai.com/home/api-keys"));

    fireEvent.click(screen.getByRole("button", { name: /字节 Seedream/ }));
    expect(screen.getByRole("option", { name: "doubao-seedream-5-0-pro-260628" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "doubao-seedream-5-0-flash-260915" })).toBeInTheDocument();
    const byteDanceActivation = screen.getByRole("button", { name: "Get an API key and enable model service" });
    expect(byteDanceActivation).toBeInTheDocument();
    fireEvent.click(byteDanceActivation);
    await waitFor(() => expect(openExternalUrl).toHaveBeenLastCalledWith("https://console.volcengine.com/ark/region:cn-beijing/openManagement"));
  });

  it("lets users add and remove provider model IDs and choose one from the list", async () => {
    vi.spyOn(api, "imageGenerationSettings").mockResolvedValue([settings]);
    render(<ImageGenerationSettings />);
    await screen.findByDisplayValue("gemini-nano-banana-2.1");

    const modelSelect = screen.getByRole("combobox", { name: "Model ID" });
    expect(modelSelect).toHaveValue("gemini-nano-banana-2.1");
    expect(within(modelSelect).getAllByRole("option")).toHaveLength(2);

    fireEvent.change(screen.getByLabelText("Add model manually"), { target: { value: "my-image-model" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByRole("option", { name: "my-image-model" })).toBeInTheDocument();
    fireEvent.change(modelSelect, { target: { value: "gemini-nano-banana-2.1" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove this model" }));
    expect(screen.queryByRole("option", { name: "gemini-nano-banana-2.1" })).not.toBeInTheDocument();
    expect(screen.getByRole("option", { name: "my-image-model" })).toBeInTheDocument();
    expect(modelSelect).toHaveValue("my-image-model");

    const modelIds = ["my-image-model"];
    const save = vi.spyOn(api, "saveImageGenerationSettings").mockResolvedValue({ ...settings, model: "my-image-model", model_ids: modelIds });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
      model: "my-image-model",
      model_ids: modelIds,
    })));
  });
});
