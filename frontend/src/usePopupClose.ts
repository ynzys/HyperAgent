import { useEffect, type RefObject } from "react";

type PopupCloseOptions = {
  /** Skip the listeners while the popup is closed. Defaults to true (always listen). */
  active?: boolean;
  /** Use the capture phase for pointerdown, matching menus that must win over bubbling handlers. */
  capture?: boolean;
};

/**
 * Close a popup when a pointer press lands outside `ref` or the user presses Escape.
 *
 * Shared by the model picker and the resource context menu. `App.tsx` keeps its own
 * handler because it multiplexes two menus off one listener via `data-action-menu`.
 */
export function usePopupClose(
  ref: RefObject<HTMLElement | null>,
  onClose: () => void,
  { active = true, capture = false }: PopupCloseOptions = {},
) {
  useEffect(() => {
    if (!active) return;
    const closeOnOutsidePress = (event: PointerEvent) => {
      if (event.target instanceof Node && !ref.current?.contains(event.target)) onClose();
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("pointerdown", closeOnOutsidePress, capture);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePress, capture);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [ref, onClose, active, capture]);
}
