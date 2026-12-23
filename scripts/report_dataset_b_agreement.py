"""Report independent Dataset B duplicate and event annotation agreement."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"
PENDING = {"", "pending", "not_started", "unreviewed"}
METRIC_FIELDS = ["task", "metric", "value", "note"]
CONFUSION_FIELDS = ["task", "reviewer_a_label", "reviewer_b_label", "count"]


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def cohens_kappa(pairs: list[tuple[str, str]]) -> tuple[float | None, str]:
    """Return nominal Cohen's kappa; undefined cases remain explicitly undefined."""
    if not pairs:
        return None, "no complete independent reviewer pairs"
    labels = sorted({value for pair in pairs for value in pair})
    count = len(pairs)
    observed = sum(first == second for first, second in pairs) / count
    first_counts = Counter(first for first, _ in pairs)
    second_counts = Counter(second for _, second in pairs)
    expected = sum(
        first_counts[label] * second_counts[label] for label in labels
    ) / (count * count)
    if expected == 1:
        return None, "kappa undefined because expected agreement is 1.0"
    return (observed - expected) / (1 - expected), ""


def raw_agreement(pairs: list[tuple[str, str]]) -> float | None:
    if not pairs:
        return None
    return sum(first == second for first, second in pairs) / len(pairs)


def _paired_rows(
    rows: list[dict[str, str]],
    candidate_field: str,
    candidate_ids: set[str] | None = None,
    expected_reviewers: dict[str, tuple[str, str]] | None = None,
) -> tuple[list[tuple[dict[str, str], dict[str, str]]], int]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        candidate_id = row.get(candidate_field, "").strip()
        reviewer_id = row.get("reviewer_id", "").strip()
        if not candidate_id or not reviewer_id:
            continue
        if row.get("decision_status", "").strip().casefold() in PENDING:
            continue
        grouped.setdefault(candidate_id, []).append(row)
    pairs = []
    incomplete = 0
    for candidate_id in (set(grouped) if candidate_ids is None else candidate_ids):
        decisions = grouped.get(candidate_id, [])
        by_reviewer: dict[str, dict[str, str]] = {}
        for decision in decisions:
            reviewer_id = decision["reviewer_id"].strip()
            if reviewer_id in by_reviewer:
                raise ValueError(
                    f"{candidate_id} has multiple submissions from reviewer {reviewer_id}"
                )
            by_reviewer[reviewer_id] = decision
        if len(by_reviewer) != 2:
            incomplete += 1
            continue
        expected = (
            expected_reviewers.get(candidate_id)
            if expected_reviewers is not None
            else None
        )
        if expected is not None:
            if not all(expected) or set(by_reviewer) != set(expected):
                incomplete += 1
                continue
            first, second = by_reviewer[expected[0]], by_reviewer[expected[1]]
        else:
            first, second = by_reviewer.values()
        pairs.append((first, second))
    return pairs, incomplete


def _review_coverage(
    rows: list[dict[str, str]],
    candidate_ids: set[str],
    candidate_field: str,
    expected_reviewers: dict[str, tuple[str, str]] | None = None,
) -> dict[str, int]:
    reviewers_by_candidate: dict[str, set[str]] = {}
    for row in rows:
        candidate_id = row.get(candidate_field, "").strip()
        reviewer_id = row.get("reviewer_id", "").strip()
        if candidate_id in candidate_ids and reviewer_id:
            expected = (
                expected_reviewers.get(candidate_id)
                if expected_reviewers is not None
                else None
            )
            if expected is not None and reviewer_id not in expected:
                continue
            reviewers_by_candidate.setdefault(candidate_id, set()).add(reviewer_id)
    coverage = Counter(
        min(len(reviewers_by_candidate.get(candidate_id, set())), 3)
        for candidate_id in candidate_ids
    )
    return {
        "unreviewed": coverage[0],
        "one_review": coverage[1],
        "complete_pair": coverage[2],
        "more_than_two_reviewers": coverage[3],
    }


def _normalized_decision(value: str) -> str:
    return value.strip().casefold()


