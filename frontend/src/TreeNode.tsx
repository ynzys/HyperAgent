import { TreeItem } from "./api";
import "./TreeNode.css";

export function TreeNode({ item, depth, expanded, children, onToggle }: { item: TreeItem; depth: number; expanded: Set<string>; children: Record<string, TreeItem[]>; onToggle: (item: TreeItem) => void }) {
  const isDirectory = item.kind === "directory";
  const isOpen = expanded.has(item.path);
  return (
    <div>
      <button className="tree-row" style={{ paddingLeft: 12 + depth * 16 }} onClick={() => isDirectory && onToggle(item)}>
        <span className="tree-arrow">{isDirectory ? (isOpen ? "v" : ">") : ""}</span>
        <span className={isDirectory ? "folder" : "file"}>{item.name}</span>
      </button>
      {isDirectory && isOpen && (children[item.path] || []).map((child) => (
        <TreeNode key={child.path} item={child} depth={depth + 1} expanded={expanded} children={children} onToggle={onToggle} />
      ))}
    </div>
  );
}
