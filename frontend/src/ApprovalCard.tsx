import type { Approval, ApprovalDecision } from "./api";

type ApprovalCardProps = {
  approval: Approval;
  deciding: boolean;
  onDecide: (approvalId: string, decision: ApprovalDecision) => void;
};

export function ApprovalCard({ approval, deciding, onDecide }: ApprovalCardProps) {
  const actions = Array.isArray(approval.action_payload.tools) ? approval.action_payload.tools : [approval.action_payload.tool];
  const names = actions
    .map((action) => action && typeof action === "object" && typeof action.name === "string" ? action.name : null)
    .filter((name): name is string => Boolean(name));
  const toolLabel = names.length ? names.join(", ") : "Tool call";

  return <section className="approval-card" aria-label="Permission approval">
    <div className="approval-card-summary">
      <strong>Tool approval requested</strong>
      <span>{toolLabel}</span>
    </div>
    <div className="approval-card-actions">
      <button type="button" onClick={() => onDecide(approval.id, "approve")} disabled={deciding}>Approve</button>
      <button type="button" className="approval-reject" onClick={() => onDecide(approval.id, "reject")} disabled={deciding}>Reject</button>
    </div>
  </section>;
}
