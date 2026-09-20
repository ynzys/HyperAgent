import { describe, expect, it } from "vitest";
import { canRecognizeImages } from "../vision-state";

describe("canRecognizeImages", () => {
  it("recognizes images only when the model itself takes them", () => {
    expect(canRecognizeImages("supported")).toBe(true);
  });

  it("treats unknown and unsupported alike as not recognized", () => {
    expect(canRecognizeImages("unsupported")).toBe(false);
    expect(canRecognizeImages("unknown")).toBe(false);
  });
});
