import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApprovalCard } from "../ApprovalCard";

describe("ApprovalCard", () => {
  it("sends the selected scope for a pending project read approval", () => {
    const onDecide = vi.fn();
    render(<ApprovalCard
      deciding={false}
      onDecide={onDecide}
      approval={{
        id: "approval-1",
        run_id: "run-1",
        status: "pending",
        action_kind: "workspace.read.project-access",
        action_payload: { project_name: "Demo", path: "C:/workspace/demo" },
        requested_at: "2026-08-04T00:00:00Z",
      }}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Allow this project" }));
    expect(onDecide).toHaveBeenCalledWith("approval-1", "project");
  });
});
