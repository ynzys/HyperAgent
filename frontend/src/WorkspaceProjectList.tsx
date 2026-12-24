import { type FormEvent, type ReactNode, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { closestCenter, DndContext, type DraggableAttributes, type DraggableSyntheticListeners, DragEndEvent, DragOverlay, DragStartEvent, KeyboardSensor, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Archive, ArchiveRestore, Check, Clock, Folder, FolderOpen, ListMinus, MoreHorizontal, Pencil, Pin, Plus, Trash2, X } from "lucide-react";
import type { Conversation, ConversationState, ImBinding, Project, ProjectListState, Schedule } from "./api";
import { ConversationRow } from "./ConversationRow";
import { focusFirstMenuItem, handleMenuKeyDown } from "./menu-focus";
import { useMenuOpensUp } from "./menu-placement";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

type ProjectSortableRowProps = {
  item: Project;
  selected: boolean;
  disabled: boolean;
  children: (activator: {
    activatorRef: (node: HTMLButtonElement | null) => void;
    activatorAttributes: DraggableAttributes;
    activatorListeners: DraggableSyntheticListeners;
  }) => ReactNode;
  details?: ReactNode;
};

function ProjectSortableRow({ item, selected, disabled, children, details }: ProjectSortableRowProps) {
  const { attributes, isDragging, listeners, setActivatorNodeRef, setNodeRef, transform, transition } = useSortable({ id: item.id, disabled });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return <div ref={setNodeRef} style={style} className={`project-sortable${isDragging ? " dragging" : ""}`}>
    <div className={`project-row${selected ? " selected" : ""}`}>
      {children({ activatorRef: setActivatorNodeRef, activatorAttributes: attributes, activatorListeners: listeners })}
    </div>
    {details}
  </div>;
}

function ProjectDragOverlay({ item }: { item: Project }) {
  return <div className="project-drag-overlay"><strong>{item.display_name}</strong></div>;
}

type ConversationSortableRowProps = {
  item: Conversation;
  disabled: boolean;
  children: ReactNode;
};

function ConversationSortableRow({ item, disabled, children }: ConversationSortableRowProps) {
  const { t } = useI18n();
  const { attributes, isDragging, listeners, setActivatorNodeRef, setNodeRef, transform, transition } = useSortable({ id: item.id, disabled });
  const style = { transform: CSS.Transform.toString(transform), transition };

  return <div ref={setNodeRef} style={style} className={`chat-sortable${isDragging ? " dragging" : ""}`}>
    <button type="button" ref={setActivatorNodeRef} className="chat-drag-handle" disabled={disabled} {...attributes} {...listeners} title={t("workspace.dragToReorder")} aria-label={t("workspace.dragChatToReorder", { name: item.title })}><span className="chat-drag-dot" aria-hidden="true" /></button>
    {children}
  </div>;
}

function ConversationDragOverlay({ item }: { item: Conversation }) {
  return <div className="conversation-drag-overlay"><span className="chat-drag-dot" aria-hidden="true" /><strong>{item.title}</strong></div>;
}

type ProjectActionMenuProps = {
  item: Project;
  projects: Project[];
  open: boolean;
  busy: boolean;
  onMenuChange: (projectId: string | null) => void;
  onRestoreProject: (item: Project) => Promise<void>;
  onRestoreProjectToList: (item: Project) => Promise<void>;
  onDeleteProject: (item: Project) => void;
  onOpenProjectDirectory: (item: Project) => Promise<void>;
  onPinProjectToTop: (item: Project) => void;
  onArchiveProject: (item: Project) => void;
  onRemoveProject: (item: Project) => void;
  onBeginProjectRename: (item: Project) => void;
  onNewProjectSchedule: (item: Project) => void;
};

function ProjectActionMenu({
  item, projects, open, busy, onMenuChange, onRestoreProject, onRestoreProjectToList, onDeleteProject,
  onOpenProjectDirectory, onPinProjectToTop, onArchiveProject, onRemoveProject, onBeginProjectRename, onNewProjectSchedule,
}: ProjectActionMenuProps) {
  const { t } = useI18n();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const opensUp = useMenuOpensUp(open, menuRef);
  const closeMenu = () => onMenuChange(null);

  useEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => focusFirstMenuItem(menuRef.current));
    return () => window.cancelAnimationFrame(frame);
  }, [open]);

  return <>
    <button
      type="button"
      ref={triggerRef}
      className="project-menu-trigger"
      data-action-menu="project"
      disabled={busy}
      onClick={() => onMenuChange(open ? null : item.id)}
      title={t("workspace.projectActions")}
      aria-label={t("workspace.projectActionsFor", { name: item.display_name })}
      aria-haspopup="menu"
      aria-expanded={open}
    ><MoreHorizontal size={16} /></button>
    {open && <div
      ref={menuRef}
      className={`project-menu${opensUp ? " opens-up" : ""}`}
      data-action-menu="project"
      role="menu"
      aria-label={t("workspace.actionsFor", { name: item.display_name })}
      onKeyDown={(event) => handleMenuKeyDown(event, menuRef.current, closeMenu, triggerRef)}
    >{item.removed ? <>
        <button type="button" role="menuitem" onClick={() => void onRestoreProjectToList(item)}><ArchiveRestore size={14} /> {t("workspace.restoreToList")}</button>
        <button type="button" role="menuitem" className="danger-text" onClick={() => onDeleteProject(item)}><Trash2 size={14} /> {t("workspace.deleteData")}</button>
      </> : item.archived ? <>
        <button type="button" role="menuitem" onClick={() => void onRestoreProject(item)}><ArchiveRestore size={14} /> {t("workspace.restore")}</button>
        <button type="button" role="menuitem" className="danger-text" onClick={() => onDeleteProject(item)}><Trash2 size={14} /> {t("workspace.deleteData")}</button>
      </> : <>
        <button type="button" role="menuitem" disabled={projects[0]?.id === item.id} onClick={() => onPinProjectToTop(item)}><Pin size={14} /> {t("workspace.pinToTop")}</button>
        {!IS_WEB_MODE && <button type="button" role="menuitem" onClick={() => void onOpenProjectDirectory(item)}><FolderOpen size={14} /> {t("workspace.openFolder")}</button>}
        <button type="button" role="menuitem" onClick={() => onNewProjectSchedule(item)}><Clock size={14} /> {t("workspace.newSchedule")}</button>
        <button type="button" role="menuitem" onClick={() => onBeginProjectRename(item)}><Pencil size={14} /> {t("workspace.rename")}</button>
        <button type="button" role="menuitem" onClick={() => onArchiveProject(item)}><Archive size={14} /> {t("workspace.archive")}</button>
        <button type="button" role="menuitem" onClick={() => onRemoveProject(item)}><ListMinus size={14} /> {t("common.remove")}</button>
        <button type="button" role="menuitem" className="danger-text" onClick={() => onDeleteProject(item)}><Trash2 size={14} /> {t("workspace.deleteData")}</button>
      </>}</div>}
  </>;
}

