"""Extract explicit publication-time metadata from retained Dataset B HTML."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.collect_dataset_b import (
    DATASET_DIR,
    extract_publication_time_metadata,
    utc_now,
)


SNAPSHOT_FIELDS = [
    "artifact_id",
    "source_uri",
    "archive_uri",
    "source_name",
    "archive_source",
    "capture_time",
    "publication_time",
    "event_time",
    "collection_time",
    "html_path",
    "content_hash",
    "archive_digest",
    "index_name",
    "warc_filename",
    "warc_offset",
    "warc_length",
    "warc_record_id",
    "source_payload_path",
    "source_payload_hash",
    "source_payload_format",
    "content_hash_scope",
    "source_last_modified_time",
    "publication_time_candidate",
    "publication_time_source",
    "publication_time_status",
]


def read_snapshots(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"Snapshots CSV has no header: {path}")
        return list(reader.fieldnames), list(reader)


def write_snapshots(
    path: Path,
    fieldnames: list[str],
    rows: list[dict[str, Any]],
) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def annotate_dataset(dataset_dir: Path) -> int:
    metadata_dir = dataset_dir / "metadata"
    snapshots_path = metadata_dir / "snapshots.csv"
    log_path = metadata_dir / "publication_time_annotation_log.jsonl"
    raw_root = (dataset_dir / "raw").resolve()
    fieldnames, rows = read_snapshots(snapshots_path)
    for field in SNAPSHOT_FIELDS:
        if field not in fieldnames:
            fieldnames.append(field)

    logged_by_id: dict[str, dict[str, Any]] = {}
    if log_path.is_file():
        with log_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid publication-time log JSON on line {line_number}"
                    ) from exc
                artifact_id = str(record.get("artifact_id", "")).strip()
                if artifact_id:
                    logged_by_id[artifact_id] = record

    log_records: list[dict[str, Any]] = []
    changed_count = 0
    for row in rows:
        html_path = (dataset_dir / row.get("html_path", "")).resolve()
        if not html_path.is_relative_to(raw_root):
            raise ValueError(
                f"{row.get('artifact_id', '')}: html_path escapes raw/"
            )
        if not html_path.is_file():
            raise FileNotFoundError(
                f"{row.get('artifact_id', '')}: HTML payload not found: {html_path}"
            )
        payload = html_path.read_bytes()
        publication_time, source, raw_value = extract_publication_time_metadata(
            payload
        )
        if not publication_time:
            continue

        previous_value = (row.get("publication_time") or "").strip()
        status = (
            "unresolved_conflict"
            if previous_value and previous_value != publication_time
            else "unverified_candidate"
        )
        values = {
            "publication_time_candidate": publication_time,
            "publication_time_source": source,
            "publication_time_status": status,
        }
        if not previous_value:
            values["publication_time"] = publication_time
        if any(row.get(key, "").strip() != value for key, value in values.items()):
            row.update(values)
            changed_count += 1

        review_status = (
            "unresolved_timestamp_conflict"
            if status == "unresolved_conflict"
            else "pending_independent_source_review"
        )
        existing_log = logged_by_id.get(row["artifact_id"], {})
        already_logged = (
            existing_log.get("metadata_source") == source
            and existing_log.get("raw_metadata_value") == raw_value
            and existing_log.get("publication_time_utc") == publication_time
            and existing_log.get("review_status") == review_status
        )
        if already_logged:
            continue

        log_records.append({
            "annotated_at": utc_now(),
            "artifact_id": row["artifact_id"],
            "source_uri": row.get("source_uri", ""),
            "archive_uri": row.get("archive_uri", ""),
            "html_path": row["html_path"],
            "local_html_sha256": hashlib.sha256(payload).hexdigest(),
            "manifest_sha256_original": row.get("content_hash", ""),
            "metadata_source": source,
            "raw_metadata_value": raw_value,
            "previous_publication_time_value": previous_value,
            "publication_time_utc": publication_time,
            "publication_time_status": status,
            "event_time_changed": False,
            "payload_changed": False,
            "manifest_hash_changed": False,
            "review_status": review_status,
        })

    if not changed_count and not log_records:
        return 0

    write_snapshots(snapshots_path, fieldnames, rows)
    if log_records:
        with log_path.open("a", encoding="utf-8") as handle:
            for record in log_records:
                handle.write(json.dumps(record, ensure_ascii=True) + "\n")
    return changed_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR)
    args = parser.parse_args()
    dataset_dir = args.dataset_dir.resolve()
    count = annotate_dataset(dataset_dir)
    print(f"Publication-time metadata rows updated: {count}")
    print("Capture times, event times, payloads, and manifest hashes were not changed.")
    if count:
        print(
            "Candidates remain unverified; conflicting legacy values are preserved "
            "and marked unresolved."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
