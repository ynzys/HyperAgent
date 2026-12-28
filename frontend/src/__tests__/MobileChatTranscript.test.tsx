import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Approval, type Detail, type RunEvent } from "../api";
import { MobileChatTranscript } from "../MobileChatTranscript";
import { LOCALE_STORAGE_KEY } from '../i18n/locale-resolver';
import { I18nProvider } from "../i18n";
import { ATTACHMENT_MARKER_PREFIX, viteEnvName } from "../product";

const detail: Detail = {
  conversation: { id: "c1", project_id: "p1", title: "Chat" } as Detail["conversation"],
  messages: [
    { id: "u1", role: "user", content: "Question", created_at: "now", state: "complete", run_id: "r1" },
    { id: "a1", role: "assistant", content: "", created_at: "now", state: "streaming", run_id: "r1" },
  ],
  runs: [{ id: "r1", trigger_message_id: "u1", sequence: 1, status: "running", capability_summary: null, side_effect_event_count: 0 }],
  approvals: [], artifacts: [],
};
const props = { modelLabel: "Test model", sending: false, formatTime: () => "12:00", decidingApprovalId: null, onDecideApproval: vi.fn(), onOpenExport: vi.fn() };
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllEnvs(); vi.unstubAllGlobals(); localStorage.clear(); });

