# PAHDFR code review patch

## Implemented in this patch

1. `src/hdfr/collection/algorithm/algorithm1.py`
   - Canonicalizes HTTP(S) URLs: lowercase scheme/host, IDNA host encoding, removes default ports and fragments, preserves query strings, and normalizes an empty path to `/`.
   - Queries all selected Common Crawl indexes instead of stopping at the first index with any match. This prevents undercounting captures across crawl indexes.
   - Adds explicit payload hash scope: SHA-256 is calculated over retrieved payload bytes before decoding or preprocessing.
   - Keeps archive-provided digest in a separate `source_manifest_hash` field; it is not overwritten with a locally calculated SHA-256.
   - Records `verification_status=not_independently_verified`, and separately marks authenticity/reliability as not assessed. A local hash is not presented as proof of authenticity.
   - Adds acquisition log and processing history metadata while preserving the retrieved bytes in `content.bin`.

2. `src/hdfr/app/app.py`
   - Fixed unmatched exception blocks that made the Streamlit application fail Python syntax compilation.

3. Tests
   - Added regression tests for URL canonicalization, multi-index Common Crawl collection, and hash/provenance metadata.
   - Added content-change tests for identical payload, formatting-only change, content addition, and content deletion.

## Validation

- `python -m unittest discover -s tests -v`: 16 tests passed.
- All `.py` files in the delivered project passed Python syntax compilation.

## Still required before claiming the research experiments are complete

- Algorithm 2 now reads the official shared settings from `configs/experiment_config.json` (`threshold=0.40`, `half-life=90 days`, `temporal weight=0`) and EXP07 reports a predeclared sensitivity grid. EXP03/06/07 currently evaluate the full labeled pair set without a development/test holdout, so their metrics are descriptive and must not be reported as held-out test performance. A separate controlled development/test protocol remains necessary for test claims.
- Algorithm 3 still needs Dataset A/B ground-truth evaluation for event detection, temporal MAE, ordering, conflict detection, unresolved claims and traceability. Unknown event dates must remain unresolved.
- EXP01–EXP07 result tables, confusion matrices, ablation and robustness results must be generated from actual labels and runs. This patch does not fabricate results or modify ground truth.
- Dataset B hash anomalies require case-by-case diagnosis using the exact representation and digest semantics; do not infer tampering from a digest mismatch alone.
