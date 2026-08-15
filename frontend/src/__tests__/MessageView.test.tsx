import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MessageView } from "../MessageView";

describe("MessageView", () => {
  it("renders a user message", () => {
    const message = {
      id: "1",
      role: "user" as const,
      content: "Hello, world",
      state: "complete",
      created_at: "2026-08-12T01:02:03.000Z",
    };
    render(<MessageView message={message} />);
    expect(screen.getByText("Hello, world")).toBeInTheDocument();
    expect(screen.getByText("YOU")).toBeInTheDocument();
    expect(document.querySelector("time")?.dateTime).toBe("2026-08-12T01:02:03.000Z");
  });

  it("renders an assistant message", () => {
    const message = {
      id: "2",
      role: "assistant" as const,
      content: "Hi there!",
      state: "complete",
      created_at: new Date().toISOString(),
      completed_at: "2026-08-12T01:02:05.000Z",
    };
    render(<MessageView message={message} />);
    expect(screen.getByText("Hi there!")).toBeInTheDocument();
    expect(screen.getByText("HYPERAGENT")).toBeInTheDocument();
    expect(document.querySelector("time")?.dateTime).toBe("2026-08-12T01:02:05.000Z");
  });

  it("does not render blank lines before an assistant response", () => {
    const message = {
      id: "leading-blank-line",
      role: "assistant" as const,
      content: "\n\n明白了，测试文件读取功能。",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    const { container } = render(<MessageView message={message} />);

    expect(container.querySelector(".message-content")?.textContent).toBe("明白了，测试文件读取功能。");
  });

  it("unwraps the transport envelope from an assistant response", () => {
    const message = {
      id: "envelope",
      role: "assistant" as const,
      content: JSON.stringify({
        steps: [
          { kind: "output", value: "已完成预览区导航修复。" },
          { kind: "tool_calls", calls: [] },
        ],
      }),
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} />);

    expect(screen.getByText("已完成预览区导航修复。")) .toBeInTheDocument();
    expect(screen.queryByText(/\{"steps"/)).not.toBeInTheDocument();
  });

  it("shows typing indicator when streaming with no content", () => {
    const message = {
      id: "3",
      role: "assistant" as const,
      content: "",
      state: "streaming",
      created_at: new Date().toISOString(),
    };
    render(<MessageView message={message} />);
    expect(screen.getByText("Thinking")).toBeInTheDocument();
    expect(document.querySelector("time")).toBeNull();
  });

  it("does not render persisted workspace tool payloads", () => {
    const message = {
      id: "tool-result",
      role: "assistant" as const,
      content: JSON.stringify({ path: "", entries: [{ name: "report.pdf", path: "report.pdf", kind: "file" }], truncated: false }),
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} />);

    expect(screen.queryByText(/report\.pdf/)).not.toBeInTheDocument();
  });

  it("does not render thinking blocks from persisted assistant content", () => {
    const message = {
      id: "thinking",
      role: "assistant" as const,
      content: "<think>private reasoning</think>Final answer",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} />);

    expect(screen.getByText("Final answer")).toBeInTheDocument();
    expect(screen.queryByText(/private reasoning/)).not.toBeInTheDocument();
  });

  it("renders a system transcript event without attributing it to a participant", () => {
    const message = { id: "event-1", role: "system" as const, content: "Context compacted. Full chat history is retained.", state: "complete", created_at: new Date().toISOString() };

    render(<MessageView message={message} />);

    expect(screen.getByText("Context compacted. Full chat history is retained.")).toBeInTheDocument();
    expect(screen.queryByText("YOU")).not.toBeInTheDocument();
    expect(screen.queryByText("HYPERAGENT")).not.toBeInTheDocument();
  });

  it("applies correct CSS classes for roles", () => {
    const userMsg = { id: "4", role: "user" as const, content: "a", state: "complete", created_at: new Date().toISOString() };
    const assistantMsg = { id: "5", role: "assistant" as const, content: "b", state: "complete", created_at: new Date().toISOString() };

    const { container: userContainer } = render(<MessageView message={userMsg} />);
    expect(userContainer.querySelector(".message.user")).toBeInTheDocument();

    const { container: assistantContainer } = render(<MessageView message={assistantMsg} />);
    expect(assistantContainer.querySelector(".message.assistant")).toBeInTheDocument();
  });

  it("opens an attached image in the preview workspace", () => {
    const attachment = { id: "image-1", original_name: "reference.png", media_type: "image/png", byte_size: 128, width: 16, height: 8, created_at: "2026-08-15T09:00:00.000Z" };
    const onPreviewImage = vi.fn();
    const message = { id: "image-message", role: "user" as const, content: "Please inspect this", state: "complete", created_at: "2026-08-15T09:00:00.000Z", attachments: [attachment] };

    render(<MessageView message={message} onPreviewImage={onPreviewImage} />);
    fireEvent.click(screen.getByRole("button", { name: "Preview reference.png" }));

    expect(onPreviewImage).toHaveBeenCalledWith(attachment);
  });

  it("replaces an unavailable attachment thumbnail with a clear local-data status", () => {
    const attachment = { id: "missing-image", original_name: "reference.png", media_type: "image/png", byte_size: 128, width: 16, height: 8, created_at: "2026-08-15T09:00:00.000Z" };
    const message = { id: "missing-image-message", role: "user" as const, content: "Please inspect this", state: "complete", created_at: "2026-08-15T09:00:00.000Z", attachments: [attachment] };

    render(<MessageView message={message} onPreviewImage={vi.fn()} />);
    fireEvent.error(screen.getByAltText("reference.png"));

    expect(screen.getByText("Attachment data unavailable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Attachment data is no longer available: reference.png" })).toBeDisabled();
  });
});
