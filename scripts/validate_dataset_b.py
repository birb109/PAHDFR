"""Validate Dataset B schemas, provenance, independent reviews, and final labels."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"
SCHEMAS = {
    "metadata/snapshots.csv": [
        "artifact_id", "source_uri", "archive_uri", "archive_source",
        "capture_time", "event_time", "collection_time", "html_path",
        "content_hash",
    ],
    "ground_truth/entities.csv": [
        "entity_id", "canonical_name", "target_domains", "canonical_url",
        "official_identity_source", "wayback_enabled", "commoncrawl_enabled",
    ],
    "ground_truth/event_candidates.csv": [
        "candidate_id", "entity_id", "event_type", "candidate_event_time",
        "candidate_event_end_time", "temporal_precision", "source_title",
        "source_uri", "source_publication_date", "evidence_quote",
        "candidate_status", "discovery_method", "notes",
    ],
    "ground_truth/event_review_assignments.csv": [
        "entity_id", "reviewer_a_id", "reviewer_b_id", "adjudicator_id",
    ],
    "ground_truth/entity_labels.csv": [
        "artifact_id", "true_entity_id", "annotation_status", "annotator", "notes",
    ],
    "ground_truth/entity_match_labels.csv": [
        "match_id", "artifact_id_1", "artifact_id_2", "same_entity",
        "match_type", "annotation_status", "annotator", "notes",
    ],
    "ground_truth/change_labels.csv": [
        "change_id", "previous_artifact_id", "current_artifact_id",
        "change_type", "changed_element", "ground_truth", "annotation_status",
        "annotator", "notes",
    ],
    "ground_truth/metadata_quality_labels.csv": [
        "quality_label_id", "artifact_id", "metadata_field", "quality_issue",
        "ground_truth", "annotation_status", "notes",
    ],
    "ground_truth/event_review_decisions.csv": [
        "candidate_id", "entity_id", "reviewer_id", "decision_status",
        "event_type", "event_time", "event_end_time", "temporal_precision",
        "source_title", "source_uri", "source_publication_date",
        "evidence_quote", "rationale", "submitted_at",
    ],
    "ground_truth/event_adjudication_decisions.csv": [
        "candidate_id", "entity_id", "reviewer_a_id", "reviewer_a_decision",
        "reviewer_b_id", "reviewer_b_decision", "adjudicator_id", "outcome",
        "rationale", "adjudicated_at",
    ],
    "ground_truth/adjudicated_events.csv": [
        "candidate_id", "entity_id", "event_type", "event_time",
        "event_end_time", "temporal_precision", "evidence_source_uri",
        "source_title", "source_publication_date", "evidence_quote",
        "reviewer_a_id", "reviewer_a_decision", "reviewer_b_id",
        "reviewer_b_decision", "adjudicator_id", "adjudication_status",
        "adjudication_rationale", "adjudicated_at",
    ],
    "ground_truth/duplicate_labels.csv": [
        "duplicate_id", "artifact_id_1", "artifact_id_2", "is_duplicate",
        "duplicate_type", "annotation_status", "reviewer_a_id",
        "reviewer_a_decision", "reviewer_b_id", "reviewer_b_decision",
        "adjudicator_id", "annotator", "notes",
    ],
    "ground_truth/duplicate_review_decisions.csv": [
        "duplicate_id", "reviewer_id", "duplicate_decision", "duplicate_type",
        "rationale", "submitted_at",
    ],
    "ground_truth/duplicate_adjudications.csv": [
        "duplicate_id", "adjudicator_id", "is_duplicate", "duplicate_type",
        "rationale", "adjudicated_at",
    ],
    "ground_truth/dataset_b_ground_truth.csv": [
        "entity_id", "event_id", "event_type", "event_time", "event_end_time",
        "temporal_precision", "evidence_source_uri", "source_title",
        "source_publication_date", "evidence_quote", "reviewer_a_id",
        "reviewer_a_decision", "reviewer_b_id", "reviewer_b_decision",
        "adjudicator_id", "verification_status",
    ],
    "ground_truth/events.csv": [
        "event_id", "candidate_id", "entity_id", "event_type", "event_date",
        "event_end_date", "temporal_precision", "citation_uri", "source_title",
        "source_publication_date", "evidence_quote", "reviewer_1_id",
        "reviewer_2_id", "adjudicator_id", "adjudication_status",
        "verification_status",
    ],
    "metadata/proposed_case_studies.csv": [
        "entity_id", "canonical_name", "target_domains", "observation_start",
        "observation_end", "selection_rationale", "official_identity_source",
        "archive_status",
    ],
    "metadata/integrity_audit.csv": [
        "artifact_id", "manifest_sha256", "local_payload_sha256",
        "lf_normalized_sha256", "audit_status", "hash_match_status",
        "investigation_status",
    ],
}
EVENT_DECISIONS = {"verified", "unknown", "unresolved", "not_event", "pending"}
DUPLICATE_DECISIONS = {"duplicate", "not_duplicate", "uncertain", "needs_more_evidence"}
DUPLICATE_TYPES = {
    "exact_byte_duplicate",
    "normalized_content_duplicate",
    "near_duplicate",
    "non_duplicate",
    "unresolved",
}
CANDIDATE_STATUSES = {
    "pending", "needs_verification", "verified", "rejected", "unresolved"
}


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    if not path.is_file():
        return [], []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_date(value: str, precision: str) -> bool:
    value = value.strip()
    try:
        if precision == "year":
            if not re.fullmatch(r"\d{4}", value):
                return False
            datetime.strptime(value, "%Y")
        elif precision == "month":
            if not re.fullmatch(r"\d{4}-\d{2}", value):
                return False
            datetime.strptime(value, "%Y-%m")
        elif precision == "day":
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                return False
            date.fromisoformat(value)
        elif precision == "datetime":
            if "T" not in value and " " not in value:
                return False
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            return False
    except (ValueError, OverflowError):
        return False
    return True


def _valid_timestamp(value: str) -> bool:
    try:
        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return False
    return bool(value.strip())


def validate_dataset(
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    *,
    expected_snapshots: int | None = None,
    expected_wayback: int | None = None,
    expected_commoncrawl: int | None = None,
) -> dict[str, Any]:
    dataset_dir = dataset_dir.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    tables: dict[str, list[dict[str, str]]] = {}
    headers: dict[str, list[str]] = {}
    for relative_path, required_fields in SCHEMAS.items():
        path = dataset_dir / relative_path
        fields, rows = _read_csv(path)
        headers[relative_path] = fields
        tables[relative_path] = rows
        if not fields:
            errors.append(f"{relative_path}: required CSV is missing or has no header")
        else:
            missing = sorted(set(required_fields) - set(fields))
            if missing:
                errors.append(f"{relative_path}: missing required columns {missing}")

    def rows(name: str) -> list[dict[str, str]]:
        return tables.get(name, [])

    entity_rows = rows("ground_truth/entities.csv")
    entity_ids = {row.get("entity_id", "").strip() for row in entity_rows}
    if not entity_ids or "" in entity_ids:
        errors.append("entities.csv must contain unique non-empty entity IDs")
    if len(entity_ids) != len(entity_rows):
        errors.append("entities.csv contains duplicate entity IDs")

    snapshots = rows("metadata/snapshots.csv")
    snapshot_entity_ids = {
        row.get("artifact_id", "").strip().split("_", 1)[0]
        for row in snapshots
        if row.get("artifact_id", "").strip()
    }
    proposals = rows("metadata/proposed_case_studies.csv")
    proposal_ids = [row.get("entity_id", "").strip() for row in proposals]
    if len(proposal_ids) != len(set(proposal_ids)):
        errors.append("proposed_case_studies.csv contains duplicate entity IDs")
    for row in proposals:
        entity_id = row.get("entity_id", "").strip()
        if entity_id not in entity_ids:
            errors.append(f"proposed_case_studies.csv references unknown entity {entity_id!r}")
        if row.get("archive_status", "").strip() == "pending_archive_collection" and entity_id in snapshot_entity_ids:
            errors.append(
                f"{entity_id}: pending archive proposal already has collected snapshots"
            )
    pending_proposal_ids = {
        row.get("entity_id", "").strip()
        for row in proposals
        if row.get("archive_status", "").strip() == "pending_archive_collection"
    }
    unscoped_entities = entity_ids - snapshot_entity_ids - pending_proposal_ids
    if unscoped_entities:
        errors.append(
            "Entities must be either observed or explicitly proposed: "
            + ", ".join(sorted(unscoped_entities))
        )

    active_entity_ids = snapshot_entity_ids & entity_ids
    assignments = rows("ground_truth/event_review_assignments.csv")
    assignment_by_entity = {
        row.get("entity_id", "").strip(): row for row in assignments
    }
    if len(assignment_by_entity) != len(assignments):
        errors.append("event_review_assignments.csv has duplicate entity assignments")
    missing_assignments = active_entity_ids - assignment_by_entity.keys()
    if missing_assignments:
        errors.append(
            "Missing event-review assignments for entities: "
            + ", ".join(sorted(missing_assignments))
        )
    allowed_reviewer_ids: dict[str, set[str]] = {}
    for entity_id, row in assignment_by_entity.items():
        if entity_id not in entity_ids:
            errors.append(f"event review assignment references unknown entity {entity_id!r}")
        reviewer_a = row.get("reviewer_a_id", "").strip()
        reviewer_b = row.get("reviewer_b_id", "").strip()
        adjudicator = row.get("adjudicator_id", "").strip()
        if reviewer_a and reviewer_b and reviewer_a == reviewer_b:
            errors.append(f"{entity_id}: Reviewer A and Reviewer B IDs must differ")
        if entity_id in active_entity_ids and (
            not reviewer_a or not reviewer_b or not adjudicator
        ):
            warnings.append(
                f"{entity_id}: reviewer/adjudicator assignment is incomplete; "
                "review remains unavailable until assigned"
            )
        if adjudicator and adjudicator in {reviewer_a, reviewer_b}:
            errors.append(f"{entity_id}: adjudicator must differ from both reviewers")
        allowed_reviewer_ids[entity_id] = {
            value for value in (reviewer_a, reviewer_b) if value
        }

    snapshot_ids = [row.get("artifact_id", "").strip() for row in snapshots]
    snapshot_id_set = set(snapshot_ids)
    if len(snapshot_id_set) != len(snapshot_ids):
        errors.append("snapshots.csv contains duplicate artifact IDs")
    raw_root = (dataset_dir / "raw").resolve()
    entity_snapshot_counts: dict[str, int] = {}
    archive_counts = {"wayback_machine": 0, "common_crawl": 0}
    capture_times: dict[str, set[str]] = {}
    for row in snapshots:
        artifact_id = row.get("artifact_id", "").strip()
        entity_id = artifact_id.split("_", 1)[0]
        entity_snapshot_counts[entity_id] = entity_snapshot_counts.get(entity_id, 0) + 1
        if entity_id not in entity_ids:
            errors.append(f"{artifact_id}: artifact prefix is not a configured entity ID")
        archive = row.get("archive_source", "").strip()
        if archive not in archive_counts:
            errors.append(f"{artifact_id}: unsupported archive_source {archive!r}")
        else:
            archive_counts[archive] += 1
        if not row.get("source_uri", "").strip() or not row.get("archive_uri", "").strip():
            errors.append(f"{artifact_id}: source_uri and archive_uri are required")
        if not row.get("collection_time", "").strip():
            errors.append(f"{artifact_id}: collection_time is missing")
        relative = row.get("html_path", "").strip()
        path = (dataset_dir / relative).resolve() if relative else None
        if path is None or not path.is_relative_to(raw_root):
            errors.append(f"{artifact_id}: html_path is empty or escapes raw/")
        elif not path.is_file():
            warnings.append(f"{artifact_id}: local HTML payload is unavailable")
        else:
            declared = row.get("content_hash", "").strip().casefold()
            if not re.fullmatch(r"[0-9a-f]{64}", declared):
                errors.append(f"{artifact_id}: manifest content_hash is not SHA-256")
            elif _sha256(path) != declared:
                warnings.append(
                    f"{artifact_id}: local payload SHA-256 differs; preserve both hashes"
                )
        capture = row.get("capture_time", "").strip()
        if capture:
            capture_times.setdefault(entity_id, set()).add(capture)
        event_time = row.get("event_time", "").strip()
        if event_time:
            errors.append(
                f"{artifact_id}: snapshots.csv event_time must remain blank until "
                "an adjudicated event source is linked"
            )

    for row in rows("ground_truth/entity_labels.csv"):
        artifact_id = row.get("artifact_id", "").strip()
        if artifact_id not in snapshot_id_set:
            errors.append(f"entity_labels.csv references unknown artifact {artifact_id!r}")
        entity_id = row.get("true_entity_id", "").strip()
        if entity_id and entity_id not in entity_ids:
            errors.append(f"{artifact_id}: entity label references unknown entity {entity_id!r}")
        if entity_id and row.get("annotation_status", "").strip() != "adjudicated":
            errors.append(f"{artifact_id}: entity label is populated before adjudication")

    for row in rows("ground_truth/entity_match_labels.csv"):
        match_id = row.get("match_id", "").strip()
        first = row.get("artifact_id_1", "").strip()
        second = row.get("artifact_id_2", "").strip()
        if first not in snapshot_id_set or second not in snapshot_id_set:
            errors.append(f"{match_id}: entity-match label references unknown artifact")
        if first == second:
            errors.append(f"{match_id}: entity-match label compares an artifact to itself")
        same_entity = row.get("same_entity", "").strip().casefold()
        if same_entity and same_entity not in {"true", "false"}:
            errors.append(f"{match_id}: same_entity must be true or false")
        if same_entity and row.get("annotation_status", "").strip() != "adjudicated":
            errors.append(f"{match_id}: same_entity is populated before adjudication")

    for row in rows("ground_truth/change_labels.csv"):
        change_id = row.get("change_id", "").strip()
        for field in ("previous_artifact_id", "current_artifact_id"):
            if row.get(field, "").strip() not in snapshot_id_set:
                errors.append(f"{change_id}: change label references unknown {field}")
        if row.get("ground_truth", "").strip() and row.get(
            "annotation_status", ""
        ).strip() != "adjudicated":
            errors.append(f"{change_id}: change label is populated before adjudication")

    for row in rows("ground_truth/metadata_quality_labels.csv"):
        artifact_id = row.get("artifact_id", "").strip()
        if artifact_id not in snapshot_id_set:
            errors.append(
                f"{row.get('quality_label_id', '')}: metadata-quality label "
                "references unknown artifact"
            )

    if expected_snapshots is not None and len(snapshots) != expected_snapshots:
        errors.append(
            f"Expected {expected_snapshots} snapshots, found {len(snapshots)}"
        )
    if expected_wayback is not None and archive_counts["wayback_machine"] != expected_wayback:
        errors.append(
            f"Expected {expected_wayback} Wayback captures, "
            f"found {archive_counts['wayback_machine']}"
        )
    if expected_commoncrawl is not None and archive_counts["common_crawl"] != expected_commoncrawl:
        errors.append(
            f"Expected {expected_commoncrawl} Common Crawl captures, "
            f"found {archive_counts['common_crawl']}"
        )

    candidates = rows("ground_truth/event_candidates.csv")
    candidate_ids = [row.get("candidate_id", "").strip() for row in candidates]
    if len(candidate_ids) != len(set(candidate_ids)):
        errors.append("event_candidates.csv contains duplicate candidate IDs")
    candidate_by_id = {
        row.get("candidate_id", "").strip(): row for row in candidates
    }
    for row in candidates:
        candidate_id = row.get("candidate_id", "").strip()
        entity_id = row.get("entity_id", "").strip()
        if not candidate_id:
            errors.append("event_candidates.csv contains a row with an empty candidate_id")
        if entity_id not in entity_ids:
            errors.append(f"{candidate_id}: unknown event-candidate entity_id {entity_id!r}")
        status = row.get("candidate_status", "").strip()
        if status not in CANDIDATE_STATUSES:
            errors.append(f"{candidate_id}: invalid candidate_status {status!r}")
        source_uri = row.get("source_uri", "").strip()
        if not source_uri or not row.get("source_title", "").strip():
            errors.append(f"{candidate_id}: candidate needs a source URI and title")
        elif urlparse(source_uri).scheme not in {"http", "https"} or not urlparse(source_uri).netloc:
            errors.append(f"{candidate_id}: source_uri is not a valid public HTTP(S) URL")
        if not row.get("evidence_quote", "").strip():
            errors.append(f"{candidate_id}: candidate needs a source evidence quote")
        publication_date = row.get("source_publication_date", "").strip()
        if not publication_date or not _valid_date(publication_date, "day"):
            errors.append(
                f"{candidate_id}: candidate needs a valid source publication date"
            )
        candidate_time = row.get("candidate_event_time", "").strip()
        precision = row.get("temporal_precision", "").strip()
        if candidate_time and not _valid_date(candidate_time, precision):
            errors.append(f"{candidate_id}: candidate date conflicts with temporal_precision")
        end_time = row.get("candidate_event_end_time", "").strip()
        if end_time and not _valid_date(end_time, precision):
            errors.append(f"{candidate_id}: candidate end date conflicts with temporal_precision")
    event_decisions = rows("ground_truth/event_review_decisions.csv")
    decision_keys: set[tuple[str, str]] = set()
    event_reviews_by_candidate: dict[str, list[dict[str, str]]] = {}
    for row in event_decisions:
        candidate_id = row.get("candidate_id", "").strip()
        entity_id = row.get("entity_id", "").strip()
        reviewer_id = row.get("reviewer_id", "").strip()
        key = (candidate_id, reviewer_id)
        if key in decision_keys:
            errors.append(f"{candidate_id}: duplicate decision from reviewer {reviewer_id}")
        decision_keys.add(key)
        if candidate_id not in candidate_by_id:
            errors.append(f"{candidate_id}: review references unknown candidate")
            continue
        if candidate_by_id[candidate_id].get("entity_id") != entity_id:
            errors.append(f"{candidate_id}: review entity_id disagrees with candidate")
        if reviewer_id not in allowed_reviewer_ids.get(entity_id, set()):
            errors.append(f"{candidate_id}: reviewer_id is not assigned to {entity_id}")
        status = row.get("decision_status", "").strip()
        if status not in EVENT_DECISIONS:
            errors.append(f"{candidate_id}: invalid event decision_status {status!r}")
        if not _valid_timestamp(row.get("submitted_at", "")):
            errors.append(f"{candidate_id}: event review has a missing or invalid submitted_at")
        if status == "verified":
            if not all(row.get(field, "").strip() for field in (
                "event_type", "event_time", "source_uri", "source_title",
                "source_publication_date", "evidence_quote", "rationale",
            )):
                errors.append(f"{candidate_id}: verified review lacks required evidence")
            precision = row.get("temporal_precision", "").strip()
            if not _valid_date(
                row.get("source_publication_date", ""), "day"
            ):
                errors.append(
                    f"{candidate_id}: verified review has invalid source publication date"
                )
            if not _valid_date(row.get("event_time", ""), precision):
                errors.append(f"{candidate_id}: verified review has invalid event time")
            event_end_time = row.get("event_end_time", "").strip()
            if event_end_time and not _valid_date(event_end_time, precision):
                errors.append(f"{candidate_id}: verified review has invalid event end time")
            if row.get("source_uri", "").strip() in {
                snap.get("archive_uri", "").strip() for snap in snapshots
            }:
                errors.append(
                    f"{candidate_id}: event evidence URI points to an archive capture"
                )
            review_source = urlparse(row.get("source_uri", "").strip())
            if review_source.scheme not in {"http", "https"} or not review_source.netloc:
                errors.append(f"{candidate_id}: verified review source URI is invalid")
            if row.get("event_time", "").strip() in capture_times.get(entity_id, set()):
                warnings.append(
                    f"{candidate_id}: event time exactly matches an archive capture time; "
                    "check that it was not copied from capture metadata"
                )
            if not row.get("event_time", "").strip():
                errors.append(f"{candidate_id}: verified review has no event date")
        elif row.get("event_time", "").strip():
            errors.append(
                f"{candidate_id}: non-verified review must not assert event_time"
            )
        event_reviews_by_candidate.setdefault(candidate_id, []).append(row)
    for candidate_id, review_rows in event_reviews_by_candidate.items():
        if len({row.get("reviewer_id", "") for row in review_rows}) < 2:
            warnings.append(
                f"{candidate_id}: one independent event review is still missing"
            )
        elif len(review_rows) > 2:
            errors.append(f"{candidate_id}: more than two event reviewers submitted")
    for candidate_id in candidate_by_id.keys() - event_reviews_by_candidate.keys():
        warnings.append(f"{candidate_id}: no independent event reviews submitted")
    event_adjudications = rows("ground_truth/event_adjudication_decisions.csv")
    adjudication_by_candidate: dict[str, dict[str, str]] = {}
    for row in event_adjudications:
        candidate_id = row.get("candidate_id", "").strip()
        if candidate_id in adjudication_by_candidate:
            errors.append(f"{candidate_id}: duplicate adjudication record")
        adjudication_by_candidate[candidate_id] = row
        candidate = candidate_by_id.get(candidate_id)
        if not candidate:
            errors.append(f"{candidate_id}: adjudication references unknown candidate")
            continue
        if row.get("entity_id", "").strip() != candidate.get("entity_id", "").strip():
            errors.append(f"{candidate_id}: adjudication entity_id disagrees with candidate")
        if not _valid_timestamp(row.get("adjudicated_at", "")):
            errors.append(f"{candidate_id}: adjudication has a missing or invalid timestamp")
        reviewers = event_reviews_by_candidate.get(candidate_id, [])
        if len({review.get("reviewer_id") for review in reviewers}) < 2:
            errors.append(f"{candidate_id}: adjudication lacks two independent reviews")
        assignment = assignment_by_entity.get(candidate.get("entity_id", ""), {})
        assigned_adjudicator = assignment.get("adjudicator_id", "").strip()
        if row.get("adjudicator_id", "").strip() != assigned_adjudicator:
            errors.append(f"{candidate_id}: adjudicator ID mismatches assignment")
        if row.get("reviewer_a_id", "").strip() != assignment.get("reviewer_a_id", "").strip():
            errors.append(f"{candidate_id}: adjudication Reviewer A ID mismatches assignment")
        if row.get("reviewer_b_id", "").strip() != assignment.get("reviewer_b_id", "").strip():
            errors.append(f"{candidate_id}: adjudication Reviewer B ID mismatches assignment")
        if row.get("reviewer_a_id", "").strip() == row.get("reviewer_b_id", "").strip():
            errors.append(f"{candidate_id}: adjudication reviewers must be distinct")
        if row.get("adjudicator_id", "").strip() in {
            row.get("reviewer_a_id", "").strip(),
            row.get("reviewer_b_id", "").strip(),
        }:
            errors.append(f"{candidate_id}: adjudicator must differ from both reviewers")
        if not row.get("adjudicator_id", "").strip() or not row.get("rationale", "").strip():
            errors.append(f"{candidate_id}: adjudication requires adjudicator and rationale")
        if row.get("outcome") not in {
            "accept", "reject", "request_more_evidence", "unresolved"
        }:
            errors.append(f"{candidate_id}: invalid adjudication outcome")
        decisions_by_reviewer = {
            item.get("reviewer_id", ""): item.get("decision_status", "")
            for item in reviewers
        }
        if decisions_by_reviewer.get(row.get("reviewer_a_id", "")) != row.get("reviewer_a_decision", ""):
            errors.append(f"{candidate_id}: Reviewer A adjudication record disagrees with submission")
        if decisions_by_reviewer.get(row.get("reviewer_b_id", "")) != row.get("reviewer_b_decision", ""):
            errors.append(f"{candidate_id}: Reviewer B adjudication record disagrees with submission")
        if row.get("outcome") == "accept":
            if not all(row.get(field, "").strip() for field in (
                "event_type", "event_time", "source_uri", "source_title",
                "source_publication_date", "evidence_quote",
            )):
                errors.append(f"{candidate_id}: accepted adjudication lacks final evidence")
            if not _valid_date(
                row.get("event_time", ""), row.get("temporal_precision", "")
            ):
                errors.append(f"{candidate_id}: accepted adjudication has invalid event time")
            if not _valid_date(
                row.get("source_publication_date", ""), "day"
            ):
                errors.append(
                    f"{candidate_id}: accepted adjudication has invalid source publication date"
                )
            adjudication_source = urlparse(row.get("source_uri", "").strip())
            if (
                adjudication_source.scheme not in {"http", "https"}
                or not adjudication_source.netloc
            ):
                errors.append(f"{candidate_id}: accepted adjudication source URI is invalid")
            event_end_time = row.get("event_end_time", "").strip()
            if event_end_time and not _valid_date(
                event_end_time, row.get("temporal_precision", "")
            ):
                errors.append(f"{candidate_id}: accepted adjudication has invalid event end time")

    for candidate_id in candidate_by_id.keys() - adjudication_by_candidate.keys():
        warnings.append(f"{candidate_id}: no event adjudication submitted")

    for candidate_id, candidate in candidate_by_id.items():
        adjudication = adjudication_by_candidate.get(candidate_id, {})
        expected_status = {
            "accept": "verified",
            "reject": "rejected",
            "request_more_evidence": "needs_verification",
            "unresolved": "unresolved",
        }.get(adjudication.get("outcome", "").strip())
        actual_status = candidate.get("candidate_status", "").strip()
        if expected_status and actual_status != expected_status:
            errors.append(
                f"{candidate_id}: candidate status does not match adjudication outcome"
            )
        if actual_status in {
            "verified", "rejected", "needs_verification", "unresolved"
        } and not expected_status:
            errors.append(
                f"{candidate_id}: final candidate status lacks an adjudication decision"
            )

    adjudicated_events = rows("ground_truth/adjudicated_events.csv")
    adjudicated_ids = set()
    for row in adjudicated_events:
        candidate_id = row.get("candidate_id", "").strip()
        adjudicated_ids.add(candidate_id)
        adjudication = adjudication_by_candidate.get(candidate_id, {})
        if adjudication.get("outcome") != "accept":
            errors.append(f"{candidate_id}: adjudicated event has no accepted adjudication")
        if row.get("adjudication_status") != "adjudicated":
            errors.append(f"{candidate_id}: adjudicated event status is invalid")
        if not row.get("evidence_source_uri", "").strip() or not row.get("evidence_quote", "").strip():
            errors.append(f"{candidate_id}: adjudicated event lacks evidence")
        adjudication = adjudication_by_candidate.get(candidate_id, {})
        if row.get("event_time", "").strip() != adjudication.get("event_time", "").strip():
            errors.append(f"{candidate_id}: adjudicated event time differs from decision")
        if row.get("evidence_source_uri", "").strip() != adjudication.get("source_uri", "").strip():
            errors.append(f"{candidate_id}: adjudicated event source differs from decision")
    accepted_candidate_ids = {
        candidate_id for candidate_id, row in adjudication_by_candidate.items()
        if row.get("outcome", "").strip() == "accept"
    }
    if adjudicated_ids != accepted_candidate_ids:
        errors.append("Accepted event adjudications and adjudicated_events.csv differ")
    ground_truth = rows("ground_truth/dataset_b_ground_truth.csv")
    adjudicated_by_id = {
        row.get("candidate_id", "").strip(): row for row in adjudicated_events
    }
    for row in ground_truth:
        candidate_id = row.get("event_id", "").strip()
        final = adjudicated_by_id.get(candidate_id, {})
        if candidate_id not in adjudicated_ids:
            errors.append(f"{candidate_id}: ground-truth row is not adjudicated")
        if row.get("verification_status") != "verified":
            errors.append(f"{candidate_id}: ground truth includes a non-verified record")
        if not all(row.get(field, "").strip() for field in (
            "event_type", "event_time", "temporal_precision", "evidence_source_uri",
            "evidence_quote", "reviewer_a_id", "reviewer_b_id", "adjudicator_id",
        )):
            errors.append(f"{candidate_id}: ground-truth record lacks required evidence/review fields")
        if row.get("reviewer_a_id") == row.get("reviewer_b_id"):
            errors.append(f"{candidate_id}: ground truth has duplicate reviewer IDs")
        for field in (
            "entity_id", "event_type", "event_time", "event_end_time",
            "temporal_precision", "evidence_source_uri", "source_title",
            "source_publication_date", "evidence_quote", "reviewer_a_id",
            "reviewer_b_id", "adjudicator_id",
        ):
            if row.get(field, "").strip() != final.get(field, "").strip():
                errors.append(
                    f"{candidate_id}: dataset_b_ground_truth.csv {field} "
                    "differs from adjudicated event"
                )
    if len({row.get("event_id", "") for row in ground_truth}) != len(ground_truth):
        errors.append("dataset_b_ground_truth.csv contains duplicate event IDs")
    if {row.get("event_id", "") for row in ground_truth} != adjudicated_ids:
        errors.append("Verified ground truth and accepted adjudicated event IDs differ")

    legacy_events = rows("ground_truth/events.csv")
    legacy_event_ids: set[str] = set()
    for row in legacy_events:
        candidate_id = row.get("candidate_id", "").strip()
        event_id = row.get("event_id", "").strip()
        if candidate_id != event_id:
            errors.append(f"{candidate_id}: events.csv event_id and candidate_id differ")
        legacy_event_ids.add(candidate_id)
        if row.get("verification_status") != "verified" or row.get("adjudication_status") != "adjudicated":
            errors.append(f"{candidate_id}: events.csv includes a non-adjudicated event")
        if candidate_id not in adjudicated_ids:
            errors.append(f"{candidate_id}: events.csv event has no accepted adjudication")
        final = adjudicated_by_id.get(candidate_id, {})
        for event_field, final_field in (
            ("entity_id", "entity_id"),
            ("event_type", "event_type"),
            ("event_date", "event_time"),
            ("event_end_date", "event_end_time"),
            ("temporal_precision", "temporal_precision"),
            ("citation_uri", "evidence_source_uri"),
            ("source_title", "source_title"),
            ("source_publication_date", "source_publication_date"),
            ("evidence_quote", "evidence_quote"),
            ("reviewer_1_id", "reviewer_a_id"),
            ("reviewer_2_id", "reviewer_b_id"),
            ("adjudicator_id", "adjudicator_id"),
        ):
            if row.get(event_field, "").strip() != final.get(final_field, "").strip():
                errors.append(
                    f"{candidate_id}: events.csv {event_field} differs from adjudicated event"
                )
    if legacy_event_ids != accepted_candidate_ids:
        errors.append("Accepted event adjudications and events.csv differ")

    duplicate_labels = rows("ground_truth/duplicate_labels.csv")
    duplicate_ids = [row.get("duplicate_id", "").strip() for row in duplicate_labels]
    if len(duplicate_ids) != len(set(duplicate_ids)):
        errors.append("duplicate_labels.csv contains duplicate candidate IDs")
    duplicate_by_id = {
        row.get("duplicate_id", "").strip(): row for row in duplicate_labels
    }
    duplicate_reviews = rows("ground_truth/duplicate_review_decisions.csv")
    duplicate_review_keys: set[tuple[str, str]] = set()
    duplicate_reviews_by_id: dict[str, list[dict[str, str]]] = {}
    for row in duplicate_reviews:
        duplicate_id = row.get("duplicate_id", "").strip()
        reviewer_id = row.get("reviewer_id", "").strip()
        key = (duplicate_id, reviewer_id)
        if key in duplicate_review_keys:
            errors.append(f"{duplicate_id}: duplicate decision from reviewer {reviewer_id}")
        duplicate_review_keys.add(key)
        pair = duplicate_by_id.get(duplicate_id)
        if pair is None:
            errors.append(f"{duplicate_id}: duplicate review references unknown pair")
            continue
        entity_id = pair.get("artifact_id_1", "").split("_", 1)[0]
        if reviewer_id not in allowed_reviewer_ids.get(entity_id, set()):
            errors.append(f"{duplicate_id}: reviewer_id is not assigned to {entity_id}")
        if row.get("duplicate_decision") not in DUPLICATE_DECISIONS:
            errors.append(f"{duplicate_id}: invalid duplicate decision")
        if row.get("duplicate_type") not in DUPLICATE_TYPES:
            errors.append(f"{duplicate_id}: invalid duplicate type")
        if not row.get("rationale", "").strip():
            errors.append(f"{duplicate_id}: review rationale is required")
        if not _valid_timestamp(row.get("submitted_at", "")):
            errors.append(f"{duplicate_id}: duplicate review has missing or invalid submitted_at")
        duplicate_reviews_by_id.setdefault(duplicate_id, []).append(row)

    for row in duplicate_labels:
        duplicate_id = row.get("duplicate_id", "").strip()
        first, second = row.get("artifact_id_1", "").strip(), row.get("artifact_id_2", "").strip()
        status = row.get("annotation_status", "").strip()
        if first not in snapshot_id_set or second not in snapshot_id_set:
            errors.append(f"{duplicate_id}: pair references an unknown artifact")
        if first == second:
            errors.append(f"{duplicate_id}: pair references the same artifact twice")
        if status not in {"pending", "independently_reviewed", "disagreement", "adjudicated"}:
            errors.append(f"{duplicate_id}: invalid duplicate annotation_status")
        if status != "adjudicated" and row.get("is_duplicate", "").strip():
            errors.append(f"{duplicate_id}: non-adjudicated pair must not set is_duplicate")
        if status == "adjudicated":
            reviewer_ids = {
                row.get("reviewer_a_id", "").strip(),
                row.get("reviewer_b_id", "").strip(),
            }
            if "" in reviewer_ids or len(reviewer_ids) != 2 or not row.get("adjudicator_id", "").strip():
                errors.append(f"{duplicate_id}: adjudication needs two distinct reviewers and adjudicator")
            if row.get("is_duplicate", "").strip().casefold() not in {"true", "false"}:
                errors.append(f"{duplicate_id}: adjudicated label needs a boolean outcome")
        duplicate_type = row.get("duplicate_type", "").strip()
        if duplicate_type not in DUPLICATE_TYPES | {"exact_byte_duplicate_candidate"}:
            errors.append(f"{duplicate_id}: invalid duplicate_type")
        for role in ("a", "b"):
            reviewer_id = row.get(f"reviewer_{role}_id", "").strip()
            reviewer_decision = row.get(f"reviewer_{role}_decision", "").strip()
            entity_id = first.split("_", 1)[0]
            if reviewer_id and reviewer_id not in allowed_reviewer_ids.get(entity_id, set()):
                errors.append(f"{duplicate_id}: Reviewer {role.upper()} is not assigned")
            if reviewer_decision and reviewer_decision not in {"duplicate", "not_duplicate"}:
                errors.append(f"{duplicate_id}: invalid Reviewer {role.upper()} decision")
        entity_id = first.split("_", 1)[0]
        assignment = assignment_by_entity.get(entity_id, {})
        decisions_by_reviewer = {
            item.get("reviewer_id", "").strip(): item
            for item in duplicate_reviews_by_id.get(duplicate_id, [])
        }
        reviewer_a_id = assignment.get("reviewer_a_id", "").strip()
        reviewer_b_id = assignment.get("reviewer_b_id", "").strip()
        reviewer_a = decisions_by_reviewer.get(reviewer_a_id, {})
        reviewer_b = decisions_by_reviewer.get(reviewer_b_id, {})
        for role, submitted in (("a", reviewer_a), ("b", reviewer_b)):
            submitted_value = submitted.get("duplicate_decision", "")
            expected_value = (
                submitted_value
                if submitted_value in {"duplicate", "not_duplicate"}
                else ""
            )
            if row.get(f"reviewer_{role}_decision", "").strip() != expected_value:
                errors.append(
                    f"{duplicate_id}: Reviewer {role.upper()} label differs from submission"
                )
        if status == "independently_reviewed" and (
            not reviewer_a or not reviewer_b
            or reviewer_a.get("duplicate_decision") != reviewer_b.get("duplicate_decision")
        ):
            errors.append(f"{duplicate_id}: independently_reviewed status lacks agreeing reviews")
        if status == "disagreement" and (
            not reviewer_a or not reviewer_b
            or reviewer_a.get("duplicate_decision") == reviewer_b.get("duplicate_decision")
        ):
            errors.append(f"{duplicate_id}: disagreement status lacks conflicting reviews")
        if len(duplicate_reviews_by_id.get(duplicate_id, [])) == 1:
            warnings.append(f"{duplicate_id}: one independent duplicate review is still missing")
        elif not duplicate_reviews_by_id.get(duplicate_id):
            warnings.append(f"{duplicate_id}: no independent duplicate reviews submitted")

    duplicate_adjudications = rows("ground_truth/duplicate_adjudications.csv")
    duplicate_adjudication_by_id: dict[str, dict[str, str]] = {}
    for row in duplicate_adjudications:
        duplicate_id = row.get("duplicate_id", "").strip()
        if duplicate_id not in duplicate_by_id:
            errors.append(f"{duplicate_id}: duplicate adjudication references unknown pair")
            continue
        if duplicate_id in duplicate_adjudication_by_id:
            errors.append(f"{duplicate_id}: duplicate adjudication record")
        duplicate_adjudication_by_id[duplicate_id] = row
        decisions = duplicate_reviews_by_id.get(duplicate_id, [])
        entity_id = duplicate_by_id[duplicate_id].get("artifact_id_1", "").split("_", 1)[0]
        assignment = assignment_by_entity.get(entity_id, {})
        expected_reviewers = {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}
        submitted_reviewers = {
            item.get("reviewer_id", "").strip() for item in decisions
        }
        if len(expected_reviewers) != 2 or submitted_reviewers != expected_reviewers:
            errors.append(f"{duplicate_id}: duplicate adjudication lacks two reviewers")
        adjudicator_id = row.get("adjudicator_id", "").strip()
        if adjudicator_id != assignment.get("adjudicator_id", "").strip():
            errors.append(f"{duplicate_id}: duplicate adjudicator ID mismatches assignment")
        if adjudicator_id in expected_reviewers:
            errors.append(f"{duplicate_id}: duplicate adjudicator must differ from reviewers")
        if row.get("is_duplicate", "").strip().casefold() not in {"true", "false"}:
            errors.append(f"{duplicate_id}: duplicate adjudication needs a boolean outcome")
        if row.get("duplicate_type", "").strip() not in DUPLICATE_TYPES:
            errors.append(f"{duplicate_id}: invalid adjudicated duplicate type")
        if not row.get("rationale", "").strip() or not _valid_timestamp(
            row.get("adjudicated_at", "")
        ):
            errors.append(f"{duplicate_id}: duplicate adjudication needs rationale and timestamp")

    for duplicate_id, pair in duplicate_by_id.items():
        decisions = duplicate_reviews_by_id.get(duplicate_id, [])
        adjudication = duplicate_adjudication_by_id.get(duplicate_id)
        status = pair.get("annotation_status", "").strip()
        if status == "adjudicated" and adjudication is None:
            errors.append(f"{duplicate_id}: label is adjudicated but no adjudication exists")
        if adjudication is not None and status != "adjudicated":
            errors.append(f"{duplicate_id}: duplicate adjudication is not reflected in label status")
        if adjudication is not None:
            expected_value = adjudication.get("is_duplicate", "").strip().casefold()
            if str(pair.get("is_duplicate", "")).strip().casefold() != expected_value:
                errors.append(f"{duplicate_id}: final duplicate label differs from adjudication")
            if pair.get("duplicate_type", "").strip() != adjudication.get("duplicate_type", "").strip():
                errors.append(f"{duplicate_id}: final duplicate type differs from adjudication")
        if status in {"independently_reviewed", "disagreement", "adjudicated"}:
            submitted_ids = {row.get("reviewer_id", "").strip() for row in decisions}
            entity_id = pair.get("artifact_id_1", "").split("_", 1)[0]
            assignment = assignment_by_entity.get(entity_id, {})
            expected_ids = {
                assignment.get("reviewer_a_id", "").strip(),
                assignment.get("reviewer_b_id", "").strip(),
            } - {""}
            if len(expected_ids) != 2 or submitted_ids != expected_ids:
                errors.append(f"{duplicate_id}: duplicate label status disagrees with review submissions")

    integrity_rows = rows("metadata/integrity_audit.csv")
    unresolved_rows = rows("metadata/unresolved_hash_mismatches.csv")
    integrity_ids = [row.get("artifact_id", "").strip() for row in integrity_rows]
    if len(integrity_ids) != len(set(integrity_ids)):
        errors.append("integrity_audit.csv contains duplicate artifact IDs")
    if integrity_rows and set(integrity_ids) != snapshot_id_set:
        errors.append("integrity_audit.csv does not cover every snapshot exactly once")
    snapshot_by_id = {
        row.get("artifact_id", "").strip(): row for row in snapshots
    }
    for row in integrity_rows:
        artifact_id = row.get("artifact_id", "").strip()
        if artifact_id not in snapshot_id_set:
            errors.append(f"integrity_audit.csv: unknown artifact {artifact_id}")
        if artifact_id in snapshot_by_id and row.get("manifest_sha256", "").strip().casefold() != snapshot_by_id[artifact_id].get("content_hash", "").strip().casefold():
            errors.append(f"{artifact_id}: integrity audit changed the manifest hash")
        match_status = row.get("hash_match_status", "").strip()
        if match_status not in {"exact_match", "normalized_match", "mismatch", "unavailable"}:
            errors.append(f"{artifact_id}: invalid hash_match_status {match_status!r}")
        if match_status in {"mismatch", "normalized_match"}:
            warnings.append(
                f"{artifact_id}: hash investigation is not an exact local match; "
                "preserve all hashes and do not infer tampering"
            )
    for row in unresolved_rows:
        if row.get("artifact_id", "") not in snapshot_id_set:
            errors.append("unresolved_hash_mismatches.csv references an unknown artifact")
        if row.get("hash_match_status") != "mismatch":
            errors.append("unresolved_hash_mismatches.csv includes a resolved hash status")

    unresolved_hash_count = sum(
        row.get("hash_match_status", "").strip() == "mismatch"
        for row in integrity_rows
    )
    if unresolved_hash_count and not (dataset_dir / "metadata" / "unresolved_hash_mismatches.csv").is_file():
        warnings.append(
            "unresolved_hash_mismatches.csv is missing despite unresolved audit rows"
        )
    status = "ERROR" if errors else "WARNING" if warnings else "PASS"
    return {
        "status": status,
        "dataset_dir": str(dataset_dir),
        "counts": {
            "entities": len(entity_rows),
            "active_entities": len(active_entity_ids),
            "proposed_entities": len(pending_proposal_ids),
            "snapshots": len(snapshots),
            "wayback": archive_counts["wayback_machine"],
            "common_crawl": archive_counts["common_crawl"],
            "event_candidates": len(candidates),
            "independent_event_reviews": len(event_decisions),
            "event_candidates_with_two_reviews": sum(
                len({row.get("reviewer_id", "").strip() for row in values}) == 2
                for values in event_reviews_by_candidate.values()
            ),
            "duplicate_candidates": len(duplicate_labels),
            "independent_duplicate_reviews": len(duplicate_reviews),
            "duplicate_adjudications": len(duplicate_adjudications),
            "duplicate_candidates_with_two_reviews": sum(
                len({row.get("reviewer_id", "").strip() for row in values}) == 2
                for values in duplicate_reviews_by_id.values()
            ),
            "integrity_audit_rows": len(integrity_rows),
            "adjudicated_events": len(adjudicated_events),
            "verified_ground_truth_records": len(ground_truth),
            "unresolved_hash_mismatches": unresolved_hash_count,
        },
        "errors": errors,
        "warnings": warnings,
        "pending_annotations_are_errors": False,
    }


def write_validation_report(dataset_dir: Path, report: dict[str, Any]) -> tuple[Path, Path]:
    metadata = dataset_dir / "metadata"
    metadata.mkdir(parents=True, exist_ok=True)
    json_path = metadata / "dataset_b_validation_report.json"
    text_path = metadata / "dataset_b_validation_report.txt"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = [
        f"Dataset B validation: {report['status']}",
        f"Dataset: {report['dataset_dir']}",
        "",
        "Counts:",
    ]
    lines.extend(
        f"- {name}: {count}" for name, count in report["counts"].items()
    )
    lines.append("")
    lines.append(f"Errors ({len(report['errors'])}):")
    lines.extend(f"- {item}" for item in report["errors"])
    lines.append("")
    lines.append(f"Warnings ({len(report['warnings'])}):")
    lines.extend(f"- {item}" for item in report["warnings"])
    lines.append("")
    lines.append("Pending annotations are not treated as validation errors.")
    text_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, text_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--expected-snapshots", type=int)
    parser.add_argument("--expected-wayback", type=int)
    parser.add_argument("--expected-commoncrawl", type=int)
    parser.add_argument("--strict-target", action="store_true")
    args = parser.parse_args()
    if args.strict_target and all(value is None for value in (
        args.expected_snapshots,
        args.expected_wayback,
        args.expected_commoncrawl,
    )):
        parser.error(
            "--strict-target requires at least one explicit --expected-* count; "
            "Dataset B targets are not assumed to be observed counts."
        )
    report = validate_dataset(
        args.dataset_dir,
        expected_snapshots=args.expected_snapshots,
        expected_wayback=args.expected_wayback,
        expected_commoncrawl=args.expected_commoncrawl,
    )
    json_path, text_path = write_validation_report(
        args.dataset_dir.resolve(), report
    )
    print(f"DATASET B VALIDATION {report['status']}")
    print(json.dumps(report["counts"], indent=2))
    for message in report["errors"]:
        print("[ERROR]", message)
    for message in report["warnings"]:
        print("[WARNING]", message)
    print(f"Validation JSON: {json_path}")
    print(f"Validation text: {text_path}")
    return 1 if report["status"] == "ERROR" else 0


if __name__ == "__main__":
    raise SystemExit(main())
