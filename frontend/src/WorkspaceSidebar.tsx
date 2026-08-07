import { type ReactNode } from "react";
import { FolderPlus, Monitor, Moon, PanelLeftClose, Settings, Sun } from "lucide-react";
import type { ConversationState, ProjectListState } from "./api";
import type { ThemePreference } from "./appearance-types";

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
  onToggleTheme: () => void;
  onCollapse: () => void;
  children: ReactNode;
};

export function WorkspaceSidebar({ projectListState, isChoosingFolder, isLoadingConversations, conversationListState, theme, resolvedTheme, onOpenProject, onProjectListStateChange, onConversationListStateChange, onOpenSettings, onToggleTheme, onCollapse, children }: WorkspaceSidebarProps) {
  const nextTheme = resolvedTheme === "dark" ? "light" : "dark";
  const themeIcon = theme === "system" ? <Monitor size={16} /> : resolvedTheme === "dark" ? <Sun size={16} /> : <Moon size={16} />;

  return <aside className="navigation-rail">
    <div className="brand"><span className="brand-mark">H</span><span>HyperAgent</span><span className="beta">LOCAL</span><button type="button" className="sidebar-collapse-button" onClick={onCollapse} title="Collapse sidebar" aria-label="Collapse sidebar"><PanelLeftClose size={16} /></button></div>
    <div className="rail-head"><span>PROJECTS</span><button type="button" disabled={isChoosingFolder} onClick={onOpenProject} title="Open local folder" aria-label="Open local folder">{isChoosingFolder ? "Opening..." : <FolderPlus size={16} />}</button></div>
    <div className="project-filter" role="tablist" aria-label="Project state"><button type="button" className={projectListState === "active" ? "active" : ""} onClick={() => onProjectListStateChange("active")} aria-selected={projectListState === "active"}>Active</button><button type="button" className={projectListState === "archived" ? "active" : ""} onClick={() => onProjectListStateChange("archived")} aria-selected={projectListState === "archived"}>Archived</button><button type="button" className={projectListState === "removed" ? "active" : ""} onClick={() => onProjectListStateChange("removed")} aria-selected={projectListState === "removed"}>Removed</button></div>
    <div className="chat-navigation-head"><span>CHATS</span><label className="conversation-state-filter"><select aria-label="Chat state" value={conversationListState} onChange={(event) => onConversationListStateChange(event.target.value as ConversationState)} disabled={isLoadingConversations}><option value="active">Active</option><option value="archived">Archived</option></select></label></div>
    {children}
    <div className="rail-footer"><div className="rail-footer-actions"><button type="button" className="settings-button" onClick={onOpenSettings}><Settings size={16} /> <span>Settings</span></button><button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={`Switch to ${nextTheme} theme`} aria-pressed={resolvedTheme === "light"} title={`Switch to ${nextTheme} theme`}>{themeIcon}</button></div></div>
  </aside>;
}
