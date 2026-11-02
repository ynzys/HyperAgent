from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import quote


_MODEL_SCOPE_PREFIX = "profile:v1:"
_SCOPE_SAFE = "~()*!.'-"


def model_scope_key(profile_id: str, model_id: str) -> str:
    return f"{_MODEL_SCOPE_PREFIX}{quote(profile_id, safe=_SCOPE_SAFE)}:{quote(model_id, safe=_SCOPE_SAFE)}"


def effective_model_scope_keys(
    profile_models: Iterable[tuple[str, Iterable[str]]],
    allowed_models: Iterable[str],
) -> set[str]:
    """Return only configured profile/model pairs that were explicitly granted."""

    allowed = {str(value) for value in allowed_models}
    result: set[str] = set()
    for profile_id, model_ids in profile_models:
        for model_id in model_ids:
            scope = model_scope_key(profile_id, model_id)
            if scope in allowed:
                result.add(scope)
    return result
