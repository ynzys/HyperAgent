import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApprovalCard } from "../ApprovalCard";

describe("ApprovalCard", () => {
  it("approves a pending native tool interrupt", () => {
    const onDecide = vi.fn();
    render(<ApprovalCard
      deciding={false}
      onDecide={onDecide}
      approval={{
        id: "approval-1",
        run_id: "run-1",
        status: "pending",
        action_kind: "deepagents.tool-interrupt",
        action_payload: { tools: [{ name: "read_file", args: { file_path: "/README.md" } }] },
        requested_at: "2026-08-04T00:00:00Z",
      }}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecide).toHaveBeenCalledWith("approval-1", "approve");
  });
});
