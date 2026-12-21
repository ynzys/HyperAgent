import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConversationQueuePanel } from "../ConversationQueuePanel";
import { I18nProvider } from "../i18n";
import { ApiError, api } from "../api";

describe("ConversationQueuePanel", () => {
  afterEach(() => vi.restoreAllMocks());

  it("removes the selected draft immediately and restores it on send failure", async () => {
    const onSending = vi.fn();
    const onSendFailed = vi.fn();
    const onChanged = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(api, "sendQueuedInputDraft").mockRejectedValue(new Error("offline"));
    render(<I18nProvider><ConversationQueuePanel
      conversationId="conversation-1"
      onSending={onSending}
      onSendFailed={onSendFailed}
      stagedDrafts={["first", "second"].map((id) => ({
        id, conversation_id: "conversation-1", created_at: "2026-02-01T12:00:00Z",
        payload: { content: id, capability_refs: [], attachment_ids: [], use_model_default: false },
        attachments: [],
      }))}
      onChanged={onChanged}
    /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { expanded: false }));
    fireEvent.click(document.querySelectorAll(".queue-panel-item")[1].querySelectorAll("button")[1]);
    expect(onSending).toHaveBeenCalledWith("second");
    expect(await screen.findByRole("alert")).toHaveTextContent("offline");
    expect(onSendFailed).toHaveBeenCalledWith("second");
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("shows a clear localized message when the Web Run concurrency limit rejects a queued draft", async () => {
    vi.spyOn(api, "sendQueuedInputDraft").mockRejectedValue(new ApiError("Service concurrency limit reached", null, 429));
    render(<I18nProvider><ConversationQueuePanel
      conversationId="conversation-1"
      onSending={vi.fn()}
      onSendFailed={vi.fn()}
      stagedDrafts={[{ id: "draft-1", conversation_id: "conversation-1", payload: { content: "Next request", capability_refs: [], attachment_ids: [], use_model_default: false }, attachments: [], created_at: "2026-02-01T10:00:00Z" }]}
      onChanged={async () => undefined}
    /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: /send this message|发送这条消息/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The active Run limit has been reached");
  });

  it("refreshes the queue after a delete request fails", async () => {
    const onChanged = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(api, "deleteQueuedInputDraft").mockRejectedValue(new Error("response lost"));
    render(<I18nProvider><ConversationQueuePanel
      conversationId="conversation-1"
      onSending={vi.fn()}
      onSendFailed={vi.fn()}
      stagedDrafts={[{ id: "draft-1", conversation_id: "conversation-1", payload: { content: "queued request", capability_refs: [], attachment_ids: [], use_model_default: false }, attachments: [], created_at: "2026-02-01T10:00:00Z" }]}
      onChanged={onChanged}
    /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: /delete queued message|删除排队消息/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("response lost");
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("withdraws a queued Run message without invoking the active Run cancel action", async () => {
    const onChanged = vi.fn().mockResolvedValue(undefined);
    const deletion = vi.spyOn(api, "deleteQueuedMessage").mockResolvedValue({ ok: true });
    render(<I18nProvider><ConversationQueuePanel
      conversationId="conversation-1"
      queuedMessages={[{ id: "queued-message-1", content: "Next request" }]}
      onSending={vi.fn()}
      onSendFailed={vi.fn()}
      stagedDrafts={[]}
      onChanged={onChanged}
    /></I18nProvider>);

    expect(screen.getByText("Next request")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /delete queued message|删除排队消息/i }));

    await waitFor(() => expect(deletion).toHaveBeenCalledWith("conversation-1", "queued-message-1"));
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("saves an edited draft without submitting the surrounding composer form", async () => {
    const updateDraft = vi.spyOn(api, "updateQueuedInputDraft").mockResolvedValue({
      id: "draft-1",
      conversation_id: "conversation-1",
      payload: { content: "edited request", capability_refs: [], attachment_ids: [], use_model_default: false },
      attachments: [],
      created_at: "2026-02-01T10:00:00Z",
    });
    const onSubmit = vi.fn();

    render(<I18nProvider><form onSubmit={(event) => { event.preventDefault(); onSubmit(); }}><ConversationQueuePanel
      conversationId="conversation-1"
      onSending={vi.fn()}
      onSendFailed={vi.fn()}
      stagedDrafts={[
        { id: "draft-1", conversation_id: "conversation-1", payload: { content: "original request", capability_refs: [], attachment_ids: [], use_model_default: false }, attachments: [], created_at: "2026-02-01T10:00:00Z" },
      ]}
      onChanged={async () => undefined}
    /></form></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: /edit queued message|编辑排队消息/i }));
    fireEvent.change(screen.getByRole("textbox", { name: /edit queued message|编辑排队消息/i }), { target: { value: "edited request" } });
    fireEvent.click(screen.getByRole("button", { name: /save to queue|保存到队列/i }));

    await waitFor(() => expect(updateDraft).toHaveBeenCalledWith("conversation-1", "draft-1", "edited request"));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(document.querySelectorAll("form")).toHaveLength(1);
  });
});
