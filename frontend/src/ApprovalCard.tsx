import type { Approval, ApprovalDecision } from "./api";
import { approvalToolActions, approvalToolDetails, approvalToolName, approvalToolSummary } from "./approval-details";

type ApprovalCardProps = {
  approval: Approval;
  deciding: boolean;
  onDecide: (approvalId: string, decision: ApprovalDecision) => void;
};

export function ApprovalCard({ approval, deciding, onDecide }: ApprovalCardProps) {
  const actions = approvalToolActions(approval.action_payload);

  return <section className="approval-card" aria-label="Permission approval">
    <div className="approval-card-summary">
      <strong>Tool approval requested</strong>
      <ul className="approval-card-tools">
        {actions.length
          ? actions.map((action, index) => {
            const details = approvalToolDetails(action);
            return <li key={`${approvalToolName(action)}-${index}`} className="approval-card-tool">
              <span className="approval-card-tool-summary">{approvalToolSummary(action)}</span>
              {details.length > 0 && <dl className="approval-card-tool-details">
                {details.map((detail) => <div key={`${detail.label}-${detail.value}`}>
                  <dt>{detail.label}</dt>
                  <dd>{detail.value}</dd>
                </div>)}
              </dl>}
            </li>;
          })
          : <li className="approval-card-tool"><span className="approval-card-tool-summary">Tool call</span></li>}
      </ul>
    </div>
    <div className="approval-card-actions">
      <button type="button" onClick={() => onDecide(approval.id, "approve")} disabled={deciding}>Approve</button>
      <button type="button" className="approval-reject" onClick={() => onDecide(approval.id, "reject")} disabled={deciding}>Reject</button>
    </div>
  </section>;
}
