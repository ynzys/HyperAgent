import pytest

from app.compaction_quality import assess_compaction_summary


@pytest.mark.parametrize(
    ("summary", "status", "issue"),
    [
        ("Discussed the migration plan and its validation steps.", "valid", None),
        ("Previous conversation was too long to summarize.", "degraded", "model_reported_unavailable"),
        ("I was unable to summarize the retained context.", "degraded", "model_reported_unavailable"),
        ("I cannot summarize the previous conversation.", "degraded", "model_reported_unavailable"),
        ("I could not summarize the previous conversation.", "degraded", "model_reported_unavailable"),
        ("I am not able to summarize the previous context.", "degraded", "model_reported_unavailable"),
        ("The system failed to produce a summary.", "degraded", "model_reported_unavailable"),
        ("Failed to create a summary of the conversation.", "degraded", "model_reported_unavailable"),
        ("", "failed", "missing_summary"),
        ("...", "failed", "missing_meaningful_content"),
    ],
)
def test_assess_compaction_summary_preserves_the_raw_summary_and_classifies_only_definitive_failures(summary, status, issue):
    assessment = assess_compaction_summary(summary)

    assert assessment.status == status
    assert assessment.issue == issue
    assert assessment.summary == summary.strip()


@pytest.mark.parametrize(
    ("summary",),
    [
        # A normal summary that merely mentions the word "unable" or "summary" in
        # passing must not be classified as degraded (regression for the old
        # DOTALL `.{0,80}` pattern that matched across unrelated text).
        ("The team was unable to agree on priorities; the meeting summary is attached.",),
        ("We discussed the inability to ship, but summarized the outcome.",),
        ("Users reported that they were unable to proceed; summary of findings follows.",),
        ("Context is compacted. Full history retained.",),
        ("Earlier attempt failed to produce results, then we summarized the findings.",),
    ],
)
def test_assess_compaction_summary_does_not_overreach_into_ordinary_summaries(summary):
    assessment = assess_compaction_summary(summary)

    assert assessment.status == "valid"
    assert assessment.issue is None
