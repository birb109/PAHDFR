"""Validate Dataset A files, hashes, labels, and controlled edge cases."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "dataset_a"
RAW_DIR = (DATASET_DIR / "raw").resolve()
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_timestamp(value: str) -> datetime | None:
    if not value.strip():
        return None
    for timestamp_format in (TIMESTAMP_FORMAT, "%Y-%m-%d"):
        try:
            return datetime.strptime(value, timestamp_format)
        except ValueError:
            continue
    return None


def check_reproducibility(seed: int) -> list[str]:
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="dataset_a_repro_") as temporary_dir:
        regenerated_dir = Path(temporary_dir) / "dataset_a"
        entities_dir = regenerated_dir / "ground_truth"
        entities_dir.mkdir(parents=True)
        shutil.copyfile(
            DATASET_DIR / "ground_truth" / "entities.csv",
            entities_dir / "entities.csv",
        )
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT_ROOT / "scripts" / "generate_dataset_a.py"),
                    "--seed",
                    str(seed),
                    "--dataset-dir",
                    str(regenerated_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return [f"Could not verify seeded reproducibility: {error}"]
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            return [f"Seeded regeneration failed: {detail}"]

        generated_files = {
            path.relative_to(DATASET_DIR): path.read_bytes()
            for path in DATASET_DIR.rglob("*")
            if path.is_file()
        }
        regenerated_files = {
            path.relative_to(regenerated_dir): path.read_bytes()
            for path in regenerated_dir.rglob("*")
            if path.is_file()
        }
        if generated_files.keys() != regenerated_files.keys():
            errors.append("Seeded regeneration produced a different set of files")
        for relative_path in generated_files.keys() & regenerated_files.keys():
            if generated_files[relative_path] != regenerated_files[relative_path]:
                errors.append(f"Seeded regeneration differs at {relative_path}")
    return errors


def validate_dataset() -> list[str]:
    errors: list[str] = []
    manifest_path = DATASET_DIR / "manifest.json"
    if not manifest_path.is_file():
        return [f"Missing generation manifest: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ground_truth = DATASET_DIR / "ground_truth"
    tables = {
        "metadata": read_csv(DATASET_DIR / "metadata" / "snapshots.csv"),
        "entities": read_csv(ground_truth / "entities.csv"),
        "entity_labels": read_csv(ground_truth / "entity_labels.csv"),
        "change_labels": read_csv(ground_truth / "change_labels.csv"),
        "events": read_csv(ground_truth / "events.csv"),
        "exp04_entity_splits": read_csv(
            ground_truth / "exp04_entity_splits.csv"
        ),
        "duplicate_labels": read_csv(ground_truth / "duplicate_labels.csv"),
        "entity_match_labels": read_csv(ground_truth / "entity_match_labels.csv"),
        "metadata_quality_labels": read_csv(ground_truth / "metadata_quality_labels.csv"),
        "evidence_quality_labels": read_csv(ground_truth / "evidence_quality_labels.csv"),
        "temporal_assertions": read_csv(DATASET_DIR / "temporal_assertions.csv"),
        "temporal_conflict_labels": read_csv(
            ground_truth / "temporal_conflict_labels.csv"
        ),
    }
    entities = tables["entities"]
    snapshots = tables["metadata"]
    known_ids = {row["artifact_id"] for row in snapshots}
    entity_for_artifact = {
        row["artifact_id"]: row["true_entity_id"] for row in tables["entity_labels"]
    }

    def check(condition: bool, message: str) -> None:
        if not condition:
            errors.append(message)

    check(len(entities) == 30, f"Expected exactly 30 entities, found {len(entities)}")
    check(len(snapshots) == 720, f"Expected exactly 720 artifacts, found {len(snapshots)}")
    check(len(known_ids) == len(snapshots), "Duplicate artifact IDs in snapshots.csv")
    check(len(tables["entity_labels"]) == len(snapshots),
          "Entity-label count does not equal snapshot count")
    check(manifest.get("entity_count") == 30,
          "Manifest entity_count must be 30")
    check(manifest.get("snapshots_per_entity") == 24,
          "Manifest snapshots_per_entity must be 24")
    expected_snapshot_count = 30 * 24
    check(len(snapshots) == expected_snapshot_count,
          f"Expected {expected_snapshot_count} snapshots from manifest, found {len(snapshots)}")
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

    manifest_counts = manifest.get("counts", {})
    if not isinstance(manifest_counts, dict):
        manifest_counts = {}
    check(set(manifest_counts) == set(tables),
          "Manifest counts do not list exactly the generated CSV tables")
    for table_name, rows in tables.items():
        check(manifest_counts.get(table_name) == len(rows),
              f"Manifest count for {table_name} does not match its CSV file")
    entity_snapshot_counts = Counter(
        row["true_entity_id"] for row in tables["entity_labels"]
    )
    check(
        set(entity_snapshot_counts) == {entity["entity_id"] for entity in entities}
        and all(count == 24 for count in entity_snapshot_counts.values()),
        "Each entity must have exactly 24 labeled snapshots",
    )
    check(
        manifest.get("snapshot_count") == len(snapshots),
        "Manifest snapshot_count does not match snapshots.csv",
    )
    try:
        errors.extend(check_reproducibility(int(manifest["seed"])))
    except (KeyError, TypeError, ValueError):
        errors.append("Manifest seed is missing or invalid; reproducibility was not checked")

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

    events_by_after_artifact: dict[str, dict[str, str]] = {}
    change_by_pair = {
        (row["previous_artifact_id"], row["current_artifact_id"]): row
        for row in tables["change_labels"]
    }
    for row in tables["events"]:
        check(row["entity_id"] in {entity["entity_id"] for entity in entities},
              f"Unknown event entity: {row['entity_id']}")
        check(row["event_type"] in {"rename", "domain_migration"},
              f"Unsupported event type: {row['event_type']}")
        check(row.get("split") in {"dev", "test"},
              f"{row['event_id']}: invalid evaluation split")
        before_id = row.get("before_artifact_id", "")
        after_id = row.get("after_artifact_id", "")
        check(before_id in known_ids and after_id in known_ids,
              f"{row['event_id']}: unknown event-boundary artifact")
        check(after_id not in events_by_after_artifact,
              f"{row['event_id']}: multiple events share the first changed snapshot")
        if after_id:
            events_by_after_artifact[after_id] = row
        if before_id in metadata_by_id and after_id in metadata_by_id:
            before = metadata_by_id[before_id]
            after = metadata_by_id[after_id]
            check(entity_for_artifact.get(before_id) == row["entity_id"]
                  == entity_for_artifact.get(after_id),
                  f"{row['event_id']}: event boundary crosses entities")
            try:
                check(
                    int(after_id.rsplit("_S", 1)[1])
                    == int(before_id.rsplit("_S", 1)[1]) + 1,
                    f"{row['event_id']}: event-boundary snapshots are not consecutive",
                )
            except (IndexError, ValueError):
                errors.append(f"{row['event_id']}: malformed event-boundary artifact ID")
            before_capture = parse_timestamp(before.get("capture_time", ""))
            after_capture = parse_timestamp(after.get("capture_time", ""))
            reference_start = parse_timestamp(row.get("reference_start", ""))
            reference_end = parse_timestamp(row.get("reference_end", ""))
            event_time = parse_timestamp(row.get("event_date", ""))
            check(before_capture is not None and after_capture is not None,
                  f"{row['event_id']}: event-boundary Capture Time is missing or invalid")
            check(reference_start is not None and reference_end is not None,
                  f"{row['event_id']}: reference interval is missing or invalid")
            if before_capture and after_capture and reference_start and reference_end:
                check(reference_start == before_capture and reference_end == after_capture,
                      f"{row['event_id']}: reference interval disagrees with boundary Capture Time")
                check(reference_start < reference_end,
                      f"{row['event_id']}: reference interval is not increasing")
            if event_time and reference_start and reference_end:
                check(reference_start <= event_time <= reference_end,
                      f"{row['event_id']}: Event Time is outside its reference interval")
                check(event_time not in {reference_start, reference_end},
                      f"{row['event_id']}: Event Time defaults to a boundary Capture Time")
            else:
                errors.append(f"{row['event_id']}: Event Time is missing or invalid")
            expected_change = (
                "organization_rename" if row["event_type"] == "rename"
                else "domain_migration"
            )
            change = change_by_pair.get((before_id, after_id))
            check(change is not None and change["change_type"] == expected_change,
                  f"{row['event_id']}: event boundary does not match its change label")
            if after_capture and event_time:
                check(after_capture != event_time,
                      f"{row['event_id']}: Event Time equals the changed snapshot Capture Time")

    event_time_conflicts = {
        row["artifact_id"]
        for row in tables["metadata_quality_labels"]
        if row["metadata_field"] == "event_time"
        and row["quality_issue"] == "timestamp_conflict"
    }
    for artifact_id, event in events_by_after_artifact.items():
        snapshot_event_time = metadata_by_id.get(artifact_id, {}).get("event_time", "")
        if artifact_id in event_time_conflicts:
            check(bool(snapshot_event_time)
                  and snapshot_event_time != event["event_date"],
                  f"{artifact_id}: labeled Event Time conflict is not present")
        else:
            check(snapshot_event_time == event["event_date"],
                  f"{artifact_id}: metadata Event Time disagrees with events.csv")

    events_by_id = {row["event_id"]: row for row in tables["events"]}
    labels_by_case = {
        row["case_id"]: row for row in tables["temporal_conflict_labels"]
    }
    assertions_by_case: dict[str, list[dict[str, str]]] = {}
    for assertion in tables["temporal_assertions"]:
        assertions_by_case.setdefault(assertion["case_id"], []).append(assertion)

    check(
        len(labels_by_case) == len(tables["temporal_conflict_labels"]),
        "Duplicate temporal-conflict case IDs",
    )
    forbidden_assertion_fields = {
        "split", "ground_truth_status", "conflict_type", "reference_value",
    }
    check(
        not forbidden_assertion_fields.intersection(
            tables["temporal_assertions"][0].keys()
            if tables["temporal_assertions"] else set()
        ),
        "Temporal assertion inputs contain ground-truth-only fields",
    )
    expected_scenarios = {
        "two_source_disagreement": "conflict",
        "metadata_reference_mismatch": "conflict",
        "reference_interval_violation": "conflict",
        "shared_reference_mismatch": "conflict",
        "precision_compatible": "no_conflict",
        "consistent_sources": "no_conflict",
        "insufficient_source": "insufficient_data",
    }
    scenario_counts_by_split: dict[str, Counter[str]] = {
        "dev": Counter(),
        "test": Counter(),
    }
    entities_by_split: dict[str, set[str]] = {"dev": set(), "test": set()}
    event_splits: dict[str, set[str]] = {}
    for label in tables["temporal_conflict_labels"]:
        case_id = label["case_id"]
        split = label["split"]
        status = label["ground_truth_status"]
        scenario = label["scenario"]
        scenario_counts_by_split.setdefault(split, Counter())[scenario] += 1
        entities_by_split.setdefault(split, set()).add(label["entity_id"])
        event_splits.setdefault(label["event_id"], set()).add(split)
        check(split in {"dev", "test"}, f"{case_id}: invalid temporal split {split}")
        check(status == expected_scenarios.get(scenario),
              f"{case_id}: scenario and ground-truth status disagree")
        check(label["temporal_field"] == "event_time",
              f"{case_id}: unsupported temporal field")
        check(label["artifact_id"] in known_ids,
              f"{case_id}: unknown artifact ID")
        event = events_by_id.get(label["event_id"])
        check(event is not None, f"{case_id}: unknown event reference")
        if event is not None:
            check(label["entity_id"] == event["entity_id"],
                  f"{case_id}: entity does not match referenced event")
            check(label["artifact_id"] == event["after_artifact_id"],
                  f"{case_id}: artifact is not the first changed snapshot")
            check(label["reference_value"] == event["event_date"],
                  f"{case_id}: reference value disagrees with independent event ground truth")
            check(label["reference_start"] == event["reference_start"]
                  and label["reference_end"] == event["reference_end"],
                  f"{case_id}: reference interval disagrees with event ground truth")

        assertions = assertions_by_case.get(case_id, [])
        expected_assertion_count = 1 if scenario == "insufficient_source" else 2
        check(len(assertions) == expected_assertion_count,
              f"{case_id}: wrong number of temporal source assertions")
        expected_sources = {
            (label["source_a"], label["source_a_value"], label["source_a_precision"]),
        }
        if label["source_b"]:
            expected_sources.add((
                label["source_b"], label["source_b_value"], label["source_b_precision"]
            ))
        actual_sources = set()
        for assertion in assertions:
            actual_sources.add((
                assertion["source_id"], assertion["time_value"], assertion["precision"]
            ))
            check(assertion["event_id"] == label["event_id"]
                  and assertion["entity_id"] == label["entity_id"]
                  and assertion["artifact_id"] == label["artifact_id"],
                  f"{case_id}: assertion identity disagrees with the label")
            check(assertion["temporal_field"] == label["temporal_field"],
                  f"{case_id}: assertion field disagrees with the label")
            check(assertion["reference_start"] == label["reference_start"]
                  and assertion["reference_end"] == label["reference_end"],
                  f"{case_id}: assertion reference bounds disagree with the label")
            time_value = parse_timestamp(assertion["time_value"])
            check(time_value is not None,
                  f"{case_id}: source assertion has an invalid time")
            check(assertion["precision"] in {"day", "second"},
                  f"{case_id}: unsupported assertion precision")
        check(actual_sources == expected_sources,
              f"{case_id}: source assertions disagree with temporal ground truth")

        source_a_time = parse_timestamp(label["source_a_value"])
        source_b_time = parse_timestamp(label["source_b_value"])
        reference_time = parse_timestamp(label["reference_value"])
        interval_start = parse_timestamp(label["reference_start"])
        interval_end = parse_timestamp(label["reference_end"])
        if scenario == "two_source_disagreement":
            check(
                source_a_time is not None
                and source_b_time is not None
                and source_a_time != source_b_time
                and interval_start is not None
                and interval_end is not None
                and interval_start <= source_a_time <= interval_end
                and interval_start <= source_b_time <= interval_end,
                f"{case_id}: expected two different in-interval source times",
            )
        elif scenario in {"metadata_reference_mismatch", "reference_interval_violation"}:
            check(
                source_a_time is not None and source_b_time is not None
                and source_a_time != source_b_time
                and interval_start is not None and interval_end is not None
                and (
                    source_a_time < interval_start or source_a_time > interval_end
                    or source_b_time < interval_start or source_b_time > interval_end
                ),
                f"{case_id}: expected a source time outside the reference interval",
            )
        elif scenario == "shared_reference_mismatch":
            check(
                source_a_time is not None and source_a_time == source_b_time
                and source_a_time != reference_time
                and interval_start is not None and interval_end is not None
                and interval_start <= source_a_time <= interval_end,
                f"{case_id}: expected matching source values that miss the reference",
            )
        elif scenario == "precision_compatible":
            check(
                source_a_time is not None and source_b_time is not None
                and source_a_time.date() == source_b_time.date()
                and {label["source_a_precision"], label["source_b_precision"]}
                == {"day", "second"},
                f"{case_id}: expected overlapping day/second precision",
            )
        elif scenario == "consistent_sources":
            check(source_a_time is not None
                  and source_a_time == source_b_time == reference_time,
                  f"{case_id}: consistent sources must match the reference")
        elif scenario == "insufficient_source":
            check(not label["source_b"] and not label["source_b_value"],
                  f"{case_id}: insufficient-data case includes a second source")

    protocol = manifest.get("temporal_conflict_protocol", {})
    protocol_dev_entities = set(protocol.get("development_entities", []))
    protocol_test_entities = set(protocol.get("test_entities", []))
    protocol_dev_event_entities = set(
        protocol.get("development_event_entities", [])
    )
    protocol_test_event_entities = set(protocol.get("test_event_entities", []))
    entity_split_rows = tables["exp04_entity_splits"]
    entity_split_map = {row["entity_id"]: row["split"] for row in entity_split_rows}
    check(len(entity_split_map) == len(entity_split_rows),
          "Duplicate entity IDs in EXP04 split labels")
    check(set(entity_split_map) == {row["entity_id"] for row in entities},
          "EXP04 split labels must cover all Dataset A entities")
    check(all(split in {"dev", "test"} for split in entity_split_map.values()),
          "EXP04 entity split labels contain an unsupported split")
    check(Counter(entity_split_map.values()) == {"dev": 15, "test": 15},
          "EXP04 entity splits must be balanced across all 30 entities")
    check(all(row["split"] == entity_split_map.get(row["entity_id"])
              for row in tables["events"]),
          "Event split labels disagree with the entity split table")
    check(protocol.get("split_unit") == "entity_id",
          "Temporal conflict splits must be assigned by entity")
    check(protocol.get("parameter_selection") == "development_only",
          "Temporal conflict parameter selection must be development-only")
    check(protocol.get("test_set_used_for_parameter_selection") is False,
          "Temporal conflict test set is marked as a parameter-selection input")
    check(not (entities_by_split.get("dev", set())
               & entities_by_split.get("test", set())),
          "Temporal conflict development and test sets share entities")
    check(protocol_dev_entities
          == {entity_id for entity_id, split in entity_split_map.items()
              if split == "dev"},
          "Manifest development entities do not match the entity split table")
    check(protocol_test_entities
          == {entity_id for entity_id, split in entity_split_map.items()
              if split == "test"},
          "Manifest test entities do not match the entity split table")
    check(protocol_dev_event_entities == entities_by_split.get("dev", set()),
          "Manifest development event entities do not match conflict labels")
    check(protocol_test_event_entities == entities_by_split.get("test", set()),
          "Manifest test event entities do not match conflict labels")
    event_counts_by_split = Counter(row["split"] for row in tables["events"])
    check(event_counts_by_split == {"dev": 15, "test": 13},
          "EXP04 Ground Truth must split into exactly 15 dev and 13 test events")
    check(all(len(splits) == 1 for splits in event_splits.values()),
          "A temporal event appears in more than one split")
    for split in ("dev", "test"):
        check(all(scenario_counts_by_split[split][scenario] > 0
                  for scenario in expected_scenarios),
              f"{split}: missing one or more temporal conflict scenarios")
    check(
        any(row["split"] == "test" and row["ground_truth_status"] == "conflict"
            for row in tables["temporal_conflict_labels"]),
        "Temporal conflict test set contains no positive conflict cases",
    )

    quality_label_keys = {
        (row["artifact_id"], row["metadata_field"], row["quality_issue"])
        for row in tables["metadata_quality_labels"]
    }
    for snapshot in snapshots:
        artifact_id = snapshot["artifact_id"]
        for field, issue in (
            ("capture_time", "missing_timestamp"),
            ("publication_time", "missing_metadata"),
        ):
            value = snapshot.get(field, "").strip()
            check(bool(value) or (artifact_id, field, issue) in quality_label_keys,
                  f"{artifact_id}: missing {field} has no quality label")
            if value:
                check(parse_timestamp(value) is not None,
                      f"{artifact_id}: {field} has an invalid timestamp")
        if not snapshot.get("source_uri", "").strip():
            check((artifact_id, "source_uri", "missing_metadata") in quality_label_keys,
                  f"{artifact_id}: missing source_uri has no quality label")
        event_time = snapshot.get("event_time", "").strip()
        if event_time:
            check(artifact_id in events_by_after_artifact,
                  f"{artifact_id}: Event Time has no corresponding ground-truth event")
            check(parse_timestamp(event_time) is not None,
                  f"{artifact_id}: event_time has an invalid timestamp")
        elif artifact_id in events_by_after_artifact:
            check(
                (artifact_id, "event_time", "missing_timestamp") in quality_label_keys
                or (artifact_id, "event_time", "missing_metadata") in quality_label_keys,
                f"{artifact_id}: missing event_time has no quality label",
            )
        publication_time = parse_timestamp(snapshot.get("publication_time", ""))
        capture_time = parse_timestamp(snapshot.get("capture_time", ""))
        if capture_time and publication_time and capture_time < publication_time:
            check(
                (artifact_id, "capture_time", "timestamp_conflict") in quality_label_keys,
                f"{artifact_id}: conflicting capture_time has no quality label",
            )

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
            event = events_by_after_artifact.get(artifact_id)
            check(event is not None and snapshot.get("event_time", "") != event["event_date"],
                  f"{artifact_id}: event_time should conflict with its event record")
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
        "temporal_conflict_splits": dict(Counter(
            row["split"] for row in tables["temporal_conflict_labels"]
        )),
        "temporal_conflict_statuses": dict(Counter(
            row["ground_truth_status"] for row in tables["temporal_conflict_labels"]
        )),
        "temporal_conflict_scenarios": dict(Counter(
            row["scenario"] for row in tables["temporal_conflict_labels"]
        )),
        "event_splits": dict(Counter(row["split"] for row in tables["events"])),
        "exp04_entity_splits": dict(Counter(
            row["split"] for row in tables["exp04_entity_splits"]
        )),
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
    print(f"Temporal conflict cases: {len(tables['temporal_conflict_labels'])}")
    print(
        "Temporal test conflicts: "
        f"{sum(row['split'] == 'test' and row['ground_truth_status'] == 'conflict' for row in tables['temporal_conflict_labels'])}"
    )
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
