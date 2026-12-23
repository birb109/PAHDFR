"""EXP03 - Dataset A pairwise entity-resolution evaluation.

Predictions are generated from snapshot metadata and archived HTML only.
Ground-truth pair labels are used exclusively for evaluation.
No database or Algorithm 2 run is required.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import defaultdict
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse, urlunparse

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.hdfr.experiment_config import (
    build_run_metadata,
    describe_pair_splits,
    load_experiment_config,
)


METHODS = (
    "Exact Matching",
    "Identity-only",
    "Temporal-aware",
    "Proposed HDFR",
)


def _read(path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for row in rows for k in row))
    if not fields:
        fields = ["status", "reason"]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _norm(value):
    return " ".join(str(value or "").casefold().strip().split())


def _tokens(value):
    return set(re.findall(r"[a-z0-9]+", _norm(value)))


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _normal_url(value):
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        parsed = urlparse(value if "://" in value else "https://" + value)
        scheme = parsed.scheme.casefold()
        host = (parsed.hostname or "").casefold()
        if not host:
            return ""
        port = parsed.port
        netloc = host if port is None else f"{host}:{port}"
        path = parsed.path.rstrip("/") or "/"
        return urlunparse((scheme, netloc, path, "", parsed.query, ""))
    except (ValueError, TypeError):
        return ""


def _host(value):
    try:
        return (urlparse(value).hostname or "").casefold()
    except ValueError:
        return ""


def _parse_time(value):
    value = str(value or "").strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return None


class _HTMLMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.text_parts = []
        self.meta = {}
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = {str(k).casefold(): str(v or "") for k, v in attrs}
        tag = tag.casefold()

        if tag == "title":
            self.in_title = True

        if tag == "meta":
            key = (
                attrs.get("property")
                or attrs.get("name")
                or attrs.get("itemprop")
                or ""
            ).casefold()
            content = attrs.get("content", "").strip()
            if key and content:
                self.meta[key] = content

        if tag == "link":
            rel = attrs.get("rel", "").casefold().split()
            if "canonical" in rel and attrs.get("href"):
                self.meta["canonical"] = attrs["href"]

    def handle_endtag(self, tag):
        if tag.casefold() == "title":
            self.in_title = False

    def handle_data(self, data):
        value = " ".join(data.split())
        if not value:
            return
        if self.in_title:
            self.title_parts.append(value)
        self.text_parts.append(value)


def _read_html(path):
    parser = _HTMLMetadata()
    try:
        content = Path(path).read_text(encoding="utf-8", errors="replace")
        parser.feed(content)
    except (OSError, ValueError):
        return {}, set()

    title = " ".join(parser.title_parts).strip()
    meta = parser.meta
    description = (
        meta.get("description")
        or meta.get("og:description")
        or meta.get("twitter:description")
        or ""
    )
    site_name = meta.get("og:site_name", "")
    canonical = meta.get("canonical", "")
    if not canonical:
        canonical = meta.get("og:url", "")

    text = " ".join(parser.text_parts)
    return {
        "html_title": title,
        "html_description": description,
        "html_site_name": site_name,
        "html_canonical": canonical,
    }, _tokens(text)


def _load_snapshots(snapshots_csv, dataset_root=None):
    rows = _read(snapshots_csv)
    if not rows:
        raise ValueError(f"Snapshot manifest is empty: {snapshots_csv}")

    headers = list(rows[0])
    required = {"artifact_id", "source_uri"}
    missing = required - set(headers)
    if missing:
        raise ValueError(
            "snapshots.csv is missing required columns: "
            + ", ".join(sorted(missing))
        )

    manifest_path = Path(snapshots_csv).resolve()
    root = (
        Path(dataset_root).resolve()
        if dataset_root
        else manifest_path.parent.parent
    )

    result = {}
    for row in rows:
        artifact_id = str(row.get("artifact_id") or "").strip()
        if not artifact_id:
            continue
        if artifact_id in result:
            raise ValueError(f"Duplicate artifact_id in snapshots.csv: {artifact_id}")

        item = dict(row)
        item["artifact_id"] = artifact_id
        item["normalized_url"] = _normal_url(row.get("source_uri"))
        item["host"] = _host(item["normalized_url"])
        item["capture_timestamp"] = _parse_time(row.get("capture_time"))
        item["publication_timestamp"] = _parse_time(row.get("publication_time"))
        item["content_hash"] = _norm(row.get("content_hash"))

        html_path = str(row.get("html_path") or "").strip()
        html_features = {}
        html_tokens = set()
        if html_path:
            candidate = Path(html_path)
            if not candidate.is_absolute():
                candidate = root / candidate
            html_features, html_tokens = _read_html(candidate)

        item.update(html_features)
        item["html_tokens"] = html_tokens

        item["title_tokens"] = _tokens(
            item.get("html_title") or row.get("source_name")
        )
        item["description_tokens"] = _tokens(
            item.get("html_description")
        )
        item["source_name_norm"] = _norm(row.get("source_name"))
        item["canonical_norm"] = _normal_url(
            item.get("html_canonical") or row.get("source_uri")
        )

        provenance_fields = (
            "source_uri",
            "archive_uri",
            "capture_time",
            "html_path",
            "content_hash",
        )
        item["provenance_completeness"] = sum(
            bool(str(row.get(field) or "").strip())
            for field in provenance_fields
        ) / len(provenance_fields)

        result[artifact_id] = item

    if not result:
        raise ValueError("No usable artifacts found in snapshots.csv.")

    return result


def _pick(headers, aliases, label):
    for name in aliases:
        if name in headers:
            return name
    raise ValueError(
        f"Cannot identify {label}. Available columns: {', '.join(headers)}"
    )


def prepare_dataset_a_labels(
    entity_match_labels_csv,
    entity_labels_csv,
    snapshots_csv,
    output_csv,
):
    """Map Dataset A's adjudicated artifact pairs without guessing IDs."""
    matches = _read(entity_match_labels_csv)
    if not matches:
        raise ValueError("Dataset A entity_match_labels.csv is empty.")

    headers = list(matches[0])
    col_a = _pick(
        headers,
        ("artifact_id_1", "artifact_id_a", "artifact_a", "left_artifact_id"),
        "first artifact ID",
    )
    col_b = _pick(
        headers,
        ("artifact_id_2", "artifact_id_b", "artifact_b", "right_artifact_id"),
        "second artifact ID",
    )
    col_label = _pick(
        headers,
        ("same_entity", "label", "match_label", "is_match"),
        "same/different entity label",
    )

    snapshot_ids = set()
    for row in _read(snapshots_csv):
        value = str(row.get("artifact_id") or "").strip()
        if value:
            snapshot_ids.add(value)

    prepared_by_pair = {}
    skipped_missing_ids = 0
    skipped_unknown_ids = 0
    ambiguous_labels = 0

    for row in matches:
        a = str(row.get(col_a) or "").strip()
        b = str(row.get(col_b) or "").strip()

        if not a or not b:
            skipped_missing_ids += 1
            continue

        if a not in snapshot_ids or b not in snapshot_ids:
            skipped_unknown_ids += 1
            continue

        if a == b:
            raise ValueError(f"Invalid self-pair in Dataset A: {a}")

        raw = _norm(row.get(col_label))
        if raw in {"1", "true", "yes", "same", "match", "positive"}:
            label = "same"
        elif raw in {
            "0", "false", "no", "different", "non_match",
            "non-match", "negative",
        }:
            label = "different"
        else:
            label = "ambiguous"
            ambiguous_labels += 1

        a, b = sorted((a, b))
        pair = (a, b)
        item = {
            "artifact_id_a": a,
            "artifact_id_b": b,
            "label": label,
            "split": str(row.get("split") or "all").strip().casefold(),
            "scenario_type": str(
                row.get("scenario_type")
                or row.get("case_type")
                or row.get("match_type")
                or "unspecified"
            ).strip().casefold(),
            "source_label": raw,
            "notes": str(row.get("notes") or "").strip(),
        }

        if pair in prepared_by_pair:
            if prepared_by_pair[pair]["label"] != label:
                raise ValueError(f"Conflicting labels for pair: {pair}")
            continue

        prepared_by_pair[pair] = item

    prepared = [
        prepared_by_pair[key] for key in sorted(prepared_by_pair)
    ]
    if not prepared:
        raise ValueError(
            "No valid artifact pairs remain after matching snapshots.csv IDs."
        )

    _write(output_csv, prepared)
    return {
        "source_entity_pairs": len(matches),
        "mapped_artifact_pairs": len(prepared),
        "same_pairs": sum(x["label"] == "same" for x in prepared),
        "different_pairs": sum(x["label"] == "different" for x in prepared),
        "ambiguous_pairs": ambiguous_labels,
        "skipped_missing_ids": skipped_missing_ids,
        "skipped_unknown_ids": skipped_unknown_ids,
        "snapshot_artifact_count": len(snapshot_ids),
        "output_csv": str(output_csv),
    }


