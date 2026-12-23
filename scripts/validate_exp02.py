"""Audit EXP02 pair provenance against Dataset A source data."""

from __future__ import annotations

import csv
import difflib
import hashlib
import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "dataset_a"
EXP02_DIR = PROJECT_ROOT / "results" / "exp02"
OUTPUT_FILES = {
    "pair_provenance": EXP02_DIR / "comparison_pair_provenance.csv",
    "validation_json": EXP02_DIR / "validation_results.json",
    "validation_markdown": EXP02_DIR / "validation_results.md",
}

CHANGE_TO_BINARY = {
    "content_addition": ("1", "substantive"),
    "content_deletion": ("1", "substantive"),
    "organization_rename": ("1", "substantive"),
    "domain_migration": ("1", "substantive"),
    "formatting_only": ("0", "non_substantive"),
    "exact_duplicate": ("0", "non_substantive"),
    "near_duplicate": ("0", "non_substantive"),
}
CSV_TABLES = {
    "metadata": DATASET_DIR / "metadata" / "snapshots.csv",
    "entities": DATASET_DIR / "ground_truth" / "entities.csv",
    "entity_labels": DATASET_DIR / "ground_truth" / "entity_labels.csv",
    "change_labels": DATASET_DIR / "ground_truth" / "change_labels.csv",
    "events": DATASET_DIR / "ground_truth" / "events.csv",
    "duplicate_labels": DATASET_DIR / "ground_truth" / "duplicate_labels.csv",
    "entity_match_labels": DATASET_DIR / "ground_truth" / "entity_match_labels.csv",
    "metadata_quality_labels": DATASET_DIR / "ground_truth" / "metadata_quality_labels.csv",
    "evidence_quality_labels": DATASET_DIR / "ground_truth" / "evidence_quality_labels.csv",
    "exp04_entity_splits": DATASET_DIR / "ground_truth" / "exp04_entity_splits.csv",
    "temporal_assertions": DATASET_DIR / "temporal_assertions.csv",
    "temporal_conflict_labels": DATASET_DIR / "ground_truth" / "temporal_conflict_labels.csv",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_path(value: str) -> str:
    return value.replace("\\", "/").lstrip("./")


class VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"head", "script", "style"}:
            self.hidden_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"head", "script", "style"} and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.parts.extend(data.split())


def visible_tokens(payload: bytes) -> list[str]:
    parser = VisibleTextParser()
    parser.feed(payload.decode("utf-8", errors="replace"))
    return parser.parts


def text_relation(before: bytes, after: bytes) -> str:
    left, right = visible_tokens(before), visible_tokens(after)
    if left == right:
        return "identical"
    operations = {
        opcode[0]
        for opcode in difflib.SequenceMatcher(
            None, left, right, autojunk=False
        ).get_opcodes()
        if opcode[0] != "equal"
    }
    if operations == {"insert"}:
        return "addition_only"
    if operations == {"delete"}:
        return "deletion_only"
    return "mixed_or_replaced"


def pair_key(first: str, second: str) -> tuple[str, str]:
    return tuple(sorted((first, second)))


def expected_payload_path(value: str) -> str:
    normalized = normalize_path(value)
    prefix = "data/dataset_a/"
    return normalized if normalized.startswith(prefix) else prefix + normalized


