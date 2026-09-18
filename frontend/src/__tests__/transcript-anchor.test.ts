import { describe, expect, it } from "vitest";
import { TRANSCRIPT_FOLLOW_THRESHOLD_PX, anchorCorrection, captureAnchor, captureVisibleAnchor, firstVisibleChild, isPinnedToBottom } from "../transcript-anchor";

function rect(top: number, bottom: number) {
  return { top, bottom } as DOMRect;
}

function fakeElement(top: number, bottom: number, connected = true) {
  return {
    isConnected: connected,
    getBoundingClientRect: () => rect(top, bottom),
  } as unknown as Element;
}

/** A container whose children carry fixed vertical extents. */
function fakeContainer(options: { containerTop: number; children: { top: number; bottom: number }[] }) {
  return {
    children: options.children.map((child) => fakeElement(child.top, child.bottom)),
    getBoundingClientRect: () => rect(options.containerTop, options.containerTop + 100),
  };
}
describe("transcript anchoring", () => {
  it("follows the bottom within the threshold, and only within it", () => {
    const container = { scrollHeight: 900, scrollTop: 452, clientHeight: 400 };
    expect(container.scrollHeight - container.scrollTop - container.clientHeight).toBe(TRANSCRIPT_FOLLOW_THRESHOLD_PX);
    expect(isPinnedToBottom(container)).toBe(true);
    expect(isPinnedToBottom({ ...container, scrollTop: 451 })).toBe(false);
  });

  it("anchors the first child still visible under the container top", () => {
    const container = fakeContainer({
      containerTop: 100,
      children: [{ top: 40, bottom: 90 }, { top: 90, bottom: 140 }, { top: 140, bottom: 190 }],
    });

    expect(firstVisibleChild(container, 100)).toBe(container.children[1]);
  });

  it("returns no anchor when every child has scrolled past", () => {
    const container = fakeContainer({ containerTop: 100, children: [{ top: 0, bottom: 50 }, { top: 50, bottom: 99 }] });
    expect(firstVisibleChild(container, 100)).toBeNull();
    expect(captureVisibleAnchor(container, container)).toBeNull();
  });

  it("measures the anchor from the container's top edge", () => {
    const container = fakeContainer({ containerTop: 100, children: [{ top: 130, bottom: 180 }] });
    expect(captureVisibleAnchor(container, container)).toEqual({ element: container.children[0], offset: 30 });
  });

  it("refuses to anchor a detached element", () => {
    const container = fakeContainer({ containerTop: 0, children: [] });
    expect(captureAnchor(container, fakeElement(10, 20, false))).toBeNull();
    expect(captureAnchor(container, null)).toBeNull();
  });

  it("corrects scrollTop by how far the anchor moved", () => {
    const containerTop = 0;
    const anchor = { element: fakeElement(100, 120), offset: 100 };
    const container = { getBoundingClientRect: () => rect(containerTop, 400) };
    expect(anchorCorrection(container, anchor)).toBe(0);

    // 200px of content grew above the reader.
    const grown = { element: fakeElement(300, 320), offset: 100 };
    expect(anchorCorrection(container, grown)).toBe(200);

    // Content appended below the reader must not drag them down.
    const appended = { element: fakeElement(100, 120), offset: 100 };
    expect(anchorCorrection(container, appended)).toBe(0);
  });

  it("ignores an anchor that left the document", () => {
    const container = { getBoundingClientRect: () => rect(0, 400) };
    expect(anchorCorrection(container, { element: fakeElement(300, 320, false), offset: 100 })).toBe(0);
    expect(anchorCorrection(container, null)).toBe(0);
  });
});
