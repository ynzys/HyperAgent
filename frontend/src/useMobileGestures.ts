import { useEffect, useRef, useState, type RefObject } from "react";

type List = "chats" | "files";
type Options = {
  enabled: boolean;
  canBack: () => boolean;
  onBack: () => boolean;
  canRefresh: (list: List) => boolean;
  onRefresh: (list: List) => Promise<void>;
};
type Gesture = {
  id: number; x: number; y: number; mode: "pending" | "back" | "swipe" | "pull" | "ignore";
  edge: boolean; row: string | null; list: List | null; initial: number; distance: number;
};

/** One direction lock arbitrates list scrolling, row actions and edge navigation. */
export function useMobileGestures(root: RefObject<HTMLElement | null>, options: Options) {
  const latest = useRef(options);
  latest.current = options;
  const [swipe, setSwipe] = useState({ id: "", offset: 0 });
  const swipeRef = useRef(swipe);
  swipeRef.current = swipe;
  const [pull, setPull] = useState<{ list: List | null; distance: number }>({ list: null, distance: 0 });
  const [backDistance, setBackDistance] = useState(0);
  const refreshing = useRef(false);
  const closeSwipe = () => { swipeRef.current = { id: "", offset: 0 }; setSwipe(swipeRef.current); };

  useEffect(() => {
    const node = root.current;
    if (!options.enabled || !node) return;
    let gesture: Gesture | null = null;
    let suppressClickUntil = 0;
    const reset = () => { gesture = null; setPull({ list: null, distance: 0 }); setBackDistance(0); };
    const start = (event: TouchEvent) => {
      reset();
      if (event.touches.length !== 1) { closeSwipe(); return; }
      const target = event.target instanceof Element ? event.target : null;
      if (!target || target.closest("input, textarea, select, video, audio, canvas, pre, .attachment-image-viewer, [data-mobile-no-gesture]")) return;
      const touch = event.touches[0];
      const row = target.closest<HTMLElement>("[data-mobile-swipe-id]")?.dataset.mobileSwipeId ?? null;
      const listNode = target.closest<HTMLElement>("[data-mobile-refresh]");
      const list = listNode?.dataset.mobileRefresh as List | undefined;
      const edge = touch.clientX <= 28 && latest.current.canBack();
      const initial = row === swipeRef.current.id ? swipeRef.current.offset : 0;
      if (row !== swipeRef.current.id) closeSwipe();
      gesture = { id: touch.identifier, x: touch.clientX, y: touch.clientY, mode: "pending", edge, row, list: list && listNode!.scrollTop <= 0 && latest.current.canRefresh(list) ? list : null, initial, distance: 0 };
    };
    const move = (event: TouchEvent) => {
      if (!gesture) return;
      if (event.touches.length !== 1) { closeSwipe(); reset(); return; }
      const touch = Array.from(event.touches).find((item) => item.identifier === gesture!.id);
      if (!touch) return;
      const dx = touch.clientX - gesture.x, dy = touch.clientY - gesture.y;
      if (gesture.mode === "pending" && Math.max(Math.abs(dx), Math.abs(dy)) >= 10) {
        if (Math.abs(dx) > Math.abs(dy) * 1.3) {
          gesture.mode = gesture.edge && dx > 0 ? "back" : gesture.row && (dx < 0 || gesture.initial < 0) ? "swipe" : "ignore";
        } else if (Math.abs(dy) > Math.abs(dx) * 1.3) {
          gesture.mode = gesture.list && dy > 0 && !refreshing.current ? "pull" : "ignore";
          if (gesture.mode === "ignore") closeSwipe();
        }
      }
      if (gesture.mode === "pending" || gesture.mode === "ignore") return;
      event.preventDefault();
      suppressClickUntil = Date.now() + 400;
      if (gesture.mode === "back") { gesture.distance = Math.max(0, dx); setBackDistance(Math.min(100, gesture.distance)); }
      if (gesture.mode === "swipe") {
        const offset = Math.max(-88, Math.min(0, gesture.initial + dx));
        swipeRef.current = { id: gesture.row!, offset }; setSwipe(swipeRef.current);
      }
      if (gesture.mode === "pull") {
        gesture.distance = Math.max(0, Math.min(96, dy * 0.5));
        setPull({ list: gesture.list, distance: gesture.distance });
      }
    };
    const end = () => {
      const finished = gesture;
      reset();
      if (!finished) return;
      if (finished.mode === "back" && finished.distance >= 80) latest.current.onBack();
      if (finished.mode === "swipe") {
        swipeRef.current = swipeRef.current.offset <= -44 ? { id: finished.row!, offset: -88 } : { id: "", offset: 0 };
        setSwipe(swipeRef.current);
      }
      if (finished.mode === "pull" && finished.distance >= 64 && finished.list && latest.current.canRefresh(finished.list) && !refreshing.current) {
        refreshing.current = true;
        void latest.current.onRefresh(finished.list).finally(() => { refreshing.current = false; });
      }
    };
    const cancel = () => { closeSwipe(); reset(); };
    const click = (event: MouseEvent) => {
      if (Date.now() < suppressClickUntil) { event.preventDefault(); event.stopPropagation(); }
    };
    const back = (event: Event) => { if (latest.current.onBack()) event.preventDefault(); };
    node.addEventListener("touchstart", start, { passive: true });
    node.addEventListener("touchmove", move, { passive: false });
    node.addEventListener("touchend", end);
    node.addEventListener("touchcancel", cancel);
    node.addEventListener("click", click, true);
    window.addEventListener("hyperagent:back", back);
    return () => {
      node.removeEventListener("touchstart", start); node.removeEventListener("touchmove", move);
      node.removeEventListener("touchend", end); node.removeEventListener("touchcancel", cancel);
      node.removeEventListener("click", click, true); window.removeEventListener("hyperagent:back", back);
    };
  }, [root, options.enabled]);
  return { swipe, pull, backDistance, closeSwipe };
}
