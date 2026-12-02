import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

import { I18nProvider } from "../i18n";
import { WorkspaceSidebar } from "../WorkspaceSidebar";

describe("WorkspaceSidebar Web branding", () => {
  it("shows HyperCloud in the Web workspace", () => {
    render(<I18nProvider><WorkspaceSidebar
      projectListState="active"
      isChoosingFolder={false}
      isLoadingConversations={false}
      conversationListState="active"
      theme="dark"
      resolvedTheme="dark"
      onOpenProject={vi.fn()}
      onProjectListStateChange={vi.fn()}
      onConversationListStateChange={vi.fn()}
      onOpenSettings={vi.fn()}
      onReload={vi.fn()}
      onToggleTheme={vi.fn()}
      onCollapse={vi.fn()}
    ><div /></WorkspaceSidebar></I18nProvider>);

    expect(screen.getByText("HyperCloud")).toBeInTheDocument();
  });
});
