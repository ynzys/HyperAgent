import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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

  it("says which state is in force while the model stays unjudged", async () => {
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-2" modelIds={["model-2"]} capabilities={[capability, { model_id: "model-2", context_window: null, vision_input: false, source: "unknown", vision_state: "unknown" }]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    // Icon-only segments still name the state they set, and the note repeats it.
    const unjudged = await screen.findByRole("radio", { name: "Unknown" });
    expect(unjudged.getAttribute("title")).toContain("treated as text-only");
    expect(unjudged.querySelector("svg")).toBeInTheDocument();
    expect(screen.getByText(/^Unknown: /)).toBeInTheDocument();
  });
});
