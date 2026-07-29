import { describe, expect, it } from "vitest";
import { appReducer, createInitialState } from "../app-state";
import type { Conversation, Project } from "../api";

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
      treeRoot: [],
    });

    expect(reset.project).toEqual(secondProject);
    expect(reset.selectedConversationId).toBeNull();
    expect(reset.conversation).toBeNull();
    expect(reset.isLoadingConversation).toBe(false);
  });
});
