import { type ReactNode, type RefObject, useEffect, useRef } from "react";

/**
 * Keyboard behaviour for a modal: focus moves into it, Tab stays inside, Escape closes it,
 * and closing gives focus back to whatever had it. Without this a dialog is reachable by
 * mouse only, which is what every other modal in the app also lacked.
 */

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

export function useModalFocus(ref: RefObject<HTMLElement | null>, onClose: () => void, focusInput = false) {
  // Kept in a ref so a caller passing an inline arrow does not re-run the effect (and
  // steal focus back) on every render.
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const container = ref.current;
    const restoreTo = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const focusable = () => Array.from(container?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
    // The panel takes focus rather than its first control: a screen reader announces the
    // dialog and its title, and Enter (which a focused button would accept, closing the
    // dialog) cannot be pressed by accident before the user has read anything.
    if (focusInput) (container?.querySelector<HTMLInputElement>("input:not([disabled])") ?? container)?.focus();
    else container?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        closeRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusable();
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      // The panel itself counts as the position before the first control, so Shift+Tab from
      // there wraps to the end instead of walking back out of the dialog.
      const atStart = active === container || active === first;
      if (event.shiftKey && (atStart || !container?.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      restoreTo?.focus();
    };
  }, [ref]);
}

export type ModalShellProps = {
  /** The dialog's own class: sizing and spacing belong to the caller. */
  className: string;
  /** Optional backdrop class for dialogs with a distinct alignment. */
  backdropClassName?: string;
  labelledBy: string;
  /** A plain dialog, or a confirmation the user must answer. */
  role?: "dialog" | "alertdialog";
  /** Focus the first enabled input on open instead of the dialog panel. */
  focusInput?: boolean;
  dismissOnBackdrop?: boolean;
  onClose: () => void;
  children: ReactNode;
};

/** The backdrop, the panel and the keyboard contract every modal in the app shares. */
export function ModalShell({ className, backdropClassName, labelledBy, role = "dialog", focusInput = false, dismissOnBackdrop = false, onClose, children }: ModalShellProps) {
  const ref = useRef<HTMLElement>(null);
  useModalFocus(ref, onClose, focusInput);
  return <div className={`modal-backdrop${backdropClassName ? ` ${backdropClassName}` : ""}`} role="presentation" onClick={dismissOnBackdrop ? (event) => {
    if (event.target === event.currentTarget) onClose();
  } : undefined}>
    <section ref={ref} className={className} role={role} aria-modal="true" aria-labelledby={labelledBy} tabIndex={-1}>
      {children}
    </section>
  </div>;
}
