import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MessageAttachments } from "../MessageAttachments";
import { I18nProvider } from "../i18n";
import { LOCALE_STORAGE_KEY } from "../i18n/locale-resolver";
import { api, type MessageAttachment } from "../api";
import { viteEnvName } from "../product";

const video: MessageAttachment = {
  id: "video-1",
  original_name: "mmexport1771256679458.mp4",
  media_type: "video/mp4",
  byte_size: 15_900_000,
  width: null,
  height: null,
  created_at: "2026-11-17T08:48:00Z",
};

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(window, "confirm");
});

describe("message media attachments", () => {
  it("downloads iOS video through the native bridge before mounting the player", async () => {
    vi.stubEnv(viteEnvName("IOS_APP"), "true");
    const dispose = vi.fn().mockResolvedValue(undefined);
    let finish!: (result: Awaited<ReturnType<typeof api.downloadBinaryFile>>) => void;
    const download = vi.spyOn(api, "downloadBinaryFile").mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    const { unmount } = render(<I18nProvider><MessageAttachments attachments={[video]} /></I18nProvider>);

    expect(await screen.findByRole("status")).toBeInTheDocument();
    expect(document.querySelector("video")).toBeNull();
    expect(download).toHaveBeenCalledWith(
      api.attachmentBlobUrl(video.id),
      video.original_name,
      expect.any(AbortSignal),
    );

    await act(async () => finish({ uri: "file:///video.mp4", previewUrl: "capacitor://localhost/_capacitor_file_/video.mp4", dispose }));
    const player = await screen.findByLabelText(video.original_name);
    expect(player).toHaveAttribute("src", "capacitor://localhost/_capacitor_file_/video.mp4");
    expect(player.getAttribute("src")).not.toBe(api.attachmentBlobUrl(video.id));

    unmount();
    await waitFor(() => expect(dispose).toHaveBeenCalledOnce());
  });

  it("keeps Android and Web media on their existing attachment URL", () => {
    const download = vi.spyOn(api, "downloadBinaryFile");
    render(<I18nProvider><MessageAttachments attachments={[video]} /></I18nProvider>);
    expect(document.querySelector("video")).toHaveAttribute("src", api.attachmentBlobUrl(video.id));
    expect(download).not.toHaveBeenCalled();
  });

  it("reports an iOS native download failure instead of showing a broken player", async () => {
    vi.stubEnv(viteEnvName("IOS_APP"), "true");
    vi.spyOn(api, "downloadBinaryFile").mockRejectedValue(new Error("network"));
    render(<I18nProvider><MessageAttachments attachments={[video]} /></I18nProvider>);
    expect(await screen.findByRole("alert")).toHaveTextContent(video.original_name);
    expect(document.querySelector("video")).toBeNull();
  });

  it("deletes a sent attachment from the conversation after confirmation", async () => {
    const remove = vi.spyOn(api, "deleteAttachment").mockResolvedValue({ ok: true });
    render(<I18nProvider><MessageAttachments attachments={[video]} conversationId="conversation-1" /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: "删除附件 mmexport1771256679458.mp4" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("mmexport1771256679458.mp4");
    expect(remove).not.toHaveBeenCalled();
    await act(async () => screen.getByRole("button", { name: /^删除$/ }).click());

    expect(remove).toHaveBeenCalledWith("conversation-1", video.id);
    expect(document.querySelector("video")).toBeNull();
  });

  it("keeps a sent attachment visible when its deletion fails", async () => {
    vi.spyOn(api, "deleteAttachment").mockRejectedValue(new Error("network"));
    render(<I18nProvider><MessageAttachments attachments={[video]} conversationId="conversation-1" /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: "删除附件 mmexport1771256679458.mp4" }));
    await act(async () => screen.getByRole("button", { name: /^删除$/ }).click());

    expect(await screen.findByRole("alert")).toHaveTextContent("删除附件失败");
    expect(document.querySelector("video")).toBeInTheDocument();
  });
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN"));
