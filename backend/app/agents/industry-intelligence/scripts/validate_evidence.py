"""Validate citation diversity for an Industry Intelligence brief."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from urllib.parse import urlsplit, urlunsplit


def canonical_url(raw_url: str) -> str:
    parsed = urlsplit(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Not an HTTP(S) URL: {raw_url}")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query, ""))


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Industry Intelligence source diversity.")
    parser.add_argument("--source", action="append", default=[], help="One cited HTTP(S) URL; repeat for each source.")
    args = parser.parse_args()

    sources: list[str] = []
    invalid: list[str] = []
    for raw_url in args.source:
        try:
            normalized = canonical_url(raw_url)
        except ValueError:
            invalid.append(raw_url)
            continue
        if normalized not in sources:
            sources.append(normalized)

    domains = Counter(urlsplit(source).netloc for source in sources)
    warnings: list[str] = []
    if len(sources) < 2:
        warnings.append("Fewer than two distinct sources were supplied.")
    if domains and max(domains.values()) == len(sources):
        warnings.append("All supplied sources are from one domain.")
    if invalid:
        warnings.append("One or more supplied sources are not valid HTTP(S) URLs.")

    print(
        json.dumps(
            {
                "sources": sources,
                "source_count": len(sources),
                "domains": dict(sorted(domains.items())),
                "invalid_sources": invalid,
                "warnings": warnings,
            },
            ensure_ascii=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
