import type { ReactNode } from "react";

export type ChatReference = { kind: "path" | "url"; value: string };
export type ChatReferenceAnchor = HTMLElement;
export type OpenChatReference = (reference: ChatReference, anchor?: ChatReferenceAnchor) => void;

type ChatTextSegment = {
  text: string;
  reference?: ChatReference;
  code?: boolean;
};

const RESOURCE_SUFFIXES = new Set([
  "aac", "avi", "bmp", "c", "cfg", "conf", "cpp", "css", "csv", "doc", "docx", "env", "flac", "gif", "gitignore", "go", "h", "hpp", "htm", "html", "ico", "ini", "java", "jpeg", "jpg", "js", "json", "jsx", "log", "m4a", "md", "mdx", "mkv", "mov", "mp3", "mp4", "odp", "ods", "odt", "ogg", "pdf", "png", "ppt", "pptx", "ps1", "py", "rs", "scss", "sh", "sql", "svg", "toml", "ts", "tsx", "txt", "wav", "webm", "webp", "xls", "xlsx", "xml", "yaml", "yml",
]);

const POSIX_ROOT_SEGMENTS = new Set([
  "applications", "bin", "data", "dev", "etc", "home", "library", "mnt", "opt", "private", "proc", "root", "sbin", "tmp", "usr", "users", "var", "volumes",
]);

const GIT_REF_ROOTS = new Set(["origin", "heads", "remotes", "refs", "upstream"]);

const LINGUISTIC_SLASH_PHRASES = new Set([
  "a/b", "and/or", "c/o", "either/or", "he/she", "her/his", "him/her", "his/her", "i/o", "in/out", "input/output", "left/right", "max/min", "min/max", "n/a", "on/off", "output/input", "pass/fail", "plus/minus", "r/w", "read/write", "s/t", "she/he", "start/end", "tcp/ip", "true/false", "up/down", "w/o", "w/r", "write/read", "y/n", "yes/no",
  "上/下", "前/后", "成功/失败", "是/否", "文件/目录", "开/关", "开始/结束", "左/右", "保留/删除", "男/女", "输入/输出", "读/写",
]);

