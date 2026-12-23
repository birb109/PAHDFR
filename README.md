# PAHDFR

**Provenance-Aware Historical Digital Footprint Reconstruction: A Temporal OSINT Framework with Evidence Correlation and Reproducible Evaluation**

PAHDFR is a research prototype for collecting historical web captures, preserving their provenance, extracting entity observations, correlating observations across time, and reconstructing evidence-linked timelines.

The current application provides a Streamlit interface and a shared SQLite store for three stages:

1. **Algorithm 1 — Historical Artifact Discovery and Collection:** search Wayback Machine and Common Crawl for captures, optionally discover same-host links, retrieve selected archived content, hash it, and store artifact metadata.
2. **Algorithm 2 — Temporal-Aware Entity Correlation:** read Algorithm 1 artifacts, extract candidate entities from saved HTML, allow annotation review/editing, compare observations, and persist pair evidence and entity clusters.
3. **Algorithm 3 — Evidence-Based Timeline Reconstruction:** read one Algorithm 2 run, keep event dates distinct from capture/publication/modification/collection dates, validate artifact integrity and provenance, and persist event claims and unresolved claims.
4. **Content-Aware Change Detection:** compare stored artifacts using SHA-256, normalized text, DOM signatures, changed spans, and pair-local TF-IDF; persist the result and provenance.

## Current implementation scope

- Algorithm 1 supports the Wayback Machine and Common Crawl. The UI can search a single URL or discover same-host links before checking archives. Link discovery reads public pages to find URLs; it does not save the live page content.
- Algorithm 1 selects at most 500 discovered captures for retrieval (20 by default), distributing selections across capture time. A discovered capture is not necessarily a stored artifact; retrieval or storage can fail.
- Algorithm 2's HTML extractor is a lightweight rule-based candidate extractor. It uses structured metadata and selected page elements; it is not a general-purpose statistical NER model. Review its JSON candidates before correlation. Matching uses multiple name/alias/identifier/host candidate blocks, weighted attribute similarity, a bounded temporal feature, an ambiguity band, and contradiction-aware clustering. Scores remain heuristic and require benchmark evaluation.
- Algorithm 3 processes the selected Algorithm 2 `run_id`. In the UI, the run selector is scoped to Algorithm 2 runs created after the latest Algorithm 1 collection. Older records remain in run history, but are not combined into the current result.
- Algorithm 3 does not treat archive capture time as event time. When an explicit event date is unavailable, the claim is retained as unresolved rather than assigning the capture date as the event date.
- Confidence values are heuristic scores, not calibrated probabilities.
- Algorithm 3 distinguishes supported-by-evidence, conflicting-evidence, insufficient-evidence, and event-time-unknown claims. SHA-256 checks byte integrity against a reference hash; it does not establish source authenticity or factual reliability.
- Algorithm 3 accepts optional `evidence_polarity` or `claim_polarity` values (`supports`, `contradicts`, `mentions`) in observation attributes. Missing polarity defaults to `mentions`, so unclassified observations are not silently treated as confirmation. Event grouping remains an exact-description/date baseline, so semantic grouping ambiguity requires review.
- Content-change labels are rule-based; the TF-IDF score is a review signal, not a calibrated probability.
- Dataset A ground-truth labels are available for evaluation, but the main UI and sequential runner do not yet calculate benchmark precision/recall or run ablation studies automatically.
- Algorithm 2 sensitivity analysis reports a full parameter grid and does not choose a best setting. Keep held-out test labels out of parameter selection.

## Requirements

- Python 3.10 or newer is recommended.
- Node.js/npm is optional for the local Bootstrap stylesheet. The Streamlit app also loads its own CSS if Bootstrap is not present.
- SQLite is included with Python; no separate database server is required.

Python packages are listed in `requirements-ui.txt`: Streamlit, Plotly, Requests, and Warcio. The collector uses Python's built-in SQLite and HTML parser libraries.

## Installation

