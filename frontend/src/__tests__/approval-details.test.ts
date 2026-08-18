import { describe, expect, it } from "vitest";
import { approvalToolActions, approvalToolDetails, approvalToolSummary } from "../approval-details";

describe("approvalToolActions", () => {
  it("uses full backend review details while preserving the compact timeline summary", () => {
    const command = "set API_KEY=[REDACTED] && " + "echo detailed-step && ".repeat(20) + "echo done";
    const actions = approvalToolActions({
      tool_summaries: [{
        index: 1,
        name: "execute",
        summary: "execute command=set API_KEY=[REDACTED] && echo detailed-step...",
        details: [{ label: "command", value: "set API_KEY=[REDACTED] && echo detailed-step..." }],
      }],
      review_summaries: [{
        index: 1,
        details: [{ label: "command", value: command }],
      }],
    });

    expect(approvalToolSummary(actions[0])).toBe("execute command=set API_KEY=[REDACTED] && echo detailed-step...");
    expect(approvalToolDetails(actions[0])).toEqual([{ label: "command", value: command }]);
  });
});
