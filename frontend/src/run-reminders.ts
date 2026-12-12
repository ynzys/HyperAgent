export type RunReminderStatus = "succeeded" | "failed" | "interrupted";

export type UnreadRunReminder = {
  conversationId: string;
  runId: string;
  status: RunReminderStatus;
};

export const RUN_REMINDERS_STORAGE_KEY = "hyperagent.unreadRunReminders.v1";
export const MAX_TASKBAR_REMINDER_COUNT = 3;

export function taskbarReminderLabel(count: number): string | undefined {
  if (count <= 0) return undefined;
  if (count > MAX_TASKBAR_REMINDER_COUNT) return "…";
  return String(count);
}

const REMINDABLE_RUN_STATUSES = new Set<RunReminderStatus>(["succeeded", "failed", "interrupted"]);

export function readUnreadRunReminders(storage: Pick<Storage, "getItem"> | null | undefined): UnreadRunReminder[] {
  try {
    const value = storage?.getItem(RUN_REMINDERS_STORAGE_KEY);
    if (!value) return [];
    const parsed: unknown = JSON.parse(value);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is UnreadRunReminder => (
      typeof item === "object"
      && item !== null
      && typeof item.conversationId === "string"
      && typeof item.runId === "string"
      && typeof item.status === "string"
      && REMINDABLE_RUN_STATUSES.has(item.status as RunReminderStatus)
    ));
  } catch {
    return [];
  }
}

export function addUnreadRunReminder(
  reminders: UnreadRunReminder[],
  reminder: UnreadRunReminder,
): UnreadRunReminder[] {
  if (reminders.some((item) => item.runId === reminder.runId)) return reminders;
  return [...reminders, reminder];
}

export function clearConversationRunReminders(
  reminders: UnreadRunReminder[],
  conversationId: string,
): UnreadRunReminder[] {
  return reminders.filter((reminder) => reminder.conversationId !== conversationId);
}

export function unreadRunCountsByConversation(reminders: UnreadRunReminder[]): Record<string, number> {
  return reminders.reduce<Record<string, number>>((counts, reminder) => {
    counts[reminder.conversationId] = (counts[reminder.conversationId] || 0) + 1;
    return counts;
  }, {});
}

export function latestRunReminderByConversation(reminders: UnreadRunReminder[]): Record<string, RunReminderStatus> {
  return reminders.reduce<Record<string, RunReminderStatus>>((statuses, reminder) => {
    statuses[reminder.conversationId] = reminder.status;
    return statuses;
  }, {});
}