def _temporal_interval(value: str, precision: str) -> tuple[datetime, datetime] | None:
    value = value.strip()
    precision = precision.strip().casefold()
    try:
        if precision == "year" and len(value) == 4:
            year = int(value)
            return datetime(year, 1, 1), datetime(year, 12, 31, 23, 59, 59)
        if precision == "month" and len(value) == 7:
            year, month = map(int, value.split("-"))
            first = datetime(year, month, 1)
            if month == 12:
                following = datetime(year + 1, 1, 1)
            else:
                following = datetime(year, month + 1, 1)
            return first, following - timedelta(seconds=1)
        if precision == "day" and len(value) == 10:
            parsed_date = date.fromisoformat(value)
            start = datetime.combine(parsed_date, datetime.min.time())
            return start, start + timedelta(days=1) - timedelta(seconds=1)
        if precision == "datetime":
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo:
                parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
            return parsed, parsed
    except (ValueError, OverflowError):
        return None
    return None


def _interval_distance_days(
    first: tuple[datetime, datetime],
    second: tuple[datetime, datetime],
) -> float:
    first_midpoint = first[0] + (first[1] - first[0]) / 2
    second_midpoint = second[0] + (second[1] - second[0]) / 2
    return abs((first_midpoint - second_midpoint).total_seconds()) / 86400


