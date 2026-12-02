import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { startRealtimeSpeech, type RealtimeSpeechCallbacks, type RealtimeSpeechConnection } from "./realtime-speech";

type VoicePhase = "idle" | "requesting-microphone" | "starting" | "recording" | "stopping";
type VoiceSession = {
  resourceKey: string;
  cancelled: boolean;
  released: boolean;
  abortController: AbortController;
  connection: RealtimeSpeechConnection | null;
};

export function useRealtimeVoiceInput(
  conversationId: string | null | undefined,
  onText: (text: string) => void,
  onError: (message: string) => void,
  checkAvailability = false,
  projectId?: string | null,
  draftId = "",
) {
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [interim, setInterim] = useState("");
  const [available, setAvailable] = useState(false);
  const sessionRef = useRef<VoiceSession | null>(null);
  const callbacks = useRef({ onText, onError });
  callbacks.current = { onText, onError };
  const resourceKey = conversationId || (projectId ? `draft:${projectId}:${draftId}` : null);

  const start = useCallback(async () => {
    if (!resourceKey || sessionRef.current) return;
    const session: VoiceSession = { resourceKey, cancelled: false, released: false, abortController: new AbortController(), connection: null };
    sessionRef.current = session;
    setPhase("requesting-microphone");
    setInterim("");
    try {
      const speechCallbacks: RealtimeSpeechCallbacks = {
        onInterim: (text) => { if (sessionRef.current === session && !session.cancelled) setInterim(text); },
        onConnecting: () => { if (sessionRef.current === session && !session.cancelled) setPhase("starting"); },
        onFinal: (text) => {
          if (sessionRef.current === session && !session.cancelled && text.trim()) callbacks.current.onText(text.trim());
        },
        onError: (message) => {
          if (sessionRef.current === session && !session.cancelled) callbacks.current.onError(message);
        },
      };
      const connection = conversationId
        ? await startRealtimeSpeech(conversationId, speechCallbacks, session.abortController.signal)
        : await startRealtimeSpeech("", speechCallbacks, session.abortController.signal, () => api.realtimeSpeechDraftSession(projectId!, draftId));
      session.connection = connection;
      if (sessionRef.current !== session || session.cancelled) {
        await connection.stop(true);
        return;
      }
      if (session.released) {
        setPhase("stopping");
        await connection.stop(false);
        if (sessionRef.current === session) sessionRef.current = null;
        setPhase("idle");
      } else {
        setPhase("recording");
      }
    } catch (error) {
      if (sessionRef.current === session) {
        if (!session.cancelled && !(error instanceof DOMException && error.name === "AbortError")) {
          callbacks.current.onError(error instanceof Error ? error.message : "实时语音识别失败");
        }
        sessionRef.current = null;
        setPhase("idle");
        setInterim("");
      }
    }
  }, [conversationId, projectId, draftId, resourceKey]);

  const stop = useCallback(async (cancel = false) => {
    const session = sessionRef.current;
    if (!session) return;
    session.released = true;
    session.cancelled ||= cancel;
    if (!session.connection) {
      session.abortController.abort();
      sessionRef.current = null;
      setPhase("idle");
      setInterim("");
      return;
    }
    setPhase(cancel ? "idle" : "stopping");
    if (cancel) setInterim("");
    await session.connection.stop(cancel);
    if (sessionRef.current === session) sessionRef.current = null;
    setPhase("idle");
    setInterim("");
  }, []);

  useEffect(() => {
    let current = true;
    setAvailable(false);
    if (checkAvailability && conversationId) {
      void api.realtimeSpeechStatus(conversationId)
        .then((status) => { if (current) setAvailable(status.enabled); })
        .catch(() => { if (current) setAvailable(false); });
    }
    return () => { current = false; };
  }, [conversationId, checkAvailability]);

  useEffect(() => {
    setPhase("idle");
    setInterim("");
    return () => {
      const session = sessionRef.current;
      if (!session) return;
      session.cancelled = true;
      if (session.connection) void session.connection.stop(true);
      sessionRef.current = null;
    };
  }, [resourceKey]);

  return { available, phase, interim, start, stop };
}
