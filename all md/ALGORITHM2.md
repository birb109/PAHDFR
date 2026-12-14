# Algorithm 2: Temporal-Aware Entity Correlation

## Purpose and implementation status

Algorithm 2 correlates entity observations extracted from preserved artifacts. Its intended output is a set of auditable candidate identity links and clusters, not an automatic declaration of real-world identity. Each match must remain traceable to its originating observation and Algorithm 1 artifact.

This document distinguishes the **current prototype** from the **revised research method**. The current implementation is in `src/hdfr/collection/algorithm/algorithm_2.py` and `algorithm2_pipeline.py`. It uses token Jaccard similarity, a temporal multiplier, minimum extraction confidence, exact-URL candidate blocking for `linked_entity`, and connected components. It does not yet implement alias registries, changed-domain resolution, cluster-level bridge-edge checks, learned/calibrated weights, or a sensitivity-analysis runner. The revised method below is the specification to evaluate; it must not be described as already implemented until the code and experiments support that claim.

## Research objective and inputs

The algorithm receives entity observations linked to Algorithm 1 artifacts. An observation contains:

- `observation_id` and `entity_type`;
- identity attributes such as current name, aliases/former names, domain, URL, email, stable identifiers, location, and relationships;
- optional event-time interval, kept separate from archive capture time;
- extraction confidence and provenance, including `artifact_id`, original source URI, archive URI, archive service, capture time, and content hash where available.

Input rows are not treated as independent facts. Attribute values retain their observation and artifact references so that a reviewer can inspect the underlying archived page.

## Revised candidate generation

Candidate generation must allow identity continuity when a name or domain changes while controlling the number of comparisons. It should use the union of several independent, explainable blocking keys rather than requiring one normalized URL to be identical:

1. exact stable identifiers (for example, registry identifiers or verified account IDs);
2. normalized current names and recorded aliases/former names;
3. domain history or redirect/ownership evidence, when documented by an artifact;
4. shared email, telephone, address, organization, or person-organization relationship attributes where appropriate;
5. high-recall fuzzy-name and domain-similarity blocks for candidate generation only.

Blocking creates candidate pairs; it is not itself evidence that two observations match. For example, a similar domain string must not be treated as proof of a domain transfer. Domain continuity requires corroborating evidence such as an explicit redirect, a dated rebranding statement, a matching stable identifier, or multiple independent attributes.

The current exact normalized-URL block for `linked_entity` can miss a page that moves to a new domain. The revised protocol therefore compares URL/domain history as one feature and supports alias/domain-transition records. URL mismatch alone must neither rule out a match nor establish one.

## Identity score and rationale

The current prototype calculates a weighted mean of attribute-level token Jaccard scores and then multiplies it by temporal compatibility and the lower extraction confidence:

\[
S_{current}(a,b)=S_{identity}(a,b)\,S_{temporal}(a,b)\,\min(C_a,C_b).
\]

This is transparent and inexpensive: Jaccard measures overlap between normalized token sets; the temporal factor encodes whether available dates are compatible; the minimum confidence prevents one weak extraction from being hidden by a stronger one. However, the product has a consequential limitation: any small factor suppresses the whole score. In particular, archive captures far apart in time can reduce a genuine long-lived entity match, even though capture time is not event time and entities can persist for decades. The product also does not distinguish an absent temporal attribute from evidence of temporal incompatibility in a principled way.

The revised research score separates identity evidence from temporal consistency:

\[
S_I(a,b)=\frac{\sum_{k\in K_{ab}}w_k s_k(a,b)}{\sum_{k\in K_{ab}}w_k},\qquad
S_M(a,b)=\frac{\sum_{j\in J_{ab}}v_j q_j(a,b)}{\sum_{j\in J_{ab}}v_j}.
\]

Here, `K_ab` contains comparable identity attributes and `s_k` is a documented attribute similarity. `J_ab` contains available temporal/relationship consistency features and `q_j` is their score. The proposed decision score is:

\[
S(a,b)=\alpha S_I(a,b)+\beta S_M(a,b),\quad \alpha+\beta=1,
\]

