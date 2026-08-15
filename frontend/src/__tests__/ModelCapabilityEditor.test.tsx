import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModelCapabilityEditor } from "../ModelCapabilityEditor";
import { api, type ModelCapability } from "../api";

const capability: ModelCapability = {
  model_id: "model-1",
  context_window: 32768,
  vision_input: true,
  source: "manual",
};

describe("ModelCapabilityEditor", () => {
  afterEach(() => vi.restoreAllMocks());

  it("saves the selected model's context window and visual-input capability", async () => {
    const saveModelCapability = vi.spyOn(api, "saveModelCapability").mockResolvedValue(capability);
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-1" modelIds={["model-1"]} capabilities={[capability]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    fireEvent.change(await screen.findByLabelText(/Context window \(tokens\)/), { target: { value: "65536" } });
    fireEvent.click(screen.getByRole("button", { name: "Save model capability" }));

    await waitFor(() => expect(saveModelCapability).toHaveBeenCalledWith("profile-1", {
      model_id: "model-1",
      context_window: 65536,
      vision_input: true,
    }));
  });

  it("loads each model's capability independently", async () => {
    const nextCapability: ModelCapability = {
      model_id: "model-2",
      context_window: null,
      vision_input: false,
      source: "unknown",
    };
    render(<ModelCapabilityEditor profileId="profile-1" profileName="Local model" defaultModelId="model-1" modelIds={["model-1", "model-2"]} capabilities={[capability, nextCapability]} onCapabilitySaved={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} />);

    fireEvent.change(await screen.findByLabelText("Capability model"), { target: { value: "model-2" } });

    await waitFor(() => {
      expect(screen.getByLabelText(/Context window \(tokens\)/)).toHaveValue(null);
      expect(screen.getByLabelText("Supports vision input")).not.toBeChecked();
      expect(screen.queryByLabelText(/Local output reserve/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Provider max output/i)).not.toBeInTheDocument();
    });
  });
});
