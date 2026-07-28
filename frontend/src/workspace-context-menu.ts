const EDITABLE_SELECTOR = "input, textarea, [contenteditable='true'], [contenteditable='']";

export function shouldSuppressWorkspaceContextMenu(target: EventTarget | null): boolean {
  return !(target instanceof Element && target.closest(EDITABLE_SELECTOR));
}
