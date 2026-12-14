"""Create a non-destructive per-artifact Dataset B SHA-256 audit report."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"
AUDIT_FIELDS = [
    "artifact_id",
    "archive_source",
    "archive_uri",
    "index_name",
    "warc_filename",
    "warc_offset",
    "warc_length",
    "archive_digest",
    "content_hash_scope",
    "manifest_sha256",
    "local_payload_sha256",
    "lf_normalized_sha256",
    "local_bytes",
    "crlf_count",
    "lf_count",
    "source_payload_retained",
    "reacquisition_status",
    "reacquired_html_sha256",
    "reacquired_source_payload_sha256",
    "reacquisition_source_payload_retained",
    "reacquisition_error",
    "reacquired_payload_relation",
    "audit_status",
    "assessment",
    "manifest_hash",
    "manifest_hash_algorithm",
    "local_payload_hash",
    "normalized_payload_hash",
    "redownloaded_payload_hash",
    "hash_match_status",
    "byte_layer",
    "normalization_method",
    "source_archive",
    "retrieval_timestamp",
    "investigation_status",
    "investigation_notes",
    "source_payload_format",
    "transformation_steps",
    "content_encoding_handling",
]
TIME_AUDIT_FIELDS = [
    "artifact_id",
    "archive_source",
    "capture_time",
    "publication_time",
    "publication_time_candidate",
    "publication_time_source",
    "publication_time_status",
    "event_time",
    "event_time_status",
    "reviewer_a_status",
    "reviewer_b_status",
    "adjudication_status",
    "notes",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def audit_dataset(dataset_dir: Path) -> tuple[list[dict[str, Any]], Counter[str]]:
    metadata_file = dataset_dir / "metadata" / "snapshots.csv"
    raw_root = (dataset_dir / "raw").resolve()
    source_payload_root = (dataset_dir / "source_payloads").resolve()
    if not metadata_file.is_file():
        raise FileNotFoundError(f"Dataset B metadata file not found: {metadata_file}")

    reacquisition_records: dict[str, dict[str, Any]] = {}
    reacquisition_log = dataset_dir / "metadata" / "reacquisition_log.jsonl"
    if reacquisition_log.is_file():
        with reacquisition_log.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid reacquisition log JSON on line {line_number}"
                    ) from exc
                artifact_id = str(record.get("artifact_id", "")).strip()
                if artifact_id:
                    reacquisition_records[artifact_id] = record

    transformation_records: dict[str, dict[str, Any]] = {}
    transformation_log = dataset_dir / "metadata" / "payload_transformations.jsonl"
    if transformation_log.is_file():
        with transformation_log.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid payload transformation JSON on line {line_number}"
                    ) from exc
                artifact_id = str(record.get("artifact_id", "")).strip()
                if artifact_id:
                    transformation_records[artifact_id] = record

    audit_rows: list[dict[str, Any]] = []
    summary: Counter[str] = Counter()
    for row in read_csv(metadata_file):
        artifact_id = row.get("artifact_id", "").strip()
        relative_html_path = (row.get("html_path") or "").strip()
        html_path = (
            (dataset_dir / relative_html_path).resolve()
            if relative_html_path
            else raw_root / "__missing_payload__"
        )
        expected = row.get("content_hash", "").strip().casefold()
        if relative_html_path and not html_path.is_relative_to(raw_root):
            raise ValueError(f"{artifact_id}: html_path escapes raw/")
        html_exists = bool(relative_html_path and html_path.is_file())
        if not html_exists:
            payload = b""
            local_hash = ""
            normalized_hash = ""
        else:
            payload = html_path.read_bytes()
            local_hash = sha256(payload)
            normalized_hash = sha256(payload.replace(b"\r\n", b"\n"))
        reacquisition = reacquisition_records.get(artifact_id, {})
        reacquired_html_path = (
            (dataset_dir / str(reacquisition["reacquired_html_path"])).resolve()
            if reacquisition.get("reacquired_html_path")
            else None
        )
        reacquired_source_path = (
            (dataset_dir / str(reacquisition["reacquired_source_payload_path"])).resolve()
            if reacquisition.get("reacquired_source_payload_path")
            else None
        )
        for path, root, kind in (
            (reacquired_html_path, (dataset_dir / "reacquired_payloads").resolve(), "HTML"),
            (reacquired_source_path, (dataset_dir / "source_payloads" / "reacquired").resolve(), "source"),
        ):
            if path and not path.is_relative_to(root):
                raise ValueError(f"{artifact_id}: reacquired {kind} path escapes its directory")
        reacquired_matches = False
        if reacquired_html_path and reacquired_html_path.is_file():
            reacquired_actual_hash = sha256(reacquired_html_path.read_bytes())
            logged_hash = str(
                reacquisition.get("reacquired_html_sha256", "")
            ).casefold()
            if logged_hash and reacquired_actual_hash != logged_hash:
                raise ValueError(f"{artifact_id}: reacquired HTML hash/log mismatch")
            reacquired_matches = reacquired_actual_hash == expected
        reacquired_payload_relation = "not_retrieved"
        if reacquired_html_path and reacquired_html_path.is_file():
            reacquired_bytes = reacquired_html_path.read_bytes()
            if payload == reacquired_bytes:
                reacquired_payload_relation = "byte_identical"
            elif payload == reacquired_bytes.replace(b"\r\n", b"\n"):
                reacquired_payload_relation = "matches_lf_normalization"
            elif payload == reacquired_bytes.replace(b"\r\n", b"\n").replace(
                b"\n", b"\r\n"
            ):
                reacquired_payload_relation = "matches_crlf_checkout_conversion"
            else:
                reacquired_payload_relation = "content_differs"
        if not html_exists:
            status = "unavailable"
            assessment = "The local HTML payload is missing; no local-byte hash is available."
            hash_match_status = "unavailable"
            investigation_status = "requires_reacquisition"
        elif local_hash == expected:
            status = "match"
            assessment = "Local payload bytes match the manifest SHA-256."
            hash_match_status = "exact_match"
            investigation_status = "resolved"
        elif reacquired_matches:
            status = "reacquired_matches_manifest"
            if reacquired_payload_relation == "matches_crlf_checkout_conversion":
                assessment = (
                    "The re-fetched archive payload matches the original manifest hash, "
                    "and the local file is its CRLF checkout-converted form."
                )
            elif reacquired_payload_relation == "matches_lf_normalization":
                assessment = (
                    "The re-fetched archive payload matches the original manifest hash, "
                    "and the local file matches its LF-normalized form."
                )
            else:
                assessment = (
                    "The archive locator was re-fetched and its derived payload matches "
                    "the original manifest hash; the current local bytes differ from that "
                    "re-fetched payload. This does not imply tampering."
                )
            hash_match_status = "exact_match"
            investigation_status = "resolved"
        elif normalized_hash == expected:
            status = "crlf_normalization_match"
            assessment = (
                "CRLF-to-LF normalization yields the manifest hash; this supports "
                "a line-ending difference, but is not proof of the original source bytes."
            )
            hash_match_status = "normalized_match"
            investigation_status = "requires_manual_review"
        else:
            status = "unresolved_mismatch"
            assessment = (
                "Neither local bytes nor CRLF-to-LF-normalized bytes match. "
                "Original archive payload is not present in the legacy dataset; "
                "re-fetch and compare before assigning a cause."
            )
            hash_match_status = "mismatch"
            investigation_status = (
                "requires_manual_review"
                if reacquisition
                else "requires_reacquisition"
            )
        if (
            reacquisition
            and reacquired_html_path
            and reacquired_html_path.is_file()
            and not reacquired_matches
        ):
            assessment += (
                " A separately retained archive re-fetch produced derived HTML "
                "that does not match the manifest; the cause remains unresolved."
            )

        source_payload_relative = (row.get("source_payload_path") or "").strip()
        source_payload_path = (
            (dataset_dir / source_payload_relative).resolve()
            if source_payload_relative
            else None
        )
        if source_payload_path and not source_payload_path.is_relative_to(
            source_payload_root
        ):
            raise ValueError(
                f"{artifact_id}: source_payload_path escapes source_payloads/"
            )
        source_retained = bool(source_payload_path and source_payload_path.is_file())
        if source_retained:
            assessment += " Source payload bytes are retained separately."
        else:
            assessment += " Separate source/WARC payload bytes are not retained."
        reacquired_source_retained = bool(
            reacquired_source_path and reacquired_source_path.is_file()
        )
        if reacquired_html_path and reacquired_html_path.is_file():
            if sha256(reacquired_html_path.read_bytes()) != str(
                reacquisition.get("reacquired_html_sha256", "")
            ).casefold():
                raise ValueError(f"{artifact_id}: reacquired HTML hash/log mismatch")
        if reacquired_source_path and reacquired_source_path.is_file():
            if sha256(reacquired_source_path.read_bytes()) != str(
                reacquisition.get("reacquired_source_payload_sha256", "")
            ).casefold():
                raise ValueError(f"{artifact_id}: reacquired source hash/log mismatch")

        source = row.get("archive_source", "").strip()
        if source == "wayback_machine":
            source_scope = (
                "Wayback replay response body; local HTML payload bytes"
            )
        elif source == "common_crawl" and str(
            row.get("warc_filename", "")
        ).casefold().endswith(".arc.gz"):
            source_scope = (
                "Legacy ARC gzip range decompressed; ARC/HTTP headers removed; "
                "detected chunked transfer decoded; local HTML payload bytes"
            )
        elif source == "common_crawl":
            source_scope = (
                "WARC gzip range decompressed; WARC/HTTP headers removed; detected "
                "chunked transfer decoded; local HTML payload bytes"
            )
        else:
            source_scope = "Unknown archive source; inspect the collector provenance."
        recorded_scope = (row.get("content_hash_scope") or "").strip()
        transformation = transformation_records.get(artifact_id, {})
        source_payload_format = str(
            row.get("source_payload_format", "")
            or transformation.get("source_payload_format", "")
        )
        transformation_steps = transformation.get(
            "processing_steps",
            reacquisition.get("processing_steps", []),
        )
        if not isinstance(transformation_steps, list):
            transformation_steps = []
        content_encoding_handling = (
            "not_decoded"
            if any(
                "did not decode character encoding or HTTP Content-Encoding"
                in str(step).casefold()
                for step in transformation_steps
            )
            else "unknown"
        )
        byte_layer = (
            f"manifest={recorded_scope or 'unknown'}; "
            f"local=exact bytes of html_path; "
            f"source_payload={source_payload_format or 'not recorded'}"
        )
        retrieved_at = str(
            reacquisition.get("attempted_at")
            or row.get("collection_time", "")
        )
        redownloaded_hash = str(
            reacquisition.get("reacquired_html_sha256", "")
        ).casefold()
        if not redownloaded_hash:
            redownloaded_hash = str(
                reacquisition.get("reacquired_payload_sha256", "")
            ).casefold()
        investigation_notes = assessment
        if not recorded_scope:
            investigation_notes += (
                " The manifest's original byte-layer declaration is absent; "
                "local hash scope is explicitly the bytes read from html_path."
            )
        audit_rows.append({
            "artifact_id": artifact_id,
            "archive_source": source,
            "archive_uri": row.get("archive_uri", ""),
            "index_name": row.get("index_name", ""),
            "warc_filename": row.get("warc_filename", ""),
            "warc_offset": row.get("warc_offset", ""),
            "warc_length": row.get("warc_length", ""),
            "archive_digest": row.get("archive_digest", ""),
            "content_hash_scope": source_scope,
            "manifest_sha256": expected,
            "local_payload_sha256": local_hash,
            "lf_normalized_sha256": normalized_hash,
            "local_bytes": len(payload) if html_exists else "",
            "crlf_count": payload.count(b"\r\n") if html_exists else "",
            "lf_count": payload.count(b"\n") if html_exists else "",
            "source_payload_retained": str(source_retained).upper(),
            "reacquisition_status": {
                "reacquisition_failed": "failed",
                "reacquisition_skipped_rate_limit": "skipped_rate_limit",
            }.get(
                str(reacquisition.get("status", "")),
                "matches_manifest"
                if reacquired_matches
                else "differs_from_manifest"
                if reacquisition
                else "not_attempted",
            ),
            "reacquired_html_sha256": reacquisition.get(
                "reacquired_html_sha256", ""
            ),
            "reacquired_source_payload_sha256": reacquisition.get(
                "reacquired_source_payload_sha256", ""
            ),
            "reacquisition_source_payload_retained": str(
                reacquired_source_retained
            ).upper(),
            "reacquisition_error": reacquisition.get("error", ""),
            "reacquired_payload_relation": reacquired_payload_relation,
            "audit_status": status,
            "assessment": assessment,
            "manifest_hash": expected,
            "manifest_hash_algorithm": "SHA-256" if len(expected) == 64 else "unknown",
            "local_payload_hash": local_hash,
            "normalized_payload_hash": normalized_hash,
            "redownloaded_payload_hash": redownloaded_hash,
            "hash_match_status": hash_match_status,
            "byte_layer": byte_layer,
            "normalization_method": "CRLF-to-LF only; no other normalization",
            "source_archive": source,
            "retrieval_timestamp": retrieved_at,
            "investigation_status": investigation_status,
            "investigation_notes": investigation_notes,
            "source_payload_format": source_payload_format,
            "transformation_steps": json.dumps(
                transformation_steps, ensure_ascii=False
            ),
            "content_encoding_handling": content_encoding_handling,
        })
        summary[f"{source}:{status}"] += 1
    return audit_rows, summary


def write_report(dataset_dir: Path, rows: list[dict[str, Any]]) -> Path:
    report_path = dataset_dir / "metadata" / "integrity_audit.csv"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=AUDIT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return report_path


def write_unresolved_report(dataset_dir: Path, rows: list[dict[str, Any]]) -> Path:
    report_path = dataset_dir / "metadata" / "unresolved_hash_mismatches.csv"
    unresolved = [row for row in rows if row["hash_match_status"] == "mismatch"]
    with report_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=AUDIT_FIELDS)
        writer.writeheader()
        writer.writerows(unresolved)
    return report_path


def write_summary(
    dataset_dir: Path,
    rows: list[dict[str, Any]],
    collection_summary_path: Path,
) -> Path:
    counts = Counter(row["hash_match_status"] for row in rows)
    investigation_counts = Counter(
        row["investigation_status"] for row in rows
    )
    reacquired_matches = sum(
        row["audit_status"] == "reacquired_matches_manifest" for row in rows
    )
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "artifact_count": len(rows),
        "manifest_hash_algorithm": "SHA-256",
        "local_exact_matches": sum(
            row["audit_status"] == "match" for row in rows
        ),
        "reacquired_exact_matches": reacquired_matches,
        "normalized_matches": counts["normalized_match"],
        "unresolved_hash_mismatches": counts["mismatch"],
        "unavailable_payloads": counts["unavailable"],
        "hash_match_status_counts": dict(sorted(counts.items())),
        "investigation_status_counts": dict(sorted(investigation_counts.items())),
        "manifest_hashes_modified": False,
        "payloads_modified": False,
        "tampering_inferred_from_hash_mismatch": False,
        "collection_run_summary_available": collection_summary_path.is_file(),
    }
    summary_path = dataset_dir / "metadata" / "integrity_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary_path


def write_time_report(dataset_dir: Path) -> tuple[Path, Counter[str]]:
    snapshots = read_csv(dataset_dir / "metadata" / "snapshots.csv")
    report_path = dataset_dir / "metadata" / "time_annotation_audit.csv"
    counts: Counter[str] = Counter()
    with report_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=TIME_AUDIT_FIELDS)
        writer.writeheader()
        for row in snapshots:
            publication_time = (row.get("publication_time") or "").strip()
            publication_candidate = (
                row.get("publication_time_candidate") or ""
            ).strip()
            publication_source = (
                row.get("publication_time_source") or ""
            ).strip()
            stored_publication_status = row.get(
                "publication_time_status", ""
            ) or ""
            stored_publication_status = stored_publication_status.strip()
            if stored_publication_status == "unresolved_conflict":
                publication_status = "unresolved_conflict"
            elif publication_candidate and publication_source:
                publication_status = "unverified_html_metadata_candidate"
            elif publication_time:
                publication_status = "unverified_legacy_source_unknown"
            else:
                publication_status = "missing_unreviewed"
            event_time = (row.get("event_time") or "").strip()
            event_status = "unreviewed" if not event_time else "requires_source_review"
            counts[f"publication_time:{publication_status}"] += 1
            counts[f"event_time:{event_status}"] += 1
            writer.writerow({
                "artifact_id": row.get("artifact_id", ""),
                "archive_source": row.get("archive_source", ""),
                "capture_time": row.get("capture_time", ""),
                "publication_time": publication_time,
                "publication_time_candidate": publication_candidate,
                "publication_time_source": publication_source,
                "publication_time_status": publication_status,
                "event_time": event_time,
                "event_time_status": event_status,
                "reviewer_a_status": "not_started",
                "reviewer_b_status": "not_started",
                "adjudication_status": "not_started",
                "notes": (
                    (
                        "A legacy publication_time conflicts with explicit HTML "
                        f"metadata candidate {publication_candidate}; both values "
                        "are preserved and review is unresolved. "
                    )
                    if publication_status == "unresolved_conflict"
                    else (
                        f"Extracted explicit {publication_source} metadata from the "
                        "retained archived HTML; independent source review is pending. "
                    )
                    if publication_status == "unverified_html_metadata_candidate"
                    else (
                        (
                            "Legacy publication_time source was not recorded; do not "
                            "treat it as verified. "
                        )
                        if publication_status == "unverified_legacy_source_unknown"
                        else "No supported publication metadata was found. "
                    )
                )
                + "Do not infer event time from capture time.",
            })
    return report_path, counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Dataset B directory (default: data/dataset_b).",
    )
    args = parser.parse_args()
    dataset_dir = args.dataset_dir.resolve()
    rows, summary = audit_dataset(dataset_dir)
    report_path = write_report(dataset_dir, rows)
    unresolved_path = write_unresolved_report(dataset_dir, rows)
    summary_path = write_summary(
        dataset_dir,
        rows,
        dataset_dir / "metadata" / "collection_summary.json",
    )
    time_report_path, time_summary = write_time_report(dataset_dir)
    mismatch_count = sum(
        count for key, count in summary.items()
        if not key.endswith(":match")
    )
    print(f"Artifacts audited: {len(rows)}")
    print(f"Manifest/local hash mismatches: {mismatch_count}")
    for key, count in sorted(summary.items()):
        print(f"{key}: {count}")
    for key, count in sorted(time_summary.items()):
        print(f"{key}: {count}")
    print(f"Per-artifact report: {report_path}")
    print(f"Unresolved hash mismatches: {unresolved_path}")
    print(f"Integrity summary: {summary_path}")
    print(f"Time-annotation status report: {time_report_path}")
    print("Manifest hashes and local payloads were not modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
