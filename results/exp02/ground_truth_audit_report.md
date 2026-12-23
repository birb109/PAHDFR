# EXP02 Ground Truth audit

## Source and meaning

The 316 EXP02 rows are sourced one-for-one from
`data/dataset_a/ground_truth/change_labels.csv`. That table identifies transitions
between two consecutive snapshot artifacts. The label IDs in
`pair_level_predictions.csv` match the source IDs exactly. Labels are created by
the seeded controlled generator (`scripts/generate_dataset_a.py`, generator
version 2.3, seed 42); they are not derived from any prediction column.

The source protocol maps `content_addition`, `content_deletion`,
`organization_rename`, and `domain_migration` to positive (“substantive”);
`formatting_only`, `exact_duplicate`, and `near_duplicate` map to negative
(“non_substantive”). This is an operational EXP02 definition: organization
renames and domain migrations count as substantive even where most page text is
unchanged.

## Evidence checks

- Every pair has two distinct artifact IDs, both present in snapshot metadata;
  both payload paths resolve and their SHA-256 values match metadata.
- The source and result pair IDs, order, and fine-grained labels match. No pair
  has missing Ground Truth or an unsupported label value.
- Exact-duplicate payload pairs are byte-identical; near-duplicate pairs have
  different bytes but equivalent visible text.
- Visible text was extracted while ignoring `head`, `style`, and `script`
  content. No snapshot payload contains JavaScript. Generated CSS and wrapper
  markup can differ without changing visible text.
- Four `formatting_only` rows do **not** satisfy the protocol’s no-content-change
  meaning. Their payload text changes:

| Pair ID | Observed content evidence |
|---|---|
| `CH_E023_S06` | An ownership claim present in S05 is absent in S06. S05 is independently marked as contradictory evidence. |
| `CH_E011_S12` | An ownership claim present in S11 is absent in S12. S11 is independently marked as contradictory evidence. |
| `CH_E007_S12` | The organization heading missing from S11 is present in S12; S11 is marked as incomplete evidence. |
| `CH_E010_S12` | The organization heading present in S11 is absent in S12; S12 is marked as incomplete evidence. |

  These are candidate Ground Truth errors, not relabeled by this audit. They
  need adjudication against the stated research rule. Their current negative
  binary labels are not supported by the actual visible-text transition.
- Two `content_addition` rows are compound transitions rather than pure
  additions:

| Pair ID | Observed content evidence |
|---|---|
| `CH_E016_S21` | New text is inserted while text removed by the entity’s earlier deletion scenario remains absent. |
| `CH_E020_S21` | New text is inserted while text removed by the entity’s earlier deletion scenario remains absent. |

  The positive binary label still reflects a content change, but the
  single-valued fine-grained label omits part of each transition.

## Assessment

The source Ground Truth is reproducible synthetic scenario data, not independent
human annotation or official-source evidence. There are no independent reviews
or adjudications in these files. The audit therefore finds no missing label
rows, but it does find four likely incorrect `No Content Change` labels and two
compound transitions that need an explicit multi-change policy or adjudication.
No labels or metrics were changed. EXP02’s reported metrics should not be
treated as verified until the four conflicts are resolved and the evaluation is
rerun.

See [`comparison_pair_provenance.csv`](comparison_pair_provenance.csv) for every
pair’s two artifact IDs, payload paths and hashes, source label, binary mapping,
visible-text comparison, and evidence assessment.
