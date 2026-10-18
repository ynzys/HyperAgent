import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../product", async () => {
  const actual = await vi.importActual<typeof import("../product")>("../product");
  return { ...actual, IS_DESKTOP_MODE: false, IS_WEB_MODE: true };
});

import { api, type Project } from "../api";
import { PreviewRail } from "../preview/PreviewRail";

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

describe("PreviewRail Web mode", () => {
  afterEach(() => vi.restoreAllMocks());

  it("does not show the server-side project folder button", async () => {
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    const openProjectDirectory = vi.spyOn(api, "openProjectDirectory").mockResolvedValue({ ok: true });

    render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "Refresh files" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open project folder" })).not.toBeInTheDocument();
    expect(openProjectDirectory).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Refresh files" }));
    expect(openProjectDirectory).not.toHaveBeenCalled();
  });
});
