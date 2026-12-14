"""Import validated Dataset B archival snapshots into Algorithm 1's artifact store."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from src.hdfr.storage import ArtifactStorage
from src.hdfr.provenance import record_activity, record_agent, record_entity


class DatasetBLoader:
    """Validate downloaded Dataset B files and register them in SQLite."""

    def __init__(
        self,
        dataset_dir: str | Path = "data/dataset_b",
        database_path: str | Path = "data/hdfr.db",
    ) -> None:
        self.dataset_dir = Path(dataset_dir).resolve()
        self.raw_dir = (self.dataset_dir / "raw").resolve()
        self.source_payload_dir = (self.dataset_dir / "source_payloads").resolve()
        self.metadata_file = self.dataset_dir / "metadata" / "snapshots.csv"
        self.storage = ArtifactStorage(str(database_path))

    @staticmethod
    def _optional(value: str | None) -> str | None:
        cleaned = (value or "").strip()
        return cleaned or None

    def _read_and_validate(
        self, import_time: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[dict[str, str]]]:
        if not self.metadata_file.is_file():
            raise FileNotFoundError(f"Dataset B metadata file not found: {self.metadata_file}")

        artifacts: list[dict[str, Any]] = []
        integrity_warnings: list[dict[str, str]] = []
        integrity_notes: list[dict[str, str]] = []
        reacquisitions: dict[str, list[dict[str, Any]]] = {}
        reacquisition_log = self.dataset_dir / "metadata" / "reacquisition_log.jsonl"
        if reacquisition_log.is_file():
            with reacquisition_log.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        # A malformed optional audit record cannot verify a
                        # payload; the normal manifest/local checks still run.
                        continue
                    artifact_key = str(record.get("artifact_id") or "").strip()
                    if artifact_key:
                        reacquisitions.setdefault(artifact_key, []).append(record)

        def newline_normalized(payload: bytes) -> bytes:
            # Canonicalize only CRLF versus LF. Do not trim whitespace or
            # decode/re-encode content, which could conceal substantive edits.
            return payload.replace(b"\r\n", b"\n")

        def matches_verified_reacquisition(
            artifact_id: str, local_payload: bytes, expected_hash: str,
        ) -> bool:
            for record in reacquisitions.get(artifact_id, []):
                reacquired_relative = self._optional(record.get("reacquired_html_path"))
                recorded_hash = str(record.get("reacquired_html_sha256") or "").casefold()
                original_hash = str(record.get("manifest_sha256_original") or "").casefold()
                if recorded_hash != expected_hash or original_hash != expected_hash:
                    continue
                reacquired_path = (self.dataset_dir / reacquired_relative).resolve()
                if not reacquired_path.is_relative_to(
                    (self.dataset_dir / "reacquired_payloads").resolve()
                ) or not reacquired_path.is_file():
                    continue
                reacquired_payload = reacquired_path.read_bytes()
                if hashlib.sha256(reacquired_payload).hexdigest() != expected_hash:
                    continue
                if (
                    local_payload != reacquired_payload
                    and newline_normalized(local_payload)
                    == newline_normalized(reacquired_payload)
                ):
                    return True
            return False

        seen_ids: set[str] = set()
        with self.metadata_file.open("r", encoding="utf-8-sig", newline="") as handle:
            for line_number, row in enumerate(csv.DictReader(handle), start=2):
                artifact_id = (row.get("artifact_id") or "").strip()
                relative_path = (row.get("html_path") or "").strip()
                source_uri = (row.get("source_uri") or "").strip()
                if not artifact_id or not relative_path or not source_uri:
                    raise ValueError(
                        f"Dataset B row {line_number} lacks artifact_id, html_path, or source_uri"
                    )
                if artifact_id in seen_ids:
                    raise ValueError(f"Duplicate Dataset B artifact_id: {artifact_id}")
                seen_ids.add(artifact_id)

                html_path = (self.dataset_dir / relative_path).resolve()
                if not html_path.is_relative_to(self.raw_dir):
                    raise ValueError(f"Dataset B path escapes raw/: {relative_path}")
                if not html_path.is_file():
                    raise FileNotFoundError(f"Dataset B HTML file is missing: {html_path}")

                expected_hash = (row.get("content_hash") or "").strip().casefold()
                local_payload = html_path.read_bytes()
                actual_hash = hashlib.sha256(local_payload).hexdigest()
                if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                    raise ValueError(
                        f"Dataset B row {line_number} has an invalid SHA-256 manifest hash "
                        f"for {artifact_id}"
                    )
                if actual_hash != expected_hash:
                    normalized_hash = hashlib.sha256(
                        newline_normalized(local_payload)
                    ).hexdigest()
                    if normalized_hash == expected_hash:
                        integrity_notes.append({
                            "artifact_id": artifact_id,
                            "status": "line-ending-only normalization matches manifest",
                            "manifest_hash": expected_hash,
                            "local_file_hash": actual_hash,
                            "detail": (
                                "Exact local bytes are retained and hashed separately; "
                                "only CRLF/LF normalization matches the manifest hash."
                            ),
                        })
                    elif matches_verified_reacquisition(
                        artifact_id, local_payload, expected_hash
                    ):
                        integrity_notes.append({
                            "artifact_id": artifact_id,
                            "status": "verified line-ending conversion",
                            "manifest_hash": expected_hash,
                            "local_file_hash": actual_hash,
                            "detail": (
                                "A re-fetched payload independently matches the manifest, "
                                "and its content matches the local file after CRLF/LF "
                                "normalization. Exact local and manifest hashes are retained."
                            ),
                        })
                    else:
                        integrity_warnings.append({
                            "artifact_id": artifact_id,
                            "manifest_hash": expected_hash,
                            "local_file_hash": actual_hash,
                            "status": "unresolved manifest/local hash mismatch",
                            "detail": (
                                "Local bytes do not match the manifest, a CRLF/LF-only "
                                "comparison does not resolve the difference, and no "
                                "verified equivalent reacquisition is available."
                            ),
                        })

                source_payload_relative = self._optional(
                    row.get("source_payload_path")
                )
                source_payload_path = None
                source_payload_hash = self._optional(row.get("source_payload_hash"))
                if source_payload_relative:
                    source_payload_path = (
                        self.dataset_dir / source_payload_relative
                    ).resolve()
                    if not source_payload_path.is_relative_to(self.source_payload_dir):
                        raise ValueError(
                            f"Dataset B source payload path escapes source_payloads/: "
                            f"{source_payload_relative}"
                        )
                    if not source_payload_path.is_file():
                        raise FileNotFoundError(
                            f"Dataset B source payload is missing: {source_payload_path}"
                        )
                    if not source_payload_hash or not re.fullmatch(
                        r"[0-9a-f]{64}", source_payload_hash.casefold()
                    ):
                        raise ValueError(
                            f"Dataset B row {line_number} has an invalid source-payload "
                            f"SHA-256 for {artifact_id}"
                        )
                    actual_source_hash = hashlib.sha256(
                        source_payload_path.read_bytes()
                    ).hexdigest()
                    if actual_source_hash != source_payload_hash.casefold():
                        raise ValueError(
                            f"Dataset B source-payload SHA-256 mismatch for {artifact_id}"
                        )

                archive_source = (row.get("archive_source") or "").strip()
                if archive_source not in {"wayback_machine", "common_crawl"}:
                    raise ValueError(
                        f"Dataset B row {line_number} has unsupported archive_source: {archive_source}"
                    )

                artifacts.append({
                    "artifact_id": artifact_id,
                    "source": archive_source,
                    "source_uri": source_uri,
                    "archive_uri": self._optional(row.get("archive_uri")),
                    "capture_time": self._optional(row.get("capture_time")),
                    # collection_time identifies this Algorithm 1 import run so
                    # the current-run selector can find these artifacts.
                    # Preserve the collector's original timestamp separately.
                    "collection_time": import_time,
                    "source_collection_time": self._optional(row.get("collection_time")),
                    "publication_time": self._optional(row.get("publication_time")),
                    "modification_time": self._optional(row.get("modification_time")),
                    "event_time": self._optional(row.get("event_time")),
                    "content_hash": actual_hash,
                    "source_content_hash": expected_hash,
                    "storage_path": str(html_path),
                    "mime_type": "text/html",
                    "entity_id": artifact_id.split("_", 1)[0],
                    "evidence_confidence": None,
                    "supporting_artifacts": "[]",
                    "collection_status": "success",
                    "archive_digest": self._optional(row.get("archive_digest")),
                    "index_name": self._optional(row.get("index_name")),
                    "warc_filename": self._optional(row.get("warc_filename")),
                    "warc_offset": int(row["warc_offset"]) if self._optional(row.get("warc_offset")) else None,
                    "warc_length": int(row["warc_length"]) if self._optional(row.get("warc_length")) else None,
                    "warc_record_id": self._optional(row.get("warc_record_id")),
                    "source_payload_path": (
                        str(source_payload_path) if source_payload_path else None
                    ),
                    "source_payload_hash": source_payload_hash,
                    "source_payload_format": self._optional(row.get("source_payload_format")),
                    "content_hash_scope": self._optional(row.get("content_hash_scope")),
                    "source_last_modified_time": self._optional(
                        row.get("source_last_modified_time")
                    ),
                    "publication_time_source": self._optional(
                        row.get("publication_time_source")
                    ),
                    "publication_time_status": self._optional(
                        row.get("publication_time_status")
                    ),
                })

        if not artifacts:
            raise ValueError(
                "Dataset B snapshots.csv contains no downloaded artifacts. "
                "Run scripts/collect_dataset_b.py first."
            )
        return artifacts, integrity_warnings, integrity_notes

    def import_dataset(self) -> dict[str, Any]:
        started_at = datetime.now(timezone.utc).isoformat()
        artifacts, integrity_warnings, integrity_notes = self._read_and_validate(started_at)
        finished_at = datetime.now(timezone.utc).isoformat()
        fields = [
            "artifact_id", "source", "source_uri", "archive_uri", "capture_time",
            "collection_time", "publication_time", "event_time", "content_hash",
            "storage_path", "mime_type", "entity_id", "evidence_confidence",
            "supporting_artifacts", "collection_status",
            *self.storage.ARTIFACT_EXTRA_COLUMNS.keys(),
        ]
        placeholders = ", ".join("?" for _ in fields)
        columns = ", ".join(fields)
        values = [tuple(artifact.get(field) for field in fields) for artifact in artifacts]

        with self.storage.connect() as connection:
            existing_rows = connection.execute(
                "SELECT artifact_id, source_uri, content_hash FROM artifacts WHERE artifact_id IN ("
                + ",".join("?" for _ in artifacts) + ")",
                [artifact["artifact_id"] for artifact in artifacts],
            ).fetchall()
            incoming = {row["artifact_id"]: row for row in artifacts}
            for existing in existing_rows:
                candidate = incoming[existing["artifact_id"]]
                if (existing["source_uri"], existing["content_hash"]) != (
                    candidate["source_uri"], candidate["content_hash"]
                ):
                    raise ValueError(
                        f"Artifact ID collision in database for {existing['artifact_id']}; "
                        "refusing to overwrite a different artifact"
                    )
            connection.executemany(
                f"INSERT OR REPLACE INTO artifacts ({columns}) VALUES ({placeholders})",
                values,
            )
            connection.execute(
                """INSERT INTO collection_runs (
                       target_url, started_at, finished_at, discovered_count,
                       selected_count, sampling_method, collected_count, failed_count
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                (
                    "dataset_b://public_archives", started_at, finished_at,
                    len(artifacts), len(artifacts), "dataset_b_archive_import", len(artifacts),
                ),
            )
            record_agent(connection, "agent:hdfr", "prov:SoftwareAgent", "HDFR")
            record_agent(connection, "agent:dataset-b", "prov:Organization", "Dataset B archival benchmark")
            record_entity(connection, "dataset:dataset-b", "dataset_source",
                          uri=self.dataset_dir.as_uri(), attributes={"dataset": "Dataset B"})
            activity_id = f"activity:dataset-b-import:{started_at}"
            for artifact in artifacts:
                artifact_id = str(artifact["artifact_id"])
                record_entity(connection, f"artifact:{artifact_id}", "archived_artifact",
                              uri=artifact.get("archive_uri") or artifact.get("source_uri"),
                              sha256=artifact.get("content_hash"),
                              attributes={key: artifact.get(key) for key in (
                                  "artifact_id", "source", "source_uri", "archive_uri",
                                  "capture_time", "publication_time", "modification_time",
                                  "event_time", "collection_time", "source_collection_time",
                                  "content_hash", "source_content_hash", "storage_path",
                                  "source_payload_path", "source_payload_hash",
                                  "source_payload_format", "content_hash_scope",
                                  "source_last_modified_time", "publication_time_source",
                                  "publication_time_status")})
            record_activity(connection, activity_id, "dataset_import", agent_id="agent:hdfr",
                            used_entities=["dataset:dataset-b"],
                            generated_entities=[f"artifact:{item['artifact_id']}" for item in artifacts],
                            derived_from_by_generated={f"artifact:{item['artifact_id']}": ["dataset:dataset-b"] for item in artifacts},
                            started_at=started_at, ended_at=finished_at,
                            attributes={"dataset": "Dataset B", "artifact_count": len(artifacts),
                                        "manifest_hash_mismatch_count": len(integrity_warnings),
                                        "line_ending_normalization_count": len(integrity_notes)})

        return {
            "algorithm": "Dataset B import into Algorithm 1 artifact storage",
            "dataset_b_import": True,
            "target_url": "dataset_b://public_archives",
            "started_at": started_at,
            "finished_at": finished_at,
            "discovered_count": len(artifacts),
            "selected_count": len(artifacts),
            "collected_count": len(artifacts),
            "failed_count": 0,
            "artifacts": artifacts,
            "integrity_warnings": integrity_warnings,
            "integrity_notes": integrity_notes,
            "errors": [],
        }
