import { FormEvent, type PointerEvent, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, CalendarClock, Check, ChevronDown, ChevronRight, Code2, Download, Eye, File, Folder, FolderOpen, Hand, Keyboard, Mic, LoaderCircle, LogOut, MessageSquare, MoreHorizontal, Pencil, Plus, RefreshCw, Send, Settings2, ShieldAlert, Square, Trash2, Upload, X } from "lucide-react";
import { api, ApiError, type AgentDescriptor, type Conversation, type McpServerDescriptor, type MessageAttachment, type ModelCatalog, type PermissionPolicy, type Profile, type Project, type ReasoningLevelOption, type ReasoningProtocol, type Schedule, type SkillDescriptor, type TreeItem, type VisionInputState, type WebAccount } from "./api";
import { ChatMarkdown } from "./ChatMarkdown";
import { CpuAiIcon } from "./CpuAiIcon";
import { MobileChatTranscript } from "./MobileChatTranscript";
import { MobileProjectFilePreview, type MobileProjectFile } from "./MobileProjectFilePreview";
import { SavePreviewFileButton } from "./preview/SavePreviewFileButton";
import { ConversationAttachments, locateAttachmentMessage } from "./ConversationAttachments";
import { ConfirmDialog, DeleteConversationDialog } from "./DeleteDialog";
import { localeLabels, useI18n } from "./i18n";
import { localizeNetworkError } from "./network-error";
import { ModalShell } from "./Modal";
import { ScheduleDialog } from "./ScheduleDialog";
import { useConversationChat } from "./useConversationChat";
import { version as APP_VERSION } from "../package.json";
import transformerIcon from "../src-tauri/icons/icon.png";
import { PRODUCT_NAME, THEME_STORAGE_KEY, viteEnvName } from "./product";
import { useMobileGestures } from "./useMobileGestures";
import { MobileProjectManager } from "./MobileProjectManager";
import { WebBillingSettings } from "./WebBillingSettings";
import { VoiceRecordButton, type VoiceRecordControl } from "./VoiceRecordButton";
import { useVoiceInput } from "./useVoiceInput";
import { useRealtimeVoiceInput } from "./useRealtimeVoiceInput";
import { RealtimeVoiceButton } from "./RealtimeVoiceButton";
import { withRealtimeSpeechPreview } from "./realtime-speech-preview";
import { readWorkspaceSnapshot, useWorkspaceSync } from "./useWorkspaceSync";
import { resourceKind } from "./preview/resource-types";
import { checkForAndroidUpdate, downloadAndInstallAndroidUpdate, getInstalledAndroidAppInfo, isAndroidApp, listenForAndroidUpdateProgress, type AndroidUpdateInfo } from "./mobile-updater";
import "./MobileApp.css";

type Screen = "chats" | "chat" | "files" | "settings";
type SettingsSection = "models" | "tools" | "account" | "myBilling";
type ModelChoice = { profileId: string; modelId: string };
type MobilePreferences = { agent: string; skill: string; mcpRefs: string[]; webSearch: boolean };
const MOBILE_THEME_KEY = `${THEME_STORAGE_KEY}:mobile-app`;
type MobileTheme = "light" | "dark" | "system";
const EMPTY_PREFERENCES: MobilePreferences = { agent: "", skill: "", mcpRefs: [], webSearch: false };
const preferencesKey = (id: string) => `hydroagent.mobile.preferences.v1:${id}`;
const visibleProjectTreeItems = (items: TreeItem[]) => items.filter((item) => item.name !== ".hydroagent");

function providerLabel(profile: Profile) {
  if (profile.provider === "anthropic") return "Anthropic";
  if (profile.provider === "google_genai") return "Google Gemini";
  return "OpenAI compatible";
}

function formatTime(value: string, locale: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit" }).format(date);
}

const ACTIVE_RUN_STATUSES = new Set(["queued", "resolving", "running", "waiting_approval", "resuming"]);
const MOBILE_TOAST_DURATION_MS = 3000;

