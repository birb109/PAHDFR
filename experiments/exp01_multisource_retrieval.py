"""
EXP01 — Multi-Source Historical Evidence Retrieval (RQ1).

Runs three controlled configurations over the SAME target URLs and date ranges:
  1) wayback_only
  2) common_crawl_only
  3) proposed_multi_source

Requires live access to Wayback CDX and Common Crawl. Each configuration uses
an isolated SQLite database/artifact directory to prevent cross-run contamination.
"""
from __future__ import annotations
import argparse, csv, json, hashlib, platform, time, uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from urllib.parse import urlparse

from src.hdfr.collection.algorithm.algorithm1 import HistoricalArtifactCollector

CONFIGS = {
    "wayback_only": ["wayback"],
    "common_crawl_only": ["common_crawl"],
    "proposed_multi_source": ["wayback", "common_crawl"],
}

def read_targets(path: Path):
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows or "target_url" not in rows[0]:
        raise ValueError("Targets CSV must contain target_url and at least one row.")
    seen, out = set(), []
    for row in rows:
        url = (row.get("target_url") or "").strip()
        if not url:
            continue
        if url not in seen:
            seen.add(url)
            out.append({
                "target_url": url,
                "from_date": (row.get("from_date") or "").strip(),
                "to_date": (row.get("to_date") or "").strip(),
            })
    if not out:
        raise ValueError("No non-empty target_url values found.")
    return out

def canonical_key(a):
    # One logical capture is identified by URL + capture timestamp + payload hash.
    return (
        str(a.get("source_uri") or "").strip().casefold().rstrip("/"),
        str(a.get("capture_time") or "").strip(),
        str(a.get("content_hash") or "").strip().casefold(),
    )

