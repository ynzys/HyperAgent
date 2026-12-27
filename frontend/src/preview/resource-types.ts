export type ResourceSource = "project" | "local" | "attachment";
export type TerminalCommandRequest = { id: string; command: string };

export type ResourceTab = {
  id: string;
  kind: "file" | "web" | "terminal";
  path: string;
  name: string;
  url?: string;
  source?: ResourceSource;
  terminalNumber?: number;
  terminalCommandRequest?: TerminalCommandRequest;
  // Message attachments are preview-only blobs, never project files.
  previewUrl?: string;
};

export type ResourceKind = "markdown" | "html" | "text" | "canvas" | "image" | "audio" | "video" | "pdf" | "office" | "unknown";

const suffixes = (path: string) => path.toLowerCase().split(".").pop() || "";

export function resourceKind(path: string): ResourceKind {
  const suffix = suffixes(path);
  if (["md", "mdx"].includes(suffix)) return "markdown";
  if (suffix === "excalidraw") return "canvas";
  if (["html", "htm"].includes(suffix)) return "html";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico"].includes(suffix)) return "image";
  if (["mp3", "wav", "ogg", "oga", "opus", "weba", "m4a", "flac", "aac"].includes(suffix)) return "audio";
  if (["mp4", "webm", "mov", "mkv", "avi", "mpeg", "mpg"].includes(suffix)) return "video";
  if (suffix === "pdf") return "pdf";
  if (["doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp"].includes(suffix)) return "office";
  if (["txt", "py", "ts", "tsx", "js", "jsx", "json", "yaml", "yml", "toml", "ini", "cfg", "conf", "css", "scss", "xml", "csv", "sql", "sh", "ps1", "rs", "go", "java", "c", "h", "cpp", "hpp", "log", "env", "gitignore"].includes(suffix)) return "text";
  return "unknown";
}

export function isEditableResource(kind: ResourceKind) {
  return kind === "markdown" || kind === "html" || kind === "text";
}

export function isEditableTextEncoding(encoding?: string | null) {
  return !encoding || encoding === "utf-8" || encoding === "utf-8-sig" || encoding === "gbk" || encoding === "gb18030" || encoding === "utf-16";
}
