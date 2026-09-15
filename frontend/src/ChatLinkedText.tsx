import type { ReactNode } from "react";

export type ChatReference = { kind: "path" | "url"; value: string };

type ChatTextSegment = {
  text: string;
  reference?: ChatReference;
  code?: boolean;
};

const RESOURCE_SUFFIXES = new Set([
  "aac", "avi", "bmp", "c", "cfg", "conf", "cpp", "css", "csv", "doc", "docx", "env", "flac", "gif", "gitignore", "go", "h", "hpp", "htm", "html", "ico", "ini", "java", "jpeg", "jpg", "js", "json", "jsx", "log", "m4a", "md", "mdx", "mkv", "mov", "mp3", "mp4", "odp", "ods", "odt", "ogg", "pdf", "png", "ppt", "pptx", "ps1", "py", "rs", "scss", "sh", "sql", "svg", "toml", "ts", "tsx", "txt", "wav", "webm", "webp", "xls", "xlsx", "xml", "yaml", "yml",
]);

const CHAT_REFERENCE_PATTERN = /\[([^\]\r\n]+)\]\(([^)\r\n]+)\)|`([^`\r\n]+)`|https?:\/\/[^\s<>"`]+|[A-Za-z]:[\\/][^\s<>"`|?*]+|~[\\/][^\s<>"`|?*]+|\/[^\s<>"`|?*]+|(?:\.{1,2}[\\/])?[\p{L}\p{N}_@().-]+(?:[\\/][^\s<>"`|?*]+)+|[\p{L}\p{N}_@()-]+\.[A-Za-z][A-Za-z0-9]{0,9}/giu;
const TERMINAL_PUNCTUATION = /[.,;!?，。；！？、]+$/u;

function trimUnbalancedClosers(value: string) {
  let result = value;
  const pairs: Array<[string, string]> = [["(", ")"], ["[", "]"], ["{", "}"]];
  let changed = true;
  while (changed && result) {
    changed = false;
    for (const [opening, closing] of pairs) {
      if (!result.endsWith(closing)) continue;
      const openingCount = result.split(opening).length - 1;
      const closingCount = result.split(closing).length - 1;
      if (closingCount > openingCount) {
        result = result.slice(0, -1);
        changed = true;
      }
    }
  }
  return result;
}

function normalizeCandidate(value: string) {
  return trimUnbalancedClosers(value.replace(TERMINAL_PUNCTUATION, ""));
}

function normalizePathReference(value: string) {
  return value.replace(/#L\d+(?:C\d+)?$/i, "").replace(/:\d+(?::\d+)?$/, "");
}

function classifyReference(value: string, explicit = false): ChatReference | null {
  const normalized = normalizeCandidate(value.trim());
  if (/^https?:\/\//i.test(normalized)) {
    try {
      const url = new URL(normalized);
      return url.protocol === "http:" || url.protocol === "https:" ? { kind: "url", value: url.toString() } : null;
    } catch {
      return null;
    }
  }

  const path = normalizePathReference(normalized);
  const suffix = path.split(/[\\/]/).pop()?.split(".").pop()?.toLowerCase() || "";
  const hasPathSeparator = path.includes("/") || path.includes("\\");
  if (/^\d{1,4}[/-]\d{1,2}[/-]\d{1,4}$/.test(path)) return null;
  if (!hasPathSeparator && !RESOURCE_SUFFIXES.has(suffix)) return null;
  if (/^[A-Za-z][A-Za-z0-9+.-]*:\/\//.test(path)) return null;
  const isAbsoluteOrExplicit = /^[A-Za-z]:[\\/]/.test(path) || path.startsWith("~/") || path.startsWith("~\\") || path.startsWith("/") || /^\.{1,2}[\\/]/.test(path);
  if (!explicit && !isAbsoluteOrExplicit && /[^\x00-\x7F]/.test(path) && !RESOURCE_SUFFIXES.has(suffix) && !/[\\/]$/.test(path)) return null;
  return { kind: "path", value: path };
}

export function parseChatText(content: string): ChatTextSegment[] {
  const segments: ChatTextSegment[] = [];
  let cursor = 0;
  for (const match of content.matchAll(CHAT_REFERENCE_PATTERN)) {
    const index = match.index;
    if (index > cursor) segments.push({ text: content.slice(cursor, index) });
    const markdownLabel = match[1];
    const markdownTarget = match[2];
    const codeTarget = match[3];
    const raw = match[0];
    const candidate = markdownTarget || codeTarget || raw;
    const reference = classifyReference(candidate, Boolean(markdownTarget || codeTarget));
    if (!reference) {
      segments.push({ text: raw });
    } else if (markdownTarget) {
      segments.push({ text: markdownLabel, reference });
    } else {
      const normalizedDisplay = normalizeCandidate(candidate);
      segments.push({ text: normalizedDisplay, reference, code: Boolean(codeTarget) });
      const suffixStart = codeTarget ? raw.length : normalizedDisplay.length;
      if (!codeTarget && suffixStart < raw.length) segments.push({ text: raw.slice(suffixStart) });
    }
    cursor = index + raw.length;
  }
  if (cursor < content.length) segments.push({ text: content.slice(cursor) });
  return segments;
}

export function ChatLinkedText({ content, onOpenReference, referenceLabel }: { content: string; onOpenReference?: (reference: ChatReference) => void; referenceLabel: (value: string) => string }) {
  if (!onOpenReference) return <>{content}</>;
  const nodes: ReactNode[] = parseChatText(content).map((segment, index) => {
    if (!segment.reference) return segment.text;
    return <button type="button" className={`message-content-link${segment.code ? " message-content-link-code" : ""}`} key={`${segment.reference.kind}:${segment.reference.value}:${index}`} onClick={() => onOpenReference(segment.reference!)} title={referenceLabel(segment.reference.value)} aria-label={referenceLabel(segment.reference.value)}>{segment.text}</button>;
  });
  return <>{nodes}</>;
}
