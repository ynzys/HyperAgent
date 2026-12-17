import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("../product", async () => ({ ...await vi.importActual<object>("../product"), IS_DESKTOP_MODE: false, IS_WEB_MODE: true }));
import { api, type Project } from "../api";
import { PreviewRail } from "../preview/PreviewRail";

const project: Project = { id: "p", canonical_path: "/demo", display_name: "Demo", trust_state: "trusted", archived: false, removed: false };
afterEach(() => vi.restoreAllMocks());

it("releases a closed file buffer and ignores a response from the previous opening", async () => {
  vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ path: "notes.md", name: "notes.md", kind: "file" }] });
  let resolveFirst!: (value: any) => void;
  const content = vi.spyOn(api, "resourceContent")
    .mockReturnValueOnce(new Promise((resolve) => { resolveFirst = resolve; }))
    .mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "Fresh content", revision: "2" });
  render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
  await waitFor(() => expect(content).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Close notes.md" }));
  fireEvent.click(screen.getByRole("button", { name: "notes.md" }));
  expect(await screen.findByText("Fresh content")).toBeInTheDocument();
  await act(async () => resolveFirst({ content: "Stale content", revision: "1" }));
  expect(screen.queryByText("Stale content")).not.toBeInTheDocument();
  expect(content).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: "Close notes.md" }));
  fireEvent.click(screen.getByRole("button", { name: "notes.md" }));
  await waitFor(() => expect(content).toHaveBeenCalledTimes(3));
});

it("unloads inactive Web frames and recreates them on selection", async () => {
  vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [{ path: "notes.md", name: "notes.md", kind: "file" }] });
  vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });
  vi.spyOn(api, "resourceContent").mockResolvedValue({ path: "notes.md", name: "notes.md", media_type: "text/markdown", content: "Notes", revision: "1" });
  render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Tab actions" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "Open web page" }));
  const webTab = await screen.findByRole("tab", { name: "Web" });
  const original = document.querySelector("iframe");
  expect(original).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Show file explorer" }));
  fireEvent.click(await screen.findByRole("button", { name: "notes.md" }));
  await screen.findByText("Notes");
  expect(document.querySelector("iframe")).toBeNull();
  fireEvent.click(webTab);
  expect(document.querySelector("iframe")).toBeInTheDocument();
  expect(document.querySelector("iframe")).not.toBe(original);
});

it("limits clean tabs in a long-lived workspace", async () => {
  const items = Array.from({ length: 40 }, (_, i) => ({ path: `file-${i}.md`, name: `file-${i}.md`, kind: "file" as const }));
  vi.spyOn(api, "tree").mockResolvedValue({ path: "", items });
  vi.spyOn(api, "resourceContent").mockImplementation(async (_project, path) => ({ path, name: path, media_type: "text/markdown", content: path, revision: "1" }));
  render(<PreviewRail project={project} open onClose={vi.fn()} onNotice={vi.fn()} />);
  for (const item of items) {
    fireEvent.click(await screen.findByRole("button", { name: item.name }));
    await screen.findByRole("tab", { name: item.name });
  }
  expect(screen.getAllByRole("tab")).toHaveLength(32);
}, 20_000);
