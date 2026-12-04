import { useRef } from "react";
import { LoaderCircle, Mic, Square } from "lucide-react";
import type { RealtimeSpeechConnectionPhase } from "./realtime-speech";
import { useI18n } from "./i18n";

type RealtimeVoiceButtonProps = {
  phase: RealtimeSpeechConnectionPhase;
  disabled?: boolean;
  unavailable?: boolean;
  holdToTalk?: boolean;
  className?: string;
  start: () => void | Promise<void>;
  stop: (cancel?: boolean) => void | Promise<void>;
};

export function RealtimeVoiceButton({ phase, disabled = false, unavailable = false, holdToTalk = false, className = "", start, stop }: RealtimeVoiceButtonProps) {
  const { t } = useI18n();
  const pointerId = useRef<number | null>(null);
  const pressedKey = useRef<string | null>(null);
  const active = phase !== "idle";
  const busy = phase === "requesting-microphone" || phase === "starting" || phase === "stopping";
  const labelKey = unavailable && !active
    ? "chat.realtimeVoiceUnavailable"
    : holdToTalk
      ? active ? "chat.realtimeVoiceRelease" : "chat.realtimeVoiceHold"
      : active ? "chat.realtimeVoiceStop" : "chat.realtimeVoiceStart";
  const label = t(labelKey);
  const title = holdToTalk ? label : t("chat.realtimeVoiceShortcutHint");
  return <button
    type="button"
    className={`composer-btn voice-record-button realtime-voice-button${className ? ` ${className}` : ""}${phase === "recording" ? " recording" : ""}`}
    aria-label={label}
    aria-pressed={active}
    aria-busy={busy}
    title={title}
    disabled={disabled || (busy && !holdToTalk)}
    onPointerDown={holdToTalk ? (event) => {
      if (disabled || event.button !== 0 || event.isPrimary === false || pointerId.current !== null) return;
      event.preventDefault();
      pointerId.current = event.pointerId;
      event.currentTarget.setPointerCapture?.(event.pointerId);
      void start();
    } : undefined}
    onPointerUp={holdToTalk ? (event) => {
      if (pointerId.current !== event.pointerId) return;
      event.preventDefault();
      pointerId.current = null;
      void stop(false);
    } : undefined}
    onPointerCancel={holdToTalk ? (event) => {
      if (pointerId.current !== event.pointerId) return;
      pointerId.current = null;
      void stop(true);
    } : undefined}
    onLostPointerCapture={holdToTalk ? (event) => {
      if (pointerId.current !== event.pointerId) return;
      pointerId.current = null;
      void stop(true);
    } : undefined}
    onKeyDown={holdToTalk ? (event) => {
      if ((event.key !== " " && event.key !== "Enter") || event.repeat || pressedKey.current) return;
      event.preventDefault();
      pressedKey.current = event.key;
      void start();
    } : undefined}
    onKeyUp={holdToTalk ? (event) => {
      if (pressedKey.current !== event.key) return;
      event.preventDefault();
      pressedKey.current = null;
      void stop(false);
    } : undefined}
    onKeyDownCapture={holdToTalk ? (event) => {
      if (event.key !== "Escape" || (!pointerId.current && !pressedKey.current)) return;
      pointerId.current = null;
      pressedKey.current = null;
      void stop(true);
    } : undefined}
    onContextMenu={holdToTalk ? (event) => event.preventDefault() : undefined}
    onClick={() => { if (holdToTalk) return; if (active) void stop(false); else void start(); }}
  >
    {busy ? <LoaderCircle size={18} className="icon-spin" aria-hidden="true" />
      : active ? <Square size={18} aria-hidden="true" />
        : <Mic size={18} aria-hidden="true" />}
  </button>;
}
