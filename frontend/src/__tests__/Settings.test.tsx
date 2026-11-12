import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Settings } from "../Settings";
import { SkillSettings } from "../SkillSettings";
import { ADMIN_ACTION_FEEDBACK_EVENT, api, ApiError, type ModelCatalog, type ModelCapability, type PermissionPolicy, type Profile, type Project, type SkillCatalog } from "../api";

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
  vision_input: false,
  source: "manual",
  vision_state: "unsupported",
};

const catalog: ModelCatalog = {
  base_url: profile.base_url,
  models: [profile.model, "model-2"],
  capabilities: [capability],
};

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const controlledPolicy: PermissionPolicy = {
  execution_backend: "local_shell",
  filesystem_read: "interrupt",
  filesystem_write: "interrupt",
  execute: "interrupt",
};

describe("Settings model capabilities", () => {
  afterEach(() => vi.restoreAllMocks());

  function renderSettings(activeProject?: Project, onModelCapabilitySaved?: (profileId: string, nextCapability: ModelCapability) => void) {
    vi.spyOn(api, "publisherServiceStatus").mockResolvedValue({ state: "stopped", port: 8770 });
    return render(<Settings profiles={[profile]} project={activeProject} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onModelCapabilitySaved={onModelCapabilitySaved} onPermissionSaved={vi.fn()} />);
  }

  it("announces successful admin actions in a transient status message", async () => {
    const view = renderSettings();

    await act(async () => {
      window.dispatchEvent(new CustomEvent(ADMIN_ACTION_FEEDBACK_EVENT, { detail: "saved" }));
    });

    expect(screen.getByRole("status")).toHaveTextContent("Saved");
    view.unmount();
  });

  it("labels visual input with its own source", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue({
      ...catalog,
      capabilities: [{ ...capability, context_window: null, vision_input: true, vision_state: "supported", source: "unknown", vision_source: "provider" }],
    });
    renderSettings();

    const windowField = await screen.findByLabelText("Context window (tokens)");
    const supported = screen.getByRole("radio", { name: "Supported" });
    const visionField = supported.closest(".model-capability-vision") as HTMLElement;

    await waitFor(() => expect(supported).toBeChecked());
    // The window is unknown while vision is auto-detected, so the two badges
    // must not be conflated.
    expect(visionField.querySelector(".capability-source-badge")?.textContent).toBe("Auto-detected");
    expect(windowField.closest("label")?.querySelector(".capability-source-badge")?.textContent).toBe("Unknown");
  });

  it("reports that a probe was saved immediately", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "autoModelCapability").mockResolvedValue({ ...capability, context_window: 200_000, vision_input: true, vision_state: "supported", source: "provider" });
    renderSettings();

    await screen.findByLabelText("Context window (tokens)");
    expect(screen.queryByText("Restored and saved.")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    await waitFor(() => expect(screen.getByText("Restored and saved.")).toBeInTheDocument());

    // Any local edit means the form no longer matches what was just stored.
    fireEvent.change(screen.getByLabelText("Context window (tokens)"), { target: { value: "5" } });
    expect(screen.queryByText("Restored and saved.")).not.toBeInTheDocument();
  });

  it("re-aligns the capability form to the catalog a refresh just fetched", async () => {
    const providerCatalog: ModelCatalog = {
      ...catalog,
      capabilities: [{ ...capability, context_window: 32_000, vision_input: true, vision_state: "supported", source: "provider" }],
    };
    vi.spyOn(api, "profileModels").mockResolvedValue(providerCatalog);
    // The refresh reports exactly what the catalog already held, so nothing but
    // the refresh signal can tell the form to re-align.
    vi.spyOn(api, "previewProfileModels").mockResolvedValue(providerCatalog);
    renderSettings();

    const windowField = await screen.findByLabelText("Context window (tokens)");
    const vision = screen.getByRole("radio", { name: "Supported" });
    await waitFor(() => expect(vision).toBeChecked());

    fireEvent.change(windowField, { target: { value: "999" } });
    fireEvent.click(screen.getByRole("radio", { name: "Not supported" }));
    expect(windowField).toHaveValue(999);
    expect(vision).not.toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => expect(windowField).toHaveValue(32000));
    expect(vision).toBeChecked();
  });

  it("applies a probe result over unsaved edits", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue({
      ...catalog,
      capabilities: [{ ...capability, context_window: 200_000, vision_input: true, vision_state: "supported", source: "provider" }],
    });
    vi.spyOn(api, "autoModelCapability").mockResolvedValue({
      ...capability,
      context_window: 200_000,
      vision_input: true,
      vision_state: "supported",
      source: "provider",
    });
    renderSettings();

    const vision = await screen.findByRole("radio", { name: "Supported" });
    await waitFor(() => expect(vision).toBeChecked());

    // An unsaved local choice must not survive the probe that answers it.
    fireEvent.click(screen.getByRole("radio", { name: "Not supported" }));
    expect(vision).not.toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    await waitFor(() => expect(vision).toBeChecked());
    expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(200000);
  });

  it("sends the detected vision flag so discovery can persist it", async () => {
    const discoveredCatalog: ModelCatalog = {
      base_url: profile.base_url,
      models: ["model-1", "vision-model", "unknown-model"],
      capabilities: [
        { model_id: "model-1", context_window: 32_000, vision_input: false, source: "provider", vision_state: "unsupported" },
        { model_id: "vision-model", context_window: 32_000, vision_input: true, source: "provider", vision_state: "supported" },
        { model_id: "unknown-model", context_window: null, vision_input: null, source: "unknown", vision_state: "unknown" },
      ],
    };
    vi.spyOn(api, "profileModels").mockResolvedValue(discoveredCatalog);
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(discoveredCatalog);
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({ ...profile, model: "model-1" });
    renderSettings();

    await screen.findByRole("button", { name: "Refresh" });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalled());
    const payload = saveProfile.mock.calls.at(-1)?.[0] as { discovered_models?: Array<Record<string, unknown>> };
    const byId = Object.fromEntries((payload.discovered_models || []).map((item) => [item.model_id, item]));
    expect(Object.keys(byId).sort()).toEqual(["model-1", "unknown-model", "vision-model"]);
    expect(byId["model-1"].vision_input).toBe(false);
    expect(byId["vision-model"].vision_input).toBe(true);
    // An unknown modality must stay unknown instead of being sent as "no images".
    expect(byId["unknown-model"].vision_input).toBeNull();
  });

  it("labels the capability source and can restore the advertised window", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue({
      ...catalog,
      capabilities: [{ ...capability, context_window: 12_000, source: "manual" }],
    });
    const autoModelCapability = vi.spyOn(api, "autoModelCapability").mockResolvedValue({
      ...capability,
      context_window: 200_000,
      source: "provider",
    });
    renderSettings();

    await waitFor(() => expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(12000));
    expect(screen.getByText("Manual")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    await waitFor(() => expect(autoModelCapability).toHaveBeenCalledWith("profile-1", "model-1"));
    await waitFor(() => expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(200000));
    expect(screen.getByText("Auto-detected")).toBeInTheDocument();
  });

  it("shows why the endpoint cannot restore an advertised window", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "autoModelCapability").mockRejectedValue(
      new ApiError("This endpoint advertises no context window or vision support for model-1", "capability_not_advertised", 400),
    );
    renderSettings();

    await screen.findByLabelText("Context window (tokens)");
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("This endpoint advertises no context window or vision support for model-1, so nothing can be restored."),
    );
  });

  it("keeps an unmapped Runtime error message as-is", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "autoModelCapability").mockRejectedValue(new Error("Model discovery failed (401)"));
    renderSettings();

    await screen.findByLabelText("Context window (tokens)");
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Model discovery failed (401)"));
  });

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
      vision_state: "unsupported",
    }));
    expect(saveProfile).not.toHaveBeenCalled();
  });

  it("immediately reports a saved vision capability to the chat catalog", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const savedCapability = { ...capability, vision_input: true, vision_state: "supported" as const };
    vi.spyOn(api, "saveModelCapability").mockResolvedValue(savedCapability);
    const onModelCapabilitySaved = vi.fn();
    renderSettings(undefined, onModelCapabilitySaved);

    fireEvent.click(await screen.findByRole("radio", { name: "Supported" }));
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(onModelCapabilitySaved).toHaveBeenCalledWith("profile-1", savedCapability));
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
    expect(request).not.toHaveProperty("discovered_models");
  });

  it("persists a new profile's previewed model catalog when saving", async () => {
    const previewCatalog: ModelCatalog = {
      base_url: "https://models.example.test/v1",
      models: ["model-a", "model-b"],
      capabilities: [
        { model_id: "model-a", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" },
        { model_id: "model-b", context_window: 128_000, vision_input: false, source: "provider", vision_state: "unsupported" },
      ],
    };
    const saved = { ...profile, id: "new-profile", model: "model-a", base_url: previewCatalog.base_url };
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(previewCatalog);
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(saved);
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onPermissionSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Connection name"), { target: { value: "New connection" } });
    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: previewCatalog.base_url } });
    fireEvent.change(screen.getByPlaceholderText("Paste API key"), { target: { value: "test-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      model: "model-a",
      discovered_models: [
        { model_id: "model-a", context_window: null, vision_input: null },
        { model_id: "model-b", context_window: 128_000, vision_input: false },
      ],
    })));
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(saveProfile.mock.invocationCallOrder[0]).toBeLessThan(onSaved.mock.invocationCallOrder[0]);
  });

  it("sets the network capabilities new sessions start with", async () => {
    vi.spyOn(api, "webSettings").mockResolvedValue({
      provider: "duckduckgo",
      max_search_calls_per_run: 8,
      tavily_api_key_configured: false,
      tavily_api_key_length: 0,
    });
    const onWebCapabilityDefaultsChange = vi.fn();
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={onWebCapabilityDefaultsChange} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn()} onPermissionSaved={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));

    const searchSwitch = await screen.findByRole("switch", { name: "Enable web search by default" });
    const researchSwitch = screen.getByRole("switch", { name: "Enable deep research by default" });
    expect(searchSwitch).toHaveAttribute("aria-checked", "true");
    expect(researchSwitch).toHaveAttribute("aria-checked", "false");

    fireEvent.click(researchSwitch);
    expect(onWebCapabilityDefaultsChange).toHaveBeenCalledWith({ webSearchEnabled: true, webResearchEnabled: true });

    fireEvent.click(searchSwitch);
    expect(onWebCapabilityDefaultsChange).toHaveBeenLastCalledWith({ webSearchEnabled: false, webResearchEnabled: false });
  });

  it("discovers models from the edited saved profile and persists that result without a second refresh", async () => {
    const refreshedCatalog: ModelCatalog = {
      base_url: "https://new-api.example.test/v1",
      models: ["new-model"],
      capabilities: [{ model_id: "new-model", context_window: 128_000, vision_input: false, source: "provider", vision_state: "unsupported" }],
    };
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(refreshedCatalog);
    const refreshProfileModels = vi.spyOn(api, "refreshProfileModels");
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({ ...profile, base_url: refreshedCatalog.base_url, model: "new-model" });
    renderSettings();

    fireEvent.change(await screen.findByLabelText("API URL"), { target: { value: refreshedCatalog.base_url } });
    fireEvent.change(screen.getByPlaceholderText("Enter a replacement to change it."), { target: { value: "replacement-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => expect(previewProfileModels).toHaveBeenCalledWith(expect.objectContaining({
      id: profile.id,
      base_url: refreshedCatalog.base_url,
      api_key: "replacement-key",
    })));
    expect(refreshProfileModels).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      base_url: refreshedCatalog.base_url,
      model: "new-model",
      discovered_models: [{ model_id: "new-model", context_window: 128_000, vision_input: false }],
    })));
  });

  it("refreshes provider-native model catalogs before saving", async () => {
    const previewCatalog: ModelCatalog = {
      base_url: "https://anthropic-gateway.example.test",
      models: ["claude-sonnet-4-5", "claude-opus-4-5"],
      capabilities: [
        { model_id: "claude-sonnet-4-5", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" },
        { model_id: "claude-opus-4-5", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" },
      ],
    };
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(previewCatalog);
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({
      ...profile,
      id: "anthropic-profile",
      name: "Claude",
      provider: "anthropic",
      model: "claude-sonnet-4-5",
      base_url: "https://anthropic-gateway.example.test",
      request_protocol: "provider_native",
      transport_mode: "system",
      proxy_url: "",
    });
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onPermissionSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Provider protocol"), { target: { value: "anthropic" } });

    expect(screen.getByLabelText("API URL")).toHaveValue("https://api.anthropic.com");
    expect(screen.queryByLabelText("Request protocol")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Connection route")).toHaveValue("system");
    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://anthropic-gateway.example.test" } });
    fireEvent.change(screen.getByPlaceholderText("Paste Anthropic API key"), { target: { value: "anthropic-key" } });
    fireEvent.change(screen.getByLabelText("Connection route"), { target: { value: "proxy" } });
    fireEvent.change(screen.getByLabelText("Proxy URL"), { target: { value: "http://127.0.0.1:7890" } });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => expect(previewProfileModels).toHaveBeenCalledWith(expect.objectContaining({
      provider: "anthropic",
      base_url: "https://anthropic-gateway.example.test",
      api_key: "anthropic-key",
      request_protocol: "provider_native",
      transport_mode: "proxy",
      proxy_url: "http://127.0.0.1:7890",
    })));
    expect(await screen.findByLabelText("Model list (selected model is the default)")).toHaveValue("claude-sonnet-4-5");
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      provider: "anthropic",
      model: "claude-sonnet-4-5",
      base_url: "https://anthropic-gateway.example.test",
      request_protocol: "provider_native",
      transport_mode: "proxy",
      proxy_url: "http://127.0.0.1:7890",
      discovered_models: [
        { model_id: "claude-sonnet-4-5", context_window: null, vision_input: null },
        { model_id: "claude-opus-4-5", context_window: null, vision_input: null },
      ],
    })));
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  });

  it("detects the request protocol from its own button and keeps Refresh list-only", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(catalog);
    const detectProfileProtocol = vi.spyOn(api, "detectProfileProtocol").mockResolvedValue({
      base_url: profile.base_url,
      request_protocol: "responses",
      outcome: "single",
    });
    renderSettings();

    const protocolSelect = await screen.findByLabelText("Request protocol");
    expect(protocolSelect).toHaveValue("chat_completions");

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());
    expect(detectProfileProtocol).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Request protocol")).toHaveValue("chat_completions");
    expect(screen.queryByText(/supports Responses/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Detect" }));

    await waitFor(() => expect(screen.getByLabelText("Request protocol")).toHaveValue("responses"));
    expect(screen.getByText("This endpoint supports Responses; it was selected.")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Request protocol"), { target: { value: "chat_completions" } });

    expect(screen.getByLabelText("Request protocol")).toHaveValue("chat_completions");
    expect(screen.queryByText("This endpoint supports Responses; it was selected.")).not.toBeInTheDocument();
  });

  it.each(["profile", "profile round-trip", "URL", "manual protocol", "key", "route", "proxy", "provider", "new profile"])("ignores a stale protocol recommendation after changing %s", async (change) => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    type Probe = Awaited<ReturnType<typeof api.detectProfileProtocol>>;
    let resolve!: (result: Probe) => void;
    vi.spyOn(api, "detectProfileProtocol").mockReturnValue(new Promise((done) => { resolve = done; }));
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    const secondProfile = { ...profile, id: "profile-2", name: "Second connection", is_default: false, base_url: "https://b.example.test/v1" };
    render(<Settings profiles={[profile, secondProfile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);
    await screen.findByLabelText("Request protocol");
    if (change === "proxy") fireEvent.change(screen.getByLabelText("Connection route"), { target: { value: "proxy" } });
    fireEvent.click(screen.getByRole("button", { name: "Detect" }));
    if (change.startsWith("profile")) {
      fireEvent.click(screen.getByRole("button", { name: /Second connection/ }));
      if (change === "profile round-trip") fireEvent.click(screen.getByRole("button", { name: /Local model OpenAI/ }));
    } else if (change === "URL") {
      fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://edited.example.test/v1" } });
    } else if (change === "manual protocol") {
      fireEvent.change(screen.getByLabelText("Request protocol"), { target: { value: "responses" } });
      fireEvent.change(screen.getByLabelText("Request protocol"), { target: { value: "chat_completions" } });
    } else if (change === "key") {
      fireEvent.change(screen.getByPlaceholderText("Enter a replacement to change it."), { target: { value: "replacement" } });
    } else if (change === "route") {
      fireEvent.change(screen.getByLabelText("Connection route"), { target: { value: "direct" } });
    } else if (change === "proxy") {
      fireEvent.change(screen.getByLabelText("Proxy URL"), { target: { value: "http://127.0.0.1:7890" } });
    } else if (change === "provider") {
      fireEvent.change(screen.getByLabelText("Provider protocol"), { target: { value: "anthropic" } });
    } else {
      fireEvent.click(screen.getByRole("button", { name: "Add model configuration" }));
    }
    await act(async () => resolve({ base_url: profile.base_url, request_protocol: "responses", outcome: "single" }));
    if (change !== "provider") expect(screen.getByLabelText("Request protocol")).toHaveValue("chat_completions");
    expect(screen.queryByText("This endpoint supports Responses; it was selected.")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    if (change === "profile") {
      fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
      await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({ id: "profile-2", request_protocol: "chat_completions", base_url: secondProfile.base_url })));
    }
  });

  it.each(["error", "undetermined"])("ignores a stale %s result while a newer protocol probe is pending", async (outcome) => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    type Probe = Awaited<ReturnType<typeof api.detectProfileProtocol>>;
    let resolveOld!: (result: Probe) => void;
    let rejectOld!: (reason: Error) => void;
    let resolveNew!: (result: Probe) => void;
    const detect = vi.spyOn(api, "detectProfileProtocol")
      .mockReturnValueOnce(new Promise((resolve, reject) => { resolveOld = resolve; rejectOld = reject; }))
      .mockReturnValueOnce(new Promise((resolve) => { resolveNew = resolve; }));
    renderSettings();
    fireEvent.click(await screen.findByRole("button", { name: "Detect" }));
    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://new.example.test/v1" } });
    fireEvent.click(screen.getByRole("button", { name: "Detect" }));
    expect(detect).toHaveBeenCalledTimes(2);
    await act(async () => {
      if (outcome === "error") rejectOld(new Error("Old endpoint failed"));
      else resolveOld({ base_url: profile.base_url, request_protocol: null, outcome: "undetermined" });
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Detecting..." })).toBeDisabled();
    await act(async () => resolveNew({ base_url: "https://new.example.test/v1", request_protocol: "responses", outcome: "single" }));
    expect(screen.getByLabelText("Request protocol")).toHaveValue("responses");
    expect(screen.getByText("This endpoint supports Responses; it was selected.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Detect" })).toBeEnabled();
  });

  it("prefers Responses when the endpoint serves both request protocols", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "detectProfileProtocol").mockResolvedValue({
      base_url: profile.base_url,
      request_protocol: "responses",
      outcome: "both",
    });
    renderSettings();

    await screen.findByLabelText("Request protocol");
    fireEvent.click(screen.getByRole("button", { name: "Detect" }));

    await waitFor(() => expect(screen.getByLabelText("Request protocol")).toHaveValue("responses"));
    expect(screen.getByText("This endpoint supports both protocols; Responses was preferred.")).toBeInTheDocument();
  });

  it("keeps the selected request protocol when the probe cannot decide", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "detectProfileProtocol").mockResolvedValue({
      base_url: profile.base_url,
      request_protocol: null,
      outcome: "undetermined",
    });
    renderSettings();

    await screen.findByLabelText("Request protocol");
    fireEvent.click(screen.getByRole("button", { name: "Detect" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Could not determine the supported protocol."));
    expect(screen.getByLabelText("Request protocol")).toHaveValue("chat_completions");
  });

  it("detects the protocol without an API key", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const detectProfileProtocol = vi.spyOn(api, "detectProfileProtocol").mockResolvedValue({
      base_url: profile.base_url,
      request_protocol: "responses",
      outcome: "single",
    });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://relay.example.test/v1" } });
    fireEvent.click(screen.getByRole("button", { name: "Detect" }));

    await waitFor(() => expect(detectProfileProtocol).toHaveBeenCalledWith(expect.objectContaining({
      base_url: "https://relay.example.test/v1",
      api_key: undefined,
    })));
    await waitFor(() => expect(screen.getByLabelText("Request protocol")).toHaveValue("responses"));
    expect(screen.getByRole("button", { name: "Refresh" })).toBeDisabled();
  });

  it("shows a saved provider-native profile's actual API URL", async () => {
    const geminiProfile: Profile = {
      ...profile,
      id: "gemini-profile",
      name: "Gemini Gateway",
      provider: "google_genai",
      model: "gemini-2.5-pro",
      base_url: "https://gateway.example.test/gemini",
    };
    vi.spyOn(api, "profileModels").mockResolvedValue({ base_url: geminiProfile.base_url, models: [], capabilities: [] });

    render(<Settings profiles={[geminiProfile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    expect(await screen.findByLabelText("API URL")).toHaveValue("https://gateway.example.test/gemini");
    const modelList = await screen.findByLabelText("Model list (selected model is the default)");
    expect(modelList.tagName).toBe("SELECT");
    expect(modelList).toHaveValue("gemini-2.5-pro");
    expect(screen.getByRole("button", { name: "Remove this model" })).toBeInTheDocument();
  });

  it("uses the same saved catalog UI immediately for the initially selected provider-native profile", async () => {
    const geminiProfile: Profile = {
      ...profile,
      id: "gemini-profile",
      name: "Google-Gemini",
      provider: "google_genai",
      model: "gemini-3.5-pro",
      base_url: "https://generativelanguage.googleapis.com",
      is_default: true,
    };
    vi.spyOn(api, "profileModels").mockImplementation(() => new Promise(() => undefined));

    render(<Settings profiles={[geminiProfile]} catalogs={{ [geminiProfile.id]: { base_url: geminiProfile.base_url, models: ["gemini-3.5-pro", "gemini-2.5-pro"], capabilities: [] } }} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    const modelList = await screen.findByLabelText("Model list (selected model is the default)") as HTMLSelectElement;
    expect(modelList.tagName).toBe("SELECT");
    expect([...modelList.options].map((option) => option.value).filter(Boolean)).toEqual(["gemini-3.5-pro", "gemini-2.5-pro"]);
    expect(screen.getByRole("button", { name: "Remove this model" })).toBeInTheDocument();
    expect(screen.getByText("This configuration has 2 cached models")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Model capabilities", level: 3 })).toBeInTheDocument();
  });

  it("hydrates the saved provider-native profile after profiles arrive asynchronously", async () => {
    const geminiProfile: Profile = {
      ...profile,
      id: "gemini-profile",
      name: "Google-Gemini",
      provider: "google_genai",
      model: "gemini-3.5-pro",
      base_url: "https://generativelanguage.googleapis.com",
      is_default: true,
    };
    vi.spyOn(api, "profileModels").mockImplementation(() => new Promise(() => undefined));

    const view = render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);
    view.rerender(<Settings profiles={[geminiProfile]} catalogs={{ [geminiProfile.id]: { base_url: geminiProfile.base_url, models: ["gemini-3.5-pro", "gemini-2.5-pro"], capabilities: [] } }} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    await waitFor(() => expect(screen.getByLabelText("API URL")).toHaveValue(geminiProfile.base_url));
    const modelList = screen.getByLabelText("Model list (selected model is the default)") as HTMLSelectElement;
    expect(modelList.tagName).toBe("SELECT");
    expect([...modelList.options].map((option) => option.value).filter(Boolean)).toEqual(["gemini-3.5-pro", "gemini-2.5-pro"]);
    expect(screen.getByRole("button", { name: "Remove this model" })).toBeInTheDocument();
  });

  it("keeps a saved provider-native default model when adding another model from an empty catalog", async () => {
    const geminiProfile: Profile = {
      ...profile,
      id: "gemini-profile",
      name: "Google-Gemini",
      provider: "google_genai",
      model: "gemini-3.5-pro",
      base_url: "https://generativelanguage.googleapis.com",
    };
    vi.spyOn(api, "profileModels").mockResolvedValue({ base_url: geminiProfile.base_url, models: [], capabilities: [] });
    vi.spyOn(api, "saveModelCapability").mockResolvedValue({ model_id: "gemini-2.5-pro", context_window: null, vision_input: false, source: "manual", vision_state: "unknown" });
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<Settings profiles={[geminiProfile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onPermissionSaved={vi.fn()} />);

    const initialModelList = await screen.findByLabelText("Model list (selected model is the default)");
    expect(initialModelList.tagName).toBe("SELECT");
    expect(initialModelList).toHaveValue("gemini-3.5-pro");

    fireEvent.change(screen.getByLabelText("Add model manually"), { target: { value: "gemini-2.5-pro" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const updatedModelList = screen.getByLabelText("Model list (selected model is the default)") as HTMLSelectElement;
    expect([...updatedModelList.options].map((option) => option.value).filter(Boolean)).toEqual(["gemini-3.5-pro", "gemini-2.5-pro"]);
    expect(updatedModelList).toHaveValue("gemini-2.5-pro");
  });

  it("explains when the local Runtime cannot be reached", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "previewProfileModels").mockRejectedValue(new TypeError("Failed to fetch"));
    renderSettings();

    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the local HydroAgent Runtime");
  });

  it("does not overwrite edited connection fields when the selected profile refreshes", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const view = renderSettings();

    const apiUrl = await screen.findByLabelText("API URL");
    fireEvent.change(apiUrl, { target: { value: "https://edited.example.test/v1" } });

    view.rerender(<Settings profiles={[{ ...profile, name: "Local model refreshed" }]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    expect(screen.getByLabelText("API URL")).toHaveValue("https://edited.example.test/v1");
  });

  it("adds a manually entered model to a saved profile even when discovery is unavailable", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue({ model_id: "manual-model", context_window: null, vision_input: false, source: "manual", vision_state: "unknown" });
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<Settings profiles={[profile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onPermissionSaved={vi.fn()} />);

    fireEvent.change(await screen.findByLabelText("Add model manually"), { target: { value: "manual-model" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", { model_id: "manual-model", context_window: null, vision_state: "unknown" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const select = await screen.findByDisplayValue("manual-model");
    expect(select).toBeInTheDocument();
  });

  it("removes the selected model and auto-selects another one", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const deleteModelCapability = vi.spyOn(api, "deleteModelCapability").mockResolvedValue({ ...catalog, models: ["model-2"], capabilities: [] });
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<Settings profiles={[profile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onPermissionSaved={vi.fn()} />);

    await screen.findByRole("button", { name: "Remove this model" });
    fireEvent.click(screen.getByRole("button", { name: "Remove this model" }));

    await waitFor(() => expect(deleteModelCapability).toHaveBeenCalledWith("profile-1", "model-1"));
    await waitFor(() => expect(screen.getByLabelText("Model list (selected model is the default)")).toHaveValue("model-2"));
  });

  it("removes the last selected model without re-adding the old profile default", async () => {
    const singleModelCatalog = { ...catalog, models: ["model-1"], capabilities: [capability] };
    vi.spyOn(api, "profileModels").mockResolvedValue(singleModelCatalog);
    const deleteModelCapability = vi.spyOn(api, "deleteModelCapability").mockResolvedValue({ ...catalog, models: [], capabilities: [] });
    renderSettings();

    await screen.findByRole("button", { name: "Remove this model" });
    fireEvent.click(screen.getByRole("button", { name: "Remove this model" }));

    await waitFor(() => expect(deleteModelCapability).toHaveBeenCalledWith("profile-1", "model-1"));
    await waitFor(() => expect(screen.getByLabelText("Model list (selected model is the default)")).toHaveValue(""));
    expect(screen.queryByRole("button", { name: "Remove this model" })).not.toBeInTheDocument();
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
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 8 });
    vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    vi.spyOn(api, "saveWebSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    const saveApplicationSettings = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({ default_web_url: "https://example.com", web_search_max_calls_per_run: 8 });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    expect(await screen.findByRole("heading", { name: "Preview browser", level: 2 })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Web Access", level: 2 })).toBeInTheDocument();
    const address = await screen.findByLabelText("Default web address");
    expect(address).toHaveValue("https://www.baidu.com");
    fireEvent.change(address, { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Save preview settings" }));

    await waitFor(() => expect(saveApplicationSettings).toHaveBeenCalledWith({
      default_web_url: "https://example.com",
    }));
  });

  it("saves a bounded per-Run Web search limit and keeps invalid values local", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 8 });
    vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    vi.spyOn(api, "webPublicationSettings").mockResolvedValue({ mode: "local", base_url: "" });
    vi.spyOn(api, "webPublicationAddresses").mockResolvedValue({ addresses: [] });
    const saveWebSettings = vi.spyOn(api, "saveWebSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 3, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    const saveApplicationSettings = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 3 });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    const limit = await screen.findByRole("spinbutton", { name: "Web searches per Run" });
    expect(limit).toHaveValue(8);
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    fireEvent.click(screen.getByRole("button", { name: "Visit DuckDuckGo" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://duckduckgo.com/"));
    expect(screen.getByText("When Web Access is enabled, search queries are sent to the configured external search provider (currently DuckDuckGo). Do not search for secrets or sensitive personal data.")).toBeInTheDocument();

    fireEvent.change(limit, { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Web Access settings" }));
    expect(saveApplicationSettings).not.toHaveBeenCalled();
    await waitFor(() => expect(saveWebSettings).toHaveBeenCalledWith({ provider: "duckduckgo", max_search_calls_per_run: 3 }));

    for (const invalidValue of ["0", "51"]) {
      fireEvent.change(limit, { target: { value: invalidValue } });
    fireEvent.click(screen.getByRole("button", { name: "Save Web Access settings" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Enter a whole-number Web search limit from 1 to 50.");
    }
    expect(saveApplicationSettings).not.toHaveBeenCalled();
  });

  it("stores a Tavily key through Web Access settings without exposing the saved value", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 8 });
    vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 8 });
    const saveWebSettings = vi.spyOn(api, "saveWebSettings").mockResolvedValue({ provider: "tavily", max_search_calls_per_run: 8, tavily_api_key_configured: true, tavily_api_key_length: "test-tavily-key".length });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    fireEvent.change(await screen.findByLabelText("Search provider"), { target: { value: "tavily" } });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    fireEvent.click(screen.getByRole("button", { name: "Sign up for a Tavily API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://app.tavily.com/sign-in"));
    expect(screen.getByText("When Web Access is enabled, search queries are sent to the configured external search provider (currently Tavily). Do not search for secrets or sensitive personal data.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Tavily API key", { selector: "input" }), { target: { value: "test-tavily-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Web Access settings" }));

    await waitFor(() => expect(saveWebSettings).toHaveBeenCalledWith({
      provider: "tavily",
      max_search_calls_per_run: 8,
      tavily_api_key: "test-tavily-key",
    }));
    expect(screen.getByLabelText("Tavily API key", { selector: "input" })).not.toHaveValue("test-tavily-key");
  });

  it("stores a DeepSeek search key and links to the key page", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 8 });
    vi.spyOn(api, "webSettings").mockResolvedValue({
      provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0,
      deepseek_api_key_configured: false, deepseek_api_key_length: 0,
    });
    const saveWebSettings = vi.spyOn(api, "saveWebSettings").mockResolvedValue({
      provider: "deepseek", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0,
      deepseek_api_key_configured: true, deepseek_api_key_length: "test-deepseek-key".length,
    });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    fireEvent.change(await screen.findByLabelText("Search provider"), { target: { value: "deepseek" } });
    fireEvent.click(screen.getByRole("button", { name: "Get a DeepSeek API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://platform.deepseek.com/api_keys"));
    fireEvent.change(screen.getByLabelText("DeepSeek API key", { selector: "input" }), { target: { value: "test-deepseek-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Web Access settings" }));

    await waitFor(() => expect(saveWebSettings).toHaveBeenCalledWith({
      provider: "deepseek",
      max_search_calls_per_run: 8,
      deepseek_api_key: "test-deepseek-key",
    }));
    expect(screen.getByLabelText("DeepSeek API key", { selector: "input" })).not.toHaveValue("test-deepseek-key");
  });

  it("keeps a saved Tavily key masked while allowing controlled copy and reveal", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com", web_search_max_calls_per_run: 8 });
    vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "tavily", max_search_calls_per_run: 8, tavily_api_key_configured: true, tavily_api_key_length: "saved-tavily-key".length });
    const tavilyApiKey = vi.spyOn(api, "tavilyApiKey").mockResolvedValue({ api_key: "saved-tavily-key" });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    const key = await screen.findByLabelText("Tavily API key", { selector: "input" });
    expect(key).toHaveAttribute("type", "password");
    expect(key).not.toHaveValue("saved-tavily-key");
    expect(key).toHaveValue("*".repeat("saved-tavily-key".length));
    expect(screen.queryByText("DuckDuckGo works without an account. Tavily uses the key stored in HydroAgent's local Runtime `.env`.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clear Tavily key" })).toHaveClass("api-key-clear");

    fireEvent.click(screen.getByRole("button", { name: "Copy Tavily API key" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("saved-tavily-key"));
    expect(key).toHaveAttribute("type", "password");

    fireEvent.click(screen.getByRole("button", { name: "Show Tavily API key" }));
    await waitFor(() => expect(tavilyApiKey).toHaveBeenCalledTimes(2));
    expect(key).toHaveAttribute("type", "text");
    expect(key).toHaveValue("saved-tavily-key");

    fireEvent.click(screen.getByRole("button", { name: "Hide Tavily API key" }));
    expect(key).toHaveAttribute("type", "password");
  });

  it("keeps generic Runtime values masked until shown and can copy one without revealing it", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "environmentSettings").mockResolvedValue({ variables: [{ name: "MCP_TOKEN", configured: true, value_length: "secret-value".length }], storage: "local_runtime_env" });
    const environmentVariableValue = vi.spyOn(api, "environmentVariableValue").mockResolvedValue({ value: "secret-value" });
    const deleteEnvironmentVariable = vi.spyOn(api, "deleteEnvironmentVariable").mockResolvedValue({ variables: [], storage: "local_runtime_env" });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Environment" }));
    expect(await screen.findByText("Name")).toBeInTheDocument();
    expect(screen.getByText("Value")).toBeInTheDocument();
    expect(screen.getByLabelText("Name for MCP_TOKEN")).toHaveValue("MCP_TOKEN");
    expect(screen.queryByText("Configured; value hidden.")).not.toBeInTheDocument();
    const variableValue = await screen.findByLabelText("Value for MCP_TOKEN");
    expect(variableValue).toHaveAttribute("type", "password");
    expect(variableValue).not.toHaveValue("secret-value");
    expect(variableValue).toHaveValue("*".repeat("secret-value".length));
    expect(environmentVariableValue).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Copy value for MCP_TOKEN" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("secret-value"));
    expect(variableValue).toHaveAttribute("type", "password");
    expect(environmentVariableValue).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Show value for MCP_TOKEN" }));
    await waitFor(() => expect(environmentVariableValue).toHaveBeenCalledTimes(2));
    expect(variableValue).toHaveAttribute("type", "text");
    expect(variableValue).toHaveValue("secret-value");

    fireEvent.click(screen.getByRole("button", { name: "Hide value for MCP_TOKEN" }));
    expect(variableValue).toHaveAttribute("type", "password");
    expect(variableValue).not.toHaveValue("secret-value");

    fireEvent.click(screen.getByRole("button", { name: "Delete MCP_TOKEN" }));
    await waitFor(() => expect(deleteEnvironmentVariable).toHaveBeenCalledWith("MCP_TOKEN"));
    expect(screen.queryByLabelText("Name for MCP_TOKEN")).not.toBeInTheDocument();
  });

  it("edits only the current project's new-chat default without exposing native fields", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.baidu.com" });
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue(controlledPolicy);
    const saveProjectPermissionPreset = vi.spyOn(api, "saveProjectPermissionPreset").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "allow", filesystem_write: "allow", execute: "allow" });
    render(<Settings profiles={[profile]} project={project} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Tool permissions" }));
    expect(await screen.findByText("Commands and subagent tasks run as your Windows user and can reach outside the project. Controlled access asks for approval before every file, command, task, and MCP action; Full access does not.")).toBeInTheDocument();
    expect(screen.getByText("Used as the initial permission for new chats. Existing chats keep their own permission.")).toBeInTheDocument();
    expect(screen.queryByText("Used only when a folder is registered for the first time. It does not change existing directories.")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Execution environment")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Read files")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Modify files")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Execute")).not.toBeInTheDocument();

    const fullAccessChoice = await screen.findByRole("radio", { name: /Full access/ });
    fireEvent.click(fullAccessChoice);
    await waitFor(() => expect(saveProjectPermissionPreset).toHaveBeenCalledWith("project-1", "full_access"));
  });

  it("loads and edits an installed Skill from the Settings Skills tab", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "skills").mockResolvedValue({
      global_skills: [{
        name: "release-notes",
        description: "Prepare release notes",
        scope: "global",
        source: "git",
        status: "ready",
        content_hash: "abc123",
        resource_count: 1,
        git_url: "https://github.com/example/release-notes.git",
        git_ref: "main",
        git_subdirectory: "skills/release-notes",
      }],
      project_skills: [],
      effective_skills: [],
      catalog_hash: "catalog-1",
    });
    vi.spyOn(api, "skill").mockResolvedValue({ content: "---\nname: release-notes\ndescription: Prepare release notes\n---\n\nFirst version.\n" });
    const saveSkill = vi.spyOn(api, "saveSkill").mockResolvedValue({
      name: "release-notes",
      description: "Prepare release notes",
      scope: "global",
      source: "git",
      status: "ready",
      content_hash: "updated",
      resource_count: 1,
    });
    const chooseSkillDirectory = vi.spyOn(api, "chooseSkillDirectory").mockResolvedValue("C:/Skills/release-notes");
    const openSkillDirectory = vi.spyOn(api, "openSkillDirectory").mockResolvedValue({ ok: true });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    const installGitSkill = vi.spyOn(api, "installGitSkill").mockResolvedValue({
      name: "weixin-publisher",
      description: "Publish to Weixin",
      scope: "project",
      source: "git",
      status: "ready",
      content_hash: "weixin",
      resource_count: 1,
    });
    renderSettings(project);

    fireEvent.click(screen.getByRole("button", { name: "Skills" }));
    expect(await screen.findByText("Global Skills")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /release-notes/ }));
    const editor = await screen.findByLabelText("SKILL.md content");
    expect(screen.getByRole("button", { name: "Reinstall from Git" })).toBeInTheDocument();
    expect(screen.getByText("Ref: main")).toBeInTheDocument();
    expect(screen.getByText("Path: skills/release-notes")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open Git source: https://github.com/example/release-notes/tree/main/skills/release-notes" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://github.com/example/release-notes/tree/main/skills/release-notes"));
    fireEvent.click(screen.getByRole("button", { name: "Open Skill folder" }));
    expect(screen.getByRole("button", { name: "Delete Skill" })).toBeInTheDocument();
    await waitFor(() => expect(openSkillDirectory).toHaveBeenCalledWith("global", "release-notes", undefined));
    fireEvent.change(editor, { target: { value: "---\nname: release-notes\ndescription: Prepare release notes\n---\n\nEdited.\n" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Skill" }));

    await waitFor(() => expect(saveSkill).toHaveBeenCalledWith(
      "global",
      "release-notes",
      expect.stringContaining("Edited."),
      undefined,
    ));

    fireEvent.click(screen.getByRole("button", { name: "Add Skill" }));
    expect(await screen.findByRole("heading", { name: "Add a Skill to Global Skills" })).toBeInTheDocument();
    const directory = screen.getByLabelText("Skill directory");
    fireEvent.click(directory);
    await waitFor(() => expect(chooseSkillDirectory).toHaveBeenCalledOnce());
    expect(directory).toHaveValue("C:/Skills/release-notes");

    fireEvent.click(screen.getByRole("tab", { name: "Project: demo" }));
    expect(await screen.findByRole("heading", { name: "Add a Skill to Project: demo" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Git repository" }));
    expect(screen.getByLabelText("Repository URL")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Skill link" }));
    fireEvent.change(screen.getByLabelText("Skill link"), { target: { value: "https://gitee.com/reistlin/hydroskills/tree/main/skills/weixin-publisher" } });
    fireEvent.click(screen.getByRole("button", { name: "Install Skill" }));
    await waitFor(() => expect(installGitSkill).toHaveBeenCalledWith({
      scope: "project",
      url: "https://gitee.com/reistlin/hydroskills.git",
      ref: "main",
      subdirectory: "skills/weixin-publisher",
      project_id: "project-1",
    }));
  });

  it("confirms before replacing a Skill with the same name in the current scope", async () => {
    const installed = {
      name: "release-notes",
      description: "Prepare release notes",
      scope: "global" as const,
      source: "local" as const,
      status: "ready" as const,
      content_hash: "updated",
      resource_count: 0,
    };
    const emptyCatalog = { global_skills: [], project_skills: [], effective_skills: [], catalog_hash: "empty" };
    vi.spyOn(api, "skills")
      .mockResolvedValueOnce(emptyCatalog)
      .mockResolvedValueOnce({ global_skills: [installed], project_skills: [], effective_skills: [installed], catalog_hash: "updated" });
    vi.spyOn(api, "skill").mockResolvedValue({ content: "---\nname: release-notes\ndescription: Prepare release notes\n---\n" });
    const installLocalSkill = vi.spyOn(api, "installLocalSkill")
      .mockRejectedValueOnce(new Error("Skill 'release-notes' already exists in the global directory"))
      .mockResolvedValueOnce(installed);

    render(<SkillSettings project={project} />);
    fireEvent.change(await screen.findByLabelText("Skill directory"), { target: { value: "C:/Skills/release-notes" } });
    fireEvent.click(screen.getByRole("button", { name: "Install Skill" }));

    expect(await screen.findByRole("alertdialog", { name: "Replace the installed Skill?" })).toBeInTheDocument();
    expect(installLocalSkill).toHaveBeenNthCalledWith(1, {
      scope: "global",
      source_path: "C:/Skills/release-notes",
    });

    fireEvent.click(screen.getByRole("button", { name: "Replace and install" }));
    await waitFor(() => expect(installLocalSkill).toHaveBeenNthCalledWith(2, {
      scope: "global",
      source_path: "C:/Skills/release-notes",
      replace: true,
    }));
  });

  it("keeps the newest project Skill catalog when an earlier request finishes late", async () => {
    const secondProject = { ...project, id: "project-2", display_name: "second project" };
    let resolveFirst!: (catalog: SkillCatalog) => void;
    let resolveSecond!: (catalog: SkillCatalog) => void;
    const first = new Promise<SkillCatalog>((resolve) => { resolveFirst = resolve; });
    const second = new Promise<SkillCatalog>((resolve) => { resolveSecond = resolve; });
    const skills = vi.spyOn(api, "skills").mockImplementation((projectId) => projectId === project.id ? first : second);
    const oldCatalog: SkillCatalog = {
      global_skills: [],
      project_skills: [{ name: "old-project-skill", description: "Old project", scope: "project", source: "local", status: "ready", content_hash: "old", resource_count: 0 }],
      effective_skills: [],
      catalog_hash: "old",
    };
    const newCatalog: SkillCatalog = {
      global_skills: [],
      project_skills: [{ name: "new-project-skill", description: "New project", scope: "project", source: "local", status: "ready", content_hash: "new", resource_count: 0 }],
      effective_skills: [],
      catalog_hash: "new",
    };

    const view = render(<SkillSettings project={project} />);
    await waitFor(() => expect(skills).toHaveBeenCalledWith(project.id));
    view.rerender(<SkillSettings project={secondProject} />);
    await waitFor(() => expect(skills).toHaveBeenCalledWith(secondProject.id));

    resolveSecond(newCatalog);
    expect(await screen.findByText("0 installed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Project: second project" }));
    expect(await screen.findByRole("button", { name: /new-project-skill/ })).toBeInTheDocument();

    resolveFirst(oldCatalog);
    await waitFor(() => expect(screen.queryByRole("button", { name: /old-project-skill/ })).not.toBeInTheDocument());
  });
});
