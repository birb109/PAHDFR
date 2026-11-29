# Algorithm 3: Provenance-Aware Temporal Reconstruction and Evidence Validation

## Integration with Algorithm 1 and Algorithm 2

Algorithm 3 is the temporal reconstruction and evidence validation component of the HDFR framework. It is designed to operate after historical artifacts have been collected and preserved by Algorithm 1 and entity observations have been correlated by Algorithm 2.

Algorithm 1 stores artifact metadata in the shared SQLite database, `data/hdfr.db`, through the `ArtifactStorage` class. The `artifacts` table contains fields such as `artifact_id`, `source`, `source_uri`, `archive_uri`, `capture_time`, `collection_time`, `publication_time`, `event_time`, `content_hash`, `storage_path`, `entity_id`, `evidence_confidence`, and `supporting_artifacts`.

Algorithm 2 reads the preserved artifacts and generates entity observations, pair-level correlation evidence, and candidate entity clusters. Its results are stored in the `algorithm2_observations`, `algorithm2_pair_evidence`, and `algorithm2_cluster_members` tables.

Algorithm 3 uses these existing records as its evidence foundation. It does not repeat artifact collection or entity matching. Instead, it associates relevant artifacts with candidate entities, examines their temporal metadata, validates evidence references, and constructs provenance-linked historical timelines.

The proposed integration follows this data flow:

```text
Algorithm 1
    |
    | Preserved artifacts and provenance metadata
    v
Algorithm 2
    |
    | Entity observations, pair evidence, and clusters
    v
Algorithm 3
    |
    | Reconstructed timelines and evidence validation
    v
Historical Reconstruction Results
```

Algorithm 3 must not modify the original artifact records or treat an archive capture timestamp as the date of the historical event described by an artifact.

## Role in the HDFR Framework

Algorithm 3 addresses the temporal reconstruction and evidence validation stages of the HDFR methodology.
Its primary objective is to reconstruct candidate historical timelines from preserved web artifacts while maintaining traceability between each reconstructed event and its supporting evidence.
The algorithm focuses on four requirements:
1. **Temporal distinction:** Maintain separate representations of archive capture time, publication time, event time, and collection time.
2. **Evidence correlation:** Associate candidate historical events with relevant artifacts and entity clusters produced by the preceding algorithms.
3. **Provenance preservation:** Retain references to the original artifacts, source URLs, archive URIs, content hashes, and supporting evidence.
4. **Uncertainty handling:** Preserve missing, incomplete, or conflicting temporal information rather than assigning unsupported event dates.
The algorithm produces candidate historical timelines. It does not automatically establish that every inferred event is a verified real-world fact.

## Input

The proposed input to Algorithm 3 consists of preserved artifact records from Algorithm 1 and entity correlation results from Algorithm 2.

### 1. Artifact records

Each artifact record is obtained from the existing `artifacts` table and may contain:
- `artifact_id`: Unique identifier of the preserved artifact.
- `source`: Name of the archive or source service.
- `source_uri`: Original URL of the web resource.
- `archive_uri`: URI identifying the archived capture.
- `capture_time`: Time when the archive captured the resource.
- `collection_time`: Time when the HDFR system retrieved or collected the artifact.
- `publication_time`: Publication timestamp associated with the artifact, when available.
- `event_time`: Event date extracted or associated with the artifact, when available.
- `content_hash`: Hash used to identify and verify the preserved content.
- `storage_path`: Location of the preserved artifact.
- `entity_id`: Entity identifier, when available.
- `evidence_confidence`: Existing confidence value associated with the artifact.
- `supporting_artifacts`: References to other artifacts supporting the record.
Not every artifact contains all temporal fields. Missing values must remain explicitly unavailable rather than being inferred from unrelated timestamps.

### 2. Entity correlation results

