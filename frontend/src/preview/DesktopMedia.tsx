import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { type ReactNode, type SyntheticEvent, useCallback, useEffect, useRef, useState } from "react";

export type DesktopMediaSource =
  | { kind: "project"; root: string; path: string }
  | { kind: "local"; path: string }
  | { kind: "attachment"; id: string; name: string };

type MediaHandle = { token: string; mime: string; small: boolean };
const NATIVE_LOAD_TIMEOUT_MS = 8000;

export type MediaEvents = {
  onPlay: () => void;
  onPause: (event: SyntheticEvent<HTMLMediaElement>) => void;
  ref: (player: HTMLMediaElement | null) => void | (() => void);
  onLoadedMetadataCapture: (event: SyntheticEvent<HTMLMediaElement>) => void;
  onTimeUpdate: (event: SyntheticEvent<HTMLMediaElement>) => void;
  onErrorCapture: (event: SyntheticEvent<HTMLMediaElement>) => void;
  onError?: () => void;
  autoPlay?: boolean;
};

type Props = {
  source: DesktopMediaSource;
  fallback: string;
  active?: boolean;
  autoPlay?: boolean;
  inactive?: ReactNode;
  children: (src: string | undefined, events: MediaEvents) => ReactNode;
};

function closeMedia(token: string) {
  void invoke("close_media", { token }).catch(() => undefined);
}

// The caller keys this component by file URL. Hidden tabs can lose their project root temporarily.
export function DesktopMedia({ source, fallback, active = true, autoPlay = false, inactive = null, children }: Props) {
  const file = useRef(source);
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const position = useRef(0);
  const playerRef = useRef<HTMLMediaElement | null>(null);
  const startedAt = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const resume = useRef(false);
  const hasPlayed = useRef(false);
  const settings = useRef<{ muted: boolean; volume: number; playbackRate: number } | undefined>(undefined);
  const loaded = active || playing;

  useEffect(() => {
    if (source.kind !== "project" || source.root) file.current = source;
  }, [source]);

  const rememberPosition = useCallback((player: HTMLMediaElement | null) => {
    if (!player) return;
    playerRef.current = player;
    return () => {
      // A seek can be followed by a tab switch before the next timeupdate.
      if (player.readyState > 0 && !player.error) position.current = player.currentTime;
      playerRef.current = null;
      player.pause();
    };
  }, []);

  const report = useCallback((route: string, stage: string, reason?: string) => {
    const details = { route, stage, source: file.current.kind, elapsed_ms: Math.round(performance.now() - startedAt.current), reason };
    if (reason) console.warn("[HyperAgent] desktop media", details);
    else console.debug("[HyperAgent] desktop media", details);
  }, []);

  const failNative = useCallback((reason: string) => {
    window.clearTimeout(timer.current);
    report("native", "fallback", reason);
    startedAt.current = performance.now();
    const player = playerRef.current;
    if (player) {
      if (player.currentTime > 0) position.current = player.currentTime;
      settings.current = { muted: player.muted, volume: player.volume, playbackRate: player.playbackRate };
    }
    setFailed(true);
  }, [report]);

  useEffect(() => {
    if (!loaded) {
      setFailed(false);
      hasPlayed.current = false;
      resume.current = false;
      return;
    }
    if (failed) return;
    let disposed = false;
    let token: string | undefined;
    let blobUrl: string | undefined;
    startedAt.current = performance.now();
    timer.current = window.setTimeout(() => {
      if (!disposed) failNative("metadata timeout");
    }, NATIVE_LOAD_TIMEOUT_MS);

    async function open() {
      const handle = await invoke<MediaHandle>("open_media", { source: file.current });
      if (disposed) {
        closeMedia(handle.token);
        return;
      }
      token = handle.token;
      if (!handle.small) {
        setUrl(convertFileSrc(token, "hamedia"));
        return;
      }
      const data = await invoke<ArrayBuffer>("read_small_media", { token });
      // Rust consumes the handle on read. Only the browser Blob remains until unmount.
      token = undefined;
      if (disposed) return;
      blobUrl = URL.createObjectURL(new Blob([data], { type: handle.mime }));
      setUrl(blobUrl);
    }
    void open().catch((error: unknown) => {
      if (!disposed) failNative(String(error));
    });
    return () => {
      disposed = true;
      window.clearTimeout(timer.current);
      if (token) closeMedia(token);
      if (blobUrl) URL.revokeObjectURL(blobUrl);
      setUrl(undefined);
    };
  }, [loaded, failed, failNative]);

  if (!loaded) return inactive;
  return children(failed ? fallback : url, {
    autoPlay: autoPlay && !hasPlayed.current,
    onPlay: () => {
      hasPlayed.current = true;
      resume.current = true;
      setPlaying(true);
    },
    onPause: (event: SyntheticEvent<HTMLMediaElement>) => {
      if (event.currentTarget.error && !failed) return;
      resume.current = false;
      setPlaying(false);
    },
    onTimeUpdate: ({ currentTarget }) => {
      if (!currentTarget.error) position.current = currentTarget.currentTime;
    },
    ref: rememberPosition,
    onLoadedMetadataCapture: (event) => {
      const player = event.currentTarget;
      window.clearTimeout(timer.current);
      report(failed ? "http" : "native", "metadata");
      if (settings.current) {
        Object.assign(player, settings.current);
        settings.current = undefined;
      }
      if (position.current > 0 && position.current < player.duration) player.currentTime = position.current;
      else if (player.tagName === "VIDEO" && player.currentTime === 0 && Number.isFinite(player.duration) && player.duration > 0.001) {
        // WebKit does not paint a poster frame until a seek or play; a small
        // seek makes the first frame visible without changing playback intent.
        player.currentTime = 0.001;
      }
      if (failed && resume.current && player.paused) {
        void player.play().catch((error: unknown) => {
          if (playerRef.current !== player) return;
          report("http", "resume", String(error));
          resume.current = false;
          setPlaying(false);
        });
      }
    },
    onErrorCapture: ({ currentTarget }) => {
      if (!failed) return;
      report("http", "error", `media error ${currentTarget.error?.code ?? "unknown"}`);
      resume.current = false;
      setPlaying(false);
    },
    onError: failed ? undefined : () => failNative(`media error ${playerRef.current?.error?.code ?? "unknown"}`),
  });
}
