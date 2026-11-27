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
        action_payload: {
          tools: [
            { name: "read_file", args: { file_path: "/图片展示.html", limit: 200, offset: 100 } },
            { name: "read_file", args: { file_path: "/图片展示.html", limit: 200, offset: 300 } },
          ],
        },
        requested_at: "2026-08-04T00:00:00Z",
      }}
    />);

    expect(screen.getByText("read_file path=/图片展示.html offset=100 limit=200")).toBeInTheDocument();
    expect(screen.getByText("read_file path=/图片展示.html offset=300 limit=200")).toBeInTheDocument();
    expect(screen.getAllByText("path")).toHaveLength(2);
    expect(screen.getAllByText("offset")).toHaveLength(2);
    expect(screen.getByText("300")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecide).toHaveBeenCalledWith("approval-1", "approve");
  });

  it("approves and enables full access for the remainder of the Run", () => {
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

    fireEvent.click(screen.getByRole("button", { name: "Approve with full access for this Run" }));

    expect(onDecide).toHaveBeenCalledWith("approval-1", "approve", true);
  });
});
