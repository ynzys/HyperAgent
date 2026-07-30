import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Settings } from "../Settings";
import { api, type ModelCatalog, type ModelCapability, type Profile } from "../api";

const profile: Profile = {
  id: "profile-1",
  name: "Local model",
  provider: "openai_compatible",
  model: "model-1",
  base_url: "http://127.0.0.1:1234/v1",
  api_key_env: "LOCAL_MODEL_KEY",
  temperature: 0.2,
  is_default: true,
  api_key_configured: true,
};

const capability: ModelCapability = {
  model_id: "model-1",
  context_window: 32000,
  source: "manual",
};

const catalog: ModelCatalog = {
  base_url: profile.base_url,
  models: [profile.model, "model-2"],
  capabilities: [capability],
};

describe("Settings model capabilities", () => {
  afterEach(() => vi.restoreAllMocks());

  function renderSettings() {
    return render(<Settings profiles={[profile]} theme="dark" resolvedTheme="dark" onClose={vi.fn()} onThemeChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);
  }

  it("saves limits through the selected model capability endpoint instead of the connection profile", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue({ ...capability, context_window: 65536 });
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    renderSettings();

    fireEvent.change(await screen.findByLabelText(/Context window \(tokens\)/), { target: { value: "65536" } });
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", {
      model_id: "model-1",
      context_window: 65536,
    }));
    expect(saveProfile).not.toHaveBeenCalled();
  });

  it("keeps model capability fields out of a normal connection save", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalled());
    const request = saveProfile.mock.calls[0][0];
    expect(request).not.toHaveProperty("context_window");
    expect(request).not.toHaveProperty("output_token_reserve");
  });

  it("keeps automatic compaction as a global setting", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "contextSettings").mockResolvedValue({ auto_compact_threshold: 0.85 });
    const saveContextSettings = vi.spyOn(api, "saveContextSettings").mockResolvedValue({ auto_compact_threshold: 0.8 });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Context" }));
    const threshold = await screen.findByRole("spinbutton", { name: /Auto compact threshold/ });
    expect(threshold).toHaveValue(85);
    fireEvent.change(threshold, { target: { value: "80" } });
    fireEvent.click(screen.getByRole("button", { name: "Save context settings" }));

    await waitFor(() => expect(saveContextSettings).toHaveBeenCalledWith({ auto_compact_threshold: 0.8 }));
  });

  it("saves the global default address for new Web tabs", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com" });
    const saveApplicationSettings = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({ default_web_url: "https://example.com" });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web browser" }));
    const address = await screen.findByLabelText("Default web address");
    expect(address).toHaveValue("https://www.baidu.com");
    fireEvent.change(address, { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Save web settings" }));

    await waitFor(() => expect(saveApplicationSettings).toHaveBeenCalledWith({ default_web_url: "https://example.com" }));
  });
});
