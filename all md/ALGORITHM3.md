# Algorithm 3: Provenance-Aware Temporal Reconstruction and Evidence Validation

## Purpose and implementation status

Algorithm 3 consumes one Algorithm 2 run and the corresponding Algorithm 1 artifacts. It creates candidate event timelines, retains claims that cannot be resolved, and validates artifact references, hashes, and provenance. It must not treat archive capture time or system collection time as the date of the described event.

The current implementation is `src/hdfr/collection/algorithm/algorithm_3.py`. It stores results in the `algorithm3_*` SQLite tables and already distinguishes capture, publication, modification (when supplied in annotation data), event, collection, and source collection timestamps in its output. However, `modification_time` is not a column in the current `artifacts` schema; it is read only if present in an artifact mapping or annotation attributes. The current event grouping is based on exact normalized description plus event start date. Conflicts are detected when the same case-folded description has multiple dates. These are initial prototype rules, not a complete event-identification or independent corroboration method.

The method below strengthens the research specification. Features marked as proposed require implementation and evaluation before they can be reported as completed prototype capabilities.

## Input and output

### Input

- An `algorithm2_run_id` identifying a specific correlation run.
- Algorithm 2 observations, candidate cluster memberships, pair-level evidence, and any human review decisions.
- Algorithm 1 artifacts with original source URI, archive URI, archive service, capture time, collection time, content hash, storage path, and optional publication/event metadata.
- Optional content-change results, domain/entity history, and manually annotated event evidence, each linked to source artifact IDs.
- A versioned reconstruction configuration: event grouping policy, minimum evidence threshold, conflict policy, source reliability assumptions, and confidence weights.

### Output

Each event claim should include a stable claim/event identifier, entity cluster, event description, event-time point or interval if supported, temporal status, supporting and contradicting artifacts, provenance links, component scores, review rationale, Algorithm 2 run ID, Algorithm 3 run ID, algorithm/configuration versions, and processing time. Unresolved claims remain queryable; they are not dropped to make the timeline appear complete.

## Event identification and grouping

An event is a described occurrence, state transition, or action associated with a candidate entity. Event identification must be kept separate from entity resolution: an entity cluster can contain several distinct events, and an event may have evidence from multiple artifacts.

Proposed grouping procedure:

1. Extract an event proposition from each observation (actor/entity, action or state change, object, place, and time expression where available) while retaining the original text span and artifact reference.
2. Normalize only formatting and documented lexical variants. Use explicit event/action predicates and entity references as discriminators; do not group claims solely because their descriptions share generic words.
3. Generate candidate same-event groups using compatible entity cluster, event/action similarity, object/place compatibility, and overlapping or plausibly related event intervals.
4. Preserve one claim per source observation before grouping. Add artifacts as supporting or contradicting evidence rather than overwriting the original claim.
5. Require a recorded rationale for each merge. If event identity remains ambiguous, leave claims separate or mark them for review.

The current implementation groups exact case-folded descriptions and dates. It does not yet perform semantic event matching, resolve copied-source dependence, or expose a reviewer event-grouping interface.

## Temporal model and conflict states

Store each temporal assertion with its type, raw value, normalized interval, precision, source artifact, extraction method, and assertion confidence. The following values are distinct:

| Time type | Meaning | Current storage status |
|---|---|---|
| Capture time | When an archive captured the page | `artifacts.capture_time` |
| Publication time | When the page/content was published, if evidenced | `artifacts.publication_time` |
| Modification time | A page/content modification date, if evidenced | Not currently a declared `artifacts` column; may appear in observation attributes/output |
| Event time | When the described real-world event occurred | `artifacts.event_time` and/or Algorithm 2 observation `event_time` / interval |
| Collection time | When the HDFR system retrieved/imported the artifact | `artifacts.collection_time` |
| Source collection time | A source dataset/collector's reported collection time | `artifacts.source_collection_time` extension |

Never infer `event_time = capture_time`, `publication_time`, `modification_time`, or `collection_time` by default. A capture proves that the archive held a representation at that capture time; it does not establish when the event occurred. If the only available date is a capture date, classify event time as **unknown**, while retaining the capture time as a separate archival bound/context.

