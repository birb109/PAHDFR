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
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead, RemoteDisconnected
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "dataset_b"
RAW_DIR = DATASET_DIR / "raw"
METADATA_DIR = DATASET_DIR / "metadata"
GROUND_TRUTH_DIR = DATASET_DIR / "ground_truth"
ENTITIES_FILE = GROUND_TRUTH_DIR / "entities.csv"
PROPOSED_CASE_STUDIES_FILE = METADATA_DIR / "proposed_case_studies.csv"
SNAPSHOTS_FILE = METADATA_DIR / "snapshots.csv"
WAYBACK_MANIFEST = METADATA_DIR / "wayback_cdx_raw.jsonl"
CC_MANIFEST = METADATA_DIR / "commoncrawl_index_raw.jsonl"
TRANSFORMATION_HISTORY = METADATA_DIR / "payload_transformations.jsonl"
COLLECTION_RUNS_LOG = METADATA_DIR / "collection_runs.jsonl"
COLLECTION_SUMMARY = METADATA_DIR / "collection_summary.json"
USER_AGENT = "HDFR-DatasetB-Research/1.0 (public archival research; respectful rate limiting)"
CC_ONLINE_ENABLED = True
WAYBACK_ONLINE_ENABLED = True
SNAPSHOT_FIELDS = [
    "artifact_id", "source_uri", "archive_uri", "source_name", "archive_source",
    "capture_time", "publication_time", "event_time", "collection_time",
    "html_path", "content_hash", "archive_digest", "index_name",
    "warc_filename", "warc_offset", "warc_length", "warc_record_id",
    "source_payload_path", "source_payload_hash", "source_payload_format",
    "content_hash_scope", "source_last_modified_time",
    "publication_time_candidate", "publication_time_source",
    "publication_time_status",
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


def http_get(url: str, *, headers: dict[str, str] | None = None, timeout: int = 20,) -> tuple[bytes, dict[str, str]]:
    request_headers = {"User-Agent": USER_AGENT, **(headers or {})}
    request = Request(url, headers=request_headers)
    for attempt in range(2):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read(), dict(response.headers.items())
        except HTTPError:
            raise
        except (IncompleteRead, RemoteDisconnected, URLError, TimeoutError, OSError,) as exc:
            if attempt == 1:
                raise
            print(f"  Connection interrupted. Retry 1/1 " f"after 3s: {exc}", flush=True,)
            time.sleep(3)
    raise RuntimeError("HTTP request failed after retries.")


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


def load_entities() -> list[dict[str, Any]]:
    entities = read_csv(ENTITIES_FILE)
    if not PROPOSED_CASE_STUDIES_FILE.is_file():
        raise FileNotFoundError(
            "Dataset B scope file is missing: "
            f"{PROPOSED_CASE_STUDIES_FILE}"
        )
    pending_proposals = {
        row.get("entity_id", "").strip()
        for row in read_csv(PROPOSED_CASE_STUDIES_FILE)
        if row.get("archive_status", "").strip() == "pending_archive_collection"
    }
    entities = [
        entity for entity in entities
        if entity.get("entity_id", "").strip() not in pending_proposals
    ]
    for entity in entities:
        entity["domains"] = [d.strip() for d in entity["target_domains"].split(";") if d.strip()]
        entity["wayback_enabled"] = (
            entity.get("wayback_enabled", "true").strip().casefold() == "true"
        )
        entity["commoncrawl_enabled"] = (
            entity.get("commoncrawl_enabled", "true").strip().casefold() == "true"
        )
    return entities


def target_patterns(target: str, include_host_variants: bool = True) -> list[str]:
    """Generate archive search patterns for apex, www and subdomains."""
    target = target.strip()
    host, separator, path = target.partition("/")
    path = path.strip("/")

    if separator and path:
        suffix = f"/{path}/*"
    else:
        suffix = "/*"

    patterns = [f"{host}{suffix}"]
    if include_host_variants:
        patterns.extend([
            f"www.{host}{suffix}",
            f"*.{host}{suffix}",
        ])

    return list(dict.fromkeys(patterns))


def query_wayback(
    pattern: str,
    start: str,
    end: str,
    delay: float
) -> list[dict[str, Any]]:
    """Query Wayback CDX in smaller time windows to avoid timeouts."""
    global WAYBACK_ONLINE_ENABLED
    all_records: list[dict[str, Any]] = []
    start_year = int(start[:4])
    end_year = int(end[:4])

    for year_start in range(start_year, end_year + 1, 2):
        if not WAYBACK_ONLINE_ENABLED:
            break
        year_end = min(year_start + 1, end_year)

        params = {
            "url": pattern,
            "output": "json",
            "fl": "timestamp,original,statuscode,mimetype,digest,length",
            "filter": ["statuscode:200", "mimetype:text/html"],
            "from": str(year_start),
            "to": str(year_end),
            "collapse": "digest",
        }

        url = "https://web.archive.org/cdx/search/cdx?" + urlencode(
            params, doseq=True
        )

        try:
            payload, _ = http_get(url, timeout=45)
            text = payload.decode("utf-8", errors="replace").strip()

            if text:
                data = json.loads(text)

                if isinstance(data, list) and data:
                    header = data[0]

                    if isinstance(header, list):
                        for values in data[1:]:
                            if isinstance(values, list):
                                all_records.append(dict(zip(header, values)))

                    elif isinstance(header, dict):
                        all_records.extend(
                            item for item in data if isinstance(item, dict)
                        )

            print(
                f"  [WAYBACK] {pattern} {year_start}-{year_end}: "
                f"{len(all_records)} cumulative records",
                flush=True,
            )

        except HTTPError as exc:
            if exc.code in {429, 503}:
                WAYBACK_ONLINE_ENABLED = False
            raise
            print(
                f"  [WAYBACK ERROR] {pattern} "
                f"{year_start}-{year_end}: {exc}",
                flush=True,
            )
        except (
            URLError, TimeoutError,
            IncompleteRead, RemoteDisconnected,
            ValueError, json.JSONDecodeError
        ) as exc:
            print(
                f"  [WAYBACK ERROR] {pattern} "
                f"{year_start}-{year_end}: {exc}",
                flush=True,
            )
        time.sleep(delay)
    unique = {}
    for record in all_records:
        key = (
            record.get("timestamp"),
            record.get("original"),
            record.get("digest"),
        )
        unique[key] = record
    records = list(unique.values())
    append_jsonl(WAYBACK_MANIFEST, {
        "queried_at": utc_now(),
        "url_pattern": pattern,
        "query_url": "CDX queried in two-year windows",
        "record_count": len(records),
        "records": records,
    })
    return records


def get_commoncrawl_indexes(limit: int) -> list[dict[str, Any]]:
    """Load cached indexes first; disable online access if catalog is unreachable."""
    global CC_ONLINE_ENABLED
    cached_indexes = []
    seen = set()
    if CC_MANIFEST.exists():
        with CC_MANIFEST.open("r", encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                index_id = str(item.get("index_name", "")).strip()
                if index_id and index_id not in seen:
                    seen.add(index_id)
                    cached_indexes.append({
                        "id": index_id,
                        "cdx-api": (
                            f"https://index.commoncrawl.org/"
                            f"{index_id}-index"
                        ),
                    })
    online_indexes = []
    try:
        payload, _ = http_get(
            "https://index.commoncrawl.org/collinfo.json"
        )
        online_indexes = json.loads(payload.decode("utf-8"))
    except (HTTPError,URLError, TimeoutError, IncompleteRead, RemoteDisconnected, OSError, json.JSONDecodeError,) as exc:
        CC_ONLINE_ENABLED = False
        print(
            f"  Common Crawl catalog unavailable. "
            f"Using cached indexes only: {exc}",
            flush=True,)
    indexes = list(cached_indexes)
    for index in online_indexes:
        index_id = str(index.get("id", "")).strip()
        if index_id and index_id not in seen:
            seen.add(index_id)
            indexes.append(index)
    if not indexes:
        raise RuntimeError("No Common Crawl indexes available in cache or online catalog.")
    selected_limit = max(1, limit)
    if len(cached_indexes) > selected_limit:
        positions = [
            round(i * (len(cached_indexes) - 1) / max(1, selected_limit - 1))
            for i in range(selected_limit)
        ]
        indexes = [cached_indexes[i] for i in positions]
    else:
        indexes = indexes[:selected_limit]
    print(
        f"  Common Crawl indexes selected: {len(indexes)} "
        f"(cached indexes available: {len(cached_indexes)}); "
        f"online enabled: {CC_ONLINE_ENABLED}",
        flush=True,
    )
    return indexes


def query_commoncrawl(pattern: str, index: dict[str, Any], delay: float, start: str, end: str,) -> list[dict[str, Any]]:
    """Reuse cached CDX records and stop repeated requests when offline."""
    global CC_ONLINE_ENABLED
    index_id = str(index.get("id", "")).strip()
    start_year = int(str(start)[:4])
    end_year = int(str(end)[:4])
    records: list[dict[str, Any]] = []
    # 1. Read matching records from cache.
    if CC_MANIFEST.exists():
        with CC_MANIFEST.open("r", encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (item.get("url_pattern") != pattern or str(item.get("index_name", "")).strip() != index_id):
                    continue
                for record in item.get("records", []):
                    timestamp = str(record.get("timestamp", ""))
                    if len(timestamp) < 4 or not timestamp[:4].isdigit():
                        continue
                    year = int(timestamp[:4])
                    if not start_year <= year <= end_year:
                        continue
                    if (str(record.get("status", "")) != "200" or record.get("mime") != "text/html"):
                        continue
                    if not all(record.get(field) for field in ("url", "filename", "offset", "length")):
                        continue
                    row = dict(record)
                    row["index_name"] = index_id
                    records.append(row)
    # 2. Remove duplicates.
    unique_records = {}
    for record in records:
        key = (
            str(record.get("timestamp", "")),
            str(record.get("url", "")),
            str(record.get("filename", "")),
            str(record.get("offset", "")),
        )
        unique_records[key] = record
    records = list(unique_records.values())
    # 3. Return cached records.
    if records:
        print(
            f"  [CACHE] {pattern} | {index_id}: "
            f"{len(records)} records",
            flush=True,
        )
        return records
    # 4. Do not repeatedly query an unreachable service.
    if not CC_ONLINE_ENABLED:
        return []
    api = str(
        index.get(
            "cdx-api",
            f"https://index.commoncrawl.org/{index_id}-index",
        )
    )
    params = {
        "url": pattern,
        "output": "json",
        "filter": ["status:200", "mime:text/html"],
        "fl": "url,timestamp,filename,offset,length,digest,status,mime",
        "from": str(start_year),
        "to": str(end_year),
    }
    url = api + "?" + urlencode(params, doseq=True)
    try:
        payload, _ = http_get(url)
    except (URLError, TimeoutError, IncompleteRead, RemoteDisconnected,):
        CC_ONLINE_ENABLED = False
        raise
    for line in payload.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        timestamp = str(row.get("timestamp", ""))
        if len(timestamp) < 4 or not timestamp[:4].isdigit():
            continue
        year = int(timestamp[:4])
        if not start_year <= year <= end_year:
            continue
        if (str(row.get("status", "")) != "200" or row.get("mime") != "text/html"):
            continue
        if not all(row.get(field) for field in ("url", "filename", "offset", "length")):
            continue
        row["index_name"] = index_id
        records.append(row)
    append_jsonl(CC_MANIFEST, {
        "queried_at": utc_now(),
        "url_pattern": pattern,
        "index_name": index_id,
        "query_url": url,
        "record_count": len(records),
        "records": records,
    })
    time.sleep(delay)
    print(f"  [ONLINE] {pattern} | {index_id}: " f"{len(records)} records", flush=True,)
    return records


class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.dates: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "meta":
            return
        values = {str(k).casefold(): (v or "") for k, v in attrs}
        key = (
            values.get("property")
            or values.get("name")
            or values.get("http-equiv")
            or values.get("itemprop")
            or ""
        ).casefold()
        if key in {"article:published_time", "datepublished", "dc.date", "date"}:
            value = values.get("content", "").strip()
            if value:
                self.dates.append((f"meta:{key}", value))


_MONTHS = {
    "january": 1, "janvier": 1, "enero": 1,
    "february": 2, "février": 2, "febrero": 2,
    "march": 3, "mars": 3, "marzo": 3,
    "april": 4, "avril": 4, "abril": 4,
    "may": 5, "mai": 5, "mayo": 5,
    "june": 6, "juin": 6, "junio": 6,
    "july": 7, "juillet": 7, "julio": 7,
    "august": 8, "août": 8, "agosto": 8,
    "september": 9, "septembre": 9, "septiembre": 9,
    "october": 10, "octobre": 10, "octubre": 10,
    "november": 11, "novembre": 11, "noviembre": 11,
    "december": 12, "décembre": 12, "diciembre": 12,
}


def _normalize_publication_date(value: str) -> str:
    value = value.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])", value):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return ""
    else:
        french = re.fullmatch(r"(\d{1,2})\s+([a-zéû]+)\s+(\d{4})", value, re.I)
        spanish = re.fullmatch(
            r"(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})", value, re.I
        )
        match = french or spanish
        if not match:
            return ""
        day, month_name, year = match.groups()
        month = _MONTHS.get(month_name.casefold())
        if month is None:
            return ""
        try:
            parsed = datetime(int(year), month, int(day), tzinfo=timezone.utc)
        except ValueError:
            return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def extract_publication_time_metadata(html_bytes: bytes) -> tuple[str, str, str]:
    parser = _MetaParser()
    parser.feed(html_bytes.decode("utf-8", errors="replace"))
    for source, raw_value in parser.dates:
        normalized = _normalize_publication_date(raw_value)
        if normalized:
            return normalized, source, raw_value
    return "", "", ""


def extract_publication_time(html_bytes: bytes) -> str:
    return extract_publication_time_metadata(html_bytes)[0]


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
    """Extract a non-empty HTTP response body from a WARC record."""
    raw = gzip.decompress(gzipped_record)
    warc_id = ""
    header_end = raw.find(b"\r\n\r\n")
    if header_end < 0:
        return b"", warc_id, ""
    warc_header = raw[:header_end].decode(
        "latin-1",
        errors="replace",
    )
    match = re.search(
        r"(?im)^WARC-Record-ID:\s*(.+)$",
        warc_header,
    )
    if match:
        warc_id = match.group(1).strip()
    record_type = re.search(
        r"(?im)^WARC-Type:\s*(.+)$",
        warc_header,
    )
    if record_type and record_type.group(1).strip().lower() != "response":
        return b"", warc_id, ""
    remainder = raw[header_end + 4:]
    http_end = remainder.find(b"\r\n\r\n")
    if not remainder.startswith(b"HTTP/") or http_end < 0:
        return b"", warc_id, ""
    http_headers = remainder[:http_end].decode(
        "latin-1",
        errors="replace",
    )
    status_match = re.match(r"HTTP/\S+\s+(\d+)", http_headers)
    if not status_match or status_match.group(1) != "200":
        return b"", warc_id, ""
    body = remainder[http_end + 4:]
    last_modified_match = re.search(
        r"(?im)^Last-Modified:\s*(.+)$",
        http_headers,
    )
    last_modified = (
        parse_http_date(last_modified_match.group(1).strip())
        if last_modified_match
        else ""
    )
    # Common Crawl may use X-Crawler-Transfer-Encoding,
    # while the archived body is already de-chunked.
    transfer_encoding = re.search(
        r"(?im)^(?:X-Crawler-Transfer-Encoding|Transfer-Encoding):\s*(.+)$",
        http_headers,
    )
    if transfer_encoding:
        encoding = transfer_encoding.group(1).strip().lower()
        if encoding == "chunked":
            # Only decode when the body actually starts with a chunk-size line.
            first_line = body.split(b"\r\n", 1)[0].split(b";", 1)[0]
            if re.fullmatch(rb"[0-9a-fA-F]+", first_line):
                body = decode_chunked(body)
    return body, warc_id, last_modified


def extract_arc_payload(gzipped_record: bytes) -> tuple[bytes, str]:
    """Extract the HTTP body from a legacy Common Crawl ARC gzip record."""
    raw = gzip.decompress(gzipped_record)
    header_end = raw.find(b"\n")
    if header_end < 0:
        raise ValueError("Malformed ARC record: missing ARC header line")
    arc_header = raw[:header_end].decode("latin-1", errors="replace").strip()
    fields = arc_header.split()
    if len(fields) < 5:
        raise ValueError("Malformed ARC record: incomplete ARC header")
    try:
        record_length = int(fields[-1])
    except ValueError as exc:
        raise ValueError("Malformed ARC record: invalid payload length") from exc
    record_payload = raw[header_end + 1:header_end + 1 + record_length]
    if len(record_payload) != record_length:
        raise ValueError("Malformed ARC record: truncated archived response")
    http_end = record_payload.find(b"\r\n\r\n")
    if not record_payload.startswith(b"HTTP/") or http_end < 0:
        raise ValueError("Malformed ARC record: missing HTTP response")
    http_headers = record_payload[:http_end].decode(
        "latin-1",
        errors="replace",
    )
    status_match = re.match(r"HTTP/\S+\s+(\d+)", http_headers)
    if not status_match or status_match.group(1) != "200":
        raise ValueError("ARC record is not an HTTP 200 response")
    last_modified_match = re.search(
        r"(?im)^Last-Modified:\s*(.+)$",
        http_headers,
    )
    last_modified = (
        parse_http_date(last_modified_match.group(1).strip())
        if last_modified_match
        else ""
    )
    body = record_payload[http_end + 4:]
    transfer_encoding = re.search(
        r"(?im)^(?:X-Crawler-Transfer-Encoding|Transfer-Encoding):\s*(.+)$",
        http_headers,
    )
    if transfer_encoding and transfer_encoding.group(1).strip().lower() == "chunked":
        first_line = body.split(b"\r\n", 1)[0].split(b";", 1)[0]
        if re.fullmatch(rb"[0-9a-fA-F]+", first_line):
            body = decode_chunked(body)
    if not body:
        raise ValueError("ARC record contains an empty HTTP body")
    return body, last_modified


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


def fetch_commoncrawl(record: dict[str, Any],) -> tuple[bytes, str, str, bytes]:
    filename = str(record["filename"])
    offset = int(record["offset"])
    length = int(record["length"])
    url = "https://data.commoncrawl.org/" + filename.lstrip("/")
    payload, _ = http_get(
        url,
        headers={
            "Range": f"bytes={offset}-{offset + length - 1}"
        },
        timeout=20,
    )
    if filename.casefold().endswith(".arc.gz"):
        body, last_modified = extract_arc_payload(payload)
        record_id = ""
    else:
        body, record_id, last_modified = extract_warc_payload(payload)
    if not body or not body.strip():
        raise ValueError(
            f"Invalid or empty WARC response: "
            f"{filename}, offset={offset}, length={length}"
        )
    return body, record_id, last_modified, payload


def write_artifact(entity_id: str, archive_code: str, sequence: int, record: dict[str, Any],
                   body: bytes, source_payload: bytes, source_payload_format: str,
                   processing_steps: list[str],
                   response_last_modified: str = "") -> dict[str, Any]:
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
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing payload: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    source_extension = (
        ".arc.gz"
        if archive_code == "CC" and source_payload_format == "commoncrawl_arc_gzip_range"
        else ".warc.gz"
        if archive_code == "CC"
        else ".replay-body"
    )
    source_relative = (
        Path("source_payloads")
        / entity_id
        / f"{artifact_id}{source_extension}"
    )
    source_output = DATASET_DIR / source_relative
    if source_output.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing source payload: {source_output}"
        )
    output.write_bytes(body)
    digest = hashlib.sha256(body).hexdigest()
    source_output.parent.mkdir(parents=True, exist_ok=True)
    source_output.write_bytes(source_payload)
    source_digest = hashlib.sha256(source_payload).hexdigest()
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
    (
        publication_time,
        publication_time_source,
        _,
    ) = extract_publication_time_metadata(body)
    row = {
        "artifact_id": artifact_id,
        "source_uri": original,
        "archive_uri": archive_uri,
        "source_name": "Dataset B real-world archival case study",
        "archive_source": archive_source,
        "capture_time": capture_time,
        "publication_time": publication_time,
        "event_time": "",
        "collection_time": utc_now(),
        "html_path": relative.as_posix(),
        "content_hash": digest,
        "archive_digest": archive_digest,
        "index_name": index_name,
        "warc_filename": warc_filename,
        "warc_offset": warc_offset,
        "warc_length": warc_length,
        "source_payload_path": source_relative.as_posix(),
        "source_payload_hash": source_digest,
        "source_payload_format": source_payload_format,
        "content_hash_scope": "exact bytes written to html_path",
        "source_last_modified_time": response_last_modified,
        "publication_time_candidate": publication_time,
        "publication_time_source": publication_time_source,
        "publication_time_status": (
            "unverified_candidate" if publication_time else "missing"
        ),
    }
    append_jsonl(TRANSFORMATION_HISTORY, {
        "recorded_at": utc_now(),
        "artifact_id": artifact_id,
        "archive_source": archive_source,
        "archive_uri": archive_uri,
        "source_payload_path": source_relative.as_posix(),
        "source_payload_format": source_payload_format,
        "source_payload_sha256": source_digest,
        "source_payload_bytes": len(source_payload),
        "derived_html_path": relative.as_posix(),
        "derived_html_sha256": digest,
        "derived_html_bytes": len(body),
        "processing_steps": processing_steps,
    })
    return row


