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

  it("rejects unknown or malformed frames", () => {
    expect(parseRunEventFrame("mystery", { payload: {} })).toBeNull();
    expect(parseRunEventFrame("assistant_delta", "not-an-object")).toBeNull();
  });
});
