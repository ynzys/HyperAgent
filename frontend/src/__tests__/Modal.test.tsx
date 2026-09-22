import { fireEvent, render, screen } from "@testing-library/react";
import { useRef, useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { ModalShell } from "../Modal";

/** A dialog opened from a button, which is how every modal in the app is reached. */
function Harness({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  return <>
    <button type="button" ref={triggerRef} onClick={() => setOpen(true)}>Open dialog</button>
    {open && <ModalShell className="test-dialog" labelledBy="test-title" onClose={() => { setOpen(false); onClose(); }}>
      <h2 id="test-title">Test dialog</h2>
      <button type="button">First</button>
      <button type="button">Last</button>
    </ModalShell>}
  </>;
}

describe("ModalShell", () => {
  it("moves focus into the dialog when it opens", () => {
    render(<Harness onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));

    // The panel, not the trigger behind the overlay and not its first button.
    const dialog = screen.getByRole("dialog", { name: "Test dialog" });
    expect(dialog).toHaveFocus();
  });

  it("wraps Shift+Tab from the panel itself to the last control", () => {
    render(<Harness onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    const dialog = screen.getByRole("dialog", { name: "Test dialog" });
    dialog.focus();

    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });

    expect(screen.getByRole("button", { name: "Last" })).toHaveFocus();
  });

  it("keeps Tab inside the dialog and wraps at both ends", () => {
    render(<Harness onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    const first = screen.getByRole("button", { name: "First" });
    const last = screen.getByRole("button", { name: "Last" });

    last.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(first).toHaveFocus();

    first.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(last).toHaveFocus();
  });

  it("closes on Escape and hands focus back to what opened it", () => {
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    const trigger = screen.getByRole("button", { name: "Open dialog" });
    // A real click focuses the button before the dialog appears; jsdom's does not.
    trigger.focus();
    fireEvent.click(trigger);

    fireEvent.keyDown(document, { key: "Escape" });

    expect(onClose).toHaveBeenCalledOnce();
    expect(trigger).toHaveFocus();
  });

  it("labels itself and announces that it is modal", () => {
    render(<Harness onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));

    const dialog = screen.getByRole("dialog", { name: "Test dialog" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
  });
});
