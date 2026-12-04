import { type ReactNode, useEffect, useRef, useState } from "react";
import { Archive, ChevronDown, FolderOpen, LogOut, Monitor, Moon, PanelLeftClose, Plus, RefreshCw, Settings, Sun, Trash2 } from "lucide-react";
import type { ConversationState, ProjectListState } from "./api";
import type { ThemePreference } from "./appearance-types";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

type WorkspaceSidebarProps = {
  projectListState: ProjectListState;
  isChoosingFolder: boolean;
  isLoadingConversations: boolean;
  showProjectTree?: boolean;
  conversationListState: ConversationState;
  theme: ThemePreference;
  resolvedTheme: Exclude<ThemePreference, "system">;
  onOpenProject: () => void;
  onProjectListStateChange: (state: ProjectListState) => void;
  onConversationListStateChange: (state: ConversationState) => void;
  onOpenSettings: () => void;
  onLogout?: () => void;
  onReload: () => void;
  onToggleTheme: () => void;
  onCollapse: () => void;
  children: ReactNode;
};

export function WorkspaceSidebar({ projectListState, isChoosingFolder, isLoadingConversations, showProjectTree = true, conversationListState, theme, resolvedTheme, onOpenProject, onProjectListStateChange, onConversationListStateChange, onOpenSettings, onLogout, onReload, onToggleTheme, onCollapse, children }: WorkspaceSidebarProps) {
  const { t } = useI18n();
  const nextTheme = resolvedTheme === "dark" ? t("workspace.lightTheme") : t("workspace.darkTheme");
  const themeIcon = theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />;
  const showingActive = conversationListState === "active";
  const [projectFilterOpen, setProjectFilterOpen] = useState(false);
  const projectFilterRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!projectFilterOpen) return;
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (!projectFilterRef.current?.contains(event.target as Node)) setProjectFilterOpen(false);
    };
    document.addEventListener("pointerdown", closeOnOutsideClick);
    return () => document.removeEventListener("pointerdown", closeOnOutsideClick);
  }, [projectFilterOpen]);

  const projectFilterIcon = projectListState === "active"
    ? <FolderOpen size={16} aria-hidden="true" />
    : projectListState === "archived"
      ? <Archive size={16} aria-hidden="true" />
      : <Trash2 size={16} aria-hidden="true" />;
  const projectFilterLabel = projectListState === "active"
    ? t("workspace.showActiveProjects")
    : projectListState === "archived"
      ? t("workspace.showArchivedProjects")
      : t("workspace.showRemovedProjects");

  const selectProjectFilter = (state: ProjectListState) => {
    onProjectListStateChange(state);
    setProjectFilterOpen(false);
  };

  return <aside className="navigation-rail">
    <div className="brand"><span>{IS_WEB_MODE ? "HyperCloud" : "HyperDesktop"}</span><button type="button" className="sidebar-collapse-button" onClick={onCollapse} title={t("workspace.collapseSidebar")} aria-label={t("workspace.collapseSidebar")}><PanelLeftClose size={16} /></button></div>
    <div className="chat-navigation-head">
      <span>{t("workspace.projects")}</span>
      <div className="project-header-actions">
        <button type="button" className="project-open-button" disabled={isChoosingFolder} aria-busy={isChoosingFolder} onClick={onOpenProject} title={t(IS_WEB_MODE ? "workspace.newServerProject" : "workspace.openLocalFolder")} aria-label={t(IS_WEB_MODE ? "workspace.newServerProject" : "workspace.openLocalFolder")}><Plus size={16} strokeWidth={2} aria-hidden="true" /></button>
        <div className="project-filter-menu-wrap" ref={projectFilterRef} onKeyDown={(event) => { if (event.key === "Escape") setProjectFilterOpen(false); }}>
          <button type="button" className="project-filter-trigger" aria-label={projectFilterLabel} title={projectFilterLabel} aria-haspopup="menu" aria-expanded={projectFilterOpen} aria-controls="project-filter-menu" onClick={() => setProjectFilterOpen((open) => !open)}>
            {projectFilterIcon}<ChevronDown size={12} aria-hidden="true" />
          </button>
          {projectFilterOpen && <div className="project-filter-menu" id="project-filter-menu" role="menu" aria-label={t("workspace.projectState")}>
            <button type="button" role="menuitemradio" className={`project-filter-option${projectListState === "active" ? " selected" : ""}`} aria-label={t("workspace.showActiveProjects")} title={t("workspace.showActiveProjects")} aria-checked={projectListState === "active"} onClick={() => selectProjectFilter("active")}><FolderOpen size={16} aria-hidden="true" /></button>
            <button type="button" role="menuitemradio" className={`project-filter-option${projectListState === "archived" ? " selected" : ""}`} aria-label={t("workspace.showArchivedProjects")} title={t("workspace.showArchivedProjects")} aria-checked={projectListState === "archived"} onClick={() => selectProjectFilter("archived")}><Archive size={16} aria-hidden="true" /></button>
            <button type="button" role="menuitemradio" className={`project-filter-option${projectListState === "removed" ? " selected" : ""}`} aria-label={t("workspace.showRemovedProjects")} title={t("workspace.showRemovedProjects")} aria-checked={projectListState === "removed"} onClick={() => selectProjectFilter("removed")}><Trash2 size={16} aria-hidden="true" /></button>
          </div>}
        </div>
      </div>
      <button type="button" className={`conversation-state-filter${showingActive ? " active" : ""}`} role="switch" aria-checked={showingActive} aria-label={t("workspace.chatState")} title={t("workspace.chatState")} onClick={() => onConversationListStateChange(showingActive ? "archived" : "active")} disabled={isLoadingConversations}><span className="conversation-state-filter-label">{showingActive ? t("workspace.activeConversations") : t("workspace.archivedConversations")}</span><span className="conversation-state-switch" aria-hidden="true"><span /></span></button>
    </div>
    {showProjectTree && children}
    <div className="rail-footer"><div className="rail-footer-actions"><button type="button" className="settings-button" onClick={onOpenSettings}><Settings size={16} /> <span>{t("workspace.settings")}</span></button><button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={t("workspace.switchTheme", { theme: nextTheme })} aria-pressed={resolvedTheme === "light"} title={t("workspace.switchTheme", { theme: nextTheme })}>{themeIcon}</button><button type="button" className="reload-button" onClick={onReload} title={t("workspace.reloadApp")} aria-label={t("workspace.reloadApp")}><RefreshCw size={16} /></button>{onLogout && <button type="button" className="logout-button" onClick={onLogout} title={t("workspace.logout")} aria-label={t("workspace.logout")}><LogOut size={16} /></button>}</div></div>
  </aside>;
}
