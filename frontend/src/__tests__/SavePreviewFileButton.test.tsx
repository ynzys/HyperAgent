import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SavePreviewFileButton } from "../preview/SavePreviewFileButton";
import { api } from "../api";

const native = vi.hoisted(() => ({ tauri: false, capacitor: false, platform: "android" }));

vi.mock("@capacitor/core", () => ({
  Capacitor: { isNativePlatform: () => native.capacitor, getPlatform: () => native.platform },
  registerPlugin: vi.fn(),
}));
vi.mock("@capacitor/filesystem", () => ({ Directory: { Cache: "CACHE" }, Filesystem: { writeFile: vi.fn() } }));
vi.mock("@capacitor/share", () => ({ Share: { share: vi.fn() } }));

vi.mock("@tauri-apps/api/core", () => ({
  invoke: vi.fn(),
  isTauri: () => native.tauri,
}));

import { invoke } from "@tauri-apps/api/core";
import { Filesystem } from "@capacitor/filesystem";
import { Share } from "@capacitor/share";

afterEach(() => {
  native.tauri = false;
  native.capacitor = false;
  native.platform = "android";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.mocked(Filesystem.writeFile).mockReset();
  vi.mocked(Share.share).mockReset();
});

describe("SavePreviewFileButton", () => {
  it("shares the iOS native download without loading the file into JavaScript", async () => {
    native.capacitor = true;
    native.platform = "ios";
    const url = "https://api.test/api/web/v1/projects/project-1/resources/blob?path=report.json";
    vi.spyOn(api, "downloadBinaryFile").mockResolvedValue({
      uri: "file:///cache/report.json", previewUrl: "capacitor://localhost/report.json", dispose: vi.fn(),
    });
    vi.mocked(Share.share).mockResolvedValue({});
    render(<SavePreviewFileButton projectId="project-1" tab={{ id: "report.json", kind: "file", path: "report.json", name: "report.json", previewUrl: url }} />);
    fireEvent.click(screen.getByRole("button", { name: "Save to device" }));
    await waitFor(() => expect(Share.share).toHaveBeenCalledWith({ files: ["file:///cache/report.json"], title: "report.json", dialogTitle: "report.json" }));
    expect(api.downloadBinaryFile).toHaveBeenCalledWith(url, "report.json");
    expect(Filesystem.writeFile).not.toHaveBeenCalled();
  });
  it("downloads a project file in browser mode", async () => {
    const createObjectURL = vi.fn(() => "blob:preview-download");
    const revokeObjectURL = vi.fn();
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL });
    vi.spyOn(api, "fetchBinaryUrl").mockResolvedValue(new Blob(["file bytes"]));

    render(<SavePreviewFileButton
      projectId="project-1"
      tab={{ id: "hydrogen-expert/report.md", kind: "file", path: "hydrogen-expert/report.md", name: "report.md", source: "project" }}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Download file" }));

    await waitFor(() => expect(anchorClick).toHaveBeenCalledOnce());
    expect(api.fetchBinaryUrl).toHaveBeenCalledWith(expect.stringContaining("hydrogen-expert%2Freport.md"));
    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(invoke).not.toHaveBeenCalled();
  });

  it("uses the native save dialog for a desktop local file", async () => {
    native.tauri = true;
    vi.mocked(invoke).mockResolvedValue("C:/Users/test/Downloads/report.bin");
    vi.spyOn(api, "fetchBinaryUrl").mockResolvedValue(new Blob(["file bytes"]));
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

    render(<SavePreviewFileButton
      projectId="project-1"
      tab={{ id: "C:/workspace/report.bin", kind: "file", path: "C:/workspace/report.bin", name: "report.bin", source: "local" }}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Save file as" }));

    await waitFor(() => expect(invoke).toHaveBeenCalledWith("save_preview_file", expect.objectContaining({ fileName: "report.bin", title: "Save file as" })));
    expect(anchorClick).not.toHaveBeenCalled();
    expect(api.fetchBinaryUrl).toHaveBeenCalledWith(expect.stringContaining("local-preview/blob"));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save file as" }).querySelector("svg.lucide-file-down")).toBeInTheDocument();
  });

  it("opens the native save sheet for mobile project files", async () => {
    native.capacitor = true;
    vi.mocked(Filesystem.writeFile).mockResolvedValue({ uri: "file:///cache/report.md" });
    vi.mocked(Share.share).mockResolvedValue({ activityType: "com.apple.DocumentManager" });
    let finishDownload!: (file: Blob) => void;
    vi.spyOn(api, "fetchBinaryUrl").mockReturnValue(new Promise((resolve) => { finishDownload = resolve; }));

    render(<SavePreviewFileButton
      projectId="project-1"
      tab={{ id: "report.md", kind: "file", path: "report.md", name: "report.md", source: "project" }}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Save to device" }));

    expect(screen.getByRole("status")).toHaveTextContent("Downloading file");
    finishDownload(new Blob(["file bytes"], { type: "text/markdown" }));
    await waitFor(() => expect(Share.share).toHaveBeenCalledWith({ files: ["file:///cache/report.md"], title: "report.md", dialogTitle: "report.md" }));
    expect(Filesystem.writeFile).toHaveBeenCalledWith(expect.objectContaining({ path: expect.stringMatching(/^preview-downloads\/\d+\/report\.md$/), data: "ZmlsZSBieXRlcw==", directory: "CACHE", recursive: true }));
    expect(screen.getByRole("status")).toHaveTextContent("Choose a destination to save the file");
  });
});
