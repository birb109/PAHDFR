"""Streamlit UI that runs Algorithm 1, then Algorithm 2 over its stored artifacts.

Algorithm 1 implementation is imported and called unchanged. Algorithm 2 reads
and writes the same SQLite database that Algorithm 1 uses.
"""

from __future__ import annotations

import json
import html
import os
from pathlib import Path
import re
import sqlite3
import sys
from datetime import datetime
from typing import Any

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.hdfr.collection.algorithm.algorithm1 import HistoricalArtifactCollector
from src.hdfr.collection.algorithm.algorithm2_pipeline import Algorithm2Pipeline
from src.hdfr.collection.algorithm.algorithm_3 import Algorithm3Pipeline
from src.hdfr.collection.algorithm.content_change import ContentChangeDetector
from src.hdfr.collection.algorithm.dataset_a_loader import DatasetALoader
from src.hdfr.collection.algorithm.dataset_b_loader import DatasetBLoader
from src.hdfr.app.dataset_b_review import render_dataset_b_review_tab
from src.hdfr.storage import ArtifactStorage

DATABASE_PATH = Path(os.getenv("HDFR_DATABASE_PATH", str(PROJECT_ROOT / "data" / "hdfr.db")))
ARTIFACT_DIRECTORY = Path(os.getenv(
    "HDFR_ARTIFACT_DIRECTORY", str(PROJECT_ROOT / "data" / "artifacts")
))

st.set_page_config(
    page_title="PAHDFR | Historical Footprint Reconstruction",
    page_icon="◼",
    layout="wide",
    initial_sidebar_state="collapsed",
)

BOOTSTRAP_CSS_PATH = PROJECT_ROOT / "node_modules" / "bootstrap" / "dist" / "css" / "bootstrap.min.css"
STYLESHEET_PATH = Path(__file__).with_name("styles.css")
HTML_LAYOUT_PATH = Path(__file__).with_name("layout.html")
bootstrap_css = (
    BOOTSTRAP_CSS_PATH.read_text(encoding="utf-8")
    if BOOTSTRAP_CSS_PATH.exists()
    else ""
)
st.markdown(
    "<style>" + bootstrap_css + "\n" + STYLESHEET_PATH.read_text(encoding="utf-8") + "</style>",
    unsafe_allow_html=True,
)


def _html_fragment(fragment_name: str, **values: str) -> str:
    """Load a named HTML template fragment and safely fill its text values."""
    layout = HTML_LAYOUT_PATH.read_text(encoding="utf-8")
    match = re.search(
        rf'<template\s+id="{re.escape(fragment_name)}">(.*?)</template>',
        layout,
        flags=re.DOTALL,
    )
    if match is None:
        raise ValueError(f"HTML fragment {fragment_name!r} is missing from {HTML_LAYOUT_PATH}")
    fragment = match.group(1).strip()
    for key, value in values.items():
        fragment = fragment.replace("{{ " + key + " }}", html.escape(value))
    return fragment


def _annotation_template(artifacts: list[dict[str, Any]], selected_ids: list[str]) -> str:
    """Make annotation rows keyed to real Algorithm 1 artifact IDs."""
    return json.dumps([
        {"artifact_id": artifact_id, "entities": []}
        for artifact_id in selected_ids
    ], indent=2, ensure_ascii=False)


def _artifact_label(artifact: dict[str, Any]) -> str:
    return (
        f"{artifact['artifact_id'][:12]} · {artifact.get('source', 'unknown')} · "
        f"{artifact.get('source_uri', '')} · {artifact.get('capture_time') or 'date unknown'}"
    )