type WorkspaceProjectListProps = {
  projects: Project[];
  project: Project | null;
  projectListState: ProjectListState;
  isLoadingProjects: boolean;
  conversationLists: Record<string, Partial<Record<ConversationState, Conversation[]>>>;
  conversationListState: ConversationState;
  expandedProjectIds: Set<string>;
  loadingConversationProjectIds: Set<string>;
  selectedConversationId: string | null;
  runningConversationIds: Set<string>;
  unreadRunCounts?: Record<string, number>;
  unreadRunStatuses?: Record<string, "succeeded" | "failed" | "interrupted">;
  schedulesByConversation: Map<string, Schedule>;
  busyScheduleIds: Set<string>;
  imBindingsByConversation: Record<string, ImBinding[]>;
  imConfigured: boolean;
  activeProjectDragId: string | null;
  activeConversationDrag: { projectId: string; conversationId: string } | null;
  projectActionId: string | null;
  conversationActionId: string | null;
  openProjectMenuId: string | null;
  openConversationMenuId: string | null;
  renamingProjectId: string | null;
  projectRenameValue: string;
  renamingConversationId: string | null;
  renameValue: string;
  conversationOverlayRoot: HTMLElement | null;
  onProjectMenuChange: (projectId: string | null) => void;
  onConversationMenuChange: (conversationId: string | null) => void;
  onProjectRenameValueChange: (value: string) => void;
  onBeginProjectRename: (item: Project) => void;
  onNewProjectSchedule: (item: Project) => void;
  onCancelProjectRename: () => void;
  onRenameProject: (event: FormEvent, projectId: string) => Promise<void>;
  onStartConversationDraft: (item: Project) => Promise<void>;
  onExpandProject: (item: Project) => Promise<void>;
  onRestoreProject: (item: Project) => Promise<void>;
  onRestoreProjectToList: (item: Project) => Promise<void>;
  onDeleteProject: (item: Project) => void;
  onOpenProjectDirectory: (item: Project) => Promise<void>;
  onPinProjectToTop: (item: Project) => void;
  onArchiveProject: (item: Project) => void;
  onRemoveProject: (item: Project) => void;
  onProjectSortStart: (event: DragStartEvent) => void;
  onProjectSortCancel: () => void;
  onProjectSortEnd: (event: DragEndEvent) => void;
  onConversationSortStart: (projectId: string, event: DragStartEvent) => void;
  onConversationSortCancel: () => void;
  onConversationSortEnd: (projectId: string, stateFilter: ConversationState, event: DragEndEvent) => void;
  onSelectConversation: (conversationId: string, owner: Project) => Promise<void>;
  onManageImBindings?: (item: Conversation, owner: Project) => void;
  onBeginConversationRename: (item: Conversation) => void;
  onRenameConversation: (event: FormEvent, conversationId: string) => Promise<void>;
  onConversationRenameValueChange: (value: string) => void;
  onCancelConversationRename: () => void;
  onArchiveConversation: (item: Conversation) => Promise<void>;
  onRestoreConversation: (item: Conversation) => Promise<void>;
  onRequestConversationDeletion: (item: Conversation) => void;
  onPinConversationToTop: (item: Conversation) => void;
  onOpenConversationSchedule: (item: Conversation) => void;
  onAddConversationSchedule: (item: Conversation) => void;
  onToggleConversationSchedule: (item: Conversation, schedule: Schedule) => void;
};

