# Running the HDFR pipeline with Dataset A

Dataset A is a local benchmark, so it is not fetched by Algorithm 1's online
archive collectors. Its generated HTML snapshots and `metadata/snapshots.csv` are
imported into the same SQLite artifact store used by Algorithm 1. The importer
checks each file path and SHA-256 hash before writing anything.

## One-command sequential run

From the repository root (`D:\codes\PAHDFR`), activate the project's Python
environment if it has one, then run:

```powershell
python scripts\run_dataset_a_pipeline.py
```

The script performs these steps in order:

1. Imports and validates Dataset A artifacts into `data/hdfr.db`.
2. Extracts entity observations from the stored HTML.
3. Runs Algorithm 2 and saves its run, observations, pair evidence, clusters,
   and errors to the same database.
4. Passes the newly created Algorithm 2 `run_id` to Algorithm 3 and saves the
   reconstruction, validation records, unresolved claims, and errors.
5. Prints both run IDs and summary counts as JSON.

The script does not contact archive services. Ground-truth files are not given
to Algorithms 2 or 3; they should be used separately when evaluating results.

Optional parameters:

```powershell
python scripts\run_dataset_a_pipeline.py --config configs\experiment_config.json
python scripts\run_dataset_a_pipeline.py --threshold 0.40 --half-life-days 90 --temporal-weight 0
python scripts\run_dataset_a_pipeline.py --dataset-dir data\dataset_a --database data\hdfr.db
```

`configs/experiment_config.json` is the official protocol source:
correlation threshold `0.40`, temporal half-life `90` days, temporal weight
`0`, evidence-confidence threshold `0.5`, and content-change similarity
threshold `0.92`. Both Dataset A and Dataset B runners load it by default and
include its values, dataset version, seed, split description, and UTC run time
in their JSON output. Explicit CLI parameter overrides are recorded in that
output and should be treated as separate exploratory runs.

## Run it from Streamlit

Start the app from the repository root:

```powershell
streamlit run src\hdfr\app\app.py
```

In **Algorithm 1 · Collect artifacts**, open **Import local Dataset A
benchmark** and click **Import Dataset A into artifact storage**. Then go to
**Algorithm 2 · Correlate entities**, click **Select all displayed artifacts**,
extract entity annotations, and run Algorithm 2. Finally, open **Algorithm 3 ·
Reconstruct timeline**, select the resulting Algorithm 2 `run_id`, and run
Algorithm 3. The app stores the run records in `data/hdfr.db`.
The UI defaults (`0.72` correlation threshold, `365`-day half-life, and
`0.15` temporal weight) are exploratory and do not read or overwrite the
official experiment configuration. UI runs must not replace EXP03 results.

## SQLite output tables

- Algorithm 1 storage: `artifacts`, `collection_runs`
- Algorithm 2: `algorithm2_runs`, `algorithm2_observations`,
  `algorithm2_pair_evidence`, `algorithm2_cluster_members`,
  `algorithm2_errors`
- Algorithm 3: `algorithm3_runs`, `algorithm3_timelines`,
  `algorithm3_unresolved_claims`, `algorithm3_validation`,
  `algorithm3_errors`

The importer is repeatable for the same Dataset A IDs and content hashes. It
refuses to overwrite an existing artifact if that ID points to different
content or a different source URL.

## Expanded Dataset A generation

Dataset A is a controlled synthetic benchmark, not external evidence of
real-world performance. The checked-in default contains 30 entities and 24
snapshots per entity (720 snapshots). Ground truth is stored separately from
the HTML provided to Algorithms 1–3. Although Event Time is preserved in
Dataset A metadata for evaluation, the importer withholds it from the
algorithms.

Regenerate the benchmark and validate its files:

```powershell
python scripts\generate_dataset_a.py --seed 42
python scripts\validate_dataset_a.py
python -m src.hdfr.experiments.exp04_temporal_reconstruction --dataset-root data\dataset_a --out results\exp04
```

The seed is recorded in `data/dataset_a/manifest.json`; use the same seed and
entity table to reproduce the same outputs. `--dataset-dir` may point the
generator at another Dataset A directory. Event times are sampled with the
recorded seed strictly between the last unchanged snapshot and the first
changed snapshot; those timestamps and their reference boundaries are retained
in ground truth and metadata. The Dataset A importer deliberately withholds
metadata Event Time from algorithm inputs. Do not edit generated CSV/HTML files
manually; change the generator or the entity table and regenerate instead.

The generated ground truth covers entity identity and change labels, rename
and domain-migration events, exact and near-duplicate artifacts, same-industry
hard negatives, positive/negative/ambiguous entity-match pairs, missing or
conflicting timestamps and metadata, and incomplete or contradictory page
evidence. The manifest records per-table counts and label distributions;
the validator checks references, event-time intervals, seeded reproducibility,
deliberate edge cases, and every HTML SHA-256 hash.

Temporal conflict evaluation uses `temporal_assertions.csv` as unlabeled
detector input and `ground_truth/temporal_conflict_labels.csv` only for
scoring. Cases include source disagreement, a source value outside the
capture-bounded interval, sources that agree with each other but miss the
reference time, precision-compatible dates, consistent sources, and
insufficient evidence. Development and test cases are split by entity, so no
entity appears in both. EXP04 applies a fixed baseline and reports separate
development/test confusion counts, Precision, Recall, and F1; it does not tune
parameters using the test labels. Insufficient-data cases are reported
separately and excluded from binary metrics.

EXP04 event-time comparison uses the fixed entity split in
`ground_truth/exp04_entity_splits.csv` and the `split` field in
`ground_truth/events.csv` (15 dev events, 13 test events). Its generated
`results/exp04/exp04_metrics.csv` is the Table 11 data source and reports all
four methods by split, including matched-event MAE, bootstrap 95% confidence
intervals, midpoint MAE, ordering accuracy, and mean interval width.

With seed 42, Simple Midpoint Baseline and Proposed HDFR have identical test
MAE (20.27 days; bootstrap 95% CI 14.79–26.19). Thus this Dataset A result
does not show an additional MAE gain from provenance checking; the reduction
against Capture-Time Baseline (37.08 days) is already achieved by midpoint
estimation. The Publication-Time Proxy is reported separately and is not
passed off as an Event Time label. Event Time Ground Truth is used only for
evaluation.

Scenario cohorts are assigned with a seeded shuffle and distributed across
the entity list, rather than being selected to favor a particular algorithm.
The benchmark remains synthetic and controlled: report its results separately
from Dataset B and do not treat these labels as a substitute for independent
real-world evaluation.
