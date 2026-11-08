import { useCallback, useEffect, useRef, useState } from "react";

export type ChatConnectionStatus = "offline" | "syncing" | null;

/** Connectivity feedback only: it never resubmits a message or cancels a Run. */
export function useChatConnectionStatus(conversationId: string | null, active: boolean) {
  const [status, setStatus] = useState<ChatConnectionStatus>(null);
  const generation = useRef(0);
  const enabled = useRef(active);
  const online = useRef(navigator.onLine !== false);
  enabled.current = active;

  useEffect(() => {
    generation.current++;
    online.current = navigator.onLine !== false;
    setStatus(active && !online.current ? "offline" : null);
    const disconnected = () => {
      generation.current++;
      online.current = false;
      if (enabled.current) setStatus("offline");
    };
    const connected = () => {
      generation.current++;
      online.current = true;
      if (enabled.current) setStatus("syncing");
    };
    window.addEventListener("offline", disconnected);
    window.addEventListener("online", connected);
    return () => {
      generation.current++;
      window.removeEventListener("offline", disconnected);
      window.removeEventListener("online", connected);
    };
  }, [conversationId, active]);

  const version = useCallback(() => generation.current, []);
  const synchronized = useCallback((version: number) => {
    if (enabled.current && online.current && version === generation.current) setStatus(null);
  }, []);
  const failed = useCallback((version: number, reason: unknown) => {
    if (!enabled.current || version !== generation.current) return;
    if (!online.current || reason instanceof TypeError || (reason instanceof DOMException && reason.name === "NetworkError")) setStatus("offline");
  }, []);

  return { status: active ? status : null, version, synchronized, failed };
}
