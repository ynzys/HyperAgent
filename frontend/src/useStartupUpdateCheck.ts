import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";

export type UpdateCheckInfo = {
  available: boolean;
  version: string | null;
  currentVersion: string | null;
  body: string | null;
};

export const UPDATE_URL_STORAGE_KEY = "hyperagent.updateUrl";
export const DEFAULT_UPDATE_URL = "https://hdupdate.myseek.fun/hyperagent/latest.json";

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

export async function installUpdate(url: string): Promise<void> {
  if (!isTauri() || !url) return;
  await invoke("install_update", { url });
}

export function useStartupUpdateCheck(): UpdateCheckInfo | null {
  const [update, setUpdate] = useState<UpdateCheckInfo | null>(null);
  useEffect(() => {
    if (!isTauri()) return;
    const timer = setTimeout(() => {
      const url = getConfiguredUpdateUrl();
      void checkUpdate(url)
        .then((next) => { if (next?.available) setUpdate(next); })
        .catch(() => {
          // Startup update checks are best-effort and must not interrupt the workspace.
        });
    }, 3000);
    return () => clearTimeout(timer);
  }, []);
  return update;
}
