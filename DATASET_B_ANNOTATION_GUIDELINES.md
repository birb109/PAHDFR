# Dataset B annotation protocol

## Status

The current Dataset B contains 199 archive snapshots for seven entities, but
`events.csv` has no verified event records. Three more entities (R008-R010)
are configured without archive snapshots or reviewer assignments; they are
not yet evidence-bearing case studies and must not enter evaluation. No
independent review or adjudication is recorded. For R001-R007, the user
assigned reviewer IDs `PN001` and `TH001` and adjudicator ID `TN001`; all
review statuses remain `not_started`. Assignment is not evidence that a
person has completed annotation. Keep event times unresolved until the
source-based review below is complete. Agreement cannot be calculated until
both independent reviewers submit comparable decisions. With no adjudicated
events, Dataset B currently cannot support a measured real-world
timeline-reconstruction accuracy claim.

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

Annotate a specific, externally verifiable event associated with an
evidence-bearing entity during its observation window. Do not equate an
archive capture with an organizational event. In particular:

- `capture_time` is when an archive captured a page.
- `source_last_modified_time` is a server-provided modification assertion,
  not necessarily a publication or event date.
- `publication_time` is usable only when its source and meaning are recorded.
- `event_time` requires evidence that the real-world event occurred at that
  time; it must not be copied from an archive timestamp.

Use primary sources: official organization announcements, project release
notes, governance records, official documentation or reports, and public
regulatory filings. A source must support both the event and its claimed
occurrence date; a page's publication date alone does not establish when the
event occurred. Cite the source URL and title, preserve the exact relevant
quote, record the source's own publication date separately, state date
precision, and explain the evidence in the rationale. For `unknown`, record
which official source locations and search approach were checked so the
negative search is reproducible. An archived copy may preserve a source, but
its capture timestamp is not the event date.

## Decisions

Use the following `decision_status` values in
`ground_truth/event_review_decisions.csv`:

- `verified`: the cited source explicitly supports the event and date.
- `unknown`: the reviewer searched the defined official-source scope but could
  not establish a date.
- `unresolved`: evidence is missing, indirect, or conflicting and requires
  adjudication or more research.
- `not_event`: the candidate was reviewed and is not a qualifying event.

Do not submit a decision row until the reviewer has completed the candidate;
unreviewed candidates remain pending in `event_candidates.csv` and are excluded
from agreement calculations. Use an empty `event_time` for `unknown`,
`unresolved`, and `not_event`. Do not fill an approximate date unless a source
explicitly supports the stated precision. When only a year is supported, use a
year-level value and set `temporal_precision=year`; do not manufacture a month
or day.

`verified` means the cited primary source explicitly supports an event and its
occurrence date. `not_event` means the candidate does not qualify under this
definition; it does not mean that no qualifying event occurred during an
entity's entire observation window. `unknown` is appropriate only after the
reviewer completes the documented source search. Do not use archive captures,
page publication metadata, or HTTP `Last-Modified` as substitutes for event
evidence.

## Independent review and adjudication

1. Assign each entity and observation window in
   `ground_truth/event_review_assignments.csv` to two named reviewers.
2. Reviewers independently search the same documented source scope. They must
   not see the other reviewer's decision before submitting their row. The
   current Streamlit app does not authenticate users or isolate access; do
   not use one shared app/workspace for blinded annotation unless it is
   deployed with access controls that enforce reviewer separation.
3. Each reviewer records candidate event type, status, date, precision, source
   title/URL, source publication date, evidence quote, and rationale as a
   separate row in `event_review_decisions.csv`.
4. Compare records only after both reviewers submit. Resolve disagreements
   with an identified adjudicator who records an evidence-based rationale and
   preserves both original decisions. Use `request_more_evidence` if a
   disagreement cannot yet be resolved; use `unresolved` rather than forcing
   a final label when evidence remains insufficient or conflicting.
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

Run the agreement report after annotations are entered:

```powershell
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