def build_report(dataset_dir: Path) -> dict[str, Any]:
    ground_truth = dataset_dir / "ground_truth"
    candidate_rows = read_csv(ground_truth / "event_candidates.csv")
    candidate_ids = {
        row.get("candidate_id", "").strip()
        for row in candidate_rows
        if row.get("candidate_id", "").strip()
    }
    duplicate_rows = read_csv(ground_truth / "duplicate_review_decisions.csv")
    event_rows = read_csv(ground_truth / "event_review_decisions.csv")
    duplicate_candidates = read_csv(ground_truth / "duplicate_labels.csv")
    assignments = read_csv(ground_truth / "event_review_assignments.csv")
    assignment_by_entity = {
        row.get("entity_id", "").strip(): row for row in assignments
    }
    duplicate_ids = {
        row.get("duplicate_id", "").strip()
        for row in duplicate_candidates
        if row.get("duplicate_id", "").strip()
    }
    event_reviewer_roles = {
        row.get("candidate_id", "").strip(): (
            assignment_by_entity.get(row.get("entity_id", "").strip(), {}).get(
                "reviewer_a_id", ""
            ).strip(),
            assignment_by_entity.get(row.get("entity_id", "").strip(), {}).get(
                "reviewer_b_id", ""
            ).strip(),
        )
        for row in candidate_rows
        if row.get("candidate_id", "").strip()
    }
    duplicate_reviewer_roles = {}
    for candidate in duplicate_candidates:
        duplicate_id = candidate.get("duplicate_id", "").strip()
        entity_id = candidate.get("artifact_id_1", "").strip().split("_", 1)[0]
        if duplicate_id:
            assignment = assignment_by_entity.get(entity_id, {})
            duplicate_reviewer_roles[duplicate_id] = (
                assignment.get("reviewer_a_id", "").strip(),
                assignment.get("reviewer_b_id", "").strip(),
            )
    duplicate_pairs, duplicate_incomplete = _paired_rows(
        [
            {
                **row,
                "decision_status": row.get("duplicate_decision", ""),
            }
            for row in duplicate_rows
        ],
        "duplicate_id",
        duplicate_ids,
        duplicate_reviewer_roles if assignments else None,
    )
    event_pairs, event_incomplete = _paired_rows(
        event_rows,
        "candidate_id",
        candidate_ids,
        event_reviewer_roles if assignments else None,
    )

    duplicate_binary = [
        (
            _normalized_decision(first.get("duplicate_decision", "")),
            _normalized_decision(second.get("duplicate_decision", "")),
        )
        for first, second in duplicate_pairs
        if first.get("duplicate_decision", "").casefold()
        in {"duplicate", "not_duplicate"}
        and second.get("duplicate_decision", "").casefold()
        in {"duplicate", "not_duplicate"}
    ]
    event_existence = [
        (
            "exists" if first["decision_status"] == "verified" else "does_not_exist",
            "exists" if second["decision_status"] == "verified" else "does_not_exist",
        )
        for first, second in event_pairs
        if first["decision_status"] in {"verified", "not_event"}
        and second["decision_status"] in {"verified", "not_event"}
    ]
    event_status_pairs = [
        (
            _normalized_decision(first["decision_status"]),
            _normalized_decision(second["decision_status"]),
        )
        for first, second in event_pairs
    ]
    event_type_pairs = [
        (
            _normalized_decision(first["event_type"]),
            _normalized_decision(second["event_type"]),
        )
        for first, second in event_pairs
        if first.get("decision_status", "").casefold() == "verified"
        and second.get("decision_status", "").casefold() == "verified"
        and first.get("event_type", "").strip()
        and second.get("event_type", "").strip()
    ]

    date_pairs = [
        (first, second)
        for first, second in event_pairs
        if first.get("decision_status", "").casefold() == "verified"
        and second.get("decision_status", "").casefold() == "verified"
        and first.get("event_time", "").strip()
        and second.get("event_time", "").strip()
    ]
    temporal_distances = []
    exact_dates = 0
    invalid_date_pairs = 0
    for first, second in date_pairs:
        first_value = first["event_time"].strip()
        second_value = second["event_time"].strip()
        first_interval = _temporal_interval(
            first_value, first.get("temporal_precision", "")
        )
        second_interval = _temporal_interval(
            second_value, second.get("temporal_precision", "")
        )
        if first_interval is None or second_interval is None:
            invalid_date_pairs += 1
            continue
        if first_interval == second_interval:
            exact_dates += 1
        temporal_distances.append(
            _interval_distance_days(first_interval, second_interval)
        )

    event_existence_excluded = sum(
        not (
            first.get("decision_status", "").casefold() in {"verified", "not_event"}
            and second.get("decision_status", "").casefold() in {"verified", "not_event"}
        )
        for first, second in event_pairs
    )
    event_review_coverage = _review_coverage(
        event_rows,
        candidate_ids,
        "candidate_id",
        event_reviewer_roles if assignments else None,
    )
    duplicate_review_coverage = _review_coverage(
        duplicate_rows,
        duplicate_ids,
        "duplicate_id",
        duplicate_reviewer_roles if assignments else None,
    )
    tasks = {
        "duplicate": duplicate_binary,
        "event_existence": event_existence,
        "event_decision_status": event_status_pairs,
        "event_type": event_type_pairs,
    }
    metrics: dict[str, dict[str, Any]] = {}
    confusion_rows: list[dict[str, Any]] = []
    incomplete = {
        "duplicate": duplicate_incomplete,
        "event": event_incomplete,
    }
    for task, pairs in tasks.items():
        kappa, note = cohens_kappa(pairs)
        agreement = raw_agreement(pairs)
        matrix = Counter(pairs)
        for (reviewer_a_label, reviewer_b_label), count in sorted(matrix.items()):
            confusion_rows.append({
                "task": task,
                "reviewer_a_label": reviewer_a_label,
                "reviewer_b_label": reviewer_b_label,
                "count": count,
            })
        metrics[task] = {
            "paired_count": len(pairs),
            "raw_agreement": agreement,
            "cohens_kappa": kappa,
            "kappa_note": note,
        }

    valid_date_pair_count = len(temporal_distances)
    exact_rate = exact_dates / valid_date_pair_count if valid_date_pair_count else None
    mean_deviation = (
        sum(temporal_distances) / len(temporal_distances)
        if temporal_distances else None
    )
    date_metrics = {
        "verified_date_pair_count": len(date_pairs),
        "valid_precision_aware_date_pair_count": valid_date_pair_count,
        "exact_date_agreement_count": exact_dates,
        "exact_date_agreement": exact_rate,
        "precision_aware_temporal_deviation_days": temporal_distances,
        "mean_precision_aware_deviation_days": mean_deviation,
        "invalid_date_pair_count": invalid_date_pairs,
        "note": (
            "Date agreement uses interval distance derived from the supplied precision; "
            "no kappa is applied to continuous dates."
        ),
    }
    metrics["event_dates"] = date_metrics
    return {
        "event_candidate_count": len(candidate_ids),
        "event_candidate_status_counts": dict(sorted(Counter(
            row.get("candidate_status", "").strip() or "missing"
            for row in candidate_rows
        ).items())),
        "duplicate_candidate_count": len(duplicate_ids),
        "event_decision_rows": len(event_rows),
        "duplicate_decision_rows": len(duplicate_rows),
        "incomplete_pairs": incomplete,
        "event_review_coverage": event_review_coverage,
        "duplicate_review_coverage": duplicate_review_coverage,
        "event_existence_pairs_excluded_as_indeterminate": event_existence_excluded,
        "metrics": metrics,
        "confusion_matrix": confusion_rows,
    }


