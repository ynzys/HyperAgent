import { Children, createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { ChatReferenceText, classifyChatReference, type ChatReference } from "./ChatLinkedText";

type OpenReference = (reference: ChatReference) => void;

interface ChatMarkdownContextValue {
  onOpenReference?: OpenReference | undefined;
  referenceLabel: (value: string) => string;
  imageLabel: (value: string) => string;
  copyLabel: string;
  copiedLabel: string;
}

const ChatMarkdownContext = createContext<ChatMarkdownContextValue>({
  referenceLabel: (value) => value,
  imageLabel: (value) => value,
  copyLabel: "Copy code",
  copiedLabel: "Copied",
});

function useMarkdownActions() {
  return useContext(ChatMarkdownContext);
}

function transformChatUrl(value: string) {
  return classifyChatReference(value, true) ? value : "";
}

const REMARK_PLUGINS = [remarkGfm];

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
          onOpenReference(reference);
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
        onOpenReference(reference);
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
        onOpenReference(reference);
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

export function ChatMarkdown({ content, onOpenReference, referenceLabel, imageLabel, copyLabel, copiedLabel }: {
  content: string;
  onOpenReference?: OpenReference | undefined;
  referenceLabel: (value: string) => string;
  imageLabel: (value: string) => string;
  copyLabel: string;
  copiedLabel: string;
}) {
  const value = useMemo<ChatMarkdownContextValue>(
    () => ({ onOpenReference, referenceLabel, imageLabel, copyLabel, copiedLabel }),
    [onOpenReference, referenceLabel, imageLabel, copyLabel, copiedLabel],
  );
  return (
    <ChatMarkdownContext.Provider value={value}>
      <div className="message-markdown">
        <ReactMarkdown remarkPlugins={REMARK_PLUGINS} skipHtml urlTransform={transformChatUrl} components={MARKDOWN_COMPONENTS}>
          {content}
        </ReactMarkdown>
      </div>
    </ChatMarkdownContext.Provider>
  );
}
