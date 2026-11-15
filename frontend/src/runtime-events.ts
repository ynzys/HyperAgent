import { api, type RuntimeEventConnectionStatus, type RunEventStream, type RuntimeRunEvent } from "./api";

/**
 * One app-level push stream, shared by every surface that has to react to Runs it did
 * not start (a scheduled task's Run starts inside the backend).
 *
 * The connection is opened on the first subscriber and closed with the last one, so an
 * open chat and an open settings page can never hold two streams between them.
 */

const listeners = new Set<(event: RuntimeRunEvent) => void>();
const statusListeners = new Set<(status: RuntimeEventConnectionStatus) => void>();
let stream: RunEventStream | null = null;
let connectionStatus: RuntimeEventConnectionStatus = "disconnected";

function deliver(event: RuntimeRunEvent) {
  for (const listener of [...listeners]) listener(event);
}

function updateConnectionStatus(status: RuntimeEventConnectionStatus) {
  connectionStatus = status;
  for (const listener of [...statusListeners]) listener(status);
}

export function subscribeRuntimeEvents(listener: (event: RuntimeRunEvent) => void) {
  listeners.add(listener);
  if (!stream) {
    try {
      stream = api.runtimeEvents(deliver, updateConnectionStatus);
    } catch {
      // No EventSource (or a blocked stream) degrades to "nothing is pushed"; the next
      // subscriber retries, and a reconnecting client refetches when it navigates.
      stream = null;
    }
  }
  return () => {
    listeners.delete(listener);
    if (!listeners.size && stream) {
      stream.close();
      stream = null;
    }
  };
}

export function subscribeRuntimeEventStatus(listener: (status: RuntimeEventConnectionStatus) => void) {
  statusListeners.add(listener);
  listener(connectionStatus);
  return () => { statusListeners.delete(listener); };
}
