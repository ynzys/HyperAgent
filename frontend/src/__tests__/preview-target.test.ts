import { describe, expect, it } from "vitest";
import { chatPreviewPathCandidates, isProjectRootChatPath, joinProjectPath, relativeToProject } from "../preview/preview-target";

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

describe("isProjectRootChatPath", () => {
  it("recognizes the project root however it is spelled", () => {
    expect(isProjectRootChatPath("C:\\workspace\\work\\daily", "C:\\workspace\\work\\daily")).toBe(true);
    expect(isProjectRootChatPath("c:/workspace/work/daily/", "C:\\workspace\\work\\daily")).toBe(true);
    expect(isProjectRootChatPath("C:/workspace/demo", "C:/workspace/demo")).toBe(true);
  });

  it("leaves anything below or outside the root to the preview rail", () => {
    expect(isProjectRootChatPath("C:/workspace/demo/src", "C:/workspace/demo")).toBe(false);
    expect(isProjectRootChatPath("src/App.tsx", "C:/workspace/demo")).toBe(false);
    expect(isProjectRootChatPath("C:/workspace/other", "C:/workspace/demo")).toBe(false);
    expect(isProjectRootChatPath("C:/workspace/demo", null)).toBe(false);
  });
});