with explicit rules for missing evidence. Missing temporal evidence is excluded and the remaining weights are renormalized; it is not assigned a zero. Archive capture distance is a weak contextual feature, not a substitute for event-time evidence. A long time gap must not by itself veto an otherwise well-supported identity link. A dated incompatibility can lower the temporal score or trigger review, but must not silently erase strong identity evidence.

Attribute similarity functions should be type-specific and reported. Exact stable identifiers can score 1 only when their namespace and provenance agree. Names may use normalized exact/alias matches and token or character-level similarity. Domains may use normalized host comparison and dated domain-history evidence. Relationships should be represented as their own evidence, not folded into name similarity. The experimental specification must define each function before evaluation.

## Meaning and selection of weights

The weights express the relative contribution of evidence types; they are not confidence values. Set them using a development set with pair-level ground-truth labels, domain knowledge documented before the test, or a pre-registered uniform baseline. Keep the test set sealed for final evaluation. Do not select weights or thresholds because they maximize test-set performance.

For transparency, report the value, rationale, source, and selection split for every weight. If weights are learned, state the model, training procedure, regularization, and split strategy. If no defensible training data are available, start with equal weights and report that choice as a baseline rather than implying an empirically optimal configuration. Report per-feature contributions in pair evidence.

Extraction confidence is currently multiplied into the pair score. In the revised method it should remain a separate observed quality field or a separately justified feature, with calibration checked independently. Report results both with and without confidence weighting to determine whether it helps rather than assuming that it does.

## Similar names and identity ambiguity

Different entities can have identical or highly similar names. Name similarity alone is therefore insufficient. Before linking, inspect discriminating evidence such as entity type, stable identifiers, domain history, location, affiliation, dates, and relationship context. Contradictory high-specificity identifiers are a cannot-link signal. Generic names and missing discriminators should increase ambiguity, not create an automatic match.

Use three decision outcomes instead of forcing every pair into a binary decision:

- **Match candidate:** score is above a pre-specified upper threshold and no hard contradiction is present;
- **Non-match candidate:** score is below a pre-specified lower threshold or a verified contradiction exists;
- **Ambiguous / manual review:** score lies between thresholds, evidence is incomplete, or strong attributes conflict.

The review queue must expose the component scores, matching and conflicting attributes, temporal basis, provenance, and a reason code. A reviewer may accept, reject, or leave the pair unresolved; the decision and reviewer/time/version should be recorded. A below-threshold pair should not be discarded from evaluation data.

## Cluster construction and false-merge control

The prototype uses connected components. This is computationally efficient, but transitivity can create a false merge: if A matches B and B matches C, all three are grouped even when A and C have contradictory identifiers or weak direct evidence. Pair evidence must remain visible, but retaining it alone does not prevent the cluster error.

The revised method must evaluate at least these alternatives:

1. connected components as a baseline;
2. constrained union-find that refuses a merge when it introduces a cannot-link constraint or a cluster-level contradiction;
3. a conservative cluster strategy requiring minimum cross-cluster compatibility (for example, complete-link or an explicitly defined cluster consistency rule).

Use synthetic bridge cases and benchmark pairs to measure cluster precision, recall, B-cubed or pairwise F1, false-merge count, and cluster purity. Report the trade-off with false splits. Do not infer that a clustering strategy is safe only from pairwise scores.

## Parameter discrepancy and sensitivity analysis

The repository currently has inconsistent defaults:

| Setting | Streamlit Algorithm 2 | Dataset A/B runner | Interpretation |
|---|---:|---:|---|
| Correlation threshold | 0.72 | 0.30 | UI and runner use different operating points; neither is scientifically validated as optimal. |
| Temporal half-life | 365 days | 3,650 days | Current capture-time decay differs by a factor of ten. |

These are implementation defaults, not established research findings. They must be unified for the primary experimental protocol or explicitly labeled as separate operating configurations. Before reporting results, record the selected configuration and the reason for selecting it using development data or a pre-registered rule.

Run a sensitivity analysis over a predeclared grid, for example thresholds `{0.30, 0.50, 0.72, 0.85}` and half-lives `{365, 1,825, 3,650, 7,300}` days. Report the full grid, not only the best cell. Evaluate pairwise precision, recall, F1, false-merge and false-split rates, cluster metrics, abstention/review rate, and performance by temporal gap and name/domain-change subgroup. Use entity- or case-level splits to avoid placing near-duplicate observations from the same identity in both development and test partitions. Select an operating point from development data and evaluate it once on the held-out test data.

