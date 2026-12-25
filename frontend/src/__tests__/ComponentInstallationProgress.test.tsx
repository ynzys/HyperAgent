import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type ComponentInstallation, type ComponentStatus } from "../api";
import { ComponentDownloadCard } from "../ComponentDownloadCard";
import { ComponentInstallationProgress } from "../ComponentInstallationProgress";
import { ComponentSettings } from "../ComponentSettings";

const listenerRef = vi.hoisted(() => ({
  current: null as ((installation: ComponentInstallation) => void) | null,
}));

vi.mock("../component-events", () => ({
  subscribeComponentInstallation: (listener: (installation: ComponentInstallation) => void) => {
    listenerRef.current = listener;
    return () => {
      if (listenerRef.current === listener) listenerRef.current = null;
    };
  },
}));

function installation(overrides: Partial<ComponentInstallation> = {}): ComponentInstallation {
  return {
    id: "job-1",
    state: "downloading",
    component: "chromium@1.66.1",
    name: "chromium",
    version: "1.66.1",
    downloaded_bytes: 5 * 1024 * 1024,
    total_bytes: 10 * 1024 * 1024,
    percent: 50,
    bytes_per_second: 2 * 1024 * 1024,
    eta_seconds: 3,
    mirror: "https://cdn.npmmirror.com/binaries/chrome-for-testing/archive.zip",
    attempt: 1,
    mirrors_total: 2,
    error: null,
    started_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:01Z",
    finished_at: null,
    can_cancel: true,
    ...overrides,
  };
}

function status(overrides: Partial<ComponentStatus> = {}): ComponentStatus {
  return {
    root: "/tmp/components",
    target: "darwin-x64",
    browser: null,
    ready: false,
    installing: "chromium@1.66.1",
    installation: installation(),
    items: [],
    ...overrides,
  };
}

beforeEach(() => {
  listenerRef.current = null;
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ComponentInstallationProgress", () => {
  it("shows download progress, speed, eta, source and invokes cancel", () => {
    const onCancel = vi.fn();
    render(<ComponentInstallationProgress installation={installation()} onCancel={onCancel} />);

    expect(screen.getByText("Runtime component download")).toBeInTheDocument();
    expect(screen.getByText("Downloading chromium 1.66.1…")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByText("5.0 MB / 10.0 MB")).toBeInTheDocument();
    expect(screen.getByText("2.0 MB/s")).toBeInTheDocument();
    expect(screen.getByText("3s left")).toBeInTheDocument();
    expect(screen.getByText("Source 1/2: cdn.npmmirror.com")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("shows failure details with retry and dismiss actions", () => {
    const onRetry = vi.fn();
    const onDismiss = vi.fn();
    render(
      <ComponentInstallationProgress
        installation={installation({ state: "failed", error: "all mirrors failed", can_cancel: false })}
        onRetry={onRetry}
        onDismiss={onDismiss}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("all mirrors failed");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});

describe("ComponentDownloadCard", () => {
  it("shows renderer phases without reporting npm completion as installation completion", async () => {
    const renderer = installation({ name: "code-video-renderer", component: "code-video-renderer@0.10.36-r1",
      version: "0.10.36-r1", percent: 100, downloaded_bytes: 1024, total_bytes: 1024 });
    vi.spyOn(api, "components").mockResolvedValue(status({ installation: renderer }));
    render(<ComponentDownloadCard />);
    expect(await screen.findByText(/Downloading npm/)).toBeInTheDocument();
    expect(screen.queryByText(/browser tool/)).toBeNull();
    expect(screen.getByRole("progressbar")).not.toHaveAttribute("aria-valuenow");
    act(() => listenerRef.current?.({ ...renderer, state: "extracting", percent: null, total_bytes: null, downloaded_bytes: 0 }));
    expect(screen.getByText(/installing renderer dependencies/)).toBeInTheDocument();
    act(() => listenerRef.current?.({ ...renderer, state: "probing" }));
    expect(screen.getByText(/Checking the renderer/)).toBeInTheDocument();
    act(() => listenerRef.current?.({ ...renderer, state: "failed" }));
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("renders progress in the conversation and cancels the active installation", async () => {
    vi.spyOn(api, "components").mockResolvedValue(status());
    const cancel = vi.spyOn(api, "cancelComponentInstall").mockResolvedValue(
      status({ installing: "", installation: installation({ state: "cancelled", can_cancel: false }) }),
    );
    render(<ComponentDownloadCard />);

    expect(await screen.findByText("Runtime component download")).toBeInTheDocument();
    expect(screen.getByText("The browser tool is installing a component required by this task.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Download cancelled")).toBeInTheDocument();
  });

  it("offers retry after failure and hides when done", async () => {
    vi.spyOn(api, "components").mockResolvedValue(
      status({ installing: "", installation: installation({ state: "failed", error: "offline", can_cancel: false }) }),
    );
    const retry = vi.spyOn(api, "installBrowser").mockResolvedValue(status());
    render(<ComponentDownloadCard />);

    expect(await screen.findByText("Download failed")).toBeInTheDocument();
    expect(screen.getByText("offline")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));

    act(() => {
      listenerRef.current?.(installation({ id: "job-2", state: "downloading" }));
    });
    expect(await screen.findByText("Downloading chromium 1.66.1…")).toBeInTheDocument();

    act(() => {
      listenerRef.current?.(installation({ id: "job-2", state: "done", percent: 100, can_cancel: false }));
    });
    await waitFor(() => expect(screen.queryByText("Runtime component download")).toBeNull());
  });

  it("dismisses a failed card", async () => {
    vi.spyOn(api, "components").mockResolvedValue(
      status({ installing: "", installation: installation({ state: "failed", error: "offline", can_cancel: false }) }),
    );
    render(<ComponentDownloadCard />);

    expect(await screen.findByText("Download failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(screen.queryByText("Download failed")).toBeNull());
  });
});

describe("ComponentSettings installation progress", () => {
  it("shows active progress and retries a failed installation", async () => {
    let current = status();
    const read = vi.spyOn(api, "components").mockImplementation(async () => current);
    const cancelled = status({
      installing: "",
      installation: installation({ state: "cancelled", can_cancel: false }),
    });
    const cancel = vi.spyOn(api, "cancelComponentInstall").mockImplementation(async () => {
      current = cancelled;
      return current;
    });
    render(<ComponentSettings />);

    expect(await screen.findByText("Runtime component download")).toBeInTheDocument();
    expect(screen.getByText("Downloading chromium 1.66.1…")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Download cancelled")).toBeInTheDocument();

    const failed = status({
      installing: "",
      installation: installation({ id: "job-2", state: "failed", error: "disk full", can_cancel: false }),
    });
    current = failed;
    act(() => {
      listenerRef.current?.(failed.installation!);
    });
    expect(await screen.findByText("Download failed")).toBeInTheDocument();
    const retry = vi.spyOn(api, "installBrowser").mockResolvedValue(status());
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(read).toHaveBeenCalled());
  });
});
