import type { KeyboardEvent as ReactKeyboardEvent, RefObject } from "react";

function enabledMenuItems(menu: HTMLElement | null) {
  if (!menu) return [];
  return Array.from(menu.querySelectorAll<HTMLElement>('[role="menuitem"], [role="menuitemradio"]'))
    .filter((item) => !(item instanceof HTMLButtonElement && item.disabled) && item.getAttribute("aria-disabled") !== "true");
}

export function focusFirstMenuItem(menu: HTMLElement | null) {
  enabledMenuItems(menu)[0]?.focus();
}

export function restoreTriggerFocus(triggerRef: RefObject<HTMLElement | null>) {
  window.requestAnimationFrame(() => triggerRef.current?.focus());
}

export function handleMenuKeyDown(
  event: ReactKeyboardEvent<HTMLElement>,
  menu: HTMLElement | null,
  onClose: () => void,
  triggerRef: RefObject<HTMLElement | null>,
) {
  const items = enabledMenuItems(menu);
  if (!items.length) return;
  const currentIndex = items.findIndex((item) => item === document.activeElement);

  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    onClose();
    restoreTriggerFocus(triggerRef);
    return;
  }

  const move = (nextIndex: number) => {
    event.preventDefault();
    items[(nextIndex + items.length) % items.length]?.focus();
  };

  if (event.key === "ArrowDown") move(currentIndex < 0 ? 0 : currentIndex + 1);
  else if (event.key === "ArrowUp") move(currentIndex < 0 ? items.length - 1 : currentIndex - 1);
  else if (event.key === "Home") move(0);
  else if (event.key === "End") move(items.length - 1);
}
