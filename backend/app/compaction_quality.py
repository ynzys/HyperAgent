"""Classify checkpoint summaries without discarding the model's original text."""

from dataclasses import dataclass
import re
from typing import Literal


SummaryStatus = Literal["valid", "degraded", "failed"]


@dataclass(frozen=True)
class SummaryAssessment:
    """The persisted diagnostic state for one context-compaction summary."""

    status: SummaryStatus
    issue: str | None
    summary: str


_UNAVAILABLE_SUMMARY_PATTERNS = (
    re.compile(
        r"\b(?:the|previous)?\s*(?:conversation|context|history)\s+(?:is|was)\s+too\s+long\s+to\s+summari[sz]e\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:unable|cannot|can't|could not|not able to)\s+(?:to\s+)?summari[sz]e\b", re.IGNORECASE),
    re.compile(r"\bfailed\s+to\s+(?:(?:produce|create|generate|write|make)\s+(?:a\s+)?summ(?:ary|ari[sz]e)|summari[sz]e)\b", re.IGNORECASE),
    re.compile(r"^\s*(?:no\s+summary(?:\s+available)?|(?:conversation\s+)?summary\s+unavailable|n/?a|not\s+available)\s*[.!]?\s*$", re.IGNORECASE),
)

_NON_SUMMARY_RESPONSES = frozenset({"none", "unknown", "unavailable", "error", "failed"})


def assess_compaction_summary(summary: str | None) -> SummaryAssessment:
    """Classify definitive unavailable outputs while keeping ordinary summaries untouched."""

    normalized = (summary or "").strip()
    if not normalized:
        return SummaryAssessment(status="failed", issue="missing_summary", summary="")
    if not any(character.isalnum() for character in normalized):
        return SummaryAssessment(status="failed", issue="missing_meaningful_content", summary=normalized)
    if any(pattern.search(normalized) for pattern in _UNAVAILABLE_SUMMARY_PATTERNS):
        return SummaryAssessment(status="degraded", issue="model_reported_unavailable", summary=normalized)
    if normalized.casefold().rstrip(".") in _NON_SUMMARY_RESPONSES:
        return SummaryAssessment(status="degraded", issue="summary_not_meaningful", summary=normalized)
    return SummaryAssessment(status="valid", issue=None, summary=normalized)
