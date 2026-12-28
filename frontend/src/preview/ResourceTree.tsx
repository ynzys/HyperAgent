import { File, Folder, FolderOpen } from "lucide-react";
import type { TreeItem } from "../api";
import { useI18n } from "../i18n";

type ResourceTreeProps = {
  items: TreeItem[];
  expanded: Set<string>;
  children: Record<string, TreeItem[]>;
  nextOffsets: Record<string, number | null>;
  selectedPath: string | null;
  highlightedPath?: string | null;
  showHiddenFiles: boolean;
  onToggleDirectory: (item: TreeItem) => void;
  onOpenFile: (item: TreeItem) => void;
  onContextMenu: (item: TreeItem, position: { x: number; y: number }) => void;
  onLoadMore: (path: string) => void;
  path?: string;
  depth?: number;
};

export function ResourceTree({ items, expanded, children, nextOffsets, selectedPath, highlightedPath = null, showHiddenFiles, onToggleDirectory, onOpenFile, onContextMenu, onLoadMore, path = "", depth = 0 }: ResourceTreeProps) {
  const { t } = useI18n();
  return <>{items.filter((item) => showHiddenFiles || !item.name.startsWith(".")).map((item) => {
    const directory = item.kind === "directory";
    const open = expanded.has(item.path);
    return <div key={item.path}>
      <button type="button" data-paste-directory={directory ? item.path : undefined} className={`resource-tree-row${selectedPath === item.path ? " selected" : ""}${highlightedPath === item.path ? " revealed" : ""}`} style={{ paddingLeft: 10 + depth * 14 }} onClick={() => directory ? onToggleDirectory(item) : onOpenFile(item)} onContextMenu={(event) => { event.preventDefault(); onContextMenu(item, { x: event.clientX, y: event.clientY }); }} title={item.path}>
        <span className="resource-tree-icon">{directory ? (open ? <FolderOpen size={15} /> : <Folder size={15} />) : <File size={14} />}</span>
        <span>{item.name}</span>
      </button>
      {directory && open && <ResourceTree items={children[item.path] || []} expanded={expanded} children={children} nextOffsets={nextOffsets} selectedPath={selectedPath} highlightedPath={highlightedPath} showHiddenFiles={showHiddenFiles} onToggleDirectory={onToggleDirectory} onOpenFile={onOpenFile} onContextMenu={onContextMenu} onLoadMore={onLoadMore} path={item.path} depth={depth + 1} />}
      </div>;
  })}{nextOffsets[path] !== undefined && nextOffsets[path] !== null && <button type="button" className="resource-tree-load-more" onClick={() => onLoadMore(path)}>{t("preview.loadMore")}</button>}</>;
}
