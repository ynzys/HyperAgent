import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SavePreviewFileButton } from "../preview/SavePreviewFileButton";

const native = vi.hoisted(() => ({ tauri: false }));

vi.mock("@tauri-apps/api/core", () => ({
  invoke: vi.fn(),
  isTauri: () => native.tauri,
}));

import { invoke } from "@tauri-apps/api/core";

afterEach(() => {
  native.tauri = false;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("SavePreviewFileButton", () => {
  it("downloads a project file in browser mode", async () => {
    const createObjectURL = vi.fn(() => "blob:preview-download");
    const revokeObjectURL = vi.fn();
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(new Blob(["file bytes"]), { status: 200 })));

    render(<SavePreviewFileButton
      projectId="project-1"
      tab={{ id: "hydrogen-expert/report.md", kind: "file", path: "hydrogen-expert/report.md", name: "report.md", source: "project" }}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Download file" }));

    await waitFor(() => expect(anchorClick).toHaveBeenCalledOnce());
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining("hydrogen-expert%2Freport.md"), { credentials: "omit" });
    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(invoke).not.toHaveBeenCalled();
  });

  it("uses the native save dialog for a desktop local file", async () => {
    native.tauri = true;
    vi.mocked(invoke).mockResolvedValue("C:/Users/test/Downloads/report.bin");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(new Blob(["file bytes"]), { status: 200 })));
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

    render(<SavePreviewFileButton
      projectId="project-1"
      tab={{ id: "C:/workspace/report.bin", kind: "file", path: "C:/workspace/report.bin", name: "report.bin", source: "local" }}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Save file as" }));

    await waitFor(() => expect(invoke).toHaveBeenCalledWith("save_preview_file", expect.objectContaining({ fileName: "report.bin", title: "Save file as" })));
    expect(anchorClick).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save file as" }).querySelector("svg.lucide-file-down")).toBeInTheDocument();
  });
});
