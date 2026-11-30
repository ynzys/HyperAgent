import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { Composer, type ComposerSessionState } from "../Composer";
import { api } from "../api";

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

it("shows one microphone icon for live voice input and hides press-to-transcribe", () => {
  mountComposer();

  const liveVoiceButton = screen.getByRole("button", { name: "Start live voice input" });
  expect(liveVoiceButton.querySelector("svg")).toHaveClass("lucide-mic");
  expect(screen.queryByRole("button", { name: "Hold to record" })).not.toBeInTheDocument();
});

it("keeps sending the current draft and attachments", async () => {
  const onSend = mountComposer();
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Edited draft" } });
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));

  await waitFor(() => expect(onSend).toHaveBeenCalledWith("Edited draft", ["mcp:global:research"], [attachment]));
});
