import { invoke } from "@tauri-apps/api/core";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MessageAttachments } from "../MessageAttachments";
import { api, type MessageAttachment } from "../api";

vi.mock("@tauri-apps/api/core", () => ({
  isTauri: () => true,
  invoke: vi.fn(async () => undefined),
  convertFileSrc: (token: string) => `http://hamedia.localhost/${token}`,
}));
vi.mock("../i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));

const video: MessageAttachment = {
  id: "clip", original_name: "clip.mp4", media_type: "video/mp4",
  byte_size: 9_000_000, width: null, height: null, created_at: "2026-12-01T00:00:00Z",
};

let setVisible: (visible: boolean) => void;

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
      setVisible = (isIntersecting) => act(() => callback([{ isIntersecting }]));
    }
    observe() {}
    disconnect() {}
  });
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

it("opens chat audio on demand and retries via HTTP only once if native reading fails", async () => {
  vi.mocked(invoke).mockRejectedValueOnce(new Error("unavailable"));
  const audio = { ...video, original_name: "clip.mp3", media_type: "audio/mpeg" };
  render(<MessageAttachments attachments={[audio]} />);
  setVisible(true);
  expect(invoke).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "chat.playAudioAttachment" }));
  await waitFor(() => expect(screen.getByLabelText(audio.original_name)).toHaveAttribute("src", api.attachmentBlobUrl(audio.id)));
  const player = screen.getByLabelText(audio.original_name);
  expect(player).toHaveAttribute("autoplay");
  fireEvent.error(player);
  expect(screen.getByRole("alert")).toBeInTheDocument();
  expect(invoke).toHaveBeenCalledOnce();
});

it("keeps audio controls when pausing after scrolling away and back", async () => {
  vi.mocked(invoke).mockResolvedValueOnce({ token: "audio", small: false, mime: "audio/mpeg" });
  const audio = { ...video, original_name: "clip.mp3", media_type: "audio/mpeg" };
  render(<MessageAttachments attachments={[audio]} />);
  setVisible(true);
  fireEvent.click(screen.getByRole("button", { name: "chat.playAudioAttachment" }));
  await waitFor(() => expect(screen.getByLabelText(audio.original_name)).toHaveAttribute("src", "http://hamedia.localhost/audio"));
  const player = screen.getByLabelText(audio.original_name);
  fireEvent.play(player);
  setVisible(false);
  setVisible(true);
  fireEvent.pause(player);
  expect(screen.getByLabelText(audio.original_name)).toBe(player);
  setVisible(false);
  expect(invoke).toHaveBeenCalledWith("close_media", { token: "audio" });
  setVisible(true);
  expect(screen.queryByLabelText(audio.original_name)).toBeNull();
});

it("loads visible video only, keeps it playing offscreen and releases it on pause", async () => {
  vi.mocked(invoke).mockResolvedValueOnce({ token: "first", small: false, mime: video.media_type });
  render(<MessageAttachments attachments={[video]} />);
  expect(invoke).not.toHaveBeenCalled();
  setVisible(true);
  await waitFor(() => expect(screen.getByLabelText(video.original_name)).toHaveAttribute("src", "http://hamedia.localhost/first"));
  const player = screen.getByLabelText(video.original_name);
  fireEvent.play(player);
  setVisible(false);
  expect(screen.getByLabelText(video.original_name)).toBe(player);
  expect(invoke).toHaveBeenCalledOnce();
  fireEvent.pause(player);
  expect(invoke).toHaveBeenCalledWith("close_media", { token: "first" });
  expect(document.querySelector("video[src]")).toBeNull();
});
