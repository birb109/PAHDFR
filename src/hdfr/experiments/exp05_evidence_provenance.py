from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path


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


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_payload(dataset_root, project_root, html_path):
    if not html_path:
        return None

    raw = Path(str(html_path))
    candidates = []

    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.extend([
            dataset_root / raw,
            project_root / "data" / "dataset_a" / raw,
            project_root / raw,
        ])

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    return None


def present(value):
    return bool(str(value or "").strip())


def run(dataset_root="data/dataset_a", output_dir="results/exp05"):
    project_root = Path(".").resolve()
    dataset = Path(dataset_root)

    if not dataset.is_absolute():
        dataset = project_root / dataset

    snapshots_path = dataset / "metadata" / "snapshots.csv"
    if not snapshots_path.exists():
        snapshots_path = dataset / "snapshots.csv"

    if not snapshots_path.exists():
        raise FileNotFoundError(f"Missing snapshots manifest: {snapshots_path}")

    snapshots = read_csv(snapshots_path)

    report = []

    for row in snapshots:
        payload = resolve_payload(
            dataset, project_root, row.get("html_path")
        )

        expected = str(row.get("content_hash") or "").strip().lower()
        actual = sha256_file(payload) if payload else ""

        if not payload:
            hash_status = "payload_missing"
        elif not expected:
            hash_status = "expected_hash_missing"
        elif actual == expected:
            hash_status = "match"
        else:
            hash_status = "mismatch"

        fields = {
            "source_uri": present(row.get("source_uri")),
            "archive_uri": present(row.get("archive_uri")),
            "capture_time": present(row.get("capture_time")),
            "publication_time": present(row.get("publication_time")),
            "event_time": present(row.get("event_time")),
            "content_hash": present(expected),
            "html_path": present(row.get("html_path")),
            "payload_exists": payload is not None,
        }

        provenance_complete = all([
            fields["source_uri"],
            fields["archive_uri"],
            fields["capture_time"],
            fields["html_path"],
            fields["payload_exists"],
        ])

        report.append({
            "artifact_id": row.get("artifact_id"),
            "source_name": row.get("source_name"),
            "source_uri_present": fields["source_uri"],
            "archive_uri_present": fields["archive_uri"],
            "capture_time_present": fields["capture_time"],
            "publication_time_present": fields["publication_time"],
            "event_time_present": fields["event_time"],
            "content_hash_present": fields["content_hash"],
            "html_path_present": fields["html_path"],
            "payload_exists": fields["payload_exists"],
            "payload_path": str(payload) if payload else "",
            "expected_sha256": expected,
            "actual_sha256": actual,
            "hash_status": hash_status,
            "provenance_complete": provenance_complete,
            "traceable": bool(
                fields["source_uri"] and fields["archive_uri"]
                and fields["html_path"] and fields["payload_exists"]
            ),
            "integrity_interpretation": (
                "Hash mismatch is an integrity discrepancy, "
                "not proof of tampering."
            ),
        })

    total = len(report)

    def count(predicate):
        return sum(1 for row in report if predicate(row))

    hash_bearing = count(lambda r: bool(r["expected_sha256"]))
    hash_matches = count(lambda r: r["hash_status"] == "match")
    hash_mismatches = count(lambda r: r["hash_status"] == "mismatch")
    payload_missing = count(lambda r: r["hash_status"] == "payload_missing")

    metrics = [
        {"metric": "artifacts_audited", "value": total},
        {"metric": "payloads_available", "value": count(lambda r: r["payload_exists"])},
        {"metric": "payloads_missing", "value": payload_missing},
        {"metric": "hash_coverage", "value": hash_bearing / total if total else "N/A"},
        {"metric": "hash_bearing_artifacts", "value": hash_bearing},
        {"metric": "hash_matches", "value": hash_matches},
        {"metric": "hash_match_rate_among_hash_bearing", "value": hash_matches / hash_bearing if hash_bearing else "N/A"},
        {"metric": "hash_mismatches", "value": hash_mismatches},
        {"metric": "hash_mismatch_rate_among_hash_bearing", "value": hash_mismatches / hash_bearing if hash_bearing else "N/A"},
        {"metric": "hash_not_verifiable", "value": count(lambda r: r["hash_status"] in {"payload_missing", "expected_hash_missing"})},
        {"metric": "source_uri_coverage", "value": count(lambda r: r["source_uri_present"]) / total if total else "N/A"},
        {"metric": "archive_uri_coverage", "value": count(lambda r: r["archive_uri_present"]) / total if total else "N/A"},
        {"metric": "capture_time_coverage", "value": count(lambda r: r["capture_time_present"]) / total if total else "N/A"},
        {"metric": "publication_time_coverage", "value": count(lambda r: r["publication_time_present"]) / total if total else "N/A"},
        {"metric": "event_time_coverage", "value": count(lambda r: r["event_time_present"]) / total if total else "N/A"},
        {"metric": "provenance_completeness_rate", "value": count(lambda r: r["provenance_complete"]) / total if total else "N/A"},
        {"metric": "traceability_rate", "value": count(lambda r: r["traceable"]) / total if total else "N/A"},
    ]

    out = Path(output_dir)
    if not out.is_absolute():
        out = project_root / out

    write_csv(out / "exp05_artifact_audit.csv", report)
    write_csv(out / "exp05_metrics.csv", metrics)

    summary = {
        "dataset": str(dataset),
        "artifacts_audited": total,
        "hash_bearing_artifacts": hash_bearing,
        "hash_matches": hash_matches,
        "hash_mismatches": hash_mismatches,
        "payloads_missing": payload_missing,
        "metrics": metrics,
        "interpretation": (
            "SHA-256 equality verifies byte-level consistency between "
            "the manifest hash and the local payload. A mismatch indicates "
            "an integrity discrepancy and does not independently establish "
            "malicious tampering. Missing event_time is reported as missing; "
            "it is not replaced by capture_time."
        ),
    }

    (out / "exp05_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-root", default="data/dataset_a")
    parser.add_argument("--out", default="results/exp05")
    args = parser.parse_args()
    run(args.dataset_root, args.out)