def collect(args: argparse.Namespace) -> int:
    global CC_ONLINE_ENABLED, WAYBACK_ONLINE_ENABLED
    for path in [RAW_DIR, METADATA_DIR, GROUND_TRUTH_DIR]:
        path.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    started_at = utc_now()
    errors: list[dict[str, Any]] = []
    entities = load_entities()
    if args.entity_id:
        requested_ids = set(args.entity_id)
        known_ids = {entity["entity_id"] for entity in entities}
        missing_ids = requested_ids - known_ids
        if missing_ids:
            raise ValueError(
                f"Unknown entity IDs: {', '.join(sorted(missing_ids))}"
            )
        entities = [
            entity for entity in entities if entity["entity_id"] in requested_ids
        ]
    if not entities:
        raise ValueError("No Dataset B entities are enabled for collection.")

    existing = read_csv(SNAPSHOTS_FILE) if SNAPSHOTS_FILE.exists() else []
    rows = list(existing)
    existing_archive_uris = {
        row.get("archive_uri", "").strip()
        for row in existing
        if row.get("archive_uri", "").strip()
    }

    def report_error(
        entity_id: str,
        archive: str,
        stage: str,
        exc: BaseException,
        **context: Any,
    ) -> None:
        http_status = exc.code if isinstance(exc, HTTPError) else ""
        errors.append({
            "run_id": run_id,
            "timestamp": utc_now(),
            "entity_id": entity_id,
            "archive": archive,
            "stage": stage,
            "status": "http_error" if http_status else "request_or_parse_error",
            "http_status": http_status,
            "retry_after": (
                exc.headers.get("Retry-After", "")
                if isinstance(exc, HTTPError)
                else ""
            ),
            "error_type": type(exc).__name__,
            "error": str(exc),
            **context,
        })

    wayback_entities = [
        entity for entity in entities if entity["wayback_enabled"]
    ]
    commoncrawl_entities = [
        entity for entity in entities if entity["commoncrawl_enabled"]
    ]

    def allocate(total: int, selected_entities: list[dict[str, Any]]) -> dict[str, int]:
        if not selected_entities:
            return {}
        base, extra = divmod(total, len(selected_entities))
        return {
            entity["entity_id"]: base + (index < extra)
            for index, entity in enumerate(selected_entities)
        }

    wayback_limits = allocate(args.wayback_total, wayback_entities)
    commoncrawl_limits = allocate(args.commoncrawl_total, commoncrawl_entities)
    indexes: list[dict[str, Any]] = []
    if any(commoncrawl_limits.values()):
        try:
            indexes = get_commoncrawl_indexes(args.cc_index_limit)
        except (
            HTTPError, URLError, TimeoutError, IncompleteRead,
            RemoteDisconnected, OSError, ValueError, json.JSONDecodeError,
        ) as exc:
            report_error("*", "common_crawl", "index_catalog", exc)

    discovered_counts: dict[str, dict[str, int]] = {}
    added_counts = {"wayback_machine": 0, "common_crawl": 0}
    added_by_entity: dict[str, dict[str, int]] = {}
    skipped_duplicates = 0

    def archive_uri_for(code: str, record: dict[str, Any]) -> str:
        if code == "WB":
            return (
                f"https://web.archive.org/web/{record['timestamp']}/"
                f"{record.get('original', record.get('url', ''))}"
            )
        return (
            f"https://data.commoncrawl.org/{str(record['filename']).lstrip('/')}"
            f"#offset={record['offset']}&length={record['length']}"
        )

    def next_sequence(entity_id: str, code: str) -> int:
        prefix = f"{entity_id}_{code}_"
        used = [
            int(match.group(1))
            for row in rows
            if (match := re.fullmatch(
                re.escape(prefix) + r"(\d+)",
                row.get("artifact_id", ""),
            ))
        ]
        return max(used, default=0) + 1

    def candidate_records(
        candidates: list[dict[str, Any]],
        code: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        nonlocal skipped_duplicates
        unique = evenly_sample(candidates, len(candidates)) if candidates else []
        unseen = []
        local_uris: set[str] = set()
        for record in unique:
            uri = archive_uri_for(code, record)
            if uri in existing_archive_uris or uri in local_uris:
                skipped_duplicates += 1
                continue
            local_uris.add(uri)
            unseen.append(record)
        return evenly_sample(unseen, limit) if unseen and limit else []

    collectable_exceptions = (
        HTTPError, URLError, TimeoutError, IncompleteRead, RemoteDisconnected,
        OSError, ValueError, json.JSONDecodeError, KeyError,
    )
    for entity in entities:
        entity_id = entity["entity_id"]
        start, end = entity["observation_start"], entity["observation_end"]
        wayback_limit = wayback_limits.get(entity_id, 0)
        commoncrawl_limit = commoncrawl_limits.get(entity_id, 0)
        wayback_candidates: list[dict[str, Any]] = []
        commoncrawl_candidates: list[dict[str, Any]] = []
        for target in entity["domains"]:
            for pattern in target_patterns(
                target,
                include_host_variants=not args.canonical_target_only,
            ):
                if wayback_limit and WAYBACK_ONLINE_ENABLED:
                    try:
                        wayback_candidates.extend(
                            query_wayback(pattern, start, end, args.delay)
                        )
                    except collectable_exceptions as exc:
                        report_error(
                            entity_id, "wayback_machine", "index_query", exc,
                            url_pattern=pattern,
                        )
                        if isinstance(exc, HTTPError) and exc.code == 429:
                            WAYBACK_ONLINE_ENABLED = False
                if commoncrawl_limit:
                    for index in indexes:
                        try:
                            commoncrawl_candidates.extend(
                                query_commoncrawl(
                                    pattern, index, args.delay, start, end
                                )
                            )
                        except collectable_exceptions as exc:
                            report_error(
                                entity_id, "common_crawl", "index_query", exc,
                                url_pattern=pattern,
                                index_name=str(index.get("id", "")),
                            )
                            if isinstance(exc, HTTPError) and exc.code in {429, 503}:
                                CC_ONLINE_ENABLED = False
                            break

        discovered_counts[entity_id] = {
            "wayback_machine": len(wayback_candidates),
            "common_crawl": len(commoncrawl_candidates),
        }
        selected_by_source = {
            "WB": candidate_records(
                wayback_candidates, "WB", wayback_limit
            ),
            "CC": candidate_records(
                commoncrawl_candidates, "CC", commoncrawl_limit
            ),
        }
        print(
            f"{entity_id}: discovered Wayback={len(wayback_candidates)}, "
            f"Common Crawl={len(commoncrawl_candidates)}; "
            f"selected={sum(len(items) for items in selected_by_source.values())}",
            flush=True,
        )
        added_by_entity[entity_id] = {
            "wayback_machine": 0,
            "common_crawl": 0,
        }
        for code, selected in selected_by_source.items():
            archive_name = (
                "wayback_machine" if code == "WB" else "common_crawl"
            )
            sequence = next_sequence(entity_id, code)
            for record in selected:
                artifact_id = f"{entity_id}_{code}_{sequence:02d}"
                try:
                    if code == "WB":
                        body, response_headers = fetch_wayback(record)
                        response_last_modified = parse_http_date(
                            response_headers.get("X-Archive-Orig-Last-Modified", "")
                            or response_headers.get("Last-Modified", "")
                        )
                        row = write_artifact(
                            entity_id,
                            code,
                            sequence,
                            record,
                            body,
                            body,
                            "wayback_replay_response_body",
                            [
                                "HTTP transfer framing handled by urllib.",
                                "Replay response body retained and copied to derived HTML unchanged.",
                            ],
                            response_last_modified,
                        )
                        row["warc_record_id"] = ""
                    else:
                        body, record_id, response_last_modified, source_payload = (
                            fetch_commoncrawl(record)
                        )
                        is_arc = str(record["filename"]).casefold().endswith(".arc.gz")
                        row = write_artifact(
                            entity_id,
                            code,
                            sequence,
                            record,
                            body,
                            source_payload,
                            (
                                "commoncrawl_arc_gzip_range"
                                if is_arc else "commoncrawl_warc_gzip_range"
                            ),
                            (
                                [
                                    "Fetched indexed ARC byte range.",
                                    "Decompressed ARC gzip and removed ARC/HTTP headers.",
                                    "Decoded chunked transfer encoding only when detected.",
                                    "Did not decode character encoding or HTTP Content-Encoding.",
                                ]
                                if is_arc
                                else [
                                    "Fetched indexed WARC byte range.",
                                    "Decompressed WARC gzip and removed WARC/HTTP headers.",
                                    "Decoded chunked transfer encoding only when detected.",
                                    "Did not decode character encoding or HTTP Content-Encoding.",
                                ]
                            ),
                            response_last_modified,
                        )
                        row["warc_record_id"] = record_id
                    rows.append(row)
                    existing_archive_uris.add(row["archive_uri"])
                    added_counts[archive_name] += 1
                    added_by_entity[entity_id][archive_name] += 1
                    sequence += 1
                    rows.sort(key=lambda item: item["artifact_id"])
                    write_csv(SNAPSHOTS_FILE, SNAPSHOT_FIELDS, rows)
                    print(f"  saved {row['artifact_id']}", flush=True)
                except collectable_exceptions as exc:
                    report_error(
                        entity_id,
                        archive_name,
                        "artifact_download_or_write",
                        exc,
                        artifact_id=artifact_id,
                        source_uri=record.get("original", record.get("url", "")),
                        archive_uri=archive_uri_for(code, record),
                    )
                    print(f"  failed {artifact_id}: {exc}", flush=True)
                time.sleep(max(args.delay, 0))

    source_status_by_entity: dict[str, dict[str, str]] = {}
    source_config = {
        entity["entity_id"]: entity for entity in entities
    }
    for entity in entities:
        entity_id = entity["entity_id"]
        source_status_by_entity[entity_id] = {}
        for source_name, enabled_field in (
            ("wayback_machine", "wayback_enabled"),
            ("common_crawl", "commoncrawl_enabled"),
        ):
            discovered = discovered_counts.get(entity_id, {}).get(source_name, 0)
            added = added_by_entity.get(entity_id, {}).get(source_name, 0)
            had_error = any(
                item["entity_id"] in {entity_id, "*"}
                and item["archive"] == source_name
                for item in errors
            )
            if not source_config[entity_id][enabled_field]:
                state = "disabled"
            elif added:
                state = "captures_collected"
            elif discovered:
                state = (
                    "download_failed" if had_error
                    else "no_new_captures"
                )
            else:
                state = "archive_unavailable" if had_error else "no_matching_captures"
            source_status_by_entity[entity_id][source_name] = state

    rows.sort(key=lambda row: row.get("artifact_id", ""))
    write_csv(SNAPSHOTS_FILE, SNAPSHOT_FIELDS, rows)
    errors_path = METADATA_DIR / "collection_errors.jsonl"
    for error in errors:
        append_jsonl(errors_path, error)
    summary = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": utc_now(),
        "entity_ids": [entity["entity_id"] for entity in entities],
        "targets_for_new_artifacts": {
            "wayback_machine": args.wayback_total,
            "common_crawl": args.commoncrawl_total,
        },
        "discovered_by_entity": discovered_counts,
        "source_status_by_entity": source_status_by_entity,
        "added_by_entity": added_by_entity,
        "added_by_source": added_counts,
        "skipped_duplicate_archive_locators": skipped_duplicates,
        "existing_snapshot_count": len(existing),
        "final_snapshot_count": len(rows),
        "failure_count": len(errors),
        "errors": errors,
        "online_sources": {
            "wayback_machine": WAYBACK_ONLINE_ENABLED,
            "common_crawl": CC_ONLINE_ENABLED,
        },
        "manifest_hashes_overwritten": False,
    }
    append_jsonl(COLLECTION_RUNS_LOG, summary)
    COLLECTION_SUMMARY.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("\nDataset B collection finished.")
    print(f"New Wayback captures: {added_counts['wayback_machine']}")
    print(f"New Common Crawl captures: {added_counts['common_crawl']}")
    print(f"Artifacts recorded: {len(rows)}")
    print(f"Collection errors this run: {len(errors)}")
    print(f"Run summary: {COLLECTION_SUMMARY}")
    print("Ground-truth annotations are separate and require human review.")
    return 1 if errors else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect real-world Dataset B snapshots from Wayback Machine and Common Crawl.")
    parser.add_argument("--wayback-total", type=int, default=135,
                        help="Target number of Wayback captures across the selected entities.")
    parser.add_argument("--commoncrawl-total", type=int, default=75,
                        help="Target number of Common Crawl captures across the selected entities.")
    parser.add_argument("--cc-index-limit", type=int, default=12)
    parser.add_argument(
        "--entity-id",
        action="append",
        default=[],
        help="Limit collection to this entity ID; may be supplied more than once.",
    )
    parser.add_argument("--delay", type=float, default=1.0, help="Delay in seconds between archive requests.")
    parser.add_argument(
        "--canonical-target-only",
        action="store_true",
        help="Query only the exact configured host/path instead of apex/www/subdomain variants.",
    )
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
