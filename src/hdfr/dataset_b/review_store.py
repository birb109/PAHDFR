"""Append-only SQLite storage and CSV exports for Dataset B human review."""

from __future__ import annotations

import csv
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


EVENT_DECISION_FIELDS = [
    "candidate_id",
    "entity_id",
    "reviewer_id",
    "decision_status",
    "event_type",
    "event_time",
    "event_end_time",
    "temporal_precision",
    "source_title",
    "source_uri",
    "source_publication_date",
    "evidence_quote",
    "rationale",
    "submitted_at",
]
DUPLICATE_DECISION_FIELDS = [
    "duplicate_id",
    "reviewer_id",
    "duplicate_decision",
    "duplicate_type",
    "rationale",
    "submitted_at",
]
ADJUDICATED_EVENT_FIELDS = [
    "candidate_id",
    "entity_id",
    "event_type",
    "event_time",
    "event_end_time",
    "temporal_precision",
    "evidence_source_uri",
    "source_title",
    "source_publication_date",
    "evidence_quote",
    "reviewer_a_id",
    "reviewer_a_decision",
    "reviewer_b_id",
    "reviewer_b_decision",
    "adjudicator_id",
    "adjudication_status",
    "adjudication_rationale",
    "adjudicated_at",
]
GROUND_TRUTH_FIELDS = [
    "entity_id",
    "event_id",
    "event_type",
    "event_time",
    "event_end_time",
    "temporal_precision",
    "evidence_source_uri",
    "source_title",
    "source_publication_date",
    "evidence_quote",
    "reviewer_a_id",
    "reviewer_a_decision",
    "reviewer_b_id",
    "reviewer_b_decision",
    "adjudicator_id",
    "verification_status",
]

