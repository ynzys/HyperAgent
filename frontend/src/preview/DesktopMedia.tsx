import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { type ReactNode, type SyntheticEvent, useCallback, useEffect, useRef, useState } from "react";

export type DesktopMediaSource =
  | { kind: "project"; root: string; path: string }
  | { kind: "local"; path: string }
  | { kind: "attachment"; id: string; name: string };

type MediaHandle = { token: string; mime: string; small: boolean };
export type MediaEvents = {
  onPlay: () => void;
  onPause: () => void;
  ref: (player: HTMLMediaElement | null) => void | (() => void);
  onLoadedMetadataCapture: (event: SyntheticEvent<HTMLMediaElement>) => void;
  onError?: () => void;
};

type Props = {
  source: DesktopMediaSource;
  fallback: string;
  active?: boolean;
  children: (src: string | undefined, events: MediaEvents) => ReactNode;
};

function closeMedia(token: string) {
  void invoke("close_media", { token }).catch(() => undefined);
}

// The caller keys this component by file URL. Hidden tabs can lose their project root temporarily.
export function DesktopMedia({ source, fallback, active = true, children }: Props) {
  const file = useRef(source);
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const position = useRef(0);
  const loaded = active || playing;

  useEffect(() => {
    if (source.kind !== "project" || source.root) file.current = source;
  }, [source]);

  const rememberPosition = useCallback((player: HTMLMediaElement | null) => {
    if (!player) return;
    return () => {
      // A seek can be followed by a tab switch before the next timeupdate.
      if (player.readyState > 0) position.current = player.currentTime;
      player.pause();
    };
  }, []);

  useEffect(() => {
    if (!loaded || failed) return;
    let disposed = false;
    let token: string | undefined;
    let blobUrl: string | undefined;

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
    void open().catch(() => {
      if (!disposed) setFailed(true);
    });
    return () => {
      disposed = true;
      if (token) closeMedia(token);
      if (blobUrl) URL.revokeObjectURL(blobUrl);
      setUrl(undefined);
    };
  }, [loaded, failed]);

  if (!loaded) return null;
  return children(failed ? fallback : url, {
    onPlay: () => setPlaying(true),
    onPause: () => setPlaying(false),
    ref: rememberPosition,
    onLoadedMetadataCapture: (event) => {
      const player = event.currentTarget;
      if (position.current > 0 && position.current < player.duration) player.currentTime = position.current;
    },
    onError: failed ? undefined : () => setFailed(true),
  });
}
