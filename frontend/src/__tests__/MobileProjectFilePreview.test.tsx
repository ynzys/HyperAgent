import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { LOCALE_STORAGE_KEY } from '../i18n/locale-resolver';
import { I18nProvider } from "../i18n";
import { MobileProjectFilePreview } from "../MobileProjectFilePreview";

vi.mock("../MobilePdfPreview", () => ({ default: ({ name, url }: { name: string; url: string }) => <div data-testid="pdf" data-url={url}>{name}</div> }));
afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });
const file = (path: string) => ({ projectId: "p1", path, name: path.split("/").at(-1)! });

describe("mobile project file preview", () => {
  it("loads Markdown through the existing text API and renders it", async () => {
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "readme.md", name: "readme.md", media_type: "text/markdown", content: "# Project notes", revision: "r1", encoding: "utf-8" });
    render(<I18nProvider><MobileProjectFilePreview file={file("readme.md")} htmlSource={false} /></I18nProvider>);
    expect(await screen.findByRole("heading", { name: "Project notes" })).toBeInTheDocument();
    expect(api.resourceContent).toHaveBeenCalledWith("p1", "readme.md");
  });

  it("does not send images or PDFs to the text endpoint", async () => {
    const content = vi.spyOn(api, "resourceContent");
    vi.spyOn(api, "fetchBinaryUrl").mockResolvedValue(new Blob(["image-bytes"], { type: "image/png" }));
    const { rerender } = render(<I18nProvider><MobileProjectFilePreview key="image" file={file("photo.png")} htmlSource={false} /></I18nProvider>);
    expect(await screen.findByRole("img", { name: "photo.png" })).toHaveAttribute("src", expect.stringMatching(/^blob:/));
    rerender(<I18nProvider><MobileProjectFilePreview key="pdf" file={file("report.pdf")} htmlSource={false} /></I18nProvider>);
    expect(await screen.findByTestId("pdf")).toHaveAttribute("data-url", expect.stringMatching(/^blob:/));
    expect(content).not.toHaveBeenCalled();
  });

  it("uses the touch zoom viewer for project images", async () => {
    vi.spyOn(api, "fetchBinaryUrl").mockResolvedValue(new Blob(["image-bytes"], { type: "image/png" }));
    render(<I18nProvider><MobileProjectFilePreview file={file("photo.png")} htmlSource={false} /></I18nProvider>);

    expect(await screen.findByRole("img", { name: "photo.png" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "图片缩放" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "放大图片" })).toBeInTheDocument();
    expect(document.querySelector(".attachment-image-viewport")).toBeInTheDocument();
  });

  it("sandboxes HTML and lets the user inspect its source", async () => {
    vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "index.html", name: "index.html", media_type: "text/html", content: "<h1>Preview</h1>", revision: "r1", encoding: "utf-8" });
    const { rerender } = render(<I18nProvider><MobileProjectFilePreview file={file("index.html")} htmlSource={false} /></I18nProvider>);
    const frame = await screen.findByTitle("index.html");
    expect(frame).toHaveAttribute("sandbox", "");
    expect(frame.getAttribute("srcdoc")).toContain("<h1>Preview</h1>");
    expect(frame.getAttribute("srcdoc")).toContain("<base href=");
    expect(frame).not.toHaveAttribute("src");
    rerender(<I18nProvider><MobileProjectFilePreview file={file("index.html")} htmlSource={true} /></I18nProvider>);
    expect(screen.getByText("<h1>Preview</h1>")).toBeInTheDocument();
    expect(screen.queryByTitle("index.html")).not.toBeInTheDocument();
  });

  it("reports unsupported types and failed reads explicitly", async () => {
    const { rerender } = render(<I18nProvider><MobileProjectFilePreview key="office" file={file("report.docx")} htmlSource={false} /></I18nProvider>);
    expect(document.querySelector(".resource-empty strong")).toBeInTheDocument();
    vi.spyOn(api, "resourceContent").mockRejectedValue(new Error("File no longer exists"));
    rerender(<I18nProvider><MobileProjectFilePreview key="text" file={file("missing.txt")} htmlSource={false} /></I18nProvider>);
    expect(await screen.findByText("File no longer exists")).toBeInTheDocument();
  });
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));