def _load_labels(path):
    rows = _read(path)
    if not rows:
        return []

    headers = list(rows[0])
    ca = _pick(
        headers,
        ("artifact_id_a", "artifact_a", "left_artifact_id", "artifact_id_1"),
        "left artifact ID",
    )
    cb = _pick(
        headers,
        ("artifact_id_b", "artifact_b", "right_artifact_id", "artifact_id_2"),
        "right artifact ID",
    )
    cl = _pick(
        headers,
        ("label", "match_label", "same_entity", "is_match"),
        "same/different label",
    )

    output = []
    for row in rows:
        raw = _norm(row.get(cl))
        if raw in {"same", "match", "positive", "same_entity", "1", "true", "yes"}:
            label = "same"
        elif raw in {
            "different", "non_match", "non-match", "negative",
            "different_entity", "0", "false", "no",
        }:
            label = "different"
        else:
            label = "ambiguous"

        a = str(row.get(ca) or "").strip()
        b = str(row.get(cb) or "").strip()
        if not a or not b:
            continue

        output.append({
            "artifact_id_a": a,
            "artifact_id_b": b,
            "label": label,
            "split": str(row.get("split") or "all").strip().casefold(),
            "case_type": str(
                row.get("scenario_type")
                or row.get("case_type")
                or row.get("match_type")
                or "unspecified"
            ).strip().casefold(),
        })
    return output


