from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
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


def snapshot_number(row):
    match = re.search(r"_S(\d+)$", str(row.get("artifact_id") or ""))
    return int(match.group(1)) if match else 0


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
        items.sort(key=snapshot_number)

        for previous, current in zip(items, items[1:]):
            kind = event_type(previous, current)
            if not kind:
                continue

            if mode in {"capture", "simple_midpoint", "proposed"}:
                lower = previous["_capture"]
                upper = current["_capture"]
            elif mode == "publication_proxy":
                lower = previous["_publication"]
                upper = current["_publication"]
            else:
                raise ValueError(f"Unknown EXP04 prediction mode: {mode}")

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
                "midpoint_estimate": estimate,
                "artifact_before": previous.get("artifact_id"),
                "artifact_after": current.get("artifact_id"),
                "provenance_complete": provenance_ok,
                "temporal_basis": (
                    "capture_time_upper_bound" if mode == "capture"
                    else "publication_time_proxy_midpoint"
                    if mode == "publication_proxy"
                    else "capture_interval_midpoint_with_provenance"
                    if mode == "proposed"
                    else "capture_interval_midpoint"
                ),
            })

    return predictions


def bootstrap_mae_ci(errors, seed=42, replicates=10000):
    if not errors:
        return None, None

    rng = random.Random(seed)
    sample_means = sorted(
        sum(rng.choice(errors) for _ in range(len(errors))) / len(errors)
        for _ in range(replicates)
    )

    def percentile(probability):
        position = (len(sample_means) - 1) * probability
        lower = int(position)
        upper = min(lower + 1, len(sample_means) - 1)
        fraction = position - lower
        return sample_means[lower] * (1 - fraction) + sample_means[upper] * fraction

    return percentile(0.025), percentile(0.975)


def score_predictions(name, split, predictions, ground_truth):
    remaining = list(predictions)
    matched = []
    false_negative = []

    for gt in ground_truth:
        candidates = []

        for index, pred in enumerate(remaining):
            if pred["entity_id"] != gt["entity_id"]:
                continue
            if pred["event_type"] != gt["event_type"]:
                continue
            if pred["artifact_before"] == gt.get("before_artifact_id") \
                    and pred["artifact_after"] == gt.get("after_artifact_id"):
                error = abs((pred["predicted_time"] - gt["_date"]).total_seconds())
                candidates.append((error, index))

        if candidates:
            _, index = min(candidates)
            pred = remaining.pop(index)
            matched.append((gt, pred))
        else:
            false_negative.append(gt)

    tp = len(matched)
    fp = len(predictions) - tp
    fn = len(false_negative)

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    errors = sorted([
        abs((pred["predicted_time"] - gt["_date"]).total_seconds()) / 86400
        for gt, pred in matched
    ])
    midpoint_errors = [
        abs((pred["midpoint_estimate"] - gt["_date"]).total_seconds()) / 86400
        for gt, pred in matched
    ]
    ci_lower, ci_upper = bootstrap_mae_ci(errors)
    midpoint_ci_lower, midpoint_ci_upper = bootstrap_mae_ci(midpoint_errors)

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
        "split": split,
        "method": name,
        "ground_truth_events": len(ground_truth),
        "predicted_events": len(predictions),
        "matched_events": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": precision,
        "recall": recall,
        "f1_score": f1,
        "predicted_time_mae_days": sum(errors) / len(errors) if errors else "N/A",
        "mae_ci95_lower_days": ci_lower if ci_lower is not None else "N/A",
        "mae_ci95_upper_days": ci_upper if ci_upper is not None else "N/A",
        "midpoint_mae_days": (
            sum(midpoint_errors) / len(midpoint_errors)
            if midpoint_errors else "N/A"
        ),
        "midpoint_mae_ci95_lower_days": (
            midpoint_ci_lower if midpoint_ci_lower is not None else "N/A"
        ),
        "midpoint_mae_ci95_upper_days": (
            midpoint_ci_upper if midpoint_ci_upper is not None else "N/A"
        ),
        "ordering_accuracy": correct / comparable if comparable else "N/A",
        "comparable_event_pairs": comparable,
        "mean_interval_width_days": (
            sum((pred["interval_end"] - pred["interval_start"]).total_seconds()
                / 86400 for pred in predictions) / len(predictions)
            if predictions else "N/A"
        ),
        "mae_evaluated_events": tp,
        "status": "computed" if ground_truth else "ground_truth_unavailable",
    }, matched, remaining, false_negative


