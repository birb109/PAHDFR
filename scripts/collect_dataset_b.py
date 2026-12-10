"""Collect Dataset B snapshots from the public Wayback Machine and Common Crawl indexes.

The collector preserves only publicly accessible HTML captures. Ground-truth labels are
never inferred from archive metadata; annotation templates remain pending until reviewed.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"
RAW_DIR = DATASET_DIR / "raw"
METADATA_DIR = DATASET_DIR / "metadata"
GROUND_TRUTH_DIR = DATASET_DIR / "ground_truth"
ENTITIES_FILE = GROUND_TRUTH_DIR / "entities.csv"
SNAPSHOTS_FILE = METADATA_DIR / "snapshots.csv"
WAYBACK_MANIFEST = METADATA_DIR / "wayback_cdx_raw.jsonl"
CC_MANIFEST = METADATA_DIR / "commoncrawl_index_raw.jsonl"
USER_AGENT = "HDFR-DatasetB-Research/1.0 (public archival research; respectful rate limiting)"
SNAPSHOT_FIELDS = [
    "artifact_id", "source_uri", "archive_uri", "source_name", "archive_source",
    "capture_time", "publication_time", "event_time", "collection_time",
    "html_path", "content_hash", "archive_digest", "index_name",
    "warc_filename", "warc_offset", "warc_length", "warc_record_id",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def append_jsonl(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(value, ensure_ascii=False) + "\n")


def http_get(url: str, *, headers: dict[str, str] | None = None, timeout: int = 45) -> tuple[bytes, dict[str, str]]:
    request_headers = {"User-Agent": USER_AGENT, **(headers or {})}
    request = Request(url, headers=request_headers)
    with urlopen(request, timeout=timeout) as response:
        return response.read(), dict(response.headers.items())


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_capture_time(timestamp: str) -> str:
    try:
        return datetime.strptime(timestamp[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return ""


def evenly_sample(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Select deterministic samples spanning the sorted capture history."""
    rows = sorted(rows, key=lambda row: (row.get("timestamp", ""), row.get("original", row.get("url", ""))))
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (str(row.get("timestamp", "")), str(row.get("original", row.get("url", ""))))
        unique.setdefault(key, row)
    values = list(unique.values())
    if len(values) <= limit:
        return values
    if limit <= 1:
        return [values[-1]]
    indexes = [round(i * (len(values) - 1) / (limit - 1)) for i in range(limit)]
    return [values[index] for index in indexes]


def load_entities() -> list[dict[str, str]]:
    entities = read_csv(ENTITIES_FILE)
    for entity in entities:
        entity["domains"] = [d.strip() for d in entity["target_domains"].split(";") if d.strip()]
    return entities


def target_patterns(target: str) -> list[str]:
    """Return apex and wildcard patterns; allow path-scoped targets such as w3.org/TR/prov-o/."""
    target = target.strip()
    host, separator, path = target.partition("/")
    path = path.strip("/")
    suffix = f"/{path}/*" if separator else "/*"
    return [f"{host}{suffix}", f"*.{host}{suffix}"]


