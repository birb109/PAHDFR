"""Validate Dataset A files, hashes, labels, and controlled edge cases."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "dataset_a"
RAW_DIR = (DATASET_DIR / "raw").resolve()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_dataset() -> list[str]:
    errors: list[str] = []
    manifest_path = DATASET_DIR / "manifest.json"
    if not manifest_path.is_file():
        return [f"Missing generation manifest: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ground_truth = DATASET_DIR / "ground_truth"
    tables = {
        "metadata": read_csv(DATASET_DIR / "metadata" / "snapshots.csv"),
        "entity_labels": read_csv(ground_truth / "entity_labels.csv"),
        "change_labels": read_csv(ground_truth / "change_labels.csv"),
        "events": read_csv(ground_truth / "events.csv"),
        "duplicate_labels": read_csv(ground_truth / "duplicate_labels.csv"),
        "entity_match_labels": read_csv(ground_truth / "entity_match_labels.csv"),
        "metadata_quality_labels": read_csv(ground_truth / "metadata_quality_labels.csv"),
        "evidence_quality_labels": read_csv(ground_truth / "evidence_quality_labels.csv"),
    }
    entities = read_csv(ground_truth / "entities.csv")
    snapshots = tables["metadata"]
    known_ids = {row["artifact_id"] for row in snapshots}
    entity_for_artifact = {
        row["artifact_id"]: row["true_entity_id"] for row in tables["entity_labels"]
    }

    def check(condition: bool, message: str) -> None:
        if not condition:
            errors.append(message)

    check(len(entities) >= 24, f"Expected at least 24 entities, found {len(entities)}")
    check(len(snapshots) >= 600, f"Expected at least 600 snapshots, found {len(snapshots)}")
    check(len(known_ids) == len(snapshots), "Duplicate artifact IDs in snapshots.csv")
    check(len(tables["entity_labels"]) == len(snapshots),
          "Entity-label count does not equal snapshot count")
    expected_snapshot_count = len(entities) * int(manifest["snapshots_per_entity"])
    check(len(snapshots) == expected_snapshot_count,
          f"Expected {expected_snapshot_count} snapshots from manifest, found {len(snapshots)}")
    check(int(manifest["snapshot_count"]) == len(snapshots),
          "Manifest snapshot_count does not match snapshots.csv")

    valid_hashes = 0
    metadata_by_id = {row["artifact_id"]: row for row in snapshots}
    for row in snapshots:
        html_path = (DATASET_DIR / row["html_path"]).resolve()
        if not html_path.is_relative_to(RAW_DIR):
            errors.append(f"{row['artifact_id']}: HTML path escapes raw/")
            continue
        if not html_path.is_file():
            errors.append(f"{row['artifact_id']}: HTML file is missing")
            continue
        if file_hash(html_path) != row["content_hash"]:
            errors.append(f"{row['artifact_id']}: SHA-256 mismatch")
        else:
            valid_hashes += 1

    for table_name, rows in tables.items():
        expected = manifest["counts"].get(table_name)
        if table_name != "metadata":
            check(expected == len(rows),
                  f"Manifest count for {table_name} does not match generated labels")

    check(len(tables["events"]) >= 20,
          f"Expected at least 20 historical events, found {len(tables['events'])}")
    check(len(tables["duplicate_labels"]) >= 50,
          f"Expected at least 50 duplicate/hard-negative labels, found {len(tables['duplicate_labels'])}")
    check(len(tables["entity_match_labels"]) >= 50,
          f"Expected at least 50 entity-match labels, found {len(tables['entity_match_labels'])}")

    for row in tables["change_labels"]:
        check(row["previous_artifact_id"] in known_ids,
              f"Unknown previous change artifact: {row['previous_artifact_id']}")
        check(row["current_artifact_id"] in known_ids,
              f"Unknown current change artifact: {row['current_artifact_id']}")
        check(entity_for_artifact.get(row["previous_artifact_id"])
              == entity_for_artifact.get(row["current_artifact_id"]),
              f"{row['change_id']}: change pair crosses entity identities")

    for row in tables["events"]:
        check(row["entity_id"] in {entity["entity_id"] for entity in entities},
              f"Unknown event entity: {row['entity_id']}")
        check(row["event_type"] in {"rename", "domain_migration"},
              f"Unsupported event type: {row['event_type']}")

    for row in tables["duplicate_labels"]:
        first, second = row["artifact_id_1"], row["artifact_id_2"]
        check(first in known_ids and second in known_ids,
              f"{row['duplicate_id']}: unknown artifact reference")
        check(first != second, f"{row['duplicate_id']}: pair references same artifact")
        if first in metadata_by_id and second in metadata_by_id:
            hashes_equal = metadata_by_id[first]["content_hash"] == metadata_by_id[second]["content_hash"]
            if row["duplicate_type"] == "exact":
                check(row["is_duplicate"] == "TRUE" and hashes_equal,
                      f"{row['duplicate_id']}: exact duplicate label/hash mismatch")
            elif row["duplicate_type"] == "near_duplicate":
                check(row["is_duplicate"] == "TRUE" and not hashes_equal,
                      f"{row['duplicate_id']}: near-duplicate label/hash mismatch")
            elif row["duplicate_type"] == "hard_negative":
                check(row["is_duplicate"] == "FALSE" and not hashes_equal,
                      f"{row['duplicate_id']}: hard-negative label/hash mismatch")
            else:
                errors.append(f"{row['duplicate_id']}: unknown duplicate_type")

    for row in tables["entity_match_labels"]:
        first, second = row["artifact_id_1"], row["artifact_id_2"]
        check(first in known_ids and second in known_ids,
              f"{row['match_id']}: unknown artifact reference")
        actual_same = entity_for_artifact.get(first) == entity_for_artifact.get(second)
        check(row["same_entity"].upper() == str(actual_same).upper(),
              f"{row['match_id']}: same_entity disagrees with entity ground truth")
        check(row["match_type"] in {"positive", "hard_negative", "ambiguous"},
              f"{row['match_id']}: unknown match_type")
        check(first != second, f"{row['match_id']}: pair references same artifact")

    events_by_entity_and_date = {
        (row["entity_id"], row["event_date"]) for row in tables["events"]
    }
    for row in tables["metadata_quality_labels"]:
        artifact_id, field, issue = row["artifact_id"], row["metadata_field"], row["quality_issue"]
        check(artifact_id in known_ids, f"Unknown metadata-quality artifact: {artifact_id}")
        snapshot = metadata_by_id.get(artifact_id, {})
        if issue == "missing_timestamp" or issue == "missing_metadata":
            check(not snapshot.get(field, "").strip(),
                  f"{artifact_id}: {field} should be missing for {issue}")
        elif issue == "timestamp_conflict" and field == "capture_time":
            try:
                check(snapshot["capture_time"] < snapshot["publication_time"],
                      f"{artifact_id}: capture_time should predate publication_time")
            except KeyError:
                errors.append(f"{artifact_id}: missing timestamp-conflict fields")
        elif issue == "timestamp_conflict" and field == "event_time":
            entity_id = entity_for_artifact.get(artifact_id, "")
            check(
                (entity_id, snapshot.get("event_time", "")) not in events_by_entity_and_date,
                f"{artifact_id}: event_time should conflict with the event record",
            )
        else:
            errors.append(f"{artifact_id}: unsupported metadata issue {issue}/{field}")

    for row in tables["evidence_quality_labels"]:
        artifact_id = row["artifact_id"]
        check(artifact_id in known_ids, f"Unknown evidence-quality artifact: {artifact_id}")
        path = DATASET_DIR / metadata_by_id.get(artifact_id, {}).get("html_path", "")
        if path.is_file():
            content = path.read_text(encoding="utf-8")
            if row["evidence_issue"] == "incomplete_evidence":
                check("<h1>" not in content,
                      f"{artifact_id}: incomplete evidence should omit the heading")
            elif row["evidence_issue"] == "contradictory_evidence":
                check('class="ownership-claim"' in content,
                      f"{artifact_id}: contradictory evidence marker is missing")
            else:
                errors.append(f"{artifact_id}: unknown evidence issue")

    distributions = manifest.get("label_distributions", {})
    actual_distributions = {
        "event_types": dict(Counter(row["event_type"] for row in tables["events"])),
        "duplicate_types": dict(Counter(row["duplicate_type"] for row in tables["duplicate_labels"])),
        "match_types": dict(Counter(row["match_type"] for row in tables["entity_match_labels"])),
        "metadata_issues": dict(Counter(row["quality_issue"] for row in tables["metadata_quality_labels"])),
        "evidence_issues": dict(Counter(row["evidence_issue"] for row in tables["evidence_quality_labels"])),
        "change_types": dict(Counter(row["change_type"] for row in tables["change_labels"])),
    }
    check(distributions == actual_distributions,
          "Manifest label distributions do not match ground-truth CSV files")

    print("=" * 60)
    print("DATASET A - INTEGRITY VALIDATION")
    print("=" * 60)
    print(f"Entities: {len(entities)}")
    print(f"Snapshots: {len(snapshots)}")
    print(f"Change labels: {len(tables['change_labels'])}")
    print(f"Historical events: {len(tables['events'])}")
    print(f"Duplicate / hard-negative labels: {len(tables['duplicate_labels'])}")
    print(f"Entity-match labels: {len(tables['entity_match_labels'])}")
    print(f"Metadata-quality labels: {len(tables['metadata_quality_labels'])}")
    print(f"Evidence-quality labels: {len(tables['evidence_quality_labels'])}")
    print(f"Valid SHA-256 hashes: {valid_hashes}")
    if errors:
        print(f"VALIDATION FAILED: {len(errors)} issue(s) found.")
        for error in errors:
            print("[ERROR]", error)
    else:
        print("VALIDATION PASSED.")
    return errors


if __name__ == "__main__":
    raise SystemExit(1 if validate_dataset() else 0)
