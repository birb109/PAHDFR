# EXP02 Development/Test split audit

## Finding

EXP02 has **no Development/Test split**. Its protocol explicitly describes a
full-sample controlled benchmark and says no split was used. Therefore there
are no EXP02 Development entities, no EXP02 Test entities, and no EXP02 pair
assigned to either set. Test-set tuning cannot be demonstrated from this
protocol, but it also cannot be independently ruled out: the 0.92 threshold is
claimed to be fixed a priori and no EXP02 runner or preregistration is present
to verify that claim.

The separate `exp04_entity_splits.csv` is an EXP04 split, not an EXP02 split.
It assigns 15 entities to each set:

**EXP04 dev entities:** E001, E003, E004, E010, E011, E012, E014, E017, E018,
E020, E021, E025, E026, E029, E030.

**EXP04 test entities:** E002, E005, E006, E007, E008, E009, E013, E015, E016,
E019, E022, E023, E024, E027, E028.

There is no entity overlap in that table. All 316 change-label pairs are
within one entity. If the EXP04 mapping is applied retrospectively for
description only, the 316 pairs fall into 153 dev-entity pairs and 163
test-entity pairs; these counts do **not** turn the existing EXP02 evaluation
into a held-out test.

| Fine-grained label | Inherited EXP04 dev | Inherited EXP04 test |
|---|---:|---:|
| Content addition | 68 | 74 |
| Formatting only | 57 | 56 |
| Organization rename | 6 | 8 |
| Domain migration | 9 | 5 |
| Exact duplicate | 5 | 7 |
| Near duplicate | 5 | 7 |
| Content deletion | 3 | 6 |
| **Total** | **153** | **163** |

## Recommended design

Create and version a dedicated EXP02 entity split before tuning or evaluating:
use a deterministic, scenario-stratified 70/30 split (21 dev entities, 9 test
entities), keep every artifact and pair for an entity in the same split, and
record the split seed and entity lists in the protocol. Select the threshold
using Development only, freeze it, and evaluate Test once. Publish per-label
counts and entity-clustered uncertainty because pairs from the same entity
are not independent observations. Do not reuse the EXP04 split as though it
were preregistered for EXP02.

The current full-sample metrics should be described as descriptive results,
not held-out generalization performance.
