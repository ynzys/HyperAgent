import { type ReactNode } from "react";
import { PRODUCT_DISPLAY_NAME } from "./product";
import { FolderPlus, LogOut, Monitor, Moon, PanelLeftClose, RefreshCw, Settings, Sun } from "lucide-react";
import type { ConversationState, ProjectListState } from "./api";
import type { ThemePreference } from "./appearance-types";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

type WorkspaceSidebarProps = {
  projectListState: ProjectListState;
  isChoosingFolder: boolean;
  isLoadingConversations: boolean;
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

export function WorkspaceSidebar({ projectListState, isChoosingFolder, isLoadingConversations, conversationListState, theme, resolvedTheme, onOpenProject, onProjectListStateChange, onConversationListStateChange, onOpenSettings, onLogout, onReload, onToggleTheme, onCollapse, children }: WorkspaceSidebarProps) {
  const { t } = useI18n();
  const nextTheme = resolvedTheme === "dark" ? t("workspace.lightTheme") : t("workspace.darkTheme");
  const themeIcon = theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />;
  const showingActive = conversationListState === "active";

  return <aside className="navigation-rail">
    <div className="brand"><span>{PRODUCT_DISPLAY_NAME}</span><button type="button" className="sidebar-collapse-button" onClick={onCollapse} title={t("workspace.collapseSidebar")} aria-label={t("workspace.collapseSidebar")}><PanelLeftClose size={16} /></button></div>
    <div className="rail-head"><span>{t("workspace.projects")}</span><button type="button" disabled={isChoosingFolder} aria-busy={isChoosingFolder} onClick={onOpenProject} title={t(IS_WEB_MODE ? "workspace.newServerProject" : "workspace.openLocalFolder")} aria-label={t(IS_WEB_MODE ? "workspace.newServerProject" : "workspace.openLocalFolder")}><FolderPlus size={16} /></button></div>
    <div className="project-filter" role="tablist" aria-label={t("workspace.projectState")}><button type="button" className={projectListState === "active" ? "active" : ""} onClick={() => onProjectListStateChange("active")} aria-selected={projectListState === "active"}>{t("workspace.active")}</button><button type="button" className={projectListState === "archived" ? "active" : ""} onClick={() => onProjectListStateChange("archived")} aria-selected={projectListState === "archived"}>{t("workspace.archived")}</button><button type="button" className={projectListState === "removed" ? "active" : ""} onClick={() => onProjectListStateChange("removed")} aria-selected={projectListState === "removed"}>{t("workspace.removed")}</button></div>
    <div className="chat-navigation-head"><span>{t("workspace.chats")}</span><button type="button" className={`conversation-state-filter${showingActive ? " active" : ""}`} role="switch" aria-checked={showingActive} aria-label={t("workspace.chatState")} title={t("workspace.chatState")} onClick={() => onConversationListStateChange(showingActive ? "archived" : "active")} disabled={isLoadingConversations}><span className="conversation-state-filter-label">{showingActive ? t("workspace.active") : t("workspace.archived")}</span><span className="conversation-state-switch" aria-hidden="true"><span /></span></button></div>
    {children}
    <div className="rail-footer"><div className="rail-footer-actions"><button type="button" className="settings-button" onClick={onOpenSettings}><Settings size={16} /> <span>{t("workspace.settings")}</span></button><button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={t("workspace.switchTheme", { theme: nextTheme })} aria-pressed={resolvedTheme === "light"} title={t("workspace.switchTheme", { theme: nextTheme })}>{themeIcon}</button><button type="button" className="reload-button" onClick={onReload} title={t("workspace.reloadApp")} aria-label={t("workspace.reloadApp")}><RefreshCw size={16} /></button>{onLogout && <button type="button" className="logout-button" onClick={onLogout} title={t("workspace.logout")} aria-label={t("workspace.logout")}><LogOut size={16} /></button>}</div></div>
  </aside>;
}
