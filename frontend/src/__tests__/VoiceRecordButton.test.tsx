import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import { VoiceRecordButton } from "../VoiceRecordButton";

class MediaRecorderMock {
  static isTypeSupported = () => true;
  state = "inactive";
  mimeType = "audio/webm;codecs=opus";
  ondataavailable?: (event: { data: Blob }) => void;
  onstop?: () => void;
  onerror?: () => void;
  start() { this.state = "recording"; }
  stop() {
    this.ondataavailable?.({ data: new Blob(["voice"], { type: this.mimeType }) });
    this.state = "inactive";
    this.onstop?.();
  }
}

describe("VoiceRecordButton", () => {
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it("records while held and uploads the audio file on release", async () => {
    const stopTrack = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] }) } });
    vi.stubGlobal("MediaRecorder", MediaRecorderMock);
    const onFile = vi.fn();
    render(<I18nProvider><VoiceRecordButton onFile={onFile} onError={vi.fn()} /></I18nProvider>);
    const button = screen.getByRole("button", { name: "Hold to record" });

    fireEvent.pointerDown(button, { pointerId: 1, button: 0 });
    expect(await screen.findByRole("button", { name: "Recording; release to transcribe" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.pointerUp(button, { pointerId: 1 });

    await waitFor(() => expect(onFile).toHaveBeenCalledTimes(1));
    const file = onFile.mock.calls[0][0] as File;
    expect(file.name).toMatch(/^voice-\d+\.weba$/);
    expect(file.type).toContain("audio/webm");
    expect(stopTrack).toHaveBeenCalled();
  });

  it("cancels a pending microphone request without uploading when the gesture is interrupted", async () => {
    let grant!: (stream: MediaStream) => void;
    const stopTrack = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: vi.fn().mockReturnValue(new Promise<MediaStream>((resolve) => { grant = resolve; })) } });
    vi.stubGlobal("MediaRecorder", MediaRecorderMock);
    const onFile = vi.fn();
    render(<I18nProvider><VoiceRecordButton onFile={onFile} onError={vi.fn()} /></I18nProvider>);
    const button = screen.getByRole("button", { name: "Hold to record" });
    fireEvent.pointerDown(button, { pointerId: 1, button: 0 });
    fireEvent.pointerCancel(button, { pointerId: 1 });
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream));
    await waitFor(() => expect(stopTrack).toHaveBeenCalled());
    expect(onFile).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Hold to record" })).toHaveAttribute("aria-pressed", "false");
  });
});
