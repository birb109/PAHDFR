"""Small SQLite provenance ledger using W3C PROV-O relation names.

The application stores domain records in its existing tables. This ledger
adds explicit Entity/Activity/Agent nodes and typed relations without treating
hash integrity as proof of source authenticity or factual reliability.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3
from typing import Any, Iterable, Mapping


def initialize_provenance_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS prov_entities (
            entity_id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            uri TEXT,
            sha256 TEXT,
            created_at TEXT NOT NULL,
            attributes_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS prov_activities (
            activity_id TEXT PRIMARY KEY,
            activity_type TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            attributes_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS prov_agents (
            agent_id TEXT PRIMARY KEY,
            agent_type TEXT NOT NULL,
            name TEXT NOT NULL,
            attributes_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS prov_relations (
            relation_id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_id TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object_id TEXT NOT NULL,
            activity_id TEXT,
            attributes_json TEXT NOT NULL,
            UNIQUE(subject_id, predicate, object_id, activity_id)
        );
        CREATE INDEX IF NOT EXISTS idx_prov_relation_subject
            ON prov_relations(subject_id);
        CREATE INDEX IF NOT EXISTS idx_prov_relation_object
            ON prov_relations(object_id);
        """
    )


def _json(value: Mapping[str, Any] | None) -> str:
    return json.dumps(dict(value or {}), ensure_ascii=False, sort_keys=True, default=str)


def record_agent(connection: sqlite3.Connection, agent_id: str, agent_type: str,
                 name: str, attributes: Mapping[str, Any] | None = None) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO prov_agents VALUES (?, ?, ?, ?)",
        (agent_id, agent_type, name, _json(attributes)),
    )


def record_entity(connection: sqlite3.Connection, entity_id: str, entity_type: str,
                  *, uri: str | None = None, sha256: str | None = None,
                  attributes: Mapping[str, Any] | None = None) -> None:
    connection.execute(
        """INSERT INTO prov_entities VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(entity_id) DO UPDATE SET
             uri=COALESCE(excluded.uri, prov_entities.uri),
             sha256=COALESCE(excluded.sha256, prov_entities.sha256),
             attributes_json=excluded.attributes_json""",
        (entity_id, entity_type, uri, sha256,
         datetime.now(timezone.utc).isoformat(), _json(attributes)),
    )


def record_activity(connection: sqlite3.Connection, activity_id: str,
                    activity_type: str, *, agent_id: str,
                    used_entities: Iterable[str] = (),
                    generated_entities: Iterable[str] = (),
                    derived_from_by_generated: Mapping[str, Iterable[str]] | None = None,
                    attributes: Mapping[str, Any] | None = None,
                    started_at: str | None = None,
                    ended_at: str | None = None) -> None:
    started = started_at or datetime.now(timezone.utc).isoformat()
    connection.execute(
        "INSERT OR IGNORE INTO prov_activities VALUES (?, ?, ?, ?, ?)",
        (activity_id, activity_type, started, ended_at, _json(attributes)),
    )
    connection.execute(
        "INSERT OR IGNORE INTO prov_relations "
        "(subject_id,predicate,object_id,activity_id,attributes_json) VALUES (?,?,?,?,?)",
        (activity_id, "prov:wasAssociatedWith", agent_id, activity_id, "{}"),
    )
    for entity_id in dict.fromkeys(used_entities):
        connection.execute(
            "INSERT OR IGNORE INTO prov_relations "
            "(subject_id,predicate,object_id,activity_id,attributes_json) VALUES (?,?,?,?,?)",
            (activity_id, "prov:used", entity_id, activity_id, "{}"),
        )
    for entity_id in dict.fromkeys(generated_entities):
        connection.execute(
            "INSERT OR IGNORE INTO prov_relations "
            "(subject_id,predicate,object_id,activity_id,attributes_json) VALUES (?,?,?,?,?)",
            (entity_id, "prov:wasGeneratedBy", activity_id, activity_id, "{}"),
        )
        derived_inputs = (derived_from_by_generated or {}).get(entity_id, used_entities)
        for input_id in dict.fromkeys(derived_inputs):
            connection.execute(
                "INSERT OR IGNORE INTO prov_relations "
                "(subject_id,predicate,object_id,activity_id,attributes_json) VALUES (?,?,?,?,?)",
                (entity_id, "prov:wasDerivedFrom", input_id, activity_id, "{}"),
            )
