"""Evaluate a predeclared Algorithm 2 threshold/half-life grid.

By default this derives all artifact pairs from Dataset A's verified,
artifact-to-entity ground-truth file. It is a sensitivity analysis, not a
test-set optimizer: provide development labels only, and report every grid
cell. An optional pair-label file must have artifact_id_1, artifact_id_2, and
same_entity columns; rows explicitly marked ambiguous are excluded.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import itertools
import json
from pathlib import Path
import sys
from typing import Any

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
    parser.add_argument("--labels", type=Path,
                        default=PROJECT_ROOT / "data" / "dataset_a" / "ground_truth" / "entity_labels.csv",
                        help="Default is artifact-to-entity labels; pair labels must use artifact_id_1/artifact_id_2/same_entity.")
    parser.add_argument("--thresholds", type=float, nargs="+", default=[0.30, 0.50, 0.72, 0.85])
    parser.add_argument("--half-lives", type=float, nargs="+", default=[365, 1825, 3650, 7300])
    parser.add_argument("--temporal-weight", type=float, default=0.15)
    parser.add_argument("--cluster-strategies", nargs="+", choices=["contradiction_aware", "connected_components"],
                        default=["contradiction_aware", "connected_components"])
    parser.add_argument("--protocol-role", choices=["development", "exploratory"], default="exploratory",
                        help="Defaults to exploratory because no held-out split is implied by this script.")
    return parser.parse_args()


def _parse_bool(value: Any) -> bool:
    normalized = str(value).strip().casefold()
    if normalized in {"true", "1", "yes", "same"}: return True
    if normalized in {"false", "0", "no", "different"}: return False
    raise ValueError(f"Unsupported same_entity label: {value!r}")


def _load_truth(path: Path) -> tuple[dict[str, str], list[dict[str, Any]], str, int]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError(f"Ground-truth file is empty: {path}")
    fields = set(rows[0])
    if {"artifact_id", "true_entity_id"} <= fields:
        truth: dict[str, str] = {}
        for row in rows:
            if (row.get("annotation_status") or "verified").strip().casefold() not in {"verified", "adjudicated", "gold"}:
                continue
            artifact_id = row["artifact_id"].strip()
            entity_id = row["true_entity_id"].strip()
            if artifact_id and entity_id:
                truth[artifact_id] = entity_id
        labels = [
            {"artifact_id_1": a, "artifact_id_2": b, "same_entity": entity_a == entity_b}
            for (a, entity_a), (b, entity_b) in itertools.combinations(sorted(truth.items()), 2)
        ]
        return truth, labels, "artifact_to_entity_labels_expanded_to_pairs", 0
    required = {"artifact_id_1", "artifact_id_2", "same_entity"}
    if not required <= fields:
        raise ValueError(f"Labels must have artifact_id/true_entity_id or {sorted(required)} columns")
    labels, excluded = [], 0
    for row in rows:
        if (row.get("match_type") or "").strip().casefold() == "ambiguous" or \
           (row.get("annotation_status") or "").strip().casefold() == "ambiguous":
            excluded += 1
            continue
        labels.append({"artifact_id_1": row["artifact_id_1"].strip(),
                       "artifact_id_2": row["artifact_id_2"].strip(),
                       "same_entity": _parse_bool(row["same_entity"])})
    return {}, labels, "adjudicated_pair_labels", excluded


def _metrics(labels: list[dict[str, Any]], artifact_observations: dict[str, set[str]],
             cluster_by_observation: dict[str, int], captures: dict[str, datetime],
             transition_pairs: dict[str, set[tuple[str, str]]]) -> dict[str, Any]:
    counts = {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "unresolved": 0}
    gap_buckets = {"under_1_year": {key: 0 for key in counts},
                   "1_to_5_years": {key: 0 for key in counts},
                   "over_5_years": {key: 0 for key in counts}}
    transition_counts = {kind: {key: 0 for key in counts} for kind in transition_pairs}
    for row in labels:
        left, right = row["artifact_id_1"], row["artifact_id_2"]
        ids_left, ids_right = artifact_observations.get(left, set()), artifact_observations.get(right, set())
        if not ids_left or not ids_right:
            counts["unresolved"] += 1
            continue
        predicted = any(
            a in cluster_by_observation
            and b in cluster_by_observation
            and cluster_by_observation[a] == cluster_by_observation[b]
            for a in ids_left for b in ids_right
        )
        truth = bool(row["same_entity"])
        category = "tp" if predicted and truth else "fp" if predicted else "fn" if truth else "tn"
        counts[category] += 1
        pair_key = tuple(sorted((left, right)))
        for kind, pairs in transition_pairs.items():
            if pair_key in pairs:
                transition_counts[kind][category] += 1
        if left in captures and right in captures:
            days = abs((captures[left] - captures[right]).total_seconds()) / 86400
            bucket = "under_1_year" if days < 365 else "1_to_5_years" if days < 1825 else "over_5_years"
            gap_buckets[bucket][category] += 1
    precision = counts["tp"] / (counts["tp"] + counts["fp"]) if counts["tp"] + counts["fp"] else 0.0
    recall = counts["tp"] / (counts["tp"] + counts["fn"]) if counts["tp"] + counts["fn"] else 0.0
    return {**counts, "precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0,
            "by_capture_gap": gap_buckets, "by_identity_transition": transition_counts}


def main() -> int:
    args = _args()
    dataset_dir, database = args.dataset_dir.resolve(), args.database.resolve()
    imported = DatasetALoader(dataset_dir, database).import_dataset()
    pipeline = Algorithm2Pipeline(database)
    artifact_ids = [str(row["artifact_id"]) for row in imported["artifacts"]]
    annotations, extraction_errors = pipeline.extract_entity_annotations(artifact_ids)
    observations, observation_artifact, annotation_errors = pipeline.build_observations(annotations)
    artifact_observations: dict[str, set[str]] = {}
    for observation_id, artifact_id in observation_artifact.items():
        artifact_observations.setdefault(artifact_id, set()).add(observation_id)
    truth_by_artifact, labels, label_source, ambiguous_excluded = _load_truth(args.labels.resolve())
    labeled_artifacts = {row[key] for row in labels for key in ("artifact_id_1", "artifact_id_2")}
    missing_artifacts = sorted(labeled_artifacts - set(artifact_ids))
    if missing_artifacts:
        raise ValueError(f"Ground truth references artifacts not in Dataset A: {missing_artifacts[:10]}")
    artifact_by_id = {str(row["artifact_id"]): row for row in imported["artifacts"]}
    captures = {}
    for artifact_id, artifact in artifact_by_id.items():
        try:
            captures[artifact_id] = datetime.fromisoformat(str(artifact.get("capture_time", "")).replace("Z", "+00:00"))
        except ValueError:
            pass
    transition_pairs: dict[str, set[tuple[str, str]]] = {"rename": set(), "domain_change": set()}
    event_path = dataset_dir / "ground_truth" / "events.csv"
    if truth_by_artifact and event_path.is_file():
        with event_path.open(encoding="utf-8-sig", newline="") as stream:
            events = list(csv.DictReader(stream))
        for event in events:
            kind = str(event.get("event_type", "")).casefold()
            entity_id = str(event.get("entity_id", ""))
            if kind not in transition_pairs or not entity_id:
                continue
            try:
                event_time = datetime.fromisoformat(str(event["event_date"]).replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            before = [artifact_id for artifact_id, true_id in truth_by_artifact.items()
                      if true_id == entity_id and artifact_id in captures and captures[artifact_id] < event_time]
            after = [artifact_id for artifact_id, true_id in truth_by_artifact.items()
                     if true_id == entity_id and artifact_id in captures and captures[artifact_id] >= event_time]
            transition_pairs[kind].update(tuple(sorted((left, right))) for left in before for right in after)
    grid_results = []
    for threshold in args.thresholds:
        for half_life in args.half_lives:
            for strategy in args.cluster_strategies:
                result = correlate_archived_entities(
                    observations, threshold=threshold, half_life_days=half_life,
                    temporal_weight=args.temporal_weight, cluster_strategy=strategy,
                )
                cluster_by_observation = {
                    observation_id: index
                    for index, cluster in enumerate(result.clusters)
                    for observation_id in cluster
                }
                grid_results.append({
                    "threshold": threshold, "half_life_days": half_life,
                    "temporal_weight": args.temporal_weight, "cluster_strategy": strategy,
                    "metrics": _metrics(labels, artifact_observations, cluster_by_observation,
                                        captures, transition_pairs),
                    "review_pair_count": sum(pair["decision"] == "review" for pair in result.pair_evidence),
                    "candidate_pair_count": len(result.pair_evidence),
                    "cluster_count": len(result.clusters),
                    "bridge_rejections": sum(pair.get("cluster_decision") == "rejected_bridge" for pair in result.pair_evidence),
                })
    print(json.dumps({
        "dataset": str(dataset_dir), "labels": str(args.labels.resolve()),
        "label_source": label_source, "protocol_role": args.protocol_role,
        "warning": "Sensitivity analysis reports the full grid; do not select parameters using held-out test labels.",
        "label_count": len(labels), "ambiguous_labels_excluded": ambiguous_excluded,
        "labeled_entities": len(set(truth_by_artifact.values())),
        "rename_transition_pair_count": len(transition_pairs["rename"]),
        "domain_change_transition_pair_count": len(transition_pairs["domain_change"]),
        "observation_count": len(observations), "extraction_errors": extraction_errors,
        "annotation_errors": annotation_errors, "grid_results": grid_results,
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
