/**
 * Scroll policy for the chat transcript.
 *
 * Two things must hold at once: while the reader is at the bottom the newest content
 * stays in view, and while the reader has scrolled away their place must not move when
 * content above the viewport changes height (expanding a process row, a tool result,
 * streaming text, an image finishing loading).
 *
 * The anchor is a real child element plus its offset from the container's top edge, so
 * growth below the viewport leaves it untouched instead of dragging the reader down.
 */

/** Distance from the bottom, in px, within which new content keeps the view pinned. */
export const TRANSCRIPT_FOLLOW_THRESHOLD_PX = 48;

export type TranscriptAnchor = { element: Element; offset: number };

type ScrollMetrics = Pick<HTMLElement, "scrollHeight" | "scrollTop" | "clientHeight">;
type RectSource = { getBoundingClientRect: () => DOMRect };

export function isPinnedToBottom(container: ScrollMetrics, threshold = TRANSCRIPT_FOLLOW_THRESHOLD_PX): boolean {
  return container.scrollHeight - container.scrollTop - container.clientHeight <= threshold;
}

/** Offset of an element's top edge from the container's top edge. */
export function anchorOffset(container: RectSource, element: Element): number {
  return element.getBoundingClientRect().top - container.getBoundingClientRect().top;
}

export function captureAnchor(container: RectSource, element: Element | null | undefined): TranscriptAnchor | null {
  if (!element?.isConnected) return null;
  return { element, offset: anchorOffset(container, element) };
}

export function isUsableAnchor(anchor: { element?: Element | null } | null | undefined): anchor is TranscriptAnchor {
  return Boolean(anchor?.element?.isConnected);
}

/**
 * The first child of `content` whose bottom edge is still below the container's top
 * edge, found by binary search because children are laid out in document order. Keeps
 * the cost off the scroll path when the transcript holds hundreds of turns.
 *
 * `content` is scanned rather than the scroll container itself: a wrapper that holds the
 * whole transcript never moves against the viewport, so it cannot anchor anything.
 */
export function firstVisibleChild(content: { children: ArrayLike<Element> }, containerTop: number): Element | null {
  const { children } = content;
  let low = 0;
  let high = children.length - 1;
  let found: Element | null = null;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (children[middle].getBoundingClientRect().bottom > containerTop) {
      found = children[middle];
      high = middle - 1;
    } else {
      low = middle + 1;
    }
  }
  return found;
}

export function captureVisibleAnchor(content: { children: ArrayLike<Element> } & RectSource, container: RectSource): TranscriptAnchor | null {
  return captureAnchor(container, firstVisibleChild(content, container.getBoundingClientRect().top));
}

/** How far `scrollTop` must move for the anchor to sit at its recorded offset again. */
export function anchorCorrection(container: RectSource, anchor: TranscriptAnchor | null): number {
  if (!isUsableAnchor(anchor)) return 0;
  return anchorOffset(container, anchor.element) - anchor.offset;
}
