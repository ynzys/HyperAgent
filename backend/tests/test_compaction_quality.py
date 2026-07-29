import pytest

from app.compaction_quality import assess_compaction_summary


@pytest.mark.parametrize(
    ("summary", "status", "issue"),
    [
        ("Discussed the migration plan and its validation steps.", "valid", None),
        ("Previous conversation was too long to summarize.", "degraded", "model_reported_unavailable"),
        ("I was unable to summarize the retained context.", "degraded", "model_reported_unavailable"),
        ("", "failed", "missing_summary"),
        ("...", "failed", "missing_meaningful_content"),
    ],
)
def test_assess_compaction_summary_preserves_the_raw_summary_and_classifies_only_definitive_failures(summary, status, issue):
    assessment = assess_compaction_summary(summary)

    assert assessment.status == status
    assert assessment.issue == issue
    assert assessment.summary == summary.strip()
