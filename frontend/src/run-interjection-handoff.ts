import type { Message } from "./api";

/** Move only messages already present in the conversation into their Run timeline. */
export function loadedInterjectionMessageIds(messageIds: readonly string[], messages: readonly Message[]) {
  const loadedIds = new Set(messages.map((message) => message.id));
  return messageIds.filter((id) => loadedIds.has(id));
}

/** Accepted interjections belong to their target Run timeline before its event arrives. */
export function runTimelineOwnedInterjectionIds(
  messages: readonly Message[],
  eventMessageIds: Iterable<string>,
  activeRunIds: ReadonlySet<string>,
) {
  const loadedIds = new Set(messages.filter((message) => message.role === "user").map((message) => message.id));
  const messageById = new Map(messages.map((message) => [message.id, message]));
  const ownedIds = new Set([...eventMessageIds].filter((id) => {
    const message = messageById.get(id);
    return loadedIds.has(id) && message?.queue_state !== "failed";
  }));
  for (const message of messages) {
    const ownerRunId = message.interjection_run_id || message.run_id;
    if (message.role !== "user" || !ownerRunId) continue;
    if (message.queue_state === "applied"
      || (activeRunIds.has(ownerRunId) && ["pending", "claimed"].includes(message.queue_state || ""))) {
      ownedIds.add(message.id);
    }
  }
  return ownedIds;
}
