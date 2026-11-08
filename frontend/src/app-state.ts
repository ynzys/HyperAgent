import type { ConversationState, Detail, ModelCapability, ModelCatalog, Profile, Project, ProjectListState } from "./api";
import type { Conversation } from "./api";
import type { AccentPreference, ChatDensity, ThemePreference } from "./appearance-types";
import type { PendingDeletion } from "./DeleteDialog";

import { ACCENT_STORAGE_KEY, CHAT_DENSITY_STORAGE_KEY, LEGACY_ACCENT_STORAGE_KEY, LEGACY_THEME_STORAGE_KEY, THEME_STORAGE_KEY, readStorageItem } from "./product";
import { readWebCapabilityDefaults, type WebCapabilityDefaults } from "./web-defaults";

export { ACCENT_STORAGE_KEY, CHAT_DENSITY_STORAGE_KEY, THEME_STORAGE_KEY } from "./product";

export function previewWorkspaceKey(projectId: string | null | undefined, conversationId: string | null | undefined) {
  return projectId ? `${projectId}:${conversationId || ""}` : null;
}

export type AppState = {
  projects: Project[];
  project: Project | null;
  conversations: Conversation[];
  conversationLists: Record<string, Partial<Record<ConversationState, Conversation[]>>>;
  expandedProjectIds: Set<string>;
  loadingConversationProjectIds: Set<string>;
  conversation: Detail | null;
  runningConversationIds: Set<string>;
  activeRunIdsByConversation: Record<string, string>;
  cancellingRunIds: Set<string>;
  selectedConversationId: string | null;
  isLoadingConversation: boolean;
  notice: string | null;
  profiles: Profile[];
  catalogs: Record<string, ModelCatalog>;
  showSettings: boolean;
  isChoosingFolder: boolean;
  projectListState: ProjectListState;
  isLoadingProjects: boolean;
  openProjectMenuId: string | null;
  renamingProjectId: string | null;
  projectRenameValue: string;
  projectActionId: string | null;
  isChangingModel: boolean;
  conversationListState: ConversationState;
  isLoadingConversations: boolean;
  previewOpenByWorkspace: Record<string, boolean>;
  openConversationMenuId: string | null;
  renamingConversationId: string | null;
  renameValue: string;
  conversationActionId: string | null;
  pendingDeletion: PendingDeletion | null;
  theme: ThemePreference;
  accent: AccentPreference;
  chatDensity: ChatDensity;
  /** Network capabilities the composer starts a session with; a device preference. */
  webCapabilityDefaults: WebCapabilityDefaults;
  projectPolicyVersion: number;
  /** Bumped when a tool may have changed files, so the preview can re-read the project. */
  workspaceRevision: number;
};

export type AppAction =
  | { type: "SET"; key: keyof AppState; value: AppState[keyof AppState] }
  | { type: "SET_CONVERSATION"; value: Detail | null; transform?: (current: Detail) => Detail }
  | { type: "SET_CONVERSATIONS"; value: Conversation[] | ((prev: Conversation[]) => Conversation[]) }
  | { type: "SET_PROJECT_CONVERSATIONS"; projectId: string; stateFilter: ConversationState; items: Conversation[] }
  | { type: "PATCH_CACHED_CONVERSATION"; value: Conversation }
  | { type: "SET_CONVERSATION_RUN_STATUS"; conversationId: string; status: string | null }
  | { type: "ADVANCE_RUN_PROGRESS"; conversationId: string; runId: string }
  | { type: "SET_EXPANDED_PROJECTS"; value: Set<string> }
  | { type: "SET_LOADING_CONVERSATION_PROJECTS"; value: Set<string> }
  | { type: "SET_CATALOGS"; value: Record<string, ModelCatalog> }
  | { type: "UPSERT_MODEL_CAPABILITY"; profileId: string; baseUrl: string; capability: ModelCapability }
  | { type: "MARK_CONVERSATION_RUN"; conversationId: string; active: boolean; runId?: string | null }
  | { type: "CLEAR_SELECTED_CONVERSATION"; conversationId: string }
  | { type: "SET_THEME"; value: ThemePreference }
  | { type: "SET_ACCENT"; value: AccentPreference }
  | { type: "SET_CHAT_DENSITY"; value: ChatDensity }
  | { type: "SET_WEB_CAPABILITY_DEFAULTS"; value: WebCapabilityDefaults }
  | { type: "SET_PREVIEW_OPEN"; workspaceKey: string; value: boolean }
  | { type: "CLEAR_WORKSPACE" }
  | { type: "RESET_WORKSPACE"; project: Project; conversations: Conversation[] }
  | { type: "INCREMENT_PROJECT_POLICY_VERSION" }
  | { type: "INCREMENT_WORKSPACE_REVISION" };

