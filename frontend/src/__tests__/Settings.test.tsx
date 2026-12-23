import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Settings, type SettingsSection } from "../Settings";
import { ModelCapabilityEditor } from "../ModelCapabilityEditor";
import { SkillSettings } from "../SkillSettings";
import { ADMIN_ACTION_FEEDBACK_EVENT, api, ApiError, type ModelCatalog, type ModelCapability, type PermissionPolicy, type Profile, type Project, type ReasoningTemplateRecord, type SkillCatalog } from "../api";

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

const builtInTemplates: ReasoningTemplateRecord[] = [
  {
    id: "builtin-gemini",
    name: "Gemini",
    provider: "google_genai",
    request_protocol: "provider_native",
    is_builtin: true,
    shared_parameters: { include_thoughts: true },
    levels: ["minimal", "low", "medium", "high", "xhigh"].map((level) => ({
      id: level,
      label: level,
      parameters: { thinking_level: level },
    })),
  },
  {
    id: "builtin-claude",
    name: "Claude",
    provider: "anthropic",
    request_protocol: "provider_native",
    is_builtin: true,
    shared_parameters: { thinking: { type: "adaptive", display: "summarized" } },
    levels: ["low", "medium", "high", "xhigh", "max"].map((effort) => ({
      id: effort,
      label: effort,
      parameters: { output_config: { effort } },
    })),
  },
];

