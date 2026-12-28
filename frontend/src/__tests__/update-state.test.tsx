import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";

const nativeUpdate = vi.hoisted(() => {
  const listeners = new Map<string, Set<(event: { payload: unknown }) => void>>();
  return {
    enabled: true,
    invoke: vi.fn(),
    listeners,
    listen: vi.fn((eventName: string, handler: (event: { payload: unknown }) => void) => {
      const handlers = listeners.get(eventName) || new Set();
      handlers.add(handler);
      listeners.set(eventName, handlers);
      return Promise.resolve(() => handlers.delete(handler));
    }),
    relaunch: vi.fn().mockResolvedValue(undefined),
  };
});

vi.mock("@tauri-apps/api/core", () => ({
  isTauri: () => nativeUpdate.enabled,
  invoke: nativeUpdate.invoke,
}));

vi.mock("@tauri-apps/api/event", () => ({ listen: nativeUpdate.listen }));
vi.mock("@tauri-apps/plugin-process", () => ({ relaunch: nativeUpdate.relaunch }));
vi.mock("@tauri-apps/api/app", () => ({ getVersion: vi.fn().mockResolvedValue("0.2.20") }));

import { getConfiguredUpdateUrl, useStartupUpdateCheck } from "../useStartupUpdateCheck";
import { useUpdateReadyReload } from "../useUpdateReadyReload";
import { UpdateSettings } from "../UpdateSettings";
import { DEFAULT_UPDATE_URL, UPDATE_URL_STORAGE_KEY } from "../product";

function UpdateReadyProbe() {
  const { ready, restart } = useUpdateReadyReload();
  return <div>
    <output>{ready.update?.version ?? "none"}</output>
    <button type="button" onClick={() => void restart()}>Restart</button>
  </div>;
}

function StartupUpdateProbe() {
  useStartupUpdateCheck();
  return null;
}

function SharedUpdateSettingsProbe({ initialUpdate }: { initialUpdate: { available: boolean; version: string; currentVersion: string; body: string | null } }) {
  const updateReady = useUpdateReadyReload();
  return <>
    <output>{updateReady.ready.update?.version ?? "none"}</output>
    <UpdateSettings initialUpdate={initialUpdate} updateReady={updateReady} />
  </>;
}

function AppOwnedUpdateProbe({ initialUpdate }: { initialUpdate: { available: boolean; version: string; currentVersion: string; body: string | null } }) {
  const updateReady = useUpdateReadyReload();
  const [settingsOpen, setSettingsOpen] = useState(true);
  return <>
    <output>{updateReady.ready.update?.version ?? "none"}</output>
    <button type="button" onClick={() => setSettingsOpen(false)}>Close settings</button>
    {settingsOpen && <UpdateSettings initialUpdate={initialUpdate} updateReady={updateReady} />}
  </>;
}