export function createInitialState(): AppState {
  return {
    projects: [],
    project: null,
    conversations: [],
    conversationLists: {},
    expandedProjectIds: new Set(),
    loadingConversationProjectIds: new Set(),
    conversation: null,
    runningConversationIds: new Set(),
    activeRunIdsByConversation: {},
    cancellingRunIds: new Set(),
    selectedConversationId: null,
    isLoadingConversation: false,
    notice: null,
    profiles: [],
    catalogs: {},
    showSettings: false,
    isChoosingFolder: false,
    projectListState: "active",
    isLoadingProjects: false,
    openProjectMenuId: null,
    renamingProjectId: null,
    projectRenameValue: "",
    projectActionId: null,
    isChangingModel: false,
    conversationListState: "active",
    isLoadingConversations: false,
    previewOpenByWorkspace: {},
    openConversationMenuId: null,
    renamingConversationId: null,
    renameValue: "",
    conversationActionId: null,
    pendingDeletion: null,
    projectPolicyVersion: 0,
    workspaceRevision: 0,
    theme: (() => {
      if (typeof window === "undefined") return "dark" as ThemePreference;
      try {
        const saved = readStorageItem(window.localStorage, THEME_STORAGE_KEY, LEGACY_THEME_STORAGE_KEY);
        return saved === "light" || saved === "system" ? saved as ThemePreference : "dark" as ThemePreference;
      } catch {
        return "dark" as ThemePreference;
      }
    })(),
    accent: (() => {
      if (typeof window === "undefined") return "neutral" as AccentPreference;
      try {
        const saved = readStorageItem(window.localStorage, ACCENT_STORAGE_KEY, LEGACY_ACCENT_STORAGE_KEY);
        const valid: string[] = ["mono", "neutral", "teal", "green", "rose", "purple", "coral", "warm"];
        return valid.includes(saved ?? "") ? saved as AccentPreference : "mono" as AccentPreference;
      } catch {
        return "neutral" as AccentPreference;
      }
    })(),
    chatDensity: (() => {
      if (typeof window === "undefined") return "standard" as ChatDensity;
      try {
        return readStorageItem(window.localStorage, CHAT_DENSITY_STORAGE_KEY) === "compact" ? "compact" : "standard";
      } catch {
        return "standard" as ChatDensity;
      }
    })(),
    webCapabilityDefaults: readWebCapabilityDefaults(typeof window === "undefined" ? null : window.localStorage),
  };
}

