import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModelCapabilityEditor } from "../ModelCapabilityEditor";
import { api, type ModelCapability } from "../api";

const capability: ModelCapability = {
  model_id: "model-1",
  context_window: 32768,
  vision_input: true,
  source: "manual",
  vision_state: "supported",
};

describe("ModelCapabilityEditor", () => {
  afterEach(() => vi.restoreAllMocks());

  it("blocks invalid limits, accepts equality and preserves the output on discovery", async () => {
    const save = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    const props = { profileId: "profile-1", defaultModelId: "model-1", modelIds: ["model-1"],
      onCapabilitySaved: vi.fn(), onSaved: vi.fn().mockResolvedValue(undefined) };
    const view = render(<ModelCapabilityEditor {...props} capabilities={[capability]} />);
    const limit = screen.getByLabelText("Model output limit (tokens)");
    const output = screen.getByLabelText("Max output (tokens)");
    const submit = screen.getByRole("button", { name: "Save model capability" });
    expect(limit).toHaveValue(null);
    for (const value of ["0", "-1", "1.5"]) {
      fireEvent.change(limit, { target: { value } });
      expect(submit).toBeDisabled();
    }
    fireEvent.change(limit, { target: { value: "32768" } });
    fireEvent.change(output, { target: { value: "32769" } });
    expect(submit).toBeDisabled();
    expect(screen.getByRole("option", { name: "65536" })).toBeDisabled();
    fireEvent.change(output, { target: { value: "32768" } });
    fireEvent.click(submit);
    await waitFor(() => expect(submit).toBeEnabled());
    expect(save).toHaveBeenCalledWith("profile-1", expect.objectContaining({ manual_output_limit: 32768, max_output_tokens: 32768 }));
    view.rerender(<ModelCapabilityEditor {...props} capabilities={[{ ...capability, provider_output_limit: 8192 }]} />);
    expect(limit).toHaveAttribute("readonly");
    expect(limit).toHaveValue(8192);
    expect(output).toHaveValue(32768);
    expect(submit).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("8192");
    view.rerender(<ModelCapabilityEditor {...props} capabilities={[{ ...capability, manual_output_limit: 64000 }]} />);
    expect(limit).not.toHaveAttribute("readonly");
    fireEvent.change(limit, { target: { value: "" } });
    fireEvent.click(submit);
    await waitFor(() => expect(submit).toBeEnabled());
    expect(save).toHaveBeenLastCalledWith("profile-1", expect.objectContaining({ manual_output_limit: null }));
  });

  it("keeps the chosen output separate from a discovered limit and supports custom values", async () => {
    const save = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    render(<ModelCapabilityEditor profileId="profile-1" defaultModelId="model-1" modelIds={["model-1"]}
      capabilities={[{ ...capability, provider_output_limit: 64000, max_output_tokens: 8192 }]}
      onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);
    const field = screen.getByLabelText("Max output (tokens)");
    const presets = screen.getByLabelText("Max output preset");
    expect(field).toHaveValue(8192);
    expect(screen.getByRole("option", { name: "65536" })).toBeDisabled();
    fireEvent.change(presets, { target: { value: "endpoint" } });
    expect(field).toHaveValue(64000);
    fireEvent.change(presets, { target: { value: "" } });
    expect(field).toHaveValue(null);
    fireEvent.change(presets, { target: { value: "32768" } });
    expect(field).toHaveValue(32768);
    fireEvent.change(field, { target: { value: "24000" } });
    expect(presets).toHaveValue("custom");
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("profile-1", expect.objectContaining({ max_output_tokens: 24000 })));
  });

  it("isolates output limits by model and only sends changes including an explicit reset", async () => {
    const save = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    const second = { ...capability, model_id: "model-2", max_output_tokens: 8192 };
    render(<ModelCapabilityEditor profileId="profile-1" defaultModelId="model-1" modelIds={["model-1", "model-2"]}
      capabilities={[capability, second]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);
    const field = screen.getByLabelText("Max output (tokens)");
    const submit = screen.getByRole("button", { name: "Save model capability" });
    expect(field).toHaveValue(null);
    for (const value of ["0", "-2", "1.5", "9007199254740992"]) {
      fireEvent.change(field, { target: { value } });
      fireEvent.click(submit);
      expect(screen.getByText(/positive whole number for max output/)).toBeInTheDocument();
    }
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: "32768" } });
    fireEvent.click(submit);
    await waitFor(() => expect(submit).toBeEnabled());
    expect(save).toHaveBeenCalledWith("profile-1", expect.objectContaining({ model_id: "model-1", max_output_tokens: 32768 }));
    fireEvent.change(screen.getByLabelText("Select model"), { target: { value: "model-2" } });
    expect(field).toHaveValue(8192);
    fireEvent.change(field, { target: { value: "" } });
    fireEvent.click(submit);
    await waitFor(() => expect(submit).toBeEnabled());
    expect(save).toHaveBeenLastCalledWith("profile-1", expect.objectContaining({ model_id: "model-2", max_output_tokens: null }));
  });

  it("saves the selected model's context window and visual-input capability", async () => {
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    render(<ModelCapabilityEditor profileId="profile-1" defaultModelId="model-1" modelIds={["model-1"]} capabilities={[capability]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    expect(screen.getByRole("region", { name: "Model capabilities" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Model capabilities" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Select model")).toBeInTheDocument();
    expect(document.querySelector(".model-capability-auto")).toHaveClass("model-capability-auto");
    expect(document.querySelector(".model-capability-save")).toBeInTheDocument();
    expect(document.querySelector(".model-capability-temperature")).not.toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText(/Context window \(tokens\)/), { target: { value: "65536" } });
    fireEvent.click(screen.getByRole("radio", { name: "Not supported" }));
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", {
      model_id: "model-1",
      context_window: 65536,
      vision_state: "unsupported",
      temperature: null,
      reasoning_level: null,
      reasoning_level_exclusions: [],
    }));
  });

  it("saves model-specific temperature and reasoning defaults", async () => {
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    render(<ModelCapabilityEditor
      profileId="profile-1"
      defaultModelId="model-1"
      modelIds={["model-1"]}
      capabilities={[capability]}
      parameterConfig={{ temperature_supported: true, temperature_min: 0, temperature_max: 1, temperature_step: 0.1, reasoning_levels: [
        { id: "balanced", label: "Balanced", parameters: { reasoning_effort: "medium" } },
      ] }}
      onCapabilitySaved={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
    />);

    fireEvent.change(await screen.findByLabelText(/Model temperature/), { target: { value: "0.7" } });
    fireEvent.change(screen.getByLabelText(/Reasoning level/), { target: { value: "balanced" } });
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_id: "model-1",
      temperature: 0.7,
      reasoning_level: "balanced",
    })));
    expect(saveModelCapability.mock.calls[0][1]).not.toHaveProperty("context_window");
    expect(saveModelCapability.mock.calls[0][1]).not.toHaveProperty("vision_state");
  });

  it("keeps the save action in its dedicated grid area when custom temperature is hidden", async () => {
    render(<ModelCapabilityEditor
      profileId="profile-1"
      defaultModelId="model-1"
      modelIds={["model-1"]}
      capabilities={[capability]}
      parameterConfig={{ temperature_supported: false, temperature_min: 0, temperature_max: 2, temperature_step: 0.1, reasoning_levels: [] }}
      onCapabilitySaved={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
    />);

    expect(screen.queryByLabelText(/Model temperature/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save model capability" }).parentElement).toHaveClass("model-capability-save");
    expect(document.querySelector(".model-capability-save")).toBeInTheDocument();
  });

  it("saves model reasoning settings under the protocol currently being edited", async () => {
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    render(<ModelCapabilityEditor
      profileId="profile-1"
      defaultModelId="model-1"
      modelIds={["model-1"]}
      capabilities={[capability]}
      requestProtocol="responses"
      parameterConfig={{
        temperature_supported: false,
        temperature_min: 0,
        temperature_max: 2,
        temperature_step: 0.1,
        reasoning_levels: [],
        reasoning_levels_by_protocol: {
          responses: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
        },
      }}
      onCapabilitySaved={vi.fn()}
      onSaved={vi.fn().mockResolvedValue(undefined)}
    />);

    await screen.findByLabelText(/Reasoning level/);
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      model_id: "model-1",
      reasoning_level: null,
      reasoning_level_exclusions: [],
      request_protocol: "responses",
    })));
  });

  it("filters model levels, inherits newly added provider levels, and can add a removed level back", async () => {
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    const onSaved = vi.fn().mockResolvedValue(undefined);
    const baseProps = {
      profileId: "profile-1",
      defaultModelId: "model-1",
      modelIds: ["model-1"],
      capabilities: [{ ...capability, reasoning_level: null, reasoning_level_exclusions: ["high"] }],
      onCapabilitySaved: vi.fn(),
      onSaved,
    };
    const parameterConfig = {
      temperature_supported: true,
      temperature_min: 0,
      temperature_max: 1,
      temperature_step: 0.1,
      reasoning_levels: [
        { id: "low", label: "Low", parameters: { reasoning_effort: "low" } },
        { id: "high", label: "High", parameters: { reasoning_effort: "high" } },
      ],
    };
    const { rerender, container } = render(<ModelCapabilityEditor {...baseProps} parameterConfig={parameterConfig} />);

    const levelSelect = await screen.findByLabelText(/Reasoning level/);
    expect(levelSelect.querySelectorAll("option")).toHaveLength(2);
    expect(levelSelect.querySelector("option[value='high']")).not.toBeInTheDocument();
    expect(container.querySelector(".model-reasoning-level-list")?.querySelectorAll("[role='listitem']")).toHaveLength(1);
    expect(container.querySelector(".model-reasoning-level-item span")).toHaveTextContent("Low");
    expect(container.querySelector(".model-reasoning-level-list")?.textContent).not.toContain("High");

    rerender(<ModelCapabilityEditor {...baseProps} parameterConfig={{
      ...parameterConfig,
      reasoning_levels: [...parameterConfig.reasoning_levels, { id: "max", label: "Max", parameters: { reasoning_effort: "max" } }],
    }} />);

    expect(await screen.findByRole("option", { name: "Max" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Add a provider level"), { target: { value: "high" } });
    const addLevelButton = screen.getByRole("button", { name: "Add level" });
    expect(addLevelButton).toHaveAttribute("title", "Add level");
    expect(addLevelButton.querySelector("svg")).toBeInTheDocument();
    expect(addLevelButton).not.toHaveTextContent("Add level");
    fireEvent.click(addLevelButton);
    expect(screen.getByRole("option", { name: "High" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));
    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", expect.objectContaining({
      reasoning_level_exclusions: [],
    })));
  });

  it("loads each model's capability independently", async () => {
    const nextCapability: ModelCapability = {
      model_id: "model-2",
      context_window: null,
      vision_input: false,
      source: "unknown",
      vision_state: "unknown",
    };
    render(<ModelCapabilityEditor profileId="profile-1" defaultModelId="model-1" modelIds={["model-1", "model-2"]} capabilities={[capability, nextCapability]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    expect(await screen.findByRole("radio", { name: "Supported" })).toBeChecked();
    fireEvent.change(screen.getByLabelText("Select model"), { target: { value: "model-2" } });

    await waitFor(() => {
      expect(screen.getByLabelText(/Context window \(tokens\)/)).toHaveValue(null);
      // An unjudged model shows the third state instead of reading as text-only.
      expect(screen.getByRole("radio", { name: "Unknown" })).toBeChecked();
      expect(screen.queryByLabelText(/Local output reserve/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Provider max output/i)).not.toBeInTheDocument();
    });
  });

  it.each(["model", "profile", "round-trip", "refresh", "unmount"])("ignores an Auto response after a %s change", async (change) => {
    let resolve!: (value: ModelCapability) => void;
    vi.spyOn(api, "autoModelCapability").mockReturnValue(new Promise((done) => { resolve = done; }));
    const save = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    const onCapabilitySaved = vi.fn();
    const onSaved = vi.fn().mockResolvedValue(undefined);
    const nextCapability: ModelCapability = { ...capability, model_id: "model-2", context_window: 2000, vision_state: "unsupported", vision_input: false };
    const props = { profileId: "profile-1", defaultModelId: "model-1", modelIds: ["model-1", "model-2"], capabilities: [capability, nextCapability], onCapabilitySaved, onSaved };
    const { rerender, unmount } = render(<ModelCapabilityEditor {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));

    if (change === "model" || change === "round-trip") {
      fireEvent.change(screen.getByLabelText("Select model"), { target: { value: "model-2" } });
      if (change === "round-trip") fireEvent.change(screen.getByLabelText("Select model"), { target: { value: "model-1" } });
    } else if (change === "profile") {
      rerender(<ModelCapabilityEditor {...props} profileId="profile-2" capabilities={[{ ...nextCapability, model_id: "model-1" }]} />);
    } else if (change === "refresh") {
      rerender(<ModelCapabilityEditor {...props} syncToken={1} />);
    } else {
      unmount();
    }
    await act(async () => resolve({ ...capability, context_window: 9999 }));

    expect(onCapabilitySaved).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
    if (change === "unmount") return;
    const nextSelected = change === "model" || change === "profile";
    expect(screen.getByLabelText(/Context window \(tokens\)/)).toHaveValue(nextSelected ? 2000 : 32768);
    expect(screen.getByRole("radio", { name: nextSelected ? "Not supported" : "Supported" })).toBeChecked();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(change === "profile" ? "profile-2" : "profile-1", {
      model_id: change === "model" ? "model-2" : "model-1",
      temperature: null,
      reasoning_level: null,
      reasoning_level_exclusions: [],
    }));
  });

  it("does not let an old Auto failure clear a newer request's pending state", async () => {
    let rejectOld!: (reason: Error) => void;
    let resolveNew!: (value: ModelCapability) => void;
    const auto = vi.spyOn(api, "autoModelCapability")
      .mockReturnValueOnce(new Promise((_, reject) => { rejectOld = reject; }))
      .mockReturnValueOnce(new Promise((resolve) => { resolveNew = resolve; }));
    const onCapabilitySaved = vi.fn();
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<ModelCapabilityEditor profileId="profile-1" defaultModelId="model-1" modelIds={["model-1", "model-2"]} capabilities={[capability]} onCapabilitySaved={onCapabilitySaved} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));
    fireEvent.change(screen.getByLabelText("Select model"), { target: { value: "model-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Auto-detect and save maximum context window and vision support" }));
    expect(auto).toHaveBeenCalledTimes(2);
    await act(async () => rejectOld(new Error("Old request failed")));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save model capability" })).toBeDisabled();
    const restored = { ...capability, model_id: "model-2", context_window: 9999 };
    await act(async () => resolveNew(restored));
    expect(screen.getByLabelText(/Context window \(tokens\)/)).toHaveValue(9999);
    expect(onCapabilitySaved).toHaveBeenCalledExactlyOnceWith(restored);
    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Save model capability" })).toBeEnabled();
  });

  it("says which state is in force while the model stays unjudged", async () => {
    render(<ModelCapabilityEditor profileId="profile-1" defaultModelId="model-2" modelIds={["model-2"]} capabilities={[capability, { model_id: "model-2", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" }]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    // Icon-only segments still name the state they set, and the note repeats it.
    const unjudged = await screen.findByRole("radio", { name: "Unknown" });
    expect(unjudged.getAttribute("title")).toContain("treated as text-only");
    expect(unjudged.querySelector("svg")).toBeInTheDocument();
    expect(screen.getByText(/^Unknown: /)).toBeInTheDocument();
  });
});