def audit() -> tuple[dict[str, Any], list[dict[str, str]]]:
    manifest_path = DATASET_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    protocol = json.loads((EXP02_DIR / "protocol.json").read_text(encoding="utf-8"))
    tables = {name: read_csv(path) for name, path in CSV_TABLES.items()}
    snapshots = tables["metadata"]
    changes = tables["change_labels"]
    pairs = read_csv(EXP02_DIR / "pair_level_predictions.csv")
    split_rows = tables["exp04_entity_splits"]

    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    def check(condition: bool, message: str) -> None:
        if not condition:
            errors.append(message)

    manifest_counts = manifest.get("counts", {})
    check(set(manifest_counts) == set(CSV_TABLES),
          "Dataset manifest table list does not match the CSV inputs.")
    for table, rows in tables.items():
        check(manifest_counts.get(table) == len(rows),
              f"Dataset manifest count for {table} does not match its CSV.")
    check(manifest.get("entity_count") == len(tables["entities"]),
          "Dataset manifest entity_count does not match entities.csv.")
    check(manifest.get("snapshot_count") == len(snapshots),
          "Dataset manifest snapshot_count does not match snapshots.csv.")

    snapshot_by_id = {row["artifact_id"]: row for row in snapshots}
    entity_by_artifact = {
        row["artifact_id"]: row["true_entity_id"] for row in tables["entity_labels"]
    }
    change_by_id = {row["change_id"]: row for row in changes}
    split_by_entity = {row["entity_id"]: row["split"] for row in split_rows}
    event_by_pair = {
        (row["before_artifact_id"], row["after_artifact_id"]): row
        for row in tables["events"]
    }

    check(len(snapshot_by_id) == len(snapshots),
          "Duplicate artifact IDs in snapshots.csv.")
    check(len(entity_by_artifact) == len(tables["entity_labels"]),
          "Duplicate artifact IDs in entity_labels.csv.")
    check(set(entity_by_artifact) == set(snapshot_by_id),
          "Entity labels do not cover exactly the snapshot artifacts.")
    known_entity_ids = {row["entity_id"] for row in tables["entities"]}
    check(set(entity_by_artifact.values()) <= known_entity_ids,
          "Entity labels reference an entity absent from entities.csv.")
    snapshots_per_entity = Counter(entity_by_artifact.values())
    check(
        set(snapshots_per_entity) == known_entity_ids
        and all(count == manifest.get("snapshots_per_entity")
                for count in snapshots_per_entity.values()),
        "Entity labels do not cover every entity with the manifest snapshot count.",
    )
    check(set(split_by_entity) == {row["entity_id"] for row in tables["entities"]},
          "EXP04 split table does not cover exactly the Dataset A entities.")
    check(len(split_by_entity) == len(split_rows),
          "Duplicate entities in the EXP04 split table.")
    check(all(value in {"dev", "test"} for value in split_by_entity.values()),
          "EXP04 split contains a label other than dev or test.")
    check(not (
        {entity for entity, split in split_by_entity.items() if split == "dev"}
        & {entity for entity, split in split_by_entity.items() if split == "test"}
    ), "An entity appears in both EXP04 development and test sets.")

    result_by_id: dict[str, dict[str, str]] = {}
    pair_occurrences: Counter[tuple[str, str]] = Counter()
    duplicate_ids: set[str] = set()
    duplicate_pairs: set[tuple[str, str]] = set()
    self_pairs: list[str] = []
    missing_ground_truth: list[str] = []
    invalid_labels: list[str] = []
    unsupported_evidence: list[str] = []
    evidence_findings: list[dict[str, str]] = []
    payload_problems: list[str] = []
    pair_records: list[dict[str, str]] = []

    for result in pairs:
        pair_id = result.get("change_id", "")
        if pair_id in result_by_id:
            duplicate_ids.add(pair_id)
        result_by_id[pair_id] = result
        first, second = result.get("artifact_a", ""), result.get("artifact_b", "")
        if first == second:
            self_pairs.append(pair_id)
        canonical_pair = pair_key(first, second)
        pair_occurrences[canonical_pair] += 1
        label = change_by_id.get(pair_id)
        if label is None:
            missing_ground_truth.append(pair_id)
        elif not label.get("ground_truth", "").strip():
            missing_ground_truth.append(pair_id)
        elif label["ground_truth"].strip().upper() != "TRUE":
            invalid_labels.append(f"{pair_id}: source ground_truth is not TRUE")

        original_type = label.get("change_type", "") if label else ""
        expected_binary, expected_class = CHANGE_TO_BINARY.get(
            original_type, ("", "")
        )
        if not expected_binary:
            invalid_labels.append(f"{pair_id}: unsupported change_type {original_type!r}")
        if label:
            expected_pair = (
                label.get("previous_artifact_id", ""),
                label.get("current_artifact_id", ""),
            )
            if (first, second) != expected_pair:
                errors.append(f"{pair_id}: result artifact order/IDs differ from Ground Truth.")
            if result.get("original_change_type", "") != original_type:
                errors.append(f"{pair_id}: result fine-grained label differs from Ground Truth.")
            if result.get("ground_truth_binary", "") != expected_binary:
                invalid_labels.append(f"{pair_id}: binary label conflicts with protocol mapping")
            if result.get("ground_truth_class", "") != expected_class:
                invalid_labels.append(f"{pair_id}: binary class conflicts with protocol mapping")

        artifact_a, artifact_b = snapshot_by_id.get(first), snapshot_by_id.get(second)
        if artifact_a is None or artifact_b is None:
            payload_problems.append(f"{pair_id}: one or both artifact IDs are absent from snapshots.csv")
        else:
            if entity_by_artifact.get(first) != entity_by_artifact.get(second):
                errors.append(f"{pair_id}: pair crosses entity identities.")
            path_a = artifact_a["html_path"]
            path_b = artifact_b["html_path"]
            expected_a = expected_payload_path(path_a)
            expected_b = expected_payload_path(path_b)
            if normalize_path(result.get("payload_a", "")) != expected_a:
                payload_problems.append(f"{pair_id}: payload_a path does not match artifact_a.")
            if normalize_path(result.get("payload_b", "")) != expected_b:
                payload_problems.append(f"{pair_id}: payload_b path does not match artifact_b.")
            file_a = DATASET_DIR / path_a
            file_b = DATASET_DIR / path_b
            if not file_a.is_file() or not file_b.is_file():
                payload_problems.append(f"{pair_id}: an HTML payload file is missing.")
                payload_a = payload_b = b""
            else:
                payload_a, payload_b = file_a.read_bytes(), file_b.read_bytes()
                if sha256(file_a) != artifact_a["content_hash"]:
                    payload_problems.append(f"{pair_id}: artifact_a payload hash mismatch.")
                if sha256(file_b) != artifact_b["content_hash"]:
                    payload_problems.append(f"{pair_id}: artifact_b payload hash mismatch.")

            relation = text_relation(payload_a, payload_b)
            byte_identical = bool(payload_a) and payload_a == payload_b
            evidence_note = "supported_by_current_checks"
            if label and payload_a and payload_b:
                if original_type == "formatting_only" and relation != "identical":
                    evidence_note = "formatting_only_conflicts_with_visible_text"
                    unsupported_evidence.append(
                        f"{pair_id}: formatting_only changes visible text ({relation})."
                    )
                elif original_type == "content_addition" and relation != "addition_only":
                    evidence_note = "content_addition_is_a_mixed_transition"
                    unsupported_evidence.append(
                        f"{pair_id}: content_addition is not addition-only ({relation})."
                    )
                elif original_type == "content_deletion" and relation != "deletion_only":
                    evidence_note = "content_deletion_is_a_mixed_transition"
                    unsupported_evidence.append(
                        f"{pair_id}: content_deletion is not deletion-only ({relation})."
                    )
                elif original_type == "exact_duplicate" and not byte_identical:
                    evidence_note = "exact_duplicate_payloads_differ"
                    unsupported_evidence.append(
                        f"{pair_id}: exact_duplicate payloads are not byte-identical."
                    )
                elif original_type == "near_duplicate" and (
                    byte_identical or relation != "identical"
                ):
                    evidence_note = "near_duplicate_lacks_text_equivalence"
                    unsupported_evidence.append(
                        f"{pair_id}: near_duplicate payloads lack text-equivalence evidence."
                    )
                elif original_type == "organization_rename":
                    event = event_by_pair.get((first, second))
                    if not event or event["event_type"] != "rename":
                        evidence_note = "rename_event_record_missing"
                        unsupported_evidence.append(
                            f"{pair_id}: no matching rename event record."
                        )
                elif original_type == "domain_migration":
                    event = event_by_pair.get((first, second))
                    if (
                        not event
                        or event["event_type"] != "domain_migration"
                        or artifact_a["source_uri"] == artifact_b["source_uri"]
                    ):
                        evidence_note = "domain_migration_evidence_missing"
                        unsupported_evidence.append(
                            f"{pair_id}: no matching domain-migration evidence."
                        )
                if evidence_note != "supported_by_current_checks":
                    evidence_findings.append({
                        "pair_id": pair_id,
                        "change_type": original_type,
                        "visible_text_relation": relation,
                        "assessment": evidence_note,
                    })

            entity_id = entity_by_artifact.get(first, "")
            pair_records.append({
                "pair_id": pair_id,
                "entity_id": entity_id,
                "artifact_a_id": first,
                "artifact_b_id": second,
                "artifact_a_path": path_a,
                "artifact_b_path": path_b,
                "artifact_a_sha256": artifact_a["content_hash"],
                "artifact_b_sha256": artifact_b["content_hash"],
                "change_type": original_type,
                "ground_truth_binary": expected_binary,
                "ground_truth_class": expected_class,
                "exp04_entity_split_not_exp02": split_by_entity.get(entity_id, ""),
                "visible_text_relation": relation,
                "byte_identical": str(byte_identical).lower(),
                "evidence_assessment": evidence_note,
                "pair_source": "data/dataset_a/ground_truth/change_labels.csv",
            })

    duplicate_pairs = {
        pair for pair, count in pair_occurrences.items() if count > 1
    }
    check(not duplicate_ids, f"Duplicate pair IDs: {sorted(duplicate_ids)}")
    check(not duplicate_pairs, f"Duplicate unordered artifact pairs: {sorted(duplicate_pairs)}")
    check(not self_pairs, f"Self-comparison pairs: {sorted(self_pairs)}")
    check(not missing_ground_truth,
          f"Pairs without a non-empty source Ground Truth label: {sorted(missing_ground_truth)}")
    check(not invalid_labels, "; ".join(invalid_labels))
    check(not payload_problems, "; ".join(payload_problems))
    for finding in unsupported_evidence:
        errors.append(finding)
    check(len(pairs) == len(changes),
          f"EXP02 rows ({len(pairs)}) do not match change-label rows ({len(changes)}).")
    check(set(result_by_id) == set(change_by_id),
          "EXP02 pair IDs do not match change-label IDs exactly.")
    check(protocol.get("n_labeled_pairs_evaluated") == len(pairs),
          "Protocol pair count does not match pair_level_predictions.csv.")
    check(protocol.get("n_excluded") == len(read_csv(EXP02_DIR / "excluded_pairs.csv"))
          if (EXP02_DIR / "excluded_pairs.csv").stat().st_size else
          protocol.get("n_excluded") == 0,
          "Protocol excluded-pair count does not match excluded_pairs.csv.")
    check(protocol.get("dataset") == manifest.get("dataset"),
          "EXP02 protocol dataset name does not match Dataset A manifest.")

    actual_label_counts = dict(Counter(row["change_type"] for row in changes))
    check(protocol.get("fine_grained_label_counts") == actual_label_counts,
          "Protocol fine-grained label counts do not match change_labels.csv.")
    check(manifest.get("label_distributions", {}).get("change_types") == actual_label_counts,
          "Dataset manifest change-label counts do not match change_labels.csv.")

    if not protocol.get("dataset_version") and not protocol.get("dataset_manifest_sha256"):
        warnings.append(
            "Protocol does not pin a dataset version or manifest hash; pair IDs match "
            "the current labels, but the exact input revision cannot be proven."
        )
    warnings.extend([
        "EXP02 has no Development/Test split. The dev/test values in the provenance CSV "
        "are inherited from the separate EXP04 entity split, not EXP02 assignments.",
        "The protocol says threshold 0.92 was fixed a priori, but no EXP02 runner or "
        "preregistration in this repository independently proves that it was not tuned "
        "against these labels.",
        "Ground Truth is seeded synthetic scenario data; there are no independent human "
        "annotations or adjudications supporting real-world accuracy claims.",
    ])

    checks.update({
        "entities": len(tables["entities"]),
        "artifacts_snapshots": len(snapshots),
        "comparison_pairs": len(pairs),
        "unique_artifacts_referenced": len({
            artifact
            for row in pairs
            for artifact in (row["artifact_a"], row["artifact_b"])
        }),
        "unique_ordered_pairs": len(pair_occurrences),
        "duplicate_pair_count": len(duplicate_pairs),
        "self_pair_count": len(self_pairs),
        "missing_ground_truth_count": len(missing_ground_truth),
        "invalid_label_count": len(invalid_labels),
        "payload_issue_count": len(payload_problems),
        "unsupported_evidence_count": len(unsupported_evidence),
        "evidence_findings": evidence_findings,
        "payloads_with_javascript": sum(
            1
            for snapshot in snapshots
            if re.search(
                rb"<\s*script\b",
                (DATASET_DIR / snapshot["html_path"]).read_bytes(),
                flags=re.IGNORECASE,
            )
        ),
        "fine_grained_label_counts": actual_label_counts,
        "exp04_entity_split_counts": dict(Counter(row["split"] for row in split_rows)),
        "pair_counts_by_inherited_exp04_split": dict(
            Counter(record["exp04_entity_split_not_exp02"] for record in pair_records)
        ),
        "pair_counts_by_label_and_inherited_exp04_split": {
            f"{change_type}:{split}": count
            for (change_type, split), count in Counter(
                (record["change_type"], record["exp04_entity_split_not_exp02"])
                for record in pair_records
            ).items()
        },
        "pair_counts_by_visible_text_relation": dict(
            Counter(record["visible_text_relation"] for record in pair_records)
        ),
        "hashes": {
            "dataset_manifest_sha256": sha256(manifest_path),
            "snapshots_csv_sha256": sha256(CSV_TABLES["metadata"]),
            "change_labels_csv_sha256": sha256(CSV_TABLES["change_labels"]),
            "pair_level_predictions_sha256": sha256(
                EXP02_DIR / "pair_level_predictions.csv"
            ),
            "protocol_sha256": sha256(EXP02_DIR / "protocol.json"),
        },
        "status": "FAIL" if errors else ("WARNING" if warnings else "PASS"),
        "errors": errors,
        "warnings": warnings,
    })
    return checks, pair_records