export function MobileApp() {
  const { locale, preference, setPreference, t } = useI18n();
  const [theme, setTheme] = useState<MobileTheme>(() => {
    try { const saved = localStorage.getItem(MOBILE_THEME_KEY); return saved === "dark" || saved === "system" ? saved : "light"; }
    catch { return "light"; }
  });
  const [systemDark, setSystemDark] = useState(() => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false);
  const resolvedTheme = theme === "system" ? (systemDark ? "dark" : "light") : theme;
  useEffect(() => {
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!media) return;
    const update = () => setSystemDark(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, []);
  useEffect(() => { try { localStorage.setItem(MOBILE_THEME_KEY, theme); } catch { /* Device storage unavailable. */ } }, [theme]);
  const [account, setAccount] = useState<WebAccount | null>(null);
  const [screen, setScreen] = useState<Screen>("chats");
  const [settingsSection, setSettingsSection] = useState<SettingsSection>("account");
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [login, setLogin] = useState("");
  const [registrationEmail, setRegistrationEmail] = useState("");
  const [registrationName, setRegistrationName] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [password, setPassword] = useState("");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [registrationSubmitted, setRegistrationSubmitted] = useState(false);
  const [appVersion, setAppVersion] = useState(APP_VERSION);
  const [androidUpdatesEnabled, setAndroidUpdatesEnabled] = useState(false);
  const [androidUpdate, setAndroidUpdate] = useState<AndroidUpdateInfo | null>(null);
  const [updateMessage, setUpdateMessage] = useState("");
  const [updateError, setUpdateError] = useState("");
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [installingUpdate, setInstallingUpdate] = useState(false);
  const [updateProgress, setUpdateProgress] = useState<number | null>(null);
  const [mfaChallenge, setMfaChallenge] = useState("");
  const [mfaCode, setMfaCode] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [projectManagerOpen, setProjectManagerOpen] = useState(false);
  const chat = useConversationChat(account?.id ?? null, projectId);
  const { detail, conversations, running, error, setError, setConversations, refreshConversationList } = chat;
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [catalogs, setCatalogs] = useState<Record<string, ModelCatalog>>({});
  // Account default is independent of a selected conversation's model.
  const [choice, setChoice] = useState<ModelChoice | null>(null);
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const [changingConversationModel, setChangingConversationModel] = useState(false);
  const [modelChangeError, setModelChangeError] = useState("");
  const [permission, setPermission] = useState<PermissionPolicy | null>(null);
  const [conversationPermission, setConversationPermission] = useState<PermissionPolicy | null>(null);
  // Web full access still forbids host commands. Match the server's preset
  // classification using file permissions rather than execute.
  const permissionPreset = permission ? (permission.filesystem_read === "allow" && permission.filesystem_write === "allow" ? "full_access" : "controlled") : null;
  const conversationPermissionPreset = conversationPermission ? (conversationPermission.filesystem_read === "allow" && conversationPermission.filesystem_write === "allow" ? "full_access" : "controlled") : null;
  const conversationPermissionLabel = `${t("mobile.chatSessionAccess")}: ${conversationPermissionPreset ? t(conversationPermissionPreset === "controlled" ? "mobile.controlledAccess" : "mobile.fullAccess") : t("mobile.customAccess")}`;
  const [agents, setAgents] = useState<AgentDescriptor[]>([]);
  const [skills, setSkills] = useState<SkillDescriptor[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerDescriptor[]>([]);
  const [preferences, setPreferences] = useState<MobilePreferences>(EMPTY_PREFERENCES);
  const [path, setPath] = useState("");
  const [treeItems, setTreeItems] = useState<Array<{ name: string; path: string; kind: "directory" | "file" }>>([]);
  const [filePreview, setFilePreview] = useState<MobileProjectFile | null>(null);
  const [filePreviewHtmlSource, setFilePreviewHtmlSource] = useState(false);
  const [resourceDeleteTarget, setResourceDeleteTarget] = useState<TreeItem | null>(null);
  const [resourceDeleteBusy, setResourceDeleteBusy] = useState(false);
  const fileRequestVersion = useRef(0);
  const [draft, setDraft] = useState("");
  const [reasoningLevelOverrides, setReasoningLevelOverrides] = useState<Record<string, string>>({});
  const [attachments, setAttachments] = useState<MessageAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const attachmentInputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [permissionMenuOpen, setPermissionMenuOpen] = useState(false);
  const [refreshingConversations, setRefreshingConversations] = useState(false);
  const [conversationMenuOpen, setConversationMenuOpen] = useState(false);
  const [renameDialogOpen, setRenameDialogOpen] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [renameBusy, setRenameBusy] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Conversation | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [scheduleDialogOpen, setScheduleDialogOpen] = useState(false);
  const [scheduleLoading, setScheduleLoading] = useState(false);
  const [conversationSchedule, setConversationSchedule] = useState<Schedule | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!isAndroidApp()) return;
    let active = true;
    let removeProgressListener: (() => void) | null = null;
    void getInstalledAndroidAppInfo().then((info) => {
      if (!active) return;
      setAppVersion(info.version);
      setAndroidUpdatesEnabled(info.updatesEnabled);
    }).catch(() => {});
    void listenForAndroidUpdateProgress((progress) => {
      if (active && progress.total > 0) setUpdateProgress(Math.min(100, Math.floor((progress.downloaded / progress.total) * 100)));
    }).then((listener) => {
      if (listener && active) removeProgressListener = () => { void listener.remove(); };
      else if (listener) void listener.remove();
    }).catch(() => {});
    return () => {
      active = false;
      removeProgressListener?.();
    };
  }, []);
  async function checkAndroidUpdate() {
    if (!androidUpdatesEnabled) {
      setUpdateMessage(t("mobile.updateDebugBuild"));
      return;
    }
    setCheckingUpdate(true);
    setUpdateError("");
    setUpdateMessage("");
    try {
      const result = await checkForAndroidUpdate();
      setAppVersion(result.version);
      if (result.available) {
        setAndroidUpdate(result);
        setUpdateMessage(t("mobile.updateAvailable", { version: result.latestVersion }));
      } else {
        setAndroidUpdate(null);
        setUpdateMessage(t("mobile.appUpToDate"));
      }
    } catch (reason) {
      setUpdateError(reason instanceof Error ? reason.message : t("mobile.updateCheckFailed"));
    } finally {
      setCheckingUpdate(false);
    }
  }
  async function downloadAndroidUpdate() {
    if (!androidUpdate) return;
    setInstallingUpdate(true);
    setUpdateError("");
    setUpdateProgress(0);
    try {
      await downloadAndInstallAndroidUpdate(androidUpdate);
      setUpdateMessage(t("mobile.updateInstallerOpened"));
    } catch (reason) {
      setUpdateError(reason instanceof Error ? reason.message : t("mobile.updateInstallFailed"));
    } finally {
      setInstallingUpdate(false);
    }
  }
  useEffect(() => {
    if (!notice) return;
    const timeout = window.setTimeout(() => setNotice(""), MOBILE_TOAST_DURATION_MS);
    return () => window.clearTimeout(timeout);
  }, [notice]);
  useEffect(() => {
    if (!error || screen === "chat") return;
    const timeout = window.setTimeout(() => setError(""), MOBILE_TOAST_DURATION_MS);
    return () => window.clearTimeout(timeout);
  }, [error, screen, setError]);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const followTranscriptRef = useRef(true);
  const composingRef = useRef(false);
  const locatedConversationRef = useRef<string | null>(null);
  const [attachmentsConversationId, setAttachmentsConversationId] = useState<string | null>(null);
  const appRef = useRef<HTMLElement>(null);
  const projectIdRef = useRef(projectId);
  projectIdRef.current = projectId;
  const workspaceVersion = useRef(0);
  const uploadVersion = useRef(0);

  useEffect(() => {
    workspaceVersion.current++;
    return () => { workspaceVersion.current++; fileRequestVersion.current++; };
  }, [account?.id]);

  useEffect(() => {
    uploadVersion.current++;
    setUploading(false);
    composingRef.current = false;
  }, [account?.id, detail?.conversation.id]);

  function navigateBack(): boolean {
    // Shared modal focus handling dismisses the topmost dialog, including nested previews.
    if (document.querySelector('[aria-modal="true"]')) {
      if (deleteBusy || renameBusy) return true;
      const dialogs = document.querySelectorAll<HTMLElement>('[aria-modal="true"]');
      dialogs[dialogs.length - 1]?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      return true;
    }
    if (conversationMenuOpen) { setConversationMenuOpen(false); return true; }
    if (gestures.swipe.id) { gestures.closeSwipe(); return true; }
    if (screen === "files" && filePreview) { setFilePreview(null); return true; }
    if (screen === "files" && path) { void openDirectory(path.split("/").slice(0, -1).join("/")); return true; }
    if (screen !== "chats") { if (screen === "chat") chat.leaveConversation(); setScreen("chats"); return true; }
    return false;
  }
  const gestures = useMobileGestures(appRef, {
    enabled: !!account && !loading,
    canBack: () => screen !== "chats" || !!document.querySelector('[aria-modal="true"]') || conversationMenuOpen || !!gestures.swipe.id,
    onBack: navigateBack,
    canRefresh: (list) => !!projectId && !document.querySelector('[aria-modal="true"]') && (list === "chats" ? screen === "chats" && !refreshingConversations && !chat.loading && !busy : screen === "files" && !filePreview && !busy),
    onRefresh: (list) => list === "chats" ? refreshChats() : openDirectory(path),
  });
  useEffect(() => { gestures.closeSwipe(); }, [screen, projectId]);

  const activeProject = projects.find((item) => item.id === projectId) ?? null;
  function selectProject(id: string) {
    if (id === projectIdRef.current) return;
    workspaceVersion.current++;
    chat.leaveConversation();
    setConversations([]);
    setDraft(""); setAttachments([]); setFilePreview(null); setTreeItems([]); setPath(""); setBusy(false);
    fileRequestVersion.current++;
    projectIdRef.current = id;
    setProjectId(id);
  }
  async function refreshProjects(preferredId?: string) {
    const next = await api.projects("active");
    setProjects(next);
    const current = preferredId || projectIdRef.current;
    selectProject(next.some((project) => project.id === current) ? current : next[0]?.id || "");
    setScreen("chats");
  }
  useWorkspaceSync(account && !loading ? account.id : null, `${projectId}:${detail?.conversation.id || ""}:${chat.loading}`, async (current) => {
    const snapshot = await readWorkspaceSnapshot("active", "active", projectId ? [projectId] : [], projectId, detail?.conversation.id);
    if (!current()) return;
    setProjects(snapshot.projects);
    if (projectId && (!snapshot.project || snapshot.project.archived || snapshot.project.removed)) {
      selectProject(snapshot.projects[0]?.id || "");
      setScreen("chats"); setNotice(t("chat.syncedProjectUnavailable"));
      return;
    }
    if (projectId) setConversations(snapshot.lists[projectId] || []);
    if (detail && !chat.loading) {
      if (!snapshot.conversation || snapshot.conversation.lifecycle_state !== "active") {
        chat.leaveConversation(); setScreen("chats");
        setConversationMenuOpen(false); setRenameDialogOpen(false); setScheduleDialogOpen(false);
        setAttachmentsConversationId(null); setNotice(t("chat.syncedConversationUnavailable"));
      } else {
        const updated = snapshot.conversation;
        chat.updateDetail(updated.id, (existing) => ({ ...existing, conversation: { ...existing.conversation, title: updated.title, lifecycle_state: updated.lifecycle_state } }));
      }
    }
  });
  const activeProfileId = detail?.conversation.model_profile_id || choice?.profileId || "";
  const activeProfile = profiles.find((item) => item.id === activeProfileId) ?? null;
  const activeModelId = detail?.conversation.model_id || (choice?.profileId === activeProfileId ? choice.modelId : "") || activeProfile?.model || "";
  const activeCapability = catalogs[activeProfileId]?.capabilities.find((item) => item.model_id === activeModelId);
  const reasoningProtocol: ReasoningProtocol | null = activeProfile?.request_protocol === "responses" || activeProfile?.request_protocol === "chat_completions"
    ? activeProfile.request_protocol
    : null;
  const configuredReasoningLevels: ReasoningLevelOption[] = reasoningProtocol
    ? activeProfile?.model_parameter_config?.reasoning_levels_by_protocol?.[reasoningProtocol] || []
    : activeProfile?.model_parameter_config?.reasoning_levels || [];
  const protocolExclusions = activeCapability?.reasoning_level_exclusions_by_protocol || {};
  const excludedReasoningLevels = reasoningProtocol
    ? protocolExclusions[reasoningProtocol] || (Object.keys(protocolExclusions).length ? [] : activeCapability?.reasoning_level_exclusions || [])
    : activeCapability?.reasoning_level_exclusions || [];
  const reasoningLevels = configuredReasoningLevels.filter((level) => !excludedReasoningLevels.includes(level.id));
  const configuredModelReasoningLevel = reasoningProtocol
    ? activeCapability?.reasoning_levels_by_protocol?.[reasoningProtocol]
      ?? (Object.keys(activeCapability?.reasoning_levels_by_protocol || {}).length ? null : activeCapability?.reasoning_level)
    : activeCapability?.reasoning_level;
  const modelDefaultReasoningLevel = reasoningLevels.find((level) => level.id === configuredModelReasoningLevel);
  const activeConversationId = detail?.conversation.id;
  const reasoningLevelOverride = (activeConversationId ? reasoningLevelOverrides[activeConversationId] : undefined)
    ?? modelDefaultReasoningLevel?.id
    ?? "";
  const modelChoices = useMemo(() => profiles.flatMap((profile) => {
    const ids = [...new Set([profile.model, ...(catalogs[profile.id]?.models ?? [])].filter(Boolean))];
    return ids.map((modelId) => ({ profileId: profile.id, modelId }));
  }), [catalogs, profiles]);

  const showError = (reason: unknown) => setError(reason instanceof ApiError && reason.status === 401
    ? t("mobile.authenticationRequired")
    : reason instanceof Error ? reason.message : t("mobile.requestFailed"));

  async function refreshChats() {
    if (!projectId || refreshingConversations) return;
    setRefreshingConversations(true); setError("");
    try { await refreshConversationList(projectId); }
    catch (reason) { showError(reason); }
    finally { setRefreshingConversations(false); }
  }

  async function selectConversation(conversation: Conversation) {
    try {
      const next = await chat.selectConversation(conversation);
      if (!next) return;
      followTranscriptRef.current = true;
      locatedConversationRef.current = null;
      setProjectId(next.conversation.project_id);
      setDraft("");
      setAttachments([]);
      setScreen("chat");
    } catch (reason) { showError(reason); }
  }

  const reloadWorkspace = useCallback(async () => {
    const [nextProjects, nextProfiles, defaultModel] = await Promise.all([
      api.projects("active"), api.profiles(), api.webAuth.defaultModel().catch(() => ({ default_model: null })),
    ]);
    setProjects(nextProjects);
    const currentProjectId = projectIdRef.current;
    const nextProjectId = nextProjects.some((item) => item.id === currentProjectId) ? currentProjectId : nextProjects[0]?.id || "";
    setProjectId(nextProjectId);
    const nextChoice = defaultModel.default_model
      ? { profileId: defaultModel.default_model.model_profile_id, modelId: defaultModel.default_model.model_id }
      : null;
    setProfiles(nextProfiles);
    setChoice(nextChoice);
    const results = await Promise.allSettled(nextProfiles.map(async (profile) => [profile.id, await api.profileModels(profile.id)] as const));
    setCatalogs(Object.fromEntries(results.flatMap((result) => result.status === "fulfilled" ? [result.value] : [])));
    if (nextProjectId) await refreshConversationList(nextProjectId);
  }, [refreshConversationList]);

  useEffect(() => {
    let active = true;
    void api.webAuth.me().then(async ({ account: current }) => {
      if (!active) return;
      setAccount(current);
      await reloadWorkspace();
    }).catch(() => {
      if (active) setAccount(null);
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [reloadWorkspace]);

  useEffect(() => {
    if (!account || !projectId) return;
    let active = true;
    void refreshConversationList(projectId).catch((reason) => { if (active) showError(reason); });
    return () => { active = false; };
  }, [account, projectId, refreshConversationList]);

  useEffect(() => {
    if (!account || !projectId) { setPermission(null); return; }
    let active = true;
    setPermission(null);
    void api.projectPermissionPolicy(projectId).then((value) => {
      if (!active) return;
      setPermission(value);
    }).catch(() => { if (active) setPermission(null); });
    return () => { active = false; };
  }, [account, projectId]);

  useEffect(() => {
    const conversationId = detail?.conversation.id;
    if (!account || !conversationId) { setConversationPermission(null); return; }
    let active = true;
    setConversationPermission(null);
    void api.conversationPermissionPolicy(conversationId).then((value) => {
      if (active) setConversationPermission(value);
    }).catch(() => { if (active) setConversationPermission(null); });
    return () => { active = false; };
  }, [account, detail?.conversation.id]);

  useEffect(() => {
    let active = true;
    setAgents([]); setSkills([]); setMcpServers([]);
    if (!account || !projectId) { setPreferences(EMPTY_PREFERENCES); return; }
    try {
      const saved = localStorage.getItem(preferencesKey(projectId));
      setPreferences(saved ? { ...EMPTY_PREFERENCES, ...JSON.parse(saved) } : EMPTY_PREFERENCES);
    } catch { setPreferences(EMPTY_PREFERENCES); }
    void Promise.all([
      api.availableAgents(projectId).catch(() => ({ effective_agents: [] } as { effective_agents: AgentDescriptor[] })),
      api.availableSkills(projectId).catch(() => ({ effective_skills: [] } as { effective_skills: SkillDescriptor[] })),
      api.availableMcpServers(projectId).catch(() => ({ servers: [] } as { servers: McpServerDescriptor[] })),
    ]).then(([agentCatalog, skillCatalog, mcpCatalog]) => {
      if (!active) return;
      setAgents(agentCatalog.effective_agents.filter((item) => item.status === "ready"));
      setSkills(skillCatalog.effective_skills.filter((item) => item.status === "ready"));
      setMcpServers(mcpCatalog.servers.filter((item) => item.status === "ready" && item.enabled && item.trusted));
    });
    return () => { active = false; };
  }, [account, projectId]);

  function updatePreferences(update: Partial<MobilePreferences>) {
    setPreferences((current) => {
      const next = { ...current, ...update };
      if (projectId) localStorage.setItem(preferencesKey(projectId), JSON.stringify(next));
      return next;
    });
  }

  useEffect(() => {
    const transcript = transcriptRef.current;
    if (transcript && followTranscriptRef.current && locatedConversationRef.current !== detail?.conversation.id) transcript.scrollTop = transcript.scrollHeight;
  }, [detail?.messages, screen]);

  async function submitLogin(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    let authenticated = false;
    try {
      const result = await api.webAuth.login(login, password);
      authenticated = true;
      if ("mfa_required" in result) { setMfaChallenge(result.challenge_token); return; }
      setAccount(result.account);
      await reloadWorkspace();
    } catch (reason) {
      if (!authenticated && reason instanceof ApiError && reason.status === 401) setError(t("mobile.invalidCredentials"));
      else showError(reason);
    }
    finally { setBusy(false); }
  }

  async function submitRegistration(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(""); setRegistrationSubmitted(false);
    if (password !== passwordConfirm) {
      setError(t("mobile.passwordsDoNotMatch")); setBusy(false); return;
    }
    try {
      const result = await api.webAuth.register({
        login: login.trim(), email: registrationEmail.trim(), display_name: registrationName.trim(),
        password, password_confirm: passwordConfirm, invite_code: inviteCode.trim(),
      });
      if (result.code === "username_exists") {
        setError(t("mobile.usernameExists"));
        return;
      }
      setRegistrationSubmitted(true);
      setInviteCode(""); setPassword(""); setPasswordConfirm("");
      setAuthMode("login");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 422) setError(t("mobile.invalidInvitationOrRegistration"));
      else showError(reason);
    } finally { setBusy(false); }
  }

  async function submitMfa(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    let authenticated = false;
    try {
      const result = await api.webAuth.loginMfa(mfaChallenge, mfaCode);
      authenticated = true;
      setAccount(result.account);
      setMfaChallenge("");
      await reloadWorkspace();
    } catch (reason) {
      if (!authenticated && reason instanceof ApiError && reason.status === 401) setError(t("mobile.invalidVerificationCode"));
      else showError(reason);
    }
    finally { setBusy(false); }
  }

  async function startConversation() {
    if (!projectId) return;
    const version = workspaceVersion.current;
    const targetProjectId = projectId;
    const current = () => version === workspaceVersion.current && targetProjectId === projectIdRef.current;
    setBusy(true); setError("");
    try {
      // Match Web: resolve the current account default and grants on the server.
      const conversation = await api.createConversation(targetProjectId, { title: t("workspace.defaultChatTitle") });
      if (!current()) return;
      await refreshConversationList(targetProjectId);
      if (!current()) return;
      await selectConversation(conversation);
    } catch (reason) { if (current()) showError(reason); }
    finally { if (current()) setBusy(false); }
  }

  async function chooseModel(next: ModelChoice) {
    if (detail && (running || changingConversationModel)) return;
    const conversationId = detail?.conversation.id;
    if (conversationId) {
      setChangingConversationModel(true);
      setModelChangeError("");
    }
    try {
      if (conversationId) {
        const updated = await api.setConversationModel(conversationId, { model_profile_id: next.profileId, model_id: next.modelId });
        chat.updateDetail(updated.id, (current) => ({ ...current, conversation: { ...current.conversation, ...updated } }));
        setModelPickerOpen(false);
      } else if (account) {
        const saved = await api.webAuth.saveDefaultModel({ model_profile_id: next.profileId, model_id: next.modelId });
        setChoice({ profileId: saved.default_model.model_profile_id, modelId: saved.default_model.model_id });
      }
      setNotice(t("mobile.modelSaved"));
    } catch (reason) {
      if (conversationId) setModelChangeError(reason instanceof Error ? reason.message : t("mobile.requestFailed"));
      else showError(reason);
    } finally {
      if (conversationId) setChangingConversationModel(false);
    }
  }

  function beginRenameConversation() {
    if (!detail) return;
    setConversationMenuOpen(false);
    setRenameValue(detail.conversation.title);
    setRenameDialogOpen(true);
  }

  async function renameConversation(event: FormEvent) {
    event.preventDefault();
    const title = renameValue.trim();
    if (!detail || !title || renameBusy) return;
    setRenameBusy(true);
    setError("");
    try {
      const updated = await api.renameConversation(detail.conversation.id, title);
      chat.updateDetail(updated.id, (current) => ({ ...current, conversation: { ...current.conversation, ...updated } }));
      setConversations((current) => current.map((item) => item.id === updated.id ? { ...item, ...updated } : item));
      setRenameDialogOpen(false);
      setNotice(t("mobile.conversationRenamed"));
    } catch (reason) { showError(reason); }
    finally { setRenameBusy(false); }
  }

  async function openConversationSchedule() {
    if (!detail || scheduleLoading) return;
    setConversationMenuOpen(false);
    setScheduleLoading(true);
    setError("");
    try {
      const schedules = await api.schedules();
      setConversationSchedule(schedules.find((item) => item.conversation_id === detail.conversation.id) ?? null);
      setScheduleDialogOpen(true);
    } catch (reason) { showError(reason); }
    finally { setScheduleLoading(false); }
  }

  async function deleteCurrentConversation() {
    if (!deleteTarget || deleteBusy) return;
    const target = deleteTarget;
    setDeleteBusy(true);
    setError("");
    try {
      await api.deleteConversation(target.id);
      setConversations((current) => current.filter((item) => item.id !== target.id));
      if (chat.isSelectedConversation(target.id)) chat.leaveConversation();
      setDeleteTarget(null);
      gestures.closeSwipe();
      setScreen("chats");
      setNotice(t("mobile.conversationDeleted"));
    } catch (reason) { showError(reason); }
    finally { setDeleteBusy(false); }
  }

  async function saveVisionState(next: VisionInputState) {
    if (!activeProfile || !activeModelId) return;
    setBusy(true); setError("");
    try {
      await api.saveModelCapability(activeProfile.id, { model_id: activeModelId, context_window: activeCapability?.context_window ?? null, vision_state: next });
      setCatalogs((current) => ({ ...current, [activeProfile.id]: { ...current[activeProfile.id], capabilities: [...(current[activeProfile.id]?.capabilities ?? []).filter((item) => item.model_id !== activeModelId), { model_id: activeModelId, context_window: activeCapability?.context_window ?? null, vision_input: next === "supported", source: "manual", vision_state: next }] } }));
      setNotice(t("mobile.visionSaved"));
    } catch (reason) { showError(reason); }
    finally { setBusy(false); }
  }

  const voice = useVoiceInput(screen === "chat" ? detail?.conversation.id : null, (text) => {
    setDraft((current) => current ? `${current.trimEnd()} ${text}` : text);
  }, setError);
  const realtimeVoice = useRealtimeVoiceInput(screen === "chat" ? detail?.conversation.id : null, (text) => {
    setDraft((current) => current ? `${current}${/\s$/.test(current) ? "" : " "}${text}` : text);
  }, setError, true);
  const mobileComposerTextareaRef = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const textarea = mobileComposerTextareaRef.current;
    if (!textarea) return;
    textarea.style.height = "0px";
    textarea.style.height = `${Math.min(Math.max(textarea.scrollHeight, 44), 128)}px`;
    if (realtimeVoice.interim) textarea.scrollTop = textarea.scrollHeight;
  }, [draft, realtimeVoice.interim, screen]);
  const voiceRecordControlRef = useRef<VoiceRecordControl | null>(null);
  const voiceHoldRef = useRef<{ pointerId: number; x: number; y: number; active: boolean; realtime: boolean; timer?: ReturnType<typeof setTimeout> } | null>(null);

  function finishVoiceHold(cancel = false) {
    const hold = voiceHoldRef.current;
    if (!hold) return;
    clearTimeout(hold.timer);
    voiceHoldRef.current = null;
    if (!hold.active) return;
    if (hold.realtime) {
      void realtimeVoice.stop(cancel).finally(() => {
        if (!cancel) requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>(".mobile-composer textarea")?.focus());
      });
    } else {
      void voiceRecordControlRef.current?.stop(cancel);
    }
  }

  function beginVoiceHold(event: PointerEvent<HTMLDivElement>) {
    if (voice.voiceMode || voice.busy || realtimeVoice.phase !== "idle" || running || uploading || !detail || voiceHoldRef.current || event.button !== 0 || event.isPrimary === false || !(event.target instanceof HTMLTextAreaElement)) return;
    const area = event.currentTarget;
    const input = event.target;
    const hold = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, active: false, realtime: false, timer: undefined as ReturnType<typeof setTimeout> | undefined };
    voiceHoldRef.current = hold;
    hold.timer = setTimeout(() => {
      if (voiceHoldRef.current !== hold) return;
      hold.active = true;
      area.setPointerCapture?.(hold.pointerId);
      input.blur();
      hold.realtime = realtimeVoice.available;
      if (hold.realtime) {
        void realtimeVoice.start();
      } else {
        voice.setVoiceMode(true);
        void voiceRecordControlRef.current?.start();
      }
    }, 350);
  }

  useEffect(() => () => finishVoiceHold(true), [screen, detail?.conversation.id]);
  useEffect(() => {
    if (realtimeVoice.phase === "idle") return;
    const stop = () => { void realtimeVoice.stop(false); };
    const stopWhenHidden = () => { if (document.hidden) stop(); };
    window.addEventListener("blur", stop);
    document.addEventListener("visibilitychange", stopWhenHidden);
    return () => {
      window.removeEventListener("blur", stop);
      document.removeEventListener("visibilitychange", stopWhenHidden);
    };
  }, [realtimeVoice.phase, realtimeVoice.stop]);

  async function sendMessage(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if ((!content && !attachments.length) || !detail || running || uploading || voice.busy || realtimeVoice.phase !== "idle") return;
    const refs = [...preferences.mcpRefs, ...(preferences.webSearch ? ["builtin:web-access"] : []), ...(preferences.agent ? [`agent:${preferences.agent}`] : [])];
    const skill = skills.find((item) => `${item.scope}/${item.name}` === preferences.skill);
    const prompt = `${skill ? `/skill ${preferences.skill}\n` : ""}${content}`;
    const conversationId = detail.conversation.id;
    followTranscriptRef.current = true;
    locatedConversationRef.current = null;
    setDraft(""); setError("");
    try {
      const sent = reasoningLevels.length
        ? await chat.send(prompt, refs, attachments, preferences.agent ? "direct" : undefined, undefined, reasoningLevelOverride || undefined, !reasoningLevelOverride)
        : await chat.send(prompt, refs, attachments, preferences.agent ? "direct" : undefined);
      if (sent) setAttachments((current) => current.filter((item) => !attachments.some((sentItem) => sentItem.id === item.id)));
    } catch (reason) {
      if (chat.isSelectedConversation(conversationId)) {
        setDraft((current) => current || content);
        showError(reason);
      }
    }
  }

  async function addAttachments(files: FileList | null) {
    if (!files || !detail || uploading) return;
    const conversationId = detail.conversation.id;
    const version = ++uploadVersion.current;
    const selectedFiles = Array.from(files);
    setUploading(true); setError("");
    try {
      const results = await Promise.allSettled(selectedFiles.map((file) => (file.type.startsWith("image/") || /\.(?:png|jpe?g|webp|heic|heif)$/i.test(file.name))
        ? api.uploadImageAttachment(detail.conversation.id, file)
        : api.uploadFileAttachment(detail.conversation.id, file)));
      if (version !== uploadVersion.current || !chat.isSelectedConversation(conversationId)) return;
      const uploaded = results.flatMap((result) => result.status === "fulfilled" ? [result.value] : []);
      setAttachments((current) => [...current, ...uploaded]);
      const failures = results.flatMap((result, index) => result.status === "rejected" ? [`${selectedFiles[index].name}: ${result.reason instanceof Error ? result.reason.message : t("mobile.requestFailed")}`] : []);
      if (failures.length) setError(t("mobile.uploadFailed", { files: failures.join("; ") }));
    } catch (reason) { if (version === uploadVersion.current && chat.isSelectedConversation(conversationId)) showError(reason); }
    finally {
      if (version === uploadVersion.current) {
        setUploading(false);
        if (attachmentInputRef.current) attachmentInputRef.current.value = "";
      }
    }
  }

  async function cancelRun() {
    try { await chat.cancel(); }
    catch (reason) { showError(reason); }
  }

  async function openFiles() {
    if (!projectId) return;
    const version = ++fileRequestVersion.current;
    const targetProjectId = projectId;
    setFilePreview(null); setScreen("files"); setBusy(true); setError("");
    try { const result = await api.tree(targetProjectId, ""); if (version === fileRequestVersion.current && projectIdRef.current === targetProjectId) { setPath(""); setTreeItems(visibleProjectTreeItems(result.items)); } }
    catch (reason) { if (version === fileRequestVersion.current) showError(reason); }
    finally { if (version === fileRequestVersion.current) setBusy(false); }
  }

  async function openDirectory(nextPath: string) {
    const version = ++fileRequestVersion.current;
    const targetProjectId = projectId;
    setBusy(true); setFilePreview(null); setError("");
    try { const result = await api.tree(targetProjectId, nextPath); if (version === fileRequestVersion.current && projectIdRef.current === targetProjectId) { setPath(nextPath); setTreeItems(visibleProjectTreeItems(result.items)); } }
    catch (reason) { if (version === fileRequestVersion.current) showError(reason); }
    finally { if (version === fileRequestVersion.current) setBusy(false); }
  }

  async function deleteProjectResource() {
    if (!resourceDeleteTarget || resourceDeleteBusy) return;
    const target = resourceDeleteTarget;
    const targetProjectId = projectId;
    setResourceDeleteBusy(true);
    try {
      await api.deleteResource(targetProjectId, target.path);
      if (projectIdRef.current !== targetProjectId) return;
      setResourceDeleteTarget(null);
      gestures.closeSwipe();
      setNotice(t("mobile.projectResourceDeleted"));
      await openDirectory(path);
    } catch (reason) { showError(reason); }
    finally { setResourceDeleteBusy(false); }
  }

  function openFile(item: { name: string; path: string }) {
    fileRequestVersion.current++;
    setBusy(false); setError("");
    setFilePreviewHtmlSource(false);
    setFilePreview({ projectId, path: item.path, name: item.name });
  }

  function openExportFile(targetProjectId: string, path: string, name: string) {
    if (!targetProjectId) return;
    const version = ++fileRequestVersion.current;
    const directoryPath = path.split("/").slice(0, -1).join("/");
    setBusy(true);
    setError("");
    setScreen("files");
    setPath(directoryPath);
    setFilePreviewHtmlSource(false);
    setFilePreview({ projectId: targetProjectId, path, name });
    void api.tree(targetProjectId, directoryPath)
      .then((result) => {
        if (version === fileRequestVersion.current && projectIdRef.current === targetProjectId) {
          setTreeItems(visibleProjectTreeItems(result.items));
        }
      })
      .catch((reason) => {
        if (version === fileRequestVersion.current) showError(reason);
      })
      .finally(() => {
        if (version === fileRequestVersion.current) setBusy(false);
      });
  }

  async function saveToolPreset(next: "controlled" | "full_access") {
    const targetConversationId = detail?.conversation.id;
    if (!targetConversationId) return;
    setBusy(true); setError("");
    try {
      const saved = await api.saveConversationPermissionPreset(targetConversationId, next);
      if (!chat.isSelectedConversation(targetConversationId)) return;
      setConversationPermission(saved); setNotice(t("mobile.permissionsSaved"));
      setPermissionMenuOpen(false);
    }
    catch (reason) { showError(reason); }
    finally { setBusy(false); }
  }

  async function saveProjectToolPreset(next: "controlled" | "full_access") {
    const targetProjectId = projectId;
    setBusy(true); setError("");
    try {
      const saved = await api.saveProjectPermissionPreset(targetProjectId, next);
      if (projectIdRef.current !== targetProjectId) return;
      setPermission(saved); setNotice(t("mobile.permissionsSaved"));
    } catch (reason) { showError(reason); }
    finally { setBusy(false); }
  }

  async function logout() {
    setBusy(true);
    try {
      await api.webAuth.logout();
      workspaceVersion.current++; fileRequestVersion.current++; uploadVersion.current++;
      projectIdRef.current = "";
      setProjectId(""); setAccount(null); chat.reset();
      setProjects([]); setProfiles([]); setCatalogs({}); setChoice(null);
      setPermission(null); setConversationPermission(null); setAgents([]); setSkills([]); setMcpServers([]); setPreferences(EMPTY_PREFERENCES);
      setDraft(""); setAttachments([]); setUploading(false); setPath(""); setTreeItems([]); setFilePreview(null);
      setProjectManagerOpen(false); setConversationMenuOpen(false); setRenameDialogOpen(false);
      setDeleteTarget(null); setScheduleDialogOpen(false); setConversationSchedule(null); setAttachmentsConversationId(null);
      setMfaChallenge(""); setMfaCode(""); setPassword(""); setNotice(""); setError(""); setScreen("chats");
    }
    catch (reason) { showError(reason); }
    finally { setBusy(false); }
  }

  const apiOrigin = (() => {
    try { return new URL(import.meta.env[viteEnvName("API_URL")] as string || window.location.origin).origin; }
    catch { return window.location.origin; }
  })();

  if (loading) return <main data-theme={resolvedTheme} className="mobile-app mobile-loading" aria-busy="true"><LoaderCircle className="spin" size={22} /><span>{t("mobile.connecting")}</span></main>;
  if (!account) return <main data-theme={resolvedTheme} className="mobile-app mobile-auth">
    <header className="mobile-brand"><span className="mobile-brand-mark">{PRODUCT_NAME.slice(0, 1)}</span><div><strong>{PRODUCT_NAME}</strong><small>{t("mobile.mobileWorkspace")}</small></div></header>
    <section className="mobile-auth-panel">
      <h1>{mfaChallenge ? t("mobile.verifyIdentity") : authMode === "register" ? t("mobile.createAccount") : t("mobile.signIn")}</h1>
      <p>{mfaChallenge ? t("mobile.enterAuthenticatorCode") : t("mobile.useAccount")}</p>
      {registrationSubmitted && <div className="mobile-success" role="status">{t("mobile.registrationSubmitted")}</div>}
      {mfaChallenge ? <form onSubmit={(event) => void submitMfa(event)}>
        <label>{t("mobile.verificationCode")}<input autoComplete="one-time-code" inputMode="numeric" value={mfaCode} onChange={(event) => setMfaCode(event.target.value)} required /></label>
        {error && <div className="mobile-error" role="alert">{error}</div>}
        <button className="mobile-primary" disabled={busy || !mfaCode.trim()}>{busy ? t("mobile.checking") : t("mobile.continue")}</button>
        <button className="mobile-text-button" type="button" onClick={() => { setMfaChallenge(""); setError(""); }}>{t("mobile.backToSignIn")}</button>
      </form> : authMode === "register" ? <form onSubmit={(event) => void submitRegistration(event)}>
        <label>{t("mobile.login")}<input autoComplete="username" value={login} onChange={(event) => setLogin(event.target.value)} required maxLength={64} /></label>
        <label>{t("mobile.email")}<input type="email" autoComplete="email" value={registrationEmail} onChange={(event) => setRegistrationEmail(event.target.value)} required maxLength={254} /></label>
        <label>{t("mobile.displayName")}<input autoComplete="name" value={registrationName} onChange={(event) => setRegistrationName(event.target.value)} required maxLength={120} /></label>
        <label>{t("mobile.invitationCode")}<input autoComplete="off" value={inviteCode} onChange={(event) => setInviteCode(event.target.value)} required maxLength={32} /></label>
        <p className="mobile-auth-invite-hint">{t("mobile.invitationCodeHelp")} <a href="mailto:zhangyuesheng@hydrocoder.com">zhangyuesheng@hydrocoder.com</a></p>
        <label>{t("mobile.password")}<input type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} required minLength={12} maxLength={128} /></label>
        <label>{t("mobile.confirmPassword")}<input type="password" autoComplete="new-password" value={passwordConfirm} onChange={(event) => setPasswordConfirm(event.target.value)} required minLength={12} maxLength={128} /></label>
        {error && <div className="mobile-error" role="alert">{error}</div>}
        <button className="mobile-primary" disabled={busy || !login.trim() || !registrationEmail.trim() || !registrationName.trim() || !inviteCode.trim() || !password || !passwordConfirm}>{busy ? t("mobile.registering") : t("mobile.createAccount")}</button>
        <button className="mobile-text-button" type="button" onClick={() => { setAuthMode("login"); setError(""); setRegistrationSubmitted(false); }}>{t("mobile.backToSignIn")}</button>
      </form> : <form onSubmit={(event) => void submitLogin(event)}>
        <label>{t("mobile.login")}<input autoComplete="username" value={login} onChange={(event) => setLogin(event.target.value)} required /></label>
        <label>{t("mobile.password")}<input type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required /></label>
        {error && <div className="mobile-error" role="alert">{error}</div>}
        <button className="mobile-primary" disabled={busy || !login.trim() || !password}>{busy ? t("mobile.signingIn") : t("mobile.signIn")}</button>
        <button className="mobile-text-button" type="button" onClick={() => { setAuthMode("register"); setError(""); setRegistrationSubmitted(false); setPassword(""); }}>{t("mobile.register")}</button>
      </form>}
    </section>
  </main>;

  return <main ref={appRef} data-theme={resolvedTheme} className="mobile-app" data-screen={screen}>
    {gestures.backDistance > 0 && <div className="mobile-back-feedback" aria-hidden="true" style={{ transform: `translateX(${Math.min(48, gestures.backDistance / 2)}px)` }}><ArrowLeft size={20} /></div>}
    {screen === "chats" && <>
      <header className="mobile-topbar"><img className="mobile-brand-icon" src={transformerIcon} alt="" /><div className="mobile-topbar-title"><strong>{t("mobile.conversations")}</strong><small>{account.display_name || account.login}</small></div></header>
      <div className="mobile-project-select mobile-chat-project-select"><label htmlFor="mobile-project">{t("mobile.project")}</label><div className="mobile-project-picker"><select id="mobile-project" value={projectId} onChange={(event) => selectProject(event.target.value)}><option value="">{t("mobile.chooseProject")}</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.display_name}</option>)}</select><button className="mobile-icon-button" type="button" aria-label={t("mobile.manageProjects")} onClick={() => setProjectManagerOpen(true)}><MoreHorizontal size={21} /></button></div></div>
      <div className="mobile-list-heading"><span>{t("mobile.recentChats")}</span><div className="mobile-list-actions"><button className="mobile-icon-button" type="button" aria-label={t("mobile.refreshConversations")} title={t("mobile.refreshConversations")} onClick={() => void refreshChats()} disabled={refreshingConversations || !projectId}><RefreshCw className={refreshingConversations ? "spin" : ""} size={18} /></button><button className="mobile-icon-button" type="button" aria-label={t("mobile.newChat")} onClick={() => void startConversation()} disabled={!projectId || busy}><Plus size={21} /></button></div></div>
      <section className="mobile-chat-list" data-mobile-refresh="chats" aria-label={t("mobile.conversations")} aria-busy={refreshingConversations}>
        {(gestures.pull.list === "chats" || refreshingConversations) && <div className="mobile-pull-status" role="status"><RefreshCw size={16} className={refreshingConversations ? "spin" : ""} />{t(refreshingConversations ? "mobile.refreshing" : gestures.pull.distance >= 64 ? "mobile.releaseToRefresh" : "mobile.pullToRefresh")}</div>}
        {(busy || chat.loading) && <div className="mobile-inline-status"><LoaderCircle className="spin" size={16} /> {t("mobile.loading")}</div>}
        {!busy && conversations.length === 0 && <div className="mobile-empty"><MessageSquare size={23} /><strong>{t("mobile.noConversations")}</strong><span>{t("mobile.startChatInProject")}</span></div>}
        {conversations.map((item) => <div className="mobile-swipe-row" key={item.id} data-mobile-swipe-id={item.id}>
          <button type="button" className="mobile-swipe-delete" aria-label={t("mobile.deleteNamedConversation", { name: item.title })} tabIndex={gestures.swipe.id === item.id && gestures.swipe.offset === -88 ? 0 : -1} aria-hidden={!(gestures.swipe.id === item.id && gestures.swipe.offset === -88)} onClick={() => setDeleteTarget(item)}><Trash2 size={18} />{t("common.delete")}</button>
          <button type="button" className="mobile-conversation-row" style={{ transform: `translateX(${gestures.swipe.id === item.id ? gestures.swipe.offset : 0}px)` }} onClick={() => { if (gestures.swipe.id) gestures.closeSwipe(); else void selectConversation(item); }}>
          <span className="mobile-conversation-copy"><span className="mobile-conversation-title">{item.title || t("mobile.newConversation")}</span>{item.active_run_status && ACTIVE_RUN_STATUSES.has(item.active_run_status) && <small>{t("mobile.replyInProgress")}</small>}</span><span className="mobile-conversation-time">{formatTime(item.updated_at, locale)}</span><ChevronRight size={16} />
        </button></div>)}
      </section>
    </>}

    {screen === "chat" && <>
      <header className="mobile-topbar mobile-chat-topbar"><button className="mobile-icon-button" type="button" aria-label={t("mobile.backToConversations")} onClick={navigateBack}><ArrowLeft size={21} /></button><div className="mobile-topbar-title"><strong>{detail?.conversation.title || t("mobile.conversation")}</strong><small>{activeProject?.display_name || t("mobile.project")}</small></div><button className="mobile-model-trigger" type="button" aria-label={t("mobile.currentModel", { model: activeModelId || activeProfile?.name || t("mobile.chooseModel") })} title={running ? t("mobile.modelChangeWhileRunning") : t("mobile.changeConversationModel")} disabled={!detail || running || changingConversationModel || !profiles.length} onClick={() => { setModelChangeError(""); setModelPickerOpen(true); }}><span>{activeModelId || activeProfile?.name || t("mobile.chooseModel")}</span><ChevronDown size={15} aria-hidden="true" /></button><div className="mobile-chat-menu-anchor" onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setConversationMenuOpen(false); }} onKeyDown={(event) => { if (event.key === "Escape") setConversationMenuOpen(false); }}>
        <button className="mobile-icon-button" type="button" aria-label={t("mobile.conversationActions")} aria-haspopup="menu" aria-expanded={conversationMenuOpen} onClick={() => setConversationMenuOpen((open) => !open)}><MoreHorizontal size={21} /></button>
        {conversationMenuOpen && <div className="mobile-chat-menu" role="menu" aria-label={t("mobile.conversationActions")}>
          <button type="button" role="menuitem" disabled={!detail} onClick={() => { setConversationMenuOpen(false); setAttachmentsConversationId(detail?.conversation.id || null); }}><File size={17} /><span>{t("chat.conversationAttachments")}</span></button>
          <button type="button" role="menuitem" onClick={beginRenameConversation}><Pencil size={17} /><span>{t("mobile.renameConversation")}</span></button>
          <button type="button" role="menuitem" onClick={() => void openConversationSchedule()} disabled={scheduleLoading}><CalendarClock size={17} /><span>{t("mobile.scheduledTask")}</span></button>
          <button type="button" role="menuitem" className="danger" disabled={!detail} onClick={() => { setConversationMenuOpen(false); setDeleteTarget(detail?.conversation ?? null); }}><Trash2 size={17} /><span>{t("common.delete")}</span></button>
        </div>}
      </div></header>
      <section className="mobile-transcript" ref={transcriptRef} aria-label={t("mobile.projectMessages")} onScroll={(event) => { const node = event.currentTarget; followTranscriptRef.current = node.scrollHeight - node.clientHeight - node.scrollTop < 48; if (followTranscriptRef.current) locatedConversationRef.current = null; }}>
        {detail && <MobileChatTranscript detail={detail} modelLabel={activeProfile?.name || PRODUCT_NAME} sending={chat.sending} formatTime={(value) => formatTime(value, locale)} decidingApprovalId={chat.decidingApprovalId} onDecideApproval={(id, decision, fullAccessForRun) => void chat.decideApproval(id, decision, fullAccessForRun)} onOpenExport={openExportFile} />}
        {!detail?.messages.length && !running && <div className="mobile-chat-empty"><span className="mobile-chat-empty-mark">{PRODUCT_NAME.slice(0, 1)}</span><strong>{t("mobile.whatToWorkOn")}</strong><small>{t("mobile.connectedService")}</small></div>}
      </section>
      {detail && attachmentsConversationId === detail.conversation.id && <ConversationAttachments key={detail.conversation.id} detail={detail} onClose={() => setAttachmentsConversationId(null)} onLocate={(messageId) => {
        setAttachmentsConversationId(null);
        locatedConversationRef.current = detail.conversation.id;
        requestAnimationFrame(() => locateAttachmentMessage(transcriptRef.current, messageId));
      }} />}
      {realtimeVoice.phase !== "idle" && <div className="mobile-inline-status mobile-realtime-voice-status" role="status" aria-live="polite">
        {realtimeVoice.phase === "recording" ? <Mic size={16} aria-hidden="true" /> : <LoaderCircle className="spin" size={16} aria-hidden="true" />}
        <span>{realtimeVoice.phase === "requesting-microphone" ? t("chat.realtimeVoiceMicrophone") : realtimeVoice.phase === "starting" ? t("chat.realtimeVoiceStarting") : realtimeVoice.phase === "stopping" ? t("chat.realtimeVoiceFinishing") : t("chat.realtimeVoiceListening")}</span>
      </div>}
      {chat.connectionStatus && <div className="mobile-inline-status" role="status" aria-live="polite">{t(chat.connectionStatus === "offline" ? "mobile.networkDisconnected" : "mobile.networkSyncing")}</div>}
      {error && <div className="mobile-inline-error" role="alert">{error}<button type="button" aria-label="Dismiss" onClick={() => setError("")}><X size={16} /></button></div>}
      <form className="mobile-composer" onSubmit={(event) => void sendMessage(event)}>
        <input ref={attachmentInputRef} className="mobile-file-input" type="file" multiple accept="image/png,image/jpeg,image/webp,image/heic,image/heif,.heic,.heif,.txt,.md,.csv,.json,.html,.pdf,.docx,.xlsx,.pptx,.mp3,.wav,.mp4" onChange={(event) => void addAttachments(event.target.files)} />
        <div className="mobile-composer-input" data-mobile-no-gesture onPointerDown={beginVoiceHold}
          onPointerMove={(event) => { const hold = voiceHoldRef.current; if (hold && event.pointerId === hold.pointerId && !hold.active && Math.hypot(event.clientX - hold.x, event.clientY - hold.y) > 10) finishVoiceHold(true); }}
          onPointerUp={(event) => { if (voiceHoldRef.current?.pointerId === event.pointerId) { if (voiceHoldRef.current.active) event.preventDefault(); finishVoiceHold(); } }}
          onPointerCancel={(event) => { if (voiceHoldRef.current?.pointerId === event.pointerId) finishVoiceHold(true); }}
          onLostPointerCapture={(event) => { if (event.target === event.currentTarget && voiceHoldRef.current?.pointerId === event.pointerId) finishVoiceHold(true); }}
          onContextMenu={(event) => { if (voiceHoldRef.current || voice.voiceMode) event.preventDefault(); }}>
          <div hidden={!voice.voiceMode}><VoiceRecordButton key={detail?.conversation.id} controlRef={voiceRecordControlRef} showLabel className="composer-voice-area" disabled={running || uploading || !detail} onFile={voice.transcribe} onError={setError} onBusyChange={voice.onBusyChange} /></div>
          {!voice.voiceMode && (
            <textarea ref={mobileComposerTextareaRef} aria-label={t("mobile.messagePlaceholder")} placeholder={running ? t("mobile.generating") : t("chat.inputPlaceholder")} value={withRealtimeSpeechPreview(draft, realtimeVoice.interim)} onChange={(event) => setDraft(event.target.value)} onCompositionStart={() => { composingRef.current = true; }} onCompositionEnd={() => { composingRef.current = false; }} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !composingRef.current && !event.nativeEvent.isComposing && event.keyCode !== 229) { event.preventDefault(); void sendMessage(event as unknown as FormEvent); } }} disabled={running || !detail} readOnly={realtimeVoice.phase !== "idle"} rows={1} />
          )}
      {(attachments.length > 0 || uploading) && <div className="mobile-attachment-strip">{attachments.map((item) => <span key={item.id}>{(item.kind === "image" || item.media_type.startsWith("image/")) && <img src={api.attachmentBlobUrl(item.id)} alt={item.original_name} />}<span>{item.original_name}</span><button type="button" aria-label={t("mobile.removeAttachment", { name: item.original_name })} onClick={() => setAttachments((current) => current.filter((attachment) => attachment.id !== item.id))}><X size={14} /></button></span>)}{uploading && <span>{t("mobile.uploading")}</span>}</div>}
        </div>
        <div className="mobile-composer-controls">
        <div className="mobile-chat-access-anchor" onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setPermissionMenuOpen(false); }} onKeyDown={(event) => { if (event.key === "Escape") setPermissionMenuOpen(false); }}>
          <button type="button" className={`mobile-chat-access-trigger${conversationPermissionPreset === "full_access" ? " full-access" : ""}`} aria-label={conversationPermissionLabel} title={conversationPermissionLabel} aria-haspopup="menu" aria-expanded={permissionMenuOpen} disabled={!conversationPermission || busy} onClick={() => setPermissionMenuOpen((open) => !open)}>
            {conversationPermissionPreset === "full_access" ? <ShieldAlert size={17} /> : <Hand size={17} />}
          </button>
          {permissionMenuOpen && <div className="mobile-chat-access-menu" role="menu" aria-label={t("mobile.sessionToolAccess")}>
            <p>{t("mobile.permissionAppliesToSession")}</p>
            <button type="button" role="menuitemradio" aria-checked={conversationPermissionPreset === "controlled"} disabled={busy || conversationPermissionPreset === "controlled"} onClick={() => void saveToolPreset("controlled")}><Hand size={17} /><span>{t("mobile.controlledAccess")}</span>{conversationPermissionPreset === "controlled" && <Check size={17} />}</button>
            <button type="button" role="menuitemradio" className="full-access" aria-checked={conversationPermissionPreset === "full_access"} disabled={busy || conversationPermissionPreset === "full_access"} onClick={() => void saveToolPreset("full_access")}><ShieldAlert size={17} /><span>{t("mobile.fullAccess")}</span>{conversationPermissionPreset === "full_access" && <Check size={17} />}</button>
          </div>}
        </div>

        <button className="mobile-icon-button mobile-attach-button" type="button" aria-label={t("mobile.uploadFiles")} onClick={() => attachmentInputRef.current?.click()} disabled={running || uploading || voice.busy || realtimeVoice.phase !== "idle" || !detail}><Plus size={19} /></button>
        <RealtimeVoiceButton phase={realtimeVoice.phase} className="mobile-icon-button" disabled={!realtimeVoice.available || running || uploading || voice.busy || voice.voiceMode || !detail} unavailable={!realtimeVoice.available} start={realtimeVoice.start} stop={realtimeVoice.stop} />
        <button className="mobile-icon-button" type="button" aria-label={t(voice.voiceMode ? "chat.textInput" : "chat.voiceInput")} aria-pressed={voice.voiceMode} disabled={running || uploading || voice.busy || realtimeVoice.phase !== "idle" || !detail} onClick={() => voice.setVoiceMode(!voice.voiceMode)}>{voice.voiceMode ? <Keyboard size={18} /> : <Mic size={18} />}</button>
        {reasoningLevels.length > 0 && <label className="mobile-reasoning-picker">
          <CpuAiIcon size={16} aria-hidden="true" />
          <select aria-label={t("chat.reasoningLevel")} value={reasoningLevelOverride} disabled={running || !detail} onChange={(event) => {
            if (!activeConversationId) return;
            const selectedLevel = event.target.value;
            setReasoningLevelOverrides((current) => ({ ...current, [activeConversationId]: selectedLevel }));
          }}>
            <option value="">{t("chat.reasoningModelDefault")}</option>
            {reasoningLevels.map((level) => <option key={level.id} value={level.id}>{level.label}</option>)}
          </select>
        </label>}
        <span className="mobile-composer-spacer" />
        {running ? <button className="mobile-send-button stop" type="button" aria-label={t("mobile.stopResponse")} onClick={() => void cancelRun()}><Square size={16} fill="currentColor" /></button> : <button className="mobile-send-button" type="submit" aria-label={t("mobile.sendMessage")} disabled={(!draft.trim() && !attachments.length) || uploading || voice.busy || realtimeVoice.phase !== "idle" || !detail}><Send size={18} /></button>}
        </div>
      </form>

    </>}

    {screen === "files" && <>
      <header className="mobile-topbar"><button className="mobile-icon-button" type="button" aria-label={t(filePreview ? "mobile.backToFiles" : "mobile.backToConversations")} onClick={navigateBack}><ArrowLeft size={20} /></button><div className="mobile-topbar-title"><strong>{filePreview?.name || t("mobile.projectFiles")}</strong><small>{activeProject?.display_name || t("mobile.noProject")}</small></div>{filePreview && <SavePreviewFileButton tab={{ id: filePreview.path, kind: "file", path: filePreview.path, name: filePreview.name, source: "project" }} projectId={filePreview.projectId} className="mobile-icon-button" />}{filePreview && resourceKind(filePreview.path) === "html" && <div className="mobile-file-preview-actions" role="group" aria-label={t("mobile.fileView")}>
        <button className="mobile-icon-button" type="button" aria-label={t("mobile.renderedPreview")} title={t("mobile.renderedPreview")} aria-pressed={!filePreviewHtmlSource} onClick={() => setFilePreviewHtmlSource(false)}><Eye size={19} /></button>
        <button className="mobile-icon-button" type="button" aria-label={t("mobile.sourceCode")} title={t("mobile.sourceCode")} aria-pressed={filePreviewHtmlSource} onClick={() => setFilePreviewHtmlSource(true)}><Code2 size={19} /></button>
      </div>}{filePreview && <button className="mobile-icon-button" type="button" aria-label={t("mobile.closePreview")} title={t("mobile.closePreview")} onClick={() => setFilePreview(null)}><X size={19} /></button>}</header>
      {!filePreview ? <><div className="mobile-file-breadcrumb"><button type="button" onClick={() => void openDirectory("")}>{activeProject?.display_name || "Project"}</button>{path.split("/").filter(Boolean).map((segment, index, parts) => <span key={`${segment}-${index}`}><ChevronRight size={14} /><button type="button" onClick={() => void openDirectory(parts.slice(0, index + 1).join("/"))}>{segment}</button></span>)}</div><section className="mobile-file-list" data-mobile-refresh="files" aria-busy={busy}>
        {gestures.pull.list === "files" && <div className="mobile-pull-status" role="status"><RefreshCw size={16} />{t(gestures.pull.distance >= 64 ? "mobile.releaseToRefresh" : "mobile.pullToRefresh")}</div>}
        {busy && <div className="mobile-inline-status"><LoaderCircle className="spin" size={16} /> {t("mobile.loadingFiles")}</div>}
        {treeItems.map((item) => {
          const swipeId = `file:${item.path}`;
          const isSwiped = gestures.swipe.id === swipeId && gestures.swipe.offset === -88;
          return <div className="mobile-swipe-row" key={item.path} data-mobile-swipe-id={swipeId}>
            <button type="button" className="mobile-swipe-delete" aria-label={t("mobile.deleteProjectResourceNamed", { name: item.name })} tabIndex={isSwiped ? 0 : -1} aria-hidden={!isSwiped} onClick={() => setResourceDeleteTarget(item)}><Trash2 size={18} />{t("common.delete")}</button>
            <button type="button" className="mobile-file-row" style={{ transform: `translateX(${gestures.swipe.id === swipeId ? gestures.swipe.offset : 0}px)` }} onClick={() => { if (gestures.swipe.id) gestures.closeSwipe(); else if (item.kind === "directory") void openDirectory(item.path); else openFile(item); }}>{item.kind === "directory" ? <Folder size={19} /> : <File size={18} />}<span>{item.name}</span>{item.kind === "directory" && <ChevronRight size={16} />}</button>
          </div>;
        })}
        {!busy && !treeItems.length && <div className="mobile-empty"><FolderOpen size={22} /><strong>{t("mobile.folderEmpty")}</strong></div>}
      </section></> : <section className="mobile-file-preview">
        <MobileProjectFilePreview key={`${filePreview.projectId}:${filePreview.path}`} file={filePreview} htmlSource={filePreviewHtmlSource} />
      </section>}
    </>}

    {screen === "settings" && <>
      <header className="mobile-topbar mobile-settings-topbar"><div className="mobile-brand-mark"><Settings2 size={19} /></div><div className="mobile-topbar-title"><strong>{t("mobile.settings")}</strong><small>{t("mobile.mobileWorkspace")}</small></div>
        <div className="mobile-language-switch" role="group" aria-label={t("mobile.languagePreference")}>
          <button type="button" aria-pressed={locale === "zh-CN"} onClick={() => setPreference("zh-CN")}>{t("mobile.simplifiedChinese")}</button>
          <button type="button" aria-pressed={locale === "en-US"} onClick={() => setPreference("en-US")}>{localeLabels["en-US"]}</button>
        </div>
      </header>
      <nav className="mobile-settings-nav" aria-label={t("mobile.settingsSections")}>
        <button type="button" className={settingsSection === "account" ? "selected" : ""} onClick={() => setSettingsSection("account")}>{t("mobile.account")}</button>
        <button type="button" className={settingsSection === "models" ? "selected" : ""} onClick={() => setSettingsSection("models")}>{t("mobile.models")}</button>
        <button type="button" className={settingsSection === "tools" ? "selected" : ""} onClick={() => setSettingsSection("tools")}>{t("mobile.toolsCapabilities")}</button>
        <button type="button" className={settingsSection === "myBilling" ? "selected" : ""} onClick={() => setSettingsSection("myBilling")}>{t("settings.myBillingNav")}</button>
      </nav>
      <section className="mobile-settings-content">
        {settingsSection === "models" && <>
          <div className="mobile-settings-heading"><h1>{t("mobile.providersModels")}</h1><p>{t("mobile.selectModelDescription")}</p></div>
          {!profiles.length && <div className="mobile-empty"><strong>{t("mobile.noModels")}</strong><span>{t("mobile.askAdminModels")}</span></div>}
          {profiles.map((profile) => <section className="mobile-provider-section" key={profile.id}><header><div><span>{providerLabel(profile)}</span><h2>{profile.name}</h2></div><small>{profile.api_key_configured ? t("mobile.connected") : t("mobile.serverManagedKey")}</small></header>
            {(catalogs[profile.id]?.models?.length ? catalogs[profile.id].models : [profile.model]).filter(Boolean).map((modelId) => { const selected = profile.id === activeProfileId && modelId === activeModelId; return <button type="button" className={`mobile-model-row${selected ? " selected" : ""}`} key={`${profile.id}:${modelId}`} onClick={() => void chooseModel({ profileId: profile.id, modelId })}><span><strong>{modelId}</strong><small>{profile.name}</small></span>{selected ? <Check size={19} /> : <ChevronRight size={17} />}</button>; })}
          </section>)}
          {activeProfile && activeModelId && <label className="mobile-select-setting">{t("mobile.imageInput", { model: activeModelId })}<select value={activeCapability?.vision_state || "unknown"} disabled={busy} onChange={(event) => void saveVisionState(event.target.value as VisionInputState)}><option value="unknown">{t("mobile.unknown")}</option><option value="supported">{t("mobile.supported")}</option><option value="unsupported">{t("mobile.unsupported")}</option></select></label>}
          <p className="mobile-settings-note">{t("mobile.credentialsServer")}</p>
        </>}
        {settingsSection === "tools" && <>
          <div className="mobile-settings-heading"><h1>{t("mobile.toolsCapabilities")}</h1><p>{t("mobile.toolsDescription")}</p></div>
          <label className="mobile-select-setting">{t("mobile.agent")}<select value={preferences.agent} onChange={(event) => updatePreferences({ agent: event.target.value })}><option value="">{t("mobile.defaultAssistant")}</option>{agents.map((agent) => <option key={agent.name} value={agent.name}>{agent.name}</option>)}</select></label>
          <label className="mobile-select-setting">{t("mobile.skill")}<select value={preferences.skill} onChange={(event) => updatePreferences({ skill: event.target.value })}><option value="">{t("mobile.noSkill")}</option>{skills.map((skill) => <option key={`${skill.scope}/${skill.name}`} value={`${skill.scope}/${skill.name}`}>{skill.name}</option>)}</select></label>
          <div className="mobile-setting-group"><strong>{t("mobile.mcpServers")}</strong>{mcpServers.length ? mcpServers.map((server) => { const ref = `mcp:${server.scope}:${server.server_id}`; return <label className="mobile-toggle-row" key={ref}><span>{server.server_id}<small>{t(server.scope === "global" ? "chat.globalScope" : "chat.projectScope")} · {server.transport || "MCP"}</small></span><input type="checkbox" checked={preferences.mcpRefs.includes(ref)} onChange={(event) => updatePreferences({ mcpRefs: event.target.checked ? [...preferences.mcpRefs, ref] : preferences.mcpRefs.filter((item) => item !== ref) })} /></label>; }) : <small>{t("mobile.noTrustedMcp")}</small>}</div>
          <label className="mobile-toggle-row"><span>{t("mobile.webAccess")}<small>{t("mobile.allowWebSearch")}</small></span><input type="checkbox" checked={preferences.webSearch} onChange={(event) => updatePreferences({ webSearch: event.target.checked })} /></label>
          <div className="mobile-settings-heading mobile-permission-heading"><h2>{t("mobile.projectToolPermissions")}</h2><p>{t("mobile.toolPermissionsDescription")}</p></div>
          {!projectId && <div className="mobile-empty"><span>{t("mobile.selectProjectForPermissions")}</span></div>}
          {projectId && <><div className="mobile-project-select mobile-permission-project-select"><label htmlFor="permission-project">{t("mobile.project")}</label><select id="permission-project" value={projectId} onChange={(event) => selectProject(event.target.value)}>{projects.map((project) => <option key={project.id} value={project.id}>{project.display_name}</option>)}</select></div>
            <div className="mobile-permission-options" role="radiogroup" aria-label={t("mobile.projectToolAccess")}>
              <button type="button" role="radio" aria-checked={permissionPreset === "controlled"} className={permissionPreset === "controlled" ? "selected" : ""} disabled={busy || !permission} onClick={() => void saveProjectToolPreset("controlled")}><span><Hand size={20} /></span><strong>{t("mobile.controlledAccess")}</strong><small>{t("mobile.controlledAccessDescription")}</small>{permissionPreset === "controlled" && <Check size={18} />}</button>
              <button type="button" role="radio" aria-checked={permissionPreset === "full_access"} className={`${permissionPreset === "full_access" ? "selected " : ""}full-access`} disabled={busy || !permission} onClick={() => void saveProjectToolPreset("full_access")}><span><ShieldAlert size={20} /></span><strong>{t("mobile.fullAccess")}</strong><small>{t("mobile.fullAccessDescription")}</small>{permissionPreset === "full_access" && <Check size={18} />}</button>
            </div>
            {permission && <dl className="mobile-permission-details"><div><dt>{t("mobile.readFiles")}</dt><dd>{permission.filesystem_read}</dd></div><div><dt>{t("mobile.writeFiles")}</dt><dd>{permission.filesystem_write}</dd></div><div><dt>{t("mobile.runCommands")}</dt><dd>{permission.execute}</dd></div>{permission.task && <div><dt>{t("mobile.backgroundTasks")}</dt><dd>{permission.task}</dd></div>}</dl>}
          </>}
        </>}
        {settingsSection === "account" && <>
          <div className="mobile-settings-heading"><h1>{t("mobile.account")}</h1><p>{t("mobile.signedInWorkspace")}</p></div>
          <div className="mobile-account-row"><span className="mobile-account-avatar">{(account.display_name || account.login).slice(0, 1).toUpperCase()}</span><span><strong>{account.display_name || account.login}</strong><small>{account.login}</small></span></div>
          <div className="mobile-settings-item"><span>{t("mobile.project")}</span><strong>{activeProject?.display_name || t("mobile.noProjectSelected")}</strong></div>
          <div className="mobile-settings-item"><span>{t("mobile.service")}</span><strong>{apiOrigin}</strong></div>
          {isAndroidApp() && <section className="mobile-update-section" aria-label={t("mobile.appUpdates")}>
            <div className="mobile-settings-item"><span>{t("mobile.appVersion")}</span><strong>v{appVersion}</strong></div>
            {!androidUpdatesEnabled && <p className="mobile-update-message" role="status">{t("mobile.updateDebugBuild")}</p>}
            {updateMessage && <p className="mobile-update-message" role="status">{updateMessage}</p>}
            {updateError && <p className="mobile-error" role="alert">{updateError}</p>}
            {updateProgress !== null && installingUpdate && <div className="mobile-update-progress"><span>{t("mobile.downloadingUpdate", { percent: updateProgress })}</span><progress max="100" value={updateProgress} /></div>}
            <div className="mobile-update-actions">
              <button type="button" className="mobile-update-button" onClick={() => void checkAndroidUpdate()} disabled={!androidUpdatesEnabled || checkingUpdate || installingUpdate}>
                <RefreshCw size={16} className={checkingUpdate ? "spin" : ""} aria-hidden="true" />{checkingUpdate ? t("mobile.checkingUpdates") : t("mobile.checkForUpdates")}
              </button>
              {androidUpdate && <button type="button" className="mobile-update-button mobile-update-primary" onClick={() => void downloadAndroidUpdate()} disabled={checkingUpdate || installingUpdate}>
                <Download size={16} aria-hidden="true" />{installingUpdate ? t("mobile.preparingUpdate") : t("mobile.installUpdate")}
              </button>}
            </div>
          </section>}
          <label className="mobile-select-setting" htmlFor="mobile-theme">{t("settings.themePreference")}<select id="mobile-theme" aria-label={t("settings.themePreference")} value={theme} onChange={(event) => setTheme(event.target.value as MobileTheme)}>
            <option value="light">{t("settings.light")}</option><option value="dark">{t("settings.dark")}</option><option value="system">{t("settings.followSystem")}</option>
          </select></label>
          <button type="button" className="mobile-logout-button" onClick={() => void logout()} disabled={busy}><LogOut size={18} /> {t("mobile.signOut")}</button>
        </>}
        {settingsSection === "myBilling" && <div className="mobile-billing-settings"><WebBillingSettings /></div>}
      </section>
    </>}

    {screen !== "chat" && <nav className="mobile-bottom-nav" aria-label={t("mobile.settingsSections")}>
      <button type="button" className={screen === "chats" ? "selected" : ""} onClick={() => setScreen("chats")}><MessageSquare size={19} /><span>{t("mobile.chats")}</span></button>
      <button type="button" className={screen === "files" ? "selected" : ""} onClick={() => void openFiles()} disabled={!projectId}><Folder size={19} /><span>{t("mobile.files")}</span></button>
      <button type="button" className={screen === "settings" ? "selected" : ""} onClick={() => { setSettingsSection("account"); setScreen("settings"); }}><Settings2 size={19} /><span>{t("mobile.settings")}</span></button>
    </nav>}
    {projectManagerOpen && <MobileProjectManager sessionKey={account.id} selectedId={projectId} onClose={() => setProjectManagerOpen(false)} onChanged={refreshProjects} />}
    {modelPickerOpen && detail && <ModalShell className="mobile-model-picker-dialog" labelledBy="mobile-model-picker-title" onClose={() => { if (!changingConversationModel) setModelPickerOpen(false); }}>
      <div className="mobile-rename-heading"><h2 id="mobile-model-picker-title">{t("mobile.changeConversationModel")}</h2><button className="mobile-icon-button" type="button" aria-label={t("mobile.dismiss")} disabled={changingConversationModel} onClick={() => setModelPickerOpen(false)}><X size={18} /></button></div>
      <p className="mobile-model-picker-current">{t("mobile.currentModel", { model: activeModelId || activeProfile?.name || t("mobile.chooseModel") })}</p>
      {changingConversationModel && <p className="mobile-model-picker-hint" role="status">{t("mobile.savingConversationModel")}</p>}
      {running && <p className="mobile-model-picker-hint" role="status">{t("mobile.modelChangeWhileRunning")}</p>}
      {modelChangeError && <p className="mobile-error" role="alert">{modelChangeError}</p>}
      <div className="mobile-model-picker-list">{profiles.map((profile) => <section className="mobile-provider-section" key={profile.id}><header><div><span>{providerLabel(profile)}</span><h3>{profile.name}</h3></div></header>{(catalogs[profile.id]?.models?.length ? catalogs[profile.id].models : [profile.model]).filter(Boolean).map((modelId) => { const selected = profile.id === activeProfileId && modelId === activeModelId; return <button type="button" className={`mobile-model-row${selected ? " selected" : ""}`} key={`${profile.id}:${modelId}`} disabled={running || changingConversationModel} onClick={() => void chooseModel({ profileId: profile.id, modelId })}><span><strong>{modelId}</strong><small>{profile.name}</small></span>{selected ? <Check size={19} /> : <ChevronRight size={17} />}</button>; })}</section>)}</div>
    </ModalShell>}
    {renameDialogOpen && detail && <ModalShell className="mobile-rename-dialog" labelledBy="mobile-rename-title" focusInput onClose={() => setRenameDialogOpen(false)}>
      <div className="mobile-rename-heading"><h2 id="mobile-rename-title">{t("mobile.renameConversation")}</h2><button className="mobile-icon-button" type="button" aria-label={t("mobile.dismiss")} onClick={() => setRenameDialogOpen(false)}><X size={18} /></button></div>
      <form onSubmit={(event) => void renameConversation(event)}>
        <label>{t("mobile.conversationName")}<input autoFocus value={renameValue} onFocus={(event) => event.currentTarget.select()} onChange={(event) => setRenameValue(event.target.value)} maxLength={200} required /></label>
        <footer><button type="button" onClick={() => setRenameDialogOpen(false)} disabled={renameBusy}>{t("common.cancel")}</button><button className="primary" type="submit" disabled={renameBusy || !renameValue.trim()}>{renameBusy ? t("common.saving") : t("common.save")}</button></footer>
      </form>
    </ModalShell>}
    {resourceDeleteTarget && <ConfirmDialog title={t("mobile.deleteProjectResourceTitle")} description={t("mobile.deleteProjectResourceDescription", { name: resourceDeleteTarget.name })} confirmLabel={t("common.delete")} confirming={resourceDeleteBusy} onCancel={() => { if (!resourceDeleteBusy) setResourceDeleteTarget(null); }} onConfirm={() => void deleteProjectResource()} />}
    {deleteTarget && <DeleteConversationDialog conversation={deleteTarget} deleting={deleteBusy} onCancel={() => { if (!deleteBusy) setDeleteTarget(null); }} onConfirm={deleteCurrentConversation} />}
    {scheduleDialogOpen && detail && <ScheduleDialog
      projects={projects}
      lockedProjectId={detail.conversation.project_id}
      lockedConversation={{ id: detail.conversation.id, title: detail.conversation.title }}
      eyebrow={activeProject?.display_name || t("mobile.project")}
      schedule={conversationSchedule}
      onClose={() => setScheduleDialogOpen(false)}
      onSaved={(schedule) => { setConversationSchedule(schedule); setScheduleDialogOpen(false); setNotice(t("mobile.scheduledTaskSaved")); }}
      onToggled={setConversationSchedule}
      onDeleted={() => { setConversationSchedule(null); setScheduleDialogOpen(false); setNotice(t("mobile.scheduledTaskDeleted")); }}
      onOpenConversation={(targetProjectId, targetConversationId) => {
        const target = conversations.find((item) => item.id === targetConversationId);
        if (target) { setProjectId(targetProjectId); void selectConversation(target); }
      }}
    />}
    {notice && <div className="mobile-toast" role="status">{notice}<button type="button" aria-label={t("mobile.dismiss")} onClick={() => setNotice("")}><X size={15} /></button></div>}
    {error && screen !== "chat" && <div className="mobile-toast is-error" role="alert">{localizeNetworkError(error, () => t("common.networkRequestFailed"))}<button type="button" aria-label={t("mobile.dismiss")} onClick={() => setError("")}><X size={15} /></button></div>}
  </main>;
}
