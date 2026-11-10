import { Capacitor, registerPlugin, type PluginListenerHandle } from "@capacitor/core";

export type AndroidAppInfo = { version: string; versionCode: number; updatesEnabled: boolean };
export type AndroidUpdateInfo = AndroidAppInfo & {
  available: boolean;
  latestVersion: string;
  latestVersionCode: number;
  downloadUrl: string;
  sha256: string;
  size: number;
};
export type AndroidDownloadProgress = { downloaded: number; total: number };

type NativeAndroidUpdater = {
  getAppInfo(): Promise<AndroidAppInfo>;
  checkForUpdate(): Promise<AndroidUpdateInfo>;
  downloadAndInstall(update: Pick<AndroidUpdateInfo, "downloadUrl" | "sha256" | "size">): Promise<void>;
  addListener(eventName: "downloadProgress", listener: (progress: AndroidDownloadProgress) => void): Promise<PluginListenerHandle>;
};

const nativeUpdater = registerPlugin<NativeAndroidUpdater>("AppUpdater");

export function isAndroidApp(): boolean {
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === "android";
}

export function getInstalledAndroidAppInfo(): Promise<AndroidAppInfo> {
  if (!isAndroidApp()) return Promise.reject(new Error("Android app updates are only available in the installed app."));
  return nativeUpdater.getAppInfo();
}

export function checkForAndroidUpdate(): Promise<AndroidUpdateInfo> {
  if (!isAndroidApp()) return Promise.reject(new Error("Android app updates are only available in the installed app."));
  return nativeUpdater.checkForUpdate();
}

export function downloadAndInstallAndroidUpdate(update: Pick<AndroidUpdateInfo, "downloadUrl" | "sha256" | "size">): Promise<void> {
  if (!isAndroidApp()) return Promise.reject(new Error("Android app updates are only available in the installed app."));
  return nativeUpdater.downloadAndInstall(update);
}

export function listenForAndroidUpdateProgress(listener: (progress: AndroidDownloadProgress) => void): Promise<PluginListenerHandle | null> {
  if (!isAndroidApp()) return Promise.resolve(null);
  return nativeUpdater.addListener("downloadProgress", listener);
}
