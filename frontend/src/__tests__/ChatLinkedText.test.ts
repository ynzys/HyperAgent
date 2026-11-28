import { describe, expect, it } from "vitest";
import { parseChatText } from "../ChatLinkedText";

function references(content: string) {
  return parseChatText(content).flatMap((segment) => (segment.reference ? [segment.reference] : []));
}

describe("parseChatText", () => {
  it("links urls, files, and explicit folders", () => {
    expect(references("Open frontend/src/App.tsx:93 and https://example.com/docs.")).toEqual([
      { kind: "path", value: "frontend/src/App.tsx" },
      { kind: "url", value: "https://example.com/docs" },
    ]);
    expect(references("See [documentation](https://example.com/help) and `notes/project plan.md`.")).toEqual([
      { kind: "url", value: "https://example.com/help" },
      { kind: "path", value: "notes/project plan.md" },
    ]);
    expect(references("Open ~/Documents/notes.md and ./src/index.ts plus README.md.")).toEqual([
      { kind: "path", value: "~/Documents/notes.md" },
      { kind: "path", value: "./src/index.ts" },
      { kind: "path", value: "README.md" },
    ]);
    expect(references("Folders: `frontend/src` and 中文/资料/ plus ssl/.")).toEqual([
      { kind: "path", value: "frontend/src" },
      { kind: "path", value: "中文/资料/" },
      { kind: "path", value: "ssl/" },
    ]);
    expect(references("Local file C:\\workspace\\demo\\notes.md and /Users/me/notes.md")).toEqual([
      { kind: "path", value: "C:\\workspace\\demo\\notes.md" },
      { kind: "path", value: "/Users/me/notes.md" },
    ]);
  });

  it("does not treat ordinary slash-separated text as paths", () => {
    expect(references("Use and/or with I/O and A/B; MIME is text/html, image/png, application/json.")).toEqual([]);
    expect(references("Dates 2024/09/17 and 9/17, fraction 1/2, git ref origin/main, package @scope/pkg.")).toEqual([]);
    expect(references("文件/目录可以保留/删除；frontend/src is a folder without evidence.")).toEqual([]);
    expect(references("`and/or` and [label](text/html) stay plain.")).toEqual([]);
  });

  it("does not treat packages, git refs, hostnames, or fragment links as files", () => {
    expect(references("`@scope/pkg` and `origin/main` plus `example.com/docs`.")).toEqual([]);
    expect(references("See [section](#heading) and javascript:alert(1).")).toEqual([]);
    expect(references("Open feat/login without a file suffix.")).toEqual([]);
  });
});