def write_report(dataset_dir: Path, report: dict[str, Any]) -> dict[str, Path]:
    metadata = dataset_dir / "metadata"
    metadata.mkdir(parents=True, exist_ok=True)
    json_path = metadata / "annotation_agreement.json"
    csv_path = metadata / "annotation_agreement_report.csv"
    confusion_path = metadata / "confusion_matrix.csv"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    metric_rows = [
        {
            "task": "event_candidates",
            "metric": "total_candidates",
            "value": report["event_candidate_count"],
            "note": "",
        },
        {
            "task": "event_candidates",
            "metric": "incomplete_review_pairs",
            "value": report["incomplete_pairs"]["event"],
            "note": "Includes candidates with zero or one assigned reviewer submission.",
        },
        {
            "task": "event_existence",
            "metric": "excluded_indeterminate_pairs",
            "value": report["event_existence_pairs_excluded_as_indeterminate"],
            "note": "Only verified/not_event pairs enter existence agreement.",
        },
        {
            "task": "duplicate_candidates",
            "metric": "total_candidates",
            "value": report["duplicate_candidate_count"],
            "note": "",
        },
        {
            "task": "duplicate_candidates",
            "metric": "incomplete_review_pairs",
            "value": report["incomplete_pairs"]["duplicate"],
            "note": "Includes candidates with zero or one assigned reviewer submission.",
        },
    ]
    for task, coverage in (
        ("event_candidate_reviews", report["event_review_coverage"]),
        ("duplicate_candidate_reviews", report["duplicate_review_coverage"]),
    ):
        metric_rows.extend(
            {
                "task": task,
                "metric": status,
                "value": count,
                "note": "",
            }
            for status, count in coverage.items()
        )
    for task, values in report["metrics"].items():
        if task == "event_dates":
            metric_rows.extend([
                {"task": task, "metric": "verified_date_pair_count", "value": values["verified_date_pair_count"], "note": ""},
                {"task": task, "metric": "valid_precision_aware_date_pair_count", "value": values["valid_precision_aware_date_pair_count"], "note": ""},
                {"task": task, "metric": "exact_date_agreement_count", "value": values["exact_date_agreement_count"], "note": ""},
                {"task": task, "metric": "exact_date_agreement", "value": values["exact_date_agreement"] if values["exact_date_agreement"] is not None else "", "note": "not computable" if values["exact_date_agreement"] is None else ""},
                {"task": task, "metric": "mean_precision_aware_deviation_days", "value": values["mean_precision_aware_deviation_days"] if values["mean_precision_aware_deviation_days"] is not None else "", "note": "not computable" if values["mean_precision_aware_deviation_days"] is None else ""},
                {"task": task, "metric": "invalid_date_pair_count", "value": values["invalid_date_pair_count"], "note": ""},
            ])
            continue
        metric_rows.extend([
            {"task": task, "metric": "paired_count", "value": values["paired_count"], "note": ""},
            {
                "task": task,
                "metric": "raw_agreement",
                "value": values["raw_agreement"] if values["raw_agreement"] is not None else "",
                "note": "not computable" if values["raw_agreement"] is None else "",
            },
            {
                "task": task,
                "metric": "cohens_kappa",
                "value": values["cohens_kappa"] if values["cohens_kappa"] is not None else "",
                "note": values["kappa_note"] or ("not computable" if values["cohens_kappa"] is None else ""),
            },
        ])
    write_csv(csv_path, METRIC_FIELDS, metric_rows)
    write_csv(confusion_path, CONFUSION_FIELDS, report["confusion_matrix"])
    return {
        "json": json_path,
        "report_csv": csv_path,
        "confusion_csv": confusion_path,
    }


def report(dataset_dir: Path) -> int:
    result = build_report(dataset_dir)
    paths = write_report(dataset_dir, result)
    print(f"Event decision rows: {result['event_decision_rows']}")
    print(f"Duplicate decision rows: {result['duplicate_decision_rows']}")
    for task, values in result["metrics"].items():
        print(f"{task}: {values}")
    print(f"Agreement JSON: {paths['json']}")
    print(f"Agreement report CSV: {paths['report_csv']}")
    print(f"Confusion matrix CSV: {paths['confusion_csv']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    args = parser.parse_args()
    return report(args.dataset_dir.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
