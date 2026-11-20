import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MobileProjectManager } from "../MobileProjectManager";
import { api, type Project } from "../api";
import { LOCALE_STORAGE_KEY } from '../i18n/locale-resolver';
import { I18nProvider } from "../i18n";

const project = { id: "p1", display_name: "Demo", archived: false, removed: false } as Project;
afterEach(() => { vi.restoreAllMocks(); localStorage.clear(); });

it("ignores a late active-list response after changing to archived projects", async () => {
  let finish!: (items: Project[]) => void;
  vi.spyOn(api, "projects").mockImplementation((status) => status === "active" ? new Promise((resolve) => { finish = resolve; }) : Promise.resolve([{ ...project, id: "p2", display_name: "Archived", archived: true }]));
  render(<I18nProvider><MobileProjectManager selectedId="" onChanged={vi.fn()} onClose={vi.fn()} /></I18nProvider>);
  fireEvent.click(screen.getByRole("button", { name: "已归档" }));
  await screen.findByText("Archived");
  await act(async () => finish([project]));
  expect(screen.queryByText("Demo")).not.toBeInTheDocument();
  expect(screen.getByText("Archived")).toBeInTheDocument();
});

it("blocks duplicate writes and dismissal during creation, then reports refresh failure without repeating the write", async () => {
  vi.spyOn(api, "projects").mockResolvedValue([]);
  let finish!: (value: { project: Project; conversations: [] }) => void;
  const create = vi.spyOn(api, "createWebProject").mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  const changed = vi.fn().mockRejectedValue(new Error("Refresh failed"));
  const close = vi.fn();
  render(<I18nProvider><MobileProjectManager selectedId="" onChanged={changed} onClose={close} /></I18nProvider>);
  fireEvent.click(screen.getByRole("button", { name: "新建服务端项目" }));
  const input = screen.getByRole("textbox", { name: "项目名称" });
  fireEvent.change(input, { target: { value: "Demo" } });
  fireEvent.submit(input.closest("form")!); fireEvent.submit(input.closest("form")!);
  fireEvent.keyDown(input, { key: "Escape" });
  expect(create).toHaveBeenCalledTimes(1);
  expect(close).not.toHaveBeenCalled();
  expect(input).toBeInTheDocument();
  await act(async () => finish({ project, conversations: [] }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Refresh failed");
  expect(changed).toHaveBeenCalledWith(project.id);
  expect(create).toHaveBeenCalledTimes(1);
  expect(close).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByRole("button", { name: "刷新项目" })).toBeEnabled());
});

it("closes only the nested form on Escape and keeps project management open", async () => {
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  const close = vi.fn();
  render(<I18nProvider><MobileProjectManager selectedId="p1" onChanged={vi.fn()} onClose={close} /></I18nProvider>);
  await screen.findByText("Demo");
  fireEvent.click(screen.getByRole("button", { name: "新建服务端项目" }));
  fireEvent.keyDown(screen.getByRole("textbox", { name: "项目名称" }), { key: "Escape" });
  expect(screen.queryByRole("textbox", { name: "项目名称" })).not.toBeInTheDocument();
  expect(screen.getByRole("dialog", { name: "项目管理" })).toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
});

it("selects the current project name when the rename form opens", async () => {
  vi.spyOn(api, "projects").mockResolvedValue([project]);
  render(<I18nProvider><MobileProjectManager selectedId="p1" onChanged={vi.fn()} onClose={vi.fn()} /></I18nProvider>);
  await screen.findByText("Demo");

  fireEvent.click(screen.getByRole("button", { name: "项目操作：Demo" }));
  fireEvent.click(screen.getByRole("menuitem", { name: "重命名" }));

  const input = screen.getByRole("textbox", { name: "项目名称" });
  expect(input).toHaveFocus();
  expect((input as HTMLInputElement).selectionStart).toBe(0);
  expect((input as HTMLInputElement).selectionEnd).toBe("Demo".length);
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));
