import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { Composer, type ComposerSessionState } from "../Composer";
import { api } from "../api";
import { startRealtimeSpeech, type RealtimeSpeechCallbacks } from "../realtime-speech";

vi.mock("../realtime-speech", () => ({ startRealtimeSpeech: vi.fn() }));
afterEach(() => vi.restoreAllMocks());

it("uses the hold shortcut for live speech and appends final text to the draft", async () => {
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
  let callbacks!: RealtimeSpeechCallbacks;
  const stop = vi.fn().mockResolvedValue(undefined);
  vi.mocked(startRealtimeSpeech).mockImplementation(async (_conversationId, value) => {
    callbacks = value;
    return { stop };
  });
  function Draft() {
    const [session, setSession] = useState<ComposerSessionState>({ draft: "Existing draft", selectedMcpRefs: [] });
    return <Composer conversationId="chat-1" project={null} queueCount={0} archived={false} runActive={false} compacting={false} cancelling={false} canStop={false} profiles={[]} modelIdsByProfile={{}} selectedProfileId="" selectedModelId="" contextCapabilityKey="" modelSelectionDisabled={false} conversationRevision="0" projectPolicyVersion={0} onSend={vi.fn()} onCompact={vi.fn()} onCancel={vi.fn()} onModelSelect={vi.fn()} sessionState={session} onSessionStateChange={setSession} />;
  }

  render(<Draft />);
  const input = screen.getByRole("textbox");
  input.focus();
  fireEvent.keyDown(input, { key: "Control", ctrlKey: true });
  fireEvent.keyDown(input, { key: "Shift", ctrlKey: true, shiftKey: true });
  await waitFor(() => expect(startRealtimeSpeech).toHaveBeenCalledWith("chat-1", expect.any(Object), expect.any(AbortSignal)));
  act(() => callbacks.onInterim("实时"));
  expect(input).toHaveValue("Existing draft 实时");
  expect(document.querySelector(".realtime-voice-status")).toHaveTextContent("Listening");
  act(() => callbacks.onInterim("实时预览继续"));
  expect(input).toHaveValue("Existing draft 实时预览继续");
  act(() => callbacks.onFinal("实时识别结果"));
  fireEvent.keyUp(input, { key: "Shift", ctrlKey: true });
  await waitFor(() => expect(stop).toHaveBeenCalledWith(false));
  expect(input).toHaveValue("Existing draft 实时识别结果");
  await waitFor(() => expect(screen.queryByText("实时识别结果")).not.toBeInTheDocument());
});

it("starts and stops live speech from the composer microphone button", async () => {
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
  const stop = vi.fn().mockResolvedValue(undefined);
  vi.mocked(startRealtimeSpeech).mockResolvedValue({ stop });
  function Draft() {
    const [session, setSession] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [] });
    return <Composer conversationId="chat-1" project={null} queueCount={0} archived={false} runActive={false} compacting={false} cancelling={false} canStop={false} profiles={[]} modelIdsByProfile={{}} selectedProfileId="" selectedModelId="" contextCapabilityKey="" modelSelectionDisabled={false} conversationRevision="0" projectPolicyVersion={0} onSend={vi.fn()} onCompact={vi.fn()} onCancel={vi.fn()} onModelSelect={vi.fn()} sessionState={session} onSessionStateChange={setSession} />;
  }

  render(<Draft />);
  expect(screen.getByRole("textbox")).toHaveAttribute("placeholder", "Ask about this project... (hold Ctrl+Shift to speak)");
  expect(screen.getByRole("button", { name: "Start live voice input" })).toHaveAttribute("title", "Click the microphone to start or finish live dictation, or focus the input and hold Ctrl+Shift; release either key to finish.");
  fireEvent.click(screen.getByRole("button", { name: "Start live voice input" }));
  await waitFor(() => expect(startRealtimeSpeech).toHaveBeenCalledWith("chat-1", expect.any(Object), expect.any(AbortSignal)));
  fireEvent.click(await screen.findByRole("button", { name: "Stop live voice input" }));
  await waitFor(() => expect(stop).toHaveBeenCalledWith(false));
});

it("uses a temporary project-scoped speech session for a conversation draft", async () => {
  vi.spyOn(api, "contextUsage").mockResolvedValue({});
  const createDraftSpeechSession = vi.spyOn(api, "realtimeSpeechDraftSession").mockResolvedValue({
    provider: "qianwen_cloud",
    websocket_url: "ws://localhost/draft-speech",
  });
  const stop = vi.fn().mockResolvedValue(undefined);
  vi.mocked(startRealtimeSpeech).mockImplementation(async (_conversationId, _callbacks, _signal, createSession) => {
    await createSession?.();
    return { stop };
  });

  render(<Composer
    conversationId=""
    project={{ id: "project-1", canonical_path: "C:/workspace/demo", display_name: "Demo", trust_state: "trusted", archived: false, removed: false }}
    queueCount={0}
    archived={false}
    runActive={false}
    compacting={false}
    cancelling={false}
    canStop={false}
    profiles={[]}
    modelIdsByProfile={{}}
    selectedProfileId=""
    selectedModelId=""
    contextCapabilityKey=""
    modelSelectionDisabled={false}
    conversationRevision="0"
    projectPolicyVersion={0}
    onSend={vi.fn()}
    onCompact={vi.fn()}
    onCancel={vi.fn()}
    onModelSelect={vi.fn()}
  />);

  fireEvent.click(screen.getByRole("button", { name: "Start live voice input" }));

  await waitFor(() => expect(createDraftSpeechSession).toHaveBeenCalledWith("project-1", expect.stringMatching(/^(?:draft-.*|[0-9a-f-]{36})$/)));
  expect(screen.getByRole("button", { name: "Stop live voice input" })).toBeInTheDocument();
  expect(stop).not.toHaveBeenCalled();
});