Algorithm 3 uses the outputs of Algorithm 2:
- `run_id`: Identifier of the Algorithm 2 execution.
- `observation_id`: Identifier of an entity observation.
- `artifact_id`: Identifier of the artifact containing the observation.
- `entity_type`: Type of the observed entity.
- `attributes`: Entity attributes used during correlation.
- `event_time` and `event_time_end`: Optional event date or interval extracted from the artifact.
- `clusters`: Candidate groups of correlated entity observations.
- `pair_evidence`: Evidence and scores supporting or questioning entity relationships.
A cluster represents a candidate entity history, not a guaranteed real-world identity. Algorithm 3 therefore retains the original observation and artifact references when constructing a timeline.

### 3. Configuration parameters

The proposed reconstruction procedure may use the following parameters:
- `entity_cluster_id`: Identifier of the candidate entity cluster being reconstructed.
- `algorithm2_run_id`: Identifier of the Algorithm 2 run whose results are used.
- `minimum_evidence_confidence`: Minimum evidence confidence required for a finding to be considered sufficiently supported.
- `temporal_conflict_policy`: Policy for retaining and reporting conflicting date evidence.
- `require_content_hash`: Whether an artifact must have a content hash to pass integrity validation.
Parameter values should be recorded for reproducibility. The implementation must distinguish configurable thresholds from facts obtained directly from source artifacts.
## Output

Algorithm 3 produces a reconstruction result containing the following components.

### 1. Reconstructed timeline

A chronological collection of candidate historical events. Each timeline item should contain:
- `event_id`: Unique identifier of the reconstructed event.
- `entity_cluster_id`: Candidate entity cluster associated with the event.
- `event_description`: Description of the event supported by the evidence.
- `event_time`: Inferred or extracted event date, if available.
- `event_time_end`: End of the event interval, if applicable.
- `temporal_status`: Status indicating whether the event time is known, uncertain, conflicting, or unavailable.
- `supporting_artifacts`: Artifact identifiers supporting the event.
- `evidence_confidence`: Confidence score associated with the event.
- `provenance`: References to the original sources and preserved artifacts.

### 2. Evidence validation report

A report describing the validation status of the evidence used in reconstruction. It includes:
- Artifact existence and reference validation.
- Content hash verification, when a stored artifact and hash are available.
- Provenance completeness.
- Temporal metadata consistency.
- Supporting artifact availability.
- Missing or conflicting evidence.
- Validation errors and warnings.

### 3. Unresolved temporal claims

Claims that cannot be assigned a sufficiently supported event date are retained separately. Examples include:
- An artifact contains an event description but no explicit event date.
- Different artifacts provide conflicting event dates.
- The only available timestamp is an archive capture timestamp.
- Supporting artifacts cannot be retrieved or validated.

These claims are not discarded. They remain available for subsequent review and evaluation.

## Evidence and Temporal Model

### 1. Temporal dimensions

Algorithm 3 distinguishes the following temporal dimensions:
| Temporal dimension | Symbol | Meaning |
|---|---|---|
| Archive capture time | \(T_{arc}\) | Time when an archive captured a web resource |
| Publication time | \(T_{pub}\) | Time when the content was published |
| Event time | \(T_{evt}\) | Time when the described real-world event occurred |
| Collection time | \(T_{col}\) | Time when the HDFR system retrieved the artifact |
These timestamps represent different events in the evidence lifecycle and must not be treated as interchangeable.
In particular:
\[
T_{arc} \not\Rightarrow T_{evt}
\]
An archive capture timestamp only establishes that a resource was captured at a particular time. It does not prove that the event described in the resource occurred at that time.
Similarly, collection time records the system's retrieval activity and must not be interpreted as a publication or event date.
The current repository's `artifacts` table stores these four timestamp fields. A separate modification-time field is not currently defined in that schema. If modification time is introduced in a future version, it should be represented as an additional temporal dimension rather than being substituted for another timestamp.

### 2. Evidence Data Model

