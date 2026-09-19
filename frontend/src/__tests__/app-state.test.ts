import { describe, expect, it } from "vitest";
import { appReducer, createInitialState, previewWorkspaceKey } from "../app-state";
import type { Conversation, ModelCapability, ModelCatalog, Project } from "../api";

const firstProject: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/first",
  display_name: "First",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const secondProject: Project = {
  ...firstProject,
  id: "project-2",
  canonical_path: "C:/workspace/second",
  display_name: "Second",
};

const conversation: Conversation = {
  id: "conversation-1",
  project_id: firstProject.id,
  title: "Chat",
  lifecycle_state: "active",
  updated_at: "2026-07-29T00:00:00Z",
};

describe("appReducer", () => {
  it("upserts one model capability without replacing other profile catalogs", () => {
    const savedCapability: ModelCapability = { model_id: "model-1", context_window: 32768, vision_input: true, source: "manual", vision_state: "supported" };
    const otherCatalog: ModelCatalog = {
      base_url: "https://other.example.test/v1",
      models: ["other-model"],
      capabilities: [{ model_id: "other-model", context_window: null, vision_input: false, source: "provider", vision_state: "unsupported" }],
    };
    const next = appReducer({
      ...createInitialState(),
      catalogs: {
        "profile-1": { base_url: "https://models.example.test/v1", models: ["model-1"], capabilities: [{ ...savedCapability, vision_input: false }] },
        "profile-2": otherCatalog,
      },
    }, {
      type: "UPSERT_MODEL_CAPABILITY",
      profileId: "profile-1",
      baseUrl: "https://models.example.test/v1",
      capability: savedCapability,
    });

    expect(next.catalogs["profile-1"].capabilities).toEqual([savedCapability]);
    expect(next.catalogs["profile-2"]).toEqual(otherCatalog);
  });

  it("tracks an active Run and clears its cancelling state once it completes", () => {
    const active = appReducer(createInitialState(), {
      type: "MARK_CONVERSATION_RUN",
      conversationId: conversation.id,
      active: true,
      runId: "run-1",
    });
    const cancelling = { ...active, cancellingRunIds: new Set(["run-1"]) };
    const complete = appReducer(cancelling, {
      type: "MARK_CONVERSATION_RUN",
      conversationId: conversation.id,
      active: false,
      runId: "run-1",
    });

    expect(active.activeRunIdsByConversation).toEqual({ [conversation.id]: "run-1" });
    expect(complete.runningConversationIds.has(conversation.id)).toBe(false);
    expect(complete.activeRunIdsByConversation[conversation.id]).toBeUndefined();
    expect(complete.cancellingRunIds.has("run-1")).toBe(false);
  });

  it("keeps cached conversation lists scoped by Project and lifecycle state", () => {
    const initial = { ...createInitialState(), project: firstProject, conversationListState: "active" as const };
    const first = appReducer(initial, {
      type: "SET_PROJECT_CONVERSATIONS",
      projectId: firstProject.id,
      stateFilter: "active",
      items: [conversation],
    });
    const archived = { ...conversation, lifecycle_state: "archived" as const };
    const next = appReducer(first, {
      type: "SET_PROJECT_CONVERSATIONS",
      projectId: secondProject.id,
      stateFilter: "archived",
      items: [archived],
    });

    expect(next.conversations).toEqual([conversation]);
    expect(next.conversationLists[firstProject.id]?.active).toEqual([conversation]);
    expect(next.conversationLists[secondProject.id]?.archived).toEqual([archived]);
  });

  it("clears selected chat state when activating another project", () => {
    const selected = {
      ...createInitialState(),
      project: firstProject,
      selectedConversationId: conversation.id,
      isLoadingConversation: true,
      conversation: {
        conversation,
        messages: [],
        runs: [],
        approvals: [],
        artifacts: [],
      },
    };
    const reset = appReducer(selected, {
      type: "RESET_WORKSPACE",
      project: secondProject,
      conversations: [],
    });

    expect(reset.project).toEqual(secondProject);
    expect(reset.selectedConversationId).toBeNull();
    expect(reset.conversation).toBeNull();
    expect(reset.isLoadingConversation).toBe(false);
  });

  it("keeps the project fallback and chat preview visibility in separate workspaces", () => {
    const projectWorkspaceKey = previewWorkspaceKey(firstProject.id, null)!;
    const chatWorkspaceKey = previewWorkspaceKey(firstProject.id, conversation.id)!;
    const projectOpen = appReducer({ ...createInitialState(), project: firstProject }, {
      type: "SET_PREVIEW_OPEN",
      workspaceKey: projectWorkspaceKey,
      value: true,
    });
    const chatClosed = appReducer(projectOpen, {
      type: "SET_PREVIEW_OPEN",
      workspaceKey: chatWorkspaceKey,
      value: false,
    });
    const second = appReducer(chatClosed, {
      type: "RESET_WORKSPACE",
      project: secondProject,
      conversations: [],
    });
    const firstAgain = appReducer(second, {
      type: "RESET_WORKSPACE",
      project: firstProject,
      conversations: [],
    });

    expect(second.previewOpenByWorkspace[projectWorkspaceKey]).toBe(true);
    expect(second.previewOpenByWorkspace[chatWorkspaceKey]).toBe(false);
    expect(firstAgain.previewOpenByWorkspace[projectWorkspaceKey]).toBe(true);
    expect(firstAgain.previewOpenByWorkspace[chatWorkspaceKey]).toBe(false);
  });
});