def _latest_collection_artifact_ids() -> set[str] | None:
    """Get successful artifacts produced by the most recently saved Algorithm 1 run."""
    if not DATABASE_PATH.exists():
        return None
    with sqlite3.connect(DATABASE_PATH) as connection:
        latest = connection.execute(
            "SELECT started_at FROM collection_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        if latest is None:
            return None
        rows = connection.execute(
            "SELECT artifact_id FROM artifacts "
            "WHERE collection_status = 'success' AND collection_time >= ?",
            (latest[0],),
        ).fetchall()
    return {str(row[0]) for row in rows}


def _latest_collection_started_at() -> str | None:
    """Return the start time used to scope downstream runs to the current collection."""
    if not DATABASE_PATH.exists():
        return None
    with sqlite3.connect(DATABASE_PATH) as connection:
        latest = connection.execute(
            "SELECT started_at FROM collection_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
    return str(latest[0]) if latest and latest[0] else None


with st.container():
    st.markdown(_html_fragment("hero"), unsafe_allow_html=True)

collection_tab, algorithm2_tab, artifact_tab, algorithm3_tab, change_tab, dataset_b_review_tab = st.tabs([
    "Algorithm 1 · Collect artifacts",
    "Algorithm 2 · Correlate entities",
    "Algorithm 1 · Stored artifacts",
    "Algorithm 3 · Reconstruct timeline",
    "Content change detection",
    "Dataset B · Review & integrity",
])

with collection_tab:
    st.subheader("Algorithm 1: Historical Artifact Discovery and Collection")
    st.caption(f"Algorithm 1 storage: `{DATABASE_PATH}`")

    with st.expander("Import local Dataset A benchmark"):
        dataset_a_dir = PROJECT_ROOT / "data" / "dataset_a"
        st.write(
            "Dataset A contains local HTML snapshots and CSV metadata. This imports the 720 "
            "benchmark artifacts into the shared database; it does not call archive APIs."
        )
        st.caption(f"Dataset directory: `{dataset_a_dir}`")
        if st.button("Import Dataset A into artifact storage", key="import_dataset_a"):
            st.session_state.pop("algorithm2_result", None)
            st.session_state.pop("algorithm3_result", None)
            st.session_state["algorithm2_selected_artifacts"] = []
            st.session_state.pop("algorithm2_annotation_json", None)
            st.session_state.pop("algorithm2_extraction_errors", None)
            try:
                dataset_result = DatasetALoader(
                    dataset_dir=dataset_a_dir,
                    database_path=DATABASE_PATH,
                ).import_dataset()
                st.session_state["algorithm1_result"] = dataset_result
                st.success(
                    f"Imported and verified {dataset_result['collected_count']} Dataset A HTML artifacts."
                )
                refreshed = dataset_result.get("updated_records", [])
                if refreshed:
                    st.warning(
                        f"Updated {len(refreshed)} existing Dataset A database record(s) using the same "
                        "verified archive capture URI and local payload path. Previous and imported metadata "
                        "and hashes were recorded in the database. Dataset files were not changed."
                    )
            except (OSError, ValueError, sqlite3.Error) as exc:
                st.error(f"Dataset A import failed: {exc}")
    
    with st.expander("Import local Dataset B archival benchmark"):
        dataset_b_dir = PROJECT_ROOT / "data" / "dataset_b"
        st.write(
            "Dataset B contains real public-archive captures collected from the Wayback Machine "
            "and Common Crawl. Run scripts/collect_dataset_b.py first; this action checks local "
            "files and imports them into the shared artifact store. Exact local and manifest "
            "hashes are always retained. CRLF/LF-only differences are identified separately "
            "when they can be verified; unresolved differences remain warnings."
        )
        st.caption(f"Dataset directory: `{dataset_b_dir}`")
        if st.button("Import Dataset B into artifact storage", key="import_dataset_b"):
            st.session_state.pop("algorithm2_result", None)
            st.session_state.pop("algorithm3_result", None)
            st.session_state["algorithm2_selected_artifacts"] = []
            st.session_state.pop("algorithm2_annotation_json", None)
            st.session_state.pop("algorithm2_extraction_errors", None)
            try:
                dataset_result = DatasetBLoader(
                    dataset_dir=dataset_b_dir,
                    database_path=DATABASE_PATH,
                ).import_dataset()
                st.session_state["algorithm1_result"] = dataset_result
                st.success(
                    f"Imported {dataset_result['collected_count']} Dataset B HTML artifacts."
                )
                hash_warnings = dataset_result.get("integrity_warnings", [])
                integrity_notes = dataset_result.get("integrity_notes", [])
                if integrity_notes:
                    st.info(
                        f"{len(integrity_notes)} file(s) have verified line-ending-only "
                        "differences. Their exact local hashes and manifest hashes are both "
                        "preserved; these files were not modified."
                    )
                    with st.expander("Dataset B verified line-ending differences"):
                        st.dataframe(integrity_notes, use_container_width=True, hide_index=True)
                if hash_warnings:
                    st.warning(
                        f"{len(hash_warnings)} file(s) still have an unresolved difference from "
                        "the Dataset B manifest hash. They were imported with both hashes "
                        "preserved; review these records before relying on their integrity."
                    )
                    with st.expander("Unresolved Dataset B integrity differences"):
                        st.dataframe(hash_warnings, use_container_width=True, hide_index=True)
            except (OSError, ValueError, sqlite3.Error) as exc:
                st.error(f"Dataset B import failed: {exc}")

    with st.form("algorithm1_collection_form"):
        target_url = st.text_input("Target URL", placeholder="https://example.org/about")

        sources = st.multiselect(
            "Archive sources",
            options=["wayback", "common_crawl"],
            default=["wayback", "common_crawl"],
        )

        col1, col2, col3 = st.columns(3)

        from_date = col1.text_input(
            "Wayback from date (YYYYMMDD, optional)",
            placeholder="20200101",
            help="Enter exactly 8 digits, for example 20200101. Leave blank for no lower date limit.",
        )

        to_date = col2.text_input(
            "Wayback to date (YYYYMMDD, optional)",
            placeholder="20251231",
            help="Enter exactly 8 digits, for example 20251231. Leave blank for no upper date limit.",
        )

        common_crawl_index = col3.text_input(
            "Common Crawl index", value="CC-MAIN-2025-30"
        )

        max_snapshots = st.number_input(
            "Maximum snapshots to retrieve",
            min_value=1,
            max_value=500,
            value=20,
            step=1,
            help=(
                "Maximum number of discovered archived captures selected for retrieval. "
                "The selection is distributed chronologically. Use 20, 50, or 100 for experiments."
            ),
        )

        crawl_site = st.checkbox(
            "Discover and crawl same-domain links",
            value=False,
            help=(
                "Reads public HTML pages only to find internal links, stays on the starting host, "
                "respects robots.txt, and searches the selected archives for each discovered URL. "
                "Live page content is not stored."
            ),
        )

        crawl_col1, crawl_col2 = st.columns(2)

        max_crawl_pages = crawl_col1.number_input(
            "Maximum pages to discover",
            min_value=1,
            max_value=100,
            value=25,
            step=1,
            disabled=not crawl_site,
            help="Includes the starting URL. Use a small limit for initial tests.",
        )

        crawl_depth = crawl_col2.number_input(
            "Link depth",
            min_value=0,
            max_value=5,
            value=5,
            step=1,
            disabled=not crawl_site,
            help="Depth 0 searches only the starting page; depth 1 also searches its direct links.",
        )

        run_algorithm1 = st.form_submit_button("Run Algorithm 1", type="primary",)

    if run_algorithm1:
        st.session_state.pop("algorithm1_result", None)
        st.session_state.pop("algorithm2_result", None)
        st.session_state.pop("algorithm3_result", None)
        st.session_state["algorithm2_selected_artifacts"] = []
        st.session_state.pop("algorithm2_annotation_json", None)
        st.session_state.pop("algorithm2_extraction_errors", None)
        collector: HistoricalArtifactCollector | None = None
        try:
            from_value = from_date.strip() or None
            to_value = to_date.strip() or None
            for field_name, date_value in (("from date", from_value), ("to date", to_value)):
                if date_value is not None:
                    if not re.fullmatch(r"\d{8}", date_value):
                        raise ValueError(
                            f"Wayback {field_name} must be exactly 8 digits in YYYYMMDD format "
                            "(for example, 20200101)."
                        )
                    try:
                        datetime.strptime(date_value, "%Y%m%d")
                    except ValueError as exc:
                        raise ValueError(
                            f"Wayback {field_name} is not a valid calendar date. "
                            "Use YYYYMMDD, for example 20200101."
                        ) from exc
            if from_value and to_value and from_value > to_value:
                raise ValueError("Wayback from date must be on or before the to date.")
            collector = HistoricalArtifactCollector(
                storage_dir=str(ARTIFACT_DIRECTORY),
                database_path=str(DATABASE_PATH),
            )
            loading_text = (
                f"Discovering up to {int(max_crawl_pages)} same-host pages and checking archive captures..."
                if crawl_site else "Checking archive captures for the target URL..."
            )
            with st.spinner(loading_text):
                result = collector.run(
                    target_url=target_url.strip(),
                    sources=sources,
                    from_date=from_value,
                    to_date=to_value,
                    common_crawl_index=common_crawl_index.strip() or "CC-MAIN-2025-30",
                    crawl_site=crawl_site,
                    max_crawl_pages=int(max_crawl_pages),
                    crawl_depth=int(crawl_depth),
                    max_snapshots=int(max_snapshots),
                )
            st.session_state["algorithm1_result"] = result
            success_message = (
                f"Algorithm 1 finished: {result['collected_count']} artifact(s) stored, "
                f"from {result['selected_count']} selected out of "
                f"{result['discovered_count']} discovered."
            )
            with st.container():
                st.markdown(
                    _html_fragment("collection-success", message=success_message),
                    unsafe_allow_html=True,
                )
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.error(f"Algorithm 1 could not complete: {exc}")
        finally:
            if collector is not None:
                collector.session.close()

    collection_result: dict[str, Any] | None = st.session_state.get("algorithm1_result")
    if collection_result:
        st.divider()
        if collection_result.get("dataset_a_import"):
            st.caption(
                "Counts represent local Dataset A snapshot files validated and imported into "
                "Algorithm 1 storage; no online archive crawl was performed."
            )
        elif collection_result.get("crawl_enabled"):
            st.caption(
                f"Link discovery found {collection_result.get('crawl_page_count', 1)} same-domain "
                "page URL(s). Counts below represent archived captures of those URLs, not a count "
                "of books or other entities. Identical Wayback content is collapsed during discovery."
            )
        else:
            st.caption(
                "Counts represent archived captures of the exact URL entered, not the number of "
                "books or pages on that site. Enable same-domain link discovery to search linked "
                "pages. Identical Wayback content is collapsed during discovery."
            )
        discovered_count = int(collection_result.get("discovered_count", 0) or 0)
        collected_count = int(collection_result.get("collected_count", 0) or 0)
        selected_count = collection_result.get("selected_count")
        if selected_count is None:
            # Older Dataset A results can remain in Streamlit session state
            # after the importer schema is updated or the app is rerun.
            selected_count = (
                discovered_count if collection_result.get("dataset_a_import")
                else collected_count
            )
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Artifacts discovered", discovered_count)
        m2.metric("Artifacts selected", selected_count)
        m3.metric("Artifacts stored", collected_count)
        m4.metric("Collection errors", int(collection_result.get("failed_count", 0) or 0))
        if collection_result.get("artifacts"):
            st.dataframe([{
                "artifact_id": item.get("artifact_id"),
                "source": item.get("source"),
                "source_uri": item.get("source_uri"),
                "capture_time": item.get("capture_time"),
                "content_hash": item.get("content_hash"),
                "storage_path": item.get("storage_path"),
            } for item in collection_result["artifacts"]], use_container_width=True, hide_index=True)
        if collection_result.get("errors"):
            with st.expander("Algorithm 1 errors"):
                st.dataframe(collection_result["errors"], use_container_width=True, hide_index=True)

with algorithm2_tab:
    st.subheader("Algorithm 2: Temporal-Aware Entity Correlation")
    st.write(
        "Algorithm 2 reads artifact IDs, source URLs, archive URIs, capture times, and content "
        "hashes directly from Algorithm 1's SQLite `artifacts` table. Use the extraction button "
        "to populate entity candidates from archived HTML, review the JSON annotations, then run "
        "correlation. Algorithm 1 preserves the artifacts but does not itself extract entities."
    )
    pipeline = Algorithm2Pipeline(DATABASE_PATH)
    all_available = pipeline.available_artifacts()
    latest_artifact_ids = _latest_collection_artifact_ids()
    available = (
        [row for row in all_available if str(row["artifact_id"]) in latest_artifact_ids]
        if latest_artifact_ids is not None else all_available
    )
    if not available:
        if all_available and latest_artifact_ids is not None:
            st.info(
                "The latest Algorithm 1 run did not store artifacts. Older artifacts remain in "
                "the database for provenance, but are cleared from this correlation selector."
            )
        else:
            st.info("No successful Algorithm 1 artifacts are stored yet. Run Algorithm 1 first.")
    else:
        if latest_artifact_ids is not None:
            st.caption(
                "This selector shows artifacts from the latest Algorithm 1 run. Earlier artifacts "
                "remain in the stored-artifacts view for provenance."
            )
        id_to_artifact = {str(row["artifact_id"]): row for row in available}
        if st.button(
            "Select all displayed artifacts",
            key="algorithm2_select_all_artifacts",
        ):
            st.session_state["algorithm2_selected_artifacts"] = list(id_to_artifact)
            st.rerun()
        selected_ids = st.multiselect(
            "Select Algorithm 1 artifacts to correlate",
            options=list(id_to_artifact),
            format_func=lambda artifact_id: _artifact_label(id_to_artifact[artifact_id]),
            default=[],
            key="algorithm2_selected_artifacts",
        )
        if st.session_state.get("algorithm2_page_preview_selection") != list(selected_ids):
            st.session_state["algorithm2_page_preview_selection"] = list(selected_ids)
            st.session_state["algorithm2_show_all_page_previews"] = False
        st.caption(
            "Algorithm 2 can extract candidate entities from the saved HTML using structured "
            "metadata and headings. Review the candidates before correlation; this lightweight "
            "extractor may miss entities mentioned only in page prose."
        )
        show_all_pages_key = "algorithm2_show_all_page_previews"
        show_all_pages = bool(st.session_state.get(show_all_pages_key, False))
        if len(selected_ids) > 10:
            page_button_label = "Show 10" if show_all_pages else f"Show all {len(selected_ids)} stored contents"
            if st.button(page_button_label, key="algorithm2_toggle_all_page_previews"):
                show_all_pages = not show_all_pages
                st.session_state[show_all_pages_key] = show_all_pages
        visible_page_ids = selected_ids if show_all_pages else selected_ids[:10]
        if selected_ids:
            st.caption(f"Showing {len(visible_page_ids)} of {len(selected_ids)} selected stored page contents.")
        for artifact_id in visible_page_ids:
            with st.expander(f"Review stored page content · {artifact_id[:16]}"):
                try:
                    st.text(pipeline.artifact_text_preview(artifact_id))
                except (OSError, KeyError, ValueError) as exc:
                    st.warning(f"Could not read this Algorithm 1 payload: {exc}")
        template = _annotation_template(available, selected_ids)
        if st.button(
            "Extract entities from selected artifacts",
            disabled=not selected_ids,
            key="algorithm2_extract_entities",
        ):
            with st.spinner("Extracting entity candidates from saved archived HTML..."):
                extracted, extraction_errors = pipeline.extract_entity_annotations(selected_ids)
            st.session_state["algorithm2_annotation_json"] = json.dumps(
                extracted, indent=2, ensure_ascii=False,
            )
            st.session_state["algorithm2_extraction_errors"] = extraction_errors
            candidate_count = sum(len(item["entities"]) for item in extracted)
            st.success(f"Extracted {candidate_count} entity candidate(s) from {len(selected_ids)} artifact(s).")
            if candidate_count == 0:
                st.info(
                    "No candidates were found in the supported HTML metadata or headings. "
                    "You can still add entities manually in the JSON editor below."
                )
        extraction_errors = st.session_state.get("algorithm2_extraction_errors", [])
        if extraction_errors:
            with st.expander("Entity extraction notes"):
                st.dataframe(extraction_errors, use_container_width=True, hide_index=True)
        annotation_json = st.text_area(
            "Entity annotations (JSON)",
            value=template,
            height=300,
            key="algorithm2_annotation_json",
            help=(
                'Each item: {"artifact_id":"...","entities":[{"entity_type":"organization",'
                '"attributes":{"name":"..."},"event_time":null,"extraction_confidence":0.9}]}'
            ),
        )
        setting_cols = st.columns([1, 1, 1, 1, 2])
        threshold = setting_cols[0].number_input(
            "Correlation threshold", min_value=0.0, max_value=1.0,
            value=0.72, step=0.01,
            help="Exploratory UI operating point, not test-set optimized. Pairs near the threshold are sent for review.",
        )
        half_life_days = setting_cols[1].number_input(
            "Temporal half-life (days)", min_value=1, max_value=36500,
            value=365, step=30,
            help="Controls the weak capture-time context feature. It never replaces event time.",
        )
        temporal_weight = setting_cols[2].number_input(
            "Temporal feature weight", min_value=0.0, max_value=0.5,
            value=0.15, step=0.05,
            help="Maximum share of the pair score contributed by available temporal evidence; missing time is omitted.",
        )
        cluster_strategy = setting_cols[3].selectbox(
            "Cluster strategy", ["contradiction_aware", "connected_components"],
            help="Contradiction-aware merging rejects bridge merges when known cross-cluster evidence is ambiguous or conflicting. Connected components is retained as a baseline.",
        )
        setting_cols[4].caption("UI defaults are exploratory. Compare parameter settings on development labels; do not choose them from held-out test performance.")
        with st.container(key="algorithm2_run_button"):
            run_algorithm2 = st.button(
                "Run Algorithm 2 on Algorithm 1 data",
                type="primary",
                disabled=not selected_ids,
            )
        if run_algorithm2:
            try:
                annotations = json.loads(annotation_json)
                if not isinstance(annotations, list):
                    raise ValueError("Entity annotations must be a JSON array.")
                annotation_artifact_ids = {
                    str(item.get("artifact_id", ""))
                    for item in annotations if isinstance(item, dict)
                }
                unknown_selected = annotation_artifact_ids - set(selected_ids)
                if unknown_selected:
                    raise ValueError(
                        "Annotations must reference only the selected Algorithm 1 artifacts: "
                        + ", ".join(sorted(unknown_selected))
                    )
                with st.spinner(
                    f"Correlating entities from {len(selected_ids)} artifacts and saving evidence..."
                ):
                    run = pipeline.run(
                        annotations,
                        threshold=float(threshold),
                        half_life_days=float(half_life_days),
                        temporal_weight=float(temporal_weight),
                        cluster_strategy=str(cluster_strategy),
                    )
                st.session_state.pop("algorithm3_result", None)
                st.session_state["algorithm3_source_run_id"] = run.run_id
                st.session_state["algorithm2_result"] = {
                    "run_id": run.run_id,
                    "artifact_count": len(selected_ids),
                    "observation_count": run.observation_count,
                    "clusters": run.result.clusters,
                    "pair_evidence": run.result.pair_evidence,
                    "errors": run.result.errors,
                    "configuration": {
                        "threshold": float(threshold),
                        "half_life_days": float(half_life_days),
                        "temporal_weight": float(temporal_weight),
                        "cluster_strategy": str(cluster_strategy),
                    },
                }
            except (ValueError, TypeError, sqlite3.Error) as exc:
                st.error(f"Algorithm 2 could not complete: {exc}")

    algorithm2_result: dict[str, Any] | None = st.session_state.get("algorithm2_result")
    if algorithm2_result:
        st.divider()
        st.caption(f"Saved Algorithm 2 run: `{algorithm2_result['run_id']}` in `{DATABASE_PATH}`")
        a, b = st.columns(2)
        a.metric("Selected source artifacts", algorithm2_result["artifact_count"])
        b.metric("Entity observations", algorithm2_result["observation_count"])
        if algorithm2_result["observation_count"] == 0:
            st.info(
                "No entity observations were provided. Add one or more entity objects to the "
                "`entities` array for each selected artifact; selecting artifacts alone does not "
                "create observations."
            )
        st.markdown("#### Candidate entity clusters")
        st.json(algorithm2_result["clusters"])
        review_pairs = [
            row for row in algorithm2_result["pair_evidence"]
            if row.get("decision") == "review"
        ]
        st.markdown(f"#### Review pairs ({len(review_pairs)})")
        if review_pairs:
            with st.expander("How the correlation score is calculated"):
                st.markdown(
                    "When temporal evidence is available: "
                    "`extraction confidence × ((1 − temporal weight) × identity score + "
                    "temporal weight × temporal score)`."
                )
                st.markdown(
                    "When temporal evidence is unavailable: "
                    "`extraction confidence × identity score`."
                )
                st.caption(
                    "The raw formula remains stored with each pair for reproducibility; "
                    "it is omitted from this table to keep the review rows readable."
                )
            show_all_key = f"algorithm2_show_all_reviews_{algorithm2_result['run_id']}"
            show_all_reviews = bool(st.session_state.get(show_all_key, False))
            if len(review_pairs) > 10:
                button_label = "Show 10" if show_all_reviews else f"See all {len(review_pairs)} review pairs"
                if st.button(button_label, key=f"{show_all_key}_toggle"):
                    show_all_reviews = not show_all_reviews
                    st.session_state[show_all_key] = show_all_reviews
            visible_review_pairs = review_pairs if show_all_reviews else review_pairs[:10]
            st.caption(
                f"Showing {len(visible_review_pairs)} of {len(review_pairs)} review pairs."
            )
            review_table_rows = []
            for row in visible_review_pairs:
                display_row = {
                    key: value for key, value in row.items() if key != "score_formula"
                }
                # The empty list alone is ambiguous: it can mean no conflict
                # was found, or that older saved runs did not record which
                # stable identifiers were actually comparable.
                display_row["contradictory_attributes"] = row.get(
                    "contradiction_assessment",
                    ", ".join(row.get("contradictory_attributes") or [])
                    or "Not assessed in this saved run",
                )
                review_table_rows.append(display_row)
            st.dataframe(review_table_rows, use_container_width=True, hide_index=True)
        else:
            st.info("No entity pairs require review in this run.")
        if algorithm2_result["errors"]:
            with st.expander("Annotation and processing errors"):
                st.dataframe(algorithm2_result["errors"], use_container_width=True, hide_index=True)

    try:
        recent_runs = pipeline.recent_runs()
        if recent_runs:
            with st.expander("Recent Algorithm 2 runs saved in the Algorithm 1 database"):
                st.dataframe(recent_runs, use_container_width=True, hide_index=True)
    except sqlite3.Error as exc:
        st.warning(f"Could not read Algorithm 2 run history: {exc}")

with artifact_tab:
    st.subheader("Artifacts stored by Algorithm 1")
    st.caption(f"Shared Algorithm 1 / Algorithm 2 database: `{DATABASE_PATH}`")
    st.caption("This table lists every successfully stored artifact; there is no three-artifact display limit.")
    try:
        stored_artifacts = Algorithm2Pipeline(DATABASE_PATH).available_artifacts()
        if not stored_artifacts:
            st.info("No successful Algorithm 1 artifacts are stored yet.")
        else:
            st.metric("Available artifacts", len(stored_artifacts))
            st.dataframe([{
                "artifact_id": row.get("artifact_id"),
                "source": row.get("source"),
                "source_uri": row.get("source_uri"),
                "archive_uri": row.get("archive_uri"),
                "capture_time": row.get("capture_time"),
                "content_hash": row.get("content_hash"),
                "storage_path": row.get("storage_path"),
            } for row in stored_artifacts], use_container_width=True, hide_index=True)
    except sqlite3.Error as exc:
        st.error(f"Could not read Algorithm 1 storage: {exc}")

with algorithm3_tab:
    st.subheader("Algorithm 3: Evidence-Based Timeline Reconstruction")
    st.write(
        "Choose an Algorithm 2 `run_id` created from the latest Algorithm 1 collection. Algorithm 3 "
        "loads only that run's observations and clusters, resolves them to the stored artifacts, "
        "reconstructs evidence timelines, and saves its own result tables in the same SQLite database. "
        "Older runs remain available in run history for reproducibility."
    )
    try:
        algorithm3_pipeline = Algorithm3Pipeline(DATABASE_PATH)
        algorithm2_runs = algorithm3_pipeline.available_algorithm2_runs()
        usable_runs = [
            row for row in algorithm2_runs
            if int(row.get("observation_count") or 0) > 0
        ]
        selected_algorithm2_run: str | None = None
        latest_collection_started_at = _latest_collection_started_at()
        if latest_collection_started_at:
            usable_runs = [
                row for row in usable_runs
                if str(row.get("created_at") or "") >= latest_collection_started_at
            ]
        if not usable_runs:
            st.info(
                "No Algorithm 2 run with observations exists for the latest Algorithm 1 collection. "
                "Import or collect artifacts, extract entities, and run Algorithm 2 first."
            )
        else:
            algorithm2_run_labels = {
                row["run_id"]: (
                    f"{row['run_id']} · {row['observation_count']} observations"
                )
                for row in usable_runs
            }
            selected_algorithm2_run = st.selectbox(
                "Algorithm 2 run_id",
                options=[row["run_id"] for row in usable_runs],
                format_func=lambda run_id: algorithm2_run_labels[run_id],
                key="algorithm3_source_run_id",
            )
            minimum_evidence_confidence = st.slider(
                "Minimum evidence confidence",
                min_value=0.0,
                max_value=1.0,
                value=0.5,
                step=0.05,
            )
            if st.button("Run Algorithm 3", type="primary", key="run_algorithm3"):
                with st.spinner("Reconstructing timelines and validating evidence..."):
                    reconstruction = algorithm3_pipeline.run(
                        selected_algorithm2_run,
                        minimum_evidence_confidence=float(minimum_evidence_confidence),
                    )
                st.session_state["algorithm3_result"] = {
                    "metadata": reconstruction.metadata,
                    "timelines": reconstruction.timelines,
                    "unresolved_claims": reconstruction.unresolved_claims,
                    "validation_report": reconstruction.validation_report,
                    "errors": reconstruction.errors,
                }

        algorithm3_result = st.session_state.get("algorithm3_result")
        if (
            algorithm3_result
            and selected_algorithm2_run
            != algorithm3_result.get("metadata", {}).get("algorithm2_run_id")
        ):
            st.session_state.pop("algorithm3_result", None)
            algorithm3_result = None
        if algorithm3_result:
            metadata = algorithm3_result["metadata"]
            st.divider()
            st.caption(
                f"Saved Algorithm 3 run `{metadata.get('algorithm3_run_id')}` from Algorithm 2 "
                f"run `{metadata.get('algorithm2_run_id')}` to `{DATABASE_PATH}`."
            )
            metric_cols = st.columns(4)
            metric_cols[0].metric("Artifacts", metadata.get("artifact_count", 0))
            metric_cols[1].metric("Observations", metadata.get("observation_count", 0))
            metric_cols[2].metric("Entity clusters", metadata.get("cluster_count", 0))
            metric_cols[3].metric("Candidate timelines", len(algorithm3_result["timelines"]))
            with st.expander("Reconstructed timelines", expanded=True):
                st.json(algorithm3_result["timelines"])
            with st.expander("Unresolved temporal claims"):
                st.json(algorithm3_result["unresolved_claims"])
            with st.expander("Evidence validation"):
                validation_rows = algorithm3_result.get("validation_report") or []
                # Artifact-integrity checks and timeline checks have different
                # schemas. Combining them into one dataframe makes the fields
                # for the other record types appear as misleading `None`s.
                artifact_checks = [
                    row for row in validation_rows
                    if row.get("validation_type") == "artifact_integrity"
                    or (not row.get("validation_type") and row.get("artifact_id"))
                ]
                event_checks = [
                    row for row in validation_rows
                    if row.get("validation_type") == "timeline_event"
                ]
                order_checks = [
                    row for row in validation_rows
                    if row.get("validation_type") == "timeline_order"
                ]
                unresolved_checks = [
                    row for row in validation_rows
                    if row.get("validation_type") == "unresolved_claim"
                ]
                known_types = {
                    "artifact_integrity", "timeline_event", "timeline_order", "unresolved_claim"
                }
                other_checks = [
                    row for row in validation_rows
                    if row.get("validation_type") not in known_types
                    and not (not row.get("validation_type") and row.get("artifact_id"))
                ]

                st.caption(
                    "Validation records are separated by type. Dataset A artifacts do not "
                    "contain timeline-validation columns; those checks are generated by Algorithm 3."
                )
                if artifact_checks:
                    st.markdown(f"**Artifact integrity ({len(artifact_checks)})**")
                    artifact_columns = [
                        "artifact_id", "valid_provenance", "missing_fields", "integrity_status",
                        "source_hash_status", "stored_hash", "calculated_hash", "message",
                    ]
                    st.dataframe(
                        [{key: row.get(key) for key in artifact_columns} for row in artifact_checks],
                        use_container_width=True,
                        hide_index=True,
                    )
                if event_checks:
                    st.markdown(f"**Event validation ({len(event_checks)})**")
                    event_columns = [
                        "event_id", "entity_cluster_id", "validation_status", "checks",
                        "issues", "interpretation",
                    ]
                    st.dataframe(
                        [{key: row.get(key) for key in event_columns} for row in event_checks],
                        use_container_width=True,
                        hide_index=True,
                    )
                if order_checks:
                    st.markdown(f"**Timeline-order validation ({len(order_checks)})**")
                    order_columns = [
                        "entity_cluster_id", "validation_status", "basis", "known_event_count", "issues",
                    ]
                    st.dataframe(
                        [{key: row.get(key) for key in order_columns} for row in order_checks],
                        use_container_width=True,
                        hide_index=True,
                    )
                if unresolved_checks:
                    st.markdown(f"**Unresolved-claim validation ({len(unresolved_checks)})**")
                    claim_columns = [
                        "claim_id", "validation_status", "checks", "issues", "interpretation",
                    ]
                    st.dataframe(
                        [{key: row.get(key) for key in claim_columns} for row in unresolved_checks],
                        use_container_width=True,
                        hide_index=True,
                    )
                if other_checks:
                    st.markdown(f"**Other validation records ({len(other_checks)})**")
                    st.dataframe(other_checks, use_container_width=True, hide_index=True)
                if not validation_rows:
                    st.info("This saved run has no validation records. Rerun Algorithm 3 to generate them.")
            if algorithm3_result["errors"]:
                with st.expander("Algorithm 3 errors"):
                    st.dataframe(algorithm3_result["errors"], use_container_width=True, hide_index=True)

        recent_algorithm3_runs = algorithm3_pipeline.recent_runs()
        if recent_algorithm3_runs:
            with st.expander("Recent Algorithm 3 runs"):
                st.dataframe(recent_algorithm3_runs, use_container_width=True, hide_index=True)
    except (sqlite3.Error, ValueError, OSError) as exc:
        st.error(f"Algorithm 3 could not load or run: {exc}")

with change_tab:
    st.header("Content-Aware Change Detection")
    st.caption(
        "Compare two stored Algorithm 1 captures. Hash equality checks byte integrity; "
        "text and DOM comparisons classify visible changes. A hash does not prove authenticity or factual reliability."
    )
    available_change_artifacts = Algorithm2Pipeline(DATABASE_PATH).available_artifacts()
    if len(available_change_artifacts) < 2:
        st.info("Collect or import at least two successful Algorithm 1 artifacts to compare versions.")
    else:
        change_options = {
            f"{item.get('capture_time') or 'undated'} · {item.get('source_uri') or item['artifact_id']} · {item['artifact_id']}": str(item["artifact_id"])
            for item in available_change_artifacts
        }
        change_cols = st.columns(2)
        labels = list(change_options)
        earlier_label = change_cols[0].selectbox("Earlier / left artifact", labels, key="change_artifact_a")
        later_label = change_cols[1].selectbox(
            "Later / right artifact", labels,
            index=1 if len(labels) > 1 else 0, key="change_artifact_b",
        )
        similarity_threshold = st.number_input(
            "TF-IDF review threshold", min_value=0.0, max_value=1.0,
            value=0.92, step=0.01,
            help="Flags a high-similarity pair that still has text changes for manual review; it does not override span-based class rules.",
        )
        if st.button("Compare selected captures", type="primary", key="compare_content_changes"):
            artifact_a, artifact_b = change_options[earlier_label], change_options[later_label]
            if artifact_a == artifact_b:
                st.error("Choose two different artifact records.")
            else:
                try:
                    st.session_state["content_change_result"] = ContentChangeDetector(DATABASE_PATH).compare_artifacts(
                        artifact_a, artifact_b, similarity_threshold=float(similarity_threshold)
                    )
                except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
                    st.error(f"Content comparison failed: {exc}")
        change_result = st.session_state.get("content_change_result")
        if change_result:
            st.caption(f"Saved content comparison run: `{change_result.get('run_id')}`")
            st.metric("Change class", change_result["classification"])
            st.write(change_result["rationale"])
            if change_result.get("resource_lineage_status") == "cross_host_lineage_not_verified":
                st.warning(change_result["resource_lineage_note"])
            st.json(change_result)

with dataset_b_review_tab:
    render_dataset_b_review_tab(
        PROJECT_ROOT / "data" / "dataset_b",
        DATABASE_PATH,
    )

st.divider()
st.caption(
    "Algorithm 1 can collect archive captures or import Dataset A. Algorithms 2 and 3 save "
    "provenance-linked runs in the shared SQLite database."
)
