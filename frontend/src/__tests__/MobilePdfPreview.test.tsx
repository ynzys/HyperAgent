import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LOCALE_STORAGE_KEY } from '../i18n/locale-resolver';
import { I18nProvider } from "../i18n";
import MobilePdfPreview from "../MobilePdfPreview";

const pdf = vi.hoisted(() => ({ getDocument: vi.fn() }));
vi.mock("pdfjs-dist/legacy/build/pdf.mjs", () => ({ getDocument: pdf.getDocument, GlobalWorkerOptions: {} }));

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.clear(); });

function observeSize() {
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
}

describe("mobile PDF preview", () => {
  it("loads with authentication, paginates and releases the document on close", async () => {
    observeSize();
    const destroy = vi.fn();
    const getPage = vi.fn().mockResolvedValue({
      getViewport: ({ scale }: { scale: number }) => ({ width: 300 * scale, height: 400 * scale }),
      render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }),
    });
    pdf.getDocument.mockReturnValue({ promise: Promise.resolve({ numPages: 2, getPage }), destroy });
    const { unmount } = render(<I18nProvider><MobilePdfPreview url="/report.pdf" name="Report" /></I18nProvider>);
    await waitFor(() => expect(screen.getByRole("button", { name: "下一页" })).toBeEnabled());
    expect(pdf.getDocument).toHaveBeenCalledWith({ url: "/report.pdf", withCredentials: true });
    expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await waitFor(() => expect(getPage).toHaveBeenLastCalledWith(2));
    expect(screen.getByText("2 / 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
    unmount();
    expect(destroy).toHaveBeenCalledOnce();
  });

  it("shows a load failure instead of leaving an indefinite spinner", async () => {
    observeSize();
    pdf.getDocument.mockReturnValue({ promise: Promise.reject(new Error("Document unavailable")), destroy: vi.fn() });
    render(<I18nProvider><MobilePdfPreview url="/missing.pdf" name="Missing" /></I18nProvider>);
    expect(await screen.findByRole("alert")).toHaveTextContent("Document unavailable");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));