Use explicit claim states:

- **Supported event:** event identity and event-time claim have sufficient, traceable evidence under the predeclared protocol and no unresolved material conflict.
- **Conflicting evidence:** sources support incompatible event descriptions, dates, or intervals, or a supporting artifact contradicts the claim. Preserve all alternatives and identify the conflict.
- **Insufficient evidence:** a candidate event/time exists, but evidence quantity, specificity, provenance, or corroboration is below the predeclared standard.
- **Event time unknown:** a claim may be represented, but no defensible event-time value is available. Retain other timestamp types separately.

These states describe evidence status, not truth. “Supported” means supported by the collected evidence and protocol, not independently proven true.

Temporal conflict detection should compare intervals with their precision. A year-level assertion should not be treated as an exact day. Disjoint explicit event intervals for the same event are a conflict candidate; an interval overlap is compatible but does not by itself prove that claims refer to the same event. Do not resolve conflicts by selecting whichever date is closest to an archive capture.

## Evidence corroboration and dependence

For a candidate event, assemble both supporting and contradicting evidence. Track whether sources are independent. Multiple archive captures of the same page, mirrors of the same source, or pages repeating a common press release are not automatically independent corroboration. Use source lineage, content similarity/change results, and citation/attribution links to flag likely dependence. Report the number of artifacts and the number of independent source families separately.

Corroboration rules should be explicit and task-specific. For example, a strong event-time claim may require at least one explicit event-date assertion with traceable provenance and either an independent corroborating source or a documented high-specificity primary source. If this rule is not met, classify the claim as insufficient or time unknown rather than promoting capture time.

## Evidence confidence and uncertainty

The current `calculate_event_confidence` function produces a transparent heuristic in `[0,1]` using source reliability, metadata completeness, content integrity, temporal corroboration, and observation-level confidence. These values are not calibrated probabilities. The default source score and default equal component weights are modeling choices and need empirical justification. Missing evidence must be represented explicitly; it must not silently receive a perfect component score.

For every claim, persist component values and missingness, supporting/contradicting evidence, source dependence, confidence version, and uncertainty interval/status. Report confidence as a **heuristic evidence score** until it has been calibrated and externally validated.

To test usefulness, evaluate score ranking against adjudicated claim support labels on development data and report discrimination/ranking metrics. If the paper interprets values as probabilities, fit a calibration method using development data only and report Brier score, log loss, reliability plots, and expected calibration error on held-out data. Do not fit thresholds or calibration on the test set. If there is not enough labeled data for calibration, preserve the heuristic label and report subgroup analysis and uncertainty qualitatively.

## Forensic timeline validation

For each generated event/timeline claim, validate:

1. the event and entity references resolve to the selected Algorithm 2 run;
2. every observation resolves to its Algorithm 1 artifact;
3. original source URI, archive URI, archive service, artifact ID, capture/collection times, storage path, and hash are preserved when available;
4. the payload exists and its calculated SHA-256 matches the locally recorded content hash;
5. a source/manifest hash is compared and reported separately from the local payload hash;
6. temporal values parse, interval starts precede ends, and time types have not been conflated;
7. supporting and contradicting evidence and content-change references are available;
8. any ordering of events is defensible from event-time evidence and precision. Unknown/conflicting events remain unplaced or interval-positioned, not arbitrarily sorted as facts;
9. the output records Algorithm 2 run ID, Algorithm 3 run ID, code/version, configuration, execution time, and validation status.

A valid hash establishes byte-level integrity relative to the reference hash. It does not prove source authenticity, authorship, factual correctness, or source reliability.

## Provenance model aligned with W3C PROV-O

Use the following conceptual mapping:

| HDFR object | PROV-O concept | Example |
|---|---|---|
| Archived HTML/payload and its metadata record | `prov:Entity` | artifact ID, original/archive URI, capture time, content hash |
| Retrieval, local import, parsing, comparison, correlation, reconstruction, validation | `prov:Activity` | activity ID, start/end time, software/version, parameters, status |
| Archive service, dataset publisher, HDFR software, operator/reviewer | `prov:Agent` | named source/provider, software agent/version, reviewer ID where permitted |
| Activity reads archived artifact | `prov:used` | retrieval/parser/correlation activity used input entity |
| Activity creates normalized artifact, observation, change result, match, or event claim | `prov:wasGeneratedBy` | derived entity generated by versioned activity |
| Derived result traces to its input evidence | `prov:wasDerivedFrom` | observation/event claim derived from archived artifact(s) |
| Software/operator participated in an activity | `prov:wasAssociatedWith` | activity associated with software agent/operator |

