import { FormEvent, useEffect, useRef } from "react";
import { Archive, ArchiveRestore, MoreHorizontal, Pencil, Pin, Trash2 } from "lucide-react";
import { Conversation } from "./api";
import "./ConversationRow.css";
import { focusFirstMenuItem, handleMenuKeyDown } from "./menu-focus";

export type ConversationRowProps = {
  item: Conversation;
  selected: boolean;
  runActive: boolean;
  menuOpen: boolean;
  renaming: boolean;
  renameValue: string;
  busy: boolean;
  onSelect: (conversationId: string) => Promise<void>;
  onToggleMenu: (conversationId: string) => void;
  onOpenMenu: (conversationId: string | null) => void;
  onBeginRename: (item: Conversation) => void;
  onRename: (event: FormEvent, conversationId: string) => Promise<void>;
  onRenameValueChange: (value: string) => void;
  onCancelRename: () => void;
  onArchive: (item: Conversation) => Promise<void>;
  onRestore: (item: Conversation) => Promise<void>;
  onDelete: (item: Conversation) => void;
  onPinToTop: (item: Conversation) => void;
};

function time(value: string) {
  return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).format(new Date(value));
}

export function ConversationRow({
  item, selected, runActive, menuOpen, renaming, renameValue, busy,
  onSelect, onToggleMenu, onOpenMenu, onBeginRename, onRename, onRenameValueChange,
  onCancelRename, onArchive, onRestore, onDelete, onPinToTop,
}: ConversationRowProps) {
  const archived = item.lifecycle_state === "archived";
  const runIsActive = runActive;
  const blockedActionMessage = "Cancel the active Run before archiving or deleting this chat.";
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const frame = window.requestAnimationFrame(() => focusFirstMenuItem(menuRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [menuOpen]);

  function closeMenu() {
    onOpenMenu(null);
  }

  return (
    <div className={`conversation-row ${selected ? "selected" : ""} ${renaming ? "renaming" : ""}`}>
      {renaming
        ? <form className="conversation-rename" onSubmit={(event) => void onRename(event, item.id)}>
            <input aria-label="Chat name" autoFocus value={renameValue} onChange={(event) => onRenameValueChange(event.target.value)} disabled={busy} />
            <div className="conversation-rename-actions">
              <button type="submit" disabled={busy}>Save</button>
              <button type="button" onClick={onCancelRename} disabled={busy}>Cancel</button>
            </div>
          </form>
        : <button type="button" className="conversation-select" onClick={() => void onSelect(item.id)}>
            <span className="conversation-title">{item.title}</span>
            <span className="conversation-meta">{runIsActive ? "Running" : archived ? "Archived" : time(item.updated_at)}</span>
          </button>}
      <div className="conversation-menu-wrap" data-action-menu="conversation">
        <button type="button" ref={triggerRef} className="conversation-menu-trigger" aria-label={`Chat actions for ${item.title}`} aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => onToggleMenu(item.id)} disabled={busy}><MoreHorizontal size={16} /></button>
        {menuOpen && <div ref={menuRef} className="conversation-menu" role="menu" aria-label={`Actions for ${item.title}`} onKeyDown={(event) => handleMenuKeyDown(event, menuRef.current, closeMenu, triggerRef)}>
          <button type="button" role="menuitem" onClick={() => onPinToTop(item)} disabled={busy}><Pin size={14} /> Pin to top</button>
          <button type="button" role="menuitem" onClick={() => onBeginRename(item)} disabled={busy}><Pencil size={14} /> Rename</button>
          {archived
            ? <button type="button" role="menuitem" onClick={() => void onRestore(item)} disabled={busy}><ArchiveRestore size={14} /> Restore</button>
            : <button type="button" role="menuitem" onClick={() => void onArchive(item)} disabled={busy || runIsActive} title={runIsActive ? blockedActionMessage : undefined}><Archive size={14} /> Archive</button>}
          <button type="button" role="menuitem" className="danger-text" onClick={() => onDelete(item)} disabled={busy || runIsActive} title={runIsActive ? blockedActionMessage : undefined}><Trash2 size={14} /> Delete</button>
          {runIsActive && <p className="conversation-menu-note">Cancel the active Run before archiving or deleting.</p>}
        </div>}
      </div>
    </div>
  );
}