def write_outputs(report: dict[str, Any], pairs: list[dict[str, str]]) -> None:
    with OUTPUT_FILES["pair_provenance"].open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(pairs[0]) if pairs else [])
        if pairs:
            writer.writeheader()
            writer.writerows(pairs)
    OUTPUT_FILES["validation_json"].write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# EXP02 validation results",
        "",
        f"**Status: {report['status']}**",
        "",
        "The validator compares EXP02 rows with Dataset A source labels, snapshot "
        "metadata, payload files, hashes, and the Dataset A manifest.",
        "",
        "## Counts",
        "",
        "| Check | Result |",
        "|---|---:|",
    ]
    for key in (
        "entities", "artifacts_snapshots", "comparison_pairs",
        "unique_artifacts_referenced", "unique_ordered_pairs",
        "duplicate_pair_count", "self_pair_count", "missing_ground_truth_count",
        "invalid_label_count", "payload_issue_count", "unsupported_evidence_count",
        "payloads_with_javascript",
    ):
        lines.append(f"| {key.replace('_', ' ')} | {report[key]} |")
    for heading, key in (("Errors", "errors"), ("Warnings", "warnings")):
        lines.extend(["", f"## {heading}", ""])
        lines.extend([f"- {message}" for message in report[key]] or ["- None."])
    lines.extend(["", "## Input hashes", ""])
    for name, value in report["hashes"].items():
        lines.append(f"- `{name}`: `{value}`")
    lines.extend([
        "",
        f"Full pair provenance: [`comparison_pair_provenance.csv`](comparison_pair_provenance.csv).",
        "",
    ])
    OUTPUT_FILES["validation_markdown"].write_text(
        "\n".join(lines), encoding="utf-8"
    )


def main() -> int:
    report, pairs = audit()
    write_outputs(report, pairs)
    print(json.dumps({
        "status": report["status"],
        "errors": len(report["errors"]),
        "warnings": len(report["warnings"]),
        "pairs": report["comparison_pairs"],
        "artifacts_referenced": report["unique_artifacts_referenced"],
    }, indent=2))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
