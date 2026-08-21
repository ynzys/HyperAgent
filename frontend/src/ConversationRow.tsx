import { FormEvent, useEffect, useRef } from "react";
import { Archive, ArchiveRestore, MoreHorizontal, Pencil, Pin, Trash2 } from "lucide-react";
import { Conversation } from "./api";
import "./ConversationRow.css";
import { focusFirstMenuItem, handleMenuKeyDown } from "./menu-focus";
import { useMenuOpensUp } from "./menu-placement";
import { useI18n } from "./i18n";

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

function conversationStamp(value: string) {
  const date = new Date(value);
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return new Intl.DateTimeFormat(undefined, sameYear
    ? { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }
    : { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(date);
}

export function ConversationRow({
  item, selected, runActive, menuOpen, renaming, renameValue, busy,
  onSelect, onToggleMenu, onOpenMenu, onBeginRename, onRename, onRenameValueChange,
  onCancelRename, onArchive, onRestore, onDelete, onPinToTop,
}: ConversationRowProps) {
  const { t } = useI18n();
  const archived = item.lifecycle_state === "archived";
  const runIsActive = runActive;
  const blockedActionMessage = t("workspace.blockedChatAction");
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const opensUp = useMenuOpensUp(menuOpen, menuRef);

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
            <input aria-label={t("workspace.chatName")} autoFocus value={renameValue} onChange={(event) => onRenameValueChange(event.target.value)} disabled={busy} />
            <div className="conversation-rename-actions">
              <button type="submit" disabled={busy}>{t("common.save")}</button>
              <button type="button" onClick={onCancelRename} disabled={busy}>{t("common.cancel")}</button>
            </div>
          </form>
        : <button type="button" className="conversation-select" onClick={() => void onSelect(item.id)}>
            <span className="conversation-title">{item.title}</span>
            <span className="conversation-meta">{runIsActive ? t("workspace.running") : archived ? t("workspace.archived") : conversationStamp(item.updated_at)}</span>
          </button>}
      <div className="conversation-menu-wrap" data-action-menu="conversation">
        <button type="button" ref={triggerRef} className="conversation-menu-trigger" aria-label={t("workspace.chatActionsFor", { name: item.title })} aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => onToggleMenu(item.id)} disabled={busy}><MoreHorizontal size={16} /></button>
        {menuOpen && <div ref={menuRef} className={`conversation-menu${opensUp ? " opens-up" : ""}`} role="menu" aria-label={t("workspace.actionsFor", { name: item.title })} onKeyDown={(event) => handleMenuKeyDown(event, menuRef.current, closeMenu, triggerRef)}>
          <button type="button" role="menuitem" onClick={() => onPinToTop(item)} disabled={busy}><Pin size={14} /> {t("workspace.pinToTop")}</button>
          <button type="button" role="menuitem" onClick={() => onBeginRename(item)} disabled={busy}><Pencil size={14} /> {t("workspace.rename")}</button>
          {archived
            ? <button type="button" role="menuitem" onClick={() => void onRestore(item)} disabled={busy}><ArchiveRestore size={14} /> {t("workspace.restore")}</button>
            : <button type="button" role="menuitem" onClick={() => void onArchive(item)} disabled={busy || runIsActive} title={runIsActive ? blockedActionMessage : undefined}><Archive size={14} /> {t("workspace.archive")}</button>}
          <button type="button" role="menuitem" className="danger-text" onClick={() => onDelete(item)} disabled={busy || runIsActive} title={runIsActive ? blockedActionMessage : undefined}><Trash2 size={14} /> {t("common.delete")}</button>
          {runIsActive && <p className="conversation-menu-note">{t("workspace.cancelActiveRun")}</p>}
        </div>}
      </div>
    </div>
  );
}
