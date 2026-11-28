import { describe, expect, it, vi } from "vitest";
import { localizeNetworkError } from "../network-error";

describe("localizeNetworkError", () => {
  it.each([
    "Failed to fetch",
    "Load failed",
    "NetworkError when attempting to fetch resource.",
  ])("localizes the browser transport error %s", (message) => {
    const translate = vi.fn(() => "网络请求失败");
    expect(localizeNetworkError(message, translate)).toBe("网络请求失败");
    expect(translate).toHaveBeenCalledOnce();
  });

  it("preserves details from other errors", () => {
    const translate = vi.fn(() => "网络请求失败");
    expect(localizeNetworkError("SDK request failed (429)", translate)).toBe("SDK request failed (429)");
    expect(translate).not.toHaveBeenCalled();
  });
});
