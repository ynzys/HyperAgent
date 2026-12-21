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
    return loadedIds.has(id) && message?.role === "user" && message.queue_state !== "failed";
  }));
  for (const message of messages) {
    if (message.role !== "user" || message.queue_state === "failed") continue;
    const targetRunId = message.queue_state === "applied"
      ? message.run_id || message.interjection_run_id
      : message.interjection_run_id || message.run_id;
    if (!targetRunId) continue;
    if (message.queue_state === "applied" && message.run_id === targetRunId) {
      ownedIds.add(message.id);
    } else if (["pending", "claimed"].includes(message.queue_state || "")
      && (activeRunIds.has(targetRunId) || ownedIds.has(message.id))) {
      ownedIds.add(message.id);
    }
  }
  return ownedIds;
}

/** A targeted inbox message means a settled Run may need its durable event log replayed. */
export function hasRunInterjectionCandidate(messages: readonly Message[], runId: string) {
  return messages.some((message) => message.role === "user"
    && message.interjection_run_id === runId
    && ["pending", "claimed", "applied"].includes(message.queue_state || ""));
}
