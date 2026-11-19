import { useRef } from "react";
import { Copy, ExternalLink, FolderOpen, Pencil, ScanLine, Trash2 } from "lucide-react";
import type { TreeItem } from "../api";
import { usePopupClose } from "../usePopupClose";
import { resourceKind } from "./resource-types";
import { useI18n } from "../i18n";

type ResourceContextMenuProps = {
  item: TreeItem;
  position: { x: number; y: number };
  onClose: () => void;
  onRename: () => void;
  onCopyPath: () => void;
  onCopyRelativePath: () => void;
  onDelete: () => void;
  showExternalAction?: boolean;
  onOpenExternally: () => void;
  onRecognizeImage: () => void;
  imageRecognitionDisabled?: boolean;
};

export function ResourceContextMenu({ item, position, onClose, onRename, onCopyPath, onCopyRelativePath, onDelete, showExternalAction = true, onOpenExternally, onRecognizeImage, imageRecognitionDisabled = false }: ResourceContextMenuProps) {
  const { t } = useI18n();
  const menuRef = useRef<HTMLDivElement>(null);
  const isDirectory = item.kind === "directory";
  const isRecognizableImage = !isDirectory && resourceKind(item.path) === "image" && /\.(png|jpe?g|webp)$/i.test(item.path);
  const left = Math.max(8, Math.min(position.x, window.innerWidth - 190));
  const top = Math.max(8, Math.min(position.y, window.innerHeight - (isRecognizableImage ? 206 : 170)));

  usePopupClose(menuRef, onClose, { capture: true });

  return <div ref={menuRef} className="resource-context-menu" role="menu" aria-label={t("preview.actionsFor", { name: item.name })} style={{ left, top }} onContextMenu={(event) => { event.preventDefault(); onClose(); }}>
    <button type="button" role="menuitem" onClick={onRename}><Pencil size={14} /> {t("preview.rename")}</button>
    <button type="button" role="menuitem" onClick={onCopyPath}><Copy size={14} /> {t("preview.copyPath")}</button>
    <button type="button" role="menuitem" onClick={onCopyRelativePath}><Copy size={14} /> {t("preview.copyRelative")}</button>
    {isRecognizableImage && <button type="button" role="menuitem" onClick={onRecognizeImage} disabled={imageRecognitionDisabled} title={imageRecognitionDisabled ? t("preview.enableVision") : t("preview.recognizeImage")}><ScanLine size={14} /> {t("preview.recognizeImage")}</button>}
    <button type="button" role="menuitem" className="danger" onClick={onDelete}><Trash2 size={14} /> {t("preview.delete")}</button>
    <div className="resource-context-menu-separator" />
    {showExternalAction && <button type="button" role="menuitem" onClick={onOpenExternally}>{isDirectory ? <FolderOpen size={14} /> : <ExternalLink size={14} />}{isDirectory ? t("preview.openExplorer") : t("preview.openExternally")}</button>}
  </div>;
}
