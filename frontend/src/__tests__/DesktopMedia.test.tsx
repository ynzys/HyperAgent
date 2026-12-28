import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { ResourceContentView } from "../preview/ResourceContentView";
import { resourceKind } from "../preview/resource-types";

vi.mock("@tauri-apps/api/core", () => ({
  isTauri: () => true,
  invoke: vi.fn(async () => undefined),
  convertFileSrc: vi.fn(() => "http://hamedia.localhost/handle"),
}));
vi.mock("../i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));

const handle = { token: "handle", small: false, mime: "video/mp4" };

function preview(active = true, name = "clip.mp4") {
  return <ResourceContentView
    projectId="project"
    projectRoot={active ? "C:/workspace" : undefined}
    active={active}
    tab={{ id: name, kind: "file", source: "project", path: name, name }}
    content="" loading={false} editing={false} error={null}
    onContentChange={vi.fn()} onOpenExternal={vi.fn()}
  />;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe("desktop media preview", () => {
  it("recognizes the additional formats allowed in attachments", () => {
    for (const ext of ["OGA", "opus", "weba"]) expect(resourceKind("clip." + ext)).toBe("audio");
    for (const ext of ["MPEG", "mpg"]) expect(resourceKind("clip." + ext)).toBe("video");
  });

  it("preloads the first frame and clears the metadata status without waiting for playback", async () => {
    vi.mocked(invoke).mockResolvedValueOnce(handle);
    const view = render(preview());
    await waitFor(() => expect(view.container.querySelector("video")).toHaveAttribute("src", "http://hamedia.localhost/handle"));
    const video = view.container.querySelector("video")!;
    expect(video.preload).toBe("auto");
    expect(view.getByRole("status")).toHaveTextContent("preview.videoLoading");
    Object.defineProperty(video, "duration", { value: 20, configurable: true });
    fireEvent.loadedMetadata(video);
    expect(view.queryByRole("status")).toBeNull();
    expect(video.currentTime).toBe(0.001);
  });

  it("retries the native source after a temporary failure and a tab switch", async () => {
    vi.mocked(invoke).mockRejectedValueOnce(new Error("Empty media file")).mockResolvedValueOnce(handle);
    const view = render(preview());
    await waitFor(() => expect(view.container.querySelector("video")).toHaveAttribute("src", api.resourcePreviewUrl("project", "clip.mp4")));
    view.rerender(preview(false));
    expect(view.container.querySelector("video")).toBeNull();
    view.rerender(preview());
    await waitFor(() => expect(view.container.querySelector("video")).toHaveAttribute("src", "http://hamedia.localhost/handle"));
  });

  it("retains position and playback intent when switching sources, then releases the paused fallback", async () => {
    vi.mocked(invoke).mockResolvedValueOnce(handle);
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const view = render(preview());
    await waitFor(() => expect(view.container.querySelector("video")).toHaveAttribute("src", "http://hamedia.localhost/handle"));
    const native = view.container.querySelector("video")!;
    native.currentTime = 12;
    native.muted = true;
    fireEvent.play(native);
    fireEvent.error(native);
    const fallback = view.container.querySelector("video")!;
    Object.defineProperty(fallback, "duration", { value: 20 });
    fireEvent.loadedMetadata(fallback);
    expect(fallback.currentTime).toBe(12);
    expect(fallback.muted).toBe(true);
    expect(play).toHaveBeenCalledOnce();
    view.rerender(preview(false));
    expect(view.container.querySelector("video")).toBe(fallback);
    fireEvent.pause(fallback);
    expect(view.container.querySelector("video")).toBeNull();
  });

  it("times out a pending native open and closes a late handle without replacing HTTP", async () => {
    vi.useFakeTimers();
    try {
      let finish!: (value: typeof handle) => void;
      vi.mocked(invoke).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
      const view = render(preview());
      await act(async () => { await vi.advanceTimersByTimeAsync(8001); });
      const fallback = view.container.querySelector("video")!;
      expect(fallback).toHaveAttribute("src", api.resourcePreviewUrl("project", "clip.mp4"));
      await act(async () => finish(handle));
      expect(invoke).toHaveBeenCalledWith("close_media", { token: "handle" });
      expect(view.container.querySelector("video")).toBe(fallback);
    } finally {
      vi.useRealTimers();
    }
  });

  it("reads small audio once and releases its object URL when hidden", async () => {
    vi.mocked(invoke).mockResolvedValueOnce({ ...handle, small: true, mime: "audio/mpeg" })
      .mockResolvedValueOnce(new ArrayBuffer(12));
    const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:clip");
    const revoke = vi.spyOn(URL, "revokeObjectURL");
    const view = render(preview(false, "clip.mp3"));
    expect(invoke).not.toHaveBeenCalled();
    view.rerender(preview(true, "clip.mp3"));
    await waitFor(() => expect(view.container.querySelector("audio")).toHaveAttribute("src", "blob:clip"));
    expect(invoke).toHaveBeenCalledWith("open_media", { source: { kind: "project", root: "C:/workspace", path: "clip.mp3" } });
    expect(invoke).toHaveBeenCalledWith("read_small_media", { token: "handle" });
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ type: "audio/mpeg", size: 12 }));
    view.rerender(preview(false, "clip.mp3"));
    expect(revoke).toHaveBeenCalledWith("blob:clip");
    expect(invoke).toHaveBeenCalledTimes(2);
  });

  it("keeps playing in the background and closes the range handle on pause", async () => {
    vi.mocked(invoke).mockResolvedValueOnce(handle);
    const view = render(preview());
    await waitFor(() => expect(view.container.querySelector("video")).toHaveAttribute("src", "http://hamedia.localhost/handle"));
    expect(convertFileSrc).toHaveBeenCalledWith("handle", "hamedia");
    const video = view.container.querySelector("video")!;
    fireEvent.play(video);
    view.rerender(preview(false));
    expect(view.container.querySelector("video")).toBe(video);
    expect(invoke).toHaveBeenCalledTimes(1);
    fireEvent.pause(video);
    expect(invoke).toHaveBeenCalledWith("close_media", { token: "handle" });
    expect(view.container.querySelector("video")).toBeNull();
  });

  it("releases a handle returned after the tab closed", async () => {
    let finish!: (value: typeof handle) => void;
    vi.mocked(invoke).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const view = render(preview());
    view.unmount();
    await act(async () => finish(handle));
    expect(invoke).toHaveBeenCalledWith("close_media", { token: "handle" });
    expect(convertFileSrc).not.toHaveBeenCalled();
  });

  it("falls back once when the native player fails and then reports a decode error", async () => {
    vi.mocked(invoke).mockResolvedValueOnce(handle);
    const view = render(preview());
    await waitFor(() => expect(view.container.querySelector("video")).toHaveAttribute("src", "http://hamedia.localhost/handle"));
    fireEvent.error(view.container.querySelector("video")!);
    expect(invoke).toHaveBeenCalledWith("close_media", { token: "handle" });
    const fallback = view.container.querySelector("video")!;
    expect(fallback).toHaveAttribute("src", api.resourcePreviewUrl("project", "clip.mp4"));
    fireEvent.error(fallback);
    expect(view.getByRole("alert")).toHaveTextContent("preview.videoDecodeUnavailable");
  });
});