export function WorkspaceProjectList({
  projects, project, projectListState, isLoadingProjects, conversationLists, conversationListState, expandedProjectIds, loadingConversationProjectIds,
  selectedConversationId, runningConversationIds, unreadRunCounts = {}, unreadRunStatuses = {}, schedulesByConversation, busyScheduleIds, imBindingsByConversation, imConfigured, activeProjectDragId, activeConversationDrag, projectActionId, conversationActionId,
  openProjectMenuId, openConversationMenuId, renamingProjectId, projectRenameValue, renamingConversationId, renameValue,
  conversationOverlayRoot, onProjectMenuChange, onConversationMenuChange, onProjectRenameValueChange, onBeginProjectRename, onNewProjectSchedule,
  onCancelProjectRename, onRenameProject, onStartConversationDraft, onExpandProject, onRestoreProject,
  onRestoreProjectToList, onDeleteProject, onOpenProjectDirectory, onPinProjectToTop, onArchiveProject, onRemoveProject,
  onProjectSortStart, onProjectSortCancel, onProjectSortEnd, onConversationSortStart, onConversationSortCancel, onConversationSortEnd,
   onSelectConversation, onManageImBindings, onBeginConversationRename, onRenameConversation, onConversationRenameValueChange, onCancelConversationRename,
  onArchiveConversation, onRestoreConversation, onRequestConversationDeletion, onPinConversationToTop, onOpenConversationSchedule, onAddConversationSchedule, onToggleConversationSchedule,
}: WorkspaceProjectListProps) {
  const { t } = useI18n();
  const projectSortSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
      keyboardCodes: { start: ["Space"], cancel: ["Escape"], end: ["Space", "Enter", "Tab"] },
    }),
  );
  const conversationSortSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  return <DndContext sensors={projectSortSensors} collisionDetection={closestCenter} onDragStart={onProjectSortStart} onDragCancel={onProjectSortCancel} onDragEnd={onProjectSortEnd}>
    <nav className="project-list project-chat-list" aria-busy={isLoadingProjects}>
      {projects.length ? <SortableContext items={projects.map((item) => item.id)} strategy={verticalListSortingStrategy}>{projects.map((item) => {
        if (renamingProjectId === item.id) {
          return <form key={item.id} className="project-rename" onSubmit={(event) => void onRenameProject(event, item.id)}>
            <input value={projectRenameValue} onFocus={(event) => event.currentTarget.select()} onChange={(event) => onProjectRenameValueChange(event.target.value)} autoFocus aria-label={t("workspace.projectName")} />
            <button type="submit" disabled={projectActionId === item.id} title={t("workspace.saveProjectName")} aria-label={t("workspace.saveProjectName")}><Check size={14} /></button>
            <button type="button" onClick={onCancelProjectRename} title={t("workspace.cancelRename")} aria-label={t("workspace.cancelRename")}><X size={14} /></button>
          </form>;
        }
        const chats = conversationLists[item.id]?.[conversationListState] || [];
        const activeDraggedChat = activeConversationDrag?.projectId === item.id
          ? chats.find((chat) => chat.id === activeConversationDrag.conversationId)
          : undefined;
        return <ProjectSortableRow
          key={item.id}
          item={item}
          selected={project?.id === item.id}
          disabled={Boolean(projectActionId)}
          details={expandedProjectIds.has(item.id) ? <div className="project-chat-group" aria-busy={loadingConversationProjectIds.has(item.id)}>
            {loadingConversationProjectIds.has(item.id) ? <div className="conversation-empty">{t("workspace.loadingChats")}</div> : chats.length ? <DndContext sensors={conversationSortSensors} collisionDetection={closestCenter} onDragStart={(event) => onConversationSortStart(item.id, event)} onDragCancel={onConversationSortCancel} onDragEnd={(event) => onConversationSortEnd(item.id, conversationListState, event)}>
              <SortableContext items={chats.map((chat) => chat.id)} strategy={verticalListSortingStrategy}>
                {chats.map((chat) => {
                  const schedule = schedulesByConversation.get(chat.id) ?? null;
                  return <ConversationSortableRow key={chat.id} item={chat} disabled={Boolean(conversationActionId)}>
                    <ConversationRow item={chat} selected={selectedConversationId === chat.id} runActive={Boolean(chat.active_run_status) || runningConversationIds.has(chat.id)} runStatus={chat.active_run_status} unreadRunCount={unreadRunCounts[chat.id] || 0} unreadRunStatus={unreadRunStatuses[chat.id]} schedule={schedule} imBindings={imBindingsByConversation[chat.id]} imConfigured={imConfigured} scheduleBusy={schedule !== null && busyScheduleIds.has(schedule.id)} onOpenSchedule={onOpenConversationSchedule} onManageImBindings={imConfigured && onManageImBindings ? (candidate) => onManageImBindings(candidate, item) : undefined} onAddSchedule={onAddConversationSchedule} onToggleSchedule={onToggleConversationSchedule} menuOpen={openConversationMenuId === chat.id} renaming={renamingConversationId === chat.id} renameValue={renameValue} busy={conversationActionId === chat.id} onSelect={(conversationId) => onSelectConversation(conversationId, item)} onToggleMenu={(id) => onConversationMenuChange(openConversationMenuId === id ? null : id)} onOpenMenu={onConversationMenuChange} onBeginRename={onBeginConversationRename} onRename={onRenameConversation} onRenameValueChange={onConversationRenameValueChange} onCancelRename={onCancelConversationRename} onArchive={onArchiveConversation} onRestore={onRestoreConversation} onDelete={onRequestConversationDeletion} onPinToTop={onPinConversationToTop} />
                  </ConversationSortableRow>;
                })}
              </SortableContext>
              {activeDraggedChat && conversationOverlayRoot && createPortal(
                <DragOverlay><ConversationDragOverlay item={activeDraggedChat} /></DragOverlay>,
                conversationOverlayRoot,
              )}
            </DndContext> : <div className="conversation-empty">{t("workspace.noChats", { state: conversationListState === "archived" ? t("workspace.archived").toLowerCase() : t("workspace.active").toLowerCase() })}</div>}
          </div> : undefined}
        >{({ activatorRef, activatorAttributes, activatorListeners }) => <>
          <div className="project-main">
            <button type="button" className="project-expand" disabled={item.removed || projectActionId === item.id} onClick={() => void onExpandProject(item)} title={expandedProjectIds.has(item.id) ? t("workspace.collapseChats") : t("workspace.expandChats")} aria-label={expandedProjectIds.has(item.id) ? t("workspace.collapseChatsFor", { name: item.display_name }) : t("workspace.expandChatsFor", { name: item.display_name })}>{expandedProjectIds.has(item.id) ? <FolderOpen size={15} /> : <Folder size={15} />}</button>
            <button type="button" ref={activatorRef} className="project-select" disabled={item.removed || projectActionId === item.id} onClick={() => void onExpandProject(item)} title={item.canonical_path} {...activatorAttributes} {...activatorListeners}><span>{item.display_name}</span></button>
            <button type="button" className="project-new-chat" disabled={item.archived || item.removed || projectActionId === item.id} onClick={() => void onStartConversationDraft(item)} title={t("workspace.newChat")} aria-label={t("workspace.newChatIn", { name: item.display_name })}><Plus size={14} /></button>
          </div>
          <ProjectActionMenu item={item} projects={projects} open={openProjectMenuId === item.id} busy={projectActionId === item.id} onMenuChange={onProjectMenuChange} onRestoreProject={onRestoreProject} onRestoreProjectToList={onRestoreProjectToList} onDeleteProject={onDeleteProject} onOpenProjectDirectory={onOpenProjectDirectory} onPinProjectToTop={onPinProjectToTop} onArchiveProject={onArchiveProject} onRemoveProject={onRemoveProject} onBeginProjectRename={onBeginProjectRename} onNewProjectSchedule={onNewProjectSchedule} />
        </>}</ProjectSortableRow>;
      })}</SortableContext> : <div className="project-empty">{projectListState === "archived" ? t("workspace.noArchivedProjects") : projectListState === "removed" ? t("workspace.noRemovedProjects") : t("workspace.openFolderToAddProject")}</div>}
    </nav>
    <DragOverlay>{activeProjectDragId ? <ProjectDragOverlay item={projects.find((item) => item.id === activeProjectDragId)!} /> : null}</DragOverlay>
  </DndContext>;
}