def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--targets", required=False, default=None, help="CSV: target_url[,from_date,to_date] (required for live mode)")
    p.add_argument("--output-dir", default="results/exp01")
    p.add_argument("--max-snapshots", type=int, default=100)
    p.add_argument("--common-crawl-index", default="all",
                   help="'all' uses Algorithm 1's configured index discovery; otherwise a specific CC index")
    p.add_argument("--timeout", type=int, default=8, help="HTTP timeout in seconds per request")
    p.add_argument("--retries", type=int, default=2, help="Bounded retries for transient archive errors")
    p.add_argument("--retry-wait", type=float, default=1.0, help="Initial retry backoff in seconds")
    p.add_argument("--crawl-site", action="store_true")
    p.add_argument(
        "--manifest",
        default=None,
        help="Analyze an existing Dataset B snapshots.csv without live archive requests."
    )
    args = p.parse_args()
    if args.max_snapshots < 1:
        p.error("--max-snapshots must be >= 1")
    if args.timeout < 1 or args.retries < 1 or args.retry_wait < 0:
        p.error("--timeout and --retries must be >= 1; --retry-wait must be >= 0")
    targets = read_targets(Path(args.targets)) if args.targets else []
    if not args.manifest and not targets:
        p.error("--targets is required when --manifest is not provided")
    out = Path(args.output_dir); out.mkdir(parents=True, exist_ok=True)
    run_rows, artifact_rows, error_rows = [], [], []
    experiment_run_id = str(uuid.uuid4())
    experiment_started = datetime.now(timezone.utc).isoformat()


    if args.manifest:
        manifest_path = Path(args.manifest)
        if not manifest_path.is_absolute():
            manifest_path = ROOT / manifest_path
        if not manifest_path.exists():
            raise FileNotFoundError(f"Manifest not found: {manifest_path}")

        with manifest_path.open(newline="", encoding="utf-8-sig") as f:
            manifest_rows = list(csv.DictReader(f))

        if not manifest_rows:
            raise ValueError("Dataset B manifest is empty.")

        for config, sources in CONFIGS.items():
            selected_rows = []
            payload_ok = 0

            for raw in manifest_rows:
                source_value = str(
                    raw.get("archive_source") or raw.get("source") or ""
                ).strip().casefold().replace("-", "_").replace(" ", "_")

                if "wayback" in source_value:
                    source = "wayback"
                elif "common_crawl" in source_value or "commoncrawl" in source_value:
                    source = "common_crawl"
                else:
                    continue

                if source not in sources:
                    continue

                artifact = dict(raw)
                artifact["source"] = source
                artifact["configuration"] = config

                payload_value = (
                    str(raw.get("html_path") or "").strip()
                    or str(raw.get("source_payload_path") or "").strip()
                )

                payload_exists = False
                resolved_payload = None
                if payload_value:
                    candidate = Path(payload_value)
                    if not candidate.is_absolute():
                        candidate = manifest_path.parent.parent / candidate
                    resolved_payload = candidate
                    payload_exists = candidate.is_file()

                artifact["payload_available"] = payload_exists
                artifact["payload_checked_path"] = (
                    str(resolved_payload) if resolved_payload else ""
                )
                selected_rows.append(artifact)

                if payload_exists:
                    payload_ok += 1
                else:
                    error_rows.append({
                        "configuration": config,
                        "target_url": raw.get("source_uri", ""),
                        "source": source,
                        "archive_uri": raw.get("archive_uri", ""),
                        "error_type": "manifest_payload_missing",
                        "error": "Payload file not found using html_path/source_payload_path",
                    })

            artifact_rows.extend(selected_rows)

            source_urls = {
                str(a.get("source_uri") or "").strip()
                for a in selected_rows
                if str(a.get("source_uri") or "").strip()
            }

            run_rows.append({
                "experiment_run_id": experiment_run_id,
                "configuration": config,
                "target_url": "DATASET_B_MANIFEST",
                "target_count": len(targets),
                "sources": ";".join(sources),
                "started_at": "",
                "finished_at": "",
                "discovered_count": len(selected_rows),
                "selected_count": len(selected_rows),
                "collected_count": payload_ok,
                "failed_count": len(selected_rows) - payload_ok,
                "discovery_error_count": 0,
                "retrieval_error_count": len(selected_rows) - payload_ok,
                "storage_error_count": 0,
                "run_status": "manifest_analysis",
            })

    else:
        for config, sources in CONFIGS.items():
            # Isolated persistence per configuration.
            run_root = out / "runs" / config
            db_path = run_root / "hdfr.db"
            artifact_root = run_root / "artifacts"
            run_root.mkdir(parents=True, exist_ok=True)
            collector = HistoricalArtifactCollector(
                storage_dir=str(artifact_root),
                database_path=str(db_path),
                timeout=args.timeout,
                max_retries=args.retries,
                retry_wait=args.retry_wait,
            )
            for target in targets:
                kwargs = dict(
                    target_url=target["target_url"],
                    sources=sources,
                    from_date=target["from_date"] or None,
                    to_date=target["to_date"] or None,
                    crawl_site=args.crawl_site,
                    max_snapshots=args.max_snapshots,
                )
                if args.common_crawl_index != "all":
                    kwargs["common_crawl_index"] = args.common_crawl_index
                    kwargs["common_crawl_all_indexes"] = False
                else:
                    kwargs["common_crawl_all_indexes"] = True
                started = datetime.now(timezone.utc).isoformat()
                target_timer = time.perf_counter()
                try:
                    result = collector.run(**kwargs)
                    errors = result.get("errors", [])
                    run_rows.append({
                        "experiment_run_id": experiment_run_id,
                        "configuration": config, "target_url": target["target_url"],
                        "sources": ";".join(sources), "started_at": result.get("started_at", started),
                        "elapsed_seconds": round(time.perf_counter() - target_timer, 4),
                        "finished_at": result.get("finished_at"),
                        "discovered_count": result.get("discovered_count", 0),
                        "selected_count": result.get("selected_count", 0),
                        "collected_count": result.get("collected_count", 0),
                        "failed_count": result.get("failed_count", 0),
                        "discovery_error_count": result.get("discovery_error_count", 0),
                        "retrieval_error_count": result.get("retrieval_error_count", 0),
                        "storage_error_count": result.get("storage_error_count", 0),
                        "run_status": "completed_with_errors" if errors else "completed",
                    })
                    for a in result.get("artifacts", []):
                        row = dict(a)
                        row["configuration"] = config
                        row["experiment_run_id"] = experiment_run_id
                        artifact_rows.append(row)
                    # Keep error detail as a separate auditable output.
                    for e in errors:
                        er = dict(e); er.update(configuration=config, target_url=target["target_url"])
                        error_rows.append(er)
                except Exception as exc:
                    run_rows.append({
                        "experiment_run_id": experiment_run_id,
                        "configuration": config, "target_url": target["target_url"],
                        "sources": ";".join(sources), "started_at": started,
                        "elapsed_seconds": round(time.perf_counter() - target_timer, 4),
                        "run_status": "error", "error": repr(exc),
                    })

    summaries, key_sets = [], {}
    for config in CONFIGS:
        runs = [r for r in run_rows if r["configuration"] == config]
        arts = [a for a in artifact_rows if a["configuration"] == config]
        keys = [canonical_key(a) for a in arts]
        unique = set(keys)
        key_sets[config] = unique
        discovered = sum(int(r.get("discovered_count", 0) or 0) for r in runs)
        selected = sum(int(r.get("selected_count", 0) or 0) for r in runs)
        collected = sum(int(r.get("collected_count", 0) or 0) for r in runs)
        source_counts = Counter(str(a.get("source") or "unknown").casefold() for a in arts)
        summaries.append({
            "configuration": config, "targets": sum(int(r.get("target_count", 1) or 1) for r in runs),
            "discovered_captures": discovered, "selected_for_retrieval": selected,
            "retrieved_artifact_records": len(arts),
            "retrieval_successful": collected,
            "payload_available_records": collected if args.manifest else None,
            "payload_availability_rate": (
                collected / selected if args.manifest and selected else None
            ),
            "retrieval_success_rate": None if args.manifest else (collected / selected if selected else None),
            "unique_retrieved_artifacts": len(unique),
            "duplicate_records": len(arts) - len(unique),
            "duplicate_rate": (len(arts)-len(unique))/len(arts) if arts else None,
            "wayback_records": source_counts.get("wayback", 0),
            "common_crawl_records": source_counts.get("common_crawl", 0),
            "retrieval_recall": None,
            "retrieval_recall_note": "not computed: no verified exhaustive ground-truth denominator",
        })

    wb, cc, multi = (key_sets["wayback_only"], key_sets["common_crawl_only"],
                     key_sets["proposed_multi_source"])
    incremental = {
        "wayback_only_unique": len(wb),
        "common_crawl_only_unique": len(cc),
        "proposed_multi_source_unique": len(multi),
        "multi_not_in_wayback_only": len(multi - wb),
        "multi_not_in_common_crawl_only": len(multi - cc),
        "multi_intersection_wayback": len(multi & wb),
        "multi_intersection_common_crawl": len(multi & cc),
    }
    year_counts = Counter()
    for a in artifact_rows:
        ts = str(a.get("capture_time") or "")
        year = ts[:4] if len(ts) >= 4 and ts[:4].isdigit() else "unknown"
        year_counts[(a["configuration"], str(a.get("source") or "unknown"), year)] += 1
    years = [{"configuration":k[0],"source":k[1],"capture_year":k[2],"artifact_count":v}
             for k,v in sorted(year_counts.items())]
    write_csv(out/"run_level.csv", run_rows)
    write_csv(out/"retrieved_artifacts.csv", artifact_rows)
    write_csv(out/"summary.csv", summaries)
    write_csv(out/"capture_year_distribution.csv", years)
    write_csv(out/"errors.csv", error_rows)
    report = {
        "experiment":"EXP01", "rq":"RQ1",
        "experiment_run_id": experiment_run_id,
        "experiment_started_at": experiment_started,
        "analysis_mode":"manifest" if args.manifest else "live",
        "manifest_path":str(manifest_path) if args.manifest else None,
        "created_at":datetime.now(timezone.utc).isoformat(),
        "configurations":CONFIGS, "target_count":len(targets),
        "max_snapshots_per_target_configuration":args.max_snapshots,
        "common_crawl_index_argument": args.common_crawl_index,
        "common_crawl_index_policy": "catalog_recent_indexes" if args.common_crawl_index == "all" else "single_explicit_index",
        "crawl_site": args.crawl_site,
        "http_timeout_seconds": args.timeout,
        "max_retries": args.retries,
        "retry_initial_wait_seconds": args.retry_wait,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "targets_sha256": hashlib.sha256(Path(args.manifest if args.manifest else args.targets).read_bytes()).hexdigest(),
        "unique_artifact_key":["source_uri","capture_time","content_hash"],
        "retrieval_success_rate":"collected_count / selected_count",
        "retrieval_recall":"not computed without verified exhaustive ground-truth denominator",
        "incremental_value":incremental,
        "limitations":[
            "The three configurations are separate live archive queries; provider state may change between runs.",
            "Run all configurations close together in time and retain the run-level timestamps.",
            "A Common Crawl index selection is part of the experimental configuration; report it exactly.",
            "Unique artifact counts use source URL, capture timestamp, and payload hash.",
            "Incremental sets compare artifact keys; they do not estimate unobserved archive coverage.",
            "Manifest mode is a retrospective analysis of existing Dataset B records, not a new live retrieval run.",
            "Manifest payload availability is checked locally using html_path or source_payload_path.",
            "Live retrieval uses bounded retries and records elapsed time per target; transient provider failures remain explicit errors.",
            "A new experiment_run_id identifies all outputs from one invocation; preserve protocol.json with the CSV files."
        ]
    }
    (out/"protocol.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"output_dir":str(out),"summary":summaries,"incremental_value":incremental},
                     indent=2,ensure_ascii=False))

if __name__ == "__main__":
    main()
