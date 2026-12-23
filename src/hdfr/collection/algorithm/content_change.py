"""Explainable, provenance-linked comparison of two archived HTML artifacts.

The detector combines SHA-256 equality, normalized visible text, a simple DOM
structure signature, changed spans, and pair-local TF-IDF cosine. It is a
transparent baseline, not a semantic classifier or a claim of ground truth.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from difflib import SequenceMatcher
from datetime import datetime, timezone
from html.parser import HTMLParser
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import unicodedata
from urllib.parse import urlparse
from typing import Any
from uuid import uuid4

from src.hdfr.experiment_config import load_experiment_config
from src.hdfr.storage import ArtifactStorage
from src.hdfr.provenance import record_activity, record_agent, record_entity


class _VisibleHTML(HTMLParser):
    HIDDEN = {"script", "style", "noscript", "svg", "template"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.tags: list[str] = []
        self.presentation: list[str] = []
        self.semantic: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag in self.HIDDEN:
            self.hidden_depth += 1
            return
        self.tags.append(f"<{tag}>")
        presentation_names = {"class", "style", "align", "width", "height"}
        present = sorted((name.casefold(), (value or "").strip())
                         for name, value in attrs if name.casefold() in presentation_names)
        semantic = sorted((name.casefold(), (value or "").strip())
                          for name, value in attrs
                          if name.casefold() not in presentation_names
                          and not name.casefold().startswith("data-")
                          and name.casefold() not in {"nonce", "integrity"})
        self.presentation.append(f"{tag}:{present}")
        self.semantic.append(f"{tag}:{semantic}")
        if tag in {"p", "div", "li", "h1", "h2", "h3", "br", "hr", "section", "article"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in self.HIDDEN and self.hidden_depth:
            self.hidden_depth -= 1
            return
        self.tags.append(f"</{tag}>")
        if tag in {"p", "div", "li", "h1", "h2", "h3", "section", "article"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.parts.append(data)


def _extract(raw: bytes, mime_type: str) -> tuple[str, str, str, str]:
    text = raw.decode("utf-8", errors="replace")
    parser = _VisibleHTML()
    if "html" in mime_type.casefold() or re.search(r"<\s*html|<\s*body", text[:2048], re.I):
        parser.feed(text)
        visible = " ".join("".join(parser.parts).split())
        structure = " ".join(parser.tags)
        presentation = " ".join(parser.presentation)
        semantic = " ".join(parser.semantic)
    else:
        visible, structure, presentation, semantic = " ".join(text.split()), "plain-text", "plain-text", "plain-text"
    return visible, structure, presentation, semantic


def _normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", text).strip()


def _tfidf_cosine(a: str, b: str) -> float:
    tokens = [re.findall(r"[\w]+", _normalize_text(doc)) for doc in (a, b)]
    if not tokens[0] and not tokens[1]:
        return 1.0
    vocabulary = set(tokens[0]) | set(tokens[1])
    document_frequency = {term: sum(term in set(doc) for doc in tokens) for term in vocabulary}
    vectors: list[dict[str, float]] = []
    for doc in tokens:
        counts = Counter(doc)
        vectors.append({term: (1 + math.log(count)) * (math.log(3 / (1 + document_frequency[term])) + 1)
                        for term, count in counts.items()})
    dot = sum(value * vectors[1].get(term, 0.0) for term, value in vectors[0].items())
    norm_a = math.sqrt(sum(value * value for value in vectors[0].values()))
    norm_b = math.sqrt(sum(value * value for value in vectors[1].values()))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


def compare_content(raw_a: bytes, raw_b: bytes, *, mime_a: str = "text/html",
                    mime_b: str = "text/html", similarity_threshold: float | None = None,
                    artifact_a: str | None = None, artifact_b: str | None = None,
                    provenance_a: dict[str, Any] | None = None,
                    provenance_b: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compare two payloads and return one primary change class plus evidence."""
    if similarity_threshold is None:
        similarity_threshold = float(
            load_experiment_config()["content_similarity_threshold"]
        )
    if not math.isfinite(similarity_threshold) or not 0 <= similarity_threshold <= 1:
        raise ValueError("similarity_threshold must be finite and between 0 and 1")
    hash_a, hash_b = hashlib.sha256(raw_a).hexdigest(), hashlib.sha256(raw_b).hexdigest()
    text_a, dom_a, presentation_a, semantic_a = _extract(raw_a, mime_a)
    text_b, dom_b, presentation_b, semantic_b = _extract(raw_b, mime_b)
    normalized_a, normalized_b = _normalize_text(text_a), _normalize_text(text_b)
    matcher = SequenceMatcher(a=normalized_a.split(), b=normalized_b.split(), autojunk=False)
    additions: list[str] = []
    deletions: list[str] = []
    replacements: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert": additions.append(" ".join(normalized_b.split()[j1:j2]))
        elif tag == "delete": deletions.append(" ".join(normalized_a.split()[i1:i2]))
        elif tag == "replace":
            replacements.append({"before": " ".join(normalized_a.split()[i1:i2]),
                                 "after": " ".join(normalized_b.split()[j1:j2])})
    similarity = _tfidf_cosine(normalized_a, normalized_b)
    if hash_a == hash_b:
        label = "No Meaningful Change"
        rationale = "SHA-256 hashes are identical; payload bytes match."
    elif normalized_a == normalized_b:
        if semantic_a != semantic_b:
            label, rationale = "Substantive Content Change", "Visible text is equal but semantic DOM attributes (such as links or identifiers) changed."
        elif dom_a != dom_b or presentation_a != presentation_b:
            label, rationale = "Formatting-Only Change", "Visible text and semantic DOM attributes are equivalent; presentation or structure differs."
        else:
            label, rationale = "No Meaningful Change", "Normalized visible text and relevant DOM structure are equivalent."
    elif additions and not deletions and not replacements:
        label, rationale = "Content Addition", "The later capture contains inserted substantive text without removals or replacements."
    elif deletions and not additions and not replacements:
        label, rationale = "Content Deletion", "The later capture omits substantive text present in the earlier capture."
    else:
        label, rationale = "Substantive Content Change", "Existing text changed or the pair contains mixed additions and deletions."
    return {
        "change_id": str(uuid4()), "artifact_a": artifact_a, "artifact_b": artifact_b,
        "provenance_a": provenance_a or {}, "provenance_b": provenance_b or {},
        "classification": label, "rationale": rationale,
        "sha256_a": hash_a, "sha256_b": hash_b, "byte_identical": hash_a == hash_b,
        "normalized_text_equal": normalized_a == normalized_b,
        "dom_structure_equal": dom_a == dom_b,
        "presentation_equal": presentation_a == presentation_b,
        "semantic_dom_equal": semantic_a == semantic_b,
        "tfidf_cosine": round(similarity, 6), "similarity_threshold": similarity_threshold,
        "added_spans": additions, "deleted_spans": deletions, "replacements": replacements,
        "method": "sha256+normalized_text+dom_signature+pair_local_tfidf_cosine",
        "method_version": "1.0.0",
        "confidence_status": "rule_based_uncalibrated",
        "review_recommended": (
            normalized_a != normalized_b and similarity >= similarity_threshold
        ),
    }


