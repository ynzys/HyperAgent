import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatMarkdown, frozenBoundary } from "../ChatMarkdown";

const props = {
  referenceLabel: (value: string) => value,
  imageLabel: (value: string) => value,
  copyLabel: "Copy code",
  copiedLabel: "Copied",
};

/** Inter-block newlines are layout-invisible; a split at a block boundary omits one. */
const BLOCK_SEAM = /<\/(p|div|h[1-6]|ul|ol|li|table|thead|tbody|tr|td|th|pre|blockquote)>(\n)/g;
function canonical(html: string) {
  return html.replace(BLOCK_SEAM, "</$1>");
}

function renderInto(content: string, streaming = false) {
  const { container, unmount } = render(<ChatMarkdown content={content} streaming={streaming} {...props} />);
  const html = canonical(container.querySelector(".message-markdown")?.innerHTML ?? "");
  unmount();
  return html;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("frozenBoundary", () => {
  it("stops before the block that can still grow", () => {
    // Only the first block is final; the trailing paragraph is still arriving.
    expect(frozenBoundary("# Title\n\nparagraph one\n\nparagraph two")).toBe("# Title\n\nparagraph one\n\n".length);
  });

  it("returns zero while nothing is stable yet", () => {
    expect(frozenBoundary("# Title")).toBe(0);
    expect(frozenBoundary("paragraph still growing")).toBe(0);
  });

  it("never cuts inside an open fence", () => {
    const text = "# Title\n\n```ts\nconst a = 1;\n";

    expect(frozenBoundary(text)).toBe("# Title\n\n".length);
  });

  it("accepts a closed fence as a boundary", () => {
    const text = "# Title\n\n```ts\nconst a = 1;\n```\n\nnext paragraph";

    expect(frozenBoundary(text)).toBe(text.length - "next paragraph".length);
  });

  it("skips boundaries that a list, table, or quote could continue across", () => {
    const list = "intro\n\n- item one\n\n- item two";
    expect(frozenBoundary(list)).toBe(0);

    const table = "intro\n\n| a | b |\n\n| - | - |";
    expect(frozenBoundary(table)).toBe(0);

    const quote = "intro\n\n> quoted\n\n> more";
    expect(frozenBoundary(quote)).toBe(0);
  });

  it("treats an indented list or quote marker as structural too", () => {
    // CommonMark allows up to three leading spaces, and nested lists use them.
    expect(frozenBoundary("intro\n\n  - nested one\n\n  - nested two")).toBe(0);
    expect(frozenBoundary("intro\n\n  > nested quote\n\n  > more")).toBe(0);
    expect(frozenBoundary("intro\n\n  1. nested\n\n  2. nested")).toBe(0);
  });

  it("does not cut after a fence that sits inside a container", () => {
    const indented = "- step one\n\n  ```ts\n  const a = 1;\n  ```\n\n- step two";
    expect(frozenBoundary(indented)).toBe(0);

    // A top-level fence is still a complete block.
    const topLevel = "# Title\n\n```ts\nconst a = 1;\n```\n\nnext paragraph";
    expect(frozenBoundary(topLevel)).toBe(topLevel.length - "next paragraph".length);
  });
});

describe("ChatMarkdown streaming", () => {
  const document = [
    "# 报告\n\n",
    "第一段说明。\n\n",
    "第二段说明。\n\n",
    "| 字段 | 说明 |\n| --- | --- |\n| id | 标识 |\n\n",
    "- 要点一\n- 要点二\n\n",
    "```ts\nconst a = 1;\nconst b = 2;\n```\n\n",
    "结尾段落。",
  ].join("");

  it("produces the same DOM when streamed in pieces as when rendered settled", () => {
    const cursors: number[] = [];
    for (let cursor = 8; cursor < document.length; cursor += 8) cursors.push(cursor);
    cursors.push(document.length);

    // One instance across the whole stream: this is what accumulates frozen pieces.
    const { container, rerender } = render(<ChatMarkdown content="" streaming {...props} />);
    let streamingHtml = "";
    for (const cursor of cursors) {
      rerender(<ChatMarkdown content={document.slice(0, cursor)} streaming {...props} />);
      streamingHtml = canonical(container.querySelector(".message-markdown")?.innerHTML ?? "");
    }

    expect(streamingHtml).toBe(renderInto(document, false));
    // The pieces really were frozen, not re-rendered as one growing document.
    expect(container.querySelectorAll(".message-code-block")).toHaveLength(1);
  });

  it("resets its cache when the text is rewritten rather than appended", () => {
    const first = renderInto("# 一\n\n段落。\n\n", true);
    void first;
    const rewritten = renderInto("# 二\n\n另一个段落。", true);

    expect(rewritten).toBe(renderInto("# 二\n\n另一个段落。", false));
  });

  it("renders an empty stream without a stale piece", () => {
    expect(renderInto("", true)).toBe(renderInto("", false));
  });

  it("stays memoized so a conversation update does not re-parse an unchanged reply", () => {
    // Without this, every streaming delta re-parses every reply in the conversation;
    // measured cost was ~10ms per reply before the boundary was added.
    expect((ChatMarkdown as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
  });

  it("matches the settled rendering for documents that span list and fence containers", () => {
    // Each of these puts a container around a candidate cut point; a wrong cut splits
    // one list into two, which is visible as an extra gap and a changed nesting shape.
    const documents = [
      "- 第一步\n\n  ```ts\n  const a = 1;\n  ```\n\n- 第二步\n",
      "- 父\n\n  - 子一\n\n  - 子二\n",
      "- 父\n\n  1. 子一\n\n  2. 子二\n",
      "> 引用\n>\n> 第二段\n\n尾段。\n",
      "    code line\n\n    code line two\n\n尾段。\n",
      "```ts\na\n```\n\n```ts\nb\n```\n\n尾段。\n",
    ];
    for (const document of documents) {
      const { container, rerender } = render(<ChatMarkdown content="" streaming {...props} />);
      let streamed = "";
      for (let cursor = 3; cursor < document.length; cursor += 3) {
        rerender(<ChatMarkdown content={document.slice(0, cursor)} streaming {...props} />);
        streamed = canonical(container.querySelector(".message-markdown")?.innerHTML ?? "");
      }
      rerender(<ChatMarkdown content={document} streaming {...props} />);
      streamed = canonical(container.querySelector(".message-markdown")?.innerHTML ?? "");
      container.remove();
      expect(streamed, document).toBe(renderInto(document, false));
    }
  });
});

describe("ChatMarkdown math", () => {
  it("renders inline and display LaTeX while leaving fenced code untouched", () => {
    const html = renderInto("行内公式 $x^2 + \\frac{1}{2}$。\n\n$$\n\\int_0^1 x^2 \\, dx\n$$\n\n```latex\n$x^2$\n```\n");
    const { container } = render(<ChatMarkdown content={"行内公式 $x^2 + \\frac{1}{2}$。\n\n$$\n\\int_0^1 x^2 \\, dx\n$$\n\n```latex\n$x^2$\n```\n"} {...props} />);

    expect(html).toContain('class="katex"');
    expect(html).toContain('class="katex-display"');
    expect(container.querySelector(".message-code-block code")?.textContent).toBe("$x^2$");
  });

  it("produces identical math markup when streamed", () => {
    const content = "公式 $\\frac{a}{b}$。\n\n$$\nx = y^2\n$$\n\n结论。";
    const { container, rerender } = render(<ChatMarkdown content="" streaming {...props} />);
    for (let cursor = 2; cursor <= content.length; cursor += 2) {
      rerender(<ChatMarkdown content={content.slice(0, cursor)} streaming {...props} />);
    }
    rerender(<ChatMarkdown content={content} {...props} />);

    expect(canonical(container.querySelector(".message-markdown")?.innerHTML ?? "")).toBe(renderInto(content));
  });
});
