import { useEffect, useRef } from "react";
import { Copy, ExternalLink, FolderOpen, Pencil, Trash2 } from "lucide-react";
import type { TreeItem } from "../api";

type ResourceContextMenuProps = {
  item: TreeItem;
  position: { x: number; y: number };
  onClose: () => void;
  onRename: () => void;
  onCopyPath: () => void;
  onDelete: () => void;
  onOpenExternally: () => void;
};

export function ResourceContextMenu({ item, position, onClose, onRename, onCopyPath, onDelete, onOpenExternally }: ResourceContextMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null);
  const isDirectory = item.kind === "directory";
  const left = Math.max(8, Math.min(position.x, window.innerWidth - 190));
  const top = Math.max(8, Math.min(position.y, window.innerHeight - 138));

  useEffect(() => {
    function closeOnPointerDown(event: PointerEvent) {
      if (!menuRef.current?.contains(event.target as Node)) onClose();
    }
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    document.addEventListener("pointerdown", closeOnPointerDown, true);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnPointerDown, true);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [onClose]);

  return <div ref={menuRef} className="resource-context-menu" role="menu" aria-label={`Actions for ${item.name}`} style={{ left, top }} onContextMenu={(event) => { event.preventDefault(); onClose(); }}>
    <button type="button" role="menuitem" onClick={onRename}><Pencil size={14} /> Rename</button>
    <button type="button" role="menuitem" onClick={onCopyPath}><Copy size={14} /> Copy path</button>
    <button type="button" role="menuitem" className="danger" onClick={onDelete}><Trash2 size={14} /> Delete</button>
    <div className="resource-context-menu-separator" />
    <button type="button" role="menuitem" onClick={onOpenExternally}>{isDirectory ? <FolderOpen size={14} /> : <ExternalLink size={14} />}{isDirectory ? "Open in file explorer" : "Open externally"}</button>
  </div>;
}
