import { useEffect, useRef, useState } from "react";
import { api } from "./api";

export function useVoiceInput(conversationId: string | null | undefined, onText: (text: string) => void, onError: (message: string) => void) {
  const [voiceMode, setVoiceMode] = useState(false);
  const [busy, setBusy] = useState(false);
  const callbacks = useRef({ onText, onError });
  callbacks.current = { onText, onError };
  const session = useRef({ conversationId, version: 0 });
  if (session.current.conversationId !== conversationId) {
    session.current = { conversationId, version: session.current.version + 1 };
  }
  const version = session.current.version;
  const mounted = useRef(true);
  useEffect(() => {
    setVoiceMode(false);
    setBusy(false);
  }, [conversationId]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const current = () => mounted.current && session.current.version === version;

  async function transcribe(file: File) {
    if (!conversationId || !current()) return;
    setBusy(true);
    try {
      const text = await api.transcribeVoiceInput(conversationId, file);
      if (!current()) return;
      callbacks.current.onText(text);
      setVoiceMode(false);
    } catch (error) {
      if (current()) callbacks.current.onError(error instanceof Error ? error.message : "语音识别失败，请重试");
    } finally {
      if (current()) setBusy(false);
    }
  }
  return { voiceMode, busy, setVoiceMode, transcribe, onBusyChange: (value: boolean) => { if (current()) setBusy(value); } };
}
