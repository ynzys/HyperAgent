import { act, renderHook } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { useVoiceInput } from "../useVoiceInput";

afterEach(() => vi.restoreAllMocks());

it("ignores recognition from a conversation that was left, including switching away and back", async () => {
  let resolve!: (text: string) => void;
  vi.spyOn(api, "transcribeVoiceInput").mockReturnValue(new Promise<string>((done) => { resolve = done; }));
  const onText = vi.fn();
  const onError = vi.fn();
  const { result, rerender } = renderHook(({ id }) => useVoiceInput(id, onText, onError), {
    initialProps: { id: "chat-a" },
    wrapper: ({ children }: { children: ReactNode }) => <StrictMode>{children}</StrictMode>,
  });
  let pending!: Promise<void>;
  act(() => { pending = result.current.transcribe(new File(["voice"], "voice.m4a")); });
  expect(result.current.busy).toBe(true);
  rerender({ id: "chat-b" });
  rerender({ id: "chat-a" });
  await act(async () => { resolve("old transcript"); await pending; });
  expect(onText).not.toHaveBeenCalled();
  expect(onError).not.toHaveBeenCalled();
  expect(result.current.busy).toBe(false);
});

it("does not fill a draft after leaving the mobile chat screen", async () => {
  let resolve!: (text: string) => void;
  vi.spyOn(api, "transcribeVoiceInput").mockReturnValue(new Promise<string>((done) => { resolve = done; }));
  const onText = vi.fn();
  const { result, unmount } = renderHook(() => useVoiceInput("chat-a", onText, vi.fn()));
  let pending!: Promise<void>;
  act(() => { pending = result.current.transcribe(new File(["voice"], "voice.m4a")); });
  unmount();
  await act(async () => { resolve("late transcript"); await pending; });
  expect(onText).not.toHaveBeenCalled();
});
