# EXP02 validation results

**Status: FAIL**

The validator compares EXP02 rows with Dataset A source labels, snapshot metadata, payload files, hashes, and the Dataset A manifest.

## Counts

| Check | Result |
|---|---:|
| entities | 30 |
| artifacts snapshots | 720 |
| comparison pairs | 316 |
| unique artifacts referenced | 500 |
| unique ordered pairs | 316 |
| duplicate pair count | 0 |
| self pair count | 0 |
| missing ground truth count | 0 |
| invalid label count | 0 |
| payload issue count | 0 |
| unsupported evidence count | 6 |
| payloads with javascript | 0 |

## Errors

- CH_E023_S06: formatting_only changes visible text (deletion_only).
- CH_E011_S12: formatting_only changes visible text (deletion_only).
- CH_E016_S21: content_addition is not addition-only (mixed_or_replaced).
- CH_E007_S12: formatting_only changes visible text (addition_only).
- CH_E020_S21: content_addition is not addition-only (mixed_or_replaced).
- CH_E010_S12: formatting_only changes visible text (deletion_only).

## Warnings

- Protocol does not pin a dataset version or manifest hash; pair IDs match the current labels, but the exact input revision cannot be proven.
- EXP02 has no Development/Test split. The dev/test values in the provenance CSV are inherited from the separate EXP04 entity split, not EXP02 assignments.
- The protocol says threshold 0.92 was fixed a priori, but no EXP02 runner or preregistration in this repository independently proves that it was not tuned against these labels.
- Ground Truth is seeded synthetic scenario data; there are no independent human annotations or adjudications supporting real-world accuracy claims.

## Input hashes

- `dataset_manifest_sha256`: `6a777ed4761b0695d48c219677f955f43a93e6fe209bbf47a6439949d5c086e9`
- `snapshots_csv_sha256`: `182a8d15006e617a5f507358990e1102093d1201fc17e5fde2ae2448546993d1`
- `change_labels_csv_sha256`: `5508a7dd7990833ba50582f17476296b355546140aeb7089a3113619b897ea29`
- `pair_level_predictions_sha256`: `d4e2f7b971fb64021c0b07e4ecb99db96be2e6b285ef1eb65c310f8185ce8ee9`
- `protocol_sha256`: `d55ef3886194eb9719f70dc95d409fc4cc08f9f30529ca69cae7610ca4763da0`

Full pair provenance: [`comparison_pair_provenance.csv`](comparison_pair_provenance.csv).
