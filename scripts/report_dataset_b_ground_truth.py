"""Write auditable coverage reports for Dataset B labels and integrity reviews."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"

ENTITY_FIELDS = [
    "entity_id", "canonical_name", "scope_status", "snapshot_count",
    "event_candidate_count", "documented_event_source_count",
    "event_review_assignment_status", "event_reviews_submitted",
    "event_adjudications", "final_events", "duplicate_candidates",
    "duplicate_reviews_submitted", "duplicate_adjudications",
]
EVENT_CANDIDATE_FIELDS = [
    "candidate_id", "entity_id", "event_type", "candidate_event_time",
    "candidate_event_end_time", "temporal_precision", "source_title",
    "source_uri", "source_publication_date", "evidence_quote", "candidate_status",
    "reviewer_a_id", "reviewer_a_status", "reviewer_a_submitted_at",
    "reviewer_b_id", "reviewer_b_status", "reviewer_b_submitted_at",
    "adjudication_outcome", "final_ground_truth_status", "notes",
]
EVENT_REVIEW_FIELDS = [
    "candidate_id", "entity_id", "reviewer_a_id", "reviewer_a_status",
    "reviewer_a_submitted_at", "reviewer_b_id", "reviewer_b_status",
    "reviewer_b_submitted_at", "independent_pair_complete",
]
ADJUDICATION_FIELDS = [
    "candidate_id", "entity_id", "reviewer_a_id", "reviewer_a_decision",
    "reviewer_b_id", "reviewer_b_decision", "adjudicator_id", "outcome",
    "event_type", "event_time", "event_end_time", "temporal_precision",
    "source_title", "source_uri", "source_publication_date", "evidence_quote",
    "rationale", "adjudicated_at", "final_event_present",
]
DUPLICATE_FIELDS = [
    "duplicate_id", "artifact_id_1", "artifact_id_2", "annotation_status",
    "is_duplicate", "reviewer_a_id", "reviewer_a_decision",
    "reviewer_a_duplicate_type", "reviewer_a_rationale",
    "reviewer_a_submitted_at", "reviewer_b_id", "reviewer_b_decision",
    "reviewer_b_duplicate_type", "reviewer_b_rationale",
    "reviewer_b_submitted_at", "adjudicator_id", "adjudication_status",
    "adjudicated_duplicate_type", "adjudicated_at", "rationale",
]
HASH_FIELDS = [
    "artifact_id", "audit_status", "hash_match_status", "investigation_status",
    "manifest_sha256", "local_payload_sha256", "lf_normalized_sha256",
    "reacquired_html_sha256", "reacquired_payload_relation", "assessment",
]
SECONDARY_LABEL_FIELDS = [
    "label_type", "candidate_rows", "nonempty_ground_truth",
    "adjudicated_rows", "observed_entity_count", "scope_note",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _by_key(rows: list[dict[str, str]], key: str) -> dict[str, dict[str, str]]:
    indexed: dict[str, dict[str, str]] = {}
    for row in rows:
        value = row.get(key, "").strip()
        if not value:
            continue
        if value in indexed:
            raise ValueError(f"Duplicate {key} in coverage input: {value}")
        indexed[value] = row
    return indexed


def _decision_map(
    rows: list[dict[str, str]],
    key_field: str,
) -> dict[str, dict[str, dict[str, str]]]:
    result: dict[str, dict[str, dict[str, str]]] = defaultdict(dict)
    for row in rows:
        key = row.get(key_field, "").strip()
        reviewer = row.get("reviewer_id", "").strip()
        if key and reviewer:
            if reviewer in result[key]:
                raise ValueError(
                    f"Duplicate review for {key_field}={key!r} from {reviewer!r}"
                )
            result[key][reviewer] = row
    return result


def build_reports(dataset_dir: Path) -> dict[str, Any]:
    ground_truth = dataset_dir / "ground_truth"
    metadata = dataset_dir / "metadata"
    entities = read_csv(ground_truth / "entities.csv")
    proposals = read_csv(metadata / "proposed_case_studies.csv")
    snapshots = read_csv(metadata / "snapshots.csv")
    candidates = read_csv(ground_truth / "event_candidates.csv")
    assignments = _by_key(
        read_csv(ground_truth / "event_review_assignments.csv"), "entity_id"
    )
    event_reviews = read_csv(ground_truth / "event_review_decisions.csv")
    event_review_by_candidate = _decision_map(event_reviews, "candidate_id")
    event_adjudications = _by_key(
        read_csv(ground_truth / "event_adjudication_decisions.csv"), "candidate_id"
    )
    final_events = read_csv(ground_truth / "events.csv")
    duplicate_candidates = read_csv(ground_truth / "duplicate_labels.csv")
    duplicate_reviews = read_csv(ground_truth / "duplicate_review_decisions.csv")
    duplicate_review_by_id = _decision_map(duplicate_reviews, "duplicate_id")
    duplicate_adjudications = _by_key(
        read_csv(ground_truth / "duplicate_adjudications.csv"), "duplicate_id"
    )
    integrity = read_csv(metadata / "integrity_audit.csv")
    secondary_labels = {
        "entity": (
            read_csv(ground_truth / "entity_labels.csv"),
            ("artifact_id",),
            "true_entity_id",
        ),
        "entity_match": (
            read_csv(ground_truth / "entity_match_labels.csv"),
            ("artifact_id_1", "artifact_id_2"),
            "same_entity",
        ),
        "change": (
            read_csv(ground_truth / "change_labels.csv"),
            ("previous_artifact_id", "current_artifact_id"),
            "ground_truth",
        ),
        "metadata_quality": (
            read_csv(ground_truth / "metadata_quality_labels.csv"),
            ("artifact_id",),
            "ground_truth",
        ),
    }

    snapshot_counts = Counter(
        row.get("artifact_id", "").strip().split("_", 1)[0]
        for row in snapshots
        if row.get("artifact_id", "").strip()
    )
    candidates_by_entity: dict[str, list[dict[str, str]]] = defaultdict(list)
    for candidate in candidates:
        candidates_by_entity[candidate.get("entity_id", "").strip()].append(candidate)
    duplicates_by_entity: Counter[str] = Counter(
        row.get("artifact_id_1", "").strip().split("_", 1)[0]
        for row in duplicate_candidates
        if row.get("artifact_id_1", "").strip()
    )
    event_reviews_by_entity: Counter[str] = Counter(
        row.get("entity_id", "").strip() for row in event_reviews
    )
    duplicate_reviews_by_entity: Counter[str] = Counter()
    for row in duplicate_reviews:
        pair = next(
            (
                item for item in duplicate_candidates
                if item.get("duplicate_id", "").strip()
                == row.get("duplicate_id", "").strip()
            ),
            {},
        )
        entity_id = pair.get("artifact_id_1", "").strip().split("_", 1)[0]
        if entity_id:
            duplicate_reviews_by_entity[entity_id] += 1
    event_adjudications_by_entity = Counter(
        row.get("entity_id", "").strip() for row in event_adjudications.values()
    )
    final_events_by_entity = Counter(
        row.get("entity_id", "").strip() for row in final_events
    )
    duplicate_adjudications_by_entity: Counter[str] = Counter()
    for duplicate_id in duplicate_adjudications:
        pair = next(
            (
                item for item in duplicate_candidates
                if item.get("duplicate_id", "").strip() == duplicate_id
            ),
            {},
        )
        entity_id = pair.get("artifact_id_1", "").strip().split("_", 1)[0]
        if entity_id:
            duplicate_adjudications_by_entity[entity_id] += 1

    proposal_by_id = _by_key(proposals, "entity_id")

    def assigned_pair_complete(
        entity_id: str,
        reviews: dict[str, dict[str, dict[str, str]]],
        candidate_id: str,
    ) -> bool:
        assignment = assignments.get(entity_id, {})
        reviewer_ids = {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        }
        return (
            "" not in reviewer_ids
            and reviewer_ids.issubset(reviews.get(candidate_id, {}))
        )

    event_candidate_report: list[dict[str, Any]] = []
    event_review_report: list[dict[str, Any]] = []
    adjudication_report: list[dict[str, Any]] = []
    for candidate in candidates:
        candidate_id = candidate.get("candidate_id", "").strip()
        entity_id = candidate.get("entity_id", "").strip()
        assignment = assignments.get(entity_id, {})
        decisions = event_review_by_candidate.get(candidate_id, {})
        reviewer_a_id = assignment.get("reviewer_a_id", "").strip()
        reviewer_b_id = assignment.get("reviewer_b_id", "").strip()
        reviewer_a = decisions.get(reviewer_a_id, {})
        reviewer_b = decisions.get(reviewer_b_id, {})
        adjudication = event_adjudications.get(candidate_id, {})
        final_present = any(
            row.get("candidate_id", "").strip() == candidate_id
            for row in final_events
        )
        event_candidate_report.append({
            "candidate_id": candidate_id,
            "entity_id": entity_id,
            "event_type": candidate.get("event_type", ""),
            "candidate_event_time": candidate.get("candidate_event_time", ""),
            "candidate_event_end_time": candidate.get("candidate_event_end_time", ""),
            "temporal_precision": candidate.get("temporal_precision", ""),
            "source_title": candidate.get("source_title", ""),
            "source_uri": candidate.get("source_uri", ""),
            "source_publication_date": candidate.get("source_publication_date", ""),
            "evidence_quote": candidate.get("evidence_quote", ""),
            "candidate_status": candidate.get("candidate_status", ""),
            "reviewer_a_id": reviewer_a_id,
            "reviewer_a_status": reviewer_a.get("decision_status", "not_submitted"),
            "reviewer_a_submitted_at": reviewer_a.get("submitted_at", ""),
            "reviewer_b_id": reviewer_b_id,
            "reviewer_b_status": reviewer_b.get("decision_status", "not_submitted"),
            "reviewer_b_submitted_at": reviewer_b.get("submitted_at", ""),
            "adjudication_outcome": adjudication.get("outcome", "not_adjudicated"),
            "final_ground_truth_status": "adjudicated" if final_present else "not_adjudicated",
            "notes": candidate.get("notes", ""),
        })
        pair_complete = bool(reviewer_a and reviewer_b)
        event_review_report.append({
            "candidate_id": candidate_id,
            "entity_id": entity_id,
            "reviewer_a_id": reviewer_a_id,
            "reviewer_a_status": reviewer_a.get("decision_status", "not_submitted"),
            "reviewer_a_submitted_at": reviewer_a.get("submitted_at", ""),
            "reviewer_b_id": reviewer_b_id,
            "reviewer_b_status": reviewer_b.get("decision_status", "not_submitted"),
            "reviewer_b_submitted_at": reviewer_b.get("submitted_at", ""),
            "independent_pair_complete": str(pair_complete).lower(),
        })
        adjudication_report.append({
            "candidate_id": candidate_id,
            "entity_id": entity_id,
            "reviewer_a_id": adjudication.get("reviewer_a_id", ""),
            "reviewer_a_decision": adjudication.get("reviewer_a_decision", ""),
            "reviewer_b_id": adjudication.get("reviewer_b_id", ""),
            "reviewer_b_decision": adjudication.get("reviewer_b_decision", ""),
            "adjudicator_id": adjudication.get("adjudicator_id", ""),
            "outcome": adjudication.get("outcome", "not_adjudicated"),
            "event_type": adjudication.get("event_type", ""),
            "event_time": adjudication.get("event_time", ""),
            "event_end_time": adjudication.get("event_end_time", ""),
            "temporal_precision": adjudication.get("temporal_precision", ""),
            "source_title": adjudication.get("source_title", ""),
            "source_uri": adjudication.get("source_uri", ""),
            "source_publication_date": adjudication.get("source_publication_date", ""),
            "evidence_quote": adjudication.get("evidence_quote", ""),
            "rationale": adjudication.get("rationale", ""),
            "adjudicated_at": adjudication.get("adjudicated_at", ""),
            "final_event_present": str(final_present).lower(),
        })

    entity_report: list[dict[str, Any]] = []
    for entity in entities:
        entity_id = entity.get("entity_id", "").strip()
        proposal = proposal_by_id.get(entity_id, {})
        snapshot_count = snapshot_counts[entity_id]
        scoped_proposal_status = proposal.get("archive_status", "")
        scope_status = (
            "collected"
            if snapshot_count
            else scoped_proposal_status or "not_collected"
        )
        assigned = assignments.get(entity_id, {})
        assigned_ids = all(
            assigned.get(field, "").strip()
            for field in ("reviewer_a_id", "reviewer_b_id", "adjudicator_id")
        )
        assigned_values = {
            assigned.get(field, "").strip().casefold()
            for field in ("reviewer_a_id", "reviewer_b_id", "adjudicator_id")
        }
        placeholder_ids = assigned_values in (
            {"reviewer a", "reviewer b", "adjudicator"},
            {"reviewer 1", "reviewer 2", "adjudicator"},
        )
        entity_candidates = candidates_by_entity.get(entity_id, [])
        if not snapshot_count:
            review_status = "not_applicable_pending_collection"
        elif not entity_candidates:
            review_status = "no_event_candidates_documented"
        elif all(
            item.get("candidate_id", "") in event_adjudications
            for item in entity_candidates
        ):
            review_status = "adjudication_complete"
        elif all(
            assigned_pair_complete(
                entity_id,
                event_review_by_candidate,
                item.get("candidate_id", "").strip(),
            )
            for item in entity_candidates
        ):
            review_status = "pending_adjudication"
        else:
            review_status = (
                "pending_adjudication"
                if event_adjudications_by_entity[entity_id]
                else "pending_independent_reviews"
            )
        source_count = len({
            item.get("source_uri", "").strip()
            for item in entity_candidates
            if item.get("source_uri", "").strip()
        })
        entity_report.append({
            "entity_id": entity_id,
            "canonical_name": entity.get("canonical_name", ""),
            "scope_status": scope_status,
            "snapshot_count": snapshot_count,
            "event_candidate_count": len(entity_candidates),
            "documented_event_source_count": source_count,
            "event_review_assignment_status": (
                "placeholder_ids"
                if assigned_ids and placeholder_ids
                else "assigned"
                if assigned_ids
                else "not_assigned"
            ),
            "event_reviews_submitted": event_reviews_by_entity[entity_id],
            "event_adjudications": event_adjudications_by_entity[entity_id],
            "final_events": final_events_by_entity[entity_id],
            "duplicate_candidates": duplicates_by_entity[entity_id],
            "duplicate_reviews_submitted": duplicate_reviews_by_entity[entity_id],
            "duplicate_adjudications": duplicate_adjudications_by_entity[entity_id],
            "review_status": review_status,
        })

    duplicate_report: list[dict[str, Any]] = []
    for candidate in duplicate_candidates:
        duplicate_id = candidate.get("duplicate_id", "").strip()
        entity_id = candidate.get("artifact_id_1", "").strip().split("_", 1)[0]
        assignment = assignments.get(entity_id, {})
        decisions = duplicate_review_by_id.get(duplicate_id, {})
        reviewer_a_id = assignment.get("reviewer_a_id", "").strip()
        reviewer_b_id = assignment.get("reviewer_b_id", "").strip()
        reviewer_a = decisions.get(reviewer_a_id, {})
        reviewer_b = decisions.get(reviewer_b_id, {})
        adjudication = duplicate_adjudications.get(duplicate_id, {})
        duplicate_report.append({
            "duplicate_id": duplicate_id,
            "artifact_id_1": candidate.get("artifact_id_1", ""),
            "artifact_id_2": candidate.get("artifact_id_2", ""),
            "annotation_status": candidate.get("annotation_status", ""),
            "is_duplicate": candidate.get("is_duplicate", ""),
            "reviewer_a_id": reviewer_a_id,
            "reviewer_a_decision": reviewer_a.get("duplicate_decision", "not_submitted"),
            "reviewer_a_duplicate_type": reviewer_a.get("duplicate_type", ""),
            "reviewer_a_rationale": reviewer_a.get("rationale", ""),
            "reviewer_a_submitted_at": reviewer_a.get("submitted_at", ""),
            "reviewer_b_id": reviewer_b_id,
            "reviewer_b_decision": reviewer_b.get("duplicate_decision", "not_submitted"),
            "reviewer_b_duplicate_type": reviewer_b.get("duplicate_type", ""),
            "reviewer_b_rationale": reviewer_b.get("rationale", ""),
            "reviewer_b_submitted_at": reviewer_b.get("submitted_at", ""),
            "adjudicator_id": adjudication.get("adjudicator_id", ""),
            "adjudication_status": "adjudicated" if adjudication else "not_adjudicated",
            "adjudicated_duplicate_type": adjudication.get("duplicate_type", ""),
            "adjudicated_at": adjudication.get("adjudicated_at", ""),
            "rationale": adjudication.get("rationale", ""),
        })

    hash_report = [{
        field: row.get(field, "")
        for field in HASH_FIELDS
    } for row in integrity]
    secondary_label_report = []
    secondary_label_counts = {}
    for label_type, (label_rows, artifact_fields, truth_field) in secondary_labels.items():
        observed_entities = {
            row.get(field, "").strip().split("_", 1)[0]
            for row in label_rows
            for field in artifact_fields
            if row.get(field, "").strip()
        }
        truth_count = sum(bool(row.get(truth_field, "").strip()) for row in label_rows)
        adjudicated_count = sum(
            row.get("annotation_status", "").strip() == "adjudicated"
            for row in label_rows
        )
        secondary_label_counts[label_type] = len(label_rows)
        secondary_label_report.append({
            "label_type": label_type,
            "candidate_rows": len(label_rows),
            "nonempty_ground_truth": truth_count,
            "adjudicated_rows": adjudicated_count,
            "observed_entity_count": len(observed_entities),
            "scope_note": (
                "No candidate labels recorded; do not infer negative labels for "
                "unannotated artifacts."
                if not label_rows
                else "Counts apply only to explicitly recorded candidate rows."
            ),
        })
    active_entity_ids = set(snapshot_counts)
    review_assignments_usable = all(
        all(
            assignments.get(entity_id, {}).get(field, "").strip()
            for field in ("reviewer_a_id", "reviewer_b_id", "adjudicator_id")
        )
        and len({
            assignments.get(entity_id, {}).get(field, "").strip()
            for field in ("reviewer_a_id", "reviewer_b_id", "adjudicator_id")
        }) == 3
        and {
            assignments.get(entity_id, {}).get(field, "").strip().casefold()
            for field in ("reviewer_a_id", "reviewer_b_id", "adjudicator_id")
        } not in (
            {"reviewer a", "reviewer b", "adjudicator"},
            {"reviewer 1", "reviewer 2", "adjudicator"},
        )
        for entity_id in active_entity_ids
    )
    event_candidate_ids = {
        row.get("candidate_id", "").strip()
        for row in candidates
        if row.get("candidate_id", "").strip()
    }
    duplicate_candidate_ids = {
        row.get("duplicate_id", "").strip()
        for row in duplicate_candidates
        if row.get("duplicate_id", "").strip()
    }
    recorded_candidates_complete = (
        bool(event_candidate_ids)
        and event_candidate_ids == set(event_adjudications)
        and duplicate_candidate_ids == set(duplicate_adjudications)
        and all(
            assigned_pair_complete(
                next(
                    (
                        item.get("entity_id", "").strip()
                        for item in candidates
                        if item.get("candidate_id", "").strip() == candidate_id
                    ),
                    "",
                ),
                event_review_by_candidate,
                candidate_id,
            )
            for candidate_id in event_candidate_ids
        )
        and all(
            assigned_pair_complete(
                next(
                    (
                        item.get("artifact_id_1", "").strip().split("_", 1)[0]
                        for item in duplicate_candidates
                        if item.get("duplicate_id", "").strip() == candidate_id
                    ),
                    "",
                ),
                duplicate_review_by_id,
                candidate_id,
            )
            for candidate_id in duplicate_candidate_ids
        )
        and review_assignments_usable
    )
    summary = {
        "entity_registry_count": len(entities),
        "collected_entity_count": sum(bool(snapshot_counts[row.get("entity_id", "")]) for row in entities),
        "pending_proposal_count": sum(
            row.get("archive_status", "") == "pending_archive_collection"
            for row in proposals
        ),
        "snapshot_count": len(snapshots),
        "event_candidate_count": len(candidates),
        "event_review_decision_count": len(event_reviews),
        "event_adjudication_count": len(event_adjudications),
        "final_event_count": len(final_events),
        "duplicate_candidate_count": len(duplicate_candidates),
        "duplicate_review_decision_count": len(duplicate_reviews),
        "duplicate_adjudication_count": len(duplicate_adjudications),
        "secondary_label_candidate_counts": secondary_label_counts,
        "integrity_audit_row_count": len(integrity),
        "review_assignments_usable": review_assignments_usable,
        "recorded_candidate_workflow_complete": recorded_candidates_complete,
        "scope_limit_note": (
            "This flag covers only recorded candidate rows; it does not prove "
            "exhaustive event discovery for each entity."
        ),
        "hash_match_status_counts": dict(sorted(Counter(
            row.get("hash_match_status", "missing") or "missing"
            for row in integrity
        ).items())),
    }
    return {
        "entity_coverage": entity_report,
        "event_candidate_coverage": event_candidate_report,
        "event_review_status": event_review_report,
        "event_adjudication_status": adjudication_report,
        "duplicate_review_status": duplicate_report,
        "secondary_label_coverage": secondary_label_report,
        "hash_mismatch_investigation": hash_report,
        "summary": summary,
    }


def write_reports(dataset_dir: Path, reports: dict[str, Any]) -> dict[str, Path]:
    metadata = dataset_dir / "metadata"
    specs = {
        "entity_coverage": ("entity_coverage.csv", ENTITY_FIELDS + ["review_status"]),
        "event_candidate_coverage": ("event_candidate_coverage.csv", EVENT_CANDIDATE_FIELDS),
        "event_review_status": ("event_review_status.csv", EVENT_REVIEW_FIELDS),
        "event_adjudication_status": ("event_adjudication_status.csv", ADJUDICATION_FIELDS),
        "duplicate_review_status": ("duplicate_review_status.csv", DUPLICATE_FIELDS),
        "secondary_label_coverage": (
            "secondary_label_coverage.csv", SECONDARY_LABEL_FIELDS
        ),
        "hash_mismatch_investigation": (
            "hash_mismatch_investigation.csv", HASH_FIELDS
        ),
    }
    paths: dict[str, Path] = {}
    for key, (filename, fields) in specs.items():
        path = metadata / filename
        write_csv(path, fields, reports[key])
        paths[key] = path
    summary_path = metadata / "ground_truth_coverage_summary.json"
    summary_path.write_text(
        json.dumps(reports["summary"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    paths["summary"] = summary_path
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    args = parser.parse_args()
    reports = build_reports(args.dataset_dir.resolve())
    paths = write_reports(args.dataset_dir.resolve(), reports)
    print(json.dumps(reports["summary"], ensure_ascii=False, indent=2))
    for path in paths.values():
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
