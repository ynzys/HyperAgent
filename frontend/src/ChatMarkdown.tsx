import { Children, createContext, memo, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import type { PluggableList } from "unified";
import { ChatReferenceText, classifyChatReference, type ChatReference, type OpenChatReference } from "./ChatLinkedText";
import "katex/dist/katex.min.css";
import "./ChatMarkdown.css";

type OpenReference = OpenChatReference;

/** Latest callbacks, read through a stable identity so memoized pieces never re-render for a new closure. */
interface ChatMarkdownActions {
  onOpenReference?: OpenReference | undefined;
  referenceLabel: (value: string) => string;
  imageLabel: (value: string) => string;
}

interface ChatMarkdownLabels {
  copyLabel: string;
  copiedLabel: string;
}

const ChatMarkdownActionsContext = createContext<ChatMarkdownActions>({
  referenceLabel: (value) => value,
  imageLabel: (value) => value,
});

const ChatMarkdownLabelsContext = createContext<ChatMarkdownLabels>({
  copyLabel: "Copy code",
  copiedLabel: "Copied",
});

function useMarkdownActions() {
  const actions = useContext(ChatMarkdownActionsContext);
  const { copyLabel, copiedLabel } = useContext(ChatMarkdownLabelsContext);
  return { ...actions, copyLabel, copiedLabel };
}

function transformChatUrl(value: string) {
  return classifyChatReference(value, true) ? value : "";
}

const REMARK_PLUGINS = [remarkGfm, remarkMath];
const REHYPE_PLUGINS: PluggableList = [[rehypeKatex, { throwOnError: false }]];

/**
 * A list item, blockquote, table row, or indented continuation: never a cut point.
 * CommonMark allows up to three leading spaces before a list or quote marker, and
 * nested lists use them, so they have to be recognised as structural too.
 */
const STRUCTURAL_LINE = /^(?: {0,3}(?:[-*+]|\d+[.)])(?:\s|$)| {0,3}>| {0,3}\||(?:\t| {4,})\S)/;
const FENCE_LINE = /^(`{3,}|~{3,})/;

/**
 * End offset of the last block that can no longer change while text streams in,
 * or 0 when nothing is stable yet.
 *
 * Only blank-line and closing-fence boundaries are used, and only between plain
 * blocks: a list, table, or blockquote can continue across a blank line, so those
 * are skipped. The final block always stays unstable because appended text can
 * still reshape it.
 */
export function frozenBoundary(text: string): number {
  const candidates: number[] = [];
  const lines = text.split("\n");
  let fence: { marker: string; length: number; topLevel: boolean } | null = null;
  let offset = 0;
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index] ?? "";
    offset += line.length + 1;
    const fenceMatch = FENCE_LINE.exec(line.trimStart());
    if (fenceMatch) {
      const run = fenceMatch[1]!;
      const topLevel = line === line.trimStart();
      if (fence === null) fence = { marker: run[0]!, length: run.length, topLevel };
      else if (run[0] === fence.marker && run.length >= fence.length) {
        const openedTopLevel = fence.topLevel;
        fence = null;
        // A closed fence is a complete block, but only when both fences sit outside
        // any container: an indented fence belongs to the list or quote it is in, and
        // cutting after it would split that container into two.
        if (openedTopLevel && topLevel) candidates.push(offset);
      }
      continue;
    }
    if (fence !== null) continue;
    if (line.trim() !== "") continue;
    const previous = lines[index - 1] ?? "";
    const next = lines.slice(index + 1).find((candidate) => candidate.trim() !== "");
    if (next === undefined) continue;
    if (STRUCTURAL_LINE.test(previous) || STRUCTURAL_LINE.test(next)) continue;
    candidates.push(offset);
  }
  return candidates.length > 0 ? candidates[candidates.length - 1]! : 0;
}

function codeText(children: ReactNode) {
  return Children.toArray(children)
    .map((child) => (typeof child === "string" || typeof child === "number" ? String(child) : ""))
    .join("")
    .replace(/\n$/, "");
}

function stop(event: { preventDefault(): void; stopPropagation(): void }) {
  event.preventDefault();
  event.stopPropagation();
}

function LinkedText({ children }: { children?: ReactNode }) {
  const { onOpenReference, referenceLabel } = useMarkdownActions();
  const items = Children.toArray(children);
  return (
    <>
      {items.map((child, index) => (
        typeof child === "string"
          ? <ChatReferenceText key={index} content={child} mode="prose" onOpenReference={onOpenReference} referenceLabel={referenceLabel} />
          : <span key={index}>{child}</span>
      ))}
    </>
  );
}

function MarkdownP({ children }: { children?: ReactNode }) {
  return <p><LinkedText>{children}</LinkedText></p>;
}

function MarkdownLi({ children }: { children?: ReactNode }) {
  return <li><LinkedText>{children}</LinkedText></li>;
}

function MarkdownTd({ children }: { children?: ReactNode }) {
  return <td><LinkedText>{children}</LinkedText></td>;
}

function MarkdownTh({ children }: { children?: ReactNode }) {
  return <th><LinkedText>{children}</LinkedText></th>;
}

function MarkdownH1({ children }: { children?: ReactNode }) {
  return <h1><LinkedText>{children}</LinkedText></h1>;
}

function MarkdownH2({ children }: { children?: ReactNode }) {
  return <h2><LinkedText>{children}</LinkedText></h2>;
}

function MarkdownH3({ children }: { children?: ReactNode }) {
  return <h3><LinkedText>{children}</LinkedText></h3>;
}

function MarkdownH4({ children }: { children?: ReactNode }) {
  return <h4><LinkedText>{children}</LinkedText></h4>;
}

function MarkdownH5({ children }: { children?: ReactNode }) {
  return <h5><LinkedText>{children}</LinkedText></h5>;
}

function MarkdownH6({ children }: { children?: ReactNode }) {
  return <h6><LinkedText>{children}</LinkedText></h6>;
}

function MarkdownStrong({ children }: { children?: ReactNode }) {
  return <strong><LinkedText>{children}</LinkedText></strong>;
}

function MarkdownEm({ children }: { children?: ReactNode }) {
  return <em><LinkedText>{children}</LinkedText></em>;
}

function MarkdownDel({ children }: { children?: ReactNode }) {
  return <del><LinkedText>{children}</LinkedText></del>;
}

function MarkdownBlockquote({ children }: { children?: ReactNode }) {
  return <blockquote><LinkedText>{children}</LinkedText></blockquote>;
}

function MarkdownPre({ children }: { children?: ReactNode }) {
  return <>{children}</>;
}

function ChatCodeBlock({ code, language }: { code: string; language?: string }) {
  const { copyLabel, copiedLabel } = useMarkdownActions();
  const [copied, setCopied] = useState(false);

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2_000);
    } catch {
      // Clipboard access can be unavailable in an embedded or non-secure surface.
    }
  }

  return (
    <div className="message-code-block">
      <div className="message-code-block-chrome">
        <span className="message-code-block-lang">{language || ""}</span>
        <button type="button" className="message-code-block-copy" onClick={() => void copyCode()} title={copied ? copiedLabel : copyLabel} aria-label={copied ? copiedLabel : copyLabel}>
          {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
        </button>
      </div>
      <pre><code className={language ? `language-${language}` : undefined}>{code}</code></pre>
    </div>
  );
}

function MarkdownCode({ className, children }: { className?: string; children?: ReactNode }) {
  const { onOpenReference, referenceLabel } = useMarkdownActions();
  const text = codeText(children);
  const language = /language-([\w+-]+)/.exec(className || "")?.[1];
  if (className || text.includes("\n")) return <ChatCodeBlock code={text} language={language} />;
  const reference = classifyChatReference(text, true);
  if (reference && onOpenReference) {
    return (
      <button
        type="button"
        className="message-content-link message-content-link-code"
        onClick={(event) => {
          stop(event);
          onOpenReference(reference, event.currentTarget);
        }}
        title={referenceLabel(reference.value)}
        aria-label={referenceLabel(reference.value)}
      >
        {text}
      </button>
    );
  }
  return <code>{text}</code>;
}

function MarkdownAnchor({ href, children }: { href?: string; children?: ReactNode }) {
  const { onOpenReference, referenceLabel } = useMarkdownActions();
  const reference = href ? classifyChatReference(href, true) : null;
  if (!reference || !onOpenReference) return <span>{children}</span>;
  return (
    <button
      type="button"
      className="message-content-link"
      onClick={(event) => {
        stop(event);
        onOpenReference(reference, event.currentTarget);
      }}
      title={referenceLabel(reference.value)}
      aria-label={referenceLabel(reference.value)}
    >
      {children}
    </button>
  );
}

function MarkdownImage({ src, alt }: { src?: string; alt?: string }) {
  const { onOpenReference, referenceLabel, imageLabel } = useMarkdownActions();
  const reference = src ? classifyChatReference(src, true) : null;
  if (!reference) return alt ? <span>{alt}</span> : null;
  // Remote images are not fetched while rendering: a model-authored URL would
  // leak the reader's address to that host. The link opens in the preview rail.
  if (!onOpenReference) return <span>{alt || reference.value}</span>;
  return (
    <button
      type="button"
      className="message-content-link"
      onClick={(event) => {
        stop(event);
        onOpenReference(reference, event.currentTarget);
      }}
      title={reference.kind === "url" ? imageLabel(reference.value) : referenceLabel(reference.value)}
      aria-label={reference.kind === "url" ? imageLabel(reference.value) : referenceLabel(reference.value)}
    >
      {alt || reference.value}
    </button>
  );
}

// Module-level table: react-markdown remounts any subtree whose component
// identity changes between renders, and a remount between pointerdown and
// mousedown makes the browser drop the synthesized click.
const MARKDOWN_COMPONENTS: Components = {
  p: MarkdownP,
  li: MarkdownLi,
  td: MarkdownTd,
  th: MarkdownTh,
  h1: MarkdownH1,
  h2: MarkdownH2,
  h3: MarkdownH3,
  h4: MarkdownH4,
  h5: MarkdownH5,
  h6: MarkdownH6,
  strong: MarkdownStrong,
  em: MarkdownEm,
  del: MarkdownDel,
  blockquote: MarkdownBlockquote,
  pre: MarkdownPre,
  code: MarkdownCode,
  a: MarkdownAnchor,
  img: MarkdownImage,
};

/** A block of text that can no longer change; memoized so appends never re-parse it. */
const FrozenPiece = memo(function FrozenPiece({ text }: { text: string }) {
  return (
    <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} skipHtml urlTransform={transformChatUrl} components={MARKDOWN_COMPONENTS}>
      {text}
    </ReactMarkdown>
  );
});

/**
 * Memoized: an unchanged message must not re-parse its markdown when the conversation
 * around it re-renders (a streaming delta, a theme switch, a state flip). The props are
 * deliberately kept comparable — stable callbacks from the parent, plain label strings.
 */
export const ChatMarkdown = memo(function ChatMarkdown({ content, streaming = false, onOpenReference, referenceLabel, imageLabel, copyLabel, copiedLabel }: {
  content: string;
  /** Grow this document incrementally: only the unstable tail re-parses per update. */
  streaming?: boolean;
  onOpenReference?: OpenReference | undefined;
  referenceLabel: (value: string) => string;
  imageLabel: (value: string) => string;
  copyLabel: string;
  copiedLabel: string;
}) {
  // Callbacks arrive as fresh closures from the parent; keep the provider value
  // stable and read the latest through a ref, otherwise every memoized piece
  // re-renders on each streaming update and the freeze buys nothing.
  const actionsRef = useRef<ChatMarkdownActions>({ onOpenReference, referenceLabel, imageLabel });
  actionsRef.current = { onOpenReference, referenceLabel, imageLabel };
  const actionsValue = useMemo<ChatMarkdownActions>(() => ({
    get onOpenReference() {
      return actionsRef.current.onOpenReference;
    },
    referenceLabel: (value: string) => actionsRef.current.referenceLabel(value),
    imageLabel: (value: string) => actionsRef.current.imageLabel(value),
  }), []);
  const labelsValue = useMemo<ChatMarkdownLabels>(() => ({ copyLabel, copiedLabel }), [copyLabel, copiedLabel]);
  // Frozen pieces and how much source they cover. Refs, not state: advancing the
  // boundary is part of the render that already happens for the new chunk.
  const piecesRef = useRef<string[]>([]);
  const frozenLengthRef = useRef(0);
  let body: ReactNode;
  if (!streaming) {
    // Settled text is parsed once, in one pass, exactly like an unstreamed reply.
    piecesRef.current = [];
    frozenLengthRef.current = 0;
    body = (
      <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} skipHtml urlTransform={transformChatUrl} components={MARKDOWN_COMPONENTS}>
        {content}
      </ReactMarkdown>
    );
  } else {
    if (frozenLengthRef.current > 0 && !content.startsWith(piecesRef.current.join(""))) {
      // The text was rewritten (edit or resend) rather than appended: start over.
      piecesRef.current = [];
      frozenLengthRef.current = 0;
    }
    const boundary = frozenBoundary(content);
    if (boundary > frozenLengthRef.current) {
      piecesRef.current = [...piecesRef.current, content.slice(frozenLengthRef.current, boundary)];
      frozenLengthRef.current = boundary;
    }
    const tail = content.slice(frozenLengthRef.current);
    body = (
      <>
        {piecesRef.current.map((piece, index) => <FrozenPiece key={index} text={piece} />)}
        <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} skipHtml urlTransform={transformChatUrl} components={MARKDOWN_COMPONENTS}>
          {tail}
        </ReactMarkdown>
      </>
    );
  }
  return (
    <ChatMarkdownActionsContext.Provider value={actionsValue}>
      <ChatMarkdownLabelsContext.Provider value={labelsValue}>
        <div className="message-markdown">{body}</div>
      </ChatMarkdownLabelsContext.Provider>
    </ChatMarkdownActionsContext.Provider>
  );
});
