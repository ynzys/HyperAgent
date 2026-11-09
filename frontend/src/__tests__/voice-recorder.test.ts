import { afterEach, describe, expect, it, vi } from "vitest";

const native = vi.hoisted(() => ({ start: vi.fn(), stop: vi.fn() }));
vi.mock("@capacitor/core", () => ({
  Capacitor: { isNativePlatform: () => true, getPlatform: () => "android" },
  registerPlugin: () => native,
}));
import { startVoiceRecording } from "../voice-recorder";

describe("Android voice recording", () => {
  afterEach(() => vi.clearAllMocks());

  it("uses the native recorder without browser mediaDevices and returns an audio file", async () => {
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: undefined });
    native.start.mockResolvedValue(undefined);
    native.stop.mockResolvedValue({ base64: btoa("recorded-audio"), mimeType: "audio/mp4" });
    const recording = await startVoiceRecording();
    const file = await recording.stop(false);
    expect(native.start).toHaveBeenCalledTimes(1);
    expect(native.stop).toHaveBeenCalledWith({ cancel: false });
    expect(file?.name).toMatch(/^voice-\d+\.m4a$/);
    expect(file?.type).toBe("audio/mp4");
    expect(file?.size).toBe(14);
  });

  it("discards native audio on cancellation", async () => {
    native.start.mockResolvedValue(undefined);
    native.stop.mockResolvedValue({});
    const recording = await startVoiceRecording();
    expect(await recording.stop(true)).toBeNull();
    expect(native.stop).toHaveBeenCalledWith({ cancel: true });
  });

  it("propagates permission rejection without falling back to browser recording", async () => {
    native.start.mockRejectedValue(new Error("Microphone permission denied"));
    await expect(startVoiceRecording()).rejects.toThrow("Microphone permission denied");
    expect(native.stop).not.toHaveBeenCalled();
  });
});
