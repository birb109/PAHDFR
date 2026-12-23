from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse


class PageInfo(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.h1 = ""
        self.in_title = False
        self.in_h1 = False

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").casefold()
        if tag == "title":
            self.in_title = True
        elif tag == "h1" and not self.h1:
            self.in_h1 = True

    def handle_endtag(self, tag):
        tag = (tag or "").casefold()
        if tag == "title":
            self.in_title = False
        elif tag == "h1":
            self.in_h1 = False

    def handle_data(self, data):
        if self.in_title:
            self.title += " " + (data or "")
        if self.in_h1:
            self.h1 += " " + (data or "")


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    if not fields:
        fields = ["status", "reason"]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def parse_date(value):
    if not value:
        return None
    value = str(value).strip()
    try:
        if re.fullmatch(r"\d{8}", value):
            result = datetime.strptime(value, "%Y%m%d")
        elif re.fullmatch(r"\d{14}", value):
            result = datetime.strptime(value, "%Y%m%d%H%M%S")
        else:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.replace(
            tzinfo=result.tzinfo or timezone.utc
        ).astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def day_string(value):
    return value.date().isoformat() if value else ""


def html_metadata(root, row):
    rel = str(row.get("html_path") or "").strip()
    if not rel:
        return "", "", ""

    path = Path(rel)
    candidates = [
        root / "data" / "dataset_a" / path,
        root / path,
    ]

    path = next((p for p in candidates if p.is_file()), None)
    if path is None:
        return "", "", ""

    try:
        parser = PageInfo()
        parser.feed(path.read_text(encoding="utf-8", errors="replace"))
        title = re.sub(r"\s+", " ", parser.title).strip().casefold()
        h1 = re.sub(r"\s+", " ", parser.h1).strip().casefold()
        return title, h1, str(path)
    except (OSError, ValueError):
        return "", "", ""


def host_of(value):
    try:
        return (urlparse(value or "").hostname or "").casefold()
    except ValueError:
        return ""


def entity_of(row):
    aid = str(row.get("artifact_id") or "")
    match = re.match(r"(.+)_S\d+$", aid)
    return match.group(1) if match else ""


def event_type(previous, current):
    old_host = host_of(previous.get("source_uri"))
    new_host = host_of(current.get("source_uri"))

    if old_host and new_host and old_host != new_host:
        return "domain_migration"

    old_title = previous.get("_title") or previous.get("_h1") or ""
    new_title = current.get("_title") or current.get("_h1") or ""

    if old_title and new_title and old_title != new_title:
        return "rename"

    return None


def midpoint(a, b):
    if not a or not b or b < a:
        return None
    return a + (b - a) / 2


def build_predictions(snapshots, root, mode):
    grouped = defaultdict(list)

    for row in snapshots:
        entity = entity_of(row)
        if not entity:
            continue

        item = dict(row)
        item["_capture"] = parse_date(row.get("capture_time"))
        item["_publication"] = parse_date(row.get("publication_time"))
        item["_title"], item["_h1"], item["_html_file"] = html_metadata(root, row)
        grouped[entity].append(item)

    predictions = []

    for entity, items in grouped.items():
        items.sort(key=lambda x: (
            x["_capture"] or datetime.max.replace(tzinfo=timezone.utc),
            x.get("artifact_id", "")
        ))

        for previous, current in zip(items, items[1:]):
            kind = event_type(previous, current)
            if not kind:
                continue

            if mode == "capture":
                lower = previous["_capture"]
                upper = current["_capture"]
            elif mode == "publication":
                lower = previous["_publication"]
                upper = current["_publication"]
            else:
                lower = previous["_capture"]
                upper = current["_capture"]

            # A defensible interval requires both endpoints.
            if not lower or not upper or upper < lower:
                continue

            estimate = midpoint(lower, upper)

            provenance_ok = all([
                previous.get("source_uri"),
                current.get("source_uri"),
                previous.get("archive_uri"),
                current.get("archive_uri"),
                previous.get("_html_file"),
                current.get("_html_file"),
            ])

            if mode == "proposed" and not provenance_ok:
                continue

            predictions.append({
                "entity_id": entity,
                "event_type": kind,
                "interval_start": lower,
                "interval_end": upper,
                "predicted_time": (
                    upper if mode == "capture"
                    else estimate
                ),
                "artifact_before": previous.get("artifact_id"),
                "artifact_after": current.get("artifact_id"),
                "provenance_complete": provenance_ok,
                "temporal_basis": (
                    "capture_time_upper_bound" if mode == "capture"
                    else "publication_time_interval_midpoint" if mode == "publication"
                    else "provenance_checked_capture_interval_midpoint"
                ),
            })

    return predictions


def score_predictions(name, predictions, ground_truth):
    remaining = list(predictions)
    matched = []
    false_positive = []

    for gt in ground_truth:
        gt_time = gt["_date"]
        candidates = []

        for index, pred in enumerate(remaining):
            if pred["entity_id"] != gt["entity_id"]:
                continue
            if pred["event_type"] != gt["event_type"]:
                continue

            lower = pred["interval_start"]
            upper = pred["interval_end"]

            if lower <= gt_time <= upper:
                estimate = pred["predicted_time"]
                error = abs((estimate - gt_time).total_seconds())
                candidates.append((error, index))

        if candidates:
            _, index = min(candidates)
            pred = remaining.pop(index)
            matched.append((gt, pred))
        else:
            false_positive.append(gt)

    tp = len(matched)
    fp = len(predictions) - tp
    fn = len(ground_truth) - tp

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    errors = [
        abs((pred["predicted_time"] - gt["_date"]).total_seconds()) / 86400
        for gt, pred in matched
    ]

    ordered = sorted(matched, key=lambda x: x[0]["_date"])
    comparable = 0
    correct = 0

    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            gt_a, pred_a = ordered[i]
            gt_b, pred_b = ordered[j]
            if gt_a["_date"] != gt_b["_date"]:
                comparable += 1
                correct += pred_a["predicted_time"] < pred_b["predicted_time"]

    return {
        "method": name,
        "ground_truth_events": len(ground_truth),
        "predicted_events": len(predictions),
        "matched_events": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "event_precision": precision,
        "event_recall": recall,
        "event_f1": f1,
        "temporal_mae_days": sum(errors) / len(errors) if errors else "N/A",
        "ordering_accuracy": correct / comparable if comparable else "N/A",
        "comparable_event_pairs": comparable,
        "status": "computed" if ground_truth else "ground_truth_unavailable",
    }, matched


def detect_temporal_conflict(assertions):
    """Fixed baseline: flag exact source disagreement or a value outside bounds."""
    if len(assertions) < 2:
        return "insufficient_data", "fewer_than_two_sources"

    times = [parse_date(row.get("time_value")) for row in assertions]
    starts = [parse_date(row.get("reference_start")) for row in assertions]
    ends = [parse_date(row.get("reference_end")) for row in assertions]
    if any(value is None for value in times + starts + ends):
        return "insufficient_data", "invalid_time_or_reference_bound"
    if len(set(starts)) != 1 or len(set(ends)) != 1:
        return "insufficient_data", "inconsistent_reference_bounds"

    lower, upper = starts[0], ends[0]
    if lower >= upper:
        return "insufficient_data", "invalid_reference_interval"
    source_disagreement = len(set(times)) > 1
    outside_reference = any(value < lower or value > upper for value in times)
    if source_disagreement or outside_reference:
        reasons = []
        if source_disagreement:
            reasons.append("sources_disagree")
        if outside_reference:
            reasons.append("outside_reference_interval")
        return "conflict", "+".join(reasons)
    return "no_conflict", "sources_agree_within_reference_interval"


def evaluate_temporal_conflicts(labels, assertions):
    assertions_by_case = defaultdict(list)
    for row in assertions:
        assertions_by_case[row["case_id"]].append(row)

    label_case_ids = {row["case_id"] for row in labels}
    orphaned_cases = set(assertions_by_case) - label_case_ids
    if orphaned_cases:
        raise ValueError(
            "Temporal assertions have no ground-truth labels: "
            + ", ".join(sorted(orphaned_cases))
        )

    audit = []
    for label in labels:
        prediction, reason = detect_temporal_conflict(
            assertions_by_case.get(label["case_id"], [])
        )
        truth = label["ground_truth_status"]
        if truth == "insufficient_data":
            outcome = "insufficient_data"
        elif truth == "conflict" and prediction == "conflict":
            outcome = "true_positive"
        elif truth == "conflict":
            outcome = "false_negative"
        elif prediction == "conflict":
            outcome = "false_positive"
        else:
            outcome = "true_negative"

        audit.append({
            "case_id": label["case_id"],
            "split": label["split"],
            "entity_id": label["entity_id"],
            "event_id": label["event_id"],
            "artifact_id": label["artifact_id"],
            "temporal_field": label["temporal_field"],
            "scenario": label["scenario"],
            "conflict_type": label["conflict_type"],
            "ground_truth_status": truth,
            "source_a": label["source_a"],
            "source_a_value": label["source_a_value"],
            "source_b": label["source_b"],
            "source_b_value": label["source_b_value"],
            "reference_value": label["reference_value"],
            "reference_start": label["reference_start"],
            "reference_end": label["reference_end"],
            "system_detection_status": prediction,
            "system_detection_reason": reason,
            "evaluation_outcome": outcome,
        })

    metrics = []
    for split in ("dev", "test"):
        split_audit = [row for row in audit if row["split"] == split]
        evaluable = [
            row for row in split_audit
            if row["ground_truth_status"] in {"conflict", "no_conflict"}
        ]
        tp = sum(row["evaluation_outcome"] == "true_positive" for row in evaluable)
        fp = sum(row["evaluation_outcome"] == "false_positive" for row in evaluable)
        fn = sum(row["evaluation_outcome"] == "false_negative" for row in evaluable)
        tn = sum(row["evaluation_outcome"] == "true_negative" for row in evaluable)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        metrics.append({
            "split": split,
            "case_count": len(split_audit),
            "evaluated_cases": len(evaluable),
            "insufficient_data_cases": sum(
                row["ground_truth_status"] == "insufficient_data"
                for row in split_audit
            ),
            "system_abstentions_on_evaluable_cases": sum(
                row["system_detection_status"] == "insufficient_data"
                for row in evaluable
            ),
            "true_positive": tp,
            "false_positive": fp,
            "false_negative": fn,
            "true_negative": tn,
            "precision": precision,
            "recall": recall,
            "f1": (
                2 * precision * recall / (precision + recall)
                if precision + recall else 0.0
            ),
            "detector": "exact_source_or_interval_v1",
        })
    return audit, metrics


def run(dataset_root="data/dataset_a", output_dir="results/exp04"):
    root = Path(".").resolve()
    dataset = Path(dataset_root)

    if not dataset.is_absolute():
        dataset = root / dataset

    snapshots_path = dataset / "metadata" / "snapshots.csv"
    if not snapshots_path.exists():
        snapshots_path = dataset / "snapshots.csv"

    events_path = dataset / "ground_truth" / "events.csv"
    temporal_assertions_path = dataset / "temporal_assertions.csv"
    temporal_labels_path = (
        dataset / "ground_truth" / "temporal_conflict_labels.csv"
    )

    if not snapshots_path.exists():
        raise FileNotFoundError(f"Missing snapshots file: {snapshots_path}")
    if not events_path.exists():
        raise FileNotFoundError(f"Missing event ground truth: {events_path}")
    if not temporal_assertions_path.exists():
        raise FileNotFoundError(
            f"Missing temporal-conflict inputs: {temporal_assertions_path}"
        )
    if not temporal_labels_path.exists():
        raise FileNotFoundError(
            f"Missing temporal-conflict labels: {temporal_labels_path}"
        )

    snapshots = read_csv(snapshots_path)
    raw_gt = read_csv(events_path)
    temporal_assertions = read_csv(temporal_assertions_path)
    temporal_labels = read_csv(temporal_labels_path)
    temporal_conflict_audit, temporal_conflict_metrics = (
        evaluate_temporal_conflicts(temporal_labels, temporal_assertions)
    )

    ground_truth = []
    for row in raw_gt:
        status = str(row.get("evidence_status") or "").strip().casefold()
        if status != "controlled":
            continue

        event_date = parse_date(
            row.get("event_date") or row.get("event_time")
        )
        if not event_date:
            continue

        ground_truth.append({
            **row,
            "entity_id": str(row.get("entity_id") or "").strip(),
            "event_type": str(row.get("event_type") or "").strip().casefold(),
            "_date": event_date,
        })

    methods = [
        ("Capture-Time Baseline", "capture"),
        ("Event-Time without Provenance", "publication"),
        ("Proposed Provenance-Aware", "proposed"),
    ]

    metrics = []
    audit = []
    matched_rows = []

    for name, mode in methods:
        predictions = build_predictions(snapshots, root, mode)
        result, matches = score_predictions(name, predictions, ground_truth)
        metrics.append(result)

        for pred in predictions:
            audit.append({
                "method": name,
                "entity_id": pred["entity_id"],
                "event_type": pred["event_type"],
                "interval_start": pred["interval_start"].isoformat(),
                "interval_end": pred["interval_end"].isoformat(),
                "predicted_time": pred["predicted_time"].isoformat(),
                "artifact_before": pred["artifact_before"],
                "artifact_after": pred["artifact_after"],
                "provenance_complete": pred["provenance_complete"],
                "temporal_basis": pred["temporal_basis"],
            })

        for gt, pred in matches:
            matched_rows.append({
                "method": name,
                "event_id": gt.get("event_id"),
                "entity_id": gt["entity_id"],
                "event_type": gt["event_type"],
                "ground_truth_date": day_string(gt["_date"]),
                "predicted_time": pred["predicted_time"].isoformat(),
                "interval_start": pred["interval_start"].isoformat(),
                "interval_end": pred["interval_end"].isoformat(),
                "absolute_error_days": abs(
                    (pred["predicted_time"] - gt["_date"]).total_seconds()
                ) / 86400,
                "artifact_before": pred["artifact_before"],
                "artifact_after": pred["artifact_after"],
            })

    out = Path(output_dir)
    if not out.is_absolute():
        out = root / out

    write_csv(out / "exp04_metrics.csv", metrics)
    write_csv(out / "exp04_prediction_audit.csv", audit)
    write_csv(out / "exp04_matched_events.csv", matched_rows)
    write_csv(
        out / "exp04_temporal_conflict_audit.csv",
        temporal_conflict_audit,
    )
    write_csv(
        out / "exp04_temporal_conflict_metrics.csv",
        temporal_conflict_metrics,
    )

    summary = {
        "snapshots": len(snapshots),
        "controlled_ground_truth_events": len(ground_truth),
        "prediction_count_by_method": {
            row["method"]: row["predicted_events"] for row in metrics
        },
        "methodology": (
            "Events are detected from adjacent snapshot changes. "
            "The event date is evaluated against the interval between "
            "the last old snapshot and first changed snapshot. "
            "Capture time is never asserted to be the event time. "
            "Proposed mode additionally requires source URI, archive URI "
            "and both local HTML payloads. Its midpoint is an interval "
            "estimate, not an independently observed event timestamp."
        ),
        "temporal_conflict_evaluation": {
            "detector": "exact_source_or_interval_v1",
            "parameter_selection": (
                "Fixed rule; no parameters are selected using either split. "
                "Development is reserved for future method development."
            ),
            "test_set_used_for_parameter_selection": False,
            "case_count": len(temporal_labels),
            "metrics_by_split": temporal_conflict_metrics,
        },
        "metrics": metrics,
    }

    (out / "exp04_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-root", default="data/dataset_a")
    parser.add_argument("--out", default="results/exp04")
    args = parser.parse_args()
    run(args.dataset_root, args.out)