const BARE_CANDIDATE_PATTERN = /https?:\/\/[^\s<>"`]+|[A-Za-z]:[\\/][^\s<>"`|?*]+|~[\\/][^\s<>"`|?*]+|\/[^\s<>"`|?*]+|(?:\.{1,2}[\\/])?[\p{L}\p{N}_@().-]+(?:[\\/][^\s<>"`|?*]+)+|[\p{L}\p{N}_@().-]+\/(?![\p{L}\p{N}_@().-])|[\p{L}\p{N}_@()-]+\.[A-Za-z][A-Za-z0-9]{0,9}/giu;
const CHAT_REFERENCE_PATTERN = new RegExp(
  String.raw`\[([^\]\r\n]+)\]\(([^)\r\n]+)\)` + "|`([^`\\r\\n]+)`|" + BARE_CANDIDATE_PATTERN.source,
  "giu",
);
const HOSTNAME_PATTERN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/i;
const TERMINAL_PUNCTUATION = /[.,;!?，。；！？、]+$/u;
const MIME_TYPE_PATTERN = /^(application|audio|font|image|message|model|multipart|text|video)\/[a-z0-9!#$&^_.+-]+$/i;
const NUMERIC_SLASH_PATTERN = /^\d{1,4}[/-]\d{1,2}(?:[/-]\d{1,4})?$/;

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
  const normalized = value.replace(/#L\d+(?:C\d+)?$/i, "").replace(/:\d+(?::\d+)?$/, "");
  try {
    return decodeURIComponent(normalized);
  } catch {
    return normalized;
  }
}

function pathSegments(path: string) {
  return path.replace(/^[\\/]+/, "").replace(/[\\/]+$/, "").split(/[\\/]+/).filter((segment) => segment && segment !== "." && segment !== "~");
}

function resourceSuffix(path: string) {
  const last = pathSegments(path).at(-1) || "";
  if (last.startsWith(".") && !last.slice(1).includes(".") && RESOURCE_SUFFIXES.has(last.slice(1).toLowerCase())) {
    return last.slice(1).toLowerCase();
  }
  const dot = last.lastIndexOf(".");
  if (dot <= 0) return "";
  const suffix = last.slice(dot + 1).toLowerCase();
  return RESOURCE_SUFFIXES.has(suffix) ? suffix : "";
}

function isAnchoredPath(path: string) {
  if (/^[A-Za-z]:[\\/]/.test(path) || path.startsWith("~/") || path.startsWith("~\\") || /^\.{1,2}[\\/]/.test(path)) return true;
  if (!path.startsWith("/")) return false;
  const root = pathSegments(path)[0]?.toLowerCase();
  return Boolean(root && POSIX_ROOT_SEGMENTS.has(root));
}

function isLinguisticSlashPhrase(path: string) {
  const normalized = path.replace(/[\\/]+$/, "").toLowerCase();
  if (LINGUISTIC_SLASH_PHRASES.has(normalized)) return true;
  const segments = pathSegments(path);
  return segments.length === 2 && segments.every((segment) => /^[A-Za-z0-9]{1,2}$/.test(segment));
}

function looksLikeHostname(segment: string) {
  return Boolean(segment) && !resourceSuffix(segment) && HOSTNAME_PATTERN.test(segment);
}

function isLikelyPath(path: string, explicit: boolean) {
  if (!path || MIME_TYPE_PATTERN.test(path) || NUMERIC_SLASH_PATTERN.test(path) || isLinguisticSlashPhrase(path)) return false;
  if (/^[A-Za-z][A-Za-z0-9+.-]*:\/\//.test(path)) return false;
  const segments = pathSegments(path);
  const first = segments[0] || "";
  if (first.startsWith("@") || GIT_REF_ROOTS.has(first.toLowerCase()) || looksLikeHostname(first)) return false;
  const suffix = resourceSuffix(path);
  const hasSeparator = path.includes("/") || path.includes("\\");
  if (suffix) return true;
  if (!hasSeparator) return false;
  if (isAnchoredPath(path)) return true;
  if (/[\\/]$/.test(path) && segments.length >= 1) return true;
  return explicit && segments.length >= 2;
}

export function classifyChatReference(value: string, explicit = false): ChatReference | null {
  const normalized = normalizeCandidate(value.trim());
  if (!normalized || normalized.startsWith("#")) return null;
  if (/^https?:\/\//i.test(normalized)) {
    try {
      const url = new URL(normalized);
      return url.protocol === "http:" || url.protocol === "https:" ? { kind: "url", value: url.toString() } : null;
    } catch {
      return null;
    }
  }

  const path = normalizePathReference(normalized);
  return isLikelyPath(path, explicit) ? { kind: "path", value: path } : null;
}

function parseReferenceText(content: string, pattern: RegExp): ChatTextSegment[] {
  const segments: ChatTextSegment[] = [];
  let cursor = 0;
  for (const match of content.matchAll(new RegExp(pattern.source, pattern.flags))) {
    const index = match.index;
    if (index > cursor) segments.push({ text: content.slice(cursor, index) });
    const markdownLabel = match[1];
    const markdownTarget = match[2];
    const codeTarget = match[3];
    const raw = match[0];
    const candidate = markdownTarget || codeTarget || raw;
    const reference = classifyChatReference(candidate, Boolean(markdownTarget || codeTarget));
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

export function parseChatText(content: string): ChatTextSegment[] {
  return parseReferenceText(content, CHAT_REFERENCE_PATTERN);
}

export function parseProseChatText(content: string): ChatTextSegment[] {
  return parseReferenceText(content, BARE_CANDIDATE_PATTERN);
}

export function ChatReferenceText({
  content,
  mode = "plain",
  onOpenReference,
  referenceLabel,
}: {
  content: string;
  mode?: "plain" | "prose";
  onOpenReference?: OpenChatReference;
  referenceLabel: (value: string) => string;
}) {
  if (!onOpenReference) return <>{content}</>;
  const segments = mode === "prose" ? parseProseChatText(content) : parseChatText(content);
  const nodes: ReactNode[] = segments.map((segment, index) => {
    if (!segment.reference) return segment.text;
    return (
      <button
        type="button"
        className={`message-content-link${segment.code ? " message-content-link-code" : ""}`}
        key={`${segment.reference.kind}:${segment.reference.value}:${index}`}
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          onOpenReference(segment.reference!, event.currentTarget);
        }}
        title={referenceLabel(segment.reference.value)}
        aria-label={referenceLabel(segment.reference.value)}
      >
        {segment.text}
      </button>
    );
  });
  return <>{nodes}</>;
}

export function ChatLinkedText({
  content,
  onOpenReference,
  referenceLabel,
}: {
  content: string;
  onOpenReference?: OpenChatReference;
  referenceLabel: (value: string) => string;
}) {
  return <ChatReferenceText content={content} mode="plain" onOpenReference={onOpenReference} referenceLabel={referenceLabel} />;
}
