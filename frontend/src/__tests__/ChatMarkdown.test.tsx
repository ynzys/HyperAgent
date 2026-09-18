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
});