class ContentChangeDetector:
    """Compare artifacts already stored by Algorithm 1 and persist provenance."""
    def __init__(self, database_path: str | Path = "data/hdfr.db") -> None:
        self.database_path = Path(database_path)
        self.storage = ArtifactStorage(str(self.database_path))
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS content_change_runs (
                    run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                    method_version TEXT NOT NULL, configuration_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS content_change_results (
                    run_id TEXT NOT NULL, change_id TEXT NOT NULL,
                    artifact_a TEXT NOT NULL, artifact_b TEXT NOT NULL,
                    classification TEXT NOT NULL, result_json TEXT NOT NULL,
                    PRIMARY KEY(run_id, change_id),
                    FOREIGN KEY(run_id) REFERENCES content_change_runs(run_id),
                    FOREIGN KEY(artifact_a) REFERENCES artifacts(artifact_id),
                    FOREIGN KEY(artifact_b) REFERENCES artifacts(artifact_id)
                );
            """)
            connection.commit()

    def compare_artifacts(self, artifact_a: str, artifact_b: str, *,
                          similarity_threshold: float | None = None) -> dict[str, Any]:
        rows = {str(row["artifact_id"]): row for row in self.storage.get_artifacts()}
        if artifact_a not in rows or artifact_b not in rows:
            raise KeyError("Both artifact IDs must exist in Algorithm 1 storage")
        row_a, row_b = rows[artifact_a], rows[artifact_b]
        path_a, path_b = row_a.get("storage_path"), row_b.get("storage_path")
        if not path_a or not Path(str(path_a)).is_file():
            raise FileNotFoundError(f"Payload for artifact {artifact_a} is unavailable")
        if not path_b or not Path(str(path_b)).is_file():
            raise FileNotFoundError(f"Payload for artifact {artifact_b} is unavailable")
        result = compare_content(Path(str(path_a)).read_bytes(), Path(str(path_b)).read_bytes(),
                                 mime_a=str(row_a.get("mime_type") or ""),
                                 mime_b=str(row_b.get("mime_type") or ""),
                                 similarity_threshold=similarity_threshold,
                                 artifact_a=artifact_a, artifact_b=artifact_b,
                                 provenance_a={key: row_a.get(key) for key in (
                                     "source", "source_uri", "archive_uri", "capture_time",
                                     "publication_time", "modification_time", "collection_time",
                                     "source_collection_time", "content_hash", "source_content_hash",
                                     "storage_path")},
                                 provenance_b={key: row_b.get(key) for key in (
                                     "source", "source_uri", "archive_uri", "capture_time",
                                     "publication_time", "modification_time", "collection_time",
                                     "source_collection_time", "content_hash", "source_content_hash",
                                     "storage_path")})
        source_uri_a = str(row_a.get("source_uri") or "")
        source_uri_b = str(row_b.get("source_uri") or "")
        host_a = (urlparse(source_uri_a).hostname or "").casefold()
        host_b = (urlparse(source_uri_b).hostname or "").casefold()
        result["resource_lineage_status"] = (
            "same_source_uri"
            if source_uri_a and source_uri_a == source_uri_b
            else "same_host_different_uri"
            if host_a and host_a == host_b
            else "cross_host_lineage_not_verified"
        )
        result["resource_lineage_note"] = (
            "Content differences are descriptive; different hosts require separate evidence that these captures represent the same resource lineage."
            if result["resource_lineage_status"] == "cross_host_lineage_not_verified"
            else "URI similarity is not proof of identity; verify resource continuity from evidence."
        )
        for suffix, row in (("a", row_a), ("b", row_b)):
            stored_hash = str(row.get("content_hash") or "").casefold()
            declared_hash = str(row.get("source_content_hash") or "").casefold()
            calculated_hash = result[f"sha256_{suffix}"]
            result[f"integrity_{suffix}"] = {
                "local_payload_vs_stored_hash": (
                    "verified" if stored_hash and calculated_hash == stored_hash
                    else "mismatch" if stored_hash else "unavailable"
                ),
                "source_manifest_vs_local_hash": (
                    "matches" if declared_hash and declared_hash == calculated_hash
                    else "differs" if declared_hash else "not_recorded"
                ),
                "meaning": "hash comparison assesses byte integrity against a reference only; it does not establish authenticity or reliability",
            }
        run_id = str(uuid4())
        result["run_id"] = run_id
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            with connection:
                connection.execute("INSERT INTO content_change_runs VALUES (?, ?, ?, ?)",
                                   (run_id, now, result["method_version"],
                                    json.dumps({"similarity_threshold": similarity_threshold}, sort_keys=True)))
                connection.execute("INSERT INTO content_change_results VALUES (?, ?, ?, ?, ?, ?)",
                                   (run_id, result["change_id"], artifact_a, artifact_b,
                                    result["classification"], json.dumps(result, sort_keys=True)))
                record_agent(connection, "agent:hdfr", "prov:SoftwareAgent", "HDFR")
                record_agent(connection, "agent:content-change", "prov:SoftwareAgent", "Content Change Detector")
                for artifact_id, row in ((artifact_a, row_a), (artifact_b, row_b)):
                    record_entity(
                        connection, f"artifact:{artifact_id}", "archived_artifact",
                        uri=row.get("archive_uri") or row.get("source_uri"),
                        sha256=row.get("content_hash"),
                        attributes={key: row.get(key) for key in (
                            "artifact_id", "source", "source_uri", "archive_uri",
                            "capture_time", "publication_time", "modification_time",
                            "event_time", "collection_time", "source_collection_time",
                            "content_hash", "source_content_hash", "storage_path")},
                    )
                output_id = f"change:{result['change_id']}"
                record_entity(connection, output_id, "content_change_result", attributes=result)
                record_activity(connection, f"activity:content-change:{run_id}", "content_comparison",
                                agent_id="agent:content-change",
                                used_entities=[f"artifact:{artifact_a}", f"artifact:{artifact_b}"],
                                generated_entities=[output_id],
                                started_at=now, ended_at=now,
                                attributes={"run_id": run_id, "method": result["method"],
                                            "threshold": similarity_threshold})
        return result
