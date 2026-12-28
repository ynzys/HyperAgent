import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Detail, type MessageAttachment } from "../api";
import { viteEnvName } from "../product";
import { ConversationAttachments, conversationAttachmentEntries, locateAttachmentMessage } from "../ConversationAttachments";
import { LOCALE_STORAGE_KEY } from '../i18n/locale-resolver';
import { I18nProvider } from "../i18n";

const attachment: MessageAttachment = { id: "a1", original_name: "photo.png", media_type: "image/png", byte_size: 1024, width: 10, height: 10, created_at: "2026-11-08T01:00:00Z" };
const detail = { conversation: { id: "c1" }, messages: [{ id: "m1", attachments: [attachment] }], runs: [], approvals: [], artifacts: [] } as unknown as Detail;
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.restoreAllMocks(); Reflect.deleteProperty(window, "confirm"); localStorage.clear(); });

describe("conversation attachments", () => {
  it("loads iOS thumbnails and previews through native binary requests", async () => {
    vi.stubEnv(viteEnvName("IOS_APP"), "true");
    const fetchBlob = vi.spyOn(api, "fetchBinaryUrl").mockResolvedValue(new Blob(["image"], { type: "image/png" }));
    vi.spyOn(URL, "createObjectURL").mockReturnValueOnce("blob:thumbnail").mockReturnValueOnce("blob:preview");
    const revoke = vi.spyOn(URL, "revokeObjectURL");
    const { unmount } = render(<I18nProvider><ConversationAttachments detail={detail} onClose={vi.fn()} onLocate={vi.fn()} /></I18nProvider>);
    await waitFor(() => expect(document.querySelector(".conversation-attachment-thumbnail")).toHaveAttribute("src", "blob:thumbnail"));
    fireEvent.click(screen.getByRole("button", { name: "预览photo.png" }));
    expect(await screen.findByRole("img", { name: "photo.png" })).toHaveAttribute("src", "blob:preview");
    expect(fetchBlob.mock.calls).toEqual([[api.attachmentBlobUrl(attachment.id)], [api.attachmentBlobUrl(attachment.id)]]);
    expect(revoke).toHaveBeenCalledWith("blob:thumbnail");
    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:preview");
  });

  it("shows image thumbnails and keeps the preview action available when a thumbnail fails", () => {
    render(<I18nProvider><ConversationAttachments detail={detail} onClose={vi.fn()} onLocate={vi.fn()} /></I18nProvider>);
    const thumbnail = document.querySelector<HTMLImageElement>(".conversation-attachment-thumbnail")!;
    expect(thumbnail).toHaveAttribute("loading", "lazy");
    expect(thumbnail).toHaveAttribute("alt", "");
    fireEvent.error(thumbnail);
    expect(document.querySelector(".conversation-attachment-thumbnail")).toBeNull();
    expect(document.querySelector(".conversation-attachment-thumbnail-placeholder")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "预览photo.png" }));
    expect(screen.getByRole("img", { name: "photo.png" })).toBeInTheDocument();
  });

  it("navigates in list order, stops at both ends and locates the selected attachment's message", () => {
    const older = { ...attachment, id: "a2", original_name: "older.png", created_at: "2026-11-07T01:00:00Z" };
    const locate = vi.fn();
    render(<I18nProvider><ConversationAttachments detail={{ ...detail, messages: [...detail.messages, { ...detail.messages[0], id: "m2", attachments: [older] }] }} onClose={vi.fn()} onLocate={locate} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: "预览photo.png" }));
    expect(screen.getByRole("button", { name: "上一个附件" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("1 / 2");
    fireEvent.error(screen.getByRole("img"));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下一个附件" }));
    expect(screen.getByRole("heading", { name: "older.png" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "older.png" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("2 / 2");
    expect(screen.getByRole("button", { name: "下一个附件" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "定位原消息" }));
    expect(locate).toHaveBeenCalledWith("m2");
    fireEvent.click(screen.getByRole("button", { name: "上一个附件" }));
    expect(screen.getByRole("heading", { name: "photo.png" })).toBeInTheDocument();
  });

  it("collects only attached messages, deduplicates IDs and sorts newest first", () => {
    const newer = { ...attachment, id: "a2", original_name: "new.png", created_at: "2026-11-08T02:00:00Z" };
    expect(conversationAttachmentEntries({ ...detail, messages: [...detail.messages, { ...detail.messages[0], id: "m2", attachments: [attachment, newer] }] }).map((entry) => [entry.attachment.id, entry.messageId])).toEqual([["a2", "m2"], ["a1", "m1"]]);
  });

  it("shows metadata, previews images and locates the source message", () => {
    const locate = vi.fn();
    render(<I18nProvider><ConversationAttachments detail={detail} onClose={vi.fn()} onLocate={locate} /></I18nProvider>);
    expect(screen.getByText(/image\/png · 1.0 KB/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^预览/ }));
    expect(screen.getByRole("img", { name: "photo.png" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "上一个附件" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "下一个附件" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "定位原消息" }));
    expect(locate).toHaveBeenCalledWith("m1");
    fireEvent.click(screen.getByRole("button", { name: "返回附件列表" }));
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("deletes a sent attachment from the conversation list", async () => {
    const remove = vi.spyOn(api, "deleteAttachment").mockResolvedValue({ ok: true });
    const onDeleted = vi.fn();
    render(<I18nProvider><ConversationAttachments detail={detail} onClose={vi.fn()} onLocate={vi.fn()} onDeleted={onDeleted} /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: "删除附件 photo.png" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("photo.png");
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^删除$/ }));

    await waitFor(() => {
      expect(remove).toHaveBeenCalledWith("c1", attachment.id);
      expect(onDeleted).toHaveBeenCalledWith(attachment.id);
      expect(screen.getByRole("status")).toHaveTextContent("暂无附件");
    });
  });

  it("saves an attachment to the current project root", async () => {
    const copy = vi.spyOn(api, "copyAttachmentToProject").mockResolvedValue({ path: "photo.png", revision: "1:11" });
    const onSavedToProject = vi.fn();
    render(<I18nProvider><ConversationAttachments detail={{ ...detail, conversation: { ...detail.conversation, project_id: "project-1" } }} onClose={vi.fn()} onLocate={vi.fn()} onSavedToProject={onSavedToProject} /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: "保存附件 photo.png 到当前工程" }));

    await waitFor(() => expect(copy).toHaveBeenCalledWith("project-1", "c1", attachment.id, "photo.png", "image/png"));
    expect(onSavedToProject).toHaveBeenCalledWith("photo.png");
    expect(screen.getByRole("status")).toHaveTextContent("已保存到当前工程根目录");
  });

  it("shows empty state and clears selection on a conversation key change", () => {
    const { rerender } = render(<I18nProvider><ConversationAttachments key="c1" detail={detail} onClose={vi.fn()} onLocate={vi.fn()} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: /^预览/ }));
    rerender(<I18nProvider><ConversationAttachments key="c2" detail={{ ...detail, conversation: { ...detail.conversation, id: "c2" }, messages: [] }} onClose={vi.fn()} onLocate={vi.fn()} /></I18nProvider>);
    expect(screen.getByRole("status")).toHaveTextContent("暂无附件");
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("reads text with credentials as plain content and reports missing blobs", async () => {
    const textDetail = { ...detail, messages: [{ ...detail.messages[0], attachments: [{ ...attachment, original_name: "notes.html", media_type: "text/html" }] }] };
    const fetch = vi.fn().mockResolvedValue(new Response("<b>plain</b>"));
    vi.stubGlobal("fetch", fetch);
    const { unmount } = render(<I18nProvider><ConversationAttachments detail={textDetail} onClose={vi.fn()} onLocate={vi.fn()} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: /^预览/ }));
    expect(await screen.findByText("<b>plain</b>")).toBeInTheDocument();
    expect(document.querySelector(".conversation-attachment-preview b")).toBeNull();
    expect(fetch).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ credentials: "include", signal: expect.any(AbortSignal) }));
    unmount();
    fetch.mockResolvedValue(new Response("", { status: 404 }));
    render(<I18nProvider><ConversationAttachments detail={textDetail} onClose={vi.fn()} onLocate={vi.fn()} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: /^预览/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("notes.html");
  });

  it("locates within the given transcript without interpreting message IDs as selectors", () => {
    const container = document.createElement("div");
    const row = document.createElement("article");
    row.tabIndex = -1; row.dataset.messageId = 'message["1"]';
    const scroll = vi.fn(); row.scrollIntoView = scroll;
    container.append(row); document.body.append(container);
    expect(locateAttachmentMessage(container, row.dataset.messageId)).toBe(true);
    expect(document.activeElement).toBe(row);
    expect(scroll).toHaveBeenCalledWith({ block: "center", behavior: "instant" });
    expect(locateAttachmentMessage(container, "missing")).toBe(false);
    container.remove();
  });
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));
