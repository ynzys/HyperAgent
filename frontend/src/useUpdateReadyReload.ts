import { useEffect, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { relaunch } from "@tauri-apps/plugin-process";
import {
  clearUpdateInstalling,
  clearUpdateProgress,
  getPendingUpdate,
  installDownloaded,
  onUpdateDownloaded,
  type UpdateDownloadedEvent,
} from "./useStartupUpdateCheck";
import { UPDATES_ENABLED } from "./product";

export type UpdateReadyState = {
  ready: boolean;
  update: UpdateDownloadedEvent | null;
};

export type UpdateReadyController = {
  ready: UpdateReadyState;
  refresh: () => Promise<void>;
  restart: () => Promise<void>;
};

export function useUpdateReadyReload(): UpdateReadyController {
  const [update, setUpdate] = useState<UpdateDownloadedEvent | null>(null);

  async function refresh() {
    try {
      const pending = await getPendingUpdate();
      if (pending) clearUpdateProgress();
      setUpdate(pending);
    } catch {
      // The download completion event remains the primary ready-state signal.
    }
  }

  useEffect(() => {
    if (!UPDATES_ENABLED || !isTauri()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void refresh();
    void onUpdateDownloaded((payload) => {
      if (disposed) return;
      clearUpdateProgress();
      setUpdate(payload);
    }).then((callback) => { if (!disposed) unlisten = callback; });
    return () => { disposed = true; unlisten?.(); };
  }, []);

  async function restart() {
    if (!UPDATES_ENABLED || !isTauri()) return;
    try {
      await installDownloaded();
      clearUpdateInstalling();
      clearUpdateProgress();
      await relaunch();
    } catch (reason) {
      const appIsExiting = await new Promise<boolean>((resolve) => {
        const timeout = window.setTimeout(() => {
          window.removeEventListener("pagehide", handlePageHide);
          resolve(false);
        }, 1500);
        function handlePageHide() {
          window.clearTimeout(timeout);
          resolve(true);
        }
        window.addEventListener("pagehide", handlePageHide, { once: true });
      });
      if (appIsExiting) return;

      const pending = await getPendingUpdate().catch(() => null);
      setUpdate(pending);
      if (!pending) clearUpdateInstalling();
      let message = "Unable to install the downloaded update";
      if (reason instanceof Error) {
        message = reason.message || message;
      } else if (typeof reason === "string") {
        message = reason || message;
      } else if (typeof reason === "object" && reason !== null && "message" in reason && typeof reason.message === "string") {
        message = reason.message || message;
      }
      throw new Error(message || "Unable to install the downloaded update");
    }
  }

  return { ready: { ready: update !== null, update }, refresh, restart };
}
