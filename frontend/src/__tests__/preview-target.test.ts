import { describe, expect, it } from "vitest";
import { chatPreviewPathCandidates, joinProjectPath, relativeToProject } from "../preview/preview-target";

describe("chatPreviewPathCandidates", () => {
  it("maps a windows project root to the folder opener candidate", () => {
    expect(relativeToProject("C:\\workspace\\work\\daily", "C:\\workspace\\work\\daily")).toBe(".");
    expect(chatPreviewPathCandidates("C:\\workspace\\work\\daily", "C:\\workspace\\work\\daily")).toEqual([
      ".",
      "C:\\workspace\\work\\daily",
      "C:/workspace/work/daily",
    ]);
  });

  it("resolves a project-absolute file as the project resource before the local file", () => {
    expect(chatPreviewPathCandidates("C:\\workspace\\work\\daily\\test.html", "C:\\workspace\\work\\daily")).toEqual([
      "test.html",
      "C:\\workspace\\work\\daily\\test.html",
      "C:/workspace/work/daily/test.html",
    ]);
  });

  it("joins basename files onto the project root for local fallback", () => {
    expect(joinProjectPath("C:\\workspace\\work\\daily", "test.html")).toBe("C:\\workspace\\work\\daily\\test.html");
    expect(chatPreviewPathCandidates("test.html", "C:\\workspace\\work\\daily")).toEqual([
      "test.html",
      "C:\\workspace\\work\\daily\\test.html",
    ]);
  });

  it("keeps posix local files from being treated as project-relative", () => {
    expect(relativeToProject("C:/workspace/demo", "/Users/me/notes.md")).toBeNull();
    expect(chatPreviewPathCandidates("/Users/me/notes.md", "C:/workspace/demo")).toEqual([
      "/Users/me/notes.md",
      "Users/me/notes.md",
    ]);
  });

  it("still tries slash-prefixed project paths after stripping the leading slash", () => {
    expect(chatPreviewPathCandidates("/html-slides/index.html", "C:/workspace/demo")).toEqual([
      "/html-slides/index.html",
      "html-slides/index.html",
    ]);
  });
});
