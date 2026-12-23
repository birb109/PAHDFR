"""Dataset B annotation and integrity-review panels for the existing Streamlit app."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import streamlit as st

from src.hdfr.dataset_b.review_store import DatasetBReviewStore


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _assignment_map(dataset_dir: Path) -> dict[str, dict[str, str]]:
    rows = _read_csv(dataset_dir / "ground_truth" / "event_review_assignments.csv")
    return {row.get("entity_id", ""): row for row in rows}


def _valid_date_precision(value: str, precision: str) -> bool:
    value = value.strip()
    if not value:
        return False
    if precision == "year":
        return bool(re.fullmatch(r"\d{4}", value))
    if precision == "month":
        return bool(re.fullmatch(r"\d{4}-\d{2}", value))
    if precision == "day":
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
    if precision == "datetime":
        try:
            from datetime import datetime

            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return True
        except ValueError:
            return False
    return False


def _event_candidates(dataset_dir: Path) -> list[dict[str, str]]:
    return _read_csv(dataset_dir / "ground_truth" / "event_candidates.csv")


def _next_candidate_id(rows: list[dict[str, str]]) -> str:
    numbers = []
    for row in rows:
        match = re.fullmatch(r"EV-CAND-(\d+)", row.get("candidate_id", ""))
        if match:
            numbers.append(int(match.group(1)))
    return f"EV-CAND-{max(numbers, default=0) + 1:04d}"


def _render_candidate_intake(dataset_dir: Path) -> None:
    st.markdown("#### Add an event candidate")
    st.caption(
        "Enter only a candidate backed by an independent public source. "
        "Archive capture dates are not event dates. Candidates are not ground truth."
    )
    entities = _read_csv(dataset_dir / "ground_truth" / "entities.csv")
    entity_options = {
        f"{row['entity_id']} · {row['canonical_name']}": row["entity_id"]
        for row in entities
    }
    if not entity_options:
        st.warning("No Dataset B entities are configured.")
        return
    with st.form("dataset_b_add_event_candidate"):
        entity_label = st.selectbox("Entity", list(entity_options))
        event_type = st.text_input("Candidate event type")
        event_time = st.text_input("Candidate event time (leave blank if unknown)")
        precision = st.selectbox(
            "Temporal precision",
            ["unknown", "year", "month", "day", "datetime"],
        )
        source_title = st.text_input("Official source title")
        source_uri = st.text_input("Official source URL")
        source_publication_date = st.text_input("Source publication date")
        quote = st.text_area("Evidence quote")
        notes = st.text_area("Discovery notes")
        submitted = st.form_submit_button("Save candidate as pending")
    if not submitted:
        return
    parsed_uri = urlparse(source_uri.strip())
    if parsed_uri.scheme not in {"https", "http"} or not parsed_uri.netloc:
        st.error("Enter a valid public HTTP(S) source URL.")
        return
    if not source_title.strip() or not quote.strip() or not event_type.strip():
        st.error("Event type, source title, and evidence quote are required.")
        return
    if event_time.strip() and not _valid_date_precision(event_time, precision):
        st.error("Candidate time does not match the selected temporal precision.")
        return
    if not event_time.strip() and precision != "unknown":
        st.error("Use temporal precision 'unknown' when no candidate date is recorded.")
        return
    path = dataset_dir / "ground_truth" / "event_candidates.csv"
    fields = [
        "candidate_id", "entity_id", "event_type", "candidate_event_time",
        "candidate_event_end_time", "temporal_precision", "source_title", "source_uri",
        "source_publication_date", "evidence_quote", "candidate_status",
        "discovery_method", "notes",
    ]
    rows = _event_candidates(dataset_dir)
    rows.append({
        "candidate_id": _next_candidate_id(rows),
        "entity_id": entity_options[entity_label],
        "event_type": event_type.strip(),
        "candidate_event_time": event_time.strip(),
        "candidate_event_end_time": "",
        "temporal_precision": precision,
        "source_title": source_title.strip(),
        "source_uri": source_uri.strip(),
        "source_publication_date": source_publication_date.strip(),
        "evidence_quote": quote.strip(),
        "candidate_status": "pending",
        "discovery_method": "manual_official_source",
        "notes": notes.strip(),
    })
    _write_csv(path, fields, rows)
    st.success("Candidate saved with pending status; it is not verified ground truth.")


def _render_event_review(dataset_dir: Path, store: DatasetBReviewStore) -> None:
    candidates = _event_candidates(dataset_dir)
    assignments = _assignment_map(dataset_dir)
    _render_candidate_intake(dataset_dir)
    if not candidates:
        st.info("No event candidates exist yet. Candidate intake does not create labels automatically.")
        return
    st.markdown("#### Independent event review")
    candidate_options = {
        f"{row['candidate_id']} · {row['entity_id']} · {row.get('event_type', '')}": row
        for row in candidates
    }
    selected_label = st.selectbox(
        "Candidate",
        list(candidate_options),
        key="dataset_b_event_candidate",
    )
    candidate = candidate_options[selected_label]
    assignment = assignments.get(candidate["entity_id"], {})
    role = st.radio(
        "Reviewer slot",
        ["reviewer_a", "reviewer_b"],
        horizontal=True,
        key="dataset_b_event_reviewer_slot",
    )
    reviewer_id = assignment.get(f"{role}_id", "").strip()
    if not reviewer_id:
        st.warning(
            "This entity has no reviewer assigned in event_review_assignments.csv. "
            "Assign reviewers before collecting a decision."
        )
        return
    st.caption(f"Assigned reviewer ID: {reviewer_id}")
    own_review = next(
        (
            row for row in store.event_reviews(candidate["candidate_id"])
            if row["reviewer_id"] == reviewer_id
        ),
        None,
    )
    if own_review:
        st.info("Your submission is immutable in this UI. Only your own submitted record is shown.")
        st.json({key: own_review[key] for key in (
            "decision_status", "event_type", "event_time", "temporal_precision",
            "source_uri", "rationale", "submitted_at",
        )})
        return

    st.write({
        key: candidate.get(key, "")
        for key in (
            "event_type", "candidate_event_time", "temporal_precision",
            "source_title", "source_uri", "source_publication_date", "evidence_quote",
        )
    })
    with st.form("dataset_b_event_review"):
        decision = st.selectbox(
            "Decision",
            ["verified", "unknown", "unresolved", "not_event"],
        )
        event_type = st.text_input(
            "Reviewed event type", value=candidate.get("event_type", "")
        )
        event_time = ""
        event_end_time = ""
        default_precision = "unknown"
        if decision == "verified":
            event_time = st.text_input(
                "Reviewed event time",
                value=candidate.get("candidate_event_time", ""),
            )
            event_end_time = st.text_input("Reviewed event end time")
            default_precision = candidate.get("temporal_precision", "unknown")
        precision = st.selectbox(
            "Reviewed temporal precision",
            ["unknown", "year", "month", "day", "datetime"],
            index=(
                ["unknown", "year", "month", "day", "datetime"].index(
                    default_precision
                )
                if default_precision
                in ["unknown", "year", "month", "day", "datetime"]
                else 0
            ),
        )
        source_title = st.text_input(
            "Reviewed source title", value=candidate.get("source_title", "")
        )
        source_uri = st.text_input(
            "Reviewed source URL", value=candidate.get("source_uri", "")
        )
        source_publication_date = st.text_input(
            "Source publication date",
            value=candidate.get("source_publication_date", ""),
        )
        evidence_quote = st.text_area(
            "Evidence quote", value=candidate.get("evidence_quote", "")
        )
        rationale = st.text_area("Independent rationale")
        submitted = st.form_submit_button("Submit immutable review")
    if not submitted:
        return
    if decision == "verified" and not _valid_date_precision(event_time, precision):
        st.error("Verified event time must match its declared temporal precision.")
        return
    try:
        store.submit_event_review({
            "candidate_id": candidate["candidate_id"],
            "entity_id": candidate["entity_id"],
            "reviewer_id": reviewer_id,
            "decision_status": decision,
            "event_type": event_type,
            "event_time": event_time,
            "event_end_time": event_end_time,
            "temporal_precision": precision,
            "source_title": source_title,
            "source_uri": source_uri,
            "source_publication_date": source_publication_date,
            "evidence_quote": evidence_quote,
            "rationale": rationale,
        })
        store.export_outputs()
        st.success("Review stored. This view does not reveal the other reviewer's decision.")
    except (OSError, ValueError) as exc:
        st.error(str(exc))


def _snapshot_index(dataset_dir: Path) -> dict[str, dict[str, str]]:
    return {
        row.get("artifact_id", ""): row
        for row in _read_csv(dataset_dir / "metadata" / "snapshots.csv")
    }


def _render_duplicate_review(dataset_dir: Path, store: DatasetBReviewStore) -> None:
    candidates = _read_csv(dataset_dir / "ground_truth" / "duplicate_labels.csv")
    if not candidates:
        st.info("No duplicate candidates are available.")
        return
    assignments = _assignment_map(dataset_dir)
    snapshots = _snapshot_index(dataset_dir)
    options = {
        f"{row['duplicate_id']} · {row['artifact_id_1']} ↔ {row['artifact_id_2']}": row
        for row in candidates
    }
    selected_label = st.selectbox(
        "Duplicate candidate", list(options), key="dataset_b_duplicate_candidate"
    )
    pair = options[selected_label]
    pair_metadata = []
    raw_root = (dataset_dir / "raw").resolve()
    for artifact_id in (pair["artifact_id_1"], pair["artifact_id_2"]):
        row = snapshots.get(artifact_id, {})
        pair_metadata.append({
            "artifact_id": artifact_id,
            "source_uri": row.get("source_uri", ""),
            "archive_uri": row.get("archive_uri", ""),
            "capture_time": row.get("capture_time", ""),
            "archive_source": row.get("archive_source", ""),
            "content_hash": row.get("content_hash", ""),
            "source_payload_hash": row.get("source_payload_hash", ""),
            "content_hash_scope": row.get("content_hash_scope", ""),
        })
    st.dataframe(pair_metadata, use_container_width=True, hide_index=True)
    content_columns = st.columns(2)
    for column, artifact_id in zip(
        content_columns, (pair["artifact_id_1"], pair["artifact_id_2"])
    ):
        row = snapshots.get(artifact_id, {})
        path = (dataset_dir / row.get("html_path", "")).resolve()
        if path.is_relative_to(raw_root) and path.is_file():
            text = path.read_bytes()[:12000].decode("utf-8", errors="replace")
            column.caption(artifact_id)
            column.code(text, language="html", wrap_lines=True)
        else:
            column.warning(f"{artifact_id}: retained HTML is unavailable.")

    entity_id = pair["artifact_id_1"].split("_", 1)[0]
    assignment = assignments.get(entity_id, {})
    role = st.radio(
        "Reviewer slot",
        ["reviewer_a", "reviewer_b"],
        horizontal=True,
        key="dataset_b_duplicate_reviewer_slot",
    )
    reviewer_id = assignment.get(f"{role}_id", "").strip()
    if not reviewer_id:
        st.warning("Assign this entity's reviewer IDs before submitting duplicate reviews.")
        return
    st.caption(
        "Equal local hashes support byte equality of the displayed files only; "
        "they do not establish equality at other archive/storage layers."
    )
    own_review = next(
        (
            row for row in store.duplicate_reviews(pair["duplicate_id"])
            if row["reviewer_id"] == reviewer_id
        ),
        None,
    )
    if own_review:
        st.info("Your immutable submission is shown; the other reviewer's decision is hidden.")
        st.json(own_review)
        return
    with st.form("dataset_b_duplicate_review"):
        decision = st.selectbox(
            "Decision", ["duplicate", "not_duplicate", "uncertain", "needs_more_evidence"]
        )
        duplicate_type = st.selectbox(
            "Duplicate type",
            [
                "exact_byte_duplicate",
                "normalized_content_duplicate",
                "near_duplicate",
                "non_duplicate",
                "unresolved",
            ],
        )
        rationale = st.text_area("Independent rationale")
        submitted = st.form_submit_button("Submit immutable duplicate review")
    if not submitted:
        return
    try:
        store.submit_duplicate_review({
            "duplicate_id": pair["duplicate_id"],
            "reviewer_id": reviewer_id,
            "duplicate_decision": decision,
            "duplicate_type": duplicate_type,
            "rationale": rationale,
        })
        store.export_outputs()
        st.success("Review stored. No final duplicate label was inferred.")
    except (OSError, ValueError) as exc:
        st.error(str(exc))


def _render_adjudication(dataset_dir: Path, store: DatasetBReviewStore) -> None:
    st.markdown("#### Event adjudication")
    candidates = _event_candidates(dataset_dir)
    reviewed = [
        row for row in candidates
        if len({r["reviewer_id"] for r in store.event_reviews(row["candidate_id"])}) >= 2
    ]
    if reviewed:
        options = {
            f"{row['candidate_id']} · {row['entity_id']}": row
            for row in reviewed
        }
        selected = st.selectbox(
            "Candidate with two independent reviews",
            list(options),
            key="dataset_b_event_adjudication_candidate",
        )
        candidate = options[selected]
        reviews = store.event_reviews(candidate["candidate_id"])
        st.dataframe(
            [
                {key: row.get(key, "") for key in (
                    "reviewer_id", "decision_status", "event_type", "event_time",
                    "source_uri", "evidence_quote", "rationale",
                )}
                for row in reviews
            ],
            use_container_width=True,
            hide_index=True,
        )
        with st.form("dataset_b_event_adjudication"):
            adjudicator_id = st.text_input("Adjudicator ID")
            outcome = st.selectbox(
                "Outcome", ["accept", "reject", "request_more_evidence", "unresolved"]
            )
            event_type = st.text_input("Final event type")
            event_time = st.text_input("Final event time")
            end_time = st.text_input("Final event end time")
            precision = st.selectbox(
                "Final temporal precision",
                ["unknown", "year", "month", "day", "datetime"],
            )
            source_title = st.text_input("Final evidence source title")
            source_uri = st.text_input("Final evidence source URI")
            source_publication_date = st.text_input("Source publication date")
            evidence_quote = st.text_area("Final evidence quote")
            rationale = st.text_area("Adjudication rationale")
            submitted = st.form_submit_button("Record adjudication")
        if submitted:
            if outcome == "accept" and not _valid_date_precision(event_time, precision):
                st.error("Accepted event time must match its temporal precision.")
            else:
                try:
                    store.submit_event_adjudication({
                        "candidate_id": candidate["candidate_id"],
                        "entity_id": candidate["entity_id"],
                        "adjudicator_id": adjudicator_id,
                        "outcome": outcome,
                        "event_type": event_type,
                        "event_time": event_time,
                        "event_end_time": end_time,
                        "temporal_precision": precision,
                        "source_title": source_title,
                        "source_uri": source_uri,
                        "source_publication_date": source_publication_date,
                        "evidence_quote": evidence_quote,
                        "rationale": rationale,
                    })
                    store.export_outputs()
                    st.success(
                        "Adjudication saved; only accepted and complete records enter ground truth."
                    )
                except (OSError, ValueError) as exc:
                    st.error(str(exc))
    else:
        st.info("No event candidate has two independent reviewer submissions.")

    st.markdown("#### Duplicate adjudication")
    duplicate_candidates = _read_csv(
        dataset_dir / "ground_truth" / "duplicate_labels.csv"
    )
    eligible = [
        row for row in duplicate_candidates
        if len({
            review["reviewer_id"]
            for review in store.duplicate_reviews(row["duplicate_id"])
            if review["duplicate_decision"] in {"duplicate", "not_duplicate"}
        }) >= 2
    ]
    if not eligible:
        st.info("No duplicate pair has two independent binary decisions.")
        return
    duplicate_options = {
        row["duplicate_id"]: row for row in eligible
    }
    duplicate_id = st.selectbox(
        "Duplicate pair to adjudicate",
        list(duplicate_options),
        key="dataset_b_duplicate_adjudication_candidate",
    )
    duplicate_reviews = store.duplicate_reviews(duplicate_id)
    st.dataframe(duplicate_reviews, use_container_width=True, hide_index=True)
    with st.form("dataset_b_duplicate_adjudication"):
        adjudicator_id = st.text_input("Duplicate adjudicator ID")
        is_duplicate = st.selectbox("Final is_duplicate", ["true", "false"])
        duplicate_type = st.selectbox(
            "Final duplicate type",
            [
                "exact_byte_duplicate",
                "normalized_content_duplicate",
                "near_duplicate",
                "non_duplicate",
                "unresolved",
            ],
        )
        rationale = st.text_area("Duplicate adjudication rationale")
        submitted = st.form_submit_button("Record duplicate adjudication")
    if submitted:
        try:
            store.submit_duplicate_adjudication({
                "duplicate_id": duplicate_id,
                "adjudicator_id": adjudicator_id,
                "is_duplicate": is_duplicate,
                "duplicate_type": duplicate_type,
                "rationale": rationale,
            })
            store.export_outputs()
            st.success("Adjudicated duplicate label exported.")
        except (OSError, ValueError) as exc:
            st.error(str(exc))


def _render_integrity(dataset_dir: Path, store: DatasetBReviewStore) -> None:
    report_path = dataset_dir / "metadata" / "integrity_audit.csv"
    report_rows = _read_csv(report_path)
    if not report_rows:
        st.info("Run scripts/audit_dataset_b_integrity.py to generate the report.")
        return
    counts: dict[str, int] = {}
    for row in report_rows:
        status = row.get("hash_match_status") or row.get("audit_status", "unknown")
        counts[status] = counts.get(status, 0) + 1
    st.write(counts)
    unresolved = [
        row for row in report_rows
        if row.get("hash_match_status") == "mismatch"
        or row.get("audit_status") == "unresolved_mismatch"
    ]
    st.dataframe(unresolved, use_container_width=True, hide_index=True)
    st.caption(
        "Hash differences are not evidence of tampering by themselves. A note does not "
        "change hash values or mark an artifact resolved automatically."
    )
    artifact_ids = [row.get("artifact_id", "") for row in report_rows]
    assignments = _assignment_map(dataset_dir)
    reviewer_ids = sorted({
        row.get(key, "").strip()
        for row in assignments.values()
        for key in ("reviewer_a_id", "reviewer_b_id")
        if row.get(key, "").strip()
    })
    with st.form("dataset_b_integrity_note"):
        artifact_id = st.selectbox("Artifact", artifact_ids)
        reviewer_id = st.selectbox("Reviewer ID", reviewer_ids) if reviewer_ids else st.text_input("Reviewer ID")
        status = st.selectbox(
            "Investigation status",
            ["unresolved", "requires_reacquisition", "requires_manual_review", "resolved"],
        )
        evidence_uri = st.text_input("Evidence URI")
        note = st.text_area("Investigation note")
        submitted = st.form_submit_button("Append investigation note")
    if submitted:
        try:
            store.add_integrity_note({
                "artifact_id": artifact_id,
                "reviewer_id": reviewer_id,
                "investigation_status": status,
                "evidence_uri": evidence_uri,
                "note": note,
            })
            store.export_outputs()
            st.success("Integrity note appended; audit hashes remain unchanged.")
        except (OSError, ValueError) as exc:
            st.error(str(exc))
    notes = store.integrity_notes()
    if notes:
        st.dataframe(notes, use_container_width=True, hide_index=True)


def _render_summary(dataset_dir: Path, store: DatasetBReviewStore) -> None:
    candidates = _event_candidates(dataset_dir)
    duplicate_labels = _read_csv(dataset_dir / "ground_truth" / "duplicate_labels.csv")
    event_decisions = store.event_reviews()
    duplicate_decisions = store.duplicate_reviews()
    adjudications = store.event_adjudications()
    gt = _read_csv(dataset_dir / "ground_truth" / "dataset_b_ground_truth.csv")
    st.write({
        "event_candidates": len(candidates),
        "independent_event_review_submissions": len(event_decisions),
        "duplicate_candidates": len(duplicate_labels),
        "independent_duplicate_review_submissions": len(duplicate_decisions),
        "adjudicated_event_decisions": len(adjudications),
        "verified_ground_truth_events": len(gt),
    })
    report_path = dataset_dir / "metadata" / "annotation_agreement.json"
    if report_path.is_file():
        st.json(report_path.read_text(encoding="utf-8"))
    if st.button("Export review tables and verified ground truth", key="dataset_b_export_reviews"):
        paths = store.export_outputs()
        st.success("Review exports updated.")
        st.json({name: str(path) for name, path in paths.items()})


def render_dataset_b_review_tab(dataset_dir: Path, database_path: Path) -> None:
    """Render review panels; the UI separates views but does not authenticate users."""
    store = DatasetBReviewStore(database_path, dataset_dir)
    st.header("Dataset B · Review and integrity workflow")
    st.warning(
        "Reviewer views are separated at application level only. This Streamlit app "
        "does not authenticate users or guarantee access isolation; deploy behind "
        "appropriate access controls before independent blinded review."
    )
    event_tab, duplicate_tab, adjudication_tab, integrity_tab, summary_tab = st.tabs(
        ["Event candidates", "Duplicate pairs", "Adjudication", "Integrity", "Agreement & ground truth"]
    )
    with event_tab:
        _render_event_review(dataset_dir, store)
    with duplicate_tab:
        _render_duplicate_review(dataset_dir, store)
    with adjudication_tab:
        _render_adjudication(dataset_dir, store)
    with integrity_tab:
        _render_integrity(dataset_dir, store)
    with summary_tab:
        _render_summary(dataset_dir, store)
