"""Run a predeclared Algorithm 2 parameter grid against development pair labels.

This script does not choose an operating point. Use development labels only;
keep held-out test annotations out of this analysis and report the full grid.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.hdfr.collection.algorithm.algorithm2_pipeline import Algorithm2Pipeline
from src.hdfr.collection.algorithm.algorithm_2 import correlate_archived_entities
from src.hdfr.collection.algorithm.dataset_a_loader import DatasetALoader


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=PROJECT_ROOT / "data" / "dataset_a")
    parser.add_argument("--database", type=Path, default=PROJECT_ROOT / "data" / "hdfr.db")
    parser.add_argument("--labels", type=Path, required=True,
                        help="Pair-level development labels CSV; do not supply held-out test labels.")
    parser.add_argument("--thresholds", type=float, nargs="+", default=[0.30, 0.50, 0.72, 0.85])
    parser.add_argument("--half-lives", type=float, nargs="+", default=[365, 1825, 3650, 7300])
    parser.add_argument("--temporal-weight", type=float, default=0.15)
    return parser.parse_args()


def _bool(value: str) -> bool:
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes", "same"}: return True
    if normalized in {"false", "0", "no", "different"}: return False
    raise ValueError(f"Unsupported same_entity label: {value!r}")


def _metrics(labels: list[dict[str, object]], artifact_observations: dict[str, list[str]],
             cluster_by_observation: dict[str, int]) -> dict[str, float | int]:
    tp = fp = fn = tn = unresolved = 0
    for row in labels:
        left, right = str(row["artifact_id_1"]), str(row["artifact_id_2"])
        left_ids, right_ids = artifact_observations.get(left, []), artifact_observations.get(right, [])
        if not left_ids or not right_ids:
            unresolved += 1
            continue
        prediction = any(cluster_by_observation.get(a) == cluster_by_observation.get(b)
                         for a in left_ids for b in right_ids)
        truth = bool(row["same_entity"])
        if prediction and truth: tp += 1
        elif prediction and not truth: fp += 1
        elif not prediction and truth: fn += 1
        else: tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "unresolved_labels": unresolved,
            "precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0}


def main() -> int:
    args = _args()
    dataset_dir, database = args.dataset_dir.resolve(), args.database.resolve()
    imported = DatasetALoader(dataset_dir, database).import_dataset()
    pipeline = Algorithm2Pipeline(database)
    artifact_ids = [str(row["artifact_id"]) for row in imported["artifacts"]]
    annotations, extraction_errors = pipeline.extract_entity_annotations(artifact_ids)
    observations, observation_artifact, annotation_errors = pipeline.build_observations(annotations)
    artifact_observations: dict[str, list[str]] = {}
    for observation_id, artifact_id in observation_artifact.items():
        artifact_observations.setdefault(artifact_id, []).append(observation_id)
    with args.labels.open(encoding="utf-8-sig", newline="") as stream:
        labels = [{**row, "same_entity": _bool(row["same_entity"])} for row in csv.DictReader(stream)]
    results = []
    for threshold in args.thresholds:
        for half_life in args.half_lives:
            correlation = correlate_archived_entities(
                observations, threshold=threshold, half_life_days=half_life,
                temporal_weight=args.temporal_weight,
                cluster_strategy="contradiction_aware",
            )
            cluster_by_observation = {
                observation_id: cluster_index
                for cluster_index, cluster in enumerate(correlation.clusters)
                for observation_id in cluster
            }
            results.append({
                "threshold": threshold, "half_life_days": half_life,
                "temporal_weight": args.temporal_weight,
                "metrics": _metrics(labels, artifact_observations, cluster_by_observation),
                "review_pair_count": sum(row["decision"] == "review" for row in correlation.pair_evidence),
                "candidate_pair_count": len(correlation.pair_evidence),
                "cluster_count": len(correlation.clusters),
            })
    print(json.dumps({
        "dataset": str(dataset_dir), "labels": str(args.labels),
        "label_role": "development sensitivity analysis only",
        "test_parameter_selection": "not performed; do not select settings from held-out test results",
        "label_count": len(labels), "observation_count": len(observations),
        "extraction_errors": extraction_errors, "annotation_errors": annotation_errors,
        "grid_results": results,
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