METHODS = [
    ("Capture-Time Baseline", "capture"),
    ("Simple Midpoint Baseline", "simple_midpoint"),
    ("Publication-Time Proxy (No Provenance)", "publication_proxy"),
    ("Proposed HDFR", "proposed"),
]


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
    entity_splits_path = dataset / "ground_truth" / "exp04_entity_splits.csv"
    temporal_assertions_path = dataset / "temporal_assertions.csv"
    temporal_labels_path = (
        dataset / "ground_truth" / "temporal_conflict_labels.csv"
    )

    if not snapshots_path.exists():
        raise FileNotFoundError(f"Missing snapshots file: {snapshots_path}")
    if not events_path.exists():
        raise FileNotFoundError(f"Missing event ground truth: {events_path}")
    if not entity_splits_path.exists():
        raise FileNotFoundError(f"Missing EXP04 entity splits: {entity_splits_path}")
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
    split_rows = read_csv(entity_splits_path)
    entity_splits = {row["entity_id"]: row["split"] for row in split_rows}
    if len(entity_splits) != len(split_rows):
        raise ValueError("EXP04 entity split labels contain duplicate entities.")
    if set(entity_splits.values()) != {"dev", "test"}:
        raise ValueError("EXP04 entity splits must include dev and test only.")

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
            "split": str(row.get("split") or "").strip(),
            "before_artifact_id": str(row.get("before_artifact_id") or "").strip(),
            "after_artifact_id": str(row.get("after_artifact_id") or "").strip(),
            "_date": event_date,
        })

    event_split_counts = {
        split: sum(row["split"] == split for row in ground_truth)
        for split in ("dev", "test")
    }
    if event_split_counts != {"dev": 15, "test": 13}:
        raise ValueError(
            "EXP04 requires the fixed 15-event development / 13-event test split; "
            f"found {event_split_counts}."
        )
    if any(entity_splits.get(row["entity_id"]) != row["split"]
           for row in ground_truth):
        raise ValueError("events.csv split values disagree with exp04_entity_splits.csv.")

    metrics = []
    audit = []
    matched_rows = []
    event_prediction_rows = []
    interval_metrics = []
    matches_by_method = defaultdict(list)

    for name, mode in METHODS:
        all_predictions = build_predictions(snapshots, root, mode)
        for split in ("dev", "test"):
            predictions = [
                row for row in all_predictions
                if entity_splits.get(row["entity_id"]) == split
            ]
            split_ground_truth = [
                row for row in ground_truth if row["split"] == split
            ]
            result, matches, false_positives, false_negatives = score_predictions(
                name, split, predictions, split_ground_truth
            )
            metrics.append(result)

            matched_by_pair = {
                (pred["artifact_before"], pred["artifact_after"]): gt
                for gt, pred in matches
            }
            false_positive_pairs = {
                (pred["artifact_before"], pred["artifact_after"])
                for pred in false_positives
            }

            for pred in predictions:
                gt = matched_by_pair.get(
                    (pred["artifact_before"], pred["artifact_after"])
                )
                is_false_positive = (
                    pred["artifact_before"], pred["artifact_after"]
                ) in false_positive_pairs
                prediction_id = (
                    f"{pred['entity_id']}:{pred['event_type']}:"
                    f"{pred['artifact_before']}->{pred['artifact_after']}"
                )
                reference_time = gt["_date"].isoformat() if gt else ""
                absolute_error = (
                    abs((pred["predicted_time"] - gt["_date"]).total_seconds()) / 86400
                    if gt else ""
                )
                audit.append({
                    "record_type": "prediction",
                    "split": split,
                    "method": name,
                    "predicted_event_id": prediction_id,
                    "matched_event_id": gt.get("event_id", "") if gt else "",
                    "reference_event_time": reference_time,
                    "entity_id": pred["entity_id"],
                    "event_type": pred["event_type"],
                    "artifact_before": pred["artifact_before"],
                    "artifact_after": pred["artifact_after"],
                    "predicted_interval_start": pred["interval_start"].isoformat(),
                    "predicted_interval_end": pred["interval_end"].isoformat(),
                    "midpoint_estimate": pred["midpoint_estimate"].isoformat(),
                    "predicted_time": pred["predicted_time"].isoformat(),
                    "absolute_error_days": absolute_error,
                    "is_matched": bool(gt),
                    "false_positive": is_false_positive,
                    "false_negative": False,
                    "provenance_complete": pred["provenance_complete"],
                    "temporal_basis": pred["temporal_basis"],
                })
                event_prediction_rows.append({
                    "split": split,
                    "method": name,
                    "predicted_event_id": prediction_id,
                    "entity_id": pred["entity_id"],
                    "event_type": pred["event_type"],
                    "artifact_before": pred["artifact_before"],
                    "artifact_after": pred["artifact_after"],
                    "predicted_interval_start": pred["interval_start"].isoformat(),
                    "predicted_interval_end": pred["interval_end"].isoformat(),
                    "midpoint_estimate": pred["midpoint_estimate"].isoformat(),
                    "predicted_time": pred["predicted_time"].isoformat(),
                    "provenance_complete": pred["provenance_complete"],
                    "temporal_basis": pred["temporal_basis"],
                })

            for gt in false_negatives:
                audit.append({
                    "record_type": "missed_event",
                    "split": split,
                    "method": name,
                    "predicted_event_id": "",
                    "matched_event_id": "",
                    "reference_event_time": gt["_date"].isoformat(),
                    "entity_id": gt["entity_id"],
                    "event_type": gt["event_type"],
                    "artifact_before": gt["before_artifact_id"],
                    "artifact_after": gt["after_artifact_id"],
                    "predicted_interval_start": "",
                    "predicted_interval_end": "",
                    "midpoint_estimate": "",
                    "predicted_time": "",
                    "absolute_error_days": "",
                    "is_matched": False,
                    "false_positive": False,
                    "false_negative": True,
                    "provenance_complete": False,
                    "temporal_basis": "",
                })

            for gt, pred in matches:
                absolute_error = abs(
                    (pred["predicted_time"] - gt["_date"]).total_seconds()
                ) / 86400
                midpoint_error = abs(
                    (pred["midpoint_estimate"] - gt["_date"]).total_seconds()
                ) / 86400
                matched_row = {
                    "split": split,
                    "method": name,
                    "event_id": gt["event_id"],
                    "entity_id": gt["entity_id"],
                    "event_type": gt["event_type"],
                    "reference_event_time": gt["_date"].isoformat(),
                    "predicted_event_id": (
                        f"{pred['entity_id']}:{pred['event_type']}:"
                        f"{pred['artifact_before']}->{pred['artifact_after']}"
                    ),
                    "predicted_time": pred["predicted_time"].isoformat(),
                    "predicted_interval_start": pred["interval_start"].isoformat(),
                    "predicted_interval_end": pred["interval_end"].isoformat(),
                    "midpoint_estimate": pred["midpoint_estimate"].isoformat(),
                    "absolute_error_days": absolute_error,
                    "midpoint_absolute_error_days": midpoint_error,
                    "artifact_before": pred["artifact_before"],
                    "artifact_after": pred["artifact_after"],
                    "provenance_complete": pred["provenance_complete"],
                }
                matched_rows.append(matched_row)
                matches_by_method[name].append(matched_row)

            covered = sum(
                pred["interval_start"] <= gt["_date"] <= pred["interval_end"]
                for gt, pred in matches
            )
            interval_distances = []
            for gt, pred in matches:
                if gt["_date"] < pred["interval_start"]:
                    distance = pred["interval_start"] - gt["_date"]
                elif gt["_date"] > pred["interval_end"]:
                    distance = gt["_date"] - pred["interval_end"]
                else:
                    distance = timedelta(0)
                interval_distances.append(distance.total_seconds() / 86400)
            interval_metrics.append({
                "split": split,
                "method": name,
                "evaluated_intervals": len(predictions),
                "interval_coverage_count": covered,
                "interval_coverage_rate": (
                    covered / len(matches) if matches else "N/A"
                ),
                "mean_interval_width_days": result["mean_interval_width_days"],
                "interval_distance_mae_days": (
                    sum(interval_distances) / len(interval_distances)
                    if interval_distances else "N/A"
                ),
                "midpoint_mae_days": result["midpoint_mae_days"],
            })

    out = Path(output_dir)
    if not out.is_absolute():
        out = root / out

    write_csv(out / "exp04_metrics.csv", metrics)
    write_csv(out / "exp04_prediction_audit.csv", audit)
    write_csv(out / "exp04_matched_events.csv", matched_rows)
    write_csv(out / "exp04_event_predictions.csv", event_prediction_rows)
    write_csv(out / "exp04_interval_metrics.csv", interval_metrics)
    method_match_files = {
        "Capture-Time Baseline": "exp04_capture_time_baseline_matches.csv",
        "Simple Midpoint Baseline": "exp04_simple_midpoint_baseline_matches.csv",
        "Publication-Time Proxy (No Provenance)": (
            "exp04_publication_time_proxy_matches.csv"
        ),
        "Proposed HDFR": "exp04_proposed_provenance_aware_matches.csv",
    }
    for method, filename in method_match_files.items():
        write_csv(out / filename, matches_by_method[method])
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
        "development_events": event_split_counts["dev"],
        "test_events": event_split_counts["test"],
        "prediction_count_by_method": {
            name: sum(row["predicted_events"] for row in metrics
                      if row["method"] == name)
            for name, _ in METHODS
        },
        "test_set_used_for_parameter_selection": False,
        "table_11_source": "exp04_metrics.csv; generated directly by this run",
        "method_definitions": {
            "Capture-Time Baseline": (
                "Use the Capture Time of the first changed snapshot."
            ),
            "Simple Midpoint Baseline": (
                "Use the midpoint of adjacent Capture Times; no provenance gate."
            ),
            "Publication-Time Proxy (No Provenance)": (
                "Use the midpoint of adjacent Publication Times as an unverified "
                "event-time proxy; Event Time ground truth is never an input."
            ),
            "Proposed HDFR": (
                "Use the Capture-Time interval midpoint only when both snapshots "
                "have source URI, archive URI, and local HTML payload."
            ),
        },
        "mae_confidence_interval": {
            "method": "nonparametric percentile bootstrap",
            "confidence_level": 0.95,
            "replicates": 10000,
            "seed": 42,
            "basis": "matched events only; unmatched events reported as FN",
        },
        "methodology": (
            "All four methods detect adjacent snapshot changes from the same "
            "snapshot inputs, are scored against the same split-specific event "
            "labels, and are matched by entity, type, and exact adjacent artifact "
            "pair. The test split is held out from parameter selection. "
            "Ground-truth Event Time is used only for scoring."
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
