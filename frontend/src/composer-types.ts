import type { AgentMode, MessageAttachment } from "./api";

export type ComposerSessionState = {
  draft: string;
  selectedMcpRefs: string[];
  selectedAgent?: string | null;
  selectedAgents?: string[];
  agentMode?: AgentMode;
  webSearchEnabled?: boolean;
  webResearchEnabled?: boolean;
  pendingImageAttachments?: MessageAttachment[];
  reasoningLevelOverride?: string;
};

export type ComposerSessionUpdater = (updater: (current: ComposerSessionState) => ComposerSessionState) => void;
