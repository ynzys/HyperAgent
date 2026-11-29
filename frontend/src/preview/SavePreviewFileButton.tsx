import { useState } from "react";
import { Download, FileDown } from "lucide-react";
import { Capacitor } from "@capacitor/core";
import { Directory, Filesystem } from "@capacitor/filesystem";
import { Share } from "@capacitor/share";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { api } from "../api";
import { useI18n } from "../i18n";
import { IS_DESKTOP_MODE, IS_WEB_MODE, viteEnvName } from "../product";
import type { ResourceTab } from "./resource-types";

const IS_MOBILE_APP = import.meta.env[viteEnvName("MOBILE_APP")] === "true";

function safeFileName(name: string) {
  const fileName = name.replaceAll("\\", "/").split("/").pop();
  return fileName && fileName !== "." && fileName !== ".." ? fileName : "file";
}

function blobToBase64(file: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        reject(new Error("Unable to read file data"));
        return;
      }
      resolve(reader.result.slice(reader.result.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error || new Error("Unable to read file data"));
    reader.readAsDataURL(file);
  });
}

export function SavePreviewFileButton({ tab, projectId, className }: { tab: ResourceTab; projectId: string; className?: string }) {
  const { t } = useI18n();
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  const desktopSave = IS_DESKTOP_MODE && !IS_MOBILE_APP && isTauri();
  const nativeMobileSave = !desktopSave && Capacitor.isNativePlatform();
  const label = desktopSave ? t("preview.saveAsFile") : nativeMobileSave ? t("preview.saveToDevice") : t("preview.downloadFile");

  async function saveFile() {
    if (saving) return;
    setSaving(true);
    setStatus(nativeMobileSave ? t("preview.downloadingFile") : "");
    try {
      const fileName = safeFileName(tab.name);
      const url = tab.previewUrl || (tab.source === "local"
        ? api.localPreviewBlobUrl(tab.path)
        : api.resourceBlobUrl(projectId, tab.path));
      if (nativeMobileSave && Capacitor.getPlatform() === "ios" && /^https:\/\//i.test(url)) {
        const saved = await api.downloadBinaryFile(url, fileName);
        setStatus(t("preview.preparingFileShare"));
        try {
          await Share.share({ files: [saved.uri], title: fileName, dialogTitle: fileName });
        } catch (error) {
          await saved.dispose();
          throw error;
        }
        setStatus(t("preview.fileShareReady"));
        return;
      }
      const file = await api.fetchBinaryUrl(url);

      if (desktopSave) {
        const bytes = Array.from(new Uint8Array(await file.arrayBuffer()));
        const savedPath = await invoke<string | null>("save_preview_file", { fileName, fileData: bytes, title: label });
        if (!savedPath) return;
      } else if (nativeMobileSave) {
        setStatus(t("preview.preparingFileShare"));
        const path = `preview-downloads/${Date.now()}/${fileName}`;
        const saved = await Filesystem.writeFile({ path, data: await blobToBase64(file), directory: Directory.Cache, recursive: true });
        await Share.share({ files: [saved.uri], title: fileName, dialogTitle: fileName });
        setStatus(t("preview.fileShareReady"));
      } else {
        const objectUrl = URL.createObjectURL(file);
        const anchor = document.createElement("a");
        anchor.href = objectUrl;
        anchor.download = fileName;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
      }
    } catch (error) {
      setStatus(error instanceof Error && error.message ? `${t("preview.fileSaveFailed")}: ${error.message}` : t("preview.fileSaveFailed"));
    } finally {
      setSaving(false);
    }
  }

  return <>
    <button type="button" className={className} onClick={() => void saveFile()} disabled={saving} title={label} aria-label={label}>
      {desktopSave ? <FileDown size={15} aria-hidden="true" /> : <Download size={15} aria-hidden="true" />}
    </button>
    {status && <span className={`resource-save-status${nativeMobileSave ? " mobile-save-status" : ""}`} role="status" aria-live="polite">{status}</span>}
  </>;
}
