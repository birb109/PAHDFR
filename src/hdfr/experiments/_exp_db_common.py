from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path


def load_algorithm(root):
    root = str(Path(root).resolve())
    if root not in sys.path:
        sys.path.insert(0, root)

    from src.hdfr.collection.algorithm.algorithm_2 import (
        EntityObservation,
        Provenance,
        correlate_archived_entities,
    )
    return EntityObservation, Provenance, correlate_archived_entities


def read_labels(path):
    path = Path(path)
    if not path.exists():
        return [], {}

    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return [], {}

    headers = set(rows[0])

    def choose(candidates):
        return next((x for x in candidates if x in headers), None)

    col_a = choose(("artifact_id_a", "artifact_id_1", "artifact_a"))
    col_b = choose(("artifact_id_b", "artifact_id_2", "artifact_b"))
    col_y = choose(("same_entity", "label", "match_label", "is_match"))

    if not all((col_a, col_b, col_y)):
        return [], {
            "status": "unsupported_label_schema",
            "columns": sorted(headers),
        }

    result = []
    for row in rows:
        raw = str(row.get(col_y) or "").strip().casefold()

        if raw in {"1", "true", "yes", "same", "match", "positive"}:
            label = "same"
        elif raw in {"0", "false", "no", "different", "non_match", "non-match", "negative"}:
            label = "different"
        else:
            continue

        a = str(row.get(col_a) or "").strip()
        b = str(row.get(col_b) or "").strip()

        if a and b and a != b:
            result.append({
                "artifact_id_a": a,
                "artifact_id_b": b,
                "label": label,
            })

    return result, {"status": "loaded", "count": len(result)}


def load_saved(database, run_id):
    db_path = Path(database).resolve()
    con = sqlite3.connect(
        f"file:{db_path.as_posix()}?mode=ro",
        uri=True
    )
    con.row_factory = sqlite3.Row

    try:
        run = con.execute(
            """
            SELECT run_id, threshold, half_life_days,
                   artifact_count, observation_count
            FROM algorithm2_runs
            WHERE run_id = ?
            """,
            (run_id,)
        ).fetchone()

        if run is None:
            raise ValueError(f"Algorithm 2 run not found: {run_id}")

        artifacts = {
            row["artifact_id"]: dict(row)
            for row in con.execute("SELECT * FROM artifacts")
        }

        observations = [
            dict(row)
            for row in con.execute(
                """
                SELECT observation_id, artifact_id, entity_type,
                       attributes_json, event_time, event_time_end,
                       extraction_confidence
                FROM algorithm2_observations
                WHERE run_id = ?
                ORDER BY observation_id
                """,
                (run_id,)
            )
        ]

        pair_rows = [
            dict(row)
            for row in con.execute(
                """
                SELECT observation_a, observation_b, score,
                       decision, evidence_json
                FROM algorithm2_pair_evidence
                WHERE run_id = ?
                """,
                (run_id,)
            )
        ]

        return dict(run), artifacts, observations, pair_rows

    finally:
        con.close()


def make_observations(rows, artifacts, EntityObservation, Provenance):
    result = []
    obs_to_artifact = {}

    def clean_time(value):
        if value is None or not str(value).strip():
            return None
        parsed = parse_datetime(value)
        return parsed

    for row in rows:
        aid = str(row.get("artifact_id") or "").strip()
        artifact = artifacts.get(aid)

        if not aid or not artifact:
            continue

        # Parse attributes into a mapping.
        try:
            attrs = json.loads(row.get("attributes_json") or "{}")
        except (ValueError, TypeError, json.JSONDecodeError):
            attrs = {}

        if not isinstance(attrs, dict):
            attrs = {}

        # Algorithm 2 requires these four provenance fields.
        archive_service = str(artifact.get("source") or "").strip()
        original_url = str(artifact.get("source_uri") or "").strip()
        capture_uri = str(artifact.get("archive_uri") or "").strip()

        if not all((archive_service, original_url, capture_uri, aid)):
            continue

        # Normalize confidence and reject invalid values.
        try:
            confidence = float(row.get("extraction_confidence"))
        except (TypeError, ValueError):
            confidence = 1.0

        if not 0.0 <= confidence <= 1.0:
            continue

        # Empty or malformed timestamps become None.
        capture_timestamp = clean_time(artifact.get("capture_time"))
        event_time = clean_time(row.get("event_time"))
        event_time_end = clean_time(row.get("event_time_end"))

        if event_time and event_time_end and event_time_end < event_time:
            event_time_end = None

        try:
            provenance = Provenance(
                archive_service,
                original_url,
                capture_uri,
                capture_timestamp,
                aid,
                artifact.get("content_hash"),
            )

            observation = EntityObservation(
                str(row.get("observation_id") or "").strip(),
                str(row.get("entity_type") or "unknown").strip(),
                attrs,
                provenance,
                event_time,
                event_time_end,
                confidence,
            )

            result.append(observation)
            obs_to_artifact[observation.observation_id] = aid

        except (TypeError, ValueError, AttributeError):
            continue

    return result, obs_to_artifact