Run these commands from the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-ui.txt
npm install
```

`npm install` installs the Bootstrap version declared in `package.json`. Skip it if you do not need Bootstrap; the app's own styles will still load.

## Start the application

From the repository root:

```powershell
streamlit run src\hdfr\app\app.py
```

The default shared SQLite database is `data/hdfr.db`; downloaded archive payloads are stored under `data/artifacts`. Override these paths with environment variables if needed:

```powershell
$env:HDFR_DATABASE_PATH = "data\hdfr.db"
$env:HDFR_ARTIFACT_DIRECTORY = "data\artifacts"
streamlit run src\hdfr\app\app.py
```

## Run the online collection workflow

In **Algorithm 1 · Collect artifacts**:

1. Enter an HTTP or HTTPS URL.
2. Choose Wayback Machine, Common Crawl, or both.
3. Optionally set Wayback date limits in `YYYYMMDD` format and a Common Crawl index (the UI default is `CC-MAIN-2025-30`).
4. Set the maximum snapshots to retrieve. The default is 20; the UI permits 1–500.
5. Optionally enable same-host link discovery. The UI defaults to 25 discovered pages and depth 5; the limits are 1–100 pages and depth 0–5. Lower values are useful for initial runs.
6. Run Algorithm 1 and review discovered, selected, stored, and failed counts separately.

The counts refer to archived captures/pages, not books or other entities inside a page. A URL may have sparse archive coverage, and a collection can retrieve fewer artifacts than it discovers.

## Run Algorithms 2 and 3 in the UI

After Algorithm 1 finishes:

1. Open **Algorithm 2 · Correlate entities**. The selector shows artifacts from the latest Algorithm 1 collection.
2. Select artifacts (or click **Select all displayed artifacts**) and choose **Extract entities from selected artifacts**.
3. Review or edit the **Entity annotations (JSON)** field, then run Algorithm 2. One artifact can contain many entity observations, so observation counts can exceed artifact counts.
4. Open **Algorithm 3 · Reconstruct timeline**. Choose an Algorithm 2 run from the latest collection and run Algorithm 3.

Starting a new Algorithm 1 or Algorithm 2 run clears the currently displayed downstream result so the page does not show stale output. Historical run records remain in SQLite for provenance and reproducibility.

## Run Dataset A through Algorithm 1 storage → Algorithm 2 → Algorithm 3

Dataset A contains 720 local HTML snapshots across 30 simulated entities, metadata at `data/dataset_a/metadata/snapshots.csv`, and separate ground-truth files under `data/dataset_a/ground_truth`. Algorithm 1's online collectors do not read this directory. The Dataset A importer validates each path and SHA-256 hash, then registers the local files as Algorithm 1 artifacts without contacting archive services. Re-imports identify the same snapshot by Dataset A source, archive capture URI, and resolved local payload path; the original source URI may change across simulated domain transitions. When the verified manifest updates source URI, capture time, or payload hash, the database row is refreshed and prior/current values are recorded in `dataset_a_import_record_history`. Missing manifest timestamps or source URIs do not erase previously recorded values. A conflicting dataset source, archive capture URI, or local path still causes an error. The importer never edits Dataset A files.

### One-command run

```powershell
python scripts\run_dataset_a_pipeline.py
```

This imports Dataset A into `data/hdfr.db`, extracts candidate entities, runs Algorithm 2, passes its new `run_id` to Algorithm 3, and prints run IDs and summary counts as JSON. It does not use Dataset A ground-truth labels as algorithm input.

Optional settings:

```powershell
python scripts\run_dataset_a_pipeline.py --config configs\experiment_config.json
python scripts\run_dataset_a_pipeline.py --threshold 0.40 --half-life-days 90 --temporal-weight 0
python scripts\run_dataset_a_pipeline.py --dataset-dir data\dataset_a --database data\hdfr.db
```

The official configuration lives in `configs/experiment_config.json`:
correlation threshold `0.40`, temporal half-life `90` days, temporal weight
`0`, evidence-confidence threshold `0.5`, and content-change similarity
threshold `0.92`. EXP03, EXP06, EXP07, and both dataset runners load that
source. The Streamlit defaults (`0.72`, `365` days, and `0.15`) are exploratory,
do not update the official config, and must not substitute for EXP03 results.

Run the predeclared sensitivity grid on all available entity labels. This
exploratory grid does not itself create a development/test split:

```powershell
py -u scripts/analyze_algorithm2_sensitivity.py --labels data\dataset_a\ground_truth\entity_labels.csv
```

Compare two stored Algorithm 1 artifacts:

```powershell
py -u scripts/compare_artifacts.py <artifact_id_a> <artifact_id_b>
```

### UI run

1. In Algorithm 1, expand **Import local Dataset A benchmark** and click **Import Dataset A into artifact storage**.
2. In Algorithm 2, select all displayed artifacts, extract and review entity candidates, and run correlation.
3. In Algorithm 3, select the new Algorithm 2 `run_id` and reconstruct the timeline.

To check Dataset A files and annotations independently:

```powershell
python scripts\validate_dataset_a.py
```

To reproducibly regenerate the expanded synthetic benchmark and validate it:

```powershell
python scripts\generate_dataset_a.py --seed 42
python scripts\validate_dataset_a.py
```

The generator seed and label distributions are recorded in
`data/dataset_a/manifest.json`. Dataset A is controlled synthetic evidence;
evaluate it separately from the real-world Dataset B case studies.

## Dataset B — Real-World Archival Case Studies

Dataset B complements the synthetic Dataset A benchmark with public historical captures from the Wayback Machine and Common Crawl. Ten entities are configured in `data/dataset_b/ground_truth/entities.csv`; only seven currently have archive captures.

Collect archive captures:

```powershell
py -u scripts/collect_dataset_b.py
```

The default target is 135 Wayback captures and 75 Common Crawl captures. Actual counts depend on archive availability and successful retrieval; the collector records raw index manifests, WARC locators, collection timestamps, SHA-256 hashes, and retrieval errors.

The checked-in dataset contains 199 snapshots (134 Wayback and 65 Common Crawl) across seven entities. The three added entities—Python Software Foundation, Wikimedia Foundation, and Internet Society—are configured but have no archive snapshots yet; they cannot add evidence to the current evaluation. `events.csv` has no verified event records; empty `event_time` values do not mean "no event." No independent event decisions have been entered, so Cohen's kappa is not computable. The time audit has 10 HTML-metadata publication candidates, 8 unresolved conflicts, 28 legacy values with unknown provenance, and 153 missing publication times; none is silently promoted to verified truth. Four byte-identical duplicate-pair candidates are pending in `duplicate_labels.csv`; they are not adjudicated ground truth. R001-R007 are assigned to reviewers `PN001` and `TH001` and adjudicator `TN001`, but all review statuses remain `not_started`; R008-R010 are unassigned until snapshots are collected.

Import Dataset B from the Algorithm 1 tab using **Import local Dataset B archival benchmark**. If a local file hash differs from the manifest hash, the importer records the actual local-file hash in `content_hash`, preserves the declared manifest hash in `source_content_hash`, and displays a warning. A mismatch means that local payload does not match its declared source hash and must be reviewed before it is treated as verified evidence.

Validate and run the HDFR pipeline:

```powershell
py -u scripts/validate_dataset_b.py
py -u scripts/run_dataset_b_pipeline.py
```

Audit manifest/local hashes without rewriting either value:

```powershell
py -u scripts/audit_dataset_b_integrity.py
py -u scripts/report_dataset_b_agreement.py
```

The current audit finds 166 local/manifest mismatches: 42 separately
reacquired archive-derived HTML payloads match the declared manifest hashes,
97 local files match only after CRLF-to-LF normalization, and 27 remain
unresolved by those checks. Two additional ARC re-fetches produced derived
payload hashes that do not match their manifest hashes, despite the local
files matching after line-ending normalization; those causes remain
unresolved. Normalization is not source verification, and none of these
differences alone implies tampering. See the per-artifact audit before making
integrity claims.

Reacquire a selected mismatch without changing its manifest hash or original
payload:

```powershell
py -u scripts/reacquire_dataset_b_artifacts.py --artifact-id R001_CC_01
```

The optional `--strict-target` validation flag requires exactly 210 snapshots (135/75). Ground-truth labels and historical event citations require manual verification and are not fabricated by the collector. See `data/dataset_b/README.md` and `DATASET_B_PIPELINE.md` for details.

## SQLite storage

All three algorithms use the same database file. Algorithm 1 stores artifact metadata and collection summaries; retrieved online payloads are file-backed under `data/artifacts`. Dataset A payloads stay at their existing local paths under `data/dataset_a/raw`.

The pipelines create their tables when initialized:

| Stage | Main SQLite tables |
|---|---|
| Algorithm 1 | `artifacts`, `collection_runs`, `collection_errors` |
| Algorithm 2 | `algorithm2_runs`, `algorithm2_observations`, `algorithm2_pair_evidence`, `algorithm2_cluster_members`, `algorithm2_errors` |
| Algorithm 3 | `algorithm3_runs`, `algorithm3_timelines`, `algorithm3_unresolved_claims`, `algorithm3_validation`, `algorithm3_errors` |

Dataset A re-imports with the same artifact IDs and matching content hashes are supported. The importer rejects an ID that conflicts with a different source URL or content hash.

## Useful project files

- `src/hdfr/app/app.py` — Streamlit interface and workflow orchestration.
- `src/hdfr/collection/algorithm/algorithm1.py` — archive discovery, link crawling, capture retrieval, and artifact storage.
- `src/hdfr/collection/algorithm/algorithm2_pipeline.py` — entity extraction integration, correlation execution, and Algorithm 2 persistence.
- `src/hdfr/collection/algorithm/algorithm_2.py` — temporal-aware entity correlation and pair evidence scoring.
- `src/hdfr/collection/algorithm/algorithm_3.py` — timeline reconstruction, evidence validation, and Algorithm 3 persistence.
- `src/hdfr/collection/algorithm/dataset_a_loader.py` — local Dataset A validation and import.
- `src/hdfr/collection/algorithm/dataset_b_loader.py` — Dataset B archive artifact validation and import.
- `scripts/run_dataset_a_pipeline.py` — sequential Dataset A runner.
- `scripts/collect_dataset_b.py` — Wayback Machine and Common Crawl capture collector.
- `scripts/validate_dataset_b.py` — Dataset B integrity and ground-truth reference validation.
- `scripts/run_dataset_b_pipeline.py` — sequential Dataset B runner.
- `DATASET_A_PIPELINE.md` — focused Dataset A run instructions.
- `DATASET_B_PIPELINE.md` — focused Dataset B collection, validation, and run instructions.
