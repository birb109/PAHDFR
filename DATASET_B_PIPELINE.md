# Running the HDFR pipeline with Dataset B

Dataset B is collected from public archive indexes; unlike Dataset A, it is not a locally generated synthetic benchmark.

## 1. Collect public archive captures

From the repository root:

```powershell
py -u scripts/collect_dataset_b.py
```

The default target is 135 Wayback Machine captures and 75 Common Crawl captures across the seven currently collected case studies (R001-R007). Archive coverage is not guaranteed, so the actual number of saved HTML artifacts may be lower. The collector preserves query manifests and retrieval errors under `data/dataset_b/metadata/`. `metadata/snapshots.csv` is the observed-artifact manifest; Dataset B has no separate `manifest.json`.

The collector excludes entities whose `archive_status` in
`metadata/proposed_case_studies.csv` is `pending_archive_collection`. The three
current proposals (R008 Python Software Foundation, R009 Wikimedia Foundation,
and R010 Internet Society) remain in the entity registry but are not part of
the collected benchmark until their proposal status and archive collection are
updated explicitly.

## 2. Audit hashes and validate the downloaded dataset

Create a per-artifact forensic report without editing any manifest hash or
payload:

```powershell
py -u scripts/audit_dataset_b_integrity.py
```

The report is written to `data/dataset_b/metadata/integrity_audit.csv`.
`manifest_sha256` is the hash declared by the collector; `local_payload_sha256`
is calculated from the current file; the LF-normalized hash is diagnostic only.
Use the latest generated integrity report and
`metadata/hash_mismatch_investigation.csv` for current counts. The historical
counts previously documented in this file are not treated as current results.
Normalization supports a line-ending difference but does not prove the
original source bytes. No hash discrepancy alone is evidence of tampering.

Extract explicit page publication metadata without using archive capture time:

```powershell
py -u scripts/annotate_dataset_b_publication_times.py
```

This records candidates from the archived HTML and logs the raw metadata value
in `metadata/publication_time_annotation_log.jsonl`; it never changes
`event_time`, payload bytes, or manifest hashes. The current
`time_annotation_audit.csv` is the source for current counts. Conflicting
values are preserved separately; none is treated as verified ground truth.

```powershell
py -u scripts/validate_dataset_b.py
```

Re-fetch a specific artifact without replacing its existing payload or manifest
hash:

```powershell
py -u scripts/reacquire_dataset_b_artifacts.py --artifact-id R001_CC_01
```

`--all-mismatches` is available for an explicit full re-fetch. Retrieved source
bytes and derived HTML are stored separately under `source_payloads/reacquired/`
and `reacquired_payloads/`; every attempt is appended to
`metadata/reacquisition_log.jsonl`. Use the latest audit outputs for current
re-fetch counts. Re-fetches are new observations, not replacements for the
original collection-time bytes.

Use `--strict-target` only when you require exactly 210 artifacts with the planned 135/75 archive split.

## 3. Run Algorithms 2 and 3

```powershell
py -u scripts/run_dataset_b_pipeline.py
```

The runner:
1. Checks each local HTML path and SHA-256 manifest value. If a local payload differs from its manifest hash, it preserves the manifest hash separately, records the actual local-file hash for later payload checks, and reports a warning rather than aborting the entire import.
2. Imports artifacts into the same SQLite store as Algorithm 1, sets `collection_time` to the current import run for Algorithm 2's latest-run filter, and preserves the original Dataset B collection timestamp in `source_collection_time`.
3. Extracts entity annotations and runs Algorithm 2.
4. Passes the new Algorithm 2 run ID to Algorithm 3.
5. Prints run IDs, counts, and errors as JSON.

Optional parameters:

```powershell
py -u scripts/run_dataset_b_pipeline.py --config configs\experiment_config.json
py -u scripts/run_dataset_b_pipeline.py --threshold 0.40 --half-life-days 90 --temporal-weight 0
py -u scripts/run_dataset_b_pipeline.py --dataset-dir data\dataset_b --database data\hdfr.db
```

The official settings are in `configs/experiment_config.json`:
correlation threshold `0.40`, temporal half-life `90` days, temporal weight
`0`, evidence-confidence threshold `0.5`, and content-change similarity
threshold `0.92`. The runner records all five values, its dataset-version
description, random seed, split description, and UTC run time in its JSON
output. Explicit parameter overrides are exploratory and are recorded as
such.

Ground-truth CSV files are never passed as inputs to Algorithms 2 or 3. Use them separately to calculate evaluation metrics after expert annotation. A manifest/local hash warning means the current local bytes differ from the declared hash; it is not, by itself, evidence of tampering.

`ground_truth/duplicate_labels.csv` currently lists four byte-identical payload
pairs as pending candidates. Their final `is_duplicate` labels remain blank
until two reviewers independently assess each pair and an adjudicator resolves
any disagreement; exclude pending candidates from evaluation.

## 4. Streamlit

Start the application:

```powershell
streamlit run src\hdfr\app\app.py
```

Open **Algorithm 1 · Collect artifacts**, expand **Import local Dataset B archival benchmark**, and import the already downloaded snapshots. Then use the existing Algorithm 2 and Algorithm 3 tabs.

## Important evaluation distinction

The collection script creates archive metadata and HTML payloads, not verified research labels. Change labels, duplicate labels, ambiguous matches, metadata-quality labels, and event citations require manual verification. In particular, do not confuse archive capture time with real-world event time. The planned counts in the Dataset B design are targets, not claims about collected or annotated data.

## 5. Independent event-time annotation

Read [Dataset B Annotation Guidelines](DATASET_B_ANNOTATION_GUIDELINES.md)
before annotation. Assign two independent reviewers and a distinct adjudicator
to each included case study in `ground_truth/event_review_assignments.csv`,
then record candidate decisions in
`ground_truth/event_review_decisions.csv`, then adjudicate verified events into
`ground_truth/events.csv`. The assignment file contains placeholder IDs for
the seven collected entities; the three proposed entities have blank
assignments. The values `reviewer A`, `reviewer B`, and `Adjudicator` are not
evidence of completed or assigned human work. No independent decisions or
verified events are recorded. Agreement is therefore not computable, and
Dataset B ground truth is not complete. Do not copy capture timestamps into it.

Generate current coverage, candidate-review, adjudication, duplicate-review,
and hash-investigation outputs with:

```powershell
py -u scripts/report_dataset_b_ground_truth.py
py -u scripts/report_dataset_b_agreement.py
```

The report generator records pending or missing annotation explicitly; it
does not infer labels. The proposal file currently lists Python Software
Foundation, Wikimedia Foundation, and Internet Society as pending collection.

The collector now stores future Wayback replay-response bytes and Common Crawl
WARC ranges separately from derived HTML and appends their hashes and
transformation steps to `metadata/payload_transformations.jsonl`. Existing
captures predate this preservation and have no collection-time WARC/replay
payload retained. Reacquired source bytes for the verified subset are kept
separately; unretrievable or inconsistent cases remain unresolved.
Reacquisition stores a new, dated observation and never overwrites the
original snapshot.
New `publication_time` candidates come only from page metadata; HTTP
`Last-Modified` is recorded separately as `source_last_modified_time`.
