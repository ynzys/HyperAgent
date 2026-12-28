import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { ResourceContentView } from "../preview/ResourceContentView";
import type { ResourceTab } from "../preview/resource-types";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(), isTauri: () => false }));
vi.mock("@tauri-apps/api/event", () => ({ listen: vi.fn() }));
vi.mock("../i18n", () => ({ useI18n: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderMedia(tab: ResourceTab, blobUrl?: string) {
  return render(
    <ResourceContentView
      projectId="project-1"
      tab={tab}
      blobUrl={blobUrl}
      content=""
      loading={false}
      error={null}
      editing={false}
      onContentChange={() => undefined}
      onOpenExternal={() => undefined}
    />,
  );
}

function renderAudio(tab: ResourceTab, blobUrl?: string) {
  return renderMedia(tab, blobUrl).container.querySelector("audio")?.getAttribute("src");
}

describe("ResourceContentView media URLs", () => {
  it("uses the isolated preview origin for project media", () => {
    vi.spyOn(api, "resourcePreviewUrl").mockReturnValue("http://localhost:8865/projects/project-1/resources/preview/audio.mp3");

    expect(renderAudio({ id: "audio.mp3", kind: "file", path: "audio.mp3", name: "audio.mp3", source: "project" }))
      .toBe("http://localhost:8865/projects/project-1/resources/preview/audio.mp3");
    expect(api.resourcePreviewUrl).toHaveBeenCalledWith("project-1", "audio.mp3");
  });

  it("uses the isolated preview origin for local media", () => {
    vi.spyOn(api, "localPreviewUrl").mockReturnValue("http://localhost:8865/local-preview/preview/audio.mp3");

    expect(renderAudio({ id: "audio.mp3", kind: "file", path: "C:/media/audio.mp3", name: "audio.mp3", source: "local" }))
      .toBe("http://localhost:8865/local-preview/preview/audio.mp3");
    expect(api.localPreviewUrl).toHaveBeenCalledWith("C:/media/audio.mp3");
  });

  it("preserves a supplied mobile blob URL", () => {
    expect(renderAudio({ id: "audio.mp3", kind: "file", path: "audio.mp3", name: "audio.mp3", source: "project" }, "blob:mobile-audio"))
      .toBe("blob:mobile-audio");
  });

  it("preserves an attachment preview URL", () => {
    expect(renderAudio({ id: "audio.mp3", kind: "file", path: "audio.mp3", name: "audio.mp3", source: "attachment", previewUrl: "blob:attachment-audio" }))
      .toBe("blob:attachment-audio");
  });

  it("clears the video metadata status on loadedmetadata before canplay", () => {
    const view = renderMedia({ id: "video.mp4", kind: "file", source: "project", path: "video.mp4", name: "video.mp4" });
    const video = view.container.querySelector("video")!;
    expect(video.preload).toBe("metadata");
    expect(view.getByRole("status")).toHaveTextContent("preview.videoLoading");
    fireEvent.loadedMetadata(video);
    expect(view.queryByRole("status")).toBeNull();
  });
});
