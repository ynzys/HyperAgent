import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

export type UpdateCheckInfo = {
  available: boolean;
  version: string | null;
  currentVersion: string | null;
  body: string | null;
};

export type UpdateDownloadProgress = {
  downloaded: number;
  total: number | null;
};

export type UpdateDownloadedEvent = {
  version: string;
  body: string | null;
};

import { DEFAULT_UPDATE_URL, LEGACY_UPDATE_URL_STORAGE_KEY, UPDATE_INSTALLING_KEY, UPDATE_PROGRESS_KEY, UPDATE_URL_STORAGE_KEY, UPDATES_ENABLED, readStorageItem } from "./product";

export { DEFAULT_UPDATE_URL, UPDATE_INSTALLING_KEY, UPDATE_PROGRESS_KEY, UPDATE_URL_STORAGE_KEY } from "./product";

export function isUpdateInstalling(): boolean {
  try {
    return window.localStorage.getItem(UPDATE_INSTALLING_KEY) === "1";
  } catch {
    return false;
  }
}

export function clearUpdateInstalling(): void {
  try {
    window.localStorage.removeItem(UPDATE_INSTALLING_KEY);
  } catch {
    // Storage is best-effort.
  }
}

export function getStoredUpdateProgress(): UpdateDownloadProgress | null {
  try {
    const value = window.localStorage.getItem(UPDATE_PROGRESS_KEY);
    if (!value) return null;
    const progress = JSON.parse(value) as UpdateDownloadProgress;
    return typeof progress.downloaded === "number" && (progress.total === null || typeof progress.total === "number")
      ? progress
      : null;
  } catch {
    return null;
  }
}

export function storeUpdateProgress(progress: UpdateDownloadProgress): void {
  try {
    window.localStorage.setItem(UPDATE_PROGRESS_KEY, JSON.stringify(progress));
  } catch {
    // Storage is best-effort.
  }
}

export function clearUpdateProgress(): void {
  try {
    window.localStorage.removeItem(UPDATE_PROGRESS_KEY);
  } catch {
    // Storage is best-effort.
  }
}

export function getStoredUpdateUrl(): string | null {
  try {
    return readStorageItem(window.localStorage, UPDATE_URL_STORAGE_KEY, LEGACY_UPDATE_URL_STORAGE_KEY)?.trim() || null;
  } catch {
    return null;
  }
}

export async function getConfiguredUpdateUrl(): Promise<string> {
  const storedUrl = getStoredUpdateUrl();
  if (storedUrl && storedUrl !== DEFAULT_UPDATE_URL) return storedUrl;

  if (isTauri()) {
    try {
      const endpoint = await invoke<string>("get_default_update_url");
      if (endpoint?.trim()) return endpoint.trim();
    } catch {
      // Older app builds may not expose the embedded endpoint command.
    }
  }

  return storedUrl || DEFAULT_UPDATE_URL;
}

export function setConfiguredUpdateUrl(url: string): void {
  try {
    window.localStorage.setItem(UPDATE_URL_STORAGE_KEY, url.trim());
  } catch {
    // Storage is best-effort; checks still work with a typed URL for the session.
  }
}

export async function checkUpdate(url: string): Promise<UpdateCheckInfo | null> {
  if (!UPDATES_ENABLED || !isTauri() || !url) return null;
  return await invoke<UpdateCheckInfo>("check_update", { url });
}

export async function downloadUpdate(url: string): Promise<void> {
  if (!UPDATES_ENABLED || !isTauri() || !url) return;
  await invoke("download_update", { url });
}

export async function installDownloaded(): Promise<void> {
  if (!UPDATES_ENABLED || !isTauri()) return;
  await invoke("install_downloaded");
}

export async function getPendingUpdate(): Promise<UpdateDownloadedEvent | null> {
  if (!UPDATES_ENABLED || !isTauri()) return null;
  return await invoke<UpdateDownloadedEvent | null>("get_pending_update");
}

export function onUpdateDownloadProgress(
  handler: (progress: UpdateDownloadProgress) => void,
): Promise<() => void> {
  if (!UPDATES_ENABLED || !isTauri()) return Promise.resolve(() => {});
  return listen<UpdateDownloadProgress>("update-download-progress", (event) => handler(event.payload));
}

export function onUpdateDownloaded(
  handler: (payload: UpdateDownloadedEvent) => void,
): Promise<() => void> {
  if (!UPDATES_ENABLED || !isTauri()) return Promise.resolve(() => {});
  return listen<UpdateDownloadedEvent>("update-downloaded", (event) => handler(event.payload));
}

export function useStartupUpdateCheck(): UpdateCheckInfo | null {
  const [update, setUpdate] = useState<UpdateCheckInfo | null>(null);
  useEffect(() => {
    if (!UPDATES_ENABLED || !isTauri()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;
    void onUpdateDownloadProgress(storeUpdateProgress).then((callback) => {
      if (disposed) callback();
      else unlisten = callback;
    });
    const checkWhenIdle = async () => {
      try {
        const url = await getConfiguredUpdateUrl();
        if (disposed) return;
        const next = await checkUpdate(url);
        if (disposed) return;
        if (next?.available) {
          setUpdate(next);
          if (isUpdateInstalling()) {
            const pending = await getPendingUpdate();
            if (disposed) return;
            clearUpdateProgress();
            if (!pending) await downloadUpdate(url);
          }
        } else {
          clearUpdateInstalling();
          clearUpdateProgress();
        }
      } catch {
        // Startup checks are best-effort; manual checking remains available.
      }
    };
    const idleCallback = window.requestIdleCallback?.(checkWhenIdle, { timeout: 10_000 });
    const fallbackTimer = idleCallback === undefined
      ? window.setTimeout(checkWhenIdle, 5_000)
      : null;
    return () => {
      disposed = true;
      if (idleCallback !== undefined) window.cancelIdleCallback?.(idleCallback);
      if (fallbackTimer !== null) window.clearTimeout(fallbackTimer);
      unlisten?.();
    };
  }, []);
  return update;
}
