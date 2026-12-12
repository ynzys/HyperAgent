import { describe, expect, it } from "vitest";
import {
  addUnreadRunReminder,
  clearConversationRunReminders,
  latestRunReminderByConversation,
  readUnreadRunReminders,
  RUN_REMINDERS_STORAGE_KEY,
  taskbarReminderLabel,
  unreadRunCountsByConversation,
  type UnreadRunReminder,
} from "../run-reminders";

const first: UnreadRunReminder = { conversationId: "chat-1", runId: "run-1", status: "succeeded" };
const second: UnreadRunReminder = { conversationId: "chat-1", runId: "run-2", status: "failed" };
const otherConversation: UnreadRunReminder = { conversationId: "chat-2", runId: "run-3", status: "succeeded" };

describe("unread run reminders", () => {
  it("caps taskbar labels at three and then shows an ellipsis", () => {
    expect(taskbarReminderLabel(0)).toBeUndefined();
    expect(taskbarReminderLabel(1)).toBe("1");
    expect(taskbarReminderLabel(3)).toBe("3");
    expect(taskbarReminderLabel(4)).toBe("…");
  });

  it("loads only valid persisted terminal reminders", () => {
    const storage = {
      getItem: (key: string) => key === RUN_REMINDERS_STORAGE_KEY
        ? JSON.stringify([first, { ...second, status: "running" }, null])
        : null,
    };

    expect(readUnreadRunReminders(storage)).toEqual([first]);
  });

  it("adds each completed run once and counts unread runs by conversation", () => {
    const reminders = addUnreadRunReminder(addUnreadRunReminder([first], first), second);

    expect(reminders).toEqual([first, second]);
    expect(unreadRunCountsByConversation(reminders)).toEqual({ "chat-1": 2 });
    expect(latestRunReminderByConversation(reminders)).toEqual({ "chat-1": "failed" });
  });

  it("clears reminders when their conversation is opened", () => {
    expect(clearConversationRunReminders([first, second, otherConversation], "chat-1")).toEqual([otherConversation]);
    expect(clearConversationRunReminders([first, second, otherConversation], "chat-2")).toEqual([first, second]);
  });
});
