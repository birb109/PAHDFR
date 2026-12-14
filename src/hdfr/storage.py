"""SQLite persistence for Algorithm 1 artifacts, errors, and run summaries."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from src.hdfr.provenance import (
    initialize_provenance_schema,
    record_activity,
    record_agent,
    record_entity,
)


class ArtifactStorage:
    """Manage collected artifacts and collection logs."""

    ARTIFACT_EXTRA_COLUMNS = {
        "archive_digest": "TEXT",
        "index_name": "TEXT",
        "warc_filename": "TEXT",
        "warc_offset": "INTEGER",
        "warc_length": "INTEGER",
        "warc_record_id": "TEXT",
        "source_content_hash": "TEXT",
        "source_collection_time": "TEXT",
        "modification_time": "TEXT",
        "source_payload_path": "TEXT",
        "source_payload_hash": "TEXT",
        "source_payload_format": "TEXT",
        "content_hash_scope": "TEXT",
        "source_last_modified_time": "TEXT",
        "publication_time_source": "TEXT",
        "publication_time_status": "TEXT",
    }
    
    RUN_EXTRA_COLUMNS = {
        "selected_count": "INTEGER",
        "sampling_limit": "INTEGER",
        "sampling_method": "TEXT",
    }

    def __init__(self, database_path: str = "data/hdfr.db"):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize_database()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize_database(self):
        with self.connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    source TEXT,
                    source_uri TEXT,
                    archive_uri TEXT,
                    capture_time TEXT,
                    collection_time TEXT,
                    publication_time TEXT,
                    event_time TEXT,
                    content_hash TEXT,
                    storage_path TEXT,
                    mime_type TEXT,
                    entity_id TEXT,
                    evidence_confidence REAL,
                    supporting_artifacts TEXT,
                    collection_status TEXT
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS collection_errors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT,
                    stage TEXT,
                    url TEXT,
                    message TEXT,
                    timestamp TEXT
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS collection_runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    target_url TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    discovered_count INTEGER,
                    collected_count INTEGER,
                    failed_count INTEGER
                )
            """)

            # Migrate existing databases without deleting collected records.
            existing = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(artifacts)")
            }
            for column, sql_type in self.ARTIFACT_EXTRA_COLUMNS.items():
                if column not in existing:
                    connection.execute(
                        f"ALTER TABLE artifacts ADD COLUMN {column} {sql_type}"
                    )
            
            # Migrate collection_runs without deleting existing run records.
            existing_run_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(collection_runs)")
            }
            for column, sql_type in self.RUN_EXTRA_COLUMNS.items():
                if column not in existing_run_columns:
                    connection.execute(
                        f"ALTER TABLE collection_runs "
                        f"ADD COLUMN {column} {sql_type}"
                    )
            initialize_provenance_schema(connection)

    def save_artifact(self, metadata: dict[str, Any]):
        fields = [
            "artifact_id", "source", "source_uri", "archive_uri",
            "capture_time", "collection_time", "publication_time",
            "event_time", "content_hash", "storage_path", "mime_type",
            "entity_id", "evidence_confidence", "supporting_artifacts",
            "collection_status", *self.ARTIFACT_EXTRA_COLUMNS.keys(),
        ]
        values = []
        for field in fields:
            value = metadata.get(field)
            if field == "supporting_artifacts":
                value = json.dumps(value or [], ensure_ascii=False)
            values.append(value)

        placeholders = ", ".join("?" for _ in fields)
        columns = ", ".join(fields)
        with self.connect() as connection:
            connection.execute(
                f"INSERT OR REPLACE INTO artifacts ({columns}) "
                f"VALUES ({placeholders})",
                values,
            )
            artifact_id = str(metadata.get("artifact_id") or "")
            source_uri = str(metadata.get("source_uri") or "")
            archive_uri = str(metadata.get("archive_uri") or "")
            source = str(metadata.get("source") or "unknown")
            if artifact_id:
                record_agent(connection, "agent:hdfr", "prov:SoftwareAgent", "HDFR")
                record_agent(connection, f"agent:archive:{source}", "prov:Organization", source)
                record_entity(
                    connection, f"artifact:{artifact_id}", "archived_artifact",
                    uri=archive_uri or source_uri,
                    sha256=metadata.get("content_hash"),
                    attributes={
                        "artifact_id": artifact_id,
                        "original_source_uri": source_uri,
                        "archive_uri": archive_uri,
                        "capture_time": metadata.get("capture_time"),
                        "publication_time": metadata.get("publication_time"),
                        "modification_time": metadata.get("modification_time"),
                        "event_time": metadata.get("event_time"),
                        "collection_time": metadata.get("collection_time"),
                        "source_collection_time": metadata.get("source_collection_time"),
                        "content_hash": metadata.get("content_hash"),
                        "source_content_hash": metadata.get("source_content_hash"),
                        "storage_path": metadata.get("storage_path"),
                    },
                )
                if source_uri:
                    record_entity(connection, f"source:{source_uri}", "source_resource", uri=source_uri)
                activity_id = f"activity:artifact-ingest:{artifact_id}"
                record_activity(
                    connection, activity_id, "artifact_collection_or_import",
                    agent_id="agent:hdfr",
                    used_entities=([f"source:{source_uri}"] if source_uri else []),
                    generated_entities=[f"artifact:{artifact_id}"],
                    started_at=str(metadata.get("collection_time") or "") or None,
                    ended_at=str(metadata.get("collection_time") or "") or None,
                    attributes={"source": source, "archive_uri": archive_uri,
                                "capture_time": metadata.get("capture_time")},
                )
                connection.execute(
                    "INSERT OR IGNORE INTO prov_relations "
                    "(subject_id,predicate,object_id,activity_id,attributes_json) VALUES (?,?,?,?,?)",
                    (f"artifact:{artifact_id}", "prov:wasAttributedTo", f"agent:archive:{source}", activity_id, "{}"),
                )

    def save_error(self, error: dict[str, Any]):
        with self.connect() as connection:
            connection.execute("""
                INSERT INTO collection_errors
                    (source, stage, url, message, timestamp)
                VALUES (?, ?, ?, ?, ?)
            """, (
                error.get("source"), error.get("stage"), error.get("url"),
                error.get("message"), error.get("timestamp"),
            ))

    def save_run(self, result: dict[str, Any]):
        with self.connect() as connection:
            cursor = connection.execute("""
                INSERT INTO collection_runs (
                    target_url,
                    started_at,
                    finished_at,
                    discovered_count,
                    selected_count,
                    sampling_limit,
                    sampling_method,
                    collected_count,
                    failed_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                result.get("target_url"),
                result.get("started_at"),
                result.get("finished_at"),
                result.get("discovered_count", 0),
                result.get("selected_count", 0),
                result.get("sampling_limit"),
                result.get("sampling_method"),
                result.get("collected_count", 0),
                result.get("failed_count", 0),
            ))
            run_id = str(cursor.lastrowid)
            target_url = str(result.get("target_url") or "")
            record_agent(connection, "agent:hdfr", "prov:SoftwareAgent", "HDFR")
            record_entity(connection, f"collection-run:{run_id}", "collection_run",
                          attributes={"run_id": run_id, **result})
            used = []
            if target_url:
                source_id = f"source:{target_url}"
                record_entity(connection, source_id, "source_resource", uri=target_url)
                used.append(source_id)
            record_activity(connection, f"activity:collection-run:{run_id}",
                            "historical_artifact_discovery", agent_id="agent:hdfr",
                            used_entities=used,
                            generated_entities=[f"collection-run:{run_id}"],
                            derived_from_by_generated={f"collection-run:{run_id}": used},
                            started_at=str(result.get("started_at") or "") or None,
                            ended_at=str(result.get("finished_at") or "") or None,
                            attributes={"collection_run_id": run_id,
                                        "discovered_count": result.get("discovered_count", 0),
                                        "selected_count": result.get("selected_count", 0),
                                        "collected_count": result.get("collected_count", 0),
                                        "failed_count": result.get("failed_count", 0)})
            return cursor.lastrowid

    def get_artifacts(self):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM artifacts ORDER BY collection_time DESC"
            ).fetchall()
            return [dict(row) for row in rows]

    def get_artifact(self, artifact_id: str):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_errors(self):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM collection_errors ORDER BY timestamp DESC"
            ).fetchall()
            return [dict(row) for row in rows]