As a targeted test of temporal decay, compare: (a) the current multiplicative formula; (b) identity-only scoring; and (c) the revised separated identity/temporal scoring. Stratify by capture gaps (for example, under 1 year, 1–5 years, over 5 years) and report whether recall for known persistent entities falls as the gap grows. Capture-time proximity is not evidence that the underlying events happened at similar times.

## Processing procedure

1. Validate observation IDs, entity types, attribute structures, confidence ranges, timestamps, and required provenance. Record invalid rows and continue with valid observations.
2. Normalize names, aliases, hostnames, identifiers, and dates with type-specific rules; preserve original values alongside normalized values.
3. Generate candidates through the union of the documented blocking keys. Record which block(s) generated each pair.
4. Compute identity and temporal/relationship features separately. Distinguish explicit event-time evidence from archive capture time; preserve unavailable feature values as missing.
5. Apply hard contradiction rules and the predeclared match / review / non-match thresholds. Persist component scores and reason codes.
6. Send ambiguous pairs to review. Store reviewer outcomes as annotations, not as source facts.
7. Form clusters using the selected clustering strategy and test cluster-level contradictions before merging.
8. Persist the run configuration, algorithm version, observations, pair evidence, cluster membership, errors, and references to original artifacts in the shared SQLite database.

## Errors and edge cases

- Reject and report missing/duplicate IDs, malformed timestamps, unsupported value types, invalid confidence, and missing required provenance; continue with unaffected observations.
- Do not generate a match from a pair with no comparable identity evidence. Retain a reason such as `insufficient_identity_evidence` for audit/review.
- Missing temporal data is not a temporal contradiction. Do not substitute capture time for event time.
- URL parsing failure removes that URL feature; it must not remove the observation from other identity blocks.
- A name/domain change requires alias or corroborating cross-attribute evidence; a fuzzy match alone is ambiguous.
- A verified identifier conflict creates a cannot-link or review decision according to the documented policy.
- Cluster-level contradictions block or flag a transitive merge; they must not be hidden by connected-component membership.
- Invalid thresholds, weights, or half-life settings fail before processing and are recorded with the attempted configuration.

## Current database integration

The current pipeline persists `algorithm2_runs`, `algorithm2_observations`, `algorithm2_pair_evidence`, `algorithm2_cluster_members`, and `algorithm2_errors` in the same SQLite database as Algorithm 1. The current implementation stores the threshold, half-life, and attribute-weight configuration with a run. The revised method additionally needs to persist feature definitions/version, candidate-generation block reasons, three-way decision status, ambiguity reason, cluster rule/version, and any human review annotation. These fields require implementation/schema changes before claiming reproducible operation of the revised method.

## Evaluation and reporting

Use annotated entity pairs and identity clusters with adjudication rules. Report pairwise precision/recall/F1, per-class metrics, cluster metrics, false-merge and false-split rates, review/abstention rate, and subgroup results for renamed entities, domain changes, lookalike names, temporal gaps, missing metadata, and cross-archive records. Include annotation agreement and adjudication procedure. Keep ground-truth labels separate from algorithm inputs.

Recommended baselines are: normalized-name-only matching; current token-Jaccard plus multiplicative temporal score; identity-only scoring without time; exact-URL linked-entity matching; and the revised multi-attribute candidate/scoring approach. Ablate alias/domain-history evidence, temporal features, extraction confidence, and cluster constraints one at a time.

## Relationship to HDFR contributions

- **C1 — Provenance-Aware Historical Reconstruction:** every observation and match decision retains links to source artifacts and processing runs.
- **C2 — Uncertainty-Aware Temporal and Entity Correlation:** identity evidence, temporal evidence, ambiguity, conflict, and abstention are represented separately.
- **C3 — Reproducible Evaluation:** dataset versions, code version, splits, parameter grid, weights, and decisions are retained for repeatable comparison.

See [HDFR_FRAMEWORK.md](HDFR_FRAMEWORK.md) for the content-change module and the provenance model, and [ALGORITHM3.md](ALGORITHM3.md) for temporal reconstruction and forensic validation.
