import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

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

import { useStartupUpdateCheck } from "../useStartupUpdateCheck";
import { useUpdateReadyReload } from "../useUpdateReadyReload";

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

describe("update ready state", () => {
  afterEach(() => {
    nativeUpdate.enabled = true;
    nativeUpdate.invoke.mockReset();
    nativeUpdate.listen.mockClear();
    nativeUpdate.listeners.clear();
    nativeUpdate.relaunch.mockClear();
    window.localStorage.clear();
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
});
