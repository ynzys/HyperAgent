import { CircleArrowUp, Inbox, LoaderCircle, Mic } from "lucide-react";
import { type ClipboardEvent, type FormEvent, type KeyboardEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, type AgentMode, type MessageAttachment, type ModelCapability, type Profile, type Project, type ProjectPermissionPreset, type QueuedInputDraft, type ReasoningLevelOption, type Schedule, type VisionInputState } from "./api";
import { ComposerActions } from "./ComposerActions";
import type { ModelDirectorySnapshot } from "./ModelPicker";
import { ComposerCapabilities } from "./ComposerCapabilities";
import { ComposerInput } from "./ComposerInput";
import { RealtimeVoiceButton } from "./RealtimeVoiceButton";
import { ContextUsageIndicator } from "./ContextUsageIndicator";
import { useRealtimeVoiceInput } from "./useRealtimeVoiceInput";
import type { ComposerSessionState, ComposerSessionUpdater } from "./composer-types";
import { useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";
import { ConversationQueuePanel } from "./ConversationQueuePanel";

export type { ComposerSessionState } from "./composer-types";

type ComposerProps = {
  conversationId: string;
  project: Project | null;
  queueCount: number;
  waitingRunCount?: number;
  pendingInterjectionCount?: number;
  claimedInterjectionCount?: number;
  queuedMessages?: Array<{ id: string; content: string }>;
  stagedDrafts?: QueuedInputDraft[];
  onQueueChanged?: () => Promise<void>;
  archived: boolean;
  runActive: boolean;
  compacting: boolean;
  cancelling: boolean;
  canStop: boolean;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  selectedModelCapability?: ModelCapability;
  reasoningLevels?: ReasoningLevelOption[];
  modelDefaultReasoningLevel?: ReasoningLevelOption;
  contextCapabilityKey: string;
  modelSelectionDisabled: boolean;
  onRefreshModelDirectory?: () => Promise<ModelDirectorySnapshot>;
  conversationRevision: string;
  projectPolicyVersion: number;
  messageHistory?: string[];
  onSend: (content: string, capabilityRefs?: string[], attachments?: MessageAttachment[], agentMode?: AgentMode, explicitAgent?: string, reasoningLevel?: string, useModelDefault?: boolean, draftFiles?: File[], permissionPreset?: ProjectPermissionPreset) => Promise<void>;
  onStage?: (content: string, capabilityRefs?: string[], attachments?: MessageAttachment[], agentMode?: AgentMode, explicitAgent?: string, reasoningLevel?: string, useModelDefault?: boolean) => Promise<void>;
  onCompact: () => Promise<void>;
  onCancel: () => void;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
  onVisionStateChange?: (profileId: string, modelId: string, visionState: VisionInputState) => Promise<void>;
  sessionState?: ComposerSessionState;
  onSessionStateChange?: ComposerSessionUpdater;
  onOpenConversationAttachments?: () => void;
  queueModeStorageScope?: string;
  schedule?: Schedule | null;
};

const MAX_IMAGE_ATTACHMENT_BYTES = 20 * 1024 * 1024;
const MAX_ZIP_ATTACHMENT_BYTES = 20 * 1024 * 1024;
const MAX_FILE_ATTACHMENT_BYTES = 100 * 1024 * 1024;
const MAX_VIDEO_ATTACHMENT_BYTES = 500 * 1024 * 1024;
const MAX_MESSAGE_ATTACHMENT_BYTES = 500 * 1024 * 1024;
const SUPPORTED_IMAGE_MEDIA_TYPES = new Set(["image/png", "image/jpeg", "image/webp", "image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"]);
const SUPPORTED_IMAGE_EXTENSIONS = /\.(?:png|jpe?g|webp|heic|heif)$/i;
const isSupportedImage = (file: File) => SUPPORTED_IMAGE_MEDIA_TYPES.has(file.type.toLowerCase()) || SUPPORTED_IMAGE_EXTENSIONS.test(file.name);
const SUPPORTED_FILE_EXTENSIONS = new Set([".txt", ".md", ".csv", ".json", ".html", ".htm", ".pdf", ".docx", ".xlsx", ".pptx", ".zip"]);
const SUPPORTED_MEDIA_EXTENSIONS = new Set([".aac", ".flac", ".m4a", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".weba", ".avi", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm"]);
const VIDEO_MEDIA_EXTENSIONS = new Set([".avi", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm"]);
const QUEUE_MODE_STORAGE_KEY = "hyperagent.queue-mode.v1";

type QueueMode = "immediate" | "staged";

function readQueueMode(storageKey = QUEUE_MODE_STORAGE_KEY): QueueMode {
  try {
    return window.localStorage.getItem(storageKey) === "staged" ? "staged" : "immediate";
  } catch {
    return "immediate";
  }
}

function attachmentLimit(file: File) {
  const extension = `.${file.name.split(".").pop()?.toLowerCase() || ""}`;
  if (extension === ".zip") return MAX_ZIP_ATTACHMENT_BYTES;
  return VIDEO_MEDIA_EXTENSIONS.has(extension) ? MAX_VIDEO_ATTACHMENT_BYTES : MAX_FILE_ATTACHMENT_BYTES;
}

function explicitDelegateFor(content: string, selectedAgents: string[], agentMode: AgentMode) {
  if (agentMode !== "delegate") return undefined;
  return selectedAgents.find((name) => new RegExp(`(?:^|\\s)@${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?=$|\\s|[.,!?，。！？])`, "i").test(content));
}

function fileNames(files: File[]) {
  return files.map((file) => file.name || "unnamed file").join(", ");
}

export function Composer({ conversationId, project, queueCount: initialQueueCount, waitingRunCount = 0, pendingInterjectionCount = 0, claimedInterjectionCount = 0, queuedMessages = [], stagedDrafts, onQueueChanged = async () => undefined, archived, runActive, compacting, cancelling, canStop, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, selectedModelCapability, reasoningLevels = [], modelDefaultReasoningLevel, contextCapabilityKey, modelSelectionDisabled, onRefreshModelDirectory, conversationRevision, projectPolicyVersion, messageHistory = [], onSend, onStage, onCompact, onCancel, onModelSelect, onVisionStateChange, sessionState, onSessionStateChange, onOpenConversationAttachments, queueModeStorageScope, schedule = null }: ComposerProps) {
  const { t } = useI18n();
  const [localSessionState, setLocalSessionState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [], selectedToolRefs: [] });
  const [attachmentUploadCount, setAttachmentUploadCount] = useState(0);
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const queueModeStorageKey = queueModeStorageScope ? `${QUEUE_MODE_STORAGE_KEY}:${queueModeStorageScope}` : QUEUE_MODE_STORAGE_KEY;
  const [queueMode, setQueueMode] = useState<QueueMode>(() => readQueueMode(queueModeStorageKey));
  const queueModeStorageKeyRef = useRef(queueModeStorageKey);
  const [outgoingIds, setOutgoingIds] = useState<string[]>([]);
  const visibleDrafts = stagedDrafts?.filter((draft) => !outgoingIds.includes(draft.id));
  const queueCount = visibleDrafts?.length ?? initialQueueCount;

  useEffect(() => {
    if (!outgoingIds.length) return;
    const remaining = outgoingIds.filter((id) => stagedDrafts?.some((draft) => draft.id === id));
    if (remaining.length !== outgoingIds.length) setOutgoingIds(remaining);
  }, [stagedDrafts, outgoingIds]);

  const effectiveQueueMode = runActive ? queueMode : "immediate";
  const queueModeLabel = t(queueMode === "staged" ? "chat.queueModeStaged" : "chat.queueModeImmediate");
  const [submissionId, setSubmissionId] = useState(0);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const draftVoiceSessionIdRef = useRef<string | null>(null);
  const historyIndexRef = useRef<number | null>(null);
  const draftBeforeHistoryRef = useRef("");
  const realtimeShortcutDownRef = useRef(false);
  const usesExternalSessionState = sessionState !== undefined && onSessionStateChange !== undefined;
  const baseSessionState = usesExternalSessionState ? sessionState : localSessionState;
  const scheduledRefs = schedule?.capability_refs || [];
  const scheduledAgents = scheduledRefs.filter((reference) => reference.startsWith("agent:")).map((reference) => reference.slice("agent:".length));
  const scheduledSkillDraft = schedule?.skill_ref
    ? `/skill ${schedule.skill_ref}\n${baseSessionState.draft.replace(/^\/skill\s+(?:(?:global|project)\/)?[a-z0-9]+(?:-[a-z0-9]+)*\s*\n?/, "")}`
    : baseSessionState.draft;
  const scheduledSessionState = schedule ? {
    ...baseSessionState,
    draft: scheduledSkillDraft,
    selectedMcpRefs: scheduledRefs.filter((reference) => reference.startsWith("mcp:")),
    selectedToolRefs: scheduledRefs.filter((reference) => reference.startsWith("tool:")),
    selectedAgents: scheduledAgents,
    selectedAgent: scheduledAgents[0] || null,
    agentMode: scheduledAgents.length ? schedule.agent_mode || "direct" : undefined,
    webSearchEnabled: scheduledRefs.includes("builtin:web-access"),
    webResearchEnabled: scheduledRefs.includes("builtin:web-research"),
  } : null;
  const scheduleConfigKey = schedule
    ? [schedule.id, schedule.skill_ref || "", schedule.agent_mode || "", ...scheduledRefs].join("\u0000")
    : null;
  const activeSessionState = schedule
    ? baseSessionState.scheduleCapabilityKey === scheduleConfigKey ? baseSessionState : scheduledSessionState!
    : baseSessionState;
  const reasoningLevelOverride = activeSessionState.reasoningLevelOverride ?? modelDefaultReasoningLevel?.id ?? "";
  const draft = activeSessionState.draft;
  const selectedAgents = activeSessionState.selectedAgents?.length ? activeSessionState.selectedAgents : (activeSessionState.selectedAgent ? [activeSessionState.selectedAgent] : []);
  const agentMode = activeSessionState.agentMode || "direct";
  const delegateMention = agentMode === "delegate" ? /(?:^|\s)@([a-z0-9-]*)$/i.exec(draft) : null;
  const delegateMentionCandidates = delegateMention ? selectedAgents.filter((name) => name.toLowerCase().startsWith(delegateMention[1].toLowerCase())) : [];
  const pendingImageAttachments = activeSessionState.pendingImageAttachments || [];
  const pendingDraftFiles = activeSessionState.pendingDraftFiles || [];
  if (!draftVoiceSessionIdRef.current) draftVoiceSessionIdRef.current = globalThis.crypto?.randomUUID?.() || `draft-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const contextModelKey = `${selectedProfileId}:${selectedModelId}:${contextCapabilityKey}`;
  const messageHistoryKey = messageHistory.join("\u0000");

  useEffect(() => {
    if (queueModeStorageKeyRef.current !== queueModeStorageKey) {
      queueModeStorageKeyRef.current = queueModeStorageKey;
      setQueueMode(readQueueMode(queueModeStorageKey));
      return;
    }
    try {
      window.localStorage.setItem(queueModeStorageKey, queueMode);
    } catch {
      // The mode preference is best-effort when browser storage is unavailable.
    }
  }, [queueMode, queueModeStorageKey]);

  const updateSessionState: ComposerSessionUpdater = (updater) => {
    if (schedule) {
      const applyScheduleUpdate = (current: ComposerSessionState) => {
        const baseline = current.scheduleCapabilityKey === scheduleConfigKey ? current : scheduledSessionState!;
        return { ...updater(baseline), scheduleCapabilityKey: scheduleConfigKey! };
      };
      if (usesExternalSessionState) onSessionStateChange!(applyScheduleUpdate);
      else setLocalSessionState(applyScheduleUpdate);
      return;
    }
    if (usesExternalSessionState) onSessionStateChange!(updater);
    else setLocalSessionState(updater);
  };
  const updateDraft = (next: string | ((current: string) => string)) => updateSessionState((current) => ({ ...current, draft: typeof next === "function" ? next(current.draft) : next }));
  const updatePendingImageAttachments = (next: MessageAttachment[] | ((current: MessageAttachment[]) => MessageAttachment[])) => updateSessionState((current) => ({ ...current, pendingImageAttachments: typeof next === "function" ? next(current.pendingImageAttachments || []) : next }));
  const realtimeVoice = useRealtimeVoiceInput(conversationId, (text) => {
    historyIndexRef.current = null;
    draftBeforeHistoryRef.current = "";
    setAttachmentError(null);
    updateDraft((current) => current ? `${current}${/\s$/.test(current) ? "" : " "}${text}` : text);
  }, setAttachmentError, false, project?.id, draftVoiceSessionIdRef.current || "");

  useEffect(() => {
    const isVoiceShortcut = (event: globalThis.KeyboardEvent) =>
      (event.key === "Control" || event.key === "Shift") && event.ctrlKey && event.shiftKey && !event.altKey && !event.metaKey;
    const keydown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape" && document.activeElement === textareaRef.current) {
        realtimeShortcutDownRef.current = false;
        void realtimeVoice.stop(true);
        return;
      }
      if (!isVoiceShortcut(event) || event.repeat || archived || attachmentUploadCount > 0 || document.activeElement !== textareaRef.current) return;
      event.preventDefault();
      realtimeShortcutDownRef.current = true;
      void realtimeVoice.start();
    };
    const keyup = (event: globalThis.KeyboardEvent) => {
      if ((event.key !== "Control" && event.key !== "Shift") || !realtimeShortcutDownRef.current) return;
      event.preventDefault();
      realtimeShortcutDownRef.current = false;
      void realtimeVoice.stop(false);
    };
    const stopOnBlur = () => { realtimeShortcutDownRef.current = false; void realtimeVoice.stop(false); };
    const stopWhenHidden = () => { if (document.hidden) stopOnBlur(); };
    window.addEventListener("keydown", keydown);
    window.addEventListener("keyup", keyup);
    window.addEventListener("blur", stopOnBlur);
    document.addEventListener("visibilitychange", stopWhenHidden);
    return () => {
      window.removeEventListener("keydown", keydown);
      window.removeEventListener("keyup", keyup);
      window.removeEventListener("blur", stopOnBlur);
      document.removeEventListener("visibilitychange", stopWhenHidden);
      if (realtimeShortcutDownRef.current) stopOnBlur();
    };
  }, [archived, attachmentUploadCount, realtimeVoice.start, realtimeVoice.stop]);

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "0px";
    textarea.style.height = `${Math.max(textarea.scrollHeight, 64)}px`;
  }, [draft, realtimeVoice.interim]);
  useEffect(() => {
    if (!usesExternalSessionState) setLocalSessionState({ draft: "", selectedMcpRefs: [], selectedToolRefs: [] });
    setAttachmentError(null);
    historyIndexRef.current = null;
    draftBeforeHistoryRef.current = "";
  }, [conversationId, usesExternalSessionState]);
  useEffect(() => {
    historyIndexRef.current = null;
    draftBeforeHistoryRef.current = "";
  }, [messageHistoryKey]);

  function updateHistoryDraft(value: string, cursorPosition: "start" | "end") {
    updateDraft(value);
    requestAnimationFrame(() => {
      const textarea = textareaRef.current;
      if (!textarea) return;
      const position = cursorPosition === "start" ? 0 : value.length;
      textarea.setSelectionRange(position, position);
    });
  }

  function navigateMessageHistory(event: KeyboardEvent<HTMLTextAreaElement>) {
    if ((event.key !== "ArrowUp" && event.key !== "ArrowDown") || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || !messageHistory.length) return false;
    const textarea = event.currentTarget;
    if (textarea.selectionStart !== textarea.selectionEnd) return false;
    if (event.key === "ArrowUp" && textarea.selectionStart !== 0) return false;
    if (event.key === "ArrowDown" && textarea.selectionEnd !== textarea.value.length) return false;

    if (event.key === "ArrowUp") {
      if (historyIndexRef.current === null) draftBeforeHistoryRef.current = draft;
      const nextIndex = Math.min((historyIndexRef.current ?? -1) + 1, messageHistory.length - 1);
      historyIndexRef.current = nextIndex;
      updateHistoryDraft(messageHistory[nextIndex], "start");
      event.preventDefault();
      return true;
    }

    if (historyIndexRef.current === null) return false;
    const nextIndex = historyIndexRef.current - 1;
    historyIndexRef.current = nextIndex >= 0 ? nextIndex : null;
    updateHistoryDraft(nextIndex >= 0 ? messageHistory[nextIndex] : draftBeforeHistoryRef.current, "end");
    event.preventDefault();
    return true;
  }

  function handleDraftChange(value: string) {
    if (historyIndexRef.current !== null) {
      historyIndexRef.current = null;
      draftBeforeHistoryRef.current = "";
    }
    setAttachmentError(null);
    updateDraft(value);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if ((!content && pendingImageAttachments.length === 0 && pendingDraftFiles.length === 0) || archived || attachmentUploadCount > 0) return;
    const selectedToolRefs = activeSessionState.selectedToolRefs || [];
    if (selectedToolRefs.length && !IS_WEB_MODE) {
      try {
        const catalog = project ? await api.toolPackages(project.id) : null;
        const available = new Set([
          ...(catalog?.global_tools || []),
          ...(catalog?.project_tools || []),
        ].filter((item) => item.status === "ready" && item.enabled && item.trusted)
          .map((item) => `tool:${item.scope}/${item.id}`));
        const unavailable = selectedToolRefs.filter((reference) => !available.has(reference));
        if (unavailable.length) {
          updateSessionState((current) => ({
            ...current,
            selectedToolRefs: (current.selectedToolRefs || []).filter((reference) => available.has(reference)),
          }));
          setAttachmentError(t("chat.selectedLocalToolUnavailable"));
          return;
        }
      } catch {
        setAttachmentError(t("chat.unableLoadLocalTools"));
        return;
      }
    }
    setAttachmentError(null);
    historyIndexRef.current = null;
    draftBeforeHistoryRef.current = "";
    updateSessionState((current) => ({ ...current, draft: "", pendingImageAttachments: [], pendingDraftFiles: [] }));
    const refs = [
      ...activeSessionState.selectedMcpRefs,
      ...(activeSessionState.selectedToolRefs || []),
      ...selectedAgents.map((name) => `agent:${name}`),
    ];
    if (activeSessionState.webSearchEnabled) refs.push("builtin:web-access");
    if (activeSessionState.webResearchEnabled) refs.push("builtin:web-research");
    if (!IS_WEB_MODE && !schedule && activeSessionState.browserUseEnabled) refs.push("builtin:browser");
    const attachments = pendingImageAttachments;
    const draftFiles = pendingDraftFiles;
    const permissionPreset = conversationId ? undefined : activeSessionState.permissionPreset;
    const explicitAgent = explicitDelegateFor(content, selectedAgents, agentMode);
    setSubmissionId((current) => current + 1);
    try {
      const sendWithReasoningLevel = (args: [string, string[]?, MessageAttachment[]?, AgentMode?, string?]) => {
        const [message, capabilityRefs, attachments, selectedAgentMode, explicitAgent] = args;
        if (!reasoningLevels.length && !draftFiles.length && !permissionPreset) return onSend(...args);
        if (!reasoningLevels.length || (!draftFiles.length && !permissionPreset)) {
          if (!reasoningLevels.length) return onSend(message, capabilityRefs, attachments, selectedAgentMode, explicitAgent, undefined, undefined, draftFiles, permissionPreset);
          return onSend(message, capabilityRefs, attachments, selectedAgentMode, explicitAgent, reasoningLevelOverride || undefined, !reasoningLevelOverride);
        }
        return onSend(
          message,
          capabilityRefs,
          attachments,
          selectedAgentMode,
          explicitAgent,
          reasoningLevels.length ? reasoningLevelOverride || undefined : undefined,
          reasoningLevels.length ? !reasoningLevelOverride : undefined,
          draftFiles,
          permissionPreset,
        );
      };
      if (conversationId && effectiveQueueMode === "staged") {
        if (!onStage) throw new Error(t("chat.queueActionFailed"));
        await onStage(
          content,
          refs,
          attachments,
          selectedAgents.length ? agentMode : undefined,
          explicitAgent,
          reasoningLevels.length ? reasoningLevelOverride || undefined : undefined,
          reasoningLevels.length ? !reasoningLevelOverride : false,
        );
      } else if (attachments.length) {
        if (selectedAgents.length) {
          if (explicitAgent) await sendWithReasoningLevel([content, refs, attachments, agentMode, explicitAgent]);
          else await sendWithReasoningLevel([content, refs, attachments, agentMode]);
        } else await sendWithReasoningLevel([content, refs, attachments]);
      } else if (refs.length) {
        if (selectedAgents.length) {
          if (explicitAgent) await sendWithReasoningLevel([content, refs, [], agentMode, explicitAgent]);
          else await sendWithReasoningLevel([content, refs, [], agentMode]);
        } else await sendWithReasoningLevel([content, refs]);
      } else await sendWithReasoningLevel([content]);
    } catch {
      updateSessionState((current) => ({
        ...current,
        draft: current.draft || content,
        pendingImageAttachments: [...attachments, ...(current.pendingImageAttachments || [])].filter((attachment, index, all) => all.findIndex((candidate) => candidate.id === attachment.id) === index),
        pendingDraftFiles: [...draftFiles, ...(current.pendingDraftFiles || [])],
      }));
    }
  }

  async function addImageFiles(files: File[]) {
    if (archived || attachmentUploadCount > 0) return;
    // iOS may expose HEIC/HEIF photos as application/octet-stream. Treat a
    // recognized image extension as an image even when the browser MIME is generic.
    const imageFiles = files.filter((file) => file.type.startsWith("image/") || SUPPORTED_IMAGE_EXTENSIONS.test(file.name));
    const images = imageFiles.filter(isSupportedImage);
    const unsupportedImages = imageFiles.filter((file) => !isSupportedImage(file));
    const regularFiles = files.filter((file) => !imageFiles.includes(file));
    const audioVideoFiles = regularFiles.filter((file) => SUPPORTED_MEDIA_EXTENSIONS.has(`.${file.name.split(".").pop()?.toLowerCase() || ""}`));
    const supportedFiles = regularFiles.filter((file) => SUPPORTED_FILE_EXTENSIONS.has(`.${file.name.split(".").pop()?.toLowerCase() || ""}`) || audioVideoFiles.includes(file));
    const unsupported = regularFiles.filter((file) => !supportedFiles.includes(file));
    const oversizedImages = images.filter((file) => file.size > MAX_IMAGE_ATTACHMENT_BYTES);
    const oversizedFiles = supportedFiles.filter((file) => file.size > attachmentLimit(file));
    const remainingSlots = Math.max(0, 8 - pendingImageAttachments.length - pendingDraftFiles.length);
    let valid = [...images.filter((file) => file.size <= MAX_IMAGE_ATTACHMENT_BYTES), ...supportedFiles.filter((file) => file.size <= attachmentLimit(file))];
    const hasPendingMedia = pendingImageAttachments.some((attachment) => attachment.kind === "audio" || attachment.kind === "video")
      || pendingDraftFiles.some((file) => SUPPORTED_MEDIA_EXTENSIONS.has(`.${file.name.split(".").pop()?.toLowerCase() || ""}`));
    const mediaConflict = (audioVideoFiles.length > 0 || hasPendingMedia) && (valid.length + pendingImageAttachments.length + pendingDraftFiles.length > 1);
    if (mediaConflict) valid = [];
    const candidates: File[] = [];
    let totalBytes = pendingImageAttachments.reduce((total, attachment) => total + attachment.byte_size, 0)
      + pendingDraftFiles.reduce((total, file) => total + file.size, 0);
    for (const file of valid) {
      if (candidates.length >= remainingSlots) break;
      if (totalBytes + file.size > MAX_MESSAGE_ATTACHMENT_BYTES) continue;
      candidates.push(file);
      totalBytes += file.size;
    }
    const exceedsMessageLimit = candidates.length < Math.min(valid.length, remainingSlots);
    const validationErrors = [unsupportedImages.length ? t("chat.unsupportedImage", { names: fileNames(unsupportedImages) }) : null, unsupported.length ? t("chat.unsupportedAttachment", { names: fileNames(unsupported) }) : null, oversizedImages.length ? t("chat.imageTooLarge", { names: fileNames(oversizedImages) }) : null, oversizedFiles.length ? t("chat.attachmentTooLarge", { names: fileNames(oversizedFiles) }) : null, mediaConflict ? t("chat.singleMediaAttachment") : null, valid.length > remainingSlots ? t("chat.attachmentLimit") : null, exceedsMessageLimit ? t("chat.attachmentMessageLimit") : null].filter((message): message is string => Boolean(message));
    if (!candidates.length) { setAttachmentError(validationErrors.join(" ") || t("chat.selectAttachment")); return; }
    setAttachmentError(validationErrors.join(" ") || null);
    if (!conversationId) {
      updateSessionState((current) => ({ ...current, pendingDraftFiles: [...(current.pendingDraftFiles || []), ...candidates] }));
      if (imageInputRef.current) imageInputRef.current.value = "";
      return;
    }
    setAttachmentUploadCount(candidates.length);
    try {
      const outcomes = await Promise.allSettled(candidates.map((file) => isSupportedImage(file) ? api.uploadImageAttachment(conversationId, file) : api.uploadFileAttachment(conversationId, file)));
      const uploaded = outcomes.filter((outcome): outcome is PromiseFulfilledResult<MessageAttachment> => outcome.status === "fulfilled").map((outcome) => outcome.value);
      if (uploaded.length) updatePendingImageAttachments((current) => [...current, ...uploaded]);
      const rejected = outcomes.find((outcome): outcome is PromiseRejectedResult => outcome.status === "rejected");
      if (rejected) setAttachmentError([...validationErrors, (rejected.reason as Error)?.message || t("chat.unableAddAttachments")].join(" "));
    } finally {
      setAttachmentUploadCount(0);
      if (imageInputRef.current) imageInputRef.current.value = "";
    }
  }

  async function removeImageAttachment(attachment: MessageAttachment) {
    try {
      await api.deleteImageAttachment(conversationId, attachment.id);
      updatePendingImageAttachments((current) => current.filter((item) => item.id !== attachment.id));
      setAttachmentError((current) => current?.replace(t("chat.singleMediaAttachment"), "").trim() || null);
    }
    catch (error) { setAttachmentError((error as Error).message || t("chat.unableRemoveImage")); }
  }

  function removeDraftFile(file: File) {
    updateSessionState((current) => ({
      ...current,
      pendingDraftFiles: (current.pendingDraftFiles || []).filter((item) => item !== file),
    }));
  }

  function pasteImages(event: ClipboardEvent<HTMLTextAreaElement>) {
    const files = Array.from(event.clipboardData.items).filter((item) => item.kind === "file").map((item) => item.getAsFile()).filter((file): file is File => file !== null);
    if (!files.length) return;
    event.preventDefault(); void addImageFiles(files);
  }
  function completeDelegateMention(agentName: string) {
    updateDraft((current) => current.replace(/(?:^|\s)@[a-z0-9-]*$/i, (match) => `${match.startsWith(" ") ? " " : ""}@${agentName} `));
    requestAnimationFrame(() => textareaRef.current?.focus());
  }

  return <form className="composer" onSubmit={submit}>
    <div className="composer-status-row"><div className="composer-status-primary"><div className="queue-status-group"><div className="queue-status" role="status">{t("chat.queue", { count: queueCount, noun: queueCount === 1 ? t("chat.queueMessage") : t("chat.queueMessages") })}{waitingRunCount > 0 && <> · {t("chat.queuedRunsCount", { count: waitingRunCount })}</>}{pendingInterjectionCount > 0 && <> · {t("chat.pendingInterjectionsCount", { count: pendingInterjectionCount })}</>}{claimedInterjectionCount > 0 && <> · {t("chat.claimedInterjectionsCount", { count: claimedInterjectionCount })}</>}</div>{conversationId && <button
          type="button"
          className="queue-mode-toggle"
          aria-pressed={queueMode === "staged"}
          aria-label={queueModeLabel}
          title={`${queueModeLabel} · ${t("chat.queueModeHelp")}`}
          onClick={() => setQueueMode((mode) => mode === "immediate" ? "staged" : "immediate")}
        >
          {queueMode === "staged" ? <Inbox size={16} strokeWidth={1.75} aria-hidden="true" /> : <CircleArrowUp size={18} strokeWidth={1.75} aria-hidden="true" />}
        </button>}</div>{runActive && <div className="composer-run-indicator"><LoaderCircle size={16} aria-hidden="true" /><span>{t("chat.runActive")}</span></div>}</div>{conversationId && <ContextUsageIndicator conversationId={conversationId} draft={draft} conversationRevision={conversationRevision} modelSelectionKey={contextModelKey} canCompact={!archived && !runActive} compacting={compacting} onCompact={() => void onCompact()} />}</div>
    {conversationId && <ConversationQueuePanel
      key={conversationId}
      conversationId={conversationId}
      stagedDrafts={visibleDrafts ?? []}
      queuedMessages={queuedMessages}
      onSending={(id) => setOutgoingIds((ids) => [...ids, id])}
      onSendFailed={(id) => setOutgoingIds((ids) => ids.filter((item) => item !== id))}
      onChanged={onQueueChanged}
    />}
    <div className="composer-input-wrap">
      <ComposerInput draft={draft} realtimePreview={realtimeVoice.interim} realtimeActive={realtimeVoice.phase !== "idle"} archived={archived} runActive={runActive} textareaRef={textareaRef} onDraftChange={handleDraftChange} onPaste={pasteImages} onHistoryNavigate={navigateMessageHistory} delegateMentionCandidates={delegateMentionCandidates} onCompleteDelegateMention={completeDelegateMention} pendingImageAttachments={pendingImageAttachments} pendingDraftFiles={pendingDraftFiles} attachmentUploadCount={attachmentUploadCount} attachmentError={attachmentError} onRemoveImage={(attachment) => void removeImageAttachment(attachment)} onRemoveDraftFile={removeDraftFile} />
      {realtimeVoice.phase !== "idle" && <div className={`realtime-voice-status ${realtimeVoice.phase === "recording" ? "recording" : ""}`} role="status" aria-live="polite">
        {realtimeVoice.phase === "recording" ? <Mic size={15} aria-hidden="true" /> : <LoaderCircle size={15} className="icon-spin" aria-hidden="true" />}
        <span>{realtimeVoice.phase === "requesting-microphone" ? t("chat.realtimeVoiceMicrophone") : realtimeVoice.phase === "starting" ? t("chat.realtimeVoiceStarting") : realtimeVoice.phase === "stopping" ? t("chat.realtimeVoiceFinishing") : t("chat.realtimeVoiceListening")}</span>
      </div>}
      <div className="composer-controls">
        <RealtimeVoiceButton phase={realtimeVoice.phase} disabled={(!conversationId && !project) || archived || attachmentUploadCount > 0} start={realtimeVoice.start} stop={realtimeVoice.stop} />
        <ComposerCapabilities conversationId={conversationId} project={project} archived={archived} runActive={runActive} scheduled={Boolean(schedule)} scheduledSkillRef={schedule?.skill_ref} projectPolicyVersion={projectPolicyVersion} submissionId={submissionId} sessionState={activeSessionState} onSessionStateChange={updateSessionState} imageInputRef={imageInputRef} attachmentUploadCount={attachmentUploadCount} attachmentLimitReached={pendingImageAttachments.length + pendingDraftFiles.length >= 8} onImageFiles={(files) => void addImageFiles(files)} onOpenConversationAttachments={onOpenConversationAttachments} onFocusDraft={() => textareaRef.current?.focus()} />
          <ComposerActions conversationId={conversationId} profiles={profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} selectedModelCapability={selectedModelCapability} reasoningLevels={reasoningLevels} modelDefaultReasoningLevel={modelDefaultReasoningLevel} reasoningLevelOverride={reasoningLevelOverride} onReasoningLevelChange={(level) => updateSessionState((current) => ({ ...current, reasoningLevelOverride: level }))} modelSelectionDisabled={modelSelectionDisabled} onRefreshModelDirectory={onRefreshModelDirectory} onModelSelect={onModelSelect} onVisionStateChange={onVisionStateChange} runActive={runActive} cancelling={cancelling} canStop={canStop} submitDisabled={(!draft.trim() && pendingImageAttachments.length === 0 && pendingDraftFiles.length === 0) || archived || attachmentUploadCount > 0 || realtimeVoice.phase !== "idle"} onCancel={onCancel} />
      </div>
    </div>
  </form>;
}