def _pair_features(a, b, half_life_days, temporal_weight):
    same_url = bool(
        a["normalized_url"]
        and a["normalized_url"] == b["normalized_url"]
    )
    same_canonical = bool(
        a["canonical_norm"]
        and a["canonical_norm"] == b["canonical_norm"]
    )
    same_host = bool(a["host"] and a["host"] == b["host"])
    same_hash = bool(
        a["content_hash"]
        and a["content_hash"] == b["content_hash"]
    )
    same_source_name = bool(
        a["source_name_norm"]
        and a["source_name_norm"] == b["source_name_norm"]
    )

    title_similarity = _jaccard(a["title_tokens"], b["title_tokens"])
    description_similarity = _jaccard(
        a["description_tokens"], b["description_tokens"]
    )
    content_similarity = _jaccard(a["html_tokens"], b["html_tokens"])

    # Identity-only baseline: identity attributes, without time.
    identity_score = (
        0.30 * float(same_url)
        + 0.20 * float(same_canonical)
        + 0.15 * float(same_host)
        + 0.20 * title_similarity
        + 0.10 * description_similarity
        + 0.05 * float(same_source_name)
    )

    ta = a["capture_timestamp"]
    tb = b["capture_timestamp"]
    if ta is not None and tb is not None:
        distance_days = abs(ta - tb) / 86400.0
        temporal_score = math.exp(
            -math.log(2) * distance_days / max(1.0, half_life_days)
        )
        temporal_available = True
    else:
        distance_days = None
        temporal_score = 0.5
        temporal_available = False

    # Missing temporal evidence is omitted; with zero weight, half-life cannot
    # change the temporal-aware decision score.
    temporal_aware_score = (
        (1.0 - temporal_weight) * identity_score
        + temporal_weight * temporal_score
        if temporal_available else identity_score
    )

    # Proposed score combines identity, content, and provenance quality.
    # Missing provenance reduces confidence; it is not treated as a mismatch.
    provenance_score = (
        a["provenance_completeness"] + b["provenance_completeness"]
    ) / 2.0

    proposed_score = (
        0.55 * identity_score
        + 0.25 * content_similarity
        + 0.10 * title_similarity
        + 0.10 * provenance_score
    )

    # Explicit identical canonical/source URLs are strong identity evidence.
    if same_url or same_canonical:
        proposed_score = max(proposed_score, 0.82)

    return {
        "same_url": same_url,
        "same_canonical": same_canonical,
        "same_host": same_host,
        "same_hash": same_hash,
        "same_source_name": same_source_name,
        "title_similarity": title_similarity,
        "description_similarity": description_similarity,
        "content_similarity": content_similarity,
        "identity_score": identity_score,
        "temporal_score": temporal_score,
        "temporal_available": temporal_available,
        "capture_distance_days": distance_days,
        "temporal_aware_score": temporal_aware_score,
        "provenance_score": provenance_score,
        "proposed_score": proposed_score,
    }


