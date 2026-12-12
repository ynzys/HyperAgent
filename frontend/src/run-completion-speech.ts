import type { RunReminderStatus } from "./run-reminders";
import type { Locale } from "./i18n/types";

export const DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH = "HyperAgent 任务已经{status}";
export const DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN = "HyperAgent task {status}";

export type RunCompletionVoiceReminderTexts = { zh: string; en: string };

const DEFAULT_REMINDER_TEXTS: RunCompletionVoiceReminderTexts = {
  zh: DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH,
  en: DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN,
};

export function runCompletionSpeechText(status: RunReminderStatus, locale: Locale, texts: RunCompletionVoiceReminderTexts = DEFAULT_REMINDER_TEXTS): string {
  const failed = status !== "succeeded";
  if (locale === "zh-CN") {
    return failed ? "HyperAgent 任务已经失败" : "HyperAgent 任务已经完成";
  }
  return failed ? "HyperAgent task failed" : "HyperAgent task finished";
}

export function speakRunCompletion(status: RunReminderStatus, locale: Locale, texts: RunCompletionVoiceReminderTexts = DEFAULT_REMINDER_TEXTS): void {
  if (typeof window === "undefined" || typeof SpeechSynthesisUtterance === "undefined") return;
  try {
    const utterance = new SpeechSynthesisUtterance(runCompletionSpeechText(status, locale, texts));
    utterance.lang = locale;
    window.speechSynthesis.speak(utterance);
  } catch {
    // Speech output is optional and must not disrupt Run completion reminders.
  }
}
