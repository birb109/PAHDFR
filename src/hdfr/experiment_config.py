from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "experiment_config.json"
CONFIG_FIELDS = (
    "dataset_version",
    "random_seed",
    "correlation_threshold",
    "temporal_half_life_days",
    "temporal_weight",
    "evidence_confidence_threshold",
    "content_similarity_threshold",
    "train_test_split",
)


def validate_experiment_config(config: Mapping[str, Any]) -> None:
    missing = [key for key in CONFIG_FIELDS if key not in config]
    if missing:
        raise ValueError(f"Experiment configuration is missing: {', '.join(missing)}")
    if not str(config["dataset_version"]).strip():
        raise ValueError("dataset_version must not be empty")
    seed = config["random_seed"]
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("random_seed must be an integer")
    for key in (
        "correlation_threshold",
        "evidence_confidence_threshold",
        "content_similarity_threshold",
    ):
        try:
            value = float(config[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} must be a number") from exc
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"{key} must be finite and between 0 and 1")
    try:
        half_life = float(config["temporal_half_life_days"])
        temporal_weight = float(config["temporal_weight"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Temporal configuration values must be numeric") from exc
    if not math.isfinite(half_life) or half_life <= 0:
        raise ValueError("temporal_half_life_days must be finite and greater than zero")
    if not math.isfinite(temporal_weight) or not 0 <= temporal_weight <= 0.5:
        raise ValueError("temporal_weight must be finite and between 0 and 0.5")
    if not isinstance(config["train_test_split"], dict):
        raise ValueError("train_test_split must be a JSON object")


def load_experiment_config(
    path: str | Path | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not config_path.is_absolute():
        config_path = PROJECT_ROOT / config_path
    config_path = config_path.resolve()
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not load experiment config {config_path}: {exc}") from exc
    if not isinstance(config, dict):
        raise ValueError("Experiment configuration must be a JSON object")
    config["_config_path"] = str(config_path)
    applied_overrides: dict[str, Any] = {}
    if overrides:
        for key, value in overrides.items():
            if value is not None:
                if key not in CONFIG_FIELDS:
                    raise ValueError(f"Unsupported experiment config override: {key}")
                config[key] = value
                applied_overrides[key] = value
    config["_overrides"] = applied_overrides
    validate_experiment_config(config)
    return config


def build_run_metadata(
    config: Mapping[str, Any],
    experiment_name: str,
    *,
    dataset_version: str | None = None,
    train_test_split: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "experiment_name": experiment_name,
        "run_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "configuration_path": config.get("_config_path", str(DEFAULT_CONFIG_PATH)),
        "configuration_overrides": dict(config.get("_overrides", {})),
        "dataset_version": dataset_version or config["dataset_version"],
        "random_seed": config["random_seed"],
        "random_seed_usage": (
            "Recorded from the official configuration; this run is deterministic "
            "and does not draw random values."
        ),
        "correlation_threshold": config["correlation_threshold"],
        "temporal_half_life_days": config["temporal_half_life_days"],
        "temporal_weight": config["temporal_weight"],
        "evidence_confidence_threshold": config["evidence_confidence_threshold"],
        "content_similarity_threshold": config["content_similarity_threshold"],
        "train_test_split": dict(train_test_split or config["train_test_split"]),
    }


def describe_pair_splits(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for row in rows:
        split = str(row.get("split") or "all").strip().casefold()
        counts[split] = counts.get(split, 0) + 1
    has_holdout = "test" in counts and bool({"train", "dev", "development"} & counts.keys())
    return {
        "scheme": "provided label split" if has_holdout else "no train/test holdout",
        "split_counts": counts,
        "held_out_test_available": has_holdout,
        "note": (
            "Metrics are descriptive only; no parameter selection uses these labels."
            if not has_holdout
            else "Use development labels for selection; keep test labels held out."
        ),
    }
