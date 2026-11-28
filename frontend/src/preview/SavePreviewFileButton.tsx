import { useState } from "react";
import { Download, FileDown } from "lucide-react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { api } from "../api";
import { useI18n } from "../i18n";
import { IS_DESKTOP_MODE, IS_WEB_MODE, viteEnvName } from "../product";
import type { ResourceTab } from "./resource-types";

const IS_MOBILE_APP = import.meta.env[viteEnvName("MOBILE_APP")] === "true";

function safeFileName(name: string) {
  return name.replaceAll("\\", "/").split("/").pop() || "file";
}

export function SavePreviewFileButton({ tab, projectId, className }: { tab: ResourceTab; projectId: string; className?: string }) {
  const { t } = useI18n();
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  const desktopSave = IS_DESKTOP_MODE && !IS_MOBILE_APP && isTauri();
  const label = desktopSave ? t("preview.saveAsFile") : t("preview.downloadFile");

  async function saveFile() {
    if (saving) return;
    setSaving(true);
    setStatus("");
    try {
      const fileName = safeFileName(tab.name);
      const url = tab.previewUrl || (tab.source === "local"
        ? api.localPreviewBlobUrl(tab.path)
        : api.resourceBlobUrl(projectId, tab.path));
      const response = await fetch(url, { credentials: IS_WEB_MODE || IS_MOBILE_APP ? "include" : "omit" });
      if (!response.ok) throw new Error(t("preview.fileSaveFailed"));
      const file = await response.blob();

      if (desktopSave) {
        const bytes = Array.from(new Uint8Array(await file.arrayBuffer()));
        const savedPath = await invoke<string | null>("save_preview_file", { fileName, fileData: bytes, title: label });
        if (!savedPath) return;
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
    } catch {
      setStatus(t("preview.fileSaveFailed"));
    } finally {
      setSaving(false);
    }
  }

  return <>
    <button type="button" className={className} onClick={() => void saveFile()} disabled={saving} title={label} aria-label={label}>
      {desktopSave ? <FileDown size={15} aria-hidden="true" /> : <Download size={15} aria-hidden="true" />}
    </button>
    {status && <span className="resource-save-status" role="status" aria-live="polite">{status}</span>}
  </>;
}
