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

export const UPDATE_URL_STORAGE_KEY = "hyperagent.updateUrl";
export const UPDATE_INSTALLING_KEY = "hyperagent.updateInstalling";
export const UPDATE_PROGRESS_KEY = "hyperagent.updateProgress";
export const UPDATE_READY_KEY = "hyperagent.updateReady";
export const DEFAULT_UPDATE_URL = "https://hdupdate.myseek.fun/hyperagent/latest.json";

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

export function getStoredUpdateReady(): UpdateDownloadedEvent | null {
  try {
    const value = window.localStorage.getItem(UPDATE_READY_KEY);
    if (!value) return null;
    const ready = JSON.parse(value) as UpdateDownloadedEvent;
    return typeof ready.version === "string" ? ready : null;
  } catch {
    return null;
  }
}

export function storeUpdateReady(update: UpdateDownloadedEvent): void {
  try {
    window.localStorage.setItem(UPDATE_READY_KEY, JSON.stringify(update));
    window.dispatchEvent(new Event("hyperagent-update-ready"));
  } catch {
    // Storage is best-effort.
  }
}

export function clearUpdateReady(): void {
  try {
    window.localStorage.removeItem(UPDATE_READY_KEY);
  } catch {
    // Storage is best-effort.
  }
}

export function getConfiguredUpdateUrl(): string {
  try {
    return window.localStorage.getItem(UPDATE_URL_STORAGE_KEY)?.trim() || DEFAULT_UPDATE_URL;
  } catch {
    return DEFAULT_UPDATE_URL;
  }
}

export function setConfiguredUpdateUrl(url: string): void {
  try {
    window.localStorage.setItem(UPDATE_URL_STORAGE_KEY, url.trim());
  } catch {
    // Storage is best-effort; checks still work with a typed URL for the session.
  }
}

export async function checkUpdate(url: string): Promise<UpdateCheckInfo | null> {
  if (!isTauri() || !url) return null;
  return await invoke<UpdateCheckInfo>("check_update", { url });
}

export async function downloadUpdate(url: string): Promise<void> {
  if (!isTauri() || !url) return;
  await invoke("download_update", { url });
}

export async function installDownloaded(url: string): Promise<void> {
  if (!isTauri() || !url) return;
  await invoke("install_downloaded", { url });
}

export function onUpdateDownloadProgress(
  handler: (progress: UpdateDownloadProgress) => void,
): Promise<() => void> {
  if (!isTauri()) return Promise.resolve(() => {});
  return listen<UpdateDownloadProgress>("update-download-progress", (event) => handler(event.payload));
}

export function onUpdateDownloaded(
  handler: (payload: UpdateDownloadedEvent) => void,
): Promise<() => void> {
  if (!isTauri()) return Promise.resolve(() => {});
  return listen<UpdateDownloadedEvent>("update-downloaded", (event) => {
    storeUpdateReady(event.payload);
    handler(event.payload);
  });
}

export function useStartupUpdateCheck(): UpdateCheckInfo | null {
  const [update, setUpdate] = useState<UpdateCheckInfo | null>(null);
  useEffect(() => {
    if (!isTauri()) return;
    const timer = setTimeout(() => {
      const url = getConfiguredUpdateUrl();
      void checkUpdate(url)
        .then((next) => {
          if (next?.available) {
            setUpdate(next);
            if (isUpdateInstalling()) {
              void downloadUpdate(url).catch(() => {
                // A resumed download can be retried from the Updates page.
              });
            }
          } else {
            clearUpdateInstalling();
          }
        })
        .catch(() => {
          // Startup update checks are best-effort and must not interrupt the workspace.
        });
    }, 3000);
    return () => clearTimeout(timer);
  }, []);
  return update;
}
