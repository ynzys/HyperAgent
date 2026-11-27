import type { Approval, ApprovalDecision } from "./api";
import { approvalToolActions, approvalToolDetails, approvalToolName, approvalToolSummary } from "./approval-details";
import { useI18n } from "./i18n";
import "./ApprovalCard.css";

type ApprovalCardProps = {
  approval: Approval;
  deciding: boolean;
  onDecide: (approvalId: string, decision: ApprovalDecision, fullAccessForRun?: boolean) => void;
};

export function ApprovalCard({ approval, deciding, onDecide }: ApprovalCardProps) {
  const { t } = useI18n();
  const actions = approvalToolActions(approval.action_payload);

  return <section className="approval-card" aria-label={t("chat.permissionApproval")}>
    <div className="approval-card-summary">
      <strong>{t("chat.toolApprovalRequested")}</strong>
      <ul className="approval-card-tools">
        {actions.length
          ? actions.map((action, index) => {
            const details = approvalToolDetails(action);
            return <li key={`${approvalToolName(action, t("chat.toolCall"))}-${index}`} className="approval-card-tool">
              <span className="approval-card-tool-summary">{approvalToolSummary(action, t("chat.toolCall"))}</span>
              {details.length > 0 && <dl className="approval-card-tool-details">
                {details.map((detail) => <div key={`${detail.label}-${detail.value}`} className={detail.label === "command" ? "approval-card-tool-command" : undefined}>
                  <dt>{detail.label}</dt>
                  <dd>{detail.value}</dd>
                </div>)}
              </dl>}
            </li>;
          })
          : <li className="approval-card-tool"><span className="approval-card-tool-summary">{t("chat.toolCall")}</span></li>}
      </ul>
    </div>
    <div className="approval-card-actions">
      <button type="button" onClick={() => onDecide(approval.id, "approve")} disabled={deciding}>{t("chat.approve")}</button>
      <button type="button" className="approval-full-access" onClick={() => onDecide(approval.id, "approve", true)} disabled={deciding}>{t("chat.approveAndFullAccessRun")}</button>
      <button type="button" className="approval-reject" onClick={() => onDecide(approval.id, "reject")} disabled={deciding}>{t("chat.reject")}</button>
    </div>
  </section>;
}
