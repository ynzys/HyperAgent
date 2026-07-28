import { describe, expect, it } from "vitest";
import { shouldSuppressWorkspaceContextMenu } from "../workspace-context-menu";

describe("shouldSuppressWorkspaceContextMenu", () => {
  it("keeps the native context menu for editable fields", () => {
    expect(shouldSuppressWorkspaceContextMenu(document.createElement("textarea"))).toBe(false);
    expect(shouldSuppressWorkspaceContextMenu(document.createElement("input"))).toBe(false);
    const editable = document.createElement("div");
    editable.contentEditable = "true";
    expect(shouldSuppressWorkspaceContextMenu(editable)).toBe(false);
  });

  it("suppresses the context menu elsewhere in the workspace", () => {
    expect(shouldSuppressWorkspaceContextMenu(document.createElement("div"))).toBe(true);
  });
});