def cluster_pairs(result, obs_to_artifact):
    artifact_clusters = {}

    for index, cluster in enumerate(result.clusters):
        for observation_id in cluster:
            aid = obs_to_artifact.get(observation_id)
            if aid:
                artifact_clusters.setdefault(aid, set()).add(index)

    pairs = set()
    ids = sorted(artifact_clusters)

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if artifact_clusters[a] & artifact_clusters[b]:
                pairs.add(tuple(sorted((a, b))))

    return pairs


def pair_metrics(labels, predicted):
    truth = {
        tuple(sorted((r["artifact_id_a"], r["artifact_id_b"]))):
            r["label"] == "same"
        for r in labels
    }

    tp = sum(value and pair in predicted for pair, value in truth.items())
    fp = sum((not value) and pair in predicted for pair, value in truth.items())
    fn = sum(value and pair not in predicted for pair, value in truth.items())
    tn = sum((not value) and pair not in predicted for pair, value in truth.items())

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    return {
        "n_labeled_pairs": len(truth),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def decision_counts(result):
    counts = {"correlate": 0, "review": 0, "non_match": 0}
    for row in result.pair_evidence:
        decision = row.get("decision")
        if decision in counts:
            counts[decision] += 1
    return counts


def evaluate(observations, obs_to_artifact, correlate, threshold, half_life,
             temporal_weight=0.15, cluster_strategy="contradiction_aware"):
    result = correlate(
        observations,
        threshold=float(threshold),
        half_life_days=float(half_life),
        temporal_weight=float(temporal_weight),
        cluster_strategy=cluster_strategy,
    )

    pairs = cluster_pairs(result, obs_to_artifact)
    counts = decision_counts(result)

    return {
        "result": result,
        "pairs": pairs,
        "cluster_count": len(result.clusters),
        "candidate_pair_count": len(result.pair_evidence),
        "correlate_count": counts["correlate"],
        "review_count": counts["review"],
        "non_match_count": counts["non_match"],
        "error_count": len(result.errors),
    }


def label_compatibility(labels, artifact_ids):
    if not labels:
        return False, "No usable artifact-pair labels."

    referenced = {
        x
        for row in labels
        for x in (row["artifact_id_a"], row["artifact_id_b"])
    }
    overlap = referenced & artifact_ids

    if not overlap:
        return False, (
            "Ground-truth artifact IDs do not overlap with the selected "
            "Algorithm 2 run. Pairwise P/R/F1 are not computed."
        )

    if not referenced.issubset(artifact_ids):
        return False, (
            f"Only {len(overlap)}/{len(referenced)} labeled artifact IDs "
            "exist in this Algorithm 2 run. Pairwise metrics are withheld."
        )

    return True, "All labeled artifact IDs are present."


def write_csv(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fields = list(dict.fromkeys(
        key for row in rows for key in row
    )) or ["status", "reason"]

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def stable_rank(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def parse_datetime(value):
    if isinstance(value, datetime):
        parsed = value
    elif value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    else:
        return None

    return parsed.replace(
        tzinfo=parsed.tzinfo or timezone.utc
    ).astimezone(timezone.utc)