describe("mobile execution feedback", () => {
  it("saves assistant Markdown to the project export directory and opens it in the file preview", async () => {
    const saveMessageExport = vi.spyOn(api, "saveMessageExport").mockResolvedValue({ path: "hydrogen-expert/hyperagent-message-a1.md", name: "hyperagent-message-a1.md" });
    const onOpenExport = vi.fn();
    const answer = { ...detail, runs: [], messages: [{ ...detail.messages[1], content: "Mobile answer", state: "complete" }] };
    render(<I18nProvider><MobileChatTranscript {...props} onOpenExport={onOpenExport} detail={answer} /></I18nProvider>);

    expect(screen.getByRole("button", { name: "另存为图片" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "另存为 Markdown" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /另存为/ })).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "另存为 Markdown" }));

    await waitFor(() => expect(saveMessageExport).toHaveBeenCalledWith("p1", "a1", "md", expect.any(Blob)));
    expect(onOpenExport).toHaveBeenCalledWith("p1", "hydrogen-expert/hyperagent-message-a1.md", "hyperagent-message-a1.md");
    expect(screen.getByRole("status")).toHaveTextContent("已保存到 hydrogen-expert/ 并在预览区打开");
  });

  it("shows attachment-only messages, hides internal markers and opens an image preview", () => {
    const attachment = { id: "11111111-1111-1111-1111-111111111111", original_name: "photo.png", kind: "image" as const, media_type: "image/png", byte_size: 2048, width: 100, height: 100, created_at: "now" };
    const imageDetail = { ...detail, runs: [], messages: [{ ...detail.messages[0], content: `[[${ATTACHMENT_MARKER_PREFIX}:${attachment.id}]]`, attachments: [attachment] }] };
    const { container, rerender } = render(<I18nProvider><MobileChatTranscript {...props} detail={imageDetail} /></I18nProvider>);
    expect(screen.getByRole("img", { name: "photo.png" })).toBeInTheDocument();
    expect(container.textContent).not.toContain(ATTACHMENT_MARKER_PREFIX);
    fireEvent.click(screen.getByRole("button", { name: "预览photo.png" }));
    expect(screen.getByRole("dialog", { name: "photo.png" })).toBeInTheDocument();
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
    rerender(<I18nProvider><MobileChatTranscript {...props} detail={{ ...imageDetail, conversation: { ...detail.conversation, id: "other" } }} /></I18nProvider>);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps assistant file attachments without text and previews text as plain content", async () => {
    const attachment = { id: "notes", original_name: "notes.txt", kind: "file" as const, media_type: "text/plain", byte_size: 12, width: null, height: null, created_at: "now" };
    const fetch = vi.fn().mockResolvedValue(new Response("<b>Plain text</b>"));
    vi.stubGlobal("fetch", fetch);
    render(<I18nProvider><MobileChatTranscript {...props} detail={{ ...detail, runs: [], messages: [{ ...detail.messages[1], content: "", state: "complete", attachments: [attachment] }] }} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: "用系统应用打开 notes.txt" }));
    expect(await screen.findByText("<b>Plain text</b>")).toBeInTheDocument();
    expect(document.querySelector(".mobile-attachment-preview b")).toBeNull();
    expect(fetch).toHaveBeenCalledWith(api.attachmentBlobUrl("notes"), expect.objectContaining({ credentials: "include", signal: expect.any(AbortSignal) }));
  });

  it("uses authenticated iOS image sources for both successful and missing transcript attachments", async () => {
    vi.stubEnv(viteEnvName("IOS_APP"), "true");
    const attachment = { id: "photo", original_name: "photo.png", media_type: "image/png", byte_size: 12, width: 100, height: 100, created_at: "now" };
    const fetchBlob = vi.spyOn(api, "fetchBinaryUrl")
      .mockResolvedValueOnce(new Blob(["image"], { type: "image/png" }))
      .mockRejectedValueOnce(new Error("Attachment not found"));
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:transcript");
    const revoke = vi.spyOn(URL, "revokeObjectURL");
    const { unmount } = render(<I18nProvider><MobileChatTranscript {...props} detail={{ ...detail, runs: [], messages: [{
      ...detail.messages[0], attachments: [attachment, { ...attachment, id: "missing", original_name: "missing.png" }],
    }] }} /></I18nProvider>);

    expect(await screen.findByRole("img", { name: "photo.png" })).toHaveAttribute("src", "blob:transcript");
    await waitFor(() => expect(screen.getByRole("button", { name: "附件数据不再可用：missing.png" })).toBeDisabled());
    expect(fetchBlob.mock.calls).toEqual([[api.attachmentBlobUrl("photo")], [api.attachmentBlobUrl("missing")]]);
    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:transcript");
  });

  it("shows an unavailable image clearly and renders audio/video controls", () => {
    const base = { id: "media", original_name: "media", byte_size: 100, width: null, height: null, created_at: "now" };
    render(<I18nProvider><MobileChatTranscript {...props} detail={{ ...detail, runs: [], messages: [{ ...detail.messages[0], content: "", attachments: [
      { ...base, id: "image", original_name: "missing.png", media_type: "image/png" },
      { ...base, id: "audio", original_name: "clip.mp3", media_type: "audio/mpeg" },
      { ...base, id: "video", original_name: "clip.mp4", media_type: "video/mp4" },
    ] }] }} /></I18nProvider>);
    fireEvent.error(screen.getByRole("img", { name: "missing.png" }));
    expect(screen.getByRole("button", { name: "附件数据不再可用：missing.png" })).toBeDisabled();
    expect(document.querySelector("audio")).toHaveAttribute("controls");
    expect(document.querySelector("video")).toHaveAttribute("controls");
    expect(document.querySelector("video")).not.toHaveAttribute("autoplay");
  });

  it("reports failed attachment reads and explains unsupported document previews", async () => {
    const attachment = { id: "notes", original_name: "notes.txt", kind: "file" as const, media_type: "text/plain", byte_size: 12, width: null, height: null, created_at: "now" };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("", { status: 404 })));
    const { unmount } = render(<I18nProvider><MobileChatTranscript {...props} detail={{ ...detail, runs: [], messages: [{ ...detail.messages[0], attachments: [attachment] }] }} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: "用系统应用打开 notes.txt" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("notes.txt");
    unmount();
    render(<I18nProvider><MobileChatTranscript {...props} detail={{ ...detail, runs: [], messages: [{ ...detail.messages[0], attachments: [{ ...attachment, original_name: "report.docx", media_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" }] }] }} /></I18nProvider>);
    fireEvent.click(screen.getByRole("button", { name: "用系统应用打开 report.docx" }));
    expect(screen.getByText(/此格式暂不支持应用内预览/)).toBeInTheDocument();
  });

  it.each(["queued", "resolving", "resuming"])("uses the shared active headline for %s without an empty answer", (status) => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const { container } = render(<I18nProvider><MobileChatTranscript {...props} detail={{ ...detail, runs: [{ ...detail.runs[0], status }] }} /></I18nProvider>);
    expect(screen.getByText("运行中")).toBeInTheDocument();
    expect(container.querySelector(".is-assistant")).toBeNull();
  });

  it("keeps tool details below the process toggle like Web while the run is active", () => {
    let emit!: (event: RunEvent) => void;
    vi.spyOn(api, "events").mockImplementation((_id, callback) => { emit = callback; return { close: vi.fn() }; });
    const { container } = render(<I18nProvider><MobileChatTranscript {...props} detail={detail} /></I18nProvider>);
    expect(screen.getByText("运行中")).toBeInTheDocument();
    expect(container.querySelector(".is-assistant")).toBeNull();
    expect(screen.queryByText("Test model")).not.toBeInTheDocument();
    expect(screen.getByText("基础聊天")).toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "显示过程" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    act(() => emit({ kind: "tool.started", sequence: 1, payload: { tool_call_id: "t1", tool: { name: "read_file" } } }));
    expect(screen.getByText("运行中")).toBeInTheDocument();
    expect(screen.queryByText("正在执行 read_file")).not.toBeInTheDocument();
    act(() => emit({ kind: "tool.completed", sequence: 2, payload: { tool_call_id: "t1", tool: { name: "read_file" } } }));
    expect(screen.queryByText("已完成 1 项工具调用")).not.toBeInTheDocument();
    expect(container.querySelector(".run-tool-rows")).toBeNull();
    act(() => emit({ kind: "assistant_reasoning", sequence: 3, payload: { text: "Private reasoning text" } }));
    fireEvent.click(toggle);
    expect(screen.getByText("read_file")).toBeInTheDocument();
    expect(screen.queryByText("Private reasoning text")).not.toBeInTheDocument();
    const process = container.querySelector(".run-timeline-process")!;
    expect(toggle.compareDocumentPosition(process) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps the streamed answer visible and removes active feedback on completion", () => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const answer = { ...detail, messages: [detail.messages[0], { ...detail.messages[1], content: "Visible reply" }] };
    const { rerender, container } = render(<I18nProvider><MobileChatTranscript {...props} detail={answer} /></I18nProvider>);
    expect(screen.getByText("Visible reply")).toBeInTheDocument();
    expect(screen.getByText("Test model")).toBeInTheDocument();
    expect(screen.getByText("运行中")).toBeInTheDocument();
    rerender(<I18nProvider><MobileChatTranscript {...props} detail={{ ...answer, runs: [{ ...detail.runs[0], status: "succeeded" }] }} /></I18nProvider>);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(container.querySelectorAll(".is-assistant")).toHaveLength(1);
    expect(screen.getByText("Visible reply")).toBeInTheDocument();
  });

  it("shows recorded usage for a completed run with no assistant body", () => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const completed = {
      ...detail,
      messages: [detail.messages[0], { ...detail.messages[1], content: "", state: "complete" as const }],
      runs: [{
        ...detail.runs[0],
        status: "succeeded",
        usage_summary: {
          input_tokens: 1200, output_tokens: 340, total_tokens: 1540,
          recorded_call_count: 1, through_sequence: 2,
          input_complete: true, output_complete: true, total_complete: true,
          groups: [{
            agent_role: "parent" as const, agent_name: null, agent_call_ids: [], delegation_count: 0, call_count: 1,
            input_tokens: 1200, output_tokens: 340, total_tokens: 1540,
            input_complete: true, output_complete: true, total_complete: true,
          }],
          latest_call: {
            input_tokens: 1200, output_tokens: 340, total_tokens: 1540,
            sequence: 2, model_call_id: "call-1", agent_role: "parent" as const,
            agent_name: "parent-agent", agent_call_id: null,
          },
        },
      }],
    };
    render(<I18nProvider><MobileChatTranscript {...props} detail={completed} /></I18nProvider>);

    expect(screen.getByText("本轮用量：输入 1,200 · 输出 340 · 合计 1,540 · 1 次调用")).toBeInTheDocument();
    expect(screen.getByText("主 Agent")).toBeInTheDocument();
  });

  it("keeps assistant message actions and usage visible when the Run timeline owns the reply", async () => {
    vi.spyOn(api, "runEventLog").mockResolvedValue({ events: [
      { kind: "user.interjection", sequence: 1, payload: { message_ids: ["i1"] } },
      { kind: "assistant_delta", sequence: 2, payload: { text: "Final mobile reply" } },
      { kind: "completed", sequence: 3, payload: {} },
    ] });
    const completed = {
      ...detail,
      messages: [
        { ...detail.messages[0], queue_state: "applied" as const },
        { ...detail.messages[1], content: "Final mobile reply", state: "complete", completed_at: "2026-12-20T00:01:00Z" },
        { id: "i1", role: "user" as const, content: "Add a detail", created_at: "2026-12-20T00:00:30Z", state: "complete", queue_state: "applied" as const, interjection_run_id: "r1", run_id: "r1" },
      ],
      runs: [{ ...detail.runs[0], status: "succeeded", latest_usage: { input_tokens: 10, output_tokens: 5, total_tokens: 15 } }],
    };
    render(<I18nProvider><MobileChatTranscript {...props} detail={completed} /></I18nProvider>);

    expect(await screen.findByText("Final mobile reply")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText("Final mobile reply")).toHaveLength(1));
    expect(screen.getByText("用量：输入 10 · 输出 5 · 合计 15")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "复制消息" })).toBeInTheDocument();
  });

  it("shows actionable approvals and disables repeated decisions", () => {
    vi.spyOn(api, "events").mockReturnValue({ close: vi.fn() });
    const approval = { id: "approval1", run_id: "r1", status: "pending", action_payload: { tools: [{ name: "write_file", args: { path: "notes.txt" } }] } } as unknown as Approval;
    const waiting = { ...detail, runs: [{ ...detail.runs[0], status: "waiting_approval" }], approvals: [approval] };
    const decide = vi.fn();
    const { rerender } = render(<I18nProvider><MobileChatTranscript {...props} detail={waiting} onDecideApproval={decide} /></I18nProvider>);
    expect(screen.getByText("运行中")).toBeInTheDocument();
    expect(screen.getByText("需要审批")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "批准" }));
    expect(decide).toHaveBeenCalledWith("approval1", "approve");
    rerender(<I18nProvider><MobileChatTranscript {...props} detail={waiting} decidingApprovalId="approval1" onDecideApproval={decide} /></I18nProvider>);
    expect(screen.getByRole("button", { name: "批准" })).toBeDisabled();
  });
});

beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));