EVENT_DECISIONS = {"verified", "unknown", "unresolved", "not_event"}
DUPLICATE_DECISIONS = {"duplicate", "not_duplicate", "uncertain", "needs_more_evidence"}
DUPLICATE_TYPES = {
    "exact_byte_duplicate",
    "normalized_content_duplicate",
    "near_duplicate",
    "non_duplicate",
    "unresolved",
}
ADJUDICATION_OUTCOMES = {"accept", "reject", "request_more_evidence", "unresolved"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _date_matches_precision(value: str, precision: str) -> bool:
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
            datetime.strptime(value, "%Y-%m-%d")
        elif precision == "datetime":
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            return False
    except ValueError:
        return False
    return True


def _valid_http_uri(value: str) -> bool:
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    if not path.is_file():
        return [], []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_review_csv(
    path: Path,
    fields: list[str],
    rows: list[dict[str, Any]],
    key_fields: tuple[str, ...],
    mutable_fields: tuple[str, ...] = (),
    mutable_keys: set[tuple[str, ...]] | None = None,
    allow_fill_fields: set[str] | None = None,
) -> None:
    _, existing_rows = _read_csv(path)
    generated_by_key = {
        tuple(str(row.get(field, "")) for field in key_fields): row
        for row in rows
    }
    for existing in existing_rows:
        if not any(str(value).strip() for value in existing.values()):
            continue
        key = tuple(str(existing.get(field, "")) for field in key_fields)
        generated = generated_by_key.get(key)
        can_update_mutable_fields = key in (mutable_keys or set())
        if generated is None or any(
            str(existing.get(field, "")).strip()
            and str(existing.get(field, "")) != str(generated.get(field, ""))
            for field in fields
            if not (can_update_mutable_fields and field in mutable_fields)
            and not (
                field in (allow_fill_fields or set())
                and not str(existing.get(field, "")).strip()
            )
        ):
            raise ValueError(
                f"Refusing to overwrite review data in {path}; "
                f"record {key!r} is not represented by the SQLite review store."
            )
    _write_csv(path, fields, rows)


class DatasetBReviewStore:
    """Persist independent submissions and adjudications without overwriting them."""

    def __init__(
        self,
        database_path: str | Path = "data/hdfr.db",
        dataset_dir: str | Path = "data/dataset_b",
    ) -> None:
        self.database_path = Path(database_path).resolve()
        self.dataset_dir = Path(dataset_dir).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS dataset_b_event_reviews (
                    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    candidate_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    decision_status TEXT NOT NULL,
                    event_type TEXT NOT NULL DEFAULT '',
                    event_time TEXT NOT NULL DEFAULT '',
                    event_end_time TEXT NOT NULL DEFAULT '',
                    temporal_precision TEXT NOT NULL DEFAULT '',
                    source_title TEXT NOT NULL DEFAULT '',
                    source_uri TEXT NOT NULL DEFAULT '',
                    source_publication_date TEXT NOT NULL DEFAULT '',
                    evidence_quote TEXT NOT NULL DEFAULT '',
                    rationale TEXT NOT NULL,
                    submitted_at TEXT NOT NULL,
                    UNIQUE(candidate_id, reviewer_id)
                );
                CREATE TABLE IF NOT EXISTS dataset_b_duplicate_reviews (
                    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    duplicate_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    duplicate_decision TEXT NOT NULL,
                    duplicate_type TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    submitted_at TEXT NOT NULL,
                    UNIQUE(duplicate_id, reviewer_id)
                );
                CREATE TABLE IF NOT EXISTS dataset_b_event_adjudications (
                    adjudication_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    candidate_id TEXT NOT NULL UNIQUE,
                    entity_id TEXT NOT NULL,
                    adjudicator_id TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    event_type TEXT NOT NULL DEFAULT '',
                    event_time TEXT NOT NULL DEFAULT '',
                    event_end_time TEXT NOT NULL DEFAULT '',
                    temporal_precision TEXT NOT NULL DEFAULT '',
                    source_title TEXT NOT NULL DEFAULT '',
                    source_uri TEXT NOT NULL DEFAULT '',
                    source_publication_date TEXT NOT NULL DEFAULT '',
                    evidence_quote TEXT NOT NULL DEFAULT '',
                    rationale TEXT NOT NULL,
                    adjudicated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dataset_b_duplicate_adjudications (
                    adjudication_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    duplicate_id TEXT NOT NULL UNIQUE,
                    adjudicator_id TEXT NOT NULL,
                    is_duplicate INTEGER NOT NULL CHECK(is_duplicate IN (0, 1)),
                    duplicate_type TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    adjudicated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dataset_b_integrity_notes (
                    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    artifact_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    investigation_status TEXT NOT NULL,
                    evidence_uri TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                """
            )

    def _assignment(self, entity_id: str) -> dict[str, str]:
        _, rows = _read_csv(
            self.dataset_dir / "ground_truth" / "event_review_assignments.csv"
        )
        return next(
            (row for row in rows if row.get("entity_id", "").strip() == entity_id),
            {},
        )

    def _submit(
        self,
        table: str,
        fields: list[str],
        values: dict[str, Any],
        unique_description: str,
    ) -> None:
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        try:
            with self.connect() as connection:
                connection.execute(
                    f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
                    [values[field] for field in fields],
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                f"{unique_description} already exists; submitted reviews are immutable."
            ) from exc

    def submit_event_review(self, values: dict[str, str]) -> None:
        decision = values.get("decision_status", "").strip()
        if decision not in EVENT_DECISIONS:
            raise ValueError(f"Unsupported event decision: {decision}")
        required = ("candidate_id", "entity_id", "reviewer_id", "rationale")
        if any(not values.get(field, "").strip() for field in required):
            raise ValueError("Candidate, entity, reviewer, and rationale are required.")
        _, candidates = _read_csv(
            self.dataset_dir / "ground_truth" / "event_candidates.csv"
        )
        candidate = next(
            (
                row for row in candidates
                if row.get("candidate_id", "").strip()
                == values["candidate_id"].strip()
            ),
            None,
        )
        if not candidate or candidate.get("entity_id", "").strip() != values["entity_id"].strip():
            raise ValueError("Review does not reference a configured event candidate.")
        assignment = self._assignment(values["entity_id"].strip())
        if values["reviewer_id"].strip() not in {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}:
            raise ValueError("Reviewer ID is not assigned to this entity.")
        if decision == "verified" and any(
            not values.get(field, "").strip()
            for field in (
                "event_type", "event_time", "source_title",
                "source_publication_date", "source_uri", "evidence_quote",
            )
        ):
            raise ValueError(
                "Verified requires an event type, event time, source URI, and evidence quote."
            )
        if decision == "verified":
            if not _date_matches_precision(
                values.get("event_time", ""),
                values.get("temporal_precision", ""),
            ):
                raise ValueError("Verified event time does not match temporal precision.")
            if not _date_matches_precision(
                values.get("source_publication_date", ""), "day"
            ):
                raise ValueError("Verified review needs a valid source publication date.")
            if not _valid_http_uri(values.get("source_uri", "")):
                raise ValueError("Verified event requires a valid HTTP(S) source URI.")
        record = {field: values.get(field, "").strip() for field in EVENT_DECISION_FIELDS}
        record["submitted_at"] = _utc_now()
        self._submit(
            "dataset_b_event_reviews",
            EVENT_DECISION_FIELDS,
            record,
            f"Review by {record['reviewer_id']} for {record['candidate_id']}",
        )

    def submit_duplicate_review(self, values: dict[str, str]) -> None:
        decision = values.get("duplicate_decision", "").strip()
        duplicate_type = values.get("duplicate_type", "").strip()
        required = ("duplicate_id", "reviewer_id", "rationale")
        if any(not values.get(field, "").strip() for field in required):
            raise ValueError("Duplicate candidate, reviewer, and rationale are required.")
        _, candidates = _read_csv(
            self.dataset_dir / "ground_truth" / "duplicate_labels.csv"
        )
        candidate = next(
            (
                row for row in candidates
                if row.get("duplicate_id", "").strip()
                == values["duplicate_id"].strip()
            ),
            None,
        )
        if not candidate:
            raise ValueError("Review references an unknown duplicate candidate.")
        entity_id = candidate.get("artifact_id_1", "").split("_", 1)[0]
        assignment = self._assignment(entity_id)
        if values["reviewer_id"].strip() not in {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}:
            raise ValueError("Reviewer ID is not assigned to this entity.")
        if decision not in DUPLICATE_DECISIONS:
            raise ValueError(f"Unsupported duplicate decision: {decision}")
        if duplicate_type not in DUPLICATE_TYPES:
            raise ValueError(f"Unsupported duplicate type: {duplicate_type}")
        record = {field: values.get(field, "").strip() for field in DUPLICATE_DECISION_FIELDS}
        record["submitted_at"] = _utc_now()
        self._submit(
            "dataset_b_duplicate_reviews",
            DUPLICATE_DECISION_FIELDS,
            record,
            f"Review by {record['reviewer_id']} for {record['duplicate_id']}",
        )

    def submit_event_adjudication(self, values: dict[str, str]) -> None:
        outcome = values.get("outcome", "").strip()
        if outcome not in ADJUDICATION_OUTCOMES:
            raise ValueError(f"Unsupported adjudication outcome: {outcome}")
        required = ("candidate_id", "entity_id", "adjudicator_id", "rationale")
        if any(not values.get(field, "").strip() for field in required):
            raise ValueError("Candidate, entity, adjudicator, and rationale are required.")
        assignment = self._assignment(values["entity_id"].strip())
        assigned_reviewers = {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}
        if values["adjudicator_id"].strip() in assigned_reviewers:
            raise ValueError("Adjudicator must differ from both reviewers.")
        if values["adjudicator_id"].strip() != assignment.get(
            "adjudicator_id", ""
        ).strip():
            raise ValueError("Adjudicator ID does not match the entity assignment.")
        _, candidates = _read_csv(
            self.dataset_dir / "ground_truth" / "event_candidates.csv"
        )
        candidate = next(
            (
                row for row in candidates
                if row.get("candidate_id", "").strip()
                == values["candidate_id"].strip()
            ),
            None,
        )
        if not candidate or candidate.get("entity_id", "").strip() != values["entity_id"].strip():
            raise ValueError("Adjudication does not reference a configured candidate.")
        reviews = self.event_reviews(values["candidate_id"].strip())
        expected_reviewers = {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}
        submitted_reviewers = {row["reviewer_id"] for row in reviews}
        if len(expected_reviewers) != 2 or submitted_reviewers != expected_reviewers:
            raise ValueError(
                "Adjudication requires both assigned independent reviewer submissions."
            )
        if values["adjudicator_id"].strip() in expected_reviewers:
            raise ValueError("Adjudicator must differ from both reviewers.")
        if outcome == "accept" and any(
            not values.get(field, "").strip()
            for field in (
                "event_type", "event_time", "source_title",
                "source_publication_date", "source_uri", "evidence_quote",
            )
        ):
            raise ValueError(
                "Accept requires final event type, event time, source URI, and evidence quote."
            )
        if outcome == "accept":
            if not _date_matches_precision(
                values.get("event_time", ""),
                values.get("temporal_precision", ""),
            ):
                raise ValueError("Final event time does not match temporal precision.")
            if not _date_matches_precision(
                values.get("source_publication_date", ""), "day"
            ):
                raise ValueError("Accepted adjudication needs a valid source publication date.")
            if not _valid_http_uri(values.get("source_uri", "")):
                raise ValueError("Accepted adjudication requires a valid HTTP(S) source URI.")
        fields = [
            "candidate_id", "entity_id", "adjudicator_id", "outcome", "event_type",
            "event_time", "event_end_time", "temporal_precision", "source_title",
            "source_uri", "source_publication_date", "evidence_quote", "rationale",
            "adjudicated_at",
        ]
        record = {field: values.get(field, "").strip() for field in fields}
        record["adjudicated_at"] = _utc_now()
        self._submit(
            "dataset_b_event_adjudications",
            fields,
            record,
            f"Adjudication for {record['candidate_id']}",
        )

    def submit_duplicate_adjudication(self, values: dict[str, str]) -> None:
        duplicate_id = values.get("duplicate_id", "").strip()
        adjudicator_id = values.get("adjudicator_id", "").strip()
        rationale = values.get("rationale", "").strip()
        decision = values.get("is_duplicate", "").strip().casefold()
        duplicate_type = values.get("duplicate_type", "").strip()
        if not duplicate_id or not adjudicator_id or not rationale:
            raise ValueError("Duplicate candidate, adjudicator, and rationale are required.")
        if decision not in {"true", "false"}:
            raise ValueError("Adjudication must explicitly choose true or false.")
        if duplicate_type not in DUPLICATE_TYPES:
            raise ValueError(f"Unsupported duplicate type: {duplicate_type}")
        _, candidates = _read_csv(
            self.dataset_dir / "ground_truth" / "duplicate_labels.csv"
        )
        candidate = next(
            (row for row in candidates if row.get("duplicate_id", "").strip() == duplicate_id),
            None,
        )
        if not candidate:
            raise ValueError("Adjudication references an unknown duplicate candidate.")
        entity_id = candidate.get("artifact_id_1", "").split("_", 1)[0]
        assignment = self._assignment(entity_id)
        assigned_reviewers = {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}
        if adjudicator_id in assigned_reviewers:
            raise ValueError("Adjudicator must differ from both reviewers.")
        if adjudicator_id != assignment.get("adjudicator_id", "").strip():
            raise ValueError("Adjudicator ID does not match the entity assignment.")
        reviews = self.duplicate_reviews(duplicate_id)
        reviewer_ids = {row["reviewer_id"] for row in reviews}
        expected_reviewers = {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
        } - {""}
        if (
            len(expected_reviewers) != 2
            or reviewer_ids != expected_reviewers
            or any(
                row["duplicate_decision"] not in {"duplicate", "not_duplicate"}
                for row in reviews
            )
        ):
            raise ValueError(
                "Adjudication requires two independent binary reviewer decisions."
            )
        if adjudicator_id in expected_reviewers:
            raise ValueError("Adjudicator must differ from both reviewers.")
        record = {
            "duplicate_id": duplicate_id,
            "adjudicator_id": adjudicator_id,
            "is_duplicate": 1 if decision == "true" else 0,
            "duplicate_type": duplicate_type,
            "rationale": rationale,
            "adjudicated_at": _utc_now(),
        }
        fields = list(record)
        self._submit(
            "dataset_b_duplicate_adjudications",
            fields,
            record,
            f"Adjudication for {duplicate_id}",
        )

    def add_integrity_note(self, values: dict[str, str]) -> None:
        required = ("artifact_id", "reviewer_id", "investigation_status", "note")
        if any(not values.get(field, "").strip() for field in required):
            raise ValueError("Artifact, reviewer, status, and note are required.")
        if values["investigation_status"] not in {
            "resolved", "unresolved", "requires_reacquisition", "requires_manual_review"
        }:
            raise ValueError("Unsupported integrity investigation status.")
        _, snapshots = _read_csv(self.dataset_dir / "metadata" / "snapshots.csv")
        artifact = next(
            (
                row for row in snapshots
                if row.get("artifact_id", "").strip()
                == values["artifact_id"].strip()
            ),
            None,
        )
        if not artifact:
            raise ValueError("Integrity note references an unknown artifact.")
        entity_id = values["artifact_id"].strip().split("_", 1)[0]
        assignment = self._assignment(entity_id)
        if values["reviewer_id"].strip() not in {
            assignment.get("reviewer_a_id", "").strip(),
            assignment.get("reviewer_b_id", "").strip(),
            assignment.get("adjudicator_id", "").strip(),
        } - {""}:
            raise ValueError("Reviewer ID is not assigned to this entity.")
        record = {
            "artifact_id": values["artifact_id"].strip(),
            "reviewer_id": values["reviewer_id"].strip(),
            "investigation_status": values["investigation_status"].strip(),
            "evidence_uri": values.get("evidence_uri", "").strip(),
            "note": values["note"].strip(),
            "recorded_at": _utc_now(),
        }
        self._submit(
            "dataset_b_integrity_notes",
            list(record),
            record,
            f"Integrity note for {record['artifact_id']} by {record['reviewer_id']}",
        )

    def _rows(self, table: str, where: str = "", params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        query = f"SELECT * FROM {table}"
        if where:
            query += " WHERE " + where
        query += " ORDER BY 1"
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(query, params)]

    def event_reviews(self, candidate_id: str | None = None) -> list[dict[str, Any]]:
        if candidate_id:
            return self._rows(
                "dataset_b_event_reviews",
                "candidate_id = ?",
                (candidate_id,),
            )
        return self._rows("dataset_b_event_reviews")

    def duplicate_reviews(self, duplicate_id: str | None = None) -> list[dict[str, Any]]:
        if duplicate_id:
            return self._rows(
                "dataset_b_duplicate_reviews",
                "duplicate_id = ?",
                (duplicate_id,),
            )
        return self._rows("dataset_b_duplicate_reviews")

    def event_adjudications(self) -> list[dict[str, Any]]:
        return self._rows("dataset_b_event_adjudications")

    def duplicate_adjudications(self) -> list[dict[str, Any]]:
        return self._rows("dataset_b_duplicate_adjudications")

    def integrity_notes(self) -> list[dict[str, Any]]:
        return self._rows("dataset_b_integrity_notes")

    def export_outputs(self) -> dict[str, Path]:
        ground_truth = self.dataset_dir / "ground_truth"
        candidates_path = ground_truth / "event_candidates.csv"
        _, candidates = _read_csv(candidates_path)

        event_reviews = self.event_reviews()
        _write_review_csv(
            ground_truth / "event_review_decisions.csv",
            EVENT_DECISION_FIELDS,
            event_reviews,
            ("candidate_id", "reviewer_id"),
            allow_fill_fields={"submitted_at"},
        )

        event_adjudications = self.event_adjudications()
        event_review_by_candidate: dict[str, dict[str, dict[str, Any]]] = {}
        for row in event_reviews:
            event_review_by_candidate.setdefault(row["candidate_id"], {})[
                row["reviewer_id"]
            ] = row
        event_assignment = {
            row["entity_id"]: row
            for row in _read_csv(ground_truth / "event_review_assignments.csv")[1]
        }
        adjudicated_rows: list[dict[str, Any]] = []
        final_rows: list[dict[str, Any]] = []
        decision_audit_rows: list[dict[str, Any]] = []
        status_by_candidate: dict[str, str] = {}
        for adjudication in event_adjudications:
            status_by_candidate[adjudication["candidate_id"]] = {
                "accept": "verified",
                "reject": "rejected",
                "request_more_evidence": "needs_verification",
                "unresolved": "unresolved",
            }[adjudication["outcome"]]
            assignment = event_assignment.get(adjudication["entity_id"], {})
            pair = event_review_by_candidate.get(adjudication["candidate_id"], {})
            reviewer_a = pair.get(assignment.get("reviewer_a_id", ""), {})
            reviewer_b = pair.get(assignment.get("reviewer_b_id", ""), {})
            audit_record = {
                "candidate_id": adjudication["candidate_id"],
                "entity_id": adjudication["entity_id"],
                "reviewer_a_id": reviewer_a.get("reviewer_id", ""),
                "reviewer_a_decision": reviewer_a.get("decision_status", ""),
                "reviewer_b_id": reviewer_b.get("reviewer_id", ""),
                "reviewer_b_decision": reviewer_b.get("decision_status", ""),
                "adjudicator_id": adjudication["adjudicator_id"],
                "outcome": adjudication["outcome"],
                "rationale": adjudication["rationale"],
                "adjudicated_at": adjudication["adjudicated_at"],
            }
            decision_audit_rows.append(audit_record)
            if adjudication["outcome"] != "accept":
                continue
            row = {
                "candidate_id": adjudication["candidate_id"],
                "entity_id": adjudication["entity_id"],
                "event_type": adjudication["event_type"],
                "event_time": adjudication["event_time"],
                "event_end_time": adjudication["event_end_time"],
                "temporal_precision": adjudication["temporal_precision"],
                "evidence_source_uri": adjudication["source_uri"],
                "source_title": adjudication["source_title"],
                "source_publication_date": adjudication["source_publication_date"],
                "evidence_quote": adjudication["evidence_quote"],
                "reviewer_a_id": reviewer_a.get("reviewer_id", ""),
                "reviewer_a_decision": reviewer_a.get("decision_status", ""),
                "reviewer_b_id": reviewer_b.get("reviewer_id", ""),
                "reviewer_b_decision": reviewer_b.get("decision_status", ""),
                "adjudicator_id": adjudication["adjudicator_id"],
                "adjudication_status": "adjudicated",
                "adjudication_rationale": adjudication["rationale"],
                "adjudicated_at": adjudication["adjudicated_at"],
            }
            adjudicated_rows.append(row)
            final_rows.append({
                "entity_id": row["entity_id"],
                "event_id": row["candidate_id"],
                "event_type": row["event_type"],
                "event_time": row["event_time"],
                "event_end_time": row["event_end_time"],
                "temporal_precision": row["temporal_precision"],
                "evidence_source_uri": row["evidence_source_uri"],
                "source_title": row["source_title"],
                "source_publication_date": row["source_publication_date"],
                "evidence_quote": row["evidence_quote"],
                "reviewer_a_id": row["reviewer_a_id"],
                "reviewer_a_decision": row["reviewer_a_decision"],
                "reviewer_b_id": row["reviewer_b_id"],
                "reviewer_b_decision": row["reviewer_b_decision"],
                "adjudicator_id": row["adjudicator_id"],
                "verification_status": "verified",
            })

        for candidate in candidates:
            if candidate.get("candidate_id") in status_by_candidate:
                candidate["candidate_status"] = status_by_candidate[candidate["candidate_id"]]
        candidate_fields = [
            "candidate_id", "entity_id", "event_type", "candidate_event_time",
            "candidate_event_end_time", "temporal_precision", "source_title",
            "source_uri", "source_publication_date", "evidence_quote",
            "candidate_status", "discovery_method", "notes",
        ]
        _write_csv(candidates_path, candidate_fields, candidates)
        _write_review_csv(
            ground_truth / "adjudicated_events.csv",
            ADJUDICATED_EVENT_FIELDS,
            adjudicated_rows,
            ("candidate_id",),
        )
        _write_review_csv(
            ground_truth / "event_adjudication_decisions.csv",
            [
                "candidate_id", "entity_id", "reviewer_a_id",
                "reviewer_a_decision", "reviewer_b_id", "reviewer_b_decision",
                "adjudicator_id", "outcome", "rationale", "adjudicated_at",
            ],
            decision_audit_rows,
            ("candidate_id",),
        )
        _write_review_csv(
            ground_truth / "dataset_b_ground_truth.csv",
            GROUND_TRUTH_FIELDS,
            final_rows,
            ("event_id",),
        )

        legacy_event_fields, _ = _read_csv(ground_truth / "events.csv")
        if not legacy_event_fields:
            legacy_event_fields = [
                "event_id", "candidate_id", "entity_id", "event_type", "event_date",
                "event_end_date", "temporal_precision", "previous_value", "new_value",
                "description", "citation_uri", "source_title", "source_publication_date",
                "evidence_quote", "reviewer_1_id", "reviewer_2_id", "adjudicator_id",
                "adjudication_status", "verification_status",
            ]
        legacy_events = [{
            "event_id": row["event_id"],
            "candidate_id": row["event_id"],
            "entity_id": row["entity_id"],
            "event_type": row["event_type"],
            "event_date": row["event_time"],
            "event_end_date": row["event_end_time"],
            "temporal_precision": row["temporal_precision"],
            "previous_value": "",
            "new_value": "",
            "description": row.get("adjudication_rationale", ""),
            "citation_uri": row["evidence_source_uri"],
            "source_title": row["source_title"],
            "source_publication_date": row["source_publication_date"],
            "evidence_quote": row["evidence_quote"],
            "reviewer_1_id": row["reviewer_a_id"],
            "reviewer_2_id": row["reviewer_b_id"],
            "adjudicator_id": row["adjudicator_id"],
            "adjudication_status": "adjudicated",
            "verification_status": "verified",
        } for row in final_rows]
        _write_review_csv(
            ground_truth / "events.csv",
            legacy_event_fields,
            legacy_events,
            ("event_id",),
        )

        duplicate_labels_path = ground_truth / "duplicate_labels.csv"
        duplicate_fields, duplicate_labels = _read_csv(duplicate_labels_path)
        duplicate_reviews = self.duplicate_reviews()
        duplicate_adjudications = {
            row["duplicate_id"]: row for row in self.duplicate_adjudications()
        }
        assignment = {
            row["entity_id"]: row
            for row in _read_csv(ground_truth / "event_review_assignments.csv")[1]
        }
        decisions_by_pair: dict[str, dict[str, dict[str, Any]]] = {}
        for row in duplicate_reviews:
            decisions_by_pair.setdefault(row["duplicate_id"], {})[
                row["reviewer_id"]
            ] = row
        for row in duplicate_labels:
            duplicate_id = row.get("duplicate_id", "")
            reviews = decisions_by_pair.get(duplicate_id, {})
            artifact_id = row.get("artifact_id_1", "")
            entity_id = artifact_id.split("_", 1)[0]
            roles = assignment.get(entity_id, {})
            reviewer_a = reviews.get(roles.get("reviewer_a_id", ""), {})
            reviewer_b = reviews.get(roles.get("reviewer_b_id", ""), {})
            row["reviewer_a_id"] = reviewer_a.get(
                "reviewer_id", roles.get("reviewer_a_id", "")
            )
            row["reviewer_a_decision"] = (
                "duplicate" if reviewer_a.get("duplicate_decision") == "duplicate"
                else "not_duplicate"
                if reviewer_a.get("duplicate_decision") == "not_duplicate"
                else ""
            )
            row["reviewer_b_id"] = reviewer_b.get(
                "reviewer_id", roles.get("reviewer_b_id", "")
            )
            row["reviewer_b_decision"] = (
                "duplicate" if reviewer_b.get("duplicate_decision") == "duplicate"
                else "not_duplicate"
                if reviewer_b.get("duplicate_decision") == "not_duplicate"
                else ""
            )
            adjudication = duplicate_adjudications.get(duplicate_id)
            if adjudication:
                row["is_duplicate"] = str(bool(adjudication["is_duplicate"])).lower()
                row["duplicate_type"] = adjudication["duplicate_type"]
                row["annotation_status"] = "adjudicated"
                row["adjudicator_id"] = adjudication["adjudicator_id"]
                row["annotator"] = adjudication["adjudicator_id"]
            elif len(reviews) >= 2:
                decisions = {review["duplicate_decision"] for review in reviews.values()}
                row["annotation_status"] = (
                    "independently_reviewed" if len(decisions) == 1 else "disagreement"
                )
                row["is_duplicate"] = ""
            elif reviews:
                row["annotation_status"] = "pending"
                row["is_duplicate"] = ""
        if duplicate_fields:
            _write_review_csv(
                duplicate_labels_path,
                duplicate_fields,
                duplicate_labels,
                ("duplicate_id",),
                (
                    "is_duplicate",
                    "duplicate_type",
                    "annotation_status",
                    "reviewer_a_decision",
                    "reviewer_b_decision",
                    "adjudicator_id",
                    "annotator",
                ),
                {
                    (duplicate_id,)
                    for duplicate_id in (
                        set(decisions_by_pair) | set(duplicate_adjudications)
                    )
                },
            )
        _write_review_csv(
            ground_truth / "duplicate_review_decisions.csv",
            DUPLICATE_DECISION_FIELDS,
            duplicate_reviews,
            ("duplicate_id", "reviewer_id"),
        )
        duplicate_adjudication_fields = [
            "duplicate_id", "adjudicator_id", "is_duplicate", "duplicate_type",
            "rationale", "adjudicated_at",
        ]
        _write_review_csv(
            ground_truth / "duplicate_adjudications.csv",
            duplicate_adjudication_fields,
            [{
                **row,
                "is_duplicate": str(bool(row["is_duplicate"])).lower(),
            } for row in duplicate_adjudications.values()],
            ("duplicate_id",),
        )
        integrity_note_fields = [
            "artifact_id", "reviewer_id", "investigation_status", "evidence_uri",
            "note", "recorded_at",
        ]
        _write_review_csv(
            self.dataset_dir / "metadata" / "integrity_investigation_notes.csv",
            integrity_note_fields,
            self.integrity_notes(),
            ("artifact_id", "reviewer_id", "recorded_at"),
        )
        return {
            "event_candidates": candidates_path,
            "event_decisions": ground_truth / "event_review_decisions.csv",
            "adjudicated_events": ground_truth / "adjudicated_events.csv",
            "event_adjudication_decisions": ground_truth / "event_adjudication_decisions.csv",
            "verified_ground_truth": ground_truth / "dataset_b_ground_truth.csv",
            "duplicate_labels": duplicate_labels_path,
            "duplicate_decisions": ground_truth / "duplicate_review_decisions.csv",
            "duplicate_adjudications": ground_truth / "duplicate_adjudications.csv",
            "integrity_notes": self.dataset_dir / "metadata" / "integrity_investigation_notes.csv",
        }
