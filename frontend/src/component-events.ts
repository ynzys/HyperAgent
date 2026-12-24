import { api, type ComponentInstallation, type RunEventStream } from "./api";

const listeners = new Set<(installation: ComponentInstallation) => void>();
let stream: RunEventStream | null = null;

export function subscribeComponentInstallation(listener: (installation: ComponentInstallation) => void) {
  listeners.add(listener);
  if (!stream) {
    try {
      stream = api.componentEvents((event) => {
        for (const current of [...listeners]) current(event.installation);
      });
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
