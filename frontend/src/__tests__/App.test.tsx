import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { api, type Conversation, type Detail, type Project } from "../api";

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const conversation: Conversation = {
  id: "conversation-1",
  project_id: project.id,
  title: "Existing chat",
  lifecycle_state: "active",
  updated_at: "2026-07-29T00:00:00Z",
};

const detail: Detail = {
  conversation,
  messages: [{ id: "message-1", role: "assistant", content: "Existing response", state: "completed", created_at: "2026-07-29T00:00:00Z" }],
  runs: [],
  approvals: [],
  artifacts: [],
};

describe("App transcript scrolling", () => {
  const scrollHeight = Object.getOwnPropertyDescriptor(HTMLDivElement.prototype, "scrollHeight");
  const clientHeight = Object.getOwnPropertyDescriptor(HTMLDivElement.prototype, "clientHeight");
  const scrollTop = Object.getOwnPropertyDescriptor(HTMLDivElement.prototype, "scrollTop");

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    if (scrollHeight) Object.defineProperty(HTMLDivElement.prototype, "scrollHeight", scrollHeight);
    if (clientHeight) Object.defineProperty(HTMLDivElement.prototype, "clientHeight", clientHeight);
    if (scrollTop) Object.defineProperty(HTMLDivElement.prototype, "scrollTop", scrollTop);
  });

  it("returns an existing chat to the bottom after closing settings", async () => {
    const scrollTo = vi.fn();
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: scrollTo },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    scrollTo.mockClear();

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Model configurations" });
    fireEvent.click(document.querySelector<HTMLButtonElement>(".settings-back")!);

    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(900));
  });

  it("keeps the active Web preview mounted while Settings is open", async () => {
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detail);
    vi.spyOn(api, "tree").mockResolvedValue({ path: "", items: [] });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "about:blank" });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");

    fireEvent.click(screen.getByRole("button", { name: "Open preview" }));
    fireEvent.click(screen.getByRole("button", { name: "Open web page" }));
    const webTab = await screen.findByRole("tab", { name: "Web" });
    const frame = await waitFor(() => {
      const element = document.querySelector<HTMLIFrameElement>('iframe[title="Web"]');
      expect(element).toBeInTheDocument();
      return element!;
    });

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Model configurations" });
    fireEvent.click(document.querySelector<HTMLButtonElement>(".settings-back")!);

    expect(await screen.findByRole("tab", { name: "Web" })).toBe(webTab);
    expect(webTab).toHaveAttribute("aria-selected", "true");
    expect(document.querySelector<HTMLIFrameElement>('iframe[title="Web"]')).toBe(frame);
  });

  it("compacts the selected chat from the composer shortcut", async () => {
    const scrollTo = vi.fn();
    Object.defineProperties(HTMLDivElement.prototype, {
      scrollHeight: { configurable: true, get: () => 900 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0, set: scrollTo },
    });
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const compactedDetail: Detail = {
      ...detail,
      messages: [
        ...detail.messages,
        { id: "compact-notice-1", role: "system", content: "Context compacted manually. Full chat history is retained.", state: "complete", created_at: "2026-07-29T00:01:00Z" },
        { id: "compact-summary-1", role: "assistant", content: "Conversation summary\n\nA concise record of the earlier discussion.", state: "complete", created_at: "2026-07-29T00:01:00Z" },
      ],
    };
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValueOnce(detail).mockResolvedValueOnce(compactedDetail);
    const compactConversation = vi.spyOn(api, "compactConversation").mockResolvedValue({ compacted: true, summarized_message_count: 2 });

    render(<App />);
    const projectExpander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (projectExpander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(projectExpander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);
    await screen.findByText("Existing response");
    scrollTo.mockClear();
    fireEvent.scroll(document.querySelector<HTMLDivElement>(".transcript")!);

    fireEvent.click(screen.getByRole("button", { name: "Compact context" }));

    await waitFor(() => expect(compactConversation).toHaveBeenCalledWith(conversation.id));
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith(conversation.id));
    expect(await screen.findByText("Context compacted manually. Full chat history is retained.")).toBeInTheDocument();
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(900));
  });
});
