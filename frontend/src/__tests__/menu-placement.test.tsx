import { fireEvent, render, screen } from "@testing-library/react";
import { useRef, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useMenuOpensUp } from "../menu-placement";

function MenuHarness() {
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const opensUp = useMenuOpensUp(open, menuRef);

  return <>
    <button type="button" onClick={() => setOpen(true)}>Open menu</button>
    {open && <div ref={menuRef} className={opensUp ? "opens-up" : "opens-down"}>Menu</div>}
  </>;
}

describe("useMenuOpensUp", () => {
  const originalInnerHeight = Object.getOwnPropertyDescriptor(window, "innerHeight");

  afterEach(() => {
    vi.restoreAllMocks();
    if (originalInnerHeight) Object.defineProperty(window, "innerHeight", originalInnerHeight);
  });

  it("opens upward when the menu would extend past the visible viewport", () => {
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 600 });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ bottom: 680 } as DOMRect);

    render(<MenuHarness />);
    fireEvent.click(screen.getByRole("button", { name: "Open menu" }));

    expect(screen.getByText("Menu")).toHaveClass("opens-up");
  });

  it("uses the nearest scrolling container instead of the full viewport", () => {
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return { bottom: this.style.overflowY === "auto" ? 600 : 700 } as DOMRect;
    });

    render(<div style={{ overflowY: "auto" }}><MenuHarness /></div>);
    fireEvent.click(screen.getByRole("button", { name: "Open menu" }));

    expect(screen.getByText("Menu")).toHaveClass("opens-up");
  });
});
