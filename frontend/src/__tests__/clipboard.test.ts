import { afterEach, describe, expect, it, vi } from "vitest";
import { writeClipboardText } from "../clipboard";

const nativeClipboard = vi.hoisted(() => ({ writeText: vi.fn() }));

vi.mock("@tauri-apps/plugin-clipboard-manager", () => nativeClipboard);

const originalIsTauri = Object.getOwnPropertyDescriptor(globalThis, "isTauri");
const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");

afterEach(() => {
  vi.clearAllMocks();
  if (originalIsTauri) Object.defineProperty(globalThis, "isTauri", originalIsTauri);
  else Reflect.deleteProperty(globalThis, "isTauri");
  if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
  else Reflect.deleteProperty(navigator, "clipboard");
});

describe("writeClipboardText", () => {
  it("uses the native Tauri clipboard in desktop builds", async () => {
    Object.defineProperty(globalThis, "isTauri", { configurable: true, value: true });
    const browserWriteText = vi.fn();
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: browserWriteText } });

    await writeClipboardText("secret");

    expect(nativeClipboard.writeText).toHaveBeenCalledWith("secret");
    expect(browserWriteText).not.toHaveBeenCalled();
  });

  it("uses the browser clipboard outside Tauri", async () => {
    Object.defineProperty(globalThis, "isTauri", { configurable: true, value: false });
    const browserWriteText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: browserWriteText } });

    await writeClipboardText("secret");

    expect(browserWriteText).toHaveBeenCalledWith("secret");
    expect(nativeClipboard.writeText).not.toHaveBeenCalled();
  });
});
