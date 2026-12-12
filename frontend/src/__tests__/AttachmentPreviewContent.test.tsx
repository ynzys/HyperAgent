import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AttachmentPreviewContent } from "../AttachmentPreviewContent";
import { LOCALE_STORAGE_KEY } from '../i18n/locale-resolver';
import { I18nProvider } from "../i18n";
import type { MessageAttachment } from "../api";

const attachment: MessageAttachment = { id: "a1", original_name: "photo.png", media_type: "image/png", byte_size: 1024, width: 600, height: 400, created_at: "2026-11-08T01:00:00Z" };
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

function loadImage() {
  const img = screen.getByRole("img");
  Object.defineProperties(img, { naturalWidth: { value: 600 }, naturalHeight: { value: 400 } });
  fireEvent.load(img);
  return img;
}

function pointer(node: Element, type: string, id: number, x: number, y: number) {
  const event = new Event(type, { bubbles: true });
  Object.defineProperties(event, { pointerId: { value: id }, button: { value: 0 }, clientX: { value: x }, clientY: { value: y } });
  fireEvent(node, event);
}

describe("attachment zoom", () => {
  it("keeps an image inside the viewport while its natural dimensions load", () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(200);
    render(<I18nProvider><AttachmentPreviewContent attachment={attachment} /></I18nProvider>);
    const img = screen.getByRole("img");
    expect(img.style.width).toBe("300px");
    expect(img.style.height).toBe("200px");
  });

  it("zooms at the pointer only with Ctrl and prevents page zoom", () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(200);
    render(<I18nProvider><AttachmentPreviewContent attachment={attachment} /></I18nProvider>);
    const img = loadImage();
    const viewport = document.querySelector<HTMLElement>(".attachment-image-viewport")!;
    const ordinary = new WheelEvent("wheel", { deltaY: -100, bubbles: true, cancelable: true });
    fireEvent(viewport, ordinary);
    expect(ordinary.defaultPrevented).toBe(false);
    expect(img.style.width).toBe("300px");
    const zoom = new Event("wheel", { bubbles: true, cancelable: true });
    Object.defineProperties(zoom, { ctrlKey: { value: true }, deltaY: { value: -100 }, deltaMode: { value: 0 }, clientX: { value: 100 }, clientY: { value: 50 } });
    fireEvent(viewport, zoom);
    expect(zoom.defaultPrevented).toBe(true);
    expect(parseFloat(img.style.width)).toBeCloseTo(300 * Math.exp(0.2));
    expect(viewport.scrollLeft).toBeCloseTo(100 * (Math.exp(0.2) - 1));
    const zoomOut = new Event("wheel", { bubbles: true, cancelable: true });
    Object.defineProperties(zoomOut, { ctrlKey: { value: true }, deltaY: { value: 100 }, deltaMode: { value: 0 }, clientX: { value: 100 }, clientY: { value: 50 } });
    fireEvent(viewport, zoomOut);
    expect(parseFloat(img.style.width)).toBeCloseTo(300);
    expect(screen.getByText("Ctrl + 滚轮缩放，拖动查看图片")).toBeInTheDocument();
  });

  it("fits an image, changes scale, restores actual size and resets on attachment switch", () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(200);
    const { rerender } = render(<I18nProvider><AttachmentPreviewContent key="a1" attachment={attachment} /></I18nProvider>);
    const img = loadImage();
    expect(img.style.width).toBe("300px");
    fireEvent.click(screen.getByRole("button", { name: "放大图片" }));
    expect(img.style.width).toBe("375px");
    fireEvent.click(screen.getByRole("button", { name: "原始比例" }));
    expect(img.style.width).toBe("600px");
    fireEvent.click(screen.getByRole("button", { name: "适应窗口" }));
    expect(img.style.width).toBe("300px");
    fireEvent.click(screen.getByRole("button", { name: "原始比例" }));
    rerender(<I18nProvider><AttachmentPreviewContent key="a2" attachment={{ ...attachment, id: "a2" }} /></I18nProvider>);
    expect(loadImage().style.width).toBe("300px");
  });

  it("supports pinch zoom, drag and pointer cancellation", () => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(200);
    render(<I18nProvider><AttachmentPreviewContent attachment={attachment} /></I18nProvider>);
    const img = loadImage();
    const viewport = document.querySelector<HTMLElement>(".attachment-image-viewport")!;
    pointer(viewport, "pointerdown", 1, 50, 50);
    pointer(viewport, "pointerdown", 2, 150, 50);
    pointer(viewport, "pointermove", 2, 250, 50);
    expect(img.style.width).toBe("600px");
    pointer(viewport, "pointercancel", 2, 250, 50);
    viewport.scrollLeft = 100;
    pointer(viewport, "pointermove", 1, 30, 50);
    expect(viewport.scrollLeft).toBe(120);
    pointer(viewport, "pointerup", 1, 30, 50);
    pointer(viewport, "pointermove", 1, 10, 50);
    expect(viewport.scrollLeft).toBe(120);
  });

  it("adjusts text size within limits and restores the default", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<b>Plain text</b>")));
    render(<I18nProvider><AttachmentPreviewContent attachment={{ ...attachment, media_type: "text/plain", original_name: "notes.txt" }} /></I18nProvider>);
    await screen.findByText("<b>Plain text</b>");
    fireEvent.click(screen.getByRole("button", { name: "放大文字" }));
    expect(screen.getByText("125%")).toBeInTheDocument();
    act(() => { for (let index = 0; index < 5; index++) fireEvent.click(screen.getByRole("button", { name: "放大文字" })); });
    expect(screen.getByRole("button", { name: "放大文字" })).toBeDisabled();
    expect(screen.getByText("200%")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "恢复默认字号" }));
    expect(screen.getByText("100%")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "缩小文字" }));
    expect(screen.getByRole("button", { name: "缩小文字" })).toBeDisabled();
  });
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));
