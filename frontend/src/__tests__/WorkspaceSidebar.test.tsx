import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n";
import { PRODUCT_DISPLAY_NAME } from "../product";
import { WorkspaceSidebar } from "../WorkspaceSidebar";

describe("WorkspaceSidebar", () => {
  it("keeps the sidebar title text-only without an H mark", () => {
    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    expect(screen.getByText(PRODUCT_DISPLAY_NAME)).toBeInTheDocument();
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

  it("shows and invokes the logout control when supplied by the web workspace", () => {
    const onLogout = vi.fn();

    render(<I18nProvider><WorkspaceSidebar projectListState="active" isChoosingFolder={false} isLoadingConversations={false} conversationListState="active" theme="dark" resolvedTheme="dark" onOpenProject={vi.fn()} onProjectListStateChange={vi.fn()} onConversationListStateChange={vi.fn()} onOpenSettings={vi.fn()} onLogout={onLogout} onReload={vi.fn()} onToggleTheme={vi.fn()} onCollapse={vi.fn()}><div /></WorkspaceSidebar></I18nProvider>);

    const footer = document.querySelector<HTMLElement>(".rail-footer-actions")!;
    expect(within(footer).getAllByRole("button").map((button) => button.getAttribute("aria-label") || button.textContent?.trim())).toEqual(["Settings", "Switch to light theme", "Refresh app", "Log out"]);
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(onLogout).toHaveBeenCalledOnce();
  });
});