The provenance graph must be append-only/versioned for analysis activities: corrections create a new review or reconstruction activity linked to the prior records rather than silently rewriting the source artifact. Sensitive reviewer identifiers should follow the study's data-minimization plan.

## Current SQLite mapping and required alignment

The existing database currently stores artifact metadata in `artifacts`, collection executions in `collection_runs`, and errors in `collection_errors`. Algorithm 2 stores run metadata, observations, pair evidence, cluster members, and errors. Algorithm 3 stores runs, JSON timeline records, unresolved claims, validation entries, and errors. This is a relational implementation of selected provenance links, not a complete normalized PROV-O graph.

Before claiming complete PROV-O conformance, add and document explicit activity/agent/entity linkage (or an equivalent versioned provenance table/model), record collection/retrieval and processing activities, and ensure derived entities reference their generation activity and source entities. Do not claim that an undeclared column exists.

Required timestamp/schema reconciliation:

- `capture_time`, `publication_time`, `event_time`, and `collection_time` exist in the artifact schema and remain separate.
- `source_collection_time` is an added artifact metadata column used by Dataset B provenance.
- `modification_time` is currently absent from the declared `artifacts` schema. Add it only through a documented migration, preserve its source and precision, and keep old database compatibility; until then, describe it as optional annotation/output data rather than a persisted artifact field.
- The conceptual evidence record, database column names, Algorithm 1 metadata, Algorithm 2 observations, and Algorithm 3 output must use the same definitions and traceable field mapping.

## Error and unresolved-claim management

- Missing, duplicate, or unknown artifact/observation/cluster references are recorded and excluded only from the affected operation.
- Missing payloads, missing hashes, and hash mismatches receive distinct validation statuses. Do not label unavailable integrity as verified.
- Malformed timestamps are reported with the original raw value. Do not manufacture a replacement event date.
- Conflicting temporal assertions retain every source value and source link.
- Claims without explicit event time remain as event-time-unknown claims; capture, publication, modification, and collection times remain contextual evidence only.
- Insufficiently corroborated or low-confidence claims are marked for review, not deleted.
- Duplicate captures or dependent sources are not counted as independent corroboration without a documented independence assessment.
- Processing errors do not erase the successfully reconstructed claims or source provenance from the same run.

## Evaluation

Evaluate event grouping and timeline reconstruction against adjudicated ground truth. Report event-group pairwise precision/recall/F1, event-time exact/interval accuracy at the annotated precision, conflict detection precision/recall, unresolved/abstention rate, provenance completeness, hash-validation outcomes, and ordering accuracy only where a ground-truth order is defined. Include separate results for supported, conflicting, insufficient, and event-time-unknown cases. Report inter-annotator agreement and adjudication procedures.

Use baseline comparisons such as: exact description/date grouping; description-only grouping; explicit event-date chronological sorting; and provenance-aware reconstruction with conflict and uncertainty states. Ablate source-dependence checks, temporal conflict detection, confidence thresholding, and provenance validation one at a time. Do not use capture-time sorting as event-time ground truth.

## Relationship to contributions

- **C1 — Provenance-Aware Historical Reconstruction:** preserves traceability and integrity status from each event claim to original and archived evidence and to the processing activity.
- **C2 — Uncertainty-Aware Temporal and Entity Correlation:** keeps time dimensions distinct and reports supported, conflicting, insufficient, and unknown-time claims.
- **C3 — Reproducible Experimental Evaluation:** records run IDs, parameters, versions, data splits, and validation outcomes for repeatable evaluation.

See [ALGORITHM2.md](ALGORITHM2.md) for revised entity correlation and [CONTENT_CHANGE_DETECTION.md](CONTENT_CHANGE_DETECTION.md) for the proposed change-analysis module.
