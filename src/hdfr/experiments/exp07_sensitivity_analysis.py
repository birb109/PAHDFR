from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.hdfr.experiment_config import (
    build_run_metadata,
    describe_pair_splits,
    load_experiment_config,
)


def number(row: dict[str, Any], key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def truthy(value: Any) -> bool:
    return str(value or "").strip().casefold() in {"1", "true", "yes"}


def evaluate(rows, score_fn, threshold):
    tp = fp = fn = tn = 0
    for row in rows:
        truth = str(row["ground_truth"]).strip().casefold() == "same"
        predicted = score_fn(row) >= threshold
        if truth and predicted:
            tp += 1
        elif not truth and predicted:
            fp += 1
        elif truth and not predicted:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "n_pairs": len(rows),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def run(
    predictions_path: str | Path = "results/exp03/exp03_pair_predictions.csv",
    output_dir: str | Path = "results/exp07",
    config_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    config = load_experiment_config(config_path)
    with Path(predictions_path).open(encoding="utf-8-sig", newline="") as handle:
        rows = [
            row for row in csv.DictReader(handle)
            if row.get("split") == "all"
            and row.get("ground_truth") in {"same", "different"}
        ]
    if not rows:
        raise ValueError("EXP03 predictions contain no labeled 'all' split rows.")

    base_threshold = float(config["correlation_threshold"])
    base_half_life = float(config["temporal_half_life_days"])
    temporal_weight = float(config["temporal_weight"])
    thresholds = sorted({
        round(max(0.0, base_threshold - 0.10), 4),
        round(max(0.0, base_threshold - 0.05), 4),
        round(base_threshold, 4),
        round(min(1.0, base_threshold + 0.05), 4),
        round(min(1.0, base_threshold + 0.10), 4),
    })
    half_lives = sorted({
        round(max(1.0, base_half_life / 3), 4),
        round(max(1.0, base_half_life / 1.5), 4),
        round(base_half_life, 4),
        round(base_half_life * 2, 4),
        round(base_half_life * 4, 4),
    })

    output = []
    for threshold in thresholds:
        metrics = evaluate(
            rows, lambda row: number(row, "proposed_score"), threshold
        )
        output.append({
            "parameter": "correlation_threshold",
            "value": threshold,
            "method": "Proposed HDFR",
            "status": "sensitivity_only_no_test_split",
            "official_correlation_threshold": base_threshold,
            "official_temporal_half_life_days": base_half_life,
            "official_temporal_weight": temporal_weight,
            **metrics,
        })

    for half_life in half_lives:
        def temporal_score(row):
            identity = number(row, "identity_score")
            if temporal_weight == 0 or not truthy(row.get("temporal_available")):
                return identity
            distance = max(0.0, number(row, "capture_distance_days"))
            compatibility = math.exp(-math.log(2) * distance / half_life)
            return (1.0 - temporal_weight) * identity + temporal_weight * compatibility

        metrics = evaluate(rows, temporal_score, base_threshold)
        output.append({
            "parameter": "temporal_half_life_days",
            "value": half_life,
            "method": "Temporal-aware",
            "status": "computed_from_exp03_cached_features",
            "official_correlation_threshold": base_threshold,
            "official_temporal_half_life_days": base_half_life,
            "official_temporal_weight": temporal_weight,
            **metrics,
        })

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "exp07_sensitivity_metrics.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)

    summary = {
        "status": "completed_from_exp03_cached_features",
        **build_run_metadata(
            config,
            "EXP07 Sensitivity Analysis",
            train_test_split=describe_pair_splits(rows),
        ),
        "n_pairs": len(rows),
        "configurations": len(output),
        "correlation_threshold_sensitivity_values": thresholds,
        "temporal_half_life_sensitivity_days": half_lives,
        "test_set_used_for_parameter_selection": False,
        "temporal_interpretation": (
            "Half-life changes temporal compatibility, but temporal_weight=0 "
            "excludes that feature from the decision score. Therefore changing "
            "half-life must not change similarity or predictions under the "
            "official configuration."
        ),
        "methodology": (
            "The pair-label input contains only split=all; no development/test "
            "holdout exists. These results are descriptive sensitivity checks, "
            "not held-out performance or parameter-selection evidence."
        ),
    }
    (out / "exp07_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--predictions",
        default="results/exp03/exp03_pair_predictions.csv",
    )
    parser.add_argument("--out", default="results/exp07")
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    results = run(args.predictions, args.out, args.config)
    print(f"EXP07 completed: {len(results)} sensitivity configurations")
    for row in results:
        print(
            row["parameter"],
            row["value"],
            "F1=",
            round(row["f1"], 4),
        )


if __name__ == "__main__":
    main()
