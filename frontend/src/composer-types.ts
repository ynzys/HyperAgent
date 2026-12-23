import type { AgentMode, MessageAttachment, ProjectPermissionPreset } from "./api";

export type ComposerSessionState = {
  draft: string;
  selectedMcpRefs: string[];
  selectedToolRefs?: string[];
  pendingDraftFiles?: File[];
  selectedAgent?: string | null;
  selectedAgents?: string[];
  agentMode?: AgentMode;
  webSearchEnabled?: boolean;
  webResearchEnabled?: boolean;
  browserUseEnabled?: boolean;
  pendingImageAttachments?: MessageAttachment[];
  reasoningLevelOverride?: string;
  permissionPreset?: ProjectPermissionPreset;
  scheduleCapabilityKey?: string;
};

export type ComposerSessionUpdater = (updater: (current: ComposerSessionState) => ComposerSessionState) => void;
