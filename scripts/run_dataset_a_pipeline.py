"""Run the local Dataset A benchmark through the HDFR pipeline.

This script uses the local Dataset A HTML and metadata. It does not make
requests to online archive services and does not use ground-truth labels as
inputs to Algorithms 2 or 3.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.hdfr.collection.algorithm.algorithm2_pipeline import Algorithm2Pipeline
from src.hdfr.collection.algorithm.algorithm_3 import Algorithm3Pipeline
from src.hdfr.collection.algorithm.dataset_a_loader import DatasetALoader
from src.hdfr.experiment_config import build_run_metadata, load_experiment_config


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import Dataset A and run Algorithms 2 and 3 sequentially."
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "dataset_a",
        help="Dataset A directory (default: data/dataset_a).",
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=PROJECT_ROOT / "data" / "hdfr.db",
        help="Shared HDFR SQLite database (default: data/hdfr.db).",
    )
    parser.add_argument("--config", type=Path, help="Official experiment config JSON.")
    parser.add_argument("--threshold", type=float, help="Override correlation threshold.")
    parser.add_argument("--half-life-days", type=float, help="Override temporal half-life.")
    parser.add_argument("--temporal-weight", type=float, help="Override temporal score weight.")
    parser.add_argument(
        "--minimum-evidence-confidence",
        type=float,
        help="Override Algorithm 3 evidence-confidence threshold.",
    )
    parser.add_argument("--cluster-strategy", choices=["contradiction_aware", "connected_components"],
                        default="contradiction_aware")
    return parser.parse_args()


def _summarize_result(result: Any) -> dict[str, Any]:
    return {
        "algorithm2_run_id": result.metadata.get("algorithm2_run_id"),
        "algorithm3_run_id": result.metadata.get("algorithm3_run_id"),
        "artifacts": result.metadata.get("artifact_count", 0),
        "observations": result.metadata.get("observation_count", 0),
        "clusters": result.metadata.get("cluster_count", 0),
        "timelines": len(result.timelines),
        "unresolved_claims": len(result.unresolved_claims),
        "validation_records": len(result.validation_report),
        "errors": result.errors,
    }


def main() -> int:
    args = _parse_args()
    config = load_experiment_config(
        args.config,
        overrides={
            "correlation_threshold": args.threshold,
            "temporal_half_life_days": args.half_life_days,
            "temporal_weight": args.temporal_weight,
            "evidence_confidence_threshold": args.minimum_evidence_confidence,
        },
    )
    database_path = args.database.resolve()
    dataset_dir = args.dataset_dir.resolve()

    imported = DatasetALoader(dataset_dir, database_path).import_dataset()
    artifact_ids = [str(row["artifact_id"]) for row in imported["artifacts"]]

    algorithm2 = Algorithm2Pipeline(database_path)
    annotations, extraction_errors = algorithm2.extract_entity_annotations(artifact_ids)
    algorithm2_run = algorithm2.run(
        annotations,
        threshold=float(config["correlation_threshold"]),
        half_life_days=float(config["temporal_half_life_days"]),
        temporal_weight=float(config["temporal_weight"]),
        cluster_strategy=args.cluster_strategy,
    )

    algorithm3 = Algorithm3Pipeline(database_path)
    reconstruction = algorithm3.run(
        algorithm2_run.run_id,
        minimum_evidence_confidence=float(config["evidence_confidence_threshold"]),
    )

    report = {
        **build_run_metadata(
            config,
            "Dataset A Algorithm 2/3 Pipeline",
            train_test_split={
                "scheme": "not_applicable",
                "description": "Operational pipeline run; no labeled training or held-out test split is used.",
            },
        ),
        "dataset": str(dataset_dir),
        "database": str(database_path),
        "dataset_a_artifacts_imported": imported["collected_count"],
        "algorithm2": {
            "run_id": algorithm2_run.run_id,
            "artifacts": algorithm2_run.artifact_count,
            "observations": algorithm2_run.observation_count,
            "clusters": len(algorithm2_run.result.clusters),
            "pair_evidence": len(algorithm2_run.result.pair_evidence),
            "extraction_errors": extraction_errors,
            "correlation_errors": algorithm2_run.result.errors,
        },
        "algorithm3": _summarize_result(reconstruction),
        "configuration": {
            "algorithm2_threshold": config["correlation_threshold"],
            "algorithm2_half_life_days": config["temporal_half_life_days"],
            "algorithm2_temporal_weight": config["temporal_weight"],
            "algorithm2_cluster_strategy": args.cluster_strategy,
            "algorithm3_minimum_evidence_confidence": config["evidence_confidence_threshold"],
            "content_similarity_threshold": config["content_similarity_threshold"],
        },
        "parameter_application": {
            "correlation_threshold": "Applied to Algorithm 2.",
            "temporal_half_life_days": "Used to calculate temporal compatibility; temporal_weight=0 removes its effect on the pair score.",
            "temporal_weight": "Applied to Algorithm 2's temporal score component.",
            "evidence_confidence_threshold": "Applied to Algorithm 3.",
            "content_similarity_threshold": "Reserved for the content-change detector; this pipeline run does not invoke that detector.",
        },
        "random_seed_applied_to_algorithm_run": False,
        "ground_truth_used_as_input": False,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