describe("update ready state", () => {
  afterEach(() => {
    nativeUpdate.enabled = true;
    nativeUpdate.invoke.mockReset();
    nativeUpdate.listen.mockClear();
    nativeUpdate.listeners.clear();
    nativeUpdate.relaunch.mockClear();
    window.localStorage.clear();
  });

  it("uses the packaged architecture endpoint instead of the shared legacy manifest", async () => {
    const endpoint = "https://hdupdate.myseek.fun/hyperagent/latest-darwin-aarch64.json";
    nativeUpdate.invoke.mockImplementation((command: string) => command === "get_default_update_url"
      ? Promise.resolve(endpoint)
      : Promise.resolve(undefined));
    window.localStorage.setItem(UPDATE_URL_STORAGE_KEY, DEFAULT_UPDATE_URL);

    await expect(getConfiguredUpdateUrl()).resolves.toBe(endpoint);
    expect(nativeUpdate.invoke).toHaveBeenCalledWith("get_default_update_url");
  });

  it("keeps a custom update URL instead of replacing it with the packaged endpoint", async () => {
    const customEndpoint = "https://updates.example.test/latest.json";
    window.localStorage.setItem(UPDATE_URL_STORAGE_KEY, customEndpoint);

    await expect(getConfiguredUpdateUrl()).resolves.toBe(customEndpoint);
    expect(nativeUpdate.invoke).not.toHaveBeenCalled();
  });

  it.each(["aarch64", "x86_64"])("opens the stable macOS download page for the %s update source", async (architecture) => {
    const endpoint = `https://hdupdate.myseek.fun/hyperagent/latest-darwin-${architecture}.json`;
    const openExternalUrl = vi.spyOn(api, "openExternalUrl").mockResolvedValue({ ok: true });
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_default_update_url") return Promise.resolve(endpoint);
      if (command === "check_update") return Promise.resolve({ available: false, version: null, currentVersion: "0.2.103", body: null });
      return Promise.resolve(null);
    });

    render(<UpdateSettings />);
    const downloadPageButton = await screen.findByRole("button", { name: "View latest installer downloads" });
    fireEvent.click(downloadPageButton);

    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith("https://hdupdate.myseek.fun/hyperagent/website/desktop/macos-download.html"));
  });

  it("restores a staged update from the Rust-managed pending store", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        return Promise.resolve({ version: "0.2.20", body: "Reliability fixes" });
      }
      return Promise.resolve(undefined);
    });

    render(<UpdateReadyProbe />);

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("0.2.20"));
  });

  it("uses the staged update command without the mutable update URL", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        return Promise.resolve({ version: "0.2.20", body: null });
      }
      if (command === "install_downloaded") return Promise.resolve(undefined);
      return Promise.resolve(undefined);
    });

    render(<UpdateReadyProbe />);
    await screen.findByText("0.2.20");
    fireEvent.click(screen.getByRole("button", { name: "Restart" }));

    await waitFor(() => expect(nativeUpdate.invoke).toHaveBeenCalledWith("install_downloaded"));
    expect(nativeUpdate.relaunch).toHaveBeenCalledTimes(1);
  });

  it("switches to ready when the completed download event arrives", async () => {
    nativeUpdate.invoke.mockResolvedValue(null);
    render(<UpdateReadyProbe />);
    await waitFor(() => expect(nativeUpdate.listeners.get("update-downloaded")?.size).toBe(1));

    for (const listener of nativeUpdate.listeners.get("update-downloaded") || []) {
      listener({ payload: { version: "0.2.20", body: null } });
    }

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("0.2.20"));
  });

  it("refreshes the app-owned ready state after download if the completion event is missed", async () => {
    let pendingReads = 0;
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        pendingReads += 1;
        return Promise.resolve(pendingReads > 2
          ? { version: "0.2.25", body: null }
          : null);
      }
      return Promise.resolve(undefined);
    });

    render(<SharedUpdateSettingsProbe
      initialUpdate={{ available: true, version: "0.2.25", currentVersion: "0.2.24", body: null }}
    />);
    await waitFor(() => expect(nativeUpdate.listeners.get("update-downloaded")?.size).toBe(1));
    fireEvent.click(await screen.findByRole("button", { name: "Install update" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Update downloaded (0.2.25)"));
    expect(screen.getByText("0.2.25")).toBeInTheDocument();
    expect(nativeUpdate.invoke).toHaveBeenCalledWith("download_update", expect.anything());
  });

  it("shows Tauri string errors when the downloaded update cannot be staged", async () => {
    const storageError = "Unable to create update storage directory C:\\Users\\test\\AppData\\Roaming\\com.hyperagent.desktop\\updates: Access denied";
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") return Promise.resolve(null);
      if (command === "download_update") return Promise.reject(storageError);
      return Promise.resolve(undefined);
    });
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.27", currentVersion: "0.2.26", body: null }}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Install update" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(storageError);
    expect(window.localStorage.getItem("hyperagent.updateInstalling")).toBeNull();
    expect(window.localStorage.getItem("hyperagent.updateProgress")).toBeNull();
  });

  it("keeps listening for download completion after the update settings page closes", async () => {
    nativeUpdate.invoke.mockResolvedValue(null);
    render(<AppOwnedUpdateProbe
      initialUpdate={{ available: true, version: "0.2.26", currentVersion: "0.2.25", body: null }}
    />);
    await waitFor(() => expect(nativeUpdate.listeners.get("update-downloaded")?.size).toBe(1));
    fireEvent.click(await screen.findByRole("button", { name: "Install update" }));
    await waitFor(() => expect(nativeUpdate.invoke).toHaveBeenCalledWith("download_update", expect.anything()));
    fireEvent.click(screen.getByRole("button", { name: "Close settings" }));

    act(() => {
      for (const listener of nativeUpdate.listeners.get("update-downloaded") || []) {
        listener({ payload: { version: "0.2.26", body: null } });
      }
    });

    expect(screen.getByText("0.2.26")).toBeInTheDocument();
  });

  it("persists download progress while the Updates page is not mounted", async () => {
    nativeUpdate.invoke.mockResolvedValue(null);
    render(<StartupUpdateProbe />);
    await waitFor(() => expect(nativeUpdate.listeners.get("update-download-progress")?.size).toBe(1));

    for (const listener of nativeUpdate.listeners.get("update-download-progress") || []) {
      listener({ payload: { downloaded: 50, total: 100 } });
    }

    expect(JSON.parse(window.localStorage.getItem("hyperagent.updateProgress") || "null")).toEqual({
      downloaded: 50,
      total: 100,
    });
  });

  it("renders the restart action inside the Updates page", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        return Promise.resolve({ version: "0.2.21", body: null });
      }
      return Promise.resolve(undefined);
    });
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.21", currentVersion: "0.2.20", body: null }}
    />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Update downloaded (0.2.21)");
    fireEvent.click(screen.getByRole("button", { name: "Restart to finish" }));
    await waitFor(() => expect(nativeUpdate.invoke).toHaveBeenCalledWith("install_downloaded"));
    expect(nativeUpdate.relaunch).toHaveBeenCalledTimes(1);
  });

  it("shows the restart action after download when the completion event is missed", async () => {
    let pendingReads = 0;
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        pendingReads += 1;
        return Promise.resolve(pendingReads > 2
          ? { version: "0.2.23", body: null }
          : null);
      }
      return Promise.resolve(undefined);
    });
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.23", currentVersion: "0.2.22", body: null }}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Install update" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Update downloaded (0.2.23)");
    expect(screen.getByRole("button", { name: "Restart to finish" })).toBeInTheDocument();
  });

  it("installs an already staged update when Install update is clicked again", async () => {
    let pendingReads = 0;
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        pendingReads += 1;
        return Promise.resolve(pendingReads > 1
          ? { version: "0.2.24", body: null }
          : null);
      }
      return Promise.resolve(undefined);
    });
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.24", currentVersion: "0.2.23", body: null }}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Install update" }));

    await waitFor(() => expect(nativeUpdate.invoke).toHaveBeenCalledWith("install_downloaded"));
    expect(nativeUpdate.invoke).not.toHaveBeenCalledWith("download_update", expect.anything());
    expect(nativeUpdate.relaunch).toHaveBeenCalledTimes(1);
  });

  it("does not show an install error when the app exits during the updater command", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        return Promise.resolve({ version: "0.2.21", body: null });
      }
      if (command === "install_downloaded") return Promise.reject("IPC closed during app exit");
      return Promise.resolve(undefined);
    });
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.21", currentVersion: "0.2.20", body: null }}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Restart to finish" }));
    await act(async () => {
      await Promise.resolve();
      window.dispatchEvent(new Event("pagehide"));
    });

    expect(screen.queryByText("Unable to install the downloaded update")).not.toBeInTheDocument();
  });

  it("does not show an install error when relaunch closes the app", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        return Promise.resolve({ version: "0.2.21", body: null });
      }
      return Promise.resolve(undefined);
    });
    nativeUpdate.relaunch.mockRejectedValue("IPC closed during app restart");
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.21", currentVersion: "0.2.20", body: null }}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Restart to finish" }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      window.dispatchEvent(new Event("pagehide"));
    });

    expect(screen.queryByText("Unable to install the downloaded update")).not.toBeInTheDocument();
  });

  it("preserves the original string when update installation fails", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => {
      if (command === "get_pending_update") {
        return Promise.resolve({ version: "0.2.21", body: null });
      }
      if (command === "install_downloaded") return Promise.reject("Signature verification failed");
      return Promise.resolve(undefined);
    });
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.21", currentVersion: "0.2.20", body: null }}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Restart to finish" }));

    expect(await screen.findByText("Signature verification failed", {}, { timeout: 3000 })).toBeInTheDocument();
  });

  it("shows the update summary before installation and lets the user collapse it", () => {
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.22", currentVersion: "0.2.21", body: "- Reliability fixes\n- Faster previews" }}
    />);

    const details = document.querySelector(".settings-update-details");
    expect(details).toHaveAttribute("open");
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText(/Reliability fixes/)).toBeVisible();
    fireEvent.click(screen.getByText("What's new"));
    expect(details).not.toHaveAttribute("open");
  });

  it("displays the downloaded version's saved summary even if a newer version is available", async () => {
    nativeUpdate.invoke.mockImplementation((command: string) => Promise.resolve(
      command === "get_pending_update" ? { version: "0.2.22", body: "Downloaded fixes" } : null,
    ));
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.23", currentVersion: "0.2.21", body: "Newer fixes" }}
    />);
    expect(await screen.findByText("Downloaded fixes")).toBeVisible();
    expect(screen.queryByText("Newer fixes")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("0.2.22");
  });

  it("does not show an empty summary for a legacy update", () => {
    render(<UpdateSettings
      initialUpdate={{ available: true, version: "0.2.22", currentVersion: "0.2.21", body: "   " }}
    />);
    expect(screen.queryByText("What's new")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Install update" })).toBeVisible();
  });
});
