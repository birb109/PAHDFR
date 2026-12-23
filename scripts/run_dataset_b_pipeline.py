"""Run the local Dataset B archive collection through Algorithms 2 and 3."""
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
from src.hdfr.collection.algorithm.dataset_b_loader import DatasetBLoader
from src.hdfr.experiment_config import build_run_metadata, load_experiment_config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import Dataset B and run HDFR Algorithms 2 and 3.")
    parser.add_argument("--dataset-dir", type=Path, default=PROJECT_ROOT / "data" / "dataset_b")
    parser.add_argument("--database", type=Path, default=PROJECT_ROOT / "data" / "hdfr.db")
    parser.add_argument("--config", type=Path, help="Official experiment config JSON.")
    parser.add_argument("--threshold", type=float, help="Override correlation threshold.")
    parser.add_argument("--half-life-days", type=float, help="Override temporal half-life.")
    parser.add_argument("--minimum-evidence-confidence", type=float)
    parser.add_argument("--temporal-weight", type=float)
    parser.add_argument("--cluster-strategy", choices=["contradiction_aware", "connected_components"], default="contradiction_aware")
    return parser.parse_args()


def summarize(result: Any) -> dict[str, Any]:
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
    args = parse_args()
    config = load_experiment_config(
        args.config,
        overrides={
            "correlation_threshold": args.threshold,
            "temporal_half_life_days": args.half_life_days,
            "evidence_confidence_threshold": args.minimum_evidence_confidence,
            "temporal_weight": args.temporal_weight,
        },
    )
    database = args.database.resolve()
    dataset_dir = args.dataset_dir.resolve()
    imported = DatasetBLoader(dataset_dir, database).import_dataset()
    artifact_ids = [str(row["artifact_id"]) for row in imported["artifacts"]]

    algorithm2 = Algorithm2Pipeline(database)
    annotations, extraction_errors = algorithm2.extract_entity_annotations(artifact_ids)
    result2 = algorithm2.run(
        annotations,
        threshold=float(config["correlation_threshold"]),
        half_life_days=float(config["temporal_half_life_days"]),
        temporal_weight=float(config["temporal_weight"]),
        cluster_strategy=args.cluster_strategy,
    )
    result3 = Algorithm3Pipeline(database).run(
        result2.run_id,
        minimum_evidence_confidence=float(config["evidence_confidence_threshold"]),
    )
    report = {
        **build_run_metadata(
            config,
            "Dataset B Algorithm 2/3 Pipeline",
            dataset_version="Dataset B local snapshot (unversioned)",
            train_test_split={
                "scheme": "not_applicable",
                "description": "Operational pipeline run; no labeled training or held-out test split is used.",
            },
        ),
        "dataset": str(dataset_dir),
        "database": str(database),
        "dataset_b_artifacts_imported": imported["collected_count"],
        "manifest_hash_mismatch_count": len(imported.get("integrity_warnings", [])),
        "manifest_hash_mismatch_examples": imported.get("integrity_warnings", [])[:10],
        "algorithm2": {
            "run_id": result2.run_id,
            "artifacts": result2.artifact_count,
            "observations": result2.observation_count,
            "clusters": len(result2.result.clusters),
            "pair_evidence": len(result2.result.pair_evidence),
            "extraction_errors": extraction_errors,
            "correlation_errors": result2.result.errors,
        },
        "algorithm3": summarize(result3),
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
        "note": "Ground-truth CSV files are reserved for evaluation, not algorithm input.",
    }
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
