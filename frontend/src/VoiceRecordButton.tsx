import { useEffect, useImperativeHandle, useRef, useState, type RefObject } from "react";
import { LoaderCircle, Mic, Square } from "lucide-react";
import { useI18n } from "./i18n";
import { startVoiceRecording, type VoiceRecording } from "./voice-recorder";

type VoiceRecordButtonProps = {
  controlRef?: RefObject<VoiceRecordControl | null>;
  disabled?: boolean;
  className?: string;
  onFile: (file: File) => void | Promise<void>;
  onError: (message: string) => void;
  onBusyChange?: (busy: boolean) => void;
  showLabel?: boolean;
};

export type VoiceRecordControl = { start: () => Promise<void>; stop: (cancel?: boolean) => Promise<void> };
type RecordingSession = { recording?: VoiceRecording; released: boolean; cancelled: boolean; finishing: boolean; timer?: ReturnType<typeof setTimeout> };

export function VoiceRecordButton({ controlRef, disabled = false, className = "", onFile, onError, onBusyChange, showLabel = false }: VoiceRecordButtonProps) {
  const { t } = useI18n();
  const [phase, setPhase] = useState<"idle" | "starting" | "recording" | "finishing">("idle");
  const sessionRef = useRef<RecordingSession | null>(null);
  const callbacks = useRef({ onFile, onError, onBusyChange, t });
  callbacks.current = { onFile, onError, onBusyChange, t };

  async function stopRecording(cancel = false) {
    const session = sessionRef.current;
    if (!session) return;
    session.released = true;
    session.cancelled ||= cancel;
    if (!session.recording || session.finishing) return;
    session.finishing = true;
    clearTimeout(session.timer);
    setPhase("finishing");
    try {
      const file = await session.recording.stop(session.cancelled);
      if (file && !session.cancelled) await callbacks.current.onFile(file);
    } catch {
      if (!session.cancelled) callbacks.current.onError(callbacks.current.t("chat.voiceRecordFailed"));
    } finally {
      if (sessionRef.current === session) {
        sessionRef.current = null;
        setPhase("idle");
        callbacks.current.onBusyChange?.(false);
      }
    }
  }

  async function startRecording() {
    if (disabled || sessionRef.current) return;
    const session: RecordingSession = { released: false, cancelled: false, finishing: false };
    sessionRef.current = session;
    setPhase("starting");
    callbacks.current.onBusyChange?.(true);
    try {
      session.recording = await startVoiceRecording();
      if (session.released) { await stopRecording(session.cancelled); return; }
      setPhase("recording");
      session.timer = setTimeout(() => void stopRecording(), 60_000);
    } catch (error) {
      if (!session.cancelled) callbacks.current.onError(callbacks.current.t(error instanceof Error && error.message === "unsupported" ? "chat.voiceUnsupported" : "chat.voicePermissionDenied"));
      if (sessionRef.current === session) { sessionRef.current = null; setPhase("idle"); callbacks.current.onBusyChange?.(false); }
    }
  }

  useImperativeHandle(controlRef, () => ({ start: startRecording, stop: stopRecording }));

  useEffect(() => {
    const cancel = () => { void stopRecording(true); };
    const visibility = () => { if (document.hidden) cancel(); };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", cancel);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", cancel);
      const session = sessionRef.current;
      if (session) {
        session.cancelled = true;
        session.released = true;
        clearTimeout(session.timer);
        if (session.recording && !session.finishing) void stopRecording(true);
      }
    };
  }, []);

  const recording = phase === "recording";
  const transcribing = phase === "finishing";
  const label = t(recording ? "chat.voiceRecordingToText" : phase === "starting" ? "chat.voiceStarting" : phase === "finishing" ? "chat.voiceTranscribing" : "chat.voiceRecord");
  return <button type="button" className={`${className} voice-record-button${recording ? " recording" : ""}${transcribing ? " transcribing" : ""}`.trim()}
    aria-label={label} title={label} aria-pressed={recording} aria-busy={phase === "starting" || phase === "finishing"}
    disabled={disabled || phase === "finishing"}
    data-mobile-no-gesture
    onPointerDown={(event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      void startRecording();
    }}
    onPointerUp={(event) => { event.preventDefault(); void stopRecording(); }}
    onPointerCancel={() => void stopRecording(true)}
    onLostPointerCapture={() => { if (!sessionRef.current?.released) void stopRecording(true); }}
    onKeyDown={(event) => {
      if ((event.key === " " || event.key === "Enter") && !event.repeat) { event.preventDefault(); void startRecording(); }
      if (event.key === "Escape") void stopRecording(true);
    }}
    onKeyUp={(event) => { if (event.key === " " || event.key === "Enter") { event.preventDefault(); void stopRecording(); } }}
    onContextMenu={(event) => event.preventDefault()}
  >{transcribing ? <LoaderCircle size={18} className="icon-spin" aria-hidden="true" /> : phase !== "idle" ? <Square size={18} aria-hidden="true" /> : <Mic size={18} aria-hidden="true" />}
    {(showLabel || transcribing) && <span role={transcribing ? "status" : undefined}>{label}</span>}
  </button>;
}