def _predict(features, threshold):
    exact = (
        features["same_url"]
        or features["same_canonical"]
    )
    identity = features["identity_score"] >= threshold
    temporal = features["temporal_aware_score"] >= threshold
    proposed = features["proposed_score"] >= threshold
    return {
        "Exact Matching": bool(exact),
        "Identity-only": bool(identity),
        "Temporal-aware": bool(temporal),
        "Proposed HDFR": bool(proposed),
    }


def _metrics(y_true, y_pred):
    tp = sum(t and p for t, p in zip(y_true, y_pred))
    fp = sum((not t) and p for t, p in zip(y_true, y_pred))
    fn = sum(t and (not p) for t, p in zip(y_true, y_pred))
    tn = sum((not t) and (not p) for t, p in zip(y_true, y_pred))

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall else 0.0
    )
    return {
        "n_pairs": len(y_true),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def run(
    snapshots_csv,
    labels_csv,
    output_dir,
    threshold=None,
    half_life_days=None,
    dataset_root=None,
    temporal_weight=None,
    config_path=None,
):
    config = load_experiment_config(
        config_path,
        overrides={
            "correlation_threshold": threshold,
            "temporal_half_life_days": half_life_days,
            "temporal_weight": temporal_weight,
        },
    )
    threshold = float(config["correlation_threshold"])
    half_life_days = float(config["temporal_half_life_days"])
    temporal_weight = float(config["temporal_weight"])
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    artifacts = _load_snapshots(snapshots_csv, dataset_root)
    labels = _load_labels(labels_csv)

    usable = [
        row for row in labels
        if row["label"] in {"same", "different"}
    ]
    unknown = sorted({
        artifact_id
        for row in usable
        for artifact_id in (row["artifact_id_a"], row["artifact_id_b"])
        if artifact_id not in artifacts
    })

    if unknown:
        raise ValueError(
            f"{len(unknown)} labeled artifact IDs are absent from snapshots.csv. "
            f"Examples: {', '.join(unknown[:10])}"
        )

    if not usable:
        rows = [{
            "method": method,
            "status": "ground_truth_unavailable",
            "reason": "No usable adjudicated same/different artifact pairs.",
        } for method in METHODS]
        _write(output / "exp03_metrics.csv", rows)
        _write(output / "exp03_pair_predictions.csv", [])
        summary = {
            "status": "ground_truth_unavailable",
            **build_run_metadata(
                config,
                "EXP03 Entity Resolution",
                train_test_split=describe_pair_splits(labels),
            ),
            "artifact_count": len(artifacts),
            "labeled_pair_count": 0,
            "methods": list(METHODS),
            "note": "No adjudicated same/different pairs were available.",
        }
        (output / "exp03_summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return rows

    prediction_rows = []
    metric_rows = []

    splits = sorted({row["split"] or "all" for row in usable})

    for split in splits:
        subset = [
            row for row in usable
            if (row["split"] or "all") == split
        ]

        truth = [row["label"] == "same" for row in subset]
        predictions = {method: [] for method in METHODS}

        for row, actual in zip(subset, truth):
            aid = row["artifact_id_a"]
            bid = row["artifact_id_b"]
            features = _pair_features(
                artifacts[aid], artifacts[bid], half_life_days, temporal_weight
            )
            predicted = _predict(features, threshold)

            for method in METHODS:
                predictions[method].append(predicted[method])

            prediction_rows.append({
                "split": split,
                "case_type": row["case_type"],
                "artifact_id_a": aid,
                "artifact_id_b": bid,
                "ground_truth": row["label"],
                "exact_matching": int(predicted["Exact Matching"]),
                "identity_only": int(predicted["Identity-only"]),
                "temporal_aware": int(predicted["Temporal-aware"]),
                "proposed_hdfR": int(predicted["Proposed HDFR"]),
                **features,
            })

        for method in METHODS:
            metric_rows.append({
                "method": method,
                "split": split,
                "status": "computed_adjudicated_pairs",
                **_metrics(truth, predictions[method]),
                "decision_threshold": threshold,
                "temporal_half_life_days": half_life_days,
                "temporal_weight": temporal_weight,
                "scope": "adjudicated artifact pairs from Dataset A",
            })

        case_types = sorted({
            row["case_type"] for row in subset
            if row["case_type"] != "unspecified"
        })
        for case_type in case_types:
            indices = [
                i for i, row in enumerate(subset)
                if row["case_type"] == case_type
            ]
            for method in METHODS:
                metric_rows.append({
                    "method": method,
                    "split": split,
                    "case_type": case_type,
                    "status": "computed_case_breakdown",
                    **_metrics(
                        [truth[i] for i in indices],
                        [predictions[method][i] for i in indices],
                    ),
                    "decision_threshold": threshold,
                    "temporal_half_life_days": half_life_days,
                    "temporal_weight": temporal_weight,
                    "scope": "only explicitly annotated source case types",
                })

    _write(output / "exp03_pair_predictions.csv", prediction_rows)
    _write(output / "exp03_metrics.csv", metric_rows)

    summary = {
        "status": "completed",
        **build_run_metadata(
            config,
            "EXP03 Entity Resolution",
            train_test_split=describe_pair_splits(labels),
        ),
        "artifact_count": len(artifacts),
        "labeled_pair_count": len(usable),
        "ambiguous_pair_count": sum(
            row["label"] == "ambiguous" for row in labels
        ),
        "methods": list(METHODS),
        "predictions_csv": str(output / "exp03_pair_predictions.csv"),
        "metrics_csv": str(output / "exp03_metrics.csv"),
        "parameter_application": {
            "correlation_threshold": (
                "Applied to score-based methods; Exact Matching remains an "
                "exact URL/canonical-URL comparison."
            ),
            "temporal_half_life_days": (
                "Used only to calculate temporal compatibility from capture-time distance. "
                "With temporal_weight=0 it does not change any decision score."
            ),
            "temporal_weight": (
                "Applied only to the Temporal-aware baseline; the Proposed HDFR score "
                "in this pairwise benchmark is a separate identity/content/provenance formula."
            ),
            "evidence_confidence_threshold": "Recorded from the official config; not applied by EXP03.",
            "content_similarity_threshold": "Recorded from the official config; not applied by EXP03.",
        },
        "note": (
            "Ground-truth labels are used only for evaluation. "
            "No SQLite database or Algorithm 2 run is used. Current pair labels "
            "have no held-out train/test split."
        ),
    }
    (output / "exp03_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return metric_rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="EXP03: Dataset A pairwise entity-resolution evaluation"
    )
    parser.add_argument(
        "--snapshots",
        default="data/dataset_a/metadata/snapshots.csv",
    )
    parser.add_argument(
        "--labels",
        default="data/dataset_a/ground_truth/entity_match_labels.csv",
    )
    parser.add_argument("--out", default="results/exp03")
    parser.add_argument("--dataset-root")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--threshold", type=float)
    parser.add_argument("--half-life-days", type=float)
    parser.add_argument("--temporal-weight", type=float)

    parser.add_argument("--prepare-dataset-a", action="store_true")
    parser.add_argument("--entity-match-labels")
    parser.add_argument("--entity-labels")
    parser.add_argument(
        "--prepared-labels",
        default="data/dataset_a/labels/exp03_artifact_pair_labels.csv",
    )

    args = parser.parse_args()

    if args.prepare_dataset_a:
        if not args.entity_match_labels or not args.snapshots:
            parser.error(
                "--prepare-dataset-a requires --entity-match-labels "
                "and --snapshots"
            )
        result = prepare_dataset_a_labels(
            args.entity_match_labels,
            args.entity_labels,
            args.snapshots,
            args.prepared_labels,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        result = run(
            snapshots_csv=args.snapshots,
            labels_csv=args.labels,
            output_dir=args.out,
            threshold=args.threshold,
            half_life_days=args.half_life_days,
            temporal_weight=args.temporal_weight,
            dataset_root=args.dataset_root,
            config_path=args.config,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
