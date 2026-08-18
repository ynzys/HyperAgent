import { type RefObject, useLayoutEffect, useState } from "react";

function visibleBottom(element: HTMLElement) {
  let ancestor = element.parentElement;
  while (ancestor) {
    const overflowY = window.getComputedStyle(ancestor).overflowY;
    if (overflowY === "auto" || overflowY === "scroll" || overflowY === "hidden" || overflowY === "clip") {
      return ancestor.getBoundingClientRect().bottom;
    }
    ancestor = ancestor.parentElement;
  }
  return window.innerHeight;
}

export function useMenuOpensUp(open: boolean, menuRef: RefObject<HTMLElement | null>) {
  const [opensUp, setOpensUp] = useState(false);

  useLayoutEffect(() => {
    if (!open) {
      setOpensUp(false);
      return;
    }

    const updatePlacement = () => {
      const menu = menuRef.current;
      setOpensUp(Boolean(menu && menu.getBoundingClientRect().bottom > visibleBottom(menu)));
    };

    updatePlacement();
    window.addEventListener("resize", updatePlacement);
    return () => window.removeEventListener("resize", updatePlacement);
  }, [open, menuRef]);

  return opensUp;
}
