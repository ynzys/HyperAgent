/** A request from any UI surface to open a resource in the preview workspace. */
export type PreviewOpenRequest =
  | { kind: "path"; path: string; requestId: string; anchor?: HTMLElement }
  | { kind: "web"; url: string; requestId: string }
  | { kind: "terminal"; action: "open" | "close" | "switch" | "run"; terminalIndex?: number; command?: string; requestId: string };

export function isAbsoluteChatPath(path: string) {
  return /^[A-Za-z]:[\\/]/.test(path) || path.startsWith("/") || path.startsWith("~/") || path.startsWith("~\\");
}

function pathParts(path: string) {
  return path.replaceAll("\\", "/").replace(/\/+$/, "").split("/").filter(Boolean);
}

export function relativeToProject(projectRoot: string, path: string) {
  const rootParts = pathParts(projectRoot);
  const targetParts = pathParts(path);
  if (!rootParts.length || targetParts.length < rootParts.length) return null;
  for (let index = 0; index < rootParts.length; index += 1) {
    if (rootParts[index].toLowerCase() !== targetParts[index].toLowerCase()) return null;
  }
  return targetParts.slice(rootParts.length).join("/") || ".";
}

export function joinProjectPath(projectRoot: string, relative: string) {
  const separator = projectRoot.includes("\\") ? "\\" : "/";
  const root = projectRoot.replace(/[\\/]+$/, "");
  const child = relative.replaceAll("/", separator).replace(/^[\\/]+/, "");
  return child ? `${root}${separator}${child}` : root;
}

export function chatPreviewPathCandidates(path: string, projectRoot?: string | null) {  const trimmed = path.trim();
  const candidates: string[] = [];
  const add = (value: string | null | undefined) => {
    if (value && !candidates.includes(value)) candidates.push(value);
  };
  const relative = projectRoot ? relativeToProject(projectRoot, trimmed) : null;
  // A path inside the project resolves as the project's own resource first, so
  // an absolute spelling still opens the editable project tab instead of the
  // read-only local one. `.` is the project root itself.
  if (relative === ".") add(".");
  else if (relative) add(relative);
  add(trimmed);
  add(trimmed.replaceAll("\\", "/"));
  if (projectRoot && !relative && !isAbsoluteChatPath(trimmed)) add(joinProjectPath(projectRoot, trimmed));
  if (trimmed.startsWith("/") || trimmed.startsWith("\\")) add(trimmed.replace(/^[\\/]+/, ""));
  return candidates;
}

/** Whether a chat link points at the project root itself, which has no preview of its own. */
export function isProjectRootChatPath(path: string, projectRoot?: string | null) {
  return chatPreviewPathCandidates(path, projectRoot)[0] === ".";
}
