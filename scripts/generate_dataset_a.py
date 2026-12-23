"""Generate the reproducible, controlled Dataset A benchmark."""

from __future__ import annotations

import argparse
import csv
import hashlib
from itertools import combinations
import json
import random
import re
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "dataset_a"
SNAPSHOTS_PER_ENTITY = 24
START_DATE = datetime(2020, 1, 1, tzinfo=timezone.utc)
GENERATOR_VERSION = "2.3"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def format_date(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def sample_event_time(before: datetime, after: datetime, rng: random.Random) -> datetime:
    """Sample a reproducible second strictly inside a snapshot reference interval."""
    interval_seconds = int((after - before).total_seconds())
    if interval_seconds < 2:
        raise ValueError("Event reference interval must contain an interior second.")
    return before + timedelta(seconds=rng.randrange(1, interval_seconds))


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def create_website_html(
    name: str,
    description: str,
    domain: str,
    snapshot_number: int,
    evidence_issue: str = "",
    contradictory_name: str = "",
    content_deletion: bool = False,
) -> str:
    projects = [
        "Community Development Program",
        "Research and Innovation Initiative",
        "Public Awareness Campaign",
        "Sustainable Development Project",
        "Digital Transformation Program",
    ]
    project = projects[sum(map(ord, description)) % len(projects)]
    introduction = description
    for threshold, addition in (
        (5, " Our organization continues to expand its activities and improve community services."),
        (9, " We are also developing new partnerships and collaborative initiatives."),
        (13, " Our latest activities focus on innovation and long-term sustainable development."),
        (17, " We welcome new partners and community members to participate in our programs."),
        (21, " Recent work emphasizes transparent reporting and measurable outcomes."),
    ):
        if snapshot_number >= threshold:
            introduction += addition
    if content_deletion:
        introduction = introduction.replace(
            " Our latest activities focus on innovation and long-term sustainable development.",
            "",
        )

    heading = "" if evidence_issue == "incomplete_evidence" else f"<h1>{escape(name)}</h1>"
    footer = f"<p>Website: {escape(domain)}</p>"
    conflict = ""
    if evidence_issue == "contradictory_evidence":
        conflict = (
            '<p class="ownership-claim">This site is operated by '
            f"{escape(contradictory_name)}.</p>"
        )
    style = (
        "<style>body { font-family: Arial; margin: 40px; } "
        "h1 { color: #245A80; }</style>"
        if snapshot_number % 6 == 0
        else ""
    )
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>{escape(name)}</title>
<link rel="canonical" href="https://{escape(domain)}/">
{style}
</head>
<body>
{heading}
<main><p>{escape(introduction)}</p>
<h2>Featured Program</h2><p>{escape(project)}</p>
{conflict}
</main>
<footer>{footer}</footer>
</body>
</html>
"""


def assign_scenarios(
    entities: list[dict[str, str]], rng: random.Random
) -> dict[str, dict[str, Any]]:
    """Assign event types to balanced, seeded cohorts, not selected methods."""
    shuffled = [row["entity_id"] for row in entities]
    rng.shuffle(shuffled)
    rename_ids = set(shuffled[:8] + shuffled[16:22])
    migration_ids = set(shuffled[8:16] + shuffled[16:22])
    deletion_ids = set(rng.sample(shuffled, 9))
    result: dict[str, dict[str, Any]] = {}
    for entity in entities:
        entity_id = entity["entity_id"]
        event_snapshots = rng.sample(range(8, 18), 2)
        result[entity_id] = {
            "rename_snapshot": event_snapshots[0] if entity_id in rename_ids else None,
            "migration_snapshot": (
                event_snapshots[1] if entity_id in migration_ids else None
            ),
            "deletion_snapshot": (
                rng.randint(18, 20) if entity_id in deletion_ids else None
            ),
        }
    return result


def choose_pairs(
    entities: list[dict[str, str]], rng: random.Random
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    by_industry: dict[str, list[str]] = {}
    for entity in entities:
        by_industry.setdefault(entity["industry"], []).append(entity["entity_id"])
    candidates = [
        pair for group in by_industry.values() for pair in combinations(group, 2)
    ]
    rng.shuffle(candidates)
    hard_negatives = candidates[:30]
    if len(hard_negatives) < 20:
        raise ValueError("Need at least 20 same-industry entity pairs.")
    rng.shuffle(entities)
    return hard_negatives, [(row["entity_id"], row["entity_id"]) for row in entities[:24]]


def generate_temporal_conflict_cases(
    events: list[dict[str, str]], entity_ids: list[str], seed: int
) -> tuple[
    list[dict[str, str]],
    list[dict[str, str]],
    list[dict[str, str]],
    dict[str, Any],
]:
    event_counts: dict[str, int] = {}
    for event in events:
        event_counts[event["entity_id"]] = event_counts.get(event["entity_id"], 0) + 1
    event_entities = sorted(event_counts)
    split_rng = random.Random(seed ^ 0x54434F4E)
    split_rng.shuffle(event_entities)
    development_event_target = 15 if len(events) == 28 else (len(events) + 1) // 2
    development_entity_target = (len(event_entities) + 1) // 2
    subsets: dict[tuple[int, int], tuple[str, ...]] = {(0, 0): ()}
    for entity_id in event_entities:
        event_count = event_counts[entity_id]
        for (total_events, total_entities), chosen in list(subsets.items()):
            key = (total_events + event_count, total_entities + 1)
            if (key[0] <= development_event_target
                    and key[1] <= development_entity_target):
                subsets.setdefault(key, chosen + (entity_id,))
    development_event_entities = set(subsets.get(
        (development_event_target, development_entity_target), ()
    ))
    if not development_event_entities:
        raise ValueError("Could not create the fixed 15/13 event split by entity.")

    non_event_entities = sorted(set(entity_ids) - set(event_entities))
    split_rng.shuffle(non_event_entities)
    development_non_event_count = len(entity_ids) // 2 - len(development_event_entities)
    development_entities = development_event_entities | set(
        non_event_entities[:development_non_event_count]
    )
    split_by_entity = {
        entity_id: "dev" if entity_id in development_entities else "test"
        for entity_id in entity_ids
    }

    if sum(count for entity_id, count in event_counts.items()
           if split_by_entity[entity_id] == "dev") != development_event_target:
        raise ValueError("Temporal development split does not contain 15 events.")

    entity_split_rows = [
        {"entity_id": entity_id, "split": split_by_entity[entity_id]}
        for entity_id in sorted(split_by_entity)
    ]

    assertions: list[dict[str, str]] = []
    labels: list[dict[str, str]] = []

    for event in sorted(events, key=lambda row: row["event_id"]):
        reference = datetime.strptime(event["event_date"], "%Y-%m-%dT%H:%M:%SZ")
        reference_start = datetime.strptime(
            event["reference_start"], "%Y-%m-%dT%H:%M:%SZ"
        )
        reference_end = datetime.strptime(
            event["reference_end"], "%Y-%m-%dT%H:%M:%SZ"
        )
        interior_wrong = reference_start + (reference_end - reference_start) / 2
        if interior_wrong == reference:
            interior_wrong += timedelta(seconds=1)
        outside = reference + timedelta(days=180)
        interval_midpoint = reference_start + (reference_end - reference_start) / 2
        nearby_earlier = interval_midpoint - timedelta(days=2)
        nearby_later = interval_midpoint + timedelta(days=2)
        scenario_specs = [
            (
                "two_source_disagreement",
                "conflict",
                "source_disagreement",
                ("archive_bulletin", format_date(nearby_earlier), "second"),
                ("partner_timeline", format_date(nearby_later), "second"),
                "Two independent sources report different event times.",
            ),
            (
                "metadata_reference_mismatch",
                "conflict",
                "metadata_vs_reference",
                ("source_metadata_export", format_date(outside), "second"),
                ("independent_event_notice", event["event_date"], "second"),
                "A synthetic source metadata claim contradicts the reference event time.",
            ),
            (
                "reference_interval_violation",
                "conflict",
                "outside_reference_interval",
                ("archive_bulletin", event["event_date"], "second"),
                ("partner_timeline", format_date(outside), "second"),
                "One source time lies outside the capture-bounded reference interval.",
            ),
            (
                "shared_reference_mismatch",
                "conflict",
                "sources_agree_but_miss_reference",
                ("archive_bulletin", format_date(interior_wrong), "second"),
                ("partner_timeline", format_date(interior_wrong), "second"),
                "Sources agree with each other but contradict the exact reference time.",
            ),
            (
                "precision_compatible",
                "no_conflict",
                "overlapping_time_precision",
                ("daily_digest", reference.strftime("%Y-%m-%d"), "day"),
                ("event_notice", event["event_date"], "second"),
                "Different precision formats overlap and do not establish a conflict.",
            ),
            (
                "consistent_sources",
                "no_conflict",
                "matching_source_times",
                ("archive_bulletin", event["event_date"], "second"),
                ("partner_timeline", event["event_date"], "second"),
                "Both sources support the same reference event time.",
            ),
            (
                "insufficient_source",
                "insufficient_data",
                "missing_independent_source",
                ("archive_bulletin", event["event_date"], "second"),
                None,
                "Only one source is available; conflict status cannot be concluded.",
            ),
        ]

        for scenario, truth_status, conflict_type, source_a, source_b, notes in scenario_specs:
            case_id = f"TC_{event['event_id']}_{scenario}"
            split = split_by_entity[event["entity_id"]]
            assertion_values = [
                (source_a[0], source_a[1], source_a[2]),
            ]
            if source_b is not None:
                assertion_values.append((source_b[0], source_b[1], source_b[2]))
            for source_id, time_value, precision in assertion_values:
                assertions.append({
                    "assertion_id": f"TA_{case_id}_{source_id}",
                    "case_id": case_id,
                    "event_id": event["event_id"],
                    "entity_id": event["entity_id"],
                    "artifact_id": event["after_artifact_id"],
                    "temporal_field": "event_time",
                    "source_id": source_id,
                    "time_value": time_value,
                    "precision": precision,
                    "reference_start": event["reference_start"],
                    "reference_end": event["reference_end"],
                })
            labels.append({
                "case_id": case_id,
                "split": split,
                "entity_id": event["entity_id"],
                "event_id": event["event_id"],
                "artifact_id": event["after_artifact_id"],
                "temporal_field": "event_time",
                "scenario": scenario,
                "ground_truth_status": truth_status,
                "conflict_type": conflict_type,
                "source_a": source_a[0],
                "source_a_value": source_a[1],
                "source_a_precision": source_a[2],
                "source_b": source_b[0] if source_b else "",
                "source_b_value": source_b[1] if source_b else "",
                "source_b_precision": source_b[2] if source_b else "",
                "reference_value": event["event_date"],
                "reference_source": "controlled_ground_truth_event",
                "reference_start": event["reference_start"],
                "reference_end": event["reference_end"],
                "notes": notes,
            })

    split_metadata = {
        "split_unit": "entity_id",
        "development_entities": sorted(
            entity_id for entity_id, split in split_by_entity.items() if split == "dev"
        ),
        "test_entities": sorted(
            entity_id for entity_id, split in split_by_entity.items() if split == "test"
        ),
        "development_event_entities": sorted(development_event_entities),
        "test_event_entities": sorted(set(event_entities) - development_event_entities),
        "development_event_count": development_event_target,
        "test_event_count": len(events) - development_event_target,
        "parameter_selection": "development_only",
        "test_set_used_for_parameter_selection": False,
    }
    return assertions, labels, entity_split_rows, split_metadata


def generate_dataset(dataset_dir: Path, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    entities_file = dataset_dir / "ground_truth" / "entities.csv"
    entities = read_csv(entities_file)
    if len(entities) != 30:
        raise ValueError(f"Dataset A requires exactly 30 entities, found {len(entities)}.")

    raw_dir = dataset_dir / "raw"
    metadata_dir = dataset_dir / "metadata"
    ground_truth_dir = dataset_dir / "ground_truth"
    for directory in (raw_dir, metadata_dir, ground_truth_dir):
        directory.mkdir(parents=True, exist_ok=True)

    scenarios = assign_scenarios(entities, rng)
    hard_negative_entity_pairs, duplicate_entity_pairs = choose_pairs(entities, rng)
    exact_entities = {pair[0] for pair in duplicate_entity_pairs[:12]}
    near_entities = {pair[0] for pair in duplicate_entity_pairs[12:]}
    evidence_ids = [f'{entity["entity_id"]}_S{number:02d}'
                    for entity in entities for number in range(1, 21)]
    rng.shuffle(evidence_ids)
    incomplete_ids = set(evidence_ids[:10])
    contradictory_ids = set(evidence_ids[10:20])
    entity_by_id = {row["entity_id"]: row for row in entities}

    html_by_id: dict[str, str] = {}
    identity_by_id: dict[str, tuple[str, str]] = {}
    for entity in entities:
        entity_id = entity["entity_id"]
        canonical_name = entity["canonical_name"]
        default_domain = f"{slugify(canonical_name)}.org"
        scenario = scenarios[entity_id]
        for number in range(1, SNAPSHOTS_PER_ENTITY + 1):
            name = canonical_name
            domain = default_domain
            if scenario["rename_snapshot"] and number >= scenario["rename_snapshot"]:
                name = f"{canonical_name} International"
            if scenario["migration_snapshot"] and number >= scenario["migration_snapshot"]:
                domain = f"{slugify(canonical_name)}-global.org"
            artifact_id = f"{entity_id}_S{number:02d}"
            issue = (
                "incomplete_evidence" if artifact_id in incomplete_ids
                else "contradictory_evidence" if artifact_id in contradictory_ids
                else ""
            )
            contradicting_entity = next(
                (other for other in entities
                 if other["entity_id"] != entity_id
                 and other["industry"] == entity["industry"]),
                entities[(int(entity_id[1:]) % len(entities))],
            )
            html_by_id[artifact_id] = create_website_html(
                name=name,
                description=entity["description"],
                domain=domain,
                snapshot_number=number,
                evidence_issue=issue,
                contradictory_name=contradicting_entity["canonical_name"],
                content_deletion=bool(
                    scenario["deletion_snapshot"]
                    and number >= scenario["deletion_snapshot"]
                ),
            )
            identity_by_id[artifact_id] = (name, domain)

    duplicate_rows: list[dict[str, str]] = []
    for entity_id in sorted(exact_entities):
        previous_id, current_id = f"{entity_id}_S21", f"{entity_id}_S22"
        html_by_id[current_id] = html_by_id[previous_id]
        duplicate_rows.append({
            "duplicate_id": f"DUP_EXACT_{entity_id}",
            "artifact_id_1": previous_id,
            "artifact_id_2": current_id,
            "is_duplicate": "TRUE",
            "duplicate_type": "exact",
            "notes": "Same-entity snapshots with byte-identical HTML.",
        })
    for entity_id in sorted(near_entities):
        previous_id, current_id = f"{entity_id}_S22", f"{entity_id}_S23"
        html_by_id[current_id] = html_by_id[previous_id].replace(
            "<main>", '<main data-capture="secondary">'
        )
        duplicate_rows.append({
            "duplicate_id": f"DUP_NEAR_{entity_id}",
            "artifact_id_1": previous_id,
            "artifact_id_2": current_id,
            "is_duplicate": "TRUE",
            "duplicate_type": "near_duplicate",
            "notes": "Same content with a minor capture-wrapper difference.",
        })

    metadata_rows: list[dict[str, str]] = []
    entity_label_rows: list[dict[str, str]] = []
    change_rows: list[dict[str, str]] = []
    event_rows: list[dict[str, str]] = []
    evidence_rows: list[dict[str, str]] = []
    quality_rows: list[dict[str, str]] = []
    event_boundary_artifacts: set[str] = set()
    artifacts = [f'{entity["entity_id"]}_S{n:02d}'
                 for entity in entities for n in range(1, SNAPSHOTS_PER_ENTITY + 1)]

    for entity in entities:
        entity_id = entity["entity_id"]
        scenario = scenarios[entity_id]
        for number in range(1, SNAPSHOTS_PER_ENTITY + 1):
            artifact_id = f"{entity_id}_S{number:02d}"
            name, domain = identity_by_id[artifact_id]
            capture_date = START_DATE + timedelta(days=(number - 1) * 90)
            publication_date = capture_date - timedelta(days=7)
            capture_time = format_date(capture_date)
            publication_time = format_date(publication_date)
            source_uri = f"https://{domain}/"
            event_time = ""
            event_type = ""
            previous_value = ""
            new_value = ""
            if number == scenario["rename_snapshot"]:
                event_type = "rename"
                previous_value = entity["canonical_name"]
                new_value = f'{entity["canonical_name"]} International'
            elif number == scenario["migration_snapshot"]:
                event_type = "domain_migration"
                previous_value = f'{slugify(entity["canonical_name"])}.org'
                new_value = f'{slugify(entity["canonical_name"])}-global.org'
            if event_type:
                reference_start = capture_date - timedelta(days=90)
                event_time = format_date(
                    sample_event_time(reference_start, capture_date, rng)
                )
                previous_artifact_id = f"{entity_id}_S{number - 1:02d}"
                event_boundary_artifacts.update((previous_artifact_id, artifact_id))
                event_rows.append({
                    "event_id": f"EV_{entity_id}_{event_type.upper()}",
                    "entity_id": entity_id,
                    "event_type": event_type,
                    "event_date": event_time,
                    "before_artifact_id": previous_artifact_id,
                    "after_artifact_id": artifact_id,
                    "reference_start": format_date(reference_start),
                    "reference_end": format_date(capture_date),
                    "previous_value": previous_value,
                    "new_value": new_value,
                    "description": (
                        "Organization name changed" if event_type == "rename"
                        else "Website domain migrated"
                    ),
                    "evidence_status": "controlled",
                })

            if artifact_id in incomplete_ids:
                evidence_rows.append({
                    "evidence_label_id": f"EQ_{artifact_id}",
                    "artifact_id": artifact_id,
                    "evidence_issue": "incomplete_evidence",
                    "evidence_fields": "organization_name",
                    "ground_truth": "TRUE",
                    "notes": "The page intentionally omits its organization heading.",
                })
            elif artifact_id in contradictory_ids:
                evidence_rows.append({
                    "evidence_label_id": f"EQ_{artifact_id}",
                    "artifact_id": artifact_id,
                    "evidence_issue": "contradictory_evidence",
                    "evidence_fields": "organization_name",
                    "ground_truth": "TRUE",
                    "notes": "An ownership claim names a different same-industry entity.",
                })

            metadata_rows.append({
                "artifact_id": artifact_id,
                "source_uri": source_uri,
                "archive_uri": f"https://synthetic-archive.example/{artifact_id}",
                "source_name": "Synthetic Controlled Benchmark",
                "capture_time": capture_time,
                "publication_time": publication_time,
                "event_time": event_time,
                "html_path": f"raw/{entity_id}/{artifact_id}.html",
                "content_hash": "",
            })
            entity_label_rows.append({
                "artifact_id": artifact_id,
                "true_entity_id": entity_id,
                "annotation_status": "verified",
                "notes": "Synthetic ground-truth assignment.",
            })
            if number > 1:
                previous_id = f"{entity_id}_S{number - 1:02d}"
                if number == 22 and entity_id in exact_entities:
                    change_type, element = "exact_duplicate", "entire_snapshot"
                elif number == 23 and entity_id in near_entities:
                    change_type, element = "near_duplicate", "entire_snapshot"
                elif number == scenario["rename_snapshot"]:
                    change_type, element = "organization_rename", "organization_name"
                elif number == scenario["migration_snapshot"]:
                    change_type, element = "domain_migration", "website_domain"
                elif number == scenario["deletion_snapshot"]:
                    change_type, element = "content_deletion", "website_content"
                elif number % 6 == 0:
                    change_type, element = "formatting_only", "HTML_structure_or_style"
                elif number in (5, 9, 13, 17, 21):
                    change_type, element = "content_addition", "website_content"
                else:
                    change_type, element = "", ""
                if change_type:
                    change_rows.append({
                        "change_id": f"CH_{artifact_id}",
                        "previous_artifact_id": previous_id,
                        "current_artifact_id": artifact_id,
                        "change_type": change_type,
                        "changed_element": element,
                        "ground_truth": "TRUE",
                        "description": f"Controlled {change_type} scenario.",
                    })

    # Missing and inconsistent metadata are sampled from disjoint groups.
    remaining = [
        artifact_id for artifact_id in artifacts
        if artifact_id not in event_boundary_artifacts
    ]
    missing_capture = set(rng.sample(remaining, 24))
    remaining = [item for item in remaining if item not in missing_capture]
    missing_publication = set(rng.sample(remaining, 12))
    remaining = [item for item in remaining if item not in missing_publication]
    missing_source = set(rng.sample(remaining, 8))
    remaining = [item for item in remaining if item not in missing_source]
    event_artifacts = [
        row["artifact_id"] for row in metadata_rows if row["event_time"]
    ]
    event_conflicts = set(rng.sample(event_artifacts, min(8, len(event_artifacts))))
    remaining = [item for item in remaining if item not in event_conflicts]
    capture_conflicts = set(rng.sample(remaining, 12))
    rows_by_id = {row["artifact_id"]: row for row in metadata_rows}

    def add_quality(artifact_id: str, field: str, issue: str, note: str) -> None:
        quality_rows.append({
            "quality_label_id": f"MQ_{artifact_id}_{issue}_{field}",
            "artifact_id": artifact_id,
            "metadata_field": field,
            "quality_issue": issue,
            "ground_truth": "TRUE",
            "notes": note,
        })

    for artifact_id in sorted(missing_capture):
        rows_by_id[artifact_id]["capture_time"] = ""
        add_quality(artifact_id, "capture_time", "missing_timestamp",
                    "Capture timestamp intentionally omitted.")
    for artifact_id in sorted(missing_publication):
        rows_by_id[artifact_id]["publication_time"] = ""
        add_quality(artifact_id, "publication_time", "missing_metadata",
                    "Publication timestamp intentionally omitted.")
    for artifact_id in sorted(missing_source):
        rows_by_id[artifact_id]["source_uri"] = ""
        add_quality(artifact_id, "source_uri", "missing_metadata",
                    "Source URI intentionally omitted.")
    for artifact_id in sorted(capture_conflicts):
        row = rows_by_id[artifact_id]
        actual = datetime.strptime(row["capture_time"], "%Y-%m-%dT%H:%M:%SZ")
        row["capture_time"] = format_date(actual - timedelta(days=365))
        add_quality(artifact_id, "capture_time", "timestamp_conflict",
                    "Capture timestamp predates publication_time; intentionally inconsistent.")
    for artifact_id in sorted(event_conflicts):
        row = rows_by_id[artifact_id]
        actual = datetime.strptime(row["event_time"], "%Y-%m-%dT%H:%M:%SZ")
        row["event_time"] = format_date(actual + timedelta(days=90))
        add_quality(artifact_id, "event_time", "timestamp_conflict",
                    "Snapshot event_time is shifted 90 days from the event record.")

    for row in metadata_rows:
        entity_id = row["artifact_id"].split("_", 1)[0]
        output = dataset_dir / row["html_path"]
        output.parent.mkdir(parents=True, exist_ok=True)
        content = html_by_id[row["artifact_id"]].encode("utf-8")
        output.write_bytes(content)
        row["content_hash"] = sha256(content)

    duplicate_pairs = {(row["artifact_id_1"], row["artifact_id_2"])
                       for row in duplicate_rows}
    for index, (entity_a, entity_b) in enumerate(hard_negative_entity_pairs, start=1):
        pair = (f"{entity_a}_S21", f"{entity_b}_S21")
        if pair in duplicate_pairs:
            continue
        duplicate_rows.append({
            "duplicate_id": f"DUP_HARDNEG_{index:03d}",
            "artifact_id_1": pair[0],
            "artifact_id_2": pair[1],
            "is_duplicate": "FALSE",
            "duplicate_type": "hard_negative",
            "notes": "Different same-industry entities with similar page structure.",
        })

    entity_match_rows: list[dict[str, str]] = []

    def add_match(first: str, second: str, match_type: str, same: bool, note: str) -> None:
        entity_match_rows.append({
            "match_id": f"MATCH_{len(entity_match_rows) + 1:04d}",
            "artifact_id_1": first,
            "artifact_id_2": second,
            "same_entity": "TRUE" if same else "FALSE",
            "match_type": match_type,
            "notes": note,
        })

    for entity in entities[:24]:
        entity_id = entity["entity_id"]
        add_match(f"{entity_id}_S02", f"{entity_id}_S22", "positive", True,
                  "Same entity across historical snapshots, including possible identity changes.")
    for entity_a, entity_b in hard_negative_entity_pairs:
        add_match(f"{entity_a}_S21", f"{entity_b}_S21", "hard_negative", False,
                  "Different entities sharing an industry and similar contextual vocabulary.")
    for artifact_id in sorted(incomplete_ids):
        entity_id = artifact_id.split("_", 1)[0]
        number = int(artifact_id.rsplit("S", 1)[1])
        other = next(
            row["entity_id"] for row in entities
            if row["industry"] == entity_by_id[entity_id]["industry"]
            and row["entity_id"] != entity_id
        )
        add_match(artifact_id, f"{other}_S{number:02d}", "ambiguous", False,
                  "Incomplete page evidence; known different entities.")
    for artifact_id in sorted(contradictory_ids):
        entity_id = artifact_id.split("_", 1)[0]
        number = int(artifact_id.rsplit("S", 1)[1])
        add_match(artifact_id, f"{entity_id}_S{min(number + 1, 24):02d}",
                  "ambiguous", True, "Conflicting ownership claim; same known entity.")

    temporal_assertions, temporal_conflict_labels, entity_split_rows, temporal_split = (
        generate_temporal_conflict_cases(
            event_rows, [row["entity_id"] for row in entities], seed
        )
    )
    split_by_entity = {
        row["entity_id"]: row["split"] for row in entity_split_rows
    }
    for event in event_rows:
        event["split"] = split_by_entity[event["entity_id"]]

    write_csv(dataset_dir / "metadata" / "snapshots.csv", [
        "artifact_id", "source_uri", "archive_uri", "source_name", "capture_time",
        "publication_time", "event_time", "html_path", "content_hash",
    ], metadata_rows)
    write_csv(ground_truth_dir / "entity_labels.csv", [
        "artifact_id", "true_entity_id", "annotation_status", "notes",
    ], entity_label_rows)
    write_csv(ground_truth_dir / "change_labels.csv", [
        "change_id", "previous_artifact_id", "current_artifact_id", "change_type",
        "changed_element", "ground_truth", "description",
    ], change_rows)
    write_csv(ground_truth_dir / "events.csv", [
        "event_id", "entity_id", "event_type", "event_date", "before_artifact_id",
        "after_artifact_id", "reference_start", "reference_end", "previous_value",
        "new_value", "description", "evidence_status", "split",
    ], event_rows)
    write_csv(ground_truth_dir / "duplicate_labels.csv", [
        "duplicate_id", "artifact_id_1", "artifact_id_2", "is_duplicate",
        "duplicate_type", "notes",
    ], duplicate_rows)
    write_csv(ground_truth_dir / "entity_match_labels.csv", [
        "match_id", "artifact_id_1", "artifact_id_2", "same_entity",
        "match_type", "notes",
    ], entity_match_rows)
    write_csv(ground_truth_dir / "metadata_quality_labels.csv", [
        "quality_label_id", "artifact_id", "metadata_field", "quality_issue",
        "ground_truth", "notes",
    ], quality_rows)
    write_csv(ground_truth_dir / "evidence_quality_labels.csv", [
        "evidence_label_id", "artifact_id", "evidence_issue", "evidence_fields",
        "ground_truth", "notes",
    ], evidence_rows)
    write_csv(ground_truth_dir / "exp04_entity_splits.csv", [
        "entity_id", "split",
    ], entity_split_rows)
    write_csv(dataset_dir / "temporal_assertions.csv", [
        "assertion_id", "case_id", "event_id", "entity_id", "artifact_id",
        "temporal_field", "source_id", "time_value", "precision",
        "reference_start", "reference_end",
    ], temporal_assertions)
    write_csv(ground_truth_dir / "temporal_conflict_labels.csv", [
        "case_id", "split", "entity_id", "event_id", "artifact_id",
        "temporal_field", "scenario", "ground_truth_status", "conflict_type",
        "source_a", "source_a_value", "source_a_precision", "source_b",
        "source_b_value", "source_b_precision", "reference_value",
        "reference_source", "reference_start", "reference_end", "notes",
    ], temporal_conflict_labels)

    manifest = {
        "dataset": "Dataset A - Controlled Historical Benchmark",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "entity_count": len(entities),
        "snapshots_per_entity": SNAPSHOTS_PER_ENTITY,
        "snapshot_count": len(metadata_rows),
        "counts": {
            "metadata": len(metadata_rows),
            "entities": len(entities),
            "entity_labels": len(entity_label_rows),
            "change_labels": len(change_rows),
            "events": len(event_rows),
            "duplicate_labels": len(duplicate_rows),
            "entity_match_labels": len(entity_match_rows),
            "metadata_quality_labels": len(quality_rows),
            "evidence_quality_labels": len(evidence_rows),
            "exp04_entity_splits": len(entity_split_rows),
            "temporal_assertions": len(temporal_assertions),
            "temporal_conflict_labels": len(temporal_conflict_labels),
        },
        "label_distributions": {
            "event_types": _counts(event_rows, "event_type"),
            "duplicate_types": _counts(duplicate_rows, "duplicate_type"),
            "match_types": _counts(entity_match_rows, "match_type"),
            "metadata_issues": _counts(quality_rows, "quality_issue"),
            "evidence_issues": _counts(evidence_rows, "evidence_issue"),
            "change_types": _counts(change_rows, "change_type"),
            "temporal_conflict_splits": _counts(temporal_conflict_labels, "split"),
            "temporal_conflict_statuses": _counts(
                temporal_conflict_labels, "ground_truth_status"
            ),
            "temporal_conflict_scenarios": _counts(
                temporal_conflict_labels, "scenario"
            ),
            "event_splits": _counts(event_rows, "split"),
            "exp04_entity_splits": _counts(entity_split_rows, "split"),
        },
        "temporal_conflict_protocol": temporal_split,
        "generation_policy": (
            "Seeded, balanced scenario assignment independent of any evaluated method; "
            "all labels are synthetic controlled ground truth."
        ),
    }
    (dataset_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def _counts(rows: list[dict[str, Any]], field: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row[field]] = counts.get(row[field], 0) + 1
    return dict(sorted(counts.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42).")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Dataset directory (default: data/dataset_a).",
    )
    args = parser.parse_args()
    manifest = generate_dataset(args.dataset_dir.resolve(), args.seed)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
