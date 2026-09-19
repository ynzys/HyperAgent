import { describe, expect, it } from "vitest";
import { modelCapabilityVersionKey } from "../model-capability-key";

describe("modelCapabilityVersionKey", () => {
  it("changes when the selected model capability changes", () => {
    const current = modelCapabilityVersionKey("profile-1", "model-1", {
      model_id: "model-1",
      context_window: 32768,
      vision_input: false,
      source: "manual",
      vision_state: "unsupported",
      updated_at: "2026-07-29T08:00:00Z",
    });
    const updated = modelCapabilityVersionKey("profile-1", "model-1", {
      model_id: "model-1",
      context_window: 65536,
      vision_input: true,
      source: "manual",
      vision_state: "supported",
      updated_at: "2026-07-29T08:01:00Z",
    });

    expect(updated).not.toBe(current);
  });
});
