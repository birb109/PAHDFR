# Dataset A and EXP02 audit report

## Scope and terminology

- **Artifact:** one digital HTML capture identified by an `artifact_id`.
- **Snapshot:** the metadata record for a capture in `metadata/snapshots.csv`.
  Dataset A represents each generated capture as one artifact and one snapshot
  record.
- **Comparison pair:** two artifacts compared for a labelled transition.
  EXP02 has 316 comparison pairs; it does not have 316 artifacts.

## Summary

| Audit item | Finding |
|---|---|
| Current Dataset A | Generator 2.3, seed 42; 30 entities and 720 artifacts/snapshot records |
| EXP02 rows | 316 comparison pairs, each joined to `change_labels.csv` |
| Artifacts referenced | 500 unique artifacts across the 316 pairs |
| Duplicate pairs / self-pairs | 0 / 0 |
| Missing Ground Truth / unsupported label values | 0 / 0 |
| Payload path, presence, or SHA-256 issues | 0 |
| Payload/label evidence conflicts | 6: four `formatting_only` text changes and two compound addition/deletion transitions |
| EXP02 split | None; all-sample benchmark |
| Validator | FAIL for the six evidence conflicts; other structural/data integrity checks pass |

## Pair provenance and reproducibility

Each result row is the adjacent-artifact transition identified by a row in
`data/dataset_a/ground_truth/change_labels.csv`. Pair ID, artifact order,
fine-grained label, and protocol binary mapping were checked. The complete
316-row mapping is in
[`comparison_pair_provenance.csv`](comparison_pair_provenance.csv).

The current list is reproducible from the checked-in Dataset A generator and
seed 42; the existing Dataset A validator successfully regenerated the dataset
and verified all 720 payload hashes. The historical Dataset A-v1 comparison is
in [`dataset_a_v1_v2_comparison.csv`](dataset_a_v1_v2_comparison.csv). The v1
counts are taken from the initial benchmark commit; it has no versioned
manifest.

The EXP02 protocol does not record a Dataset A version or manifest hash. The
pair IDs match the current dataset, but the exact input revision used for the
saved results cannot be proven from the protocol. No EXP02 execution script
was found in the repository, so the saved prediction metrics and claimed
pre-fixed threshold are not independently reproducible from code.

## Ground Truth

The labels are generated controlled scenarios, not real-world annotations
grounded in official documents or independently reviewed by annotators. The
four likely negative-label errors and two mixed transitions are detailed in
[`ground_truth_audit_report.md`](ground_truth_audit_report.md). This audit did
not change Ground Truth or calculate corrected metrics. Existing prediction
errors are not evidence for changing source labels.

The binary protocol counts additions, deletions, organization renames, and
domain migrations as substantive; formatting-only and duplicate classes are
non-substantive. Renames and migrations should therefore not be interpreted as
literal visible-body-text changes in every case.

## Split and validation

EXP02 does not define Development/Test entities. The EXP04 split is reported
only as a separate existing assignment and must not be presented as an EXP02
test split. See [`development_test_split_report.md`](development_test_split_report.md)
for entity lists and a recommended entity-level split design.

The audit validator checks entity/artifact coverage, pair validity and
uniqueness, self-pairs, Ground Truth and label mappings, payload paths/hashes,
visible-text evidence for relevant labels, split integrity, protocol counts,
and Dataset A manifest-to-CSV counts. Its machine-readable and human-readable
results are in [`validation_results.json`](validation_results.json) and
[`validation_results.md`](validation_results.md). The structural Dataset A
validator separately passed, including seeded reproducibility and all payload
hashes; EXP02 is nevertheless marked FAIL until the six evidence findings are
resolved.

## Deliverables

1. This report: `dataset_a_audit_report.md`.
2. [`dataset_a_v1_v2_comparison.csv`](dataset_a_v1_v2_comparison.csv).
3. [`comparison_pair_provenance.csv`](comparison_pair_provenance.csv).
4. [`ground_truth_audit_report.md`](ground_truth_audit_report.md).
5. [`development_test_split_report.md`](development_test_split_report.md).
6. [`validation_results.md`](validation_results.md) and
   [`validation_results.json`](validation_results.json).
