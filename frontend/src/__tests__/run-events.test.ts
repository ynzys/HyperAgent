import { describe, expect, it } from "vitest";
import { SIDE_EFFECT_RUN_EVENT_KINDS, parseRunEventFrame } from "../run-events";

describe("parseRunEventFrame", () => {
  it("parses sequenced assistant delta frames from the Runtime SSE payload", () => {
    expect(parseRunEventFrame("assistant_delta", {
      kind: "assistant_delta",
      sequence: 7,
      payload: { text: "hello" },
    })).toEqual({
      kind: "assistant_delta",
      sequence: 7,
      payload: { text: "hello" },
    });
  });

  it("parses persisted user interjection frames", () => {
    expect(parseRunEventFrame("user.interjection", {
      kind: "user.interjection",
      sequence: 8,
      payload: { message_ids: ["queued-message-1"] },
    })).toEqual({
      kind: "user.interjection",
      sequence: 8,
      payload: { message_ids: ["queued-message-1"] },
    });
  });

  it("normalizes the terminal end frame", () => {
    expect(parseRunEventFrame("end", {})).toEqual({ kind: "end", sequence: null, payload: {} });
  });

  it("accepts the stable side-effect event taxonomy", () => {
    expect(SIDE_EFFECT_RUN_EVENT_KINDS).toEqual([
      "tool.started",
      "tool.completed",
      "tool.failed",
      "approval_required",
      "approval_resolved",
      "vision_input_rejected",
    ]);
    expect(parseRunEventFrame("tool.completed", {
      kind: "tool.completed",
      sequence: 9,
      payload: { tool_id: "workspace.read" },
    })).toEqual({
      kind: "tool.completed",
      sequence: 9,
      payload: { tool_id: "workspace.read" },
    });
  });

  it("accepts Skill load audit events", () => {
    expect(parseRunEventFrame("skill.loaded", {
      kind: "skill.loaded",
      sequence: 10,
      payload: { version: "skill_event.v1", name: "release-notes", scope: "project" },
    })).toEqual({
      kind: "skill.loaded",
      sequence: 10,
      payload: { version: "skill_event.v1", name: "release-notes", scope: "project" },
    });
  });

  it("accepts a visible image-input fallback event", () => {
    expect(parseRunEventFrame("vision_input_rejected", {
      kind: "vision_input_rejected",
      sequence: 11,
      payload: { code: "vision_input_rejected", message: "Continued with text-only image details." },
    })).toEqual({
      kind: "vision_input_rejected",
      sequence: 11,
      payload: { code: "vision_input_rejected", message: "Continued with text-only image details." },
    });
  });

  it("accepts compacted assistant segment frames", () => {
    expect(parseRunEventFrame("assistant.segment", {
      kind: "assistant.segment",
      sequence: 12,
      payload: { text: "concatenated reply", compacted: true },
    })).toEqual({
      kind: "assistant.segment",
      sequence: 12,
      payload: { text: "concatenated reply", compacted: true },
    });
  });

  it("rejects unknown or malformed frames", () => {
    expect(parseRunEventFrame("mystery", { payload: {} })).toBeNull();
    expect(parseRunEventFrame("assistant_delta", "not-an-object")).toBeNull();
  });
});
