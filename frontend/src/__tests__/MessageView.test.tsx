import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { MessageView, visibleAssistantMessageContent, visibleStreamingEnvelopeContent } from "../MessageView";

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

  it("labels messages received from an IM participant", () => {
    render(<MessageView message={{
      id: "im-user-1",
      role: "user",
      content: "Hello from Feishu",
      state: "complete",
      created_at: "2026-08-12T01:02:03.000Z",
      source: {
        provider: "feishu",
        subject_type: "group",
        subject_id: "oc_group",
        channel_name: "HyperAgent",
        subject_name: "Product group",
        display_name: "Feishu · Product group",
        sender_id: "ou_alice",
        sender_name: "Alice",
      },
    }} />);

    expect(screen.getByText("Feishu · Product group · Group · HyperAgent")).toBeInTheDocument();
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

  it("can hide the accumulated assistant body while retaining message actions", () => {
    const { container } = render(<MessageView message={{
      id: "timeline-answer",
      role: "assistant",
      content: "Already shown in the Run timeline",
      state: "complete",
      created_at: new Date().toISOString(),
    }} projectId="project-1" hideAssistantBody runUsage={{ input_tokens: 1200, output_tokens: 84, total_tokens: 1284 }} />);

    expect(screen.queryByText("Already shown in the Run timeline")).not.toBeInTheDocument();
    expect(container.querySelector(".message-role")).not.toBeInTheDocument();
    expect(container.querySelector(".message-content")).toBeInTheDocument();
    expect(container.querySelector(".message-content")?.textContent).toBe("");
    expect(screen.getByRole("button", { name: "Copy message" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save image as" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save Markdown as" })).toBeInTheDocument();
    expect(screen.getByText("Usage: 1,200 in · 84 out · 1,284 total")).toBeInTheDocument();
  });

  it("keeps attachments available when the assistant body is shown in the Run timeline", () => {
    const attachment = { id: "timeline-image", original_name: "result.png", media_type: "image/png", byte_size: 128, width: 16, height: 8, created_at: new Date().toISOString() };
    const { container } = render(<MessageView message={{
      id: "timeline-answer-with-attachment",
      role: "assistant",
      content: "The image is ready",
      state: "complete",
      created_at: new Date().toISOString(),
      attachments: [attachment],
    }} hideAssistantBody />);

    expect(screen.queryByText("The image is ready")).not.toBeInTheDocument();
    expect(container.querySelector(".message-role")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Preview result.png" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy message" })).toBeInTheDocument();
  });

  it("omits an empty streaming shell when the Run timeline owns the reply", () => {
    const { container } = render(<MessageView message={{
      id: "timeline-streaming-answer",
      role: "assistant",
      content: "Streaming reply already shown in the Run timeline",
      state: "streaming",
      created_at: new Date().toISOString(),
    }} hideAssistantBody />);

    expect(container.querySelector(".message.assistant")).not.toBeInTheDocument();
  });

  it("shows Run usage in the final answer metadata", () => {
    render(<MessageView
      message={{ id: "run-answer", role: "assistant", content: "Finished work", state: "complete", created_at: "2026-12-17T00:00:00Z" }}
      projectId="project-1"
      runUsage={{ input_tokens: 1200, output_tokens: 84, total_tokens: 1284 }}
    />);

    expect(screen.getByText("Usage: 1,200 in · 84 out · 1,284 total")).toBeInTheDocument();
  });

  it("keeps message actions grouped beside expandable Run usage", () => {
    const { container } = render(<MessageView
      message={{ id: "run-answer-expand", role: "assistant", content: "Finished work", state: "complete", created_at: "2026-12-17T00:00:00Z" }}
      runUsage={{
        input_tokens: 1200, output_tokens: 84, total_tokens: 1284, recorded_call_count: 2,
        groups: [{ agent_role: "parent", agent_name: null, agent_call_ids: ["call-1"], delegation_count: 0, call_count: 2, input_tokens: 1200, output_tokens: 84, total_tokens: 1284, input_complete: true, output_complete: true, total_complete: true }],
      }}
    />);

    const actions = container.querySelector(".message-meta-actions");
    const usage = container.querySelector(".message-run-usage-details");
    expect(actions).toContainElement(container.querySelector(".message-timestamp"));
    expect(actions).toContainElement(screen.getByRole("button", { name: "Copy message" }));
    expect(actions?.nextElementSibling).toBe(usage);
    expect(usage).toContainElement(screen.getByText("Main agent"));
  });

  it("copies visible user and assistant message text from the metadata row", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const userMessage = { id: "copy-user", role: "user" as const, content: "Copy this request", state: "complete", created_at: new Date().toISOString() };
    const assistantMessage = { id: "copy-assistant", role: "assistant" as const, content: "<think>hidden</think>Copy this answer", state: "complete", created_at: new Date().toISOString() };

    const { rerender } = render(<MessageView message={userMessage} />);
    fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith("Copy this request"));
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();

    rerender(<MessageView message={assistantMessage} />);
    fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith("Copy this answer"));
  });

  it("saves Markdown to the project export directory and opens it in preview", async () => {
    const saveMessageExport = vi.spyOn(api, "saveMessageExport").mockResolvedValue({ path: "hydrogen-expert/hyperagent-message-export-message.md", name: "hyperagent-message-export-message.md" });
    const onOpenReference = vi.fn();
    render(<MessageView projectId="project-1" onOpenReference={onOpenReference} message={{
      id: "export-message",
      role: "assistant",
      content: "Export this answer",
      state: "complete",
      created_at: new Date().toISOString(),
    }} />);

    expect(screen.getByRole("button", { name: "Save image as" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save Markdown as" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /Save .* as/ })).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Save Markdown as" }));

    await waitFor(() => expect(saveMessageExport).toHaveBeenCalledWith("project-1", "export-message", "md", expect.any(Blob)));
    expect(onOpenReference).toHaveBeenCalledWith({ kind: "path", value: "hydrogen-expert/hyperagent-message-export-message.md" });
    expect(screen.getByRole("status")).toHaveTextContent("Saved to hydrogen-expert/");
  });

  it("edits visible user text in place and submits the replacement", async () => {
    const onSubmitEdit = vi.fn().mockResolvedValue(undefined);
    const message = { id: "edit-user", role: "user" as const, content: "Repeat this request [[hyperagent-image-attachment:6c08a0a0-68e0-4d1d-8e1a-9cece1c933ee]]", state: "complete", created_at: new Date().toISOString() };

    const { rerender } = render(<MessageView message={message} editable onStartEdit={vi.fn()} onSubmitEdit={onSubmitEdit} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit message" }));
    rerender(<MessageView message={message} editable editing onSubmitEdit={onSubmitEdit} />);
    expect(screen.getByRole("textbox", { name: "Edit message" })).toHaveValue("Repeat this request");
    fireEvent.change(screen.getByRole("textbox", { name: "Edit message" }), { target: { value: "Use this revised request" } });
    fireEvent.click(screen.getByRole("button", { name: "Send edited message" }));

    await waitFor(() => expect(onSubmitEdit).toHaveBeenCalledWith("Use this revised request"));
  });

  it("routes web URLs and project paths from user and assistant messages", () => {
    const onOpenReference = vi.fn();
    const userMessage = { id: "references-user", role: "user" as const, content: "Open frontend/src/App.tsx:93 and https://example.com/docs.", state: "complete", created_at: new Date().toISOString() };
    const assistantMessage = { id: "references-assistant", role: "assistant" as const, content: "See [documentation](https://example.com/help) and `notes/project plan.md`.", state: "complete", created_at: new Date().toISOString() };

    const { rerender } = render(<MessageView message={userMessage} onOpenReference={onOpenReference} />);
    fireEvent.click(screen.getByRole("button", { name: "Open frontend/src/App.tsx" }));
    fireEvent.click(screen.getByRole("button", { name: "Open https://example.com/docs" }));

    rerender(<MessageView message={assistantMessage} onOpenReference={onOpenReference} />);
    fireEvent.click(screen.getByRole("button", { name: "Open https://example.com/help" }));
    fireEvent.click(screen.getByRole("button", { name: "Open notes/project plan.md" }));

    expect(onOpenReference.mock.calls.map(([reference]) => reference)).toEqual([
      { kind: "path", value: "frontend/src/App.tsx" },
      { kind: "url", value: "https://example.com/docs" },
      { kind: "url", value: "https://example.com/help" },
      { kind: "path", value: "notes/project plan.md" },
    ]);
  });

  it("does not treat ordinary slash-separated Chinese phrases as paths", () => {
    const onOpenReference = vi.fn();
    const message = { id: "slash-phrases", role: "assistant" as const, content: "文件/目录可以保留/删除；真正的路径是 中文/说明.md 和 中文/资料/。\n另一个目录是 ssl/。", state: "complete", created_at: new Date().toISOString() };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);

    expect(screen.queryByRole("button", { name: "Open 文件/目录" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open 保留/删除" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open 中文/说明.md" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open 中文/资料/" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open ssl/" })).toBeInTheDocument();
  });

  it("opens windows directories and inline html files from assistant markdown", () => {
    const onOpenReference = vi.fn();
    const message = {
      id: "daily-html",
      role: "assistant" as const,
      content: "已保存为 `test.html`，在 `C:\\workspace\\work\\daily` 目录下，双击即可在浏览器打开。",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);
    fireEvent.click(screen.getByRole("button", { name: "Open test.html" }));
    fireEvent.click(screen.getByRole("button", { name: "Open C:\\workspace\\work\\daily" }));

    expect(onOpenReference.mock.calls.map(([reference]) => reference)).toEqual([
      { kind: "path", value: "test.html" },
      { kind: "path", value: "C:\\workspace\\work\\daily" },
    ]);
  });

  it("opens markdown images through the reference pipeline instead of fetching them", () => {
    const onOpenReference = vi.fn();
    const message = {
      id: "markdown-image",
      role: "assistant" as const,
      content: "![diagram](https://example.com/diagram.png) and ![local](shots/shot.png)",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    const { container } = render(<MessageView message={message} onOpenReference={onOpenReference} />);

    expect(container.querySelector("img")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open image https://example.com/diagram.png" }));
    expect(onOpenReference).toHaveBeenCalledWith({ kind: "url", value: "https://example.com/diagram.png" }, expect.any(HTMLButtonElement));
    fireEvent.click(screen.getByRole("button", { name: "Open shots/shot.png" }));
    expect(onOpenReference).toHaveBeenLastCalledWith({ kind: "path", value: "shots/shot.png" }, expect.any(HTMLButtonElement));
  });

  it("decodes percent-encoded paths in markdown file links", () => {
    const onOpenReference = vi.fn();
    const message = {
      id: "encoded-markdown-path",
      role: "assistant" as const,
      content: "[播客测试.mp3](generated/podcasts/audio/%E6%92%AD%E5%AE%A2%E6%B5%8B%E8%AF%95.mp3)",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);
    const link = screen.getByRole("button", { name: "Open generated/podcasts/audio/播客测试.mp3" });
    expect(link).toHaveTextContent("播客测试.mp3");
    fireEvent.click(link);

    expect(onOpenReference).toHaveBeenCalledWith(
      { kind: "path", value: "generated/podcasts/audio/播客测试.mp3" },
      expect.any(HTMLButtonElement),
    );
  });

  it("linkifies paths nested inside emphasis and strikethrough", () => {
    const onOpenReference = vi.fn();
    const message = {
      id: "nested-mentions",
      role: "assistant" as const,
      content: "**src/App.tsx** and ~~old/App.tsx~~ are both real files.",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);

    fireEvent.click(screen.getByRole("button", { name: "Open src/App.tsx" }));
    fireEvent.click(screen.getByRole("button", { name: "Open old/App.tsx" }));
    expect(onOpenReference.mock.calls.map(([reference]) => reference.value)).toEqual(["src/App.tsx", "old/App.tsx"]);
  });

  it("renders assistant markdown without turning fenced code into path openers", () => {
    const onOpenReference = vi.fn();
    const message = {
      id: "markdown-fence",
      role: "assistant" as const,
      content: "Done.\n\n```ts\nimport { App } from \"frontend/src/App.tsx\";\n```\n\nOpen `frontend/src/App.tsx`.",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);

    expect(screen.getByText("Done.")).toBeInTheDocument();
    expect(screen.getByText('import { App } from "frontend/src/App.tsx";')).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Open frontend/src/App.tsx" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Open frontend/src/App.tsx" }));
    expect(onOpenReference).toHaveBeenCalledTimes(1);
  });

  it("does not open javascript, fragments, packages, or git refs from assistant markdown", () => {
    const onOpenReference = vi.fn();
    const message = {
      id: "markdown-false-positives",
      role: "assistant" as const,
      content: "See [bad](javascript:alert(1)), [section](#heading), `origin/main`, `@scope/pkg`, and [docs](https://example.com/help).",
      state: "complete",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);

    expect(screen.queryByRole("button", { name: "Open javascript:alert(1)" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open #heading" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open origin/main" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open @scope/pkg" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open https://example.com/help" }));
    expect(onOpenReference).toHaveBeenCalledWith({ kind: "url", value: "https://example.com/help" }, expect.any(HTMLButtonElement));
  });

  it("does not treat slash-separated words or MIME types as paths", () => {
    const onOpenReference = vi.fn();
    const message = { id: "slash-words", role: "assistant" as const, content: "Use and/or with I/O; MIME is text/html and image/png. Real file: frontend/src/App.tsx", state: "complete", created_at: new Date().toISOString() };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);

    expect(screen.queryByRole("button", { name: "Open and/or" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open I/O" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open text/html" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open image/png" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open frontend/src/App.tsx" })).toBeInTheDocument();
  });

  it("recognizes home-relative paths for macOS local preview", () => {
    const onOpenReference = vi.fn();
    const message = { id: "home-path", role: "assistant" as const, content: "Open ~/Documents/notes.md.", state: "complete", created_at: new Date().toISOString() };

    render(<MessageView message={message} onOpenReference={onOpenReference} />);
    fireEvent.click(screen.getByRole("button", { name: "Open ~/Documents/notes.md" }));

    expect(onOpenReference).toHaveBeenCalledWith({ kind: "path", value: "~/Documents/notes.md" }, expect.any(HTMLButtonElement));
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

  it("shows the output step while its JSON envelope is still streaming in Web mode", () => {
    const content = '{"steps":[{"kind":"output","value":"实时结果已经';
    const message = {
      id: "stream-envelope",
      role: "assistant" as const,
      content,
      state: "streaming",
      created_at: new Date().toISOString(),
    };

    expect(visibleAssistantMessageContent(message)).toBe("实时结果已经");
    expect(visibleAssistantMessageContent({ ...message, content: `${content}显示。` })).toBe("实时结果已经显示。");
  });

  it("decodes escaped characters in an incomplete output envelope", () => {
    expect(visibleStreamingEnvelopeContent('{"steps":[{"kind":"output","value":"line one\\nline \\\"two\\\"'))
      .toBe('line one\nline "two"');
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

  it("hides a persisted workspace tool payload instead of leaving a bare bot icon", () => {
    const message = {
      id: "tool-result",
      role: "assistant" as const,
      content: JSON.stringify({ path: "", entries: [{ name: "report.pdf", path: "report.pdf", kind: "file" }], truncated: false }),
      state: "complete",
      created_at: new Date().toISOString(),
    };

    const { container } = render(<MessageView message={message} />);

    expect(screen.queryByText(/report\.pdf/)).not.toBeInTheDocument();
    expect(container.querySelector(".message.assistant")).toBeNull();
    expect(screen.queryByText("HYPERAGENT")).not.toBeInTheDocument();
    expect(document.querySelector("time")).toBeNull();
  });

  it("hides an assistant turn whose only text is thinking or tool steps", () => {
    const thinkingOnly = {
      id: "thinking-only",
      role: "assistant" as const,
      content: "<think>private reasoning</think>",
      state: "complete",
      created_at: new Date().toISOString(),
    };
    const stepsWithoutOutput = {
      id: "steps-without-output",
      role: "assistant" as const,
      content: JSON.stringify({ steps: [{ kind: "tool_calls", calls: [{ name: "read_file" }] }] }),
      state: "complete",
      created_at: new Date().toISOString(),
    };

    const { container: thinkingContainer } = render(<MessageView message={thinkingOnly} />);
    expect(thinkingContainer.querySelector(".message.assistant")).toBeNull();
    expect(screen.queryByText("HYPERAGENT")).not.toBeInTheDocument();

    const { container: stepsContainer } = render(<MessageView message={stepsWithoutOutput} />);
    expect(stepsContainer.querySelector(".message.assistant")).toBeNull();
  });

  it("keeps the speaker line while a turn is still streaming with no content", () => {
    const message = {
      id: "streaming-empty",
      role: "assistant" as const,
      content: "",
      state: "streaming",
      created_at: new Date().toISOString(),
    };

    render(<MessageView message={message} />);

    expect(screen.getByText("HYPERAGENT")).toBeInTheDocument();
    expect(screen.getByText("Thinking")).toBeInTheDocument();
  });

  it("keeps a user turn that has an attachment but no visible text", () => {
    const attachment = { id: "image-only", original_name: "reference.png", media_type: "image/png", byte_size: 128, width: 16, height: 8, created_at: "2026-08-15T09:00:00.000Z" };
    const message = { id: "image-only-message", role: "user" as const, content: "[[hyperagent-image-attachment:6c08a0a0-68e0-4d1d-8e1a-9cece1c933ee]]", state: "complete", created_at: "2026-08-15T09:00:00.000Z", attachments: [attachment] };

    const { container } = render(<MessageView message={message} />);

    expect(container.querySelector(".message.user")).toBeInTheDocument();
    expect(screen.getByText("YOU")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Preview reference.png" })).toBeInTheDocument();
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

  it("shows that readable file attachments can be opened externally", () => {
    const attachment = { id: "file-1", original_name: "report.pdf", media_type: "application/pdf", byte_size: 2048, kind: "file" as const, width: null, height: null, created_at: "2026-08-15T09:00:00.000Z" };
    const onOpen = vi.fn();
    const message = { id: "file-message", role: "user" as const, content: "Review this", state: "complete", created_at: new Date().toISOString(), attachments: [attachment] };

    render(<MessageView message={message} onPreviewImage={onOpen} />);
    expect(screen.getByText("Received; AI can read this file")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open report.pdf with a system app" }));
    expect(onOpen).toHaveBeenCalledWith(attachment);
  });

  it("renders controlled native audio and video players for media attachments", () => {
    const now = new Date().toISOString();
    const message = { id: "media-message", role: "user" as const, content: "", state: "complete", created_at: now, attachments: [
      { id: "audio-media", original_name: "voice.mp3", media_type: "audio/mpeg", byte_size: 1024, kind: "audio" as const, width: null, height: null, created_at: now },
      { id: "video-media", original_name: "clip.mp4", media_type: "video/mp4", byte_size: 2048, kind: "video" as const, width: null, height: null, created_at: now },
    ] };

    render(<MessageView message={message} />);

    const audio = document.querySelector("audio") as HTMLAudioElement;
    const video = document.querySelector("video") as HTMLVideoElement;
    expect(audio.controls).toBe(true);
    expect(audio.preload).toBe("none");
    expect(audio.src).toContain("/attachments/audio-media/blob");
    expect(video.controls).toBe(true);
    expect(video.preload).toBe("metadata");
    expect(video.src).toContain("/attachments/video-media/blob");
  });

  it("replaces an unavailable attachment thumbnail with a clear local-data status", () => {
    const attachment = { id: "missing-image", original_name: "reference.png", media_type: "image/png", byte_size: 128, width: 16, height: 8, created_at: "2026-08-15T09:00:00.000Z" };
    const message = { id: "missing-image-message", role: "user" as const, content: "Please inspect this", state: "complete", created_at: "2026-08-15T09:00:00.000Z", attachments: [attachment] };

    render(<MessageView message={message} onPreviewImage={vi.fn()} />);
    fireEvent.error(screen.getByAltText("reference.png"));

    expect(screen.getByText("Attachment data unavailable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Attachment data is no longer available: reference.png" })).toBeDisabled();
  });

  it("stays memoized so an unrelated conversation update does not redo the row", () => {
    expect((MessageView as unknown as { $$typeof: symbol }).$$typeof).toBe(Symbol.for("react.memo"));
  });
});
