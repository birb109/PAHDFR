# Dataset B annotation protocol

## Status

The current Dataset B contains 199 archive snapshots, but `events.csv` has no
verified event records. No independent review or adjudication is recorded yet.
The assignment file contains placeholder IDs (`reviewer A`, `reviewer B`, and
`Adjudicator`) for the seven collected entities, but every status remains
`not_started`; the decision file has no review records. These placeholders do
not identify actual reviewers or prove that annotation has started. Replace
them with stable reviewer IDs that map to two independent human reviewers and
a distinct adjudicator before review. Keep event times unresolved until the
source-based review below is complete. Agreement cannot be calculated until
both independent reviewers submit comparable decisions.

The archived HTML contains 18 explicit `article:published_time` values. Ten
are recorded as unverified candidates; eight conflict with legacy
`publication_time` values of unknown provenance and remain unresolved with
both values preserved. The other 28 non-empty legacy values are also
unverified, while 153 snapshots have no publication time. These publication
metadata findings do not establish real-world event times.

The duplicate-label file contains four **pending exact-byte candidates** found
by hashing the local payloads. Their `is_duplicate` values are intentionally
blank; these are not adjudicated ground truth and must not be used as final
evaluation labels.

The Dataset B entity, entity-match, change, and metadata-quality label files
currently contain headers only. They are not implicitly negative labels for
all 199 artifacts. Add records only for candidates with appropriate evidence,
and use the coverage report to distinguish an empty annotation scope from
reviewed negative examples.

## Duplicate-pair review

Review each candidate in `ground_truth/duplicate_labels.csv` independently.
The SHA-256 evidence identifies byte-identical local payloads, but reviewers
must decide whether the pair represents duplicate artifacts under the study's
definition. Fill reviewer IDs and decisions separately, then record the
adjudicator and final `is_duplicate` value only after resolving disagreement.
Reviewer decisions must be `duplicate` or `not_duplicate`; `is_duplicate`
must be `true` or `false` only after adjudication. Set
`annotation_status=adjudicated` only after that process; otherwise leave the
candidate pending and exclude it from evaluation metrics.

## Annotation unit and required evidence

Annotate a specific, externally verifiable event associated with one of the
seven case studies during that entity's observation window. Do not equate an
archive capture with an organizational event. In particular:

- `capture_time` is when an archive captured a page.
- `source_last_modified_time` is a server-provided modification assertion,
  not necessarily a publication or event date.
- `publication_time` is usable only when its source and meaning are recorded.
- `event_time` requires evidence that the real-world event occurred at that
  time; it must not be copied from an archive timestamp.

Prefer primary sources: official organization announcements, project release
notes, governance records, official documentation or reports, and public
regulatory filings. Cite a stable URL and title, preserve the relevant quote,
record the source's own publication date separately, and state date precision.
An archived copy may help preserve a source, but its capture timestamp is not
the event date.

## Decisions

Use the following `decision_status` values in
`ground_truth/event_review_decisions.csv`:

- `verified`: the cited source explicitly supports the event and date.
- `unknown`: the reviewer searched the defined official-source scope but could
  not establish a date.
- `unresolved`: evidence is missing, indirect, or conflicting and requires
  adjudication or more research.
- `not_event`: the candidate was reviewed and is not a qualifying event.
- `pending`: the reviewer has not completed this candidate; exclude it from
  agreement calculations.

For event-existence agreement, only `verified` (event exists) and `not_event`
(event does not exist) are determinate labels. Exclude `unknown`, `unresolved`,
and `pending` from that metric, but retain submitted `unknown` and `unresolved`
labels in decision-status agreement. Use only pairs where both reviewers
submitted `verified` with dates for event-type and date agreement.

Use an empty `event_time` for `unknown`, `unresolved`, `not_event`, and
`pending`. Do not fill an approximate date unless a source explicitly supports
the stated precision. When only a year is supported, use a year-level value and
set `temporal_precision=year`; do not manufacture a month or day.

## Independent review and adjudication

1. Assign each entity and observation window in
   `ground_truth/event_review_assignments.csv` to two named reviewers.
2. Reviewers independently search the same documented source scope. They must
   not see the other reviewer's decision before submitting their row.
3. Each reviewer records candidate event type, status, date, precision, source
   title/URL, source publication date, evidence quote, and rationale as a
   separate row in `event_review_decisions.csv`.
4. Compare records only after both reviewers submit. Resolve disagreements
   with an identified adjudicator and preserve both original decisions.
5. Add only adjudicated records to `events.csv`. Keep unknown and unresolved
   candidates in the decision log; never silently convert them to negative
   labels.

Report the number of candidates reviewed by both reviewers, incomplete pairs,
raw agreement, Cohen's kappa for categorical decision status and (among
verified events) event type, and the adjudication count. Kappa is not
interpretable when there are no paired decisions or when expected agreement is
1.0; report it as not computable rather than as zero. Event dates should also
be reported with exact-date agreement and precision-aware error summaries;
nominal kappa on dates alone is not a substitute for those measures.

Candidate records are leads for review, not final labels. A candidate may
retain a blank Event Time even when its source publication date is known; do
not promote the publication date to Event Time unless the source explicitly
supports that interpretation and the independent review/adjudication process
accepts it.

Run the coverage and agreement reports after reviewing the current records:

```powershell
py -u scripts/report_dataset_b_ground_truth.py
py -u scripts/report_dataset_b_agreement.py
```

## Extending the benchmark

Add archive captures only when the source URI, archive locator, collection
time, and payload bytes can be retained. Preserve new Common Crawl WARC ranges
and Wayback replay response bodies under `data/dataset_b/source_payloads/`;
keep the extracted HTML payload separate. Store each hash with an explicit
scope and append every transformation to
`data/dataset_b/metadata/payload_transformations.jsonl`. Do not replace
existing manifest hashes during re-downloads.