export function appReducer(state: AppState, action: AppAction): AppState {
  switch (action.type) {
    case "SET":
      return { ...state, [action.key]: action.value };

    case "SET_CONVERSATION":
      if (action.transform && state.conversation) {
        return { ...state, conversation: action.transform(state.conversation) };
      }
      return { ...state, conversation: action.value };

    case "SET_CONVERSATIONS": {
      const next = typeof action.value === "function" ? action.value(state.conversations) : action.value;
      return { ...state, conversations: next };
    }

    case "SET_PROJECT_CONVERSATIONS": {
      const conversationLists = {
        ...state.conversationLists,
        [action.projectId]: { ...state.conversationLists[action.projectId], [action.stateFilter]: action.items },
      };
      const conversations = state.project?.id === action.projectId && state.conversationListState === action.stateFilter
        ? action.items
        : state.conversations;
      return { ...state, conversationLists, conversations };
    }

    case "PATCH_CACHED_CONVERSATION": {
      const updated = action.value;
      const conversationLists = Object.fromEntries(Object.entries(state.conversationLists).map(([projectId, lists]) => [
        projectId,
        Object.fromEntries(Object.entries(lists).map(([stateFilter, items]) => {
          const belongsInList = projectId === updated.project_id && stateFilter === updated.lifecycle_state;
          return [
            stateFilter,
            items
              ?.map((item) => item.id === updated.id ? { ...item, ...updated } : item)
              .filter((item) => item.id !== updated.id || belongsInList),
          ];
        })),
      ]));
      const targetProjectLists = conversationLists[updated.project_id];
      const targetItems = targetProjectLists?.[updated.lifecycle_state];
      if (targetProjectLists && targetItems && !targetItems.some((item) => item.id === updated.id)) {
        targetProjectLists[updated.lifecycle_state] = [updated, ...targetItems];
      }
      const visibleConversations = state.project
        ? conversationLists[state.project.id]?.[state.conversationListState] || state.conversations
        : state.conversations;
      return { ...state, conversationLists, conversations: visibleConversations };
    }

    case "ADVANCE_RUN_PROGRESS": {
      const { conversationId, runId } = action;
      if (state.activeRunIdsByConversation[conversationId] !== runId) return state;
      const canAdvance = (status: string | null | undefined) => status === "queued" || status === "resolving" || status === "resuming" || status === "running";
      const detail = state.conversation?.conversation.id === conversationId ? state.conversation : null;
      if (detail && (
        !canAdvance(detail.runs.find((run) => run.id === runId)?.status)
        || detail.approvals.some((approval) => approval.run_id === runId && approval.status === "pending")
        || detail.runs.some((run) => run.id !== runId && ["resolving", "resuming", "running", "waiting_approval"].includes(run.status))
        || (detail.conversation.active_run_status != null && !canAdvance(detail.conversation.active_run_status))
      )) return state;
      const needsStatus = (item: Conversation) => item.id === conversationId && item.active_run_status !== "running" && canAdvance(item.active_run_status);
      if ((!detail || (detail.runs.find((run) => run.id === runId)?.status === "running" && detail.conversation.active_run_status === "running"))
        && !state.conversations.some(needsStatus)
        && !Object.values(state.conversationLists).some((lists) => Object.values(lists).some((items) => items?.some(needsStatus)))) return state;
      const patchStatus = (item: Conversation) => needsStatus(item) ? { ...item, active_run_status: "running" } : item;
      return {
        ...state,
        conversation: detail ? {
          ...detail,
          runs: detail.runs.map((run) => run.id === runId && run.status !== "running" ? { ...run, status: "running" } : run),
          conversation: { ...detail.conversation, active_run_status: "running" },
        } : state.conversation,
        conversations: state.conversations.map(patchStatus),
        conversationLists: Object.fromEntries(Object.entries(state.conversationLists).map(([projectId, lists]) => [
          projectId, Object.fromEntries(Object.entries(lists).map(([stateFilter, items]) => [stateFilter, items?.map(patchStatus)])),
        ])),
      };
    }

    case "SET_CONVERSATION_RUN_STATUS": {
      const patchStatus = (item: Conversation) => item.id === action.conversationId ? { ...item, active_run_status: action.status } : item;
      const conversationLists = Object.fromEntries(Object.entries(state.conversationLists).map(([projectId, lists]) => [
        projectId,
        Object.fromEntries(Object.entries(lists).map(([stateFilter, items]) => [stateFilter, items?.map(patchStatus)])),
      ]));
      return {
        ...state,
        conversationLists,
        conversations: state.conversations.map(patchStatus),
        conversation: state.conversation?.conversation.id === action.conversationId
          ? { ...state.conversation, conversation: patchStatus(state.conversation.conversation) }
          : state.conversation,
      };
    }

    case "SET_EXPANDED_PROJECTS":
      return { ...state, expandedProjectIds: action.value };

    case "SET_LOADING_CONVERSATION_PROJECTS":
      return { ...state, loadingConversationProjectIds: action.value };

    case "SET_CATALOGS":
      return { ...state, catalogs: action.value };

    case "UPSERT_MODEL_CAPABILITY": {
      const current = state.catalogs[action.profileId] || { base_url: action.baseUrl, models: [], capabilities: [] };
      const capability = action.capability;
      return {
        ...state,
        catalogs: {
          ...state.catalogs,
          [action.profileId]: {
            ...current,
            models: current.models.includes(capability.model_id) ? current.models : [...current.models, capability.model_id],
            capabilities: [...current.capabilities.filter((item) => item.model_id !== capability.model_id), capability],
          },
        },
      };
    }

    case "MARK_CONVERSATION_RUN": {
      const { conversationId, active, runId } = action;
      // A late completion belongs to its own Run, never a newer send in this chat.
      if (!active && runId && state.activeRunIdsByConversation[conversationId] && state.activeRunIdsByConversation[conversationId] !== runId) return state;
      let nextRunning = state.runningConversationIds;
      let nextActive = state.activeRunIdsByConversation;
      let nextCancelling = state.cancellingRunIds;

      if (state.runningConversationIds.has(conversationId) !== active) {
        nextRunning = new Set(state.runningConversationIds);
        if (active) nextRunning.add(conversationId);
        else nextRunning.delete(conversationId);
      }
      if (active && runId) {
        nextActive = { ...state.activeRunIdsByConversation, [conversationId]: runId };
      } else if (!active) {
        nextActive = { ...state.activeRunIdsByConversation };
        delete nextActive[conversationId];
      }
      if (!active && runId && state.cancellingRunIds.has(runId)) {
        nextCancelling = new Set(state.cancellingRunIds);
        nextCancelling.delete(runId);
      }
      return { ...state, runningConversationIds: nextRunning, activeRunIdsByConversation: nextActive, cancellingRunIds: nextCancelling };
    }

    case "CLEAR_SELECTED_CONVERSATION":
      if (state.selectedConversationId !== action.conversationId) return state;
      return { ...state, selectedConversationId: null, isLoadingConversation: false, conversation: null };

    case "SET_THEME":
      return { ...state, theme: action.value };

    case "SET_ACCENT":
      return { ...state, accent: action.value };

    case "SET_CHAT_DENSITY":
      return { ...state, chatDensity: action.value };

    case "SET_WEB_CAPABILITY_DEFAULTS":
      return { ...state, webCapabilityDefaults: action.value };

    case "SET_PREVIEW_OPEN":
      return {
        ...state,
        previewOpenByWorkspace: { ...state.previewOpenByWorkspace, [action.workspaceKey]: action.value },
      };

    case "CLEAR_WORKSPACE":
      return { ...state, project: null, conversations: [], conversation: null, selectedConversationId: null, isLoadingConversation: false };

    case "RESET_WORKSPACE":
      return {
        ...state,
        project: action.project,
        conversations: action.conversations,
        openConversationMenuId: null,
        renamingConversationId: null,
        openProjectMenuId: null,
        renamingProjectId: null,
        selectedConversationId: null,
        isLoadingConversation: false,
        conversation: null,
        conversationLists: {
          ...state.conversationLists,
          [action.project.id]: { ...state.conversationLists[action.project.id], [state.conversationListState]: action.conversations },
        },
      };

    case "INCREMENT_PROJECT_POLICY_VERSION":
      return { ...state, projectPolicyVersion: state.projectPolicyVersion + 1 };

    case "INCREMENT_WORKSPACE_REVISION":
      return { ...state, workspaceRevision: state.workspaceRevision + 1 };

    default:
      return state;
  }
}
