import { api, type ImStatusEvent, type RunEventStream } from "./api";

const listeners = new Set<(event: ImStatusEvent | null) => void>();
let stream: RunEventStream | null = null;

function deliver(event: ImStatusEvent | null) {
  for (const listener of [...listeners]) listener(event);
}

export function subscribeImEvents(listener: (event: ImStatusEvent | null) => void) {
  listeners.add(listener);
  if (!stream) {
    try {
      stream = api.imEvents(deliver);
    } catch {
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
