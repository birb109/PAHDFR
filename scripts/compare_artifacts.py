"""Compare two stored Algorithm 1 artifacts and persist a change record."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.hdfr.collection.algorithm.content_change import ContentChangeDetector


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_a", help="Earlier/left Algorithm 1 artifact ID")
    parser.add_argument("artifact_b", help="Later/right Algorithm 1 artifact ID")
    parser.add_argument("--database", type=Path, default=PROJECT_ROOT / "data" / "hdfr.db")
    parser.add_argument("--similarity-threshold", type=float, default=0.92)
    args = parser.parse_args()
    result = ContentChangeDetector(args.database).compare_artifacts(
        args.artifact_a, args.artifact_b,
        similarity_threshold=args.similarity_threshold,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
