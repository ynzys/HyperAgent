"""Read one value from the canonical product.config.json file."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def load_product() -> dict[str, Any]:
    document = json.loads((ROOT / "product.config.json").read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise SystemExit("product.config.json must contain an object")
    return document


def value_at(document: dict[str, Any], path: str) -> Any:
    value: Any = document
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise SystemExit(f"Unknown product config path: {path}")
        value = value[part]
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    args = parser.parse_args()
    value = value_at(load_product(), args.path)
    if isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    else:
        print(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
