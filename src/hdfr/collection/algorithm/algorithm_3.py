from __future__ import annotations

"""Algorithm 3: Provenance-Aware Temporal Reconstruction and Evidence Validation.

Algorithm 3 reads preserved artifacts from Algorithm 1 and entity observations /
clusters from Algorithm 2. It reconstructs candidate event timelines while
keeping event time separate from archive capture and collection timestamps.

The module reads Algorithm 1 and Algorithm 2 records without changing them and
stores its own versioned reconstruction results in Algorithm 3 tables.
"""

from dataclasses import dataclass, field
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Mapping
from urllib.parse import urlparse
from uuid import uuid4
from src.hdfr.storage import ArtifactStorage
from src.hdfr.provenance import record_activity, record_agent, record_entity


ALGORITHM_VERSION = "1.0.0"


@dataclass
class ReconstructionResult:
    """Results produced by one Algorithm 3 reconstruction run."""
    algorithm2_run_id: str
    timelines: list[dict[str, Any]] = field(default_factory=list)
    unresolved_claims: list[dict[str, Any]] = field(default_factory=list)
    validation_report: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


# General helpers

def _parse_datetime(value: Any) -> datetime | None:
    """Parse ISO timestamps and common Wayback timestamp formats as UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if len(raw) == 14 and raw.isdigit():
            parsed = datetime.strptime(raw, "%Y%m%d%H%M%S")
        elif len(raw) == 8 and raw.isdigit():
            parsed = datetime.strptime(raw, "%Y%m%d")
        else:
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            parsed = datetime.fromisoformat(raw)
    else:
        raise TypeError("timestamp must be a datetime, string, or None")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat().replace("+00:00", "Z")

def _json_object(value: Any) -> dict[str, Any]:
    """Decode a JSON object without allowing malformed data to stop a run."""
    if isinstance(value, Mapping):
        return dict(value)
    if not value:
        return {}
    try:
        decoded = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return dict(decoded) if isinstance(decoded, Mapping) else {}

def _sha256_file(path_value: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path_value).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _safe_confidence(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(score) or not 0.0 <= score <= 1.0:
        return None
    return score

def _event_description(attributes: Mapping[str, Any]) -> str:
    """Use an explicit descriptive attribute when one was annotated."""
    preferred_keys = (
        "event_description", "description", "event", "title", "action"
    )
    for key in preferred_keys:
        value = attributes.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    name = attributes.get("name")
    if name is not None and str(name).strip():
        return f"Observation of {str(name).strip()}"
    return "Entity observation in an archived artifact"


def _normalized_event_description(value: str) -> str:
    return " ".join(str(value).casefold().split())

# Artifact provenance and integrity validation

def validate_artifact(artifact: Mapping[str, Any]) -> dict[str, Any]:
    """Validate provenance fields and verify the stored content hash if possible.

    A missing payload or hash is reported as unavailable, not as a successful
    integrity check. The function never changes the artifact record.
    """
    artifact_id = str(artifact.get("artifact_id") or "")
    required_fields = ("artifact_id", "source", "source_uri", "archive_uri")
    missing_fields = [
        name for name in required_fields
        if not str(artifact.get(name) or "").strip()
    ]
    stored_hash = str(artifact.get("content_hash") or "").strip().lower()
    source_hash = str(artifact.get("source_content_hash") or "").strip().lower()
    storage_path = artifact.get("storage_path")
    integrity_status = "unavailable"
    calculated_hash = None
    integrity_message = None
    if stored_hash and storage_path:
        path = Path(str(storage_path))
        if path.is_file():
            try:
                calculated_hash = _sha256_file(path)
                if calculated_hash == stored_hash:
                    integrity_status = "verified"
                else:
                    integrity_status = "mismatch"
                    integrity_message = "Stored content hash does not match the payload"
            except OSError as exc:
                integrity_status = "error"
                integrity_message = str(exc)
        else:
            integrity_status = "missing_payload"
            integrity_message = f"Stored payload does not exist: {path}"
    elif not stored_hash:
        integrity_message = "No content hash is recorded"
    else:
        integrity_message = "No storage path is recorded"
    if source_hash and stored_hash and source_hash != stored_hash and not integrity_message:
        integrity_message = (
            "Local payload matches its stored hash, but differs from the source manifest hash"
        )
    return {
        "artifact_id": artifact_id,
        "valid_provenance": len(missing_fields) == 0,
        "missing_fields": missing_fields,
        "integrity_status": integrity_status,
        "integrity_meaning": "byte-level match against the recorded local hash; this does not establish source authenticity or factual correctness",
        "authenticity_status": "not_assessed_by_hash_validation",
        "reliability_status": "not_assessed_by_hash_validation",
        "source_hash_status": (
            "matches_local_payload"
            if source_hash and source_hash == stored_hash
            else "differs_from_local_payload"
            if source_hash and stored_hash
            else "not_recorded"
        ),
        "source_content_hash": source_hash or None,
        "stored_hash": stored_hash or None,
        "calculated_hash": calculated_hash,
        "message": integrity_message,
    }


# Evidence confidence


def calculate_event_confidence(
    artifacts: Iterable[Mapping[str, Any]],
    validations: Iterable[Mapping[str, Any]],
    *,
    source_reliability: Mapping[str, float] | None = None,
    weights: Mapping[str, float] | None = None,
) -> float:
    """Calculate a transparent heuristic confidence score in [0, 1].

    Components:
    - source reliability
    - provenance metadata completeness
    - content integrity
    - event-time corroboration

    Missing event time is treated as unavailable evidence, not as
    neutral temporal corroboration.

    This score is a heuristic, not a calibrated probability.
    """
    artifact_rows = list(artifacts)
    validation_rows = list(validations)

    if not artifact_rows:
        return 0.0

    source_reliability = dict(source_reliability or {})

    component_weights = {
        "source": 0.25,
        "metadata": 0.25,
        "integrity": 0.25,
        "temporal": 0.25,
    }

    if weights:
        component_weights.update(weights)

    for name, weight in component_weights.items():
        try:
            numeric_weight = float(weight)
        except (TypeError, ValueError):
            raise ValueError(
                f"Invalid confidence weight for {name!r}"
            )

        if not math.isfinite(numeric_weight) or numeric_weight < 0:
            raise ValueError(
                f"Confidence weight for {name!r} must be non-negative"
            )

        component_weights[name] = numeric_weight

    total_weight = sum(component_weights.values())

    if total_weight <= 0:
        raise ValueError(
            "At least one confidence weight must be positive"
        )

    source_scores = []
    metadata_scores = []
    integrity_scores = []
    event_dates = []

    validation_by_id = {
        str(item.get("artifact_id")): item
        for item in validation_rows
    }

    # These fields describe provenance and artifact traceability.
    # Publication time and event time are optional temporal evidence,
    # so their absence must not reduce provenance completeness.
    metadata_fields = (
        "source",
        "source_uri",
        "archive_uri",
        "capture_time",
        "content_hash",
        "storage_path",
    )

    for artifact in artifact_rows:
        source_name = str(artifact.get("source") or "")

        source_score = _safe_confidence(
            source_reliability.get(source_name, 0.5)
        )

        source_scores.append(
            0.5 if source_score is None else source_score
        )

        present = sum(
            1
            for field_name in metadata_fields
            if str(artifact.get(field_name) or "").strip()
        )

        metadata_scores.append(
            present / len(metadata_fields)
        )

        validation = validation_by_id.get(
            str(artifact.get("artifact_id")),
            {},
        )

        integrity_status = validation.get("integrity_status")

        if integrity_status == "verified":
            integrity_scores.append(1.0)
        elif integrity_status == "mismatch":
            integrity_scores.append(0.0)
        else:
            integrity_scores.append(0.5)

        parsed_event = _parse_datetime(
            artifact.get("event_time")
        )

        if parsed_event is not None:
            event_dates.append(parsed_event.date().isoformat())

    source_component = (
        sum(source_scores) / len(source_scores)
    )

    metadata_component = (
        sum(metadata_scores) / len(metadata_scores)
    )

    integrity_component = (
        sum(integrity_scores) / len(integrity_scores)
    )

    # Temporal corroboration is only assessed when event-time
    # evidence is available for every artifact in the group.
    if len(artifact_rows) <= 1:
        temporal_component = 0.5
    elif len(event_dates) != len(artifact_rows):
        temporal_component = None
    elif len(set(event_dates)) == 1:
        temporal_component = 1.0
    else:
        temporal_component = 0.0

    components = {
        "source": source_component,
        "metadata": metadata_component,
        "integrity": integrity_component,
    }

    effective_weight = sum(
        component_weights[name]
        for name in components
    )

    weighted_sum = sum(
        components[name] * component_weights[name]
        for name in components
    )

    # Exclude temporal evidence from the denominator when unavailable.
    if temporal_component is not None:
        weighted_sum += (
            temporal_component * component_weights["temporal"]
        )
        effective_weight += component_weights["temporal"]

    if effective_weight <= 0:
        return 0.0

    return round(weighted_sum / effective_weight, 4)

# Core temporal reconstruction

def reconstruct_historical_timeline(
    artifacts: Iterable[Mapping[str, Any]],
    observations: Iterable[Mapping[str, Any]],
    cluster_members: Iterable[Mapping[str, Any]],
    *,
    algorithm2_run_id: str,
    minimum_evidence_confidence: float = 0.5,
    source_reliability: Mapping[str, float] | None = None,
    confidence_weights: Mapping[str, float] | None = None,
) -> ReconstructionResult:
    """Reconstruct candidate timelines from Algorithm 1/2 records.

    `artifacts` are rows from the Algorithm 1 `artifacts` table.
    `observations` are rows from `algorithm2_observations` for one run.
    `cluster_members` are rows from `algorithm2_cluster_members` for one run.
    Event dates are taken only from explicit event_time fields. Capture,
    publication, and collection times are retained as separate metadata.
    """
    if not math.isfinite(minimum_evidence_confidence) or not 0 <= minimum_evidence_confidence <= 1:
        raise ValueError("minimum_evidence_confidence must be between 0 and 1")
    result = ReconstructionResult(algorithm2_run_id=str(algorithm2_run_id))
    artifact_by_id: dict[str, dict[str, Any]] = {}
    for row in artifacts:
        artifact_id = str(row.get("artifact_id") or "").strip()
        if not artifact_id:
            result.errors.append({"record": "artifact", "error": "artifact_id is missing"})
            continue
        if artifact_id in artifact_by_id:
            result.errors.append({"record": artifact_id, "error": "duplicate artifact_id; later row skipped"})
            continue
        artifact_by_id[artifact_id] = dict(row)
    observation_by_id: dict[str, dict[str, Any]] = {}
    for row in observations:
        observation_id = str(row.get("observation_id") or "").strip()
        if not observation_id:
            result.errors.append({"record": "observation", "error": "observation_id is missing"})
            continue
        if observation_id in observation_by_id:
            result.errors.append({"record": observation_id, "error": "duplicate observation_id; later row skipped"})
            continue
        observation_by_id[observation_id] = dict(row)
    cluster_to_observations: dict[str, list[str]] = {}
    observation_cluster: dict[str, str] = {}
    for row in cluster_members:
        cluster_id = str(row.get("cluster_id") or "").strip()
        observation_id = str(row.get("observation_id") or "").strip()
        artifact_id = str(row.get("artifact_id") or "").strip()
        if not cluster_id or not observation_id:
            result.errors.append({"record": "cluster_member", "error": "cluster_id or observation_id is missing"})
            continue
        if observation_id not in observation_by_id:
            result.errors.append({"record": observation_id, "error": "cluster references an unknown observation"})
            continue
        if observation_id in observation_cluster and observation_cluster[observation_id] != cluster_id:
            result.errors.append({"record": observation_id, "error": "observation belongs to multiple clusters; first cluster retained"})
            continue
        observation_cluster[observation_id] = cluster_id
        cluster_to_observations.setdefault(cluster_id, [])
        if observation_id not in cluster_to_observations[cluster_id]:
            cluster_to_observations[cluster_id].append(observation_id)
        observation_by_id[observation_id]["artifact_id"] = artifact_id or observation_by_id[observation_id].get("artifact_id")
    timeline_by_cluster: dict[str, list[dict[str, Any]]] = {}
    observation_timeline_by_cluster: dict[str, list[dict[str, Any]]] = {}
    unresolved_by_cluster: dict[str, list[dict[str, Any]]] = {}
    for cluster_id, observation_ids in cluster_to_observations.items():
        candidate_events: dict[tuple[str, str], dict[str, Any]] = {}
        for observation_id in observation_ids:
            observation = observation_by_id[observation_id]
            artifact_id = str(observation.get("artifact_id") or "")
            artifact = artifact_by_id.get(artifact_id)
            if artifact is None:
                result.errors.append({
                    "record": observation_id,
                    "error": f"referenced Algorithm 1 artifact not found: {artifact_id}",
                })
                continue
            attributes = _json_object(observation.get("attributes_json"))
            event_time_value = observation.get("event_time")
            if event_time_value in (None, ""):
                event_time_value = artifact.get("event_time")
            event_time_end_value = observation.get("event_time_end")
            try:
                event_start = _parse_datetime(event_time_value)
                event_end = _parse_datetime(event_time_end_value)

                capture_time = _parse_datetime(
                    artifact.get("capture_time")
                )

                publication_time_value = (
                    attributes.get("publication_time")
                    or artifact.get("publication_time")
                )
                publication_time = _parse_datetime(
                    publication_time_value
                )

                modification_time_value = (
                    attributes.get("modification_time")
                    or artifact.get("modification_time")
                )
                modification_time = _parse_datetime(
                    modification_time_value
                )

                collection_time = _parse_datetime(
                    artifact.get("collection_time")
                )
            except (TypeError, ValueError, OverflowError) as exc:
                result.errors.append({
                    "record": observation_id,
                    "error": f"invalid timestamp: {exc}",
                })

                event_start = None
                event_end = None

                capture_time = _parse_datetime(
                    artifact.get("capture_time")
                )

                publication_time = _parse_datetime(
                    attributes.get("publication_time")
                    or artifact.get("publication_time")
                )

                modification_time = _parse_datetime(
                    attributes.get("modification_time")
                    or artifact.get("modification_time")
                )

                collection_time = _parse_datetime(
                    artifact.get("collection_time")
                )
            if event_start is not None and event_end is not None and event_end < event_start:
                result.errors.append({"record": observation_id, "error": "event_time_end precedes event_time"})
                event_start = None
                event_end = None
            description = _event_description(attributes)

            validation = validate_artifact(artifact)
            result.validation_report.append(validation)

            # Preserve every historical observation separately from event time.
            observation_record = {
                "observation_id": observation_id,
                "artifact_id": artifact_id,
                "entity_type": observation.get("entity_type"),
                "entity_name": attributes.get("name"),
                "description": description,
                "capture_time": _iso(capture_time),
                "publication_time": _iso(publication_time),
                "modification_time": _iso(modification_time),
                "collection_time": _iso(collection_time),
                "source_collection_time": _iso(_parse_datetime(
                    artifact.get("source_collection_time")
                )),
                "event_time": _iso(_parse_datetime(
                    event_time_value
                )),
                "temporal_basis": "event_time" if event_start is not None else "event_time_unknown",
                "integrity_status": validation["integrity_status"],
                "extraction_confidence": _safe_confidence(
                    observation.get("extraction_confidence")
                ),
                "provenance": {
                    "source": artifact.get("source"),
                    "source_uri": artifact.get("source_uri"),
                    "archive_uri": artifact.get("archive_uri"),
                    "content_hash": artifact.get("content_hash"),
                },
            }

            observation_timeline_by_cluster.setdefault(
                cluster_id, []
            ).append(observation_record)
            extraction_confidence = _safe_confidence(observation.get("extraction_confidence"))
            artifact_confidence = _safe_confidence(artifact.get("evidence_confidence"))
            base_confidence = extraction_confidence
            if base_confidence is None: base_confidence = artifact_confidence
            if event_start is None:
                claim = {
                    "claim_id": f"{cluster_id}:{observation_id}",
                    "entity_cluster_id": cluster_id,
                    "observation_id": observation_id,
                    "artifact_id": artifact_id,
                    "event_description": description,
                    "event_time": None,
                    "event_time_end": _iso(event_end),
                    "temporal_status": "event_time_unknown",
                    "evidence_status": "event_time_unknown",
                    "reason": (
                        "No explicit event date is available. Archive capture, "
                        "publication, and collection timestamps were not substituted."
                    ),
                    "capture_time": _iso(capture_time),
                    "publication_time": _iso(publication_time),
                    "modification_time": _iso(modification_time),
                    "collection_time": _iso(collection_time),
                    "source_collection_time": _iso(_parse_datetime(
                        artifact.get("source_collection_time")
                    )),
                    "evidence_confidence": base_confidence,
                    "provenance": {
                        "source": artifact.get("source"),
                        "source_uri": artifact.get("source_uri"),
                        "archive_uri": artifact.get("archive_uri"),
                        "content_hash": artifact.get("content_hash"),
                    },
                }
                unresolved_by_cluster.setdefault(cluster_id, []).append(claim)
                continue
            event_key = (event_start.isoformat(), description.casefold())
            if event_key not in candidate_events:
                candidate_events[event_key] = {
                    "event_id": f"{cluster_id}:event-{len(candidate_events) + 1}",
                    "entity_cluster_id": cluster_id,
                    "event_description": description,
                    "event_time": _iso(event_start),
                    "event_time_end": _iso(event_end),
                    "temporal_status": "supported_by_evidence",
                    "evidence_status": "supported_by_evidence",
                    "supporting_artifacts": [],
                    "supporting_observations": [],
                    "_artifact_rows": [],
                    "_base_confidences": [],
                }
            event = candidate_events[event_key]
            if artifact_id not in event["supporting_artifacts"]:
                event["supporting_artifacts"].append(artifact_id)
                event["_artifact_rows"].append(artifact)
            event["supporting_observations"].append(observation_id)
            if base_confidence is not None:
                event["_base_confidences"].append(base_confidence)
            if event_end is not None:
                existing_end = _parse_datetime(event.get("event_time_end"))
                if existing_end is None or event_end > existing_end:
                    event["event_time_end"] = _iso(event_end)
        descriptions_to_dates: dict[str, set[str]] = {}
        for candidate in candidate_events.values():
            descriptions_to_dates.setdefault(
                _normalized_event_description(candidate["event_description"]), set()
            ).add(str(candidate["event_time"]))
        conflicting_descriptions = {
            description for description, dates in descriptions_to_dates.items()
            if len(dates) > 1
        }
        for event in candidate_events.values():
            if _normalized_event_description(event["event_description"]) in conflicting_descriptions:
                event["temporal_status"] = "conflicting_evidence"
                event["evidence_status"] = "conflicting_evidence"
                event["review_reason"] = (
                    "Supporting observations provide different event dates "
                    "for the same event description"
                )
            event_artifacts = event.pop("_artifact_rows")
            base_confidences = event.pop("_base_confidences")
            validations = [
                item for item in result.validation_report
                if item.get("artifact_id") in event["supporting_artifacts"]
            ]
            confidence = calculate_event_confidence(
                event_artifacts,
                validations,
                source_reliability=source_reliability,
                weights=confidence_weights,
            )
            if base_confidences:
                confidence = round((confidence + (sum(base_confidences) / len(base_confidences))) / 2, 4)
            event["evidence_confidence"] = confidence
            event["confidence_components"] = {
                "heuristic_score": confidence,
                "interpretation": "heuristic, not a calibrated probability",
            }
            if confidence < minimum_evidence_confidence:
                if event.get("temporal_status") != "conflicting_evidence":
                    event["temporal_status"] = "insufficient_evidence"
                    event["evidence_status"] = "insufficient_evidence"
                event["review_reason"] = "Evidence confidence is below the configured threshold"
            event["provenance"] = [
                {
                    "artifact_id": artifact["artifact_id"],
                    "source": artifact.get("source"),
                    "source_uri": artifact.get("source_uri"),
                    "archive_uri": artifact.get("archive_uri"),
                    "capture_time": artifact.get("capture_time"),
                    "publication_time": artifact.get("publication_time"),
                    "modification_time": artifact.get("modification_time"),
                    "collection_time": artifact.get("collection_time"),
                    "source_collection_time": artifact.get("source_collection_time"),
                    "content_hash": artifact.get("content_hash"),
                    "storage_path": artifact.get("storage_path"),
                    "integrity_status": next((v.get("integrity_status") for v in validations
                                               if v.get("artifact_id") == artifact.get("artifact_id")), "unavailable"),
                    "authenticity_status": "not_assessed_by_hash_validation",
                    "reliability_status": "not_assessed_by_hash_validation",
                }
                for artifact in event_artifacts
            ]
            source_hosts = sorted({
                urlparse(str(artifact.get("source_uri") or "")).hostname
                for artifact in event_artifacts
                if urlparse(str(artifact.get("source_uri") or "")).hostname
            })
            event["corroboration"] = {
                "supporting_artifact_count": len(event["supporting_artifacts"]),
                "distinct_source_host_count": len(source_hosts),
                "source_hosts": source_hosts,
                "independence_status": "not_verified; distinct hosts are a proxy only",
            }
            timeline_by_cluster.setdefault(cluster_id, []).append(event)
    # Combine historical observations and reconstructed events.
    all_cluster_ids = set(observation_timeline_by_cluster)
    all_cluster_ids.update(timeline_by_cluster)

    for cluster_id in sorted(all_cluster_ids):
        observations_for_cluster = observation_timeline_by_cluster.get(
            cluster_id, []
        )

        events_for_cluster = timeline_by_cluster.get(
            cluster_id, []
        )

        observations_for_cluster.sort(
            key=lambda item: (
                item.get("capture_time") or "",
                item.get("observation_id") or "",
            )
        )

        events_for_cluster.sort(
            key=lambda item: (
                item.get("event_time") or "",
                item.get("event_id") or "",
            )
        )

        result.timelines.append({
            "entity_cluster_id": cluster_id,
            "observations": observations_for_cluster,
            "events": events_for_cluster,
        })
    for cluster_id, claims in unresolved_by_cluster.items():
        result.unresolved_claims.extend(claims)
    result.metadata = {
        "algorithm": "Algorithm 3: Provenance-Aware Temporal Reconstruction and Evidence Validation",
        "algorithm_version": ALGORITHM_VERSION,
        "algorithm2_run_id": str(algorithm2_run_id),
        "minimum_evidence_confidence": minimum_evidence_confidence,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "temporal_rule": "Archive capture time does not imply event time",
        "confidence_interpretation": "heuristic evidence score; not a calibrated probability",
        "integrity_authenticity_reliability": {
            "integrity": "payload bytes compared with the recorded SHA-256 reference",
            "authenticity": "source identity/authorship not established by SHA-256",
            "reliability": "factual reliability not established by SHA-256",
        },
    }
    return result


# SQLite integration with Algorithm 1 and Algorithm 2

class Algorithm3Pipeline:
    """Run and persist Algorithm 3 results linked to an Algorithm 2 run."""

    def __init__(self, database_path: str | Path = "data/hdfr.db") -> None:
        self.database_path = Path(database_path)
        self.storage = ArtifactStorage(str(self.database_path))
        self._initialize_algorithm3_tables()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_algorithm3_tables(self) -> None:
        with closing(self._connect()) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS algorithm3_runs (
                    run_id TEXT PRIMARY KEY,
                    algorithm2_run_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    algorithm_version TEXT NOT NULL,
                    minimum_evidence_confidence REAL NOT NULL,
                    artifact_count INTEGER NOT NULL,
                    observation_count INTEGER NOT NULL,
                    cluster_count INTEGER NOT NULL,
                    timeline_count INTEGER NOT NULL,
                    unresolved_claim_count INTEGER NOT NULL,
                    validation_count INTEGER NOT NULL,
                    error_count INTEGER NOT NULL,
                    metadata_json TEXT NOT NULL,
                    FOREIGN KEY (algorithm2_run_id)
                        REFERENCES algorithm2_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS algorithm3_timelines (
                    run_id TEXT NOT NULL,
                    cluster_id TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, cluster_id),
                    FOREIGN KEY (run_id) REFERENCES algorithm3_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS algorithm3_unresolved_claims (
                    run_id TEXT NOT NULL,
                    claim_index INTEGER NOT NULL,
                    cluster_id TEXT,
                    artifact_id TEXT,
                    claim_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, claim_index),
                    FOREIGN KEY (run_id) REFERENCES algorithm3_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS algorithm3_validation (
                    run_id TEXT NOT NULL,
                    validation_index INTEGER NOT NULL,
                    artifact_id TEXT,
                    integrity_status TEXT,
                    validation_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, validation_index),
                    FOREIGN KEY (run_id) REFERENCES algorithm3_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS algorithm3_errors (
                    run_id TEXT NOT NULL,
                    error_index INTEGER NOT NULL,
                    record_id TEXT,
                    error TEXT NOT NULL,
                    PRIMARY KEY (run_id, error_index),
                    FOREIGN KEY (run_id) REFERENCES algorithm3_runs(run_id)
                );
                CREATE INDEX IF NOT EXISTS idx_algorithm3_runs_algorithm2
                    ON algorithm3_runs(algorithm2_run_id);
                """
            )

    def available_algorithm2_runs(self) -> list[dict[str, Any]]:
        """List Algorithm 2 runs that can be used as reconstruction inputs."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM algorithm2_runs ORDER BY created_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM algorithm3_runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def run(
        self,
        algorithm2_run_id: str,
        *,
        minimum_evidence_confidence: float = 0.5,
        source_reliability: Mapping[str, float] | None = None,
        confidence_weights: Mapping[str, float] | None = None,
    ) -> ReconstructionResult:
        """Run reconstruction for one existing Algorithm 2 execution."""
        run_id = str(algorithm2_run_id).strip()
        if not run_id:
            raise ValueError("algorithm2_run_id is required")
        with closing(self._connect()) as connection:
            run_row = connection.execute(
                "SELECT run_id FROM algorithm2_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                raise ValueError(f"Algorithm 2 run was not found: {run_id}")
            observation_rows = connection.execute(
                """SELECT run_id, observation_id, artifact_id, entity_type,
                          attributes_json, event_time, event_time_end,
                          extraction_confidence
                   FROM algorithm2_observations
                   WHERE run_id = ? ORDER BY observation_id""",
                (run_id,),
            ).fetchall()
            cluster_rows = connection.execute(
                """SELECT run_id, cluster_id, observation_id, artifact_id
                   FROM algorithm2_cluster_members
                   WHERE run_id = ? ORDER BY cluster_id, observation_id""",
                (run_id,),
            ).fetchall()
        artifact_ids = sorted({str(row["artifact_id"]) for row in cluster_rows})
        all_artifacts = {
            str(row["artifact_id"]): row for row in self.storage.get_artifacts()
        }
        artifacts = [all_artifacts[item] for item in artifact_ids if item in all_artifacts]
        missing_artifacts = [item for item in artifact_ids if item not in all_artifacts]
        result = reconstruct_historical_timeline(
            artifacts,
            [dict(row) for row in observation_rows],
            [dict(row) for row in cluster_rows],
            algorithm2_run_id=run_id,
            minimum_evidence_confidence=minimum_evidence_confidence,
            source_reliability=source_reliability,
            confidence_weights=confidence_weights,
        )
        for artifact_id in missing_artifacts:
            result.errors.append({
                "record": artifact_id,
                "error": "Algorithm 2 cluster references an artifact missing from Algorithm 1 storage",
            })
        result.metadata["artifact_count"] = len(artifacts)
        result.metadata["observation_count"] = len(observation_rows)
        result.metadata["cluster_count"] = len({row["cluster_id"] for row in cluster_rows})
        algorithm3_run_id = str(uuid4())
        result.metadata["algorithm3_run_id"] = algorithm3_run_id
        result.metadata["reconstruction_run_id"] = algorithm3_run_id
        for timeline in result.timelines:
            for event in timeline.get("events", []):
                event["algorithm2_run_id"] = run_id
                event["algorithm3_run_id"] = algorithm3_run_id
                event["processing_history"] = [
                    {"activity": "entity_correlation", "run_id": run_id},
                    {"activity": "temporal_reconstruction_and_validation", "run_id": algorithm3_run_id},
                ]
        for claim in result.unresolved_claims:
            claim["algorithm2_run_id"] = run_id
            claim["algorithm3_run_id"] = algorithm3_run_id
            claim["processing_history"] = [
                {"activity": "entity_correlation", "run_id": run_id},
                {"activity": "temporal_reconstruction_and_validation", "run_id": algorithm3_run_id},
            ]
        self._save_result(
            algorithm3_run_id,
            run_id,
            minimum_evidence_confidence,
            result,
        )
        return result

    def _save_result(
        self,
        run_id: str,
        algorithm2_run_id: str,
        minimum_evidence_confidence: float,
        result: ReconstructionResult,
    ) -> None:
        metadata = result.metadata
        with closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO algorithm3_runs VALUES (
                           ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                       )""",
                    (
                        run_id,
                        algorithm2_run_id,
                        datetime.now(timezone.utc).isoformat(),
                        str(metadata.get("algorithm_version", ALGORITHM_VERSION)),
                        float(minimum_evidence_confidence),
                        int(metadata.get("artifact_count", 0)),
                        int(metadata.get("observation_count", 0)),
                        int(metadata.get("cluster_count", 0)),
                        len(result.timelines),
                        len(result.unresolved_claims),
                        len(result.validation_report),
                        len(result.errors),
                        json.dumps(metadata, sort_keys=True, default=str),
                    ),
                )
                connection.executemany(
                    "INSERT INTO algorithm3_timelines VALUES (?, ?, ?)",
                    [
                        (
                            run_id,
                            str(timeline.get("entity_cluster_id") or f"cluster-{index}"),
                            json.dumps(timeline, sort_keys=True, default=str),
                        )
                        for index, timeline in enumerate(result.timelines, start=1)
                    ],
                )
                record_agent(connection, "agent:hdfr", "prov:SoftwareAgent", "HDFR")
                record_agent(connection, "agent:algorithm3", "prov:SoftwareAgent", "Algorithm 3")
                used_ids: set[str] = set()
                generated_ids: list[str] = []
                derived_sources: dict[str, list[str]] = {}
                for timeline in result.timelines:
                    cluster_id = str(timeline.get("entity_cluster_id") or "")
                    for observation in timeline.get("observations", []):
                        artifact_id = observation.get("artifact_id")
                        if artifact_id:
                            used_ids.add(f"artifact:{artifact_id}")
                    for event in timeline.get("events", []):
                        event_id = f"event-claim:{run_id}:{event.get('event_id')}"
                        for item in event.get("provenance", []):
                            artifact_id = str(item.get("artifact_id") or "")
                            if artifact_id:
                                record_entity(connection, f"artifact:{artifact_id}", "archived_artifact",
                                              uri=item.get("archive_uri") or item.get("source_uri"),
                                              sha256=item.get("content_hash"), attributes=item)
                        record_entity(connection, event_id, "reconstructed_event_claim",
                                      attributes={**event, "algorithm2_run_id": algorithm2_run_id,
                                                  "algorithm3_run_id": run_id})
                        generated_ids.append(event_id)
                        used_ids.update(f"artifact:{aid}" for aid in event.get("supporting_artifacts", []))
                        derived_sources[event_id] = [f"artifact:{aid}" for aid in event.get("supporting_artifacts", [])]
                for claim_index, claim in enumerate(result.unresolved_claims, start=1):
                    claim_id = f"unresolved-claim:{run_id}:{claim_index}"
                    if claim.get("artifact_id"):
                        record_entity(connection, f"artifact:{claim['artifact_id']}", "archived_artifact",
                                      uri=claim.get("provenance", {}).get("archive_uri") or claim.get("provenance", {}).get("source_uri"),
                                      sha256=claim.get("provenance", {}).get("content_hash"),
                                      attributes=claim.get("provenance", {}))
                    record_entity(connection, claim_id, "unresolved_event_claim",
                                  attributes={**claim, "algorithm2_run_id": algorithm2_run_id,
                                              "algorithm3_run_id": run_id})
                    generated_ids.append(claim_id)
                    if claim.get("artifact_id"):
                        used_ids.add(f"artifact:{claim['artifact_id']}")
                        derived_sources[claim_id] = [f"artifact:{claim['artifact_id']}"]
                run_entity_id = f"algorithm3-run:{run_id}"
                record_entity(connection, f"algorithm2-run:{algorithm2_run_id}", "algorithm_run",
                              attributes={"run_id": algorithm2_run_id})
                record_entity(connection, run_entity_id, "reconstruction_run",
                              attributes={"algorithm2_run_id": algorithm2_run_id,
                                          "algorithm3_run_id": run_id,
                                          "configuration": metadata})
                generated_ids.append(run_entity_id)
                used_ids.add(f"algorithm2-run:{algorithm2_run_id}")
                derived_sources[run_entity_id] = sorted(used_ids)
                record_activity(
                    connection, f"activity:algorithm3:{run_id}", "temporal_reconstruction_and_validation",
                    agent_id="agent:algorithm3", used_entities=sorted(used_ids),
                    generated_entities=generated_ids,
                    derived_from_by_generated=derived_sources,
                    started_at=str(metadata.get("generated_at") or datetime.now(timezone.utc).isoformat()),
                    ended_at=datetime.now(timezone.utc).isoformat(),
                    attributes={"algorithm3_run_id": run_id,
                                "algorithm2_run_id": algorithm2_run_id,
                                "algorithm_version": metadata.get("algorithm_version"),
                                "minimum_evidence_confidence": minimum_evidence_confidence,
                                "confidence_interpretation": "heuristic, not calibrated probability"},
                )
                connection.executemany(
                    "INSERT INTO algorithm3_unresolved_claims VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            run_id,
                            index,
                            claim.get("entity_cluster_id"),
                            claim.get("artifact_id"),
                            json.dumps(claim, sort_keys=True, default=str),
                        )
                        for index, claim in enumerate(result.unresolved_claims, start=1)
                    ],
                )
                connection.executemany(
                    "INSERT INTO algorithm3_validation VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            run_id,
                            index,
                            row.get("artifact_id"),
                            row.get("integrity_status"),
                            json.dumps(row, sort_keys=True, default=str),
                        )
                        for index, row in enumerate(result.validation_report, start=1)
                    ],
                )
                connection.executemany(
                    "INSERT INTO algorithm3_errors VALUES (?, ?, ?, ?)",
                    [
                        (run_id, index, row.get("record"), row.get("error", ""))
                        for index, row in enumerate(result.errors, start=1)
                    ],
                )
