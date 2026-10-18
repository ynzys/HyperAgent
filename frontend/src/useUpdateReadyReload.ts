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

export function useUpdateReadyReload(): {
  ready: UpdateReadyState;
  restart: () => Promise<void>;
} {
  const [update, setUpdate] = useState<UpdateDownloadedEvent | null>(null);

  useEffect(() => {
    if (!UPDATES_ENABLED || !isTauri()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void getPendingUpdate().then((pending) => {
      if (disposed) return;
      if (pending) clearUpdateProgress();
      setUpdate(pending);
    }).catch(() => {});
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
      const pending = await getPendingUpdate().catch(() => null);
      setUpdate(pending);
      if (!pending) clearUpdateInstalling();
      throw new Error((reason as Error).message || "Unable to install the downloaded update");
    }
  }

  return { ready: { ready: update !== null, update }, restart };
}
