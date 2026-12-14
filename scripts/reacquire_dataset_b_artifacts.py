"""Re-fetch selected Dataset B archive payloads without replacing existing files."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead, RemoteDisconnected

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.collect_dataset_b import (
    fetch_commoncrawl,
    fetch_wayback,
    utc_now,
)


DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def wayback_record(row: dict[str, str]) -> dict[str, Any]:
    match = re.search(
        r"https://web\.archive\.org/web/(\d{14})(?:id_)?/(.+)$",
        row.get("archive_uri", ""),
    )
    if not match:
        raise ValueError(
            f"{row.get('artifact_id', '')}: cannot parse Wayback timestamp and URL"
        )
    return {"timestamp": match.group(1), "original": match.group(2)}


def commoncrawl_record(row: dict[str, str]) -> dict[str, Any]:
    timestamp = datetime.fromisoformat(
        row["capture_time"].replace("Z", "+00:00")
    ).strftime("%Y%m%d%H%M%S")
    return {
        "timestamp": timestamp,
        "url": row["source_uri"],
        "filename": row["warc_filename"],
        "offset": row["warc_offset"],
        "length": row["warc_length"],
        "index_name": row.get("index_name", ""),
        "digest": row.get("archive_digest", ""),
    }


def select_rows(
    dataset_dir: Path,
    requested_ids: set[str],
    all_mismatches: bool,
) -> list[dict[str, str]]:
    rows = read_csv(dataset_dir / "metadata" / "snapshots.csv")
    raw_root = (dataset_dir / "raw").resolve()
    if all_mismatches:
        requested_ids = set()
        for row in rows:
            path = (dataset_dir / row["html_path"]).resolve()
            if not path.is_relative_to(raw_root):
                raise ValueError(
                    f"{row.get('artifact_id', '')}: html_path escapes raw/"
                )
            if sha256(path.read_bytes()) != row["content_hash"].strip().casefold():
                requested_ids.add(row["artifact_id"])
    if not requested_ids:
        raise ValueError("Provide --artifact-id or --all-mismatches.")
    found = {row["artifact_id"]: row for row in rows if row["artifact_id"] in requested_ids}
    missing = requested_ids - found.keys()
    if missing:
        raise ValueError(f"Unknown artifact IDs: {', '.join(sorted(missing))}")
    selected = [found[artifact_id] for artifact_id in sorted(requested_ids)]
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", row["artifact_id"]) for row in selected):
        raise ValueError("Artifact IDs may contain only letters, digits, '_' and '-'.")
    return selected


def save_reacquisition(
    dataset_dir: Path,
    row: dict[str, str],
    source_bytes: bytes,
    html_bytes: bytes,
    source_format: str,
    steps: list[str],
    response_last_modified: str,
) -> dict[str, Any]:
    artifact_id = row["artifact_id"]
    if not source_bytes or not html_bytes:
        raise ValueError(f"{artifact_id}: archive returned an empty payload")
    retrieved_at = datetime.now(timezone.utc)
    suffix = retrieved_at.strftime("%Y%m%dT%H%M%S%fZ")
    source_extension = (
        ".arc.gz"
        if source_format == "commoncrawl_arc_gzip_range"
        else ".warc.gz"
        if source_format == "commoncrawl_warc_gzip_range"
        else ".replay-body"
    )
    source_relative = Path("source_payloads") / "reacquired" / f"{artifact_id}_{suffix}{source_extension}"
    html_relative = Path("reacquired_payloads") / f"{artifact_id}_{suffix}.html"
    source_path = dataset_dir / source_relative
    html_path = dataset_dir / html_relative
    source_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.parent.mkdir(parents=True, exist_ok=True)
    if source_path.exists() or html_path.exists():
        raise FileExistsError(f"Refusing to overwrite reacquisition for {artifact_id}")
    source_path.write_bytes(source_bytes)
    html_path.write_bytes(html_bytes)
    source_hash = sha256(source_bytes)
    html_hash = sha256(html_bytes)
    manifest_hash = row["content_hash"].strip().casefold()
    record = {
        "attempted_at": retrieved_at.isoformat(),
        "artifact_id": artifact_id,
        "archive_source": row["archive_source"],
        "archive_uri": row["archive_uri"],
        "archive_digest": row.get("archive_digest", ""),
        "manifest_sha256_original": manifest_hash,
        "reacquired_source_payload_path": source_relative.as_posix(),
        "reacquired_source_payload_sha256": source_hash,
        "reacquired_html_path": html_relative.as_posix(),
        "reacquired_html_sha256": html_hash,
        "reacquired_html_matches_original_manifest": html_hash == manifest_hash,
        "source_payload_format": source_format,
        "source_last_modified_time": response_last_modified,
        "processing_steps": steps,
        "existing_snapshot_path_modified": False,
        "manifest_hash_modified": False,
    }
    log_path = dataset_dir / "metadata" / "reacquisition_log.jsonl"
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def reacquire(row: dict[str, str], dataset_dir: Path) -> dict[str, Any]:
    if row["archive_source"] == "wayback_machine":
        record = wayback_record(row)
        body, headers = fetch_wayback(record)
        last_modified = headers.get("X-Archive-Orig-Last-Modified", "") or headers.get(
            "Last-Modified", ""
        )
        return save_reacquisition(
            dataset_dir,
            row,
            body,
            body,
            "wayback_replay_response_body",
            [
                "HTTP transfer framing handled by urllib.",
                "Replay response body retained and copied to the derived HTML file unchanged.",
            ],
            last_modified,
        )
    if row["archive_source"] == "common_crawl":
        record = commoncrawl_record(row)
        body, _, last_modified, source_payload = fetch_commoncrawl(record)
        is_arc = row["warc_filename"].casefold().endswith(".arc.gz")
        return save_reacquisition(
            dataset_dir,
            row,
            source_payload,
            body,
            (
                "commoncrawl_arc_gzip_range"
                if is_arc
                else "commoncrawl_warc_gzip_range"
            ),
            (
                [
                    "Fetched the indexed ARC byte range.",
                    "Decompressed ARC gzip and removed ARC/HTTP headers.",
                    "Decoded chunked transfer encoding only when detected.",
                    "Did not decode character encoding or HTTP Content-Encoding.",
                ]
                if is_arc
                else [
                    "Fetched the indexed WARC byte range.",
                    "Decompressed WARC gzip and removed WARC/HTTP headers.",
                    "Decoded chunked transfer encoding only when detected.",
                    "Did not decode character encoding or HTTP Content-Encoding.",
                ]
            ),
            last_modified,
        )
    raise ValueError(
        f"{row['artifact_id']}: unsupported archive source {row['archive_source']}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument(
        "--artifact-id",
        action="append",
        default=[],
        help="Artifact to retrieve; may be supplied more than once.",
    )
    parser.add_argument(
        "--all-mismatches",
        action="store_true",
        help="Re-fetch every local payload that currently differs from its manifest.",
    )
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()
    if not args.artifact_id and not args.all_mismatches:
        parser.error("Provide --artifact-id or --all-mismatches.")
    dataset_dir = args.dataset_dir.resolve()
    rows = select_rows(dataset_dir, set(args.artifact_id), args.all_mismatches)
    failures = 0
    skipped_rate_limited = 0
    rate_limited_sources: set[str] = set()
    for row in rows:
        archive_source = row["archive_source"]
        log_path = dataset_dir / "metadata" / "reacquisition_log.jsonl"
        if archive_source in rate_limited_sources:
            skipped_rate_limited += 1
            skipped = {
                "attempted_at": utc_now(),
                "artifact_id": row["artifact_id"],
                "archive_source": archive_source,
                "archive_uri": row.get("archive_uri", ""),
                "status": "reacquisition_skipped_rate_limit",
                "reason": "A previous request to this archive returned HTTP 429.",
                "manifest_hash_modified": False,
                "existing_snapshot_path_modified": False,
            }
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(skipped, ensure_ascii=False) + "\n")
            print(f"{row['artifact_id']}: skipped after archive rate limit")
            continue
        try:
            result = reacquire(row, dataset_dir)
            print(
                f"{result['artifact_id']}: "
                f"reacquired_html_matches_manifest="
                f"{result['reacquired_html_matches_original_manifest']} "
                f"reacquired_html_sha256={result['reacquired_html_sha256']}"
            )
        except (
            HTTPError,
            URLError,
            TimeoutError,
            IncompleteRead,
            RemoteDisconnected,
            OSError,
            ValueError,
            KeyError,
        ) as exc:
            failures += 1
            rate_limited = isinstance(exc, HTTPError) and exc.code == 429
            if rate_limited:
                rate_limited_sources.add(archive_source)
            failure = {
                "attempted_at": utc_now(),
                "artifact_id": row["artifact_id"],
                "archive_source": archive_source,
                "archive_uri": row.get("archive_uri", ""),
                "status": "reacquisition_failed",
                "error": str(exc),
                "retry_after": (
                    exc.headers.get("Retry-After", "")
                    if isinstance(exc, HTTPError)
                    else ""
                ),
                "manifest_hash_modified": False,
                "existing_snapshot_path_modified": False,
            }
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(failure, ensure_ascii=False) + "\n")
            print(json.dumps(failure, ensure_ascii=False))
        else:
            time.sleep(max(args.delay, 0))
    print(
        f"Selected: {len(rows)}; failed: {failures}; "
        f"skipped_after_rate_limit: {skipped_rate_limited}"
    )
    print("Existing payloads and manifest hashes were not overwritten.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
