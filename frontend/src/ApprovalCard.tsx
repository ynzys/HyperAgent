import type { Approval, ApprovalDecision } from "./api";

type ApprovalCardProps = {
  approval: Approval;
  deciding: boolean;
  onDecide: (approvalId: string, decision: ApprovalDecision) => void;
};

export function ApprovalCard({ approval, deciding, onDecide }: ApprovalCardProps) {
  const projectName = typeof approval.action_payload.project_name === "string" ? approval.action_payload.project_name : "Current project";
  const path = typeof approval.action_payload.path === "string" ? approval.action_payload.path : null;

  return <section className="approval-card" aria-label="Permission approval">
    <div className="approval-card-summary">
      <strong>Read access requested</strong>
      <span>{projectName}{path ? `: ${path}` : ""}</span>
    </div>
    <div className="approval-card-actions">
      <button type="button" onClick={() => onDecide(approval.id, "once")} disabled={deciding}>Allow once</button>
      <button type="button" onClick={() => onDecide(approval.id, "run")} disabled={deciding}>Allow this Run</button>
      <button type="button" onClick={() => onDecide(approval.id, "project")} disabled={deciding}>Allow this project</button>
      <button type="button" className="approval-reject" onClick={() => onDecide(approval.id, "reject")} disabled={deciding}>Reject</button>
    </div>
  </section>;
}
