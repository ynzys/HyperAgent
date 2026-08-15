import { useRef } from "react";
import { Copy, ExternalLink, FolderOpen, Pencil, ScanLine, Trash2 } from "lucide-react";
import type { TreeItem } from "../api";
import { usePopupClose } from "../usePopupClose";
import { resourceKind } from "./resource-types";

type ResourceContextMenuProps = {
  item: TreeItem;
  position: { x: number; y: number };
  onClose: () => void;
  onRename: () => void;
  onCopyPath: () => void;
  onDelete: () => void;
  onOpenExternally: () => void;
  onRecognizeImage: () => void;
  imageRecognitionDisabled?: boolean;
};

export function ResourceContextMenu({ item, position, onClose, onRename, onCopyPath, onDelete, onOpenExternally, onRecognizeImage, imageRecognitionDisabled = false }: ResourceContextMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null);
  const isDirectory = item.kind === "directory";
  const isRecognizableImage = !isDirectory && resourceKind(item.path) === "image" && /\.(png|jpe?g|webp)$/i.test(item.path);
  const left = Math.max(8, Math.min(position.x, window.innerWidth - 190));
  const top = Math.max(8, Math.min(position.y, window.innerHeight - (isRecognizableImage ? 174 : 138)));

  usePopupClose(menuRef, onClose, { capture: true });

  return <div ref={menuRef} className="resource-context-menu" role="menu" aria-label={`Actions for ${item.name}`} style={{ left, top }} onContextMenu={(event) => { event.preventDefault(); onClose(); }}>
    <button type="button" role="menuitem" onClick={onRename}><Pencil size={14} /> Rename</button>
    <button type="button" role="menuitem" onClick={onCopyPath}><Copy size={14} /> Copy path</button>
    {isRecognizableImage && <button type="button" role="menuitem" onClick={onRecognizeImage} disabled={imageRecognitionDisabled} title={imageRecognitionDisabled ? "Enable Visual input for the selected model to recognize images" : "Recognize this image"}><ScanLine size={14} /> Recognize image</button>}
    <button type="button" role="menuitem" className="danger" onClick={onDelete}><Trash2 size={14} /> Delete</button>
    <div className="resource-context-menu-separator" />
    <button type="button" role="menuitem" onClick={onOpenExternally}>{isDirectory ? <FolderOpen size={14} /> : <ExternalLink size={14} />}{isDirectory ? "Open in file explorer" : "Open externally"}</button>
  </div>;
}
