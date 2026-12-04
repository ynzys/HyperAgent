import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import { LOCALE_STORAGE_KEY } from "../i18n/locale-resolver";
import { WorkspaceSidebar } from "../WorkspaceSidebar";

describe("WorkspaceSidebar", () => {
  it("keeps the sidebar title text-only without an H mark", () => {
    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    expect(screen.getByText("HyperDesktop")).toBeInTheDocument();
    expect(document.querySelector(".brand-mark")).toBeNull();
  });

  it("places the application refresh control after the theme switcher", () => {
    const onReload = vi.fn();

    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={onReload} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    const footer = document.querySelector<HTMLElement>(".rail-footer-actions")!;
    expect(within(footer).getAllByRole("button").map((button) => button.getAttribute("aria-label") || button.textContent?.trim())).toEqual(["Settings", "Switch to light theme", "Refresh app"]);
    fireEvent.click(screen.getByRole("button", { name: "Refresh app" }));
    expect(onReload).toHaveBeenCalledOnce();
  });

  it("keeps opening projects direct and combines icon filters in a menu", () => {
    const onProjectListStateChange = vi.fn();
    const onOpenProject = vi.fn();
    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={onOpenProject} onProjectListStateChange={onProjectListStateChange} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    const filterTrigger = screen.getByRole("button", { name: "Show active projects" });
    fireEvent.click(filterTrigger);
    const archivedFilter = screen.getByRole("menuitemradio", { name: "Show archived projects" });
    expect(archivedFilter.querySelector("svg")).toBeInTheDocument();
    fireEvent.click(archivedFilter);
    expect(onProjectListStateChange).toHaveBeenCalledWith("archived");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open local folder" }));
    expect(onOpenProject).toHaveBeenCalledOnce();
  });

  it("uses project and conversation wording in the navigation headers and state switch", () => {
    const originalPreference = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    window.localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    expect(screen.getAllByText("项目")).toHaveLength(1);
    expect(screen.getByRole("switch", { name: "对话状态" })).toHaveTextContent("活跃对话");
    if (originalPreference === null) window.localStorage.removeItem(LOCALE_STORAGE_KEY);
    else window.localStorage.setItem(LOCALE_STORAGE_KEY, originalPreference);
  });

  it("labels the state switch as archived conversations when that filter is active", () => {
    const originalPreference = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    window.localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="archived" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    expect(screen.getByRole("switch", { name: "对话状态" })).toHaveTextContent("已归档对话");
    if (originalPreference === null) window.localStorage.removeItem(LOCALE_STORAGE_KEY);
    else window.localStorage.setItem(LOCALE_STORAGE_KEY, originalPreference);
  });

  it("keeps project filters available when the current project list is empty", () => {
    const onProjectListStateChange = vi.fn();
    render(<I18nProvider><WorkspaceSidebar projectListState="archived" isChoosingFolder={false} isLoadingConversations={false} showProjectTree={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={onProjectListStateChange} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div>Project tree</div></WorkspaceSidebar></I18nProvider>);

    expect(screen.getByRole("button", { name: "Show archived projects" })).toBeInTheDocument();
    expect(document.querySelector(".chat-navigation-head")).toBeInTheDocument();
    expect(screen.queryByText("Project tree")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show archived projects" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Show active projects" }));
    expect(onProjectListStateChange).toHaveBeenCalledWith("active");
  });

  it("shows and invokes the logout control when supplied by the web workspace", () => {
    const onLogout = vi.fn();

    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onLogout={onLogout} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    const footer = document.querySelector<HTMLElement>(".rail-footer-actions")!;
    expect(within(footer).getAllByRole("button").map((button) => button.getAttribute("aria-label") || button.textContent?.trim())).toEqual(["Settings", "Switch to light theme", "Refresh app", "Log out"]);
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(onLogout).toHaveBeenCalledOnce();
  });
});
