"""Import the local Dataset A benchmark into Algorithm 1's artifact store."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sqlite3
from typing import Any

from src.hdfr.storage import ArtifactStorage
from src.hdfr.provenance import record_activity, record_agent, record_entity


class DatasetALoader:
    """Validate Dataset A files and register them as SQLite artifacts."""

    def __init__(
        self,
        dataset_dir: str | Path = "data/dataset_a",
        database_path: str | Path = "data/hdfr.db",
    ) -> None:
        self.dataset_dir = Path(dataset_dir).resolve()
        self.raw_dir = (self.dataset_dir / "raw").resolve()
        self.metadata_file = self.dataset_dir / "metadata" / "snapshots.csv"
        self.storage = ArtifactStorage(str(database_path))

    @staticmethod
    def _optional(value: str | None) -> str | None:
        cleaned = (value or "").strip()
        return cleaned or None

    def _read_and_validate(self, import_time: str) -> list[dict[str, Any]]:
        if not self.metadata_file.is_file():
            raise FileNotFoundError(f"Dataset A metadata file not found: {self.metadata_file}")

        artifacts: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        with self.metadata_file.open("r", encoding="utf-8-sig", newline="") as handle:
            for line_number, row in enumerate(csv.DictReader(handle), start=2):
                artifact_id = (row.get("artifact_id") or "").strip()
                relative_path = (row.get("html_path") or "").strip()
                if not artifact_id or not relative_path:
                    raise ValueError(f"Dataset A row {line_number} lacks artifact_id or html_path")
                if artifact_id in seen_ids:
                    raise ValueError(f"Duplicate Dataset A artifact_id: {artifact_id}")
                seen_ids.add(artifact_id)

                html_path = (self.dataset_dir / relative_path).resolve()
                if not html_path.is_relative_to(self.raw_dir):
                    raise ValueError(f"Dataset A path escapes raw/: {relative_path}")
                if not html_path.is_file():
                    raise FileNotFoundError(f"Dataset A HTML file is missing: {html_path}")

                expected_hash = (row.get("content_hash") or "").strip().casefold()
                actual_hash = hashlib.sha256(html_path.read_bytes()).hexdigest()
                if not expected_hash or actual_hash != expected_hash:
                    raise ValueError(
                        f"Dataset A SHA-256 mismatch for {artifact_id}: "
                        f"expected {expected_hash or '(empty)'}, found {actual_hash}"
                    )

                artifacts.append({
                    "artifact_id": artifact_id,
                    "source": (row.get("source_name") or "Dataset A").strip(),
                    "source_uri": self._optional(row.get("source_uri")),
                    "archive_uri": self._optional(row.get("archive_uri")),
                    "capture_time": self._optional(row.get("capture_time")),
                    "collection_time": import_time,
                    "publication_time": self._optional(row.get("publication_time")),
                    "modification_time": self._optional(row.get("modification_time")),
                    # Dataset A Event Time is held-out ground truth, not algorithm input.
                    "event_time": None,
                    "content_hash": actual_hash,
                    "storage_path": str(html_path),
                    "mime_type": "text/html",
                    "entity_id": None,
                    "evidence_confidence": None,
                    "supporting_artifacts": "[]",
                    "collection_status": "success",
                })

        if not artifacts:
            raise ValueError("Dataset A snapshots.csv contains no artifact rows")
        return artifacts

    def import_dataset(self) -> dict[str, Any]:
        """Atomically import all validated snapshots and register one collection run."""
        started_at = datetime.now(timezone.utc).isoformat()
        artifacts = self._read_and_validate(started_at)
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

        with self.storage.connect() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS dataset_a_import_record_history (
                       history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                       import_run_id INTEGER NOT NULL,
                       artifact_id TEXT NOT NULL,
                       previous_source_uri TEXT,
                       imported_source_uri TEXT,
                       previous_capture_time TEXT,
                       imported_capture_time TEXT,
                       previous_hash TEXT,
                       imported_hash TEXT,
                       storage_path TEXT NOT NULL,
                       recorded_at TEXT NOT NULL,
                       UNIQUE(import_run_id, artifact_id)
                   )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS dataset_a_import_hash_history (
                       history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                       import_run_id INTEGER NOT NULL,
                       artifact_id TEXT NOT NULL,
                       previous_hash TEXT NOT NULL,
                       imported_hash TEXT NOT NULL,
                       storage_path TEXT NOT NULL,
                       recorded_at TEXT NOT NULL,
                       UNIQUE(import_run_id, artifact_id)
                   )"""
            )
            existing_rows = connection.execute(
                "SELECT artifact_id, source, source_uri, archive_uri, capture_time, "
                "content_hash, storage_path FROM artifacts "
                "WHERE artifact_id IN (" + ",".join("?" for _ in artifacts) + ")",
                [artifact["artifact_id"] for artifact in artifacts],
            ).fetchall()
            incoming = {row["artifact_id"]: row for row in artifacts}
            refreshed_hashes: list[dict[str, str]] = []
            updated_records: list[dict[str, Any]] = []
            for existing in existing_rows:
                candidate = incoming[existing["artifact_id"]]
                # Dataset A intentionally changes domains over time. Its
                # stable capture URI plus the manifest-resolved local payload
                # path identify the snapshot; source URI and capture metadata
                # may legitimately be revised in the manifest.
                same_snapshot = (
                    existing["source"] == candidate["source"]
                    and existing["archive_uri"] == candidate["archive_uri"]
                    and existing["storage_path"]
                    and Path(existing["storage_path"]).resolve()
                    == Path(candidate["storage_path"]).resolve()
                )
                if not same_snapshot:
                    raise ValueError(
                        f"Artifact ID collision in database for {existing['artifact_id']}; "
                        "Dataset A source, archive capture URI, or local payload path conflicts"
                    )

                # A blank manifest value means unknown, not a contradiction.
                # Preserve prior metadata when the current manifest omits it.
                if not candidate["source_uri"] and existing["source_uri"]:
                    candidate["source_uri"] = existing["source_uri"]
                if not candidate["capture_time"] and existing["capture_time"]:
                    candidate["capture_time"] = existing["capture_time"]

                old_hash = str(existing["content_hash"] or "").casefold()
                new_hash = str(candidate["content_hash"] or "").casefold()
                changed_metadata = any((
                    existing["source_uri"] != candidate["source_uri"],
                    existing["capture_time"] != candidate["capture_time"],
                    old_hash != new_hash,
                ))
                if changed_metadata:
                    updated_records.append({
                        "artifact_id": str(existing["artifact_id"]),
                        "previous_source_uri": existing["source_uri"],
                        "imported_source_uri": candidate["source_uri"],
                        "previous_capture_time": existing["capture_time"],
                        "imported_capture_time": candidate["capture_time"],
                        "previous_hash": old_hash or None,
                        "imported_hash": new_hash or None,
                        "storage_path": str(candidate["storage_path"]),
                    })
                if old_hash and old_hash != new_hash:
                    refreshed_hashes.append({
                        "artifact_id": str(existing["artifact_id"]),
                        "previous_hash": old_hash,
                        "imported_hash": new_hash,
                        "storage_path": str(candidate["storage_path"]),
                    })

            cursor = connection.execute(
                """INSERT INTO collection_runs (
                       target_url, started_at, finished_at, discovered_count,
                       selected_count, sampling_method, collected_count, failed_count
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                (
                    "dataset_a://local", started_at, finished_at,
                    len(artifacts), len(artifacts), "dataset_a_import", len(artifacts),
                ),
            )
            import_run_id = int(cursor.lastrowid)
            for item in refreshed_hashes:
                connection.execute(
                    """INSERT INTO dataset_a_import_hash_history (
                           import_run_id, artifact_id, previous_hash,
                           imported_hash, storage_path, recorded_at
                       ) VALUES (?, ?, ?, ?, ?, ?)""",
                    (import_run_id, item["artifact_id"], item["previous_hash"],
                     item["imported_hash"], item["storage_path"], started_at),
                )
            for item in updated_records:
                connection.execute(
                    """INSERT INTO dataset_a_import_record_history (
                           import_run_id, artifact_id, previous_source_uri,
                           imported_source_uri, previous_capture_time,
                           imported_capture_time, previous_hash, imported_hash,
                           storage_path, recorded_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (import_run_id, item["artifact_id"], item["previous_source_uri"],
                     item["imported_source_uri"], item["previous_capture_time"],
                     item["imported_capture_time"], item["previous_hash"],
                     item["imported_hash"], item["storage_path"], started_at),
                )
            values = [
                tuple(artifact.get(field) for field in fields)
                for artifact in artifacts
            ]
            connection.executemany(
                f"INSERT OR REPLACE INTO artifacts ({columns}) VALUES ({placeholders})",
                values,
            )
            record_agent(connection, "agent:hdfr", "prov:SoftwareAgent", "HDFR")
            record_agent(connection, "agent:dataset-a", "prov:Organization", "Dataset A benchmark")
            record_entity(connection, "dataset:dataset-a", "dataset_source",
                          uri=self.dataset_dir.as_uri(), attributes={"dataset": "Dataset A"})
            activity_id = f"activity:dataset-a-import:{started_at}"
            for artifact in artifacts:
                artifact_id = str(artifact["artifact_id"])
                record_entity(connection, f"artifact:{artifact_id}", "archived_artifact",
                              uri=artifact.get("archive_uri") or artifact.get("source_uri"),
                              sha256=artifact.get("content_hash"),
                              attributes={key: artifact.get(key) for key in (
                                  "artifact_id", "source", "source_uri", "archive_uri",
                                  "capture_time", "publication_time", "modification_time",
                                  "event_time", "collection_time", "content_hash", "storage_path")})
            record_activity(connection, activity_id, "dataset_import", agent_id="agent:hdfr",
                            used_entities=["dataset:dataset-a"],
                            generated_entities=[f"artifact:{item['artifact_id']}" for item in artifacts],
                            derived_from_by_generated={f"artifact:{item['artifact_id']}": ["dataset:dataset-a"] for item in artifacts},
                            started_at=started_at, ended_at=finished_at,
                            attributes={"dataset": "Dataset A", "artifact_count": len(artifacts)})

        return {
            "algorithm": "Dataset A import into Algorithm 1 artifact storage",
            "dataset_a_import": True,
            "target_url": "dataset_a://local",
            "started_at": started_at,
            "finished_at": finished_at,
            "discovered_count": len(artifacts),
            "selected_count": len(artifacts),
            "collected_count": len(artifacts),
            "failed_count": 0,
            "refreshed_hashes": refreshed_hashes,
            "updated_records": updated_records,
            "artifacts": artifacts,
            "errors": [],
        }
