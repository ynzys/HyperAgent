import { File, Folder, FolderOpen } from "lucide-react";
import type { TreeItem } from "../api";

type ResourceTreeProps = {
  items: TreeItem[];
  expanded: Set<string>;
  children: Record<string, TreeItem[]>;
  selectedPath: string | null;
  showHiddenFiles: boolean;
  onToggleDirectory: (item: TreeItem) => void;
  onOpenFile: (item: TreeItem) => void;
  onContextMenu: (item: TreeItem, position: { x: number; y: number }) => void;
  depth?: number;
};

export function ResourceTree({ items, expanded, children, selectedPath, showHiddenFiles, onToggleDirectory, onOpenFile, onContextMenu, depth = 0 }: ResourceTreeProps) {
  return <>{items.filter((item) => showHiddenFiles || !item.name.startsWith(".")).map((item) => {
    const directory = item.kind === "directory";
    const open = expanded.has(item.path);
    return <div key={item.path}>
      <button type="button" className={`resource-tree-row${selectedPath === item.path ? " selected" : ""}`} style={{ paddingLeft: 10 + depth * 14 }} onClick={() => directory ? onToggleDirectory(item) : onOpenFile(item)} onContextMenu={(event) => { event.preventDefault(); onContextMenu(item, { x: event.clientX, y: event.clientY }); }} title={item.path}>
        <span className="resource-tree-icon">{directory ? (open ? <FolderOpen size={15} /> : <Folder size={15} />) : <File size={14} />}</span>
        <span>{item.name}</span>
      </button>
      {directory && open && <ResourceTree items={children[item.path] || []} expanded={expanded} children={children} selectedPath={selectedPath} showHiddenFiles={showHiddenFiles} onToggleDirectory={onToggleDirectory} onOpenFile={onOpenFile} onContextMenu={onContextMenu} depth={depth + 1} />}
    </div>;
  })}</>;
}
