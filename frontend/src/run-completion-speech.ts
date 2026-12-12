import type { RunReminderStatus } from "./run-reminders";
import type { Locale } from "./i18n/types";

export function runCompletionSpeechText(status: RunReminderStatus, locale: Locale): string {
  const failed = status !== "succeeded";
  if (locale === "zh-CN") {
    return failed ? "HyperAgent 任务已经失败" : "HyperAgent 任务已经完成";
  }
  return failed ? "HyperAgent task failed" : "HyperAgent task finished";
}

export function speakRunCompletion(status: RunReminderStatus, locale: Locale): void {
  if (typeof window === "undefined" || typeof SpeechSynthesisUtterance === "undefined") return;
  try {
    const utterance = new SpeechSynthesisUtterance(runCompletionSpeechText(status, locale));
    utterance.lang = locale;
    window.speechSynthesis.speak(utterance);
  } catch {
    // Speech output is optional and must not disrupt Run completion reminders.
  }
}