describe("Settings model capabilities", () => {
  afterEach(() => vi.restoreAllMocks());

  it("keeps background operation separate from the isolated window switch", async () => {
    let state: Awaited<ReturnType<typeof api.components>> = { root: "components", target: "windows", browser: null, ready: false, installing: "", items: [] };
    vi.spyOn(api, "components").mockImplementation(async () => state);
    const save = vi.spyOn(api, "setBrowserPreferences").mockImplementation(async (daily, daily_browser, background) => {
      state = { ...state, daily, daily_browser, background };
      return state;
    });
    renderSettings(undefined, undefined, "basic", [profile], vi.fn().mockResolvedValue(undefined), "components");
    const environment = await screen.findByLabelText("Default browser environment");
    await waitFor(() => expect(environment).toBeEnabled());
    fireEvent.change(environment, { target: { value: "daily" } });
    const channel = await screen.findByLabelText("Browser to connect");
    expect(screen.queryByLabelText("Show browser window")).toBeNull();
    await waitFor(() => expect(channel).toBeEnabled());
    fireEvent.change(channel, { target: { value: "chrome" } });
    await waitFor(() => expect(channel).toHaveValue("chrome"));
    const toggle = screen.getByLabelText("Work in background");
    await waitFor(() => expect(toggle).toBeEnabled());
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeChecked());
    expect(save).toHaveBeenLastCalledWith(true, "chrome", true);
    fireEvent.change(environment, { target: { value: "isolated" } });
    expect(await screen.findByLabelText("Show browser window")).toBeChecked();
  });

  it("defaults to a visible browser and saves headless mode for future sessions", async () => {
    const state = { root: "components", target: "windows", browser: null, ready: false, installing: "", items: [] };
    const hidden = { ...state, default_mode: "headless" as const };
    const read = vi.spyOn(api, "components").mockResolvedValue(state);
    const save = vi.spyOn(api, "setBrowserWindow").mockImplementation(async () => {
      read.mockResolvedValue(hidden);
      return hidden;
    });
    renderSettings(undefined, undefined, "basic", [profile], vi.fn().mockResolvedValue(undefined), "components");
    const toggle = await screen.findByRole("switch", { name: "Show browser window" });
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    expect(save).toHaveBeenCalledWith(false);
    await waitFor(() => expect(toggle).not.toBeChecked());
  });

  it("shows managed browser components and only enables removal of unused dependencies", async () => {
    vi.spyOn(api, "components").mockResolvedValue({
      root: "C:/Users/test/.hyperagent/components",
      target: "windows-x64",
      browser: "C:/Program Files/Microsoft Edge/msedge.exe",
      ready: true,
      installing: "",
      items: [
        { id: "node@24.14.1", name: "node", version: "24.14.1", path: "C:/components/node", installed: true, owned: true, active: 0, consumers: ["builtin:browser"], required_by: ["playwright-core@1.62.0"], size: 80 * 1048576 },
        { id: "playwright-core@1.62.0", name: "playwright-core", version: "1.62.0", path: "C:/components/playwright-core", installed: true, owned: true, active: 0, consumers: ["builtin:browser"], required_by: [], size: 12 * 1048576 },
        { id: "chromium@1.62.0", name: "chromium", version: "1.62.0", path: "C:/components/chromium", installed: false, owned: false, active: 0, consumers: ["builtin:browser"], required_by: [], size: 0 },
      ],
    });
    renderSettings(undefined, undefined, "basic", [profile], vi.fn().mockResolvedValue(undefined), "components");

    expect(await screen.findByRole("heading", { name: "Runtime components" })).toBeInTheDocument();
    expect(screen.getByText(/Microsoft Edge/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Uninstall node/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Uninstall playwright-core/ })).toBeEnabled();
    expect(screen.getByText(/12.0 MiB/)).toBeInTheDocument();
  });

  function renderSettings(activeProject?: Project, onModelCapabilitySaved?: (profileId: string, nextCapability: ModelCapability) => void, initialTab: "basic" | "provider" | "models" = "basic", profiles: Profile[] = [profile], onSaved = vi.fn().mockResolvedValue(undefined), initialSection?: SettingsSection, unreadRunReminderCount = 0, onClearUnreadRunReminders = vi.fn()) {
    vi.spyOn(api, "publisherServiceStatus").mockResolvedValue({ state: "stopped", port: 8870 });
    vi.spyOn(api, "reasoningTemplates").mockResolvedValue({ templates: builtInTemplates });
    const view = render(<Settings profiles={profiles} project={activeProject} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} unreadRunReminderCount={unreadRunReminderCount} onClearUnreadRunReminders={onClearUnreadRunReminders} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onModelCapabilitySaved={onModelCapabilitySaved} onPermissionSaved={vi.fn()} initialSection={initialSection} />);
    if (initialTab !== "basic") fireEvent.click(screen.getByRole("tab", { name: initialTab === "models" ? "Model capabilities" : "Provider parameters" }));
    return view;
  }

  function openModelCapabilities() {
    fireEvent.click(screen.getByRole("tab", { name: "Model capabilities" }));
  }

  function openBasicConfiguration() {
    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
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
    renderSettings(undefined, undefined, "models");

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
    renderSettings(undefined, undefined, "models");

    await screen.findByLabelText("Context window (tokens)");
    expect(screen.queryByText("Restored and saved.")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));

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
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(providerCatalog);
    vi.spyOn(api, "saveProfileModelCatalog").mockResolvedValue(providerCatalog);
    renderSettings(undefined, undefined, "models");

    const windowField = await screen.findByLabelText("Context window (tokens)");
    const vision = screen.getByRole("radio", { name: "Supported" });
    await waitFor(() => expect(vision).toBeChecked());

    fireEvent.change(windowField, { target: { value: "999" } });
    fireEvent.click(screen.getByRole("radio", { name: "Not supported" }));
    expect(windowField).toHaveValue(999);
    expect(vision).not.toBeChecked();

    openBasicConfiguration();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());
    openModelCapabilities();

    await waitFor(() => expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(32000));
    expect(screen.getByRole("radio", { name: "Supported" })).toBeChecked();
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
    renderSettings(undefined, undefined, "models");

    const vision = await screen.findByRole("radio", { name: "Supported" });
    await waitFor(() => expect(vision).toBeChecked());

    // An unsaved local choice must not survive the probe that answers it.
    fireEvent.click(screen.getByRole("radio", { name: "Not supported" }));
    expect(vision).not.toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));

    await waitFor(() => expect(vision).toBeChecked());
    expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(200000);
  });

  it("persists detected vision flags when an existing profile refreshes", async () => {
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
    const saveCatalog = vi.spyOn(api, "saveProfileModelCatalog").mockResolvedValue(discoveredCatalog);
    renderSettings();

    await screen.findByRole("button", { name: "Refresh" });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());

    await waitFor(() => expect(saveCatalog).toHaveBeenCalledWith("profile-1", [
      { model_id: "model-1", context_window: 32_000, vision_input: false },
      { model_id: "vision-model", context_window: 32_000, vision_input: true },
      { model_id: "unknown-model", context_window: null, vision_input: null },
    ]));
    // An unknown modality must stay unknown instead of being sent as "no images".
    expect(saveCatalog.mock.calls[0][1].find((item) => item.model_id === "unknown-model")?.vision_input).toBeNull();
  });

  it("keeps the saved model catalog when refresh fails or returns no models", async () => {
    const saveCatalog = vi.spyOn(api, "saveProfileModelCatalog");
    vi.spyOn(api, "previewProfileModels").mockResolvedValue({ base_url: profile.base_url, models: [], capabilities: [] });
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    renderSettings();

    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The endpoint returned no models. The existing model list was kept.");
    expect(screen.getByLabelText("Model list (selected model is the default) (2)")).toHaveValue("model-1");
    expect(saveCatalog).not.toHaveBeenCalled();
  });

  it("keeps the saved model catalog when persisting a successful refresh fails", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "previewProfileModels").mockResolvedValue({
      base_url: profile.base_url,
      models: ["new-model"],
      capabilities: [{ model_id: "new-model", context_window: 64_000, vision_input: false, source: "provider", vision_state: "unsupported" }],
    });
    const saveCatalog = vi.spyOn(api, "saveProfileModelCatalog").mockRejectedValue(new Error("Catalog write failed"));
    renderSettings();

    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Catalog write failed");
    expect(saveCatalog).toHaveBeenCalledWith("profile-1", [{ model_id: "new-model", context_window: 64_000, vision_input: false }]);
    expect(screen.getByLabelText("Model list (selected model is the default) (2)")).toHaveValue("model-1");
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
    renderSettings(undefined, undefined, "models");

    await waitFor(() => expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(12000));
    expect(screen.getByText("Manual")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));

    await waitFor(() => expect(autoModelCapability).toHaveBeenCalledWith("profile-1", "model-1"));
    await waitFor(() => expect(screen.getByLabelText("Context window (tokens)")).toHaveValue(200000));
    expect(screen.getByText("Auto-detected")).toBeInTheDocument();
  });

  it("shows why the endpoint cannot restore an advertised window", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "autoModelCapability").mockRejectedValue(
      new ApiError("This endpoint advertises no context window or vision support for model-1", "capability_not_advertised", 400),
    );
    renderSettings(undefined, undefined, "models");

    await screen.findByLabelText("Context window (tokens)");
    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("This endpoint advertises no context window or vision support for model-1, so nothing can be restored."),
    );
  });

  it("keeps an unmapped Runtime error message as-is", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "autoModelCapability").mockRejectedValue(new Error("Model discovery failed (401)"));
    renderSettings(undefined, undefined, "models");

    await screen.findByLabelText("Context window (tokens)");
    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Model discovery failed (401)"));
  });

  it("saves limits through the selected model capability endpoint instead of the connection profile", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue({ ...capability, context_window: 65536 });
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    renderSettings(undefined, undefined, "models");

    fireEvent.change(await screen.findByLabelText(/Context window \(tokens\)/), { target: { value: "65536" } });
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", {
      model_id: "model-1",
      context_window: 65536,
      temperature: null,
      reasoning_level: null,
      reasoning_level_exclusions: [],
      request_protocol: "chat_completions",
    }));
    expect(saveProfile).not.toHaveBeenCalled();
  });

  it("labels the unset reasoning strength as default thinking in model capabilities", async () => {
    render(<ModelCapabilityEditor
      profileId="profile-1"
      defaultModelId="model-1"
      modelIds={["model-1"]}
      capabilities={[capability]}
      onCapabilitySaved={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
    />);

    const reasoningLevel = screen.getByRole("combobox", { name: /Reasoning level/ });
    expect(within(reasoningLevel).getByRole("option", { name: "Default" })).toBeInTheDocument();
  });

  it("immediately reports a saved vision capability to the chat catalog", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const savedCapability = { ...capability, vision_input: true, vision_state: "supported" as const };
    vi.spyOn(api, "saveModelCapability").mockResolvedValue(savedCapability);
    const onModelCapabilitySaved = vi.fn();
    renderSettings(undefined, onModelCapabilitySaved, "models");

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
    expect(request).not.toHaveProperty("temperature");
    expect(request).not.toHaveProperty("model_parameter_config");
  });

  it("saves visually configured reasoning levels and provider parameters", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue({
      ...profile,
      model_parameter_config: {
        temperature_supported: true,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
        },
      },
    });
    renderSettings(undefined, undefined, "provider");

    fireEvent.click((await screen.findAllByRole("button", { name: "Add reasoning level" }))[0]);
    fireEvent.change(screen.getAllByLabelText("ID").at(-1)!, { target: { value: "high" } });
    fireEvent.change(screen.getAllByLabelText("Display name").at(-1)!, { target: { value: "High" } });
    fireEvent.change(screen.getAllByLabelText("Provider parameter").at(-1)!, { target: { value: "reasoning_effort" } });
    fireEvent.change(screen.getAllByLabelText("Parameter value").at(-1)!, { target: { value: "high" } });
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      temperature: 0.2,
      model_parameter_config: expect.objectContaining({
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
        },
      }),
    })));
  });

  it("shows the boolean parameter value in a read-only field below its checkbox heading", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(profile);
    const profileWithGemini: Profile = {
      ...profile,
      provider: "google_genai",
      request_protocol: "provider_native",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        shared_parameters: { include_thoughts: true },
        reasoning_levels: [],
      },
    };
    renderSettings(undefined, undefined, "provider", [profileWithGemini]);

    expect(await screen.findByText("Gemini shared parameters")).toBeInTheDocument();
    const sharedParameters = screen.getByRole("region", { name: "Gemini shared parameters" });
    const valueCheckbox = within(sharedParameters).getByRole("checkbox");
    expect(valueCheckbox).toBeChecked();
    const booleanValue = within(sharedParameters).getByText("true");
    expect(booleanValue).toHaveClass("reasoning-parameter-boolean-value");
    expect(booleanValue.tagName).toBe("SPAN");
    expect(valueCheckbox.closest(".reasoning-parameter-boolean-heading")).toHaveTextContent("Parameter value");

    fireEvent.click(valueCheckbox);

    expect(valueCheckbox).not.toBeChecked();
    expect(within(sharedParameters).getByText("false")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({ shared_parameters: { include_thoughts: false } }),
    })));
  });

  it("edits Anthropic thinking as one shared JSON parameter", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(profile);
    const anthropicProfile: Profile = {
      ...profile,
      provider: "anthropic",
      request_protocol: "provider_native",
      model: "claude-sonnet-5-5",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 1,
        temperature_step: 0.1,
        anthropic_shared_parameters: {
          thinking: { type: "adaptive", display: "summarized" },
        },
        reasoning_levels: [{ id: "low", label: "Low", parameters: { output_config: { effort: "low" } } }],
      },
    };
    renderSettings(undefined, undefined, "provider", [anthropicProfile]);

    const sharedParameters = await screen.findByRole("region", { name: "Anthropic shared parameters" });
    expect(within(sharedParameters).getByLabelText("Provider parameter")).toHaveValue("thinking");
    expect(within(sharedParameters).getByLabelText("Value type")).toHaveValue("json");
    expect(within(sharedParameters).getByLabelText("Parameter value")).toHaveValue(JSON.stringify({ type: "adaptive", display: "summarized" }, null, 2));

    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));
    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        anthropic_shared_parameters: { thinking: { type: "adaptive", display: "summarized" } },
      }),
    })));
  });

  it.each([
    {
      provider: "google_genai" as const,
      model: "gemini-4-neon",
      regionName: "Gemini shared parameters",
      parameterName: "include_thoughts",
      parameterValue: true,
      configKey: "shared_parameters" as const,
    },
    {
      provider: "anthropic" as const,
      model: "claude-sonnet-5-5",
      regionName: "Anthropic shared parameters",
      parameterName: "thinking",
      parameterValue: { type: "adaptive", display: "summarized" },
      configKey: "anthropic_shared_parameters" as const,
    },
  ])("prepopulates $regionName on existing profiles with no public parameters", async ({ provider, model, regionName, parameterName, parameterValue, configKey }) => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(profile);
    const profileWithoutSharedParameters: Profile = {
      ...profile,
      provider,
      request_protocol: "provider_native",
      model,
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
      },
    };
    renderSettings(undefined, undefined, "provider", [profileWithoutSharedParameters]);

    const publicParameters = await screen.findByRole("region", { name: regionName });
    expect(within(publicParameters).getByLabelText("Provider parameter")).toHaveValue(parameterName);
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        [configKey]: { [parameterName]: parameterValue },
      }),
    })));
  });

  it.each([
    {
      provider: "google_genai" as const,
      templateName: "Gemini",
      shared: { include_thoughts: true },
      profileParametersKey: "shared_parameters" as const,
      levels: ["minimal", "low", "medium", "high", "xhigh"],
    },
    {
      provider: "anthropic" as const,
      templateName: "Claude",
      shared: { thinking: { type: "adaptive", display: "summarized" } },
      profileParametersKey: "anthropic_shared_parameters" as const,
      levels: ["low", "medium", "high", "xhigh", "max"],
    },
  ])("imports $templateName built-in levels and public parameters", async ({ provider, templateName, shared, profileParametersKey, levels }) => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(profile);
    const configuredProfile: Profile = {
      ...profile,
      provider,
      request_protocol: "provider_native",
      model: provider === "google_genai" ? "gemini-4-neon" : "claude-sonnet-5-5",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
      },
    };
    renderSettings(undefined, undefined, "provider", [configuredProfile]);

    fireEvent.click(await screen.findByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Import from template" }));
    fireEvent.click(screen.getByRole("menuitem", { name: new RegExp(templateName) }));
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        [profileParametersKey]: shared,
        reasoning_levels: levels.map((id) => expect.objectContaining({ id })),
      }),
    })));
  });

  it("blocks provider-parameter saves while a JSON value is invalid", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(profile);
    const profileWithJsonLevel: Profile = {
      ...profile,
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
        },
      },
    };
    renderSettings(undefined, undefined, "provider", [profileWithJsonLevel]);

    fireEvent.change(await screen.findByLabelText("Parameter value"), { target: { value: "{ invalid" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("Enter valid JSON before saving.");
    expect(screen.getByRole("button", { name: "Save provider parameters" })).toBeDisabled();
    expect(saveParameters).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Parameter value"), { target: { value: '{ "effort": "low" }' } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Save provider parameters" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "high", label: "High", parameters: { reasoning: { effort: "low" } } }],
        },
      }),
    })));
  });

  it("blocks provider parameters that the backend cannot persist", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters");
    const profileWithLevels: Profile = {
      ...profile,
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
        },
      },
    };
    renderSettings(undefined, undefined, "provider", [profileWithLevels]);

    fireEvent.change(await screen.findByLabelText("ID"), { target: { value: "high level" } });
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Each protocol supports up to 32 levels.");
    expect(saveParameters).not.toHaveBeenCalled();
  });

  it("immediately persists a request protocol change for an existing connection", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const savedProfile = { ...profile, request_protocol: "responses" as const };
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(savedProfile);
    const onSaved = vi.fn().mockResolvedValue(undefined);
    renderSettings(undefined, undefined, "basic", [profile], onSaved);

    fireEvent.change(await screen.findByLabelText("Request protocol"), { target: { value: "responses" } });

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith({
      id: profile.id,
      name: profile.name,
      provider: profile.provider,
      model: profile.model,
      base_url: profile.base_url,
      request_protocol: "responses",
      transport_mode: profile.transport_mode || "system",
      proxy_url: profile.proxy_url || "",
      is_default: profile.is_default,
    }));
    expect(onSaved).toHaveBeenCalledOnce();
    expect(saveProfile.mock.calls[0][0]).not.toHaveProperty("api_key");
    expect(saveProfile.mock.calls[0][0]).not.toHaveProperty("discovered_models");
  });

  it("persists the protocol selected by endpoint detection", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "detectProfileProtocol").mockResolvedValue({
      base_url: profile.base_url,
      request_protocol: "responses",
      outcome: "single",
    });
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({ ...profile, request_protocol: "responses" });
    renderSettings();

    fireEvent.click(await screen.findByRole("button", { name: "Detect" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      id: profile.id,
      request_protocol: "responses",
      base_url: profile.base_url,
    })));
    expect(screen.getByLabelText("Request protocol")).toHaveValue("responses");
    expect(screen.getByText("This endpoint supports Responses; it was selected.")).toBeInTheDocument();
  });

  it("keeps a new connection protocol in the draft until the connection is saved", async () => {
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    renderSettings(undefined, undefined, "basic", []);

    fireEvent.change(await screen.findByLabelText("Request protocol"), { target: { value: "responses" } });

    expect(screen.getByLabelText("Request protocol")).toHaveValue("responses");
    expect(saveProfile).not.toHaveBeenCalled();
  });

  it("does not persist a request protocol into an existing connection while its provider is being changed", async () => {
    const anthropicProfile: Profile = {
      ...profile,
      provider: "anthropic",
      base_url: "https://api.anthropic.com",
      request_protocol: "provider_native",
    };
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(anthropicProfile);
    renderSettings(undefined, undefined, "basic", [anthropicProfile]);

    fireEvent.change(await screen.findByLabelText("Provider protocol"), { target: { value: "openai_compatible" } });
    fireEvent.change(await screen.findByLabelText("Request protocol"), { target: { value: "responses" } });

    expect(screen.getByLabelText("Request protocol")).toHaveValue("responses");
    expect(saveProfile).not.toHaveBeenCalled();
  });

  it("shows the selected request protocol and preserves the other protocol levels", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const configuredProfile: Profile = {
      ...profile,
      request_protocol: "chat_completions",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "chat-low", label: "Chat low", parameters: { reasoning_effort: "low" } }],
          responses: [{ id: "responses-high", label: "Responses high", parameters: { reasoning: { effort: "high" } } }],
        },
      },
    };
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(configuredProfile);
    vi.spyOn(api, "saveProfile").mockImplementation(async (input) => ({
      ...configuredProfile,
      request_protocol: input.request_protocol,
    }));
    renderSettings(undefined, undefined, "provider", [configuredProfile]);

    expect((await screen.findByLabelText("ID") as HTMLInputElement).value).toBe("chat-low");
    expect(screen.queryByRole("tab", { name: "Responses" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    fireEvent.change(screen.getByLabelText("Request protocol"), { target: { value: "responses" } });
    fireEvent.click(screen.getByRole("tab", { name: "Provider parameters" }));
    expect((await screen.findByLabelText("ID") as HTMLInputElement).value).toBe("responses-high");
    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "Responses high updated" } });

    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    fireEvent.change(screen.getByLabelText("Request protocol"), { target: { value: "chat_completions" } });
    fireEvent.click(screen.getByRole("tab", { name: "Provider parameters" }));
    expect((await screen.findByLabelText("ID") as HTMLInputElement).value).toBe("chat-low");

    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    fireEvent.change(screen.getByLabelText("Request protocol"), { target: { value: "responses" } });
    fireEvent.click(screen.getByRole("tab", { name: "Provider parameters" }));
    expect(screen.getByLabelText("Display name")).toHaveValue("Responses high updated");

    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));
    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          chat_completions: [{ id: "chat-low", label: "Chat low", parameters: { reasoning_effort: "low" } }],
          responses: [{ id: "responses-high", label: "Responses high updated", parameters: { reasoning: { effort: "high" } } }],
        },
      }),
    })));
  });

  it("moves provider reasoning levels and saves the selected order", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const levels = [
      { id: "off", label: "Off", parameters: { reasoning_effort: "none" } },
      { id: "low", label: "Low", parameters: { reasoning_effort: "low" } },
      { id: "high", label: "High", parameters: { reasoning_effort: "high" } },
    ];
    const configuredProfile: Profile = {
      ...profile,
      request_protocol: "chat_completions",
      model_parameter_config: {
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: { chat_completions: levels },
      },
    };
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(configuredProfile);
    renderSettings(undefined, undefined, "provider", [configuredProfile]);

    fireEvent.click(await screen.findByRole("button", { name: "Move reasoning level 3 up" }));
    expect(screen.getAllByLabelText("ID").map((input) => (input as HTMLInputElement).value)).toEqual(["off", "high", "low"]);
    expect(screen.getByRole("button", { name: "Move reasoning level 1 up" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move reasoning level 3 down" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));
    await waitFor(() => expect(saveParameters).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        reasoning_levels_by_protocol: { chat_completions: [levels[0], levels[2], levels[1]] },
      }),
    })));
  });

  it("places temperature support before its values and explains the allowed range", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    renderSettings(undefined, undefined, "provider");

    const support = await screen.findByLabelText("Enable custom temperature");
    expect(support).not.toBeChecked();
    const defaultTemperature = screen.getByText("Provider default temperature").closest("label")!;
    const temperatureFields = defaultTemperature.parentElement!;
    expect(Boolean(support.closest("label")!.compareDocumentPosition(defaultTemperature) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(temperatureFields).toHaveClass("supplier-temperature-fields");
    expect(temperatureFields.querySelectorAll("label")).toHaveLength(4);
    expect(screen.getByText("The minimum and maximum limit the provider and model-specific temperature values.")).toBeInTheDocument();
  });

  it("keeps Anthropic temperature disabled and explains that the API default is used", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const anthropicProfile: Profile = {
      ...profile,
      provider: "anthropic",
      model: "claude-sonnet-5-5",
      model_parameter_config: {
        temperature_supported: true,
        temperature_min: 0,
        temperature_max: 1,
        temperature_step: 0.1,
        reasoning_levels: [],
      },
    };
    renderSettings(undefined, undefined, "provider", [anthropicProfile]);

    const temperatureToggle = await screen.findByLabelText("Enable custom temperature");
    expect(temperatureToggle).not.toBeChecked();
    expect(temperatureToggle).toBeDisabled();
    expect(screen.getByText("Anthropic endpoints use the API's default temperature. Custom temperature is unavailable.")).toBeInTheDocument();
    expect(screen.queryByText("Provider default temperature")).not.toBeInTheDocument();
  });

  it("collapses reasoning level details and expands when adding a level", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    renderSettings(undefined, undefined, "provider");

    const toggle = await screen.findByRole("button", { name: "Reasoning levels" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Click “…” to import a template, or select “Add reasoning level” to add one manually.")).toBeInTheDocument();

    fireEvent.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Click “…” to import a template, or select “Add reasoning level” to add one manually.")).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Add reasoning level" })[0]);

    expect(screen.getByRole("button", { name: /Reasoning levels \(1\)/ })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("ID")).toBeInTheDocument();
    expect(screen.getByLabelText("Provider parameter")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove this parameter" })).not.toBeInTheDocument();
  });

  it("keeps one parameter row per level and only shows parameter deletion when there are extras", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    renderSettings(undefined, undefined, "provider");

    fireEvent.click((await screen.findAllByRole("button", { name: "Add reasoning level" }))[0]);
    expect(screen.getAllByLabelText("Provider parameter")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Remove this parameter" })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Provider parameter"), { target: { value: "effort" } });
    fireEvent.click(screen.getByRole("button", { name: "Add parameter" }));
    expect(screen.getAllByLabelText("Provider parameter")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Remove this parameter" })).toHaveLength(2);

    fireEvent.click(screen.getAllByRole("button", { name: "Remove this parameter" })[0]);
    expect(screen.getAllByLabelText("Provider parameter")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Remove this parameter" })).not.toBeInTheDocument();
  });

  it("adds a reasoning level from the button below the list", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    renderSettings(undefined, undefined, "provider");

    const addButtons = await screen.findAllByRole("button", { name: "Add reasoning level" });
    fireEvent.click(addButtons.at(-1)!);

    expect(screen.getAllByRole("region", { name: /^Reasoning level \d+$/ })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Add reasoning level" })).toHaveLength(2);
  });

  it("requires unique reasoning level IDs before saving", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const saveParameters = vi.spyOn(api, "saveProfileModelParameters").mockResolvedValue(profile);
    renderSettings(undefined, undefined, "provider");

    fireEvent.click((await screen.findAllByRole("button", { name: "Add reasoning level" }))[0]);
    fireEvent.click(screen.getAllByRole("button", { name: "Add reasoning level" })[0]);
    fireEvent.change(screen.getAllByLabelText("ID")[0], { target: { value: "same" } });
    fireEvent.change(screen.getAllByLabelText("Display name")[0], { target: { value: "First" } });
    fireEvent.change(screen.getAllByLabelText("ID")[1], { target: { value: "same" } });
    fireEvent.change(screen.getAllByLabelText("Display name")[1], { target: { value: "Second" } });
    fireEvent.change(screen.getAllByLabelText("Provider parameter")[0], { target: { value: "effort" } });
    fireEvent.change(screen.getAllByLabelText("Provider parameter")[1], { target: { value: "effort" } });
    fireEvent.click(screen.getByRole("button", { name: "Save provider parameters" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Reasoning level internal IDs must be unique.");
    expect(saveParameters).not.toHaveBeenCalled();
  });

  it("persists an existing profile refresh without coupling it to a later profile save", async () => {
    const previewCatalog: ModelCatalog = {
      base_url: profile.base_url,
      models: ["model-1", "model-b"],
      capabilities: [
        { model_id: "model-1", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" },
        { model_id: "model-b", context_window: 128_000, vision_input: false, source: "provider", vision_state: "unsupported" },
      ],
    };
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(previewCatalog);
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
    const saveCatalog = vi.spyOn(api, "saveProfileModelCatalog").mockResolvedValue(previewCatalog);
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());

    await waitFor(() => expect(saveCatalog).toHaveBeenCalledWith("profile-1", [
      { model_id: "model-1", context_window: null, vision_input: null },
      { model_id: "model-b", context_window: 128_000, vision_input: false },
    ]));

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveProfile).toHaveBeenCalled());
    expect(saveProfile.mock.calls[0][0]).not.toHaveProperty("discovered_models");
    expect(saveProfile.mock.calls[0][0]).not.toHaveProperty("temperature");
    expect(saveProfile.mock.calls[0][0]).not.toHaveProperty("model_parameter_config");
    expect(saveCatalog.mock.invocationCallOrder[0]).toBeLessThan(saveProfile.mock.invocationCallOrder[0]);
  });

  it("saves previewed models atomically with a new profile", async () => {
    const previewCatalog: ModelCatalog = {
      base_url: "https://models.example.test/v1",
      models: ["model-a", "model-b"],
      capabilities: [
        { model_id: "model-a", context_window: null, vision_input: null, source: "unknown", vision_state: "unknown" },
        { model_id: "model-b", context_window: 128_000, vision_input: false, source: "provider", vision_state: "unsupported" },
      ],
    };
    const savedProfile = { ...profile, id: "new-profile", model: "model-a", base_url: previewCatalog.base_url };
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(previewCatalog);
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue(savedProfile);
    const props = {
      theme: "dark" as const,
      resolvedTheme: "dark" as const,
      accent: "neutral" as const,
      chatDensity: "standard" as const,
      webCapabilityDefaults: { webSearchEnabled: true, webResearchEnabled: false },
      onChatDensityChange: vi.fn(),
      onWebCapabilityDefaultsChange: vi.fn(),
      onClose: vi.fn(),
      onThemeChange: vi.fn(),
      onAccentChange: vi.fn(),
      onSaved: vi.fn().mockResolvedValue(undefined),
      onPermissionSaved: vi.fn(),
    };
    const view = render(<Settings profiles={[]} {...props} />);

    fireEvent.change(screen.getByLabelText("Connection name"), { target: { value: "New connection" } });
    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: previewCatalog.base_url } });
    fireEvent.change(screen.getByPlaceholderText("Paste API key"), { target: { value: "test-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(previewProfileModels).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      discovered_models: [
        { model_id: "model-a", context_window: null, vision_input: null },
        { model_id: "model-b", context_window: 128_000, vision_input: false },
      ],
    })));
    expect(screen.getByLabelText("Model list (selected model is the default) (2)")).toHaveValue("model-a");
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

  it("persists a successful refresh from edited saved profile fields immediately", async () => {
    const refreshedCatalog: ModelCatalog = {
      base_url: "https://new-api.example.test/v1",
      models: ["new-model"],
      capabilities: [{ model_id: "new-model", context_window: 128_000, vision_input: false, source: "provider", vision_state: "unsupported" }],
    };
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(refreshedCatalog);
    const refreshProfileModels = vi.spyOn(api, "refreshProfileModels");
    const saveCatalog = vi.spyOn(api, "saveProfileModelCatalog").mockResolvedValue(refreshedCatalog);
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
    await waitFor(() => expect(saveCatalog).toHaveBeenCalledWith(profile.id, [
      { model_id: "new-model", context_window: 128_000, vision_input: false },
    ]));

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));
    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      base_url: refreshedCatalog.base_url,
      model: "new-model",
    })));
    expect(saveProfile.mock.calls[0][0]).not.toHaveProperty("discovered_models");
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
    expect(screen.getByLabelText("Connection route")).toHaveValue("direct");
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
    expect(await screen.findByLabelText(/^Model list \(selected model is the default\)/)).toHaveValue("claude-sonnet-4-5");
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      provider: "anthropic",
      model: "claude-sonnet-4-5",
      base_url: "https://anthropic-gateway.example.test",
      request_protocol: "provider_native",
      transport_mode: "proxy",
      proxy_url: "http://127.0.0.1:7890",
    })));
    expect(saveProfile.mock.calls[0][0]).toMatchObject({
      discovered_models: [
        { model_id: "claude-sonnet-4-5", context_window: null, vision_input: null },
        { model_id: "claude-opus-4-5", context_window: null, vision_input: null },
      ],
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  });

  it("detects the request protocol independently from model refresh", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "saveProfile").mockImplementation(async (input) => ({ ...profile, request_protocol: input.request_protocol }));
    const previewProfileModels = vi.spyOn(api, "previewProfileModels").mockResolvedValue(catalog);
    const saveCatalog = vi.spyOn(api, "saveProfileModelCatalog").mockResolvedValue(catalog);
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
    await waitFor(() => expect(saveCatalog).toHaveBeenCalledWith("profile-1", expect.any(Array)));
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
    vi.spyOn(api, "saveProfile").mockResolvedValue(profile);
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
    vi.spyOn(api, "saveProfile").mockImplementation(async (input) => ({ ...profile, request_protocol: input.request_protocol }));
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
    vi.spyOn(api, "saveProfile").mockImplementation(async (input) => ({ ...profile, request_protocol: input.request_protocol }));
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

  it("keeps protocol detection disabled until an API key is available", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const detectProfileProtocol = vi.spyOn(api, "detectProfileProtocol").mockResolvedValue({
      base_url: profile.base_url,
      request_protocol: "responses",
      outcome: "single",
    });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://relay.example.test/v1" } });
    const detectButton = screen.getByRole("button", { name: "Detect" });
    expect(detectButton).toBeDisabled();
    expect(detectButton).toHaveAttribute("title", "Enter or save an API key to detect the protocol");
    fireEvent.click(detectButton);
    expect(detectProfileProtocol).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeDisabled();
  });

  it("places the API key before protocol detection", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    renderSettings();

    const apiKeyInput = await screen.findByPlaceholderText("Enter a replacement to change it.");
    const connectionRoute = screen.getByLabelText("Connection route");
    const protocolInput = screen.getByLabelText("Request protocol");
    expect(Boolean(apiKeyInput.compareDocumentPosition(connectionRoute) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(connectionRoute.compareDocumentPosition(protocolInput) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(screen.getByRole("button", { name: "Detect" })).toBeEnabled();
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
    const modelList = await screen.findByLabelText(/^Model list \(selected model is the default\)/);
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

    const modelList = await screen.findByLabelText(/^Model list \(selected model is the default\)/) as HTMLSelectElement;
    expect(modelList.tagName).toBe("SELECT");
    expect([...modelList.options].map((option) => option.value).filter(Boolean)).toEqual(["gemini-3.5-pro", "gemini-2.5-pro"]);
    const removeModelButton = screen.getByRole("button", { name: "Remove this model" });
    const refreshButton = screen.getByRole("button", { name: "Refresh" });
    expect(removeModelButton.parentElement).toBe(refreshButton.parentElement);
    expect(Boolean(removeModelButton.compareDocumentPosition(refreshButton) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    openModelCapabilities();
    expect(screen.queryByLabelText("Add model manually")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save model list" })).not.toBeInTheDocument();
    openBasicConfiguration();
    expect(screen.getByLabelText("Model list (selected model is the default) (2)")).toBeInTheDocument();
    openModelCapabilities();
    expect(screen.getByRole("region", { name: "Model capabilities" })).toBeInTheDocument();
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
    const modelList = screen.getByLabelText(/^Model list \(selected model is the default\)/) as HTMLSelectElement;
    expect(modelList.tagName).toBe("SELECT");
    expect([...modelList.options].map((option) => option.value).filter(Boolean)).toEqual(["gemini-3.5-pro", "gemini-2.5-pro"]);
    expect(screen.getByRole("button", { name: "Remove this model" })).toBeInTheDocument();
    openModelCapabilities();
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

    const initialModelList = await screen.findByLabelText(/^Model list \(selected model is the default\)/);
    expect(initialModelList.tagName).toBe("SELECT");
    expect(initialModelList).toHaveValue("gemini-3.5-pro");

    fireEvent.change(screen.getByLabelText("Add model manually"), { target: { value: "gemini-2.5-pro" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const updatedModelList = screen.getByLabelText(/^Model list \(selected model is the default\)/) as HTMLSelectElement;
    expect([...updatedModelList.options].map((option) => option.value).filter(Boolean)).toEqual(["gemini-3.5-pro", "gemini-2.5-pro"]);
    expect(updatedModelList).toHaveValue("gemini-2.5-pro");
  });

  it("explains when the local Runtime cannot be reached", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "previewProfileModels").mockRejectedValue(new TypeError("Failed to fetch"));
    renderSettings();

    fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the local HyperAgent Runtime");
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
    expect(await screen.findByLabelText(/^Model list \(selected model is the default\)/)).toHaveValue("manual-model");
  });

  it("saves a manually added model with a new profile", async () => {
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({ ...profile, id: "new-profile", model: "manual-model" });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://models.example.test/v1" } });
    fireEvent.change(screen.getByLabelText("Add model manually"), { target: { value: "manual-model" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      model: "manual-model",
      discovered_models: [{ model_id: "manual-model", context_window: null, vision_input: null }],
    })));
  });

  it("creates a model connection from a provider template with its endpoint, catalog and reasoning settings", async () => {
    vi.spyOn(api, "reasoningTemplates").mockResolvedValue({ templates: builtInTemplates });
    vi.spyOn(api, "modelConfigurationTemplates").mockResolvedValue({ templates: [{
      id: "gemini-official",
      name: "Google Gemini 官方",
      name_en: "Google Gemini official",
      provider: "google_genai",
      base_url: "https://generativelanguage.googleapis.com",
      api_key_signup_url: "https://aistudio.google.com/apikey",
      request_protocol: "provider_native",
      default_model: "gemini-4-neon",
      models: ["gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon"],
      vision_models: ["gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-4-argon"],
      reasoning_template_id: "builtin-gemini",
      is_builtin: true,
      builtin_modified: false,
    }] });
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({
      ...profile,
      id: "gemini-profile",
      provider: "google_genai",
      name: "Google Gemini 官方",
      model: "gemini-4-neon",
      base_url: "https://generativelanguage.googleapis.com",
      request_protocol: "provider_native",
      transport_mode: "direct",
    });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    await waitFor(() => expect(screen.getByLabelText("Model configuration template")).toBeEnabled());
    fireEvent.change(screen.getByLabelText("Model configuration template"), { target: { value: "gemini-official" } });
    expect(screen.getByLabelText("Connection route")).toHaveValue("direct");
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    fireEvent.click(screen.getByRole("button", { name: "Apply for API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://aistudio.google.com/apikey"));
    fireEvent.change(screen.getByLabelText("API key", { selector: "input" }), { target: { value: "gemini-test-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      name: "Google Gemini 官方",
      provider: "google_genai",
      base_url: "https://generativelanguage.googleapis.com",
      model: "gemini-4-neon",
      api_key: "gemini-test-key",
      request_protocol: "provider_native",
      transport_mode: "direct",
      model_parameter_config: expect.objectContaining({
        shared_parameters: { include_thoughts: true },
        reasoning_levels: builtInTemplates.find((template) => template.id === "builtin-gemini")?.levels,
      }),
      discovered_models: [
        { model_id: "gemini-4-neon", context_window: null, vision_input: true },
        { model_id: "gemini-4-hydrogen", context_window: null, vision_input: true },
        { model_id: "gemini-4-carbon", context_window: null, vision_input: true },
        { model_id: "gemini-4-argon", context_window: null, vision_input: true },
      ],
    })));
  });

  it.each([
    {
      templateId: "glm-chat-completions",
      protocol: "chat_completions" as const,
      baseUrl: "https://open.bigmodel.cn/api/paas/v4",
      defaultModel: "glm-5.3-flash",
      reasoningTemplateId: "builtin-glm5-chat-completions",
      reasoningParameters: { reasoning_effort: "low" },
    },
    {
      templateId: "glm-responses",
      protocol: "responses" as const,
      baseUrl: "https://open.bigmodel.cn/api/v1",
      defaultModel: "glm-5.4",
      reasoningTemplateId: "builtin-glm5-responses",
      reasoningParameters: { reasoning: { effort: "low" } },
    },
  ])("locks the GLM $protocol endpoint protocol when creating a connection", async ({ templateId, protocol, baseUrl, defaultModel, reasoningTemplateId, reasoningParameters }) => {
    const glmReasoningTemplate: ReasoningTemplateRecord = {
      id: reasoningTemplateId,
      name: `GLM-5 ${protocol}`,
      provider: "openai_compatible",
      request_protocol: protocol,
      levels: [{ id: "low", label: "low", parameters: reasoningParameters }],
    };
    vi.spyOn(api, "reasoningTemplates").mockResolvedValue({ templates: [...builtInTemplates, glmReasoningTemplate] });
    vi.spyOn(api, "modelConfigurationTemplates").mockResolvedValue({ templates: [{
      id: templateId,
      name: `智谱 GLM ${protocol}`,
      name_en: `Zhipu GLM ${protocol}`,
      provider: "openai_compatible",
      base_url: baseUrl,
      api_key_signup_url: "https://open.bigmodel.cn/usercenter/proj-mgmt/apikeys",
      request_protocol: protocol,
      request_protocol_locked: true,
      default_model: defaultModel,
      models: ["glm-5.3-flash", "glm-5.4"],
      vision_models: [],
      reasoning_template_id: reasoningTemplateId,
      is_builtin: true,
      builtin_modified: false,
    }] });
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({
      ...profile,
      id: "glm-profile",
      provider: "openai_compatible",
      name: `智谱 GLM ${protocol}`,
      base_url: baseUrl,
      model: defaultModel,
      request_protocol: protocol,
      transport_mode: "direct",
    });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    const templateSelect = await screen.findByLabelText("Model configuration template");
    await waitFor(() => expect(templateSelect).toBeEnabled());
    fireEvent.change(templateSelect, { target: { value: templateId } });

    expect(screen.getByLabelText("Request protocol")).toHaveValue(protocol);
    expect(screen.getByLabelText("Request protocol")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      base_url: baseUrl,
      model: defaultModel,
      request_protocol: protocol,
      model_parameter_config: expect.objectContaining({
        reasoning_levels_by_protocol: { [protocol]: [{ id: "low", label: "low", parameters: reasoningParameters }] },
      }),
    })));
  });

  it.each([
    {
      protocol: "chat_completions" as const,
      expectedParameters: { reasoning_effort: "high" },
      expectedLowerParameters: [
        { reasoning_effort: "low" },
        { reasoning_effort: "medium" },
      ],
    },
    {
      protocol: "responses" as const,
      expectedParameters: { reasoning: { effort: "high" } },
      expectedLowerParameters: [
        { reasoning: { effort: "low" } },
        { reasoning: { effort: "medium" } },
      ],
    },
  ])("maps a model template reasoning effort to the $protocol parameter shape", async ({ protocol, expectedParameters, expectedLowerParameters }) => {
    vi.spyOn(api, "reasoningTemplates").mockResolvedValue({ templates: builtInTemplates });
    vi.spyOn(api, "modelConfigurationTemplates").mockResolvedValue({ templates: [{
      id: `test-${protocol}`,
      name: "Test model",
      name_en: "Test model",
      provider: "openai_compatible",
      base_url: "https://models.example.test/v1",
      api_key_signup_url: "",
      request_protocol: protocol,
      default_model: "test-model",
      models: ["test-model"],
      vision_models: [],
      reasoning_effort: "high",
      is_builtin: true,
      builtin_modified: false,
    }] });
    const saveProfile = vi.spyOn(api, "saveProfile").mockResolvedValue({
      ...profile,
      id: "test-profile",
      provider: "openai_compatible",
      name: "Test model",
      model: "test-model",
      base_url: "https://models.example.test/v1",
      request_protocol: protocol,
      transport_mode: "direct",
    });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    const templateSelect = await screen.findByLabelText("Model configuration template");
    await waitFor(() => expect(templateSelect).toBeEnabled());
    fireEvent.change(templateSelect, { target: { value: `test-${protocol}` } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(saveProfile).toHaveBeenCalledWith(expect.objectContaining({
      model_parameter_config: expect.objectContaining({
        reasoning_levels_by_protocol: {
          [protocol]: [
            { id: "low", label: "low", parameters: expectedLowerParameters[0] },
            { id: "medium", label: "medium", parameters: expectedLowerParameters[1] },
            { id: "high", label: "high", parameters: expectedParameters },
          ],
        },
      }),
    })));
  });

  it("rejects a model template whose reasoning preset no longer matches its provider protocol", async () => {
    vi.spyOn(api, "reasoningTemplates").mockResolvedValue({ templates: builtInTemplates });
    vi.spyOn(api, "modelConfigurationTemplates").mockResolvedValue({ templates: [{
      id: "mismatched-template",
      name: "Mismatched model",
      name_en: "Mismatched model",
      provider: "openai_compatible",
      base_url: "https://models.example.test/v1",
      api_key_signup_url: "",
      request_protocol: "chat_completions",
      default_model: "test-model",
      models: ["test-model"],
      vision_models: [],
      reasoning_template_id: "builtin-gemini",
      is_builtin: true,
      builtin_modified: false,
    }] });
    const saveProfile = vi.spyOn(api, "saveProfile");
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    const templateSelect = await screen.findByLabelText("Model configuration template");
    await waitFor(() => expect(templateSelect).toBeEnabled());
    fireEvent.change(templateSelect, { target: { value: "mismatched-template" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("missing or incompatible with this provider protocol");
    expect(saveProfile).not.toHaveBeenCalled();
  });

  it.each([
    { protocol: "chat_completions" as const, baseUrl: "https://open.bigmodel.cn/api/paas/v4" },
    { protocol: "responses" as const, baseUrl: "https://open.bigmodel.cn/api/v1" },
  ])("keeps a saved GLM endpoint on its configured $protocol protocol", async ({ protocol, baseUrl }) => {
    vi.spyOn(api, "reasoningTemplates").mockResolvedValue({ templates: builtInTemplates });
    vi.spyOn(api, "modelConfigurationTemplates").mockResolvedValue({ templates: [{
      id: protocol === "responses" ? "glm-responses" : "glm-chat-completions",
      name: `智谱 GLM ${protocol}`,
      name_en: `Zhipu GLM ${protocol}`,
      provider: "openai_compatible",
      base_url: baseUrl,
      api_key_signup_url: "https://open.bigmodel.cn/usercenter/proj-mgmt/apikeys",
      request_protocol: protocol,
      request_protocol_locked: true,
      default_model: "glm-5.3-flash",
      models: ["glm-5.3-flash"],
      vision_models: [],
      is_builtin: true,
      builtin_modified: false,
    }] });
    render(<Settings profiles={[{
      ...profile,
      id: "saved-glm-profile",
      name: `智谱 GLM ${protocol}`,
      base_url: baseUrl,
      model: "glm-5.3-flash",
      request_protocol: protocol,
    }]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    await waitFor(() => expect(screen.getByLabelText("Request protocol")).toBeDisabled());
    expect(screen.getByLabelText("Request protocol")).toHaveValue(protocol);
  });

  it("waits for reasoning templates before enabling model template selection", async () => {
    let resolveReasoningTemplates!: (value: { templates: ReasoningTemplateRecord[] }) => void;
    const reasoningTemplatesPromise = new Promise<{ templates: ReasoningTemplateRecord[] }>((resolve) => {
      resolveReasoningTemplates = resolve;
    });
    vi.spyOn(api, "reasoningTemplates").mockReturnValue(reasoningTemplatesPromise);
    vi.spyOn(api, "modelConfigurationTemplates").mockResolvedValue({ templates: [{
      id: "gemini-official",
      name: "Google Gemini 官方",
      name_en: "Google Gemini official",
      provider: "google_genai",
      base_url: "https://generativelanguage.googleapis.com",
      api_key_signup_url: "https://aistudio.google.com/apikey",
      request_protocol: "provider_native",
      default_model: "gemini-4-neon",
      models: ["gemini-4-neon", "gemini-4-hydrogen"],
      vision_models: ["gemini-4-neon", "gemini-4-hydrogen"],
      reasoning_template_id: "builtin-gemini",
      is_builtin: true,
      builtin_modified: false,
    }] });
    render(<Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} />);

    const templateSelect = await screen.findByLabelText("Model configuration template");
    await waitFor(() => expect(api.modelConfigurationTemplates).toHaveBeenCalled());
    expect(templateSelect).toBeDisabled();

    await act(async () => {
      resolveReasoningTemplates({ templates: builtInTemplates });
      await reasoningTemplatesPromise;
    });

    await waitFor(() => expect(templateSelect).toBeEnabled());
    fireEvent.change(templateSelect, { target: { value: "gemini-official" } });
    expect(screen.getByLabelText("Connection name")).toHaveValue("Google Gemini 官方");

    fireEvent.click(screen.getByRole("tab", { name: "Provider parameters" }));
    expect(screen.getByRole("region", { name: "Gemini shared parameters" })).toBeInTheDocument();
  });

  it("removes the selected model and auto-selects another one", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const deleteModelCapability = vi.spyOn(api, "deleteModelCapability").mockResolvedValue({ ...catalog, models: ["model-2"], capabilities: [] });
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<Settings profiles={[profile]} theme="dark" resolvedTheme="dark" accent="neutral" chatDensity="standard" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} onChatDensityChange={() => {}} onWebCapabilityDefaultsChange={() => {}} onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onSaved={onSaved} onPermissionSaved={vi.fn()} />);

    await screen.findByRole("button", { name: "Remove this model" });
    fireEvent.click(screen.getByRole("button", { name: "Remove this model" }));

    await waitFor(() => expect(deleteModelCapability).toHaveBeenCalledWith("profile-1", "model-1"));
    await waitFor(() => expect(screen.getByLabelText(/^Model list \(selected model is the default\)/)).toHaveValue("model-2"));
  });

  it("removes the last selected model without re-adding the old profile default", async () => {
    const singleModelCatalog = { ...catalog, models: ["model-1"], capabilities: [capability] };
    vi.spyOn(api, "profileModels").mockResolvedValue(singleModelCatalog);
    const deleteModelCapability = vi.spyOn(api, "deleteModelCapability").mockResolvedValue({ ...catalog, models: [], capabilities: [] });
    renderSettings();

    await screen.findByRole("button", { name: "Remove this model" });
    fireEvent.click(screen.getByRole("button", { name: "Remove this model" }));

    await waitFor(() => expect(deleteModelCapability).toHaveBeenCalledWith("profile-1", "model-1"));
    await waitFor(() => expect(screen.getByLabelText(/^Model list \(selected model is the default\)/)).toHaveValue(""));
    expect(screen.queryByRole("button", { name: "Remove this model" })).not.toBeInTheDocument();
  });

  it("keeps automatic compaction as a global setting", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "contextSettings").mockResolvedValue({ auto_compact_threshold: 0.85, office_document_max_size_mib: 100 });
    const saveContextSettings = vi.spyOn(api, "saveContextSettings").mockResolvedValue({ auto_compact_threshold: 0.8, office_document_max_size_mib: 80 });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Context" }));
    const threshold = await screen.findByRole("spinbutton", { name: /Auto compact threshold/ });
    expect(threshold).toHaveValue(85);
    fireEvent.change(threshold, { target: { value: "80" } });
    const officeMaxSize = await screen.findByRole("spinbutton", { name: /Maximum Office document size/ });
    expect(officeMaxSize).toHaveValue(100);
    fireEvent.change(officeMaxSize, { target: { value: "80" } });
    fireEvent.click(screen.getByRole("button", { name: "Save context settings" }));

    await waitFor(() => expect(saveContextSettings).toHaveBeenCalledWith({ auto_compact_threshold: 0.8, office_document_max_size_mib: 80 }));
  });

  it("saves the global default address for new Web tabs", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://www.deepseek.com/", web_search_max_calls_per_run: 8 });
    vi.spyOn(api, "webSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    vi.spyOn(api, "saveWebSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0 });
    const saveApplicationSettings = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({ default_web_url: "https://example.com", web_search_max_calls_per_run: 8 });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    expect(await screen.findByRole("heading", { name: "Preview browser", level: 2 })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Web Search and Research", level: 2 })).toBeInTheDocument();
    const address = await screen.findByLabelText("Default web address");
    expect(address).toHaveValue("https://www.deepseek.com/");
    fireEvent.change(address, { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Save preview settings" }));

    await waitFor(() => expect(saveApplicationSettings).toHaveBeenCalledWith({
      default_web_url: "https://example.com",
    }));
  });

  it("saves the background run voice reminder from Appearance settings", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.deepseek.com/",
      web_search_max_calls_per_run: 8,
      enable_run_completion_voice_reminder: true,
      run_completion_voice_reminder_text_zh: "HyperAgent 任务已经{status}",
      run_completion_voice_reminder_text_en: "HyperAgent task {status}",
    });
    const saveApplicationSettings = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({
      default_web_url: "https://www.deepseek.com/",
      web_search_max_calls_per_run: 8,
      enable_run_completion_voice_reminder: false,
      run_completion_voice_reminder_text_zh: "任务{status}",
      run_completion_voice_reminder_text_en: "Job {status}",
    });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Appearance" }));
    expect(await screen.findByRole("heading", { name: "Run completion reminders" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "When closing the window" })).not.toBeInTheDocument();
    const reminderSwitch = await screen.findByRole("switch", { name: "Speak when a background task finishes" });
    expect(reminderSwitch).toHaveAttribute("aria-checked", "true");
    fireEvent.click(reminderSwitch);
    expect(reminderSwitch).toHaveAttribute("aria-checked", "false");
    fireEvent.change(screen.getByLabelText("Chinese announcement text"), { target: { value: "任务{status}" } });
    fireEvent.change(screen.getByLabelText("English announcement text"), { target: { value: "Job {status}" } });
    fireEvent.click(screen.getByRole("button", { name: "Save reminder settings" }));

    await waitFor(() => expect(saveApplicationSettings).toHaveBeenCalledWith({
      enable_run_completion_voice_reminder: false,
      run_completion_voice_reminder_text_zh: "任务{status}",
      run_completion_voice_reminder_text_en: "Job {status}",
    }));
  });

  it("clears all unread run reminders from Appearance settings", async () => {
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.deepseek.com/",
      web_search_max_calls_per_run: 8,
    });
    const clearUnreadReminders = vi.fn();
    renderSettings(undefined, undefined, "basic", [profile], undefined, "appearance", 3, clearUnreadReminders);

    const clearButton = await screen.findByRole("button", { name: "Clear all unread reminders (3)" });
    expect(clearButton).toBeEnabled();
    expect(screen.getByText(/Unread task reminders: 3\./)).toBeInTheDocument();

    fireEvent.click(clearButton);

    expect(clearUnreadReminders).toHaveBeenCalledTimes(1);
  });

  it("disables the unread reminder cleanup button when there is nothing to clear", async () => {
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.deepseek.com/",
      web_search_max_calls_per_run: 8,
    });
    renderSettings(undefined, undefined, "basic", [profile], undefined, "appearance");

    const clearButton = await screen.findByRole("button", { name: "No unread reminders" });
    expect(clearButton).toBeDisabled();
    expect(screen.getByText("No unread task reminders.")).toBeInTheDocument();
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
    const saveWebSettings = vi.spyOn(api, "saveWebSettings").mockResolvedValue({ provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: true, tavily_api_key_length: "test-tavily-key".length });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    fireEvent.change(await screen.findByLabelText("Regular web search provider"), { target: { value: "tavily" } });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    fireEvent.click(screen.getByRole("button", { name: "Sign up for a Tavily API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://app.tavily.com/sign-in"));
    expect(screen.getByText("When Web Access is enabled, search queries are sent to the configured external search provider (currently Tavily). Do not search for secrets or sensitive personal data.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Tavily API key", { selector: "input" }), { target: { value: "test-tavily-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save API keys" }));

    await waitFor(() => expect(saveWebSettings).toHaveBeenCalledWith({
      provider: "duckduckgo",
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
    const saveWebSettings = vi.spyOn(api, "saveWebSettings")
      .mockResolvedValueOnce({
        provider: "duckduckgo", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0,
        deepseek_api_key_configured: true, deepseek_api_key_length: "test-deepseek-key".length,
      })
      .mockResolvedValueOnce({
        provider: "deepseek", max_search_calls_per_run: 8, tavily_api_key_configured: false, tavily_api_key_length: 0,
      deepseek_api_key_configured: true, deepseek_api_key_length: "test-deepseek-key".length,
      });
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    renderSettings();

    fireEvent.click(screen.getByRole("button", { name: "Web features" }));
    fireEvent.change(await screen.findByLabelText("Regular web search provider"), { target: { value: "deepseek" } });
    expect(screen.getByRole("heading", { name: "Deep research provider" })).toBeInTheDocument();
    expect(screen.queryByText("Tavily Research (fixed)")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Tavily API key", { selector: "input" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Get a DeepSeek API key" }));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://platform.deepseek.com/api_keys"));
    fireEvent.change(screen.getByLabelText("DeepSeek API key", { selector: "input" }), { target: { value: "test-deepseek-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Save API keys" }));

    await waitFor(() => expect(saveWebSettings).toHaveBeenCalledWith({
      provider: "duckduckgo",
      max_search_calls_per_run: 8,
      deepseek_api_key: "test-deepseek-key",
    }));
    fireEvent.click(screen.getByRole("button", { name: "Save Web Access settings" }));
    await waitFor(() => expect(saveWebSettings).toHaveBeenLastCalledWith({ provider: "deepseek", max_search_calls_per_run: 8 }));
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
    expect(screen.queryByText("DuckDuckGo works without an account. Tavily uses the key stored in HyperAgent's local Runtime `.env`.")).not.toBeInTheDocument();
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

  it("hides generic Runtime environment management and redirects legacy direct entry", async () => {
    vi.spyOn(api, "profileModels").mockResolvedValue(catalog);
    const environmentSettings = vi.spyOn(api, "environmentSettings").mockResolvedValue({ variables: [], storage: "local_runtime_env" });
    renderSettings(undefined, undefined, "basic", [profile], undefined, "environment");

    expect(screen.queryByRole("button", { name: "Environment" })).not.toBeInTheDocument();
    expect(screen.queryByText("Managed environment variables")).not.toBeInTheDocument();
    expect(environmentSettings).not.toHaveBeenCalled();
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
