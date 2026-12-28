import { useRef } from "react";
import { ClipboardPaste, Copy, ExternalLink, FolderOpen, Pencil, ScanLine, Trash2, Upload } from "lucide-react";
import type { TreeItem } from "../api";
import { usePopupClose } from "../usePopupClose";
import { resourceKind } from "./resource-types";
import { useI18n } from "../i18n";

type ResourceContextMenuProps = {
  item: TreeItem;
  position: { x: number; y: number };
  root?: boolean;
  onClose: () => void;
  onRename: () => void;
  onCopyPath: () => void;
  onCopyRelativePath: () => void;
  onDelete: () => void;
  onPasteFiles?: () => void;
  pasteFilesDisabled?: boolean;
  onUploadFiles?: () => void;
  showExternalAction?: boolean;
  onOpenExternally: () => void;
  onRecognizeImage: () => void;
  imageRecognitionDisabled?: boolean;
};

export function ResourceContextMenu({ item, position, root = false, onClose, onRename, onCopyPath, onCopyRelativePath, onDelete, onPasteFiles, pasteFilesDisabled = false, onUploadFiles, showExternalAction = true, onOpenExternally, onRecognizeImage, imageRecognitionDisabled = false }: ResourceContextMenuProps) {
  const { t } = useI18n();
  const menuRef = useRef<HTMLDivElement>(null);
  const isDirectory = item.kind === "directory";
  const isRecognizableImage = !isDirectory && resourceKind(item.path) === "image" && /\.(png|jpe?g|webp)$/i.test(item.path);
  const left = Math.max(8, Math.min(position.x, window.innerWidth - 190));
  const extraActions = Number(Boolean(onPasteFiles)) + Number(Boolean(onUploadFiles));
  const top = Math.max(8, Math.min(position.y, window.innerHeight - (isRecognizableImage ? 206 : 170) - extraActions * 36));

  usePopupClose(menuRef, onClose, { capture: true });

  return <div ref={menuRef} className="resource-context-menu" role="menu" aria-label={t("preview.actionsFor", { name: item.name })} style={{ left, top }} onContextMenu={(event) => { event.preventDefault(); onClose(); }}>
    {!root && <button type="button" role="menuitem" onClick={onRename}><Pencil size={14} /> {t("preview.rename")}</button>}
    {!root && <button type="button" role="menuitem" onClick={onCopyPath}><Copy size={14} /> {t("preview.copyPath")}</button>}
    {!root && <button type="button" role="menuitem" onClick={onCopyRelativePath}><Copy size={14} /> {t("preview.copyRelative")}</button>}
    {onPasteFiles && <button type="button" role="menuitem" onClick={onPasteFiles} disabled={pasteFilesDisabled}><ClipboardPaste size={14} /> {t("preview.pasteFiles")}</button>}
    {onUploadFiles && <button type="button" role="menuitem" onClick={onUploadFiles}><Upload size={14} /> {t("preview.uploadFiles")}</button>}
    {isRecognizableImage && <button type="button" role="menuitem" onClick={onRecognizeImage} disabled={imageRecognitionDisabled} title={imageRecognitionDisabled ? t("preview.enableVision") : t("preview.recognizeImage")}><ScanLine size={14} /> {t("preview.recognizeImage")}</button>}
    {!root && <button type="button" role="menuitem" className="danger" onClick={onDelete}><Trash2 size={14} /> {t("preview.delete")}</button>}
    {showExternalAction && <div className="resource-context-menu-separator" />}
    {showExternalAction && <button type="button" role="menuitem" onClick={onOpenExternally}>{isDirectory ? <FolderOpen size={14} /> : <ExternalLink size={14} />}{isDirectory ? t("preview.openExplorer") : t("preview.openExternally")}</button>}
  </div>;
}
