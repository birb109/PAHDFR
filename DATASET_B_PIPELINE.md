# Running the HDFR pipeline with Dataset B

Dataset B is collected from public archive indexes; unlike Dataset A, it is not a locally generated synthetic benchmark.

## 1. Collect public archive captures

From the repository root:

```powershell
py -u scripts/collect_dataset_b.py
```

The default target is 135 Wayback Machine captures and 75 Common Crawl captures across seven case studies. Archive coverage is not guaranteed, so the actual number of saved HTML artifacts may be lower. The collector preserves query manifests and retrieval errors under `data/dataset_b/metadata/`.

## 2. Validate the downloaded dataset

```powershell
py -u scripts/validate_dataset_b.py
```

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
py -u scripts/run_dataset_b_pipeline.py --threshold 0.30 --half-life-days 3650 --minimum-evidence-confidence 0.5
py -u scripts/run_dataset_b_pipeline.py --dataset-dir data\dataset_b --database data\hdfr.db
```

Ground-truth CSV files are never passed as inputs to Algorithms 2 or 3. Use them separately to calculate evaluation metrics after expert annotation. A manifest/local hash warning means that the local payload differs from its declared source hash and must be reviewed before it is described as verified archive evidence.

## 4. Streamlit

Start the application:

```powershell
streamlit run src\hdfr\app\app.py
```

Open **Algorithm 1 · Collect artifacts**, expand **Import local Dataset B archival benchmark**, and import the already downloaded snapshots. Then use the existing Algorithm 2 and Algorithm 3 tabs.

## Important evaluation distinction

The collection script creates archive metadata and raw HTML, not verified research labels. Change labels, duplicate labels, ambiguous matches, metadata-quality labels, and event citations require manual verification. In particular, do not confuse archive capture time with real-world event time. The planned counts in the Dataset B design are targets, not claims about collected or annotated data.
