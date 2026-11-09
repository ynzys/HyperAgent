import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { Composer, type ComposerSessionState } from "../Composer";
import { api } from "../api";
import { startVoiceRecording } from "../voice-recorder";

vi.mock("../voice-recorder", () => ({ startVoiceRecording: vi.fn() }));
afterEach(() => vi.restoreAllMocks());

const attachment = { id: "image-1", original_name: "diagram.png", media_type: "image/png", byte_size: 42, width: 12, height: 8, created_at: "2026-11-10T00:00:00Z" };

function mountComposer() {
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
  const onSend = vi.fn().mockResolvedValue(undefined);
  function Draft() {
    const [session, setSession] = useState<ComposerSessionState>({ draft: "Existing draft", selectedMcpRefs: ["mcp:global:research"], pendingImageAttachments: [attachment] });
    return <Composer conversationId="chat-1" project={null} queueCount={0} archived={false} runActive={false} compacting={false} cancelling={false} canStop={false} profiles={[]} modelIdsByProfile={{}} selectedProfileId="" selectedModelId="" contextCapabilityKey="" modelSelectionDisabled={false} conversationRevision="0" projectPolicyVersion={0} onSend={onSend} onCompact={vi.fn()} onCancel={vi.fn()} onModelSelect={vi.fn()} sessionState={session} onSessionStateChange={setSession} />;
  }
  render(<Draft />);
  return onSend;
}

it("fills the latest draft from ASR and preserves attachments without uploading or sending a voice message", async () => {
  const file = new File(["voice"], "voice.weba", { type: "audio/webm" });
  vi.mocked(startVoiceRecording).mockResolvedValue({ stop: vi.fn().mockResolvedValue(file) });
  let resolve!: (text: string) => void;
  const transcribe = vi.spyOn(api, "transcribeVoiceInput").mockReturnValue(new Promise<string>((done) => { resolve = done; }));
  const upload = vi.spyOn(api, "uploadFileAttachment");
  const onSend = mountComposer();
  const record = screen.getByRole("button", { name: "Hold to record" });
  expect(record).toBeEnabled();
  fireEvent.pointerDown(record, { button: 0, pointerId: 1 });
  await screen.findByRole("button", { name: "Recording; release to transcribe" });
  expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
  fireEvent.pointerUp(record, { pointerId: 1 });
  await waitFor(() => expect(transcribe).toHaveBeenCalledWith("chat-1", file));
  expect(screen.getByRole("button", { name: "Transcribing…" })).toBeDisabled();
  expect(within(screen.getByRole("button", { name: "Transcribing…" })).getByRole("status")).toHaveTextContent("Transcribing…");
  expect(screen.getByRole("button", { name: "Transcribing…" }).querySelector("svg")).toHaveClass("icon-spin");
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Edited draft" } });
  await act(async () => resolve("spoken words"));
  expect(screen.getByRole("textbox")).toHaveValue("Edited draft spoken words");
  expect(screen.queryByText("Transcribing…")).not.toBeInTheDocument();
  expect(screen.getByAltText("diagram.png")).toBeInTheDocument();
  expect(upload).not.toHaveBeenCalled();
  expect(onSend).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(onSend).toHaveBeenCalledWith("Edited draft spoken words", ["mcp:global:research"], [attachment]));
});

it("keeps existing draft and attachments when ASR fails", async () => {
  vi.mocked(startVoiceRecording).mockResolvedValue({ stop: vi.fn().mockResolvedValue(new File(["voice"], "voice.m4a")) });
  vi.spyOn(api, "transcribeVoiceInput").mockRejectedValue(new Error("ASR is unavailable"));
  const onSend = mountComposer();
  const record = screen.getByRole("button", { name: "Hold to record" });
  fireEvent.pointerDown(record, { button: 0, pointerId: 1 });
  await screen.findByRole("button", { name: "Recording; release to transcribe" });
  fireEvent.pointerUp(record, { pointerId: 1 });
  expect(await screen.findByRole("alert")).toHaveTextContent("ASR is unavailable");
  expect(screen.queryByText("Transcribing…")).not.toBeInTheDocument();
  expect(screen.getByRole("textbox")).toHaveValue("Existing draft");
  expect(screen.getByAltText("diagram.png")).toBeInTheDocument();
  expect(onSend).not.toHaveBeenCalled();
});
