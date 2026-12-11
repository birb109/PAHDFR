"""Integrity and annotation-reference checks for Dataset B."""
from __future__ import annotations

import argparse
import csv
import hashlib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"
RAW_DIR = DATASET_DIR / "raw"
METADATA_FILE = DATASET_DIR / "metadata" / "snapshots.csv"
GROUND_TRUTH_DIR = DATASET_DIR / "ground_truth"


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required Dataset B file is missing: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate(strict_target: bool = False) -> int:
    snapshots = read_csv(METADATA_FILE)
    entities = read_csv(GROUND_TRUTH_DIR / "entities.csv")
    entity_labels = read_csv(GROUND_TRUTH_DIR / "entity_labels.csv")
    change_labels = read_csv(GROUND_TRUTH_DIR / "change_labels.csv")
    duplicate_labels = read_csv(GROUND_TRUTH_DIR / "duplicate_labels.csv")
    entity_match_labels = read_csv(GROUND_TRUTH_DIR / "entity_match_labels.csv")
    events = read_csv(GROUND_TRUTH_DIR / "events.csv")
    metadata_quality = read_csv(GROUND_TRUTH_DIR / "metadata_quality_labels.csv")

    errors: list[str] = []
    hash_warnings: list[str] = []
    artifact_ids = [row.get("artifact_id", "").strip() for row in snapshots]
    known_ids = set(artifact_ids)
    entity_ids = {row["entity_id"] for row in entities}
    verified_event_keys = {
        (
            row.get("entity_id", "").strip(),
            row.get("event_date", "").strip()[:10],
        )
        for row in events
        if row.get("verification_status", "").strip().casefold() == "verified"
        and row.get("citation_uri", "").strip()
        and row.get("event_date", "").strip()
    }

    if not snapshots:
        errors.append("No Dataset B snapshots found. Run scripts/collect_dataset_b.py first.")
    if len(artifact_ids) != len(known_ids):
        errors.append("Duplicate artifact_id values in snapshots.csv")
    if len(entities) != 7:
        errors.append(f"Expected 7 case-study entities, found {len(entities)}")

    checked_hashes = 0
    archive_counts = {"wayback_machine": 0, "common_crawl": 0}
    entity_counts: dict[str, int] = {}
    for row in snapshots:
        artifact_id = row.get("artifact_id", "").strip()
        entity_id = artifact_id.split("_", 1)[0]
        entity_counts[entity_id] = entity_counts.get(entity_id, 0) + 1
        archive = row.get("archive_source", "").strip()
        if archive not in archive_counts:
            errors.append(f"{artifact_id}: unsupported archive_source '{archive}'")
        else:
            archive_counts[archive] += 1

        relative = (row.get("html_path") or "").strip()
        if not relative:
            errors.append(f"{artifact_id}: html_path is empty")
            continue
        file_path = (DATASET_DIR / relative).resolve()
        if not file_path.is_relative_to(RAW_DIR.resolve()):
            errors.append(f"{artifact_id}: path escapes raw/")
            continue
        if not file_path.is_file():
            errors.append(f"{artifact_id}: HTML file is missing ({relative})")
            continue
        expected = (row.get("content_hash") or "").strip().casefold()
        actual = sha256(file_path)
        if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
            errors.append(f"{artifact_id}: invalid manifest SHA-256")
        elif actual != expected:
            hash_warnings.append(
                f"{artifact_id}: local file SHA-256 differs from the manifest"
            )
        else:
            checked_hashes += 1
        if not row.get("source_uri", "").strip():
            errors.append(f"{artifact_id}: source_uri is missing")
        if not row.get("archive_uri", "").strip():
            errors.append(f"{artifact_id}: archive_uri is missing")
        if not row.get("collection_time", "").strip():
            errors.append(f"{artifact_id}: collection_time is missing")
        event_time = row.get("event_time", "").strip()
        if event_time:
            event_date = event_time[:10]
            if (entity_id, event_date) not in verified_event_keys:
                errors.append(
                    f"{artifact_id}: event_time has no matching independently verified "
                    "event record with a citation URI"
                )

    if strict_target:
        if len(snapshots) != 210:
            errors.append(f"Strict target: expected 210 snapshots, found {len(snapshots)}")
        if archive_counts["wayback_machine"] != 135:
            errors.append(
                "Strict target: expected 135 Wayback captures, "
                f"found {archive_counts['wayback_machine']}"
            )
        if archive_counts["common_crawl"] != 75:
            errors.append(
                "Strict target: expected 75 Common Crawl captures, "
                f"found {archive_counts['common_crawl']}"
            )

    def check_pair_file(rows: list[dict[str, str]], left: str, right: str, label_name: str) -> None:
        for index, row in enumerate(rows, start=2):
            if row.get(left, "").strip() not in known_ids:
                errors.append(f"{label_name} row {index}: unknown {left}")
            if row.get(right, "").strip() not in known_ids:
                errors.append(f"{label_name} row {index}: unknown {right}")

    for index, row in enumerate(entity_labels, start=2):
        if row.get("artifact_id", "").strip() not in known_ids:
            errors.append(f"entity_labels row {index}: unknown artifact_id")
        if row.get("true_entity_id", "").strip() not in entity_ids:
            errors.append(f"entity_labels row {index}: unknown true_entity_id")
    check_pair_file(change_labels, "previous_artifact_id", "current_artifact_id", "change_labels")
    check_pair_file(duplicate_labels, "artifact_id_1", "artifact_id_2", "duplicate_labels")
    check_pair_file(entity_match_labels, "artifact_id_1", "artifact_id_2", "entity_match_labels")

    for index, row in enumerate(events, start=2):
        if row.get("entity_id", "").strip() not in entity_ids:
            errors.append(f"events row {index}: unknown entity_id")
        if row.get("verification_status", "").strip().casefold() == "verified":
            if not row.get("citation_uri", "").strip() or not row.get("event_date", "").strip():
                errors.append(f"events row {index}: verified event needs event_date and citation_uri")

    for index, row in enumerate(metadata_quality, start=2):
        if row.get("artifact_id", "").strip() not in known_ids:
            errors.append(f"metadata_quality_labels row {index}: unknown artifact_id")

    print("=" * 64)
    print("DATASET B - REAL-WORLD ARCHIVAL INTEGRITY VALIDATION")
    print("=" * 64)
    print(f"Entities: {len(entities)}")
    print(f"Snapshots: {len(snapshots)}")
    print(f"Wayback captures: {archive_counts['wayback_machine']}")
    print(f"Common Crawl captures: {archive_counts['common_crawl']}")
    print(f"Manifest SHA-256 matched: {checked_hashes}")
    print(f"Manifest/local hash warnings: {len(hash_warnings)}")
    print(f"Entity labels: {len(entity_labels)}")
    print(f"Change labels: {len(change_labels)}")
    print(f"Duplicate-pair labels: {len(duplicate_labels)}")
    print(f"Entity-match labels: {len(entity_match_labels)}")
    print(f"Event records: {len(events)}")
    print(f"Metadata-quality labels: {len(metadata_quality)}")
    print("-" * 64)
    for warning in hash_warnings:
        print("[HASH WARNING]", warning)
    if errors:
        print(f"VALIDATION FAILED: {len(errors)} issue(s)")
        for error in errors:
            print("[ERROR]", error)
        return 1
    if hash_warnings:
        print("VALIDATION PASSED WITH HASH WARNINGS.")
        print(
            "Local payload hashes are checked again during import. The importer retains the "
            "manifest hash separately; mismatched source hashes still require review."
        )
    else:
        print("VALIDATION PASSED.")
    print("Pending annotations are not verified ground truth merely because structural checks pass.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Dataset B files, hashes, and label references.")
    parser.add_argument("--strict-target", action="store_true",
                        help="Require exactly 210 snapshots: 135 Wayback and 75 Common Crawl.")
    args = parser.parse_args()
    return validate(strict_target=args.strict_target)


if __name__ == "__main__":
    raise SystemExit(main())