Each preserved artifact can be represented using the following evidence tuple:
\[
A_i =
(id_{art}, uri_{src}, uri_{arc}, T_{arc}, T_{pub},
T_{evt}, h_{cnt}, id_{ent}, c_{evd}, \mathcal{S}_{sup})
\]
Where:
- \(id_{art}\): Artifact identifier.
- \(uri_{src}\): Original source URI.
- \(uri_{arc}\): Archive capture URI.
- \(T_{arc}\): Archive capture time.
- \(T_{pub}\): Publication time.
- \(T_{evt}\): Event time.
- \(h_{cnt}\): Content hash.
- \(id_{ent}\): Associated entity identifier.
- \(c_{evd}\): Evidence confidence.
- \(\mathcal{S}_{sup}\): Set of supporting artifact references.
Collection time \(T_{col}\) is retained as operational metadata in the artifact record.
The tuple is a conceptual representation of the evidence used by the reconstruction process. It does not imply that every field is available for every artifact.

## Processing Steps

Algorithm 3 follows the steps below.

### Step 1. Load and validate input records

Retrieve the selected artifact records from Algorithm 1 and the corresponding entity observations and clusters from Algorithm 2.

Validate that:
- Each artifact has a non-empty and unique `artifact_id`.
- Each referenced artifact exists in the Algorithm 1 artifact store.
- Entity observations refer to existing artifact identifiers.
- The selected Algorithm 2 run and cluster references are valid.
- Available timestamps can be parsed.
- Confidence values are within the range from 0 to 1.
Invalid records are reported and excluded from the affected reconstruction operation. Valid records continue to be processed.

### Step 2. Associate artifacts with candidate entity clusters

Use the `algorithm2_cluster_members` and `algorithm2_observations` records to identify the artifacts associated with each candidate entity cluster.
For each cluster:
1. Retrieve its observation identifiers.
2. Resolve each observation to its original `artifact_id`.
3. Retrieve the corresponding artifact metadata.
4. Preserve the relationship between the cluster, observations, and artifacts.
Artifacts without a valid cluster association may be retained as unassigned evidence rather than being assigned to an entity without supporting information.

### Step 3. Normalize temporal metadata

Parse available timestamps into a consistent datetime representation, preferably UTC.
Keep the four temporal dimensions separate:
- Archive capture time.
- Publication time.
- Event time.
- Collection time.
Do not replace a missing event date with a capture or collection timestamp.
When an event date is represented as an interval, retain both its start and end values. When only partial temporal information is available, preserve its original precision and uncertainty.

### Step 4. Generate candidate historical event records

Examine the temporal and descriptive information associated with each artifact and its entity observations.
Create candidate event records using available event descriptions, event dates, entity references, and supporting artifact relationships.
When multiple artifacts refer to the same candidate event, associate them as supporting evidence rather than automatically creating duplicate events.
A candidate event must retain the artifact identifiers from which its information was obtained.

### Step 5. Correlate supporting temporal evidence

Compare temporal information across artifacts associated with the same candidate entity or event.
The comparison considers:
- Agreement between explicit event dates.
- Overlap between event intervals.
- Agreement between publication dates.
- The chronological relationship between archive captures.
- Conflicting or missing temporal information.
Archive capture times can help establish when evidence was available in an archive. However, they must not independently establish the date of the real-world event.
When different artifacts provide incompatible event dates, preserve the competing values and mark the temporal claim as conflicting or requiring review.

### Step 6. Validate artifact provenance and integrity

For each candidate event, inspect its supporting artifact references.
Validation includes:
1. Confirming that referenced artifact identifiers exist.
2. Checking that original source URIs and archive URIs are available.
3. Comparing the stored content hash with the hash of the preserved content, when the content is accessible.
4. Checking whether the supporting artifact references resolve to valid records.
5. Recording missing or incomplete provenance information.
An artifact that cannot be validated must not be silently treated as verified evidence. Its validation status should be retained in the report.

### Step 7. Assess evidence confidence and uncertainty

