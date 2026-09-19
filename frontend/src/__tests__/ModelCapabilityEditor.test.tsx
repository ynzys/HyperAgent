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

  it("saves the selected model's context window and visual-input capability", async () => {
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-1" modelIds={["model-1"]} capabilities={[capability]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    fireEvent.change(await screen.findByLabelText(/Context window \(tokens\)/), { target: { value: "65536" } });
    fireEvent.click(screen.getByRole("radio", { name: "Not supported" }));
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", {
      model_id: "model-1",
      context_window: 65536,
      vision_state: "unsupported",
    }));
  });

  it("loads each model's capability independently", async () => {
    const nextCapability: ModelCapability = {
      model_id: "model-2",
      context_window: null,
      vision_input: false,
      source: "unknown",
      vision_state: "unknown",
    };
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-1" modelIds={["model-1", "model-2"]} capabilities={[capability, nextCapability]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    expect(await screen.findByRole("radio", { name: "Supported" })).toBeChecked();
    fireEvent.change(screen.getByLabelText("Capability model"), { target: { value: "model-2" } });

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
    const props = { profileId: "profile-1", profileName: "Local model", defaultModelId: "model-1", modelIds: ["model-1", "model-2"], capabilities: [capability, nextCapability], onCapabilitySaved, onSaved };
    const { rerender, unmount } = render(<ModelCapabilityEditor {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    if (change === "model" || change === "round-trip") {
      fireEvent.change(screen.getByLabelText("Capability model"), { target: { value: "model-2" } });
      if (change === "round-trip") fireEvent.change(screen.getByLabelText("Capability model"), { target: { value: "model-1" } });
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
      context_window: nextSelected ? 2000 : 32768,
      vision_state: nextSelected ? "unsupported" : "supported",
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
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-1" modelIds={["model-1", "model-2"]} capabilities={[capability]} onCapabilitySaved={onCapabilitySaved} onSaved={onSaved} />);
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));
    fireEvent.change(screen.getByLabelText("Capability model"), { target: { value: "model-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));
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
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-2" modelIds={["model-2"]} capabilities={[capability, { model_id: "model-2", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" }]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    // Icon-only segments still name the state they set, and the note repeats it.
    const unjudged = await screen.findByRole("radio", { name: "Unknown" });
    expect(unjudged.getAttribute("title")).toContain("treated as text-only");
    expect(unjudged.querySelector("svg")).toBeInTheDocument();
    expect(screen.getByText(/^Unknown: /)).toBeInTheDocument();
  });
});
