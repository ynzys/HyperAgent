import { FormEvent, useEffect, useRef } from "react";
import { Archive, ArchiveRestore, Clock, MessageCircle, MoreHorizontal, Pencil, Pin, Trash2 } from "lucide-react";
import { Conversation, type ImBinding, type Schedule } from "./api";
import "./ConversationRow.css";
import { IS_WEB_MODE } from "./product";
import { focusFirstMenuItem, handleMenuKeyDown } from "./menu-focus";
import { useMenuOpensUp } from "./menu-placement";
import { useI18n } from "./i18n";
import { scheduleMarkerState, type ScheduleMarkerState } from "./schedule-marker";

export type ConversationRowProps = {
  item: Conversation;
  selected: boolean;
  runActive: boolean;
  runStatus?: string | null;
  unreadRunCount?: number;
  unreadRunStatus?: "succeeded" | "failed" | "interrupted";
  schedule?: Schedule | null;
  imBindings?: ImBinding[];
  imConfigured?: boolean;
  scheduleBusy?: boolean;
  onOpenSchedule?: (item: Conversation) => void;
  onManageImBindings?: (item: Conversation) => void;
  onAddSchedule?: (item: Conversation) => void;
  onToggleSchedule?: (item: Conversation, schedule: Schedule) => void;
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

function conversationUpdatedAt(value: string) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export function ConversationRow({
  item, selected, runActive, runStatus, unreadRunCount = 0, unreadRunStatus, schedule = null, imBindings = [], imConfigured = true, scheduleBusy = false, onOpenSchedule, onManageImBindings, onAddSchedule, onToggleSchedule, menuOpen, renaming, renameValue, busy,
  onSelect, onToggleMenu, onOpenMenu, onBeginRename, onRename, onRenameValueChange,
  onCancelRename, onArchive, onRestore, onDelete, onPinToTop,
}: ConversationRowProps) {
  const { t, formatDateTime } = useI18n();
  const displayTitle = item.title;
  const archived = item.lifecycle_state === "archived";
  const runIsActive = runActive;
  const waitingForToolApproval = runStatus === "waiting_approval";
  const blockedActionMessage = t("workspace.blockedChatAction");
  const updatedAt = conversationUpdatedAt(item.updated_at);
  const unreadRunLabel = unreadRunCount > 0 && unreadRunStatus
    ? t(unreadRunStatus === "succeeded" ? "workspace.justCompleted" : "workspace.runFailed", { count: unreadRunCount })
    : null;
  const markerState = schedule ? scheduleMarkerState(schedule) : null;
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

  /** The tooltip carries what the row cannot: which task drives this chat, and its state. */
  function scheduleMarkerTitle(marker: ScheduleMarkerState) {
    if (!schedule) return "";
    if (marker === "disabled") return t("workspace.scheduleMarkerDisabled", { name: schedule.name });
    const next = formatDateTime(schedule.next_run_at, { dateStyle: "short", timeStyle: "short" });
    const detail = marker === "running"
      ? t("schedules.outcome.running")
      : marker === "attention"
        ? schedule.outcome === "needs_approval" ? t("schedules.outcome.needsApproval") : t("schedules.outcome.failed")
        : null;
    const summary = t("workspace.scheduleMarker", { name: schedule.name, time: next });
    return detail ? `${summary} · ${detail}` : summary;
  }

  const markerTitle = markerState ? scheduleMarkerTitle(markerState) : null;
  // The marker is the task's switch, so its label says what a click does — and why
  // nothing happens when the chat it runs in is gone.
  const markerAction = schedule && markerState
    ? schedule.chat_active
      ? t(schedule.enabled ? "workspace.scheduleToggleDisable" : "workspace.scheduleToggleEnable")
      : t("schedules.chatInactiveHint")
    : null;
  const markerLabel = markerTitle && markerAction ? `${markerTitle} · ${markerAction}` : null;
  const chatLabel = t("workspace.chatUpdatedAt", { name: displayTitle, time: updatedAt });
  const rowLabel = unreadRunLabel ? `${chatLabel} · ${unreadRunLabel}` : chatLabel;
  const imProviderLabel = (provider: ImBinding["endpoint"]["provider"]) => t(
    provider === "feishu" ? "chat.imProviderFeishu" : provider === "dingtalk" ? "chat.imProviderDingtalk" : "chat.imProviderWecom",
  );
  const imBindingLabel = imBindings.length === 1
    ? `${imProviderLabel(imBindings[0].endpoint.provider)} · ${imBindings[0].endpoint.display_name || imBindings[0].endpoint.subject_id}`
    : t("chat.imEndpointMultiple", {
        channels: [...new Set(imBindings.map((binding) => imProviderLabel(binding.endpoint.provider)))].join(" + "),
        count: imBindings.length,
      });

  return (
    <div className={`conversation-row ${selected ? "selected" : ""} ${renaming ? "renaming" : ""}`}>
      {renaming
        ? <form className="conversation-rename" onSubmit={(event) => void onRename(event, item.id)}>
            <input aria-label={t("workspace.chatName")} autoFocus value={renameValue} onFocus={(event) => event.currentTarget.select()} onChange={(event) => onRenameValueChange(event.target.value)} disabled={busy} />
            <div className="conversation-rename-actions">
              <button type="submit" disabled={busy}>{t("common.save")}</button>
              <button type="button" onClick={onCancelRename} disabled={busy}>{t("common.cancel")}</button>
            </div>
          </form>
        : <button type="button" className="conversation-select" onClick={() => void onSelect(item.id)} title={rowLabel} aria-label={rowLabel}>
            <span className="conversation-title">{displayTitle}</span>
            {!IS_WEB_MODE && imConfigured && imBindings.length > 0 && <span className="conversation-im-status" title={imBindingLabel} aria-label={imBindingLabel}><MessageCircle size={12} aria-hidden="true" /></span>}
            {runIsActive
              ? <span className={`conversation-status${waitingForToolApproval ? " awaiting-approval" : ""}`}>{waitingForToolApproval ? t("workspace.awaitingToolApproval") : t("workspace.running")}</span>
              : unreadRunCount > 0 && unreadRunStatus && (unreadRunStatus === "succeeded"
                ? <span className="conversation-unread-completion" aria-hidden="true" title={unreadRunLabel || undefined} />
                : <span className="conversation-status unread-run-status failed" aria-hidden="true">{unreadRunLabel}</span>)}
          </button>}
      <div className="conversation-actions" data-action-menu="conversation">
        {schedule && onToggleSchedule && markerState && markerLabel && <button type="button" className={`conversation-schedule ${markerState}`} title={markerLabel} aria-label={markerLabel} aria-pressed={schedule.enabled} disabled={scheduleBusy || !schedule.chat_active} onClick={() => onToggleSchedule(item, schedule)}><Clock size={15} aria-hidden="true" /></button>}
        <button type="button" ref={triggerRef} className="conversation-menu-trigger" aria-label={t("workspace.chatActionsFor", { name: displayTitle })} aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => onToggleMenu(item.id)} disabled={busy}><MoreHorizontal size={16} /></button>
        {menuOpen && <div ref={menuRef} className={`conversation-menu${opensUp ? " opens-up" : ""}`} role="menu" aria-label={t("workspace.actionsFor", { name: displayTitle })} onKeyDown={(event) => handleMenuKeyDown(event, menuRef.current, closeMenu, triggerRef)}>
          <button type="button" role="menuitem" onClick={() => onPinToTop(item)} disabled={busy}><Pin size={14} /> {t("workspace.pinToTop")}</button>
          {!IS_WEB_MODE && imConfigured && !archived && onManageImBindings && <button type="button" role="menuitem" onClick={() => onManageImBindings(item)} disabled={busy}><MessageCircle size={14} /> {t("chat.imManageBindings")}</button>}
          {schedule && onOpenSchedule && <button type="button" role="menuitem" onClick={() => onOpenSchedule(item)} disabled={busy}><Clock size={14} /> {t("workspace.openSchedule")}</button>}
          {!schedule && !archived && onAddSchedule && <button type="button" role="menuitem" onClick={() => onAddSchedule(item)} disabled={busy}><Clock size={14} /> {t("workspace.addSchedule")}</button>}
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