Assess the strength of each candidate event using the available evidence.
The assessment may consider:
- Source reliability.
- Metadata completeness.
- Content integrity.
- Temporal consistency.
- Cross-artifact corroboration.
A conceptual evidence confidence model is:
\[
C_{event} =
w_s C_s +
w_m C_m +
w_i C_i +
w_t C_t
\]
Subject to:
\[
w_s+w_m+w_i+w_t=1
\]
Where:
- \(C_s\): Source reliability score.
- \(C_m\): Metadata completeness score.
- \(C_i\): Content integrity score.
- \(C_t\): Temporal corroboration score.
- \(w_s,w_m,w_i,w_t\): Configurable weights.
Each component is normalized to the range \([0,1]\).
This equation is a proposed heuristic for organizing evidence quality. Its weights and scoring rules must be explicitly defined and evaluated before the score is interpreted as a calibrated probability.
If required evidence is missing, the corresponding component must be marked unavailable or handled according to a documented scoring policy. Missing evidence must not automatically receive a perfect score.

### Step 8. Resolve temporal conflicts and preserve unresolved claims

Classify each candidate event according to its temporal evidence:
- **Supported:** The event date has sufficient supporting evidence.
- **Uncertain:** A possible date exists, but the available evidence is incomplete.
- **Conflicting:** Different supporting artifacts provide incompatible dates.
- **Unavailable:** No defensible event date can be established.
The algorithm must not force all candidate events into a fully ordered timeline when their temporal relationships cannot be established.
Unresolved claims and conflicting dates are retained for review.

### Step 9. Construct the historical timeline

Group candidate events by entity cluster and arrange events chronologically when their event dates or intervals support that ordering.
Each timeline item retains:
- Event information.
- Temporal values and status.
- Supporting artifact identifiers.
- Provenance references.
- Evidence confidence.
- Validation results.
Events with unknown or conflicting dates are retained in a separate unresolved section or marked as temporally unplaced.

### Step 10. Generate reconstruction and validation results

Return the reconstructed timelines, unresolved temporal claims, validation report, and processing errors.
The output should preserve enough information to reproduce the reconstruction process, including:
- Algorithm 2 run identifier.
- Entity cluster identifier.
- Artifact identifiers.
- Evidence references.
- Algorithm version.
- Configuration parameters.
- Processing timestamp.

## Error Handling

Algorithm 3 applies the following error-handling rules:
- Missing or duplicate artifact identifiers are reported.
- References to artifacts that do not exist are rejected for the affected operation.
- Invalid or malformed timestamps are reported without inventing replacement values.
- Missing event dates do not prevent an artifact from contributing other forms of evidence.
- Archive capture time and collection time are never automatically substituted for event time.
- Missing content files or hash mismatches are recorded as validation failures or warnings, depending on the validation condition.
- Missing provenance fields reduce the completeness of the evidence record and are explicitly reported.
- Conflicting event dates are retained as unresolved temporal claims.
- Invalid confidence values are rejected.
- A candidate event without sufficient supporting evidence is not presented as a verified historical event.

## Reference Implementation

The Python implementation is provided in:

`src/hdfr/collection/algorithm/algorithm_3.py`

The implementation is intended to provide the temporal reconstruction and evidence validation logic using the artifact records produced by Algorithm 1 and the entity correlation results produced by Algorithm 2.
The implementation should preserve the existing SQLite database structure unless an additional persistence requirement is identified. Any new database tables or changes to the existing schema should be documented separately.

## Relationship to the Research Contributions

Algorithm 3 contributes to the central research objectives of the HDFR framework:
- **C1 — Provenance-Aware Historical Reconstruction:** Maintains traceable links between reconstructed findings and their original artifacts.
- **C2 — Uncertainty-Aware Temporal and Entity Correlation:** Preserves distinct timestamp types, temporal conflicts, incomplete evidence, and uncertainty during timeline reconstruction.
- **C3 — Reproducible Experimental Evaluation:** Retains algorithm versions, input references, configuration parameters, and validation results to support repeatable experiments.
Together, Algorithm 1, Algorithm 2, and Algorithm 3 provide an integrated workflow for collecting historical web evidence, correlating candidate entities, and reconstructing provenance-aware historical timelines.