def query_wayback(pattern: str, start: str, end: str, delay: float) -> list[dict[str, Any]]:
    params = {
        "url": pattern,
        "output": "json",
        "fl": "timestamp,original,statuscode,mimetype,digest,length",
        "filter": ["statuscode:200", "mimetype:text/html"],
        "from": start,
        "to": end,
        "collapse": "digest",
    }
    # urllib encodes list-valued query params when passed as doseq=True.
    url = "https://web.archive.org/cdx/search/cdx?" + urlencode(params, doseq=True)
    payload, _ = http_get(url)
    text = payload.decode("utf-8", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    records: list[dict[str, Any]] = []
    if lines:
        try:
            header = json.loads(lines[0])
            for line in lines[1:]:
                values = json.loads(line)
                if isinstance(header, list) and isinstance(values, list):
                    records.append(dict(zip(header, values)))
        except (json.JSONDecodeError, TypeError):
            # Some CDX responses are JSON arrays per line without a header.
            for line in lines:
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        records.append(item)
                except json.JSONDecodeError:
                    continue
    append_jsonl(WAYBACK_MANIFEST, {
        "queried_at": utc_now(), "url_pattern": pattern, "query_url": url,
        "record_count": len(records), "records": records,
    })
    time.sleep(delay)
    return records


def get_commoncrawl_indexes(limit: int) -> list[dict[str, Any]]:
    payload, _ = http_get("https://index.commoncrawl.org/collinfo.json")
    indexes = json.loads(payload.decode("utf-8"))
    # The public index catalog is newest-first. Select evenly across the available
    # catalog so older observation windows are represented, not only recent crawls.
    if len(indexes) <= limit:
        return indexes
    positions = [round(i * (len(indexes) - 1) / max(1, limit - 1)) for i in range(limit)]
    return [indexes[i] for i in positions]


def query_commoncrawl(pattern: str, index: dict[str, Any], delay: float) -> list[dict[str, Any]]:
    index_id = str(index.get("id", ""))
    api = str(index.get("cdx-api", f"https://index.commoncrawl.org/{index_id}-index"))
    params = {
        "url": pattern,
        "output": "json",
        "filter": ["status:200", "mime:text/html"],
        "fl": "url,timestamp,filename,offset,length,digest,status,mime",
    }
    url = api + "?" + urlencode(params, doseq=True)
    payload, _ = http_get(url)
    records: list[dict[str, Any]] = []
    for line in payload.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            row["index_name"] = index_id
            records.append(row)
        except json.JSONDecodeError:
            continue
    append_jsonl(CC_MANIFEST, {
        "queried_at": utc_now(), "url_pattern": pattern, "index_name": index_id,
        "query_url": url, "record_count": len(records), "records": records,
    })
    time.sleep(delay)
    return records


class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.dates: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "meta":
            return
        values = {str(k).casefold(): (v or "") for k, v in attrs}
        key = (values.get("property") or values.get("name") or values.get("http-equiv")).casefold()
        if key in {"article:published_time", "datepublished", "dc.date", "date"}:
            value = values.get("content", "").strip()
            if value:
                self.dates.append(value)


def extract_publication_time(html_bytes: bytes) -> str:
    parser = _MetaParser()
    try:
        parser.feed(html_bytes.decode("utf-8", errors="replace"))
    except Exception:
        return ""
    for value in parser.dates:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat()
        except ValueError:
            continue
    return ""


def parse_http_date(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return ""


def extract_warc_payload(gzipped_record: bytes) -> tuple[bytes, str, str]:
    """Return the HTTP response body, WARC record ID, and Last-Modified value."""
    raw = gzip.decompress(gzipped_record)
    warc_id = ""
    header_end = raw.find(b"\r\n\r\n")
    if header_end < 0:
        return raw, warc_id, ""
    warc_header = raw[:header_end].decode("latin-1", errors="replace")
    match = re.search(r"(?im)^WARC-Record-ID:\s*(.+)$", warc_header)
    if match:
        warc_id = match.group(1).strip()
    remainder = raw[header_end + 4:]
    http_end = remainder.find(b"\r\n\r\n")
    if remainder.startswith(b"HTTP/") and http_end >= 0:
        http_headers = remainder[:http_end].decode("latin-1", errors="replace")
        body = remainder[http_end + 4:]
        last_modified_match = re.search(r"(?im)^Last-Modified:\s*(.+)$", http_headers)
        last_modified = parse_http_date(last_modified_match.group(1).strip()) if last_modified_match else ""
        if "transfer-encoding: chunked" in http_headers.casefold():
            body = decode_chunked(body)
        return body, warc_id, last_modified
    return remainder, warc_id, ""


def decode_chunked(data: bytes) -> bytes:
    output = bytearray()
    cursor = 0
    while cursor < len(data):
        end = data.find(b"\r\n", cursor)
        if end < 0:
            break
        try:
            size = int(data[cursor:end].split(b";", 1)[0], 16)
        except ValueError:
            break
        cursor = end + 2
        if size == 0:
            break
        output.extend(data[cursor:cursor + size])
        cursor += size + 2
    return bytes(output)


def fetch_wayback(record: dict[str, Any]) -> tuple[bytes, str]:
    timestamp = str(record["timestamp"])
    original = str(record["original"])
    url = f"https://web.archive.org/web/{timestamp}id_/{original}"
    return http_get(url)


def fetch_commoncrawl(record: dict[str, Any]) -> tuple[bytes, str, str]:
    filename = str(record["filename"])
    offset = int(record["offset"])
    length = int(record["length"])
    url = "https://data.commoncrawl.org/" + filename.lstrip("/")
    payload, _ = http_get(url, headers={"Range": f"bytes={offset}-{offset + length - 1}"}, timeout=90)
    body, record_id, last_modified = extract_warc_payload(payload)
    return body, record_id, last_modified


def write_artifact(entity_id: str, archive_code: str, sequence: int, record: dict[str, Any],
                   body: bytes, record_id: str = "", response_last_modified: str = "") -> dict[str, Any]:
    if not body or not body.strip():
        raise ValueError("Archive returned an empty response body")
    if b"<html" not in body[:4096].lower() and b"<!doctype html" not in body[:4096].lower():
        # Some valid HTML pages begin with comments or whitespace; accept if HTML markers occur early.
        if b"<" not in body[:4096]:
            raise ValueError("Retrieved payload does not look like HTML")
    artifact_id = f"{entity_id}_{archive_code}_{sequence:02d}"
    ext = ".html"
    relative = Path("raw") / entity_id / f"{artifact_id}{ext}"
    output = DATASET_DIR / relative
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    timestamp = str(record.get("timestamp", ""))
    original = str(record.get("original", record.get("url", "")))
    archive_source = "wayback_machine" if archive_code == "WB" else "common_crawl"
    if archive_code == "WB":
        archive_uri = f"https://web.archive.org/web/{timestamp}/{original}"
        warc_filename = ""
        warc_offset = ""
        warc_length = ""
        index_name = ""
        archive_digest = str(record.get("digest", ""))
    else:
        filename = str(record["filename"])
        offset = str(record["offset"])
        length = str(record["length"])
        archive_uri = f"https://data.commoncrawl.org/{filename}#offset={offset}&length={length}"
        warc_filename = filename
        warc_offset = offset
        warc_length = length
        index_name = str(record.get("index_name", ""))
        archive_digest = str(record.get("digest", ""))
    capture_time = parse_capture_time(timestamp)
    row = {
        "artifact_id": artifact_id,
        "source_uri": original,
        "archive_uri": archive_uri,
        "source_name": "Dataset B real-world archival case study",
        "archive_source": archive_source,
        "capture_time": capture_time,
        "publication_time": response_last_modified or extract_publication_time(body),
        "event_time": "",
        "collection_time": utc_now(),
        "html_path": relative.as_posix(),
        "content_hash": digest,
        "archive_digest": archive_digest,
        "index_name": index_name,
        "warc_filename": warc_filename,
        "warc_offset": warc_offset,
        "warc_length": warc_length,
    }
    return row


def collect(args: argparse.Namespace) -> int:
    for path in [RAW_DIR, METADATA_DIR, GROUND_TRUTH_DIR]:
        path.mkdir(parents=True, exist_ok=True)
    entities = load_entities()
    existing = read_csv(SNAPSHOTS_FILE) if SNAPSHOTS_FILE.exists() else []
    existing_ids = {row["artifact_id"] for row in existing}
    rows = list(existing)
    errors: list[dict[str, str]] = []
    indexes = get_commoncrawl_indexes(args.cc_index_limit) if args.commoncrawl_total > 0 else []
    wb_base, wb_extra = divmod(args.wayback_total, len(entities))
    cc_base, cc_extra = divmod(args.commoncrawl_total, len(entities))

    for entity_index, entity in enumerate(entities):
        wb_limit = wb_base + (1 if entity_index < wb_extra else 0)
        cc_limit = cc_base + (1 if entity_index < cc_extra else 0)
        entity_id = entity["entity_id"]
        start, end = entity["observation_start"], entity["observation_end"]
        wb_candidates: list[dict[str, Any]] = []
        cc_candidates: list[dict[str, Any]] = []
        for target in entity["domains"]:
            for pattern in target_patterns(target):
                if wb_limit > 0:
                    try:
                        wb_candidates.extend(query_wayback(pattern, start, end, args.delay))
                    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                        errors.append({"entity_id": entity_id, "archive": "wayback_machine", "url_pattern": pattern, "error": str(exc)})
                if cc_limit > 0:
                    for index in indexes:
                        try:
                            cc_candidates.extend(query_commoncrawl(pattern, index, args.delay))
                        except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                            errors.append({"entity_id": entity_id, "archive": "common_crawl", "url_pattern": pattern, "index": str(index.get("id", "")), "error": str(exc)})

        # Remove repeated captures before stratified sampling.
        wb_selected = evenly_sample(wb_candidates, wb_limit)
        cc_selected = evenly_sample(cc_candidates, cc_limit)
        print(f"{entity_id}: discovered Wayback={len(wb_candidates)}, CommonCrawl={len(cc_candidates)}; selected={len(wb_selected)+len(cc_selected)}")

        for archive_code, selected in [("WB", wb_selected), ("CC", cc_selected)]:
            for sequence, record in enumerate(selected, start=1):
                artifact_id = f"{entity_id}_{archive_code}_{sequence:02d}"
                if artifact_id in existing_ids:
                    continue
                try:
                    record_id = ""
                    response_last_modified = ""
                    if archive_code == "WB":
                        body, response_headers = fetch_wayback(record)
                        record["original"] = record.get("original", "")
                        response_last_modified = parse_http_date(
                            response_headers.get("X-Archive-Orig-Last-Modified", "")
                            or response_headers.get("Last-Modified", "")
                        )
                    else:
                        body, record_id, response_last_modified = fetch_commoncrawl(record)
                    row = write_artifact(
                        entity_id, archive_code, sequence, record, body, record_id,
                        response_last_modified,
                    )
                    row["warc_record_id"] = record_id
                    rows.append(row)
                    existing_ids.add(artifact_id)
                    print(f"  saved {artifact_id}")
                except (HTTPError, URLError, TimeoutError, ValueError, OSError, KeyError) as exc:
                    errors.append({"entity_id": entity_id, "archive": archive_code, "artifact_id": artifact_id, "error": str(exc)})
                    print(f"  failed {artifact_id}: {exc}")
                time.sleep(args.delay)

    rows.sort(key=lambda row: row["artifact_id"])
    write_csv(SNAPSHOTS_FILE, SNAPSHOT_FIELDS, rows)
    error_path = METADATA_DIR / "collection_errors.jsonl"
    if errors:
        for error in errors:
            append_jsonl(error_path, {"timestamp": utc_now(), **error})
    print("\nDataset B collection finished.")
    print(f"Artifacts recorded: {len(rows)}")
    print(f"Target artifacts: {args.wayback_total + args.commoncrawl_total}")
    print(f"Collection errors this run: {len(errors)}")
    print(f"Metadata: {SNAPSHOTS_FILE}")
    print("Ground-truth annotations are separate and must be manually verified.")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect real-world Dataset B snapshots from Wayback Machine and Common Crawl.")
    parser.add_argument("--wayback-total", type=int, default=135,
                        help="Target number of Wayback captures across all seven entities.")
    parser.add_argument("--commoncrawl-total", type=int, default=75,
                        help="Target number of Common Crawl captures across all seven entities.")
    parser.add_argument("--cc-index-limit", type=int, default=12)
    parser.add_argument("--delay", type=float, default=1.0, help="Delay in seconds between archive requests.")
    parser.add_argument("--commoncrawl-only", action="store_true")
    parser.add_argument("--wayback-only", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.commoncrawl_only:
        args.wayback_total = 0
    if args.wayback_only:
        args.commoncrawl_total = 0
    if args.wayback_total < 0 or args.commoncrawl_total < 0 or args.cc_index_limit < 1:
        raise SystemExit("Capture limits must be non-negative and cc-index-limit must be at least 1.")
    return collect(args)


if __name__ == "__main__":
    raise SystemExit(main())
