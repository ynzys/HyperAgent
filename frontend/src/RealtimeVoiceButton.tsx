import { AudioLines, LoaderCircle, Square } from "lucide-react";
import type { RealtimeSpeechConnectionPhase } from "./realtime-speech";
import { useI18n } from "./i18n";

type RealtimeVoiceButtonProps = {
  phase: RealtimeSpeechConnectionPhase;
  disabled?: boolean;
  unavailable?: boolean;
  className?: string;
  start: () => void | Promise<void>;
  stop: (cancel?: boolean) => void | Promise<void>;
};

export function RealtimeVoiceButton({ phase, disabled = false, unavailable = false, className = "", start, stop }: RealtimeVoiceButtonProps) {
  const { t } = useI18n();
  const active = phase !== "idle";
  const busy = phase === "requesting-microphone" || phase === "starting" || phase === "stopping";
  const label = t(unavailable && !active ? "chat.realtimeVoiceUnavailable" : active ? "chat.realtimeVoiceStop" : "chat.realtimeVoiceStart");

  return <button
    type="button"
    className={`composer-btn voice-record-button realtime-voice-button${className ? ` ${className}` : ""}${phase === "recording" ? " recording" : ""}`}
    aria-label={label}
    aria-pressed={active}
    aria-busy={busy}
    title={label}
    disabled={disabled || busy}
    onClick={() => { if (active) void stop(false); else void start(); }}
  >
    {busy ? <LoaderCircle size={18} className="icon-spin" aria-hidden="true" />
      : active ? <Square size={18} aria-hidden="true" />
        : <AudioLines size={18} aria-hidden="true" />}
  </button>;
}
