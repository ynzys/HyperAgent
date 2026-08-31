import { useEffect, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { relaunch } from "@tauri-apps/plugin-process";
import {
  clearUpdateInstalling,
  getConfiguredUpdateUrl,
  installDownloaded,
  onUpdateDownloaded,
  type UpdateDownloadedEvent,
} from "./useStartupUpdateCheck";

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
    if (!isTauri()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void onUpdateDownloaded((payload) => {
      if (disposed) return;
      setUpdate(payload);
    }).then((callback) => { if (!disposed) unlisten = callback; });
    return () => { disposed = true; unlisten?.(); };
  }, []);

  async function restart() {
    if (!isTauri()) return;
    await installDownloaded(getConfiguredUpdateUrl());
    clearUpdateInstalling();
    await relaunch();
  }

  return { ready: { ready: update !== null, update }, restart };
}
