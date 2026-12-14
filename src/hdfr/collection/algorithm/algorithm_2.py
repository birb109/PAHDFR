from __future__ import annotations

"""Algorithm 2: Temporal-Aware Entity Correlation for HDFR.

Correlates entity observations extracted from archived web artifacts. It uses
identity evidence, temporal evidence, and provenance while keeping archive
capture time separate from an inferred historical event time.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
import unicodedata
from typing import Any, Iterable, Mapping
from urllib.parse import quote, unquote, urldefrag, urlparse, urlunparse

@dataclass(frozen=True)
class Provenance:
    """Traceable origin of an observation in the archived evidence corpus."""

    archive_service: str
    original_url: str
    capture_uri: str
    capture_timestamp: datetime | str | None
    artifact_id: str
    content_hash: str | None = None


@dataclass(frozen=True)
class EntityObservation:
    """An entity mention extracted from one preserved web artifact."""

    observation_id: str
    entity_type: str
    attributes: Mapping[str, Any]
    provenance: Provenance
    event_time: datetime | str | None = None
    event_time_end: datetime | str | None = None
    extraction_confidence: float = 1.0


@dataclass
class CorrelationResult:
    clusters: list[list[str]]
    pair_evidence: list[dict[str, Any]]
    errors: list[dict[str, str]]


def _parse_time(value: datetime | str | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
    else:
        raise TypeError("time must be a datetime, ISO-8601 string, or None")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize(value: Any) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value),).casefold().strip()
    text = re.sub(r"\s+", " ", text)
    return text or None


def _normalize_url(value: Any) -> str | None:
    """Normalize URLs for stable linked-entity identification."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    raw = urldefrag(raw)[0]
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.hostname:
        return None
    scheme = parsed.scheme.casefold()
    hostname = parsed.hostname.casefold()
    netloc = hostname
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None:
        if not (
            (scheme == "http" and port == 80)
            or (scheme == "https" and port == 443)
        ):
            netloc = f"{hostname}:{port}"
    path = quote(unquote(parsed.path), safe="/:@!$&'()*+,;=-._~%",)
    return urlunparse((scheme, netloc, path, "", "", "",))


def _hostname(value: Any) -> str | None:
    normalized = _normalize_url(value)
    if normalized:
        return urlparse(normalized).hostname
    raw = str(value or "").strip()
    parsed = urlparse(raw if "://" in raw else f"//{raw}")
    return parsed.hostname.casefold() if parsed.hostname else None


def _values(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple, set)):
        return [item for item in value if item is not None and str(item).strip()]
    return [value] if value is not None and str(value).strip() else []


def _attribute_similarity(left: Any, right: Any) -> float | None:
    left_values, right_values = _values(left), _values(right)
    if not left_values or not right_values:
        return None
    scores = [_similarity(a, b) for a in left_values for b in right_values]
    return max((score for score in scores if score is not None), default=None)



def _build_candidate_pairs(
    valid: list[
        tuple[
            EntityObservation,
            datetime | None,
            datetime | None,
            datetime | None,
            None,
        ]
    ],
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], list[str]]]:
    """Generate candidates using multiple explainable blocks.

    Heading observations are excluded because they usually represent
    section titles rather than independently identifiable entities.

    URL equality is one block, not a requirement. Name/alias, stable IDs,
    email and shared hosts can independently generate candidates, which
    permits review of possible entity/domain changes.
    """
    groups: dict[str, list[int]] = {}
    for index, entry in enumerate(valid):
        observation = entry[0]
        entity_type = _normalize(observation.entity_type)
        if entity_type is None or entity_type == "heading":
            continue
        groups.setdefault(entity_type, []).append(index)
    blocks: dict[str, dict[str, list[int]]] = {}
    for entity_type, indexes in groups.items():
        keys: dict[str, list[int]] = {}
        for index in indexes:
            attrs = valid[index][0].attributes
            for field in ("name", "canonical_name", "alias", "aliases", "former_name", "former_names"):
                for value in _values(attrs.get(field)):
                    normalized = _normalize(value)
                    if normalized:
                        keys.setdefault(f"name:{normalized}", []).append(index)
            for field in ("id", "identifier", "registration_id", "email", "domain", "url",
                          "domains", "domain_aliases", "former_domain", "former_domains",
                          "previous_url", "urls"):
                for value in _values(attrs.get(field)):
                    normalized = _normalize(value)
                    if field in {"domain", "url"}:
                        normalized = _hostname(value) or normalized
                    elif field in {"domains", "domain_aliases", "former_domain", "former_domains", "previous_url", "urls"}:
                        normalized = _hostname(value) or normalized
                    if normalized:
                        block_type = "host" if field in {
                            "domain", "url", "domains", "domain_aliases", "former_domain",
                            "former_domains", "previous_url", "urls"
                        } else field
                        keys.setdefault(f"{block_type}:{normalized}", []).append(index)
        for key, members in keys.items():
            blocks.setdefault(entity_type, {})[key] = members
    reasons: dict[tuple[int, int], set[str]] = {}
    for entity_type, type_blocks in blocks.items():
        for key, indexes in type_blocks.items():
            for pos, left in enumerate(indexes):
                for right in indexes[pos + 1:]:
                    pair = (min(left, right), max(left, right))
                    reasons.setdefault(pair, set()).add(key.split(":", 1)[0])
        # Fuzzy name blocks capture modest spelling changes. They generate
        # candidates only; the final decision uses all available evidence.
        indexes = groups[entity_type]
        for pos, left in enumerate(indexes):
            attrs_l = valid[left][0].attributes
            names_l = [v for f in ("name", "canonical_name", "alias", "aliases", "former_name", "former_names") for v in _values(attrs_l.get(f))]
            for right in indexes[pos + 1:]:
                pair = (min(left, right), max(left, right))
                if pair in reasons:
                    continue
                attrs_r = valid[right][0].attributes
                names_r = [v for f in ("name", "canonical_name", "alias", "aliases", "former_name", "former_names") for v in _values(attrs_r.get(f))]
                if any((_similarity(a, b) or 0.0) >= 0.34 for a in names_l for b in names_r):
                    reasons.setdefault(pair, set()).add("fuzzy_name")
    return sorted(reasons), {pair: sorted(value) for pair, value in reasons.items()}


def _similarity(left: Any, right: Any) -> float | None:
    a, b = _normalize(left), _normalize(right)
    if a is None or b is None:
        return None
    if a == b:
        return 1.0
    tokens_a = set(re.findall(r"[\w]+", a))
    tokens_b = set(re.findall(r"[\w]+", b))
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def _temporal_evidence(a: EntityObservation, b: EntityObservation,
                       capture_a: datetime | None, capture_b: datetime | None,
                       event_a: datetime | None, event_a_end: datetime | None,
                       event_b: datetime | None, event_b_end: datetime | None,
                       half_life_days: float) -> tuple[float, str]:
    """Score temporal compatibility using event dates when present.

    Capture times establish when an archive saw a page; they are used as a
    lower-confidence fallback, never silently equated with the event date.
    """
    if event_a is not None and event_b is not None:
        end_a = event_a_end or event_a
        end_b = event_b_end or event_b
        if end_a < event_b or end_b < event_a:
            return 0.0, "explicit_event_intervals_conflict"
        return 1.0, "explicit_event_intervals_overlap"
    if capture_a is not None and capture_b is not None:
        days = abs((capture_a - capture_b).total_seconds()) / 86400
        factor = max(0.1, 0.5 ** (days / half_life_days))
        return factor, f"capture_time_context_only_{days:.1f}_days_apart_event_date_unknown"
    return 0.5, "temporal_evidence_missing"


def correlate_archived_entities(
    observations: Iterable[EntityObservation],
    *,
    threshold: float = 0.72,
    half_life_days: float = 365.0,
    attribute_weights: Mapping[str, float] | None = None,
    temporal_weight: float = 0.15,
    review_margin: float = 0.15,
    cluster_strategy: str = "contradiction_aware",
    minimum_provenance_fields: tuple[str, ...] = (
        "archive_service", "original_url", "capture_uri", "artifact_id"),
) -> CorrelationResult:
    """Correlate entity observations and return auditable evidence.

    Pair score combines weighted identity evidence, extraction quality, and a
    low-weight temporal feature when available. Missing temporal evidence is
    omitted from the score. Capture-time decay is contextual and cannot
    dominate identity evidence. Invalid observations are reported and skipped.
    All parameters and evidence used in a decision are included in the result.
    """
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("threshold must be finite and between 0 and 1")
    if not math.isfinite(half_life_days) or half_life_days <= 0:
        raise ValueError("half_life_days must be finite and greater than zero")
    if not math.isfinite(temporal_weight) or not 0 <= temporal_weight <= 0.5:
        raise ValueError("temporal_weight must be finite and between 0 and 0.5")
    if not math.isfinite(review_margin) or not 0 <= review_margin <= 1:
        raise ValueError("review_margin must be finite and between 0 and 1")
    if cluster_strategy not in {"contradiction_aware", "connected_components"}:
        raise ValueError("cluster_strategy must be contradiction_aware or connected_components")
    errors: list[dict[str, str]] = []
    valid: list[tuple[EntityObservation, datetime | None, datetime | None,
                      datetime | None, datetime | None]] = []
    seen: set[str] = set()
    for index, item in enumerate(observations):
        try:
            if not isinstance(item, EntityObservation):
                raise TypeError("expected EntityObservation")
            oid = str(item.observation_id).strip()
            if not oid:
                raise ValueError("observation_id is required")
            if oid in seen:
                errors.append({"observation_id": oid, "error": "duplicate ID; skipped",})
                continue
            if (not str(item.entity_type).strip() or not isinstance(item.attributes, Mapping)):
                raise ValueError("entity_type and mapping attributes are required")
            if not isinstance(item.provenance, Provenance):
                raise ValueError("provenance is required")
            missing = [name for name in minimum_provenance_fields
                       if not str(getattr(item.provenance, name, "")).strip()]
            if missing:
                raise ValueError("missing provenance fields: " + ", ".join(missing))
            confidence = float(item.extraction_confidence)
            if (not math.isfinite(confidence) or not 0 <= confidence <= 1):
                raise ValueError("extraction_confidence must be between 0 and 1")
            capture = _parse_time(item.provenance.capture_timestamp)
            event = _parse_time(item.event_time)
            event_end = _parse_time(item.event_time_end)
            if (event is not None and event_end is not None and event_end < event):
                raise ValueError("event_time_end precedes event_time")
            seen.add(oid)
            valid.append((item, capture, event, event_end, None))
        except (TypeError, ValueError, OverflowError) as exc:
            errors.append({"observation_id": str(getattr(item, "observation_id", index)),
                           "error": str(exc)})

    weights = dict(attribute_weights or {})
    pair_evidence: list[dict[str, Any]] = []
    accepted: list[tuple[str, str]] = []

    candidate_pairs, candidate_reasons = _build_candidate_pairs(valid)
    for index_a, index_b in candidate_pairs:
        (
            a,
            capture_a,
            event_a,
            event_a_end,
            _,
        ) = valid[index_a]
        (
            b,
            capture_b,
            event_b,
            event_b_end,
            _,
        ) = valid[index_b]
        evidence: list[tuple[str, float, float]] = []
        weight_evidence: dict[str, float] = {}
        invalid_weight = False
        for key in sorted(set(a.attributes) & set(b.attributes)):
            try:
                weight = float(weights.get(key, 1.0))
            except (TypeError, ValueError):
                weight = math.nan
            if not math.isfinite(weight) or weight < 0:
                errors.append({
                    "observation_id": f"{a.observation_id},{b.observation_id}",
                    "error": f"invalid weight for {key!r}; pair skipped",
                })
                invalid_weight = True
                break
            similarity = _attribute_similarity(a.attributes[key], b.attributes[key])
            if similarity is not None and weight > 0:
                evidence.append((key, similarity, weight))
                weight_evidence[key] = weight
        if invalid_weight or not evidence:
            continue

        identity_score = sum(
            score * weight
            for _, score, weight in evidence
        ) / sum(
            weight
            for _, _, weight in evidence
        )
        temporal_score, temporal_reason = _temporal_evidence(
            a,
            b,
            capture_a,
            capture_b,
            event_a,
            event_a_end,
            event_b,
            event_b_end,
            half_life_days,
        )
        confidence = min(
            float(a.extraction_confidence),
            float(b.extraction_confidence),
        )
        available_temporal = temporal_reason != "temporal_evidence_missing"
        quality_adjusted_identity = identity_score * confidence
        final_score = (
            ((1.0 - temporal_weight) * quality_adjusted_identity)
            + (temporal_weight * temporal_score * confidence)
            if available_temporal else quality_adjusted_identity
        )
        conflict_keys = ("id", "identifier", "registration_id", "email")
        contradictions = []
        for key in conflict_keys:
            left_value = _attribute_similarity(a.attributes.get(key), b.attributes.get(key))
            left_values, right_values = _values(a.attributes.get(key)), _values(b.attributes.get(key))
            if left_values and right_values and left_value == 0.0:
                contradictions.append(key)
        if contradictions:
            decision = "review"
            decision_reason = "conflicting_stable_identifiers"
        elif temporal_reason == "explicit_event_intervals_conflict":
            decision = "review"
            decision_reason = "explicit_event_time_conflict"
        elif final_score >= threshold:
            decision = "correlate"
            decision_reason = "score_above_match_threshold"
        elif final_score >= max(0.0, threshold - review_margin):
            decision = "review"
            decision_reason = "ambiguous_score_or_temporal_conflict"
        else:
            decision = "non_match"
            decision_reason = "score_below_review_band"
        row = {
            "observation_a": a.observation_id,
            "observation_b": b.observation_id,
            "artifact_a": a.provenance.artifact_id,
            "artifact_b": b.provenance.artifact_id,
            "archive_a": a.provenance.archive_service,
            "archive_b": b.provenance.archive_service,
            "capture_a": a.provenance.capture_timestamp,
            "capture_b": b.provenance.capture_timestamp,
            "event_time_a": a.event_time,
            "event_time_b": b.event_time,
            "identity_score": round(identity_score, 4),
            "temporal_score": round(temporal_score, 4),
            "extraction_confidence": round(confidence, 4),
            "score": round(final_score, 4),
            "temporal_reason": temporal_reason,
            "candidate_blocks": candidate_reasons.get((index_a, index_b), []),
            "identity_formula": "weighted_attribute_mean",
            "score_formula": "(1-temporal_weight)*identity*min_extraction_confidence + temporal_weight*temporal*min_extraction_confidence; temporal omitted when unavailable",
            "temporal_weight": temporal_weight if available_temporal else 0.0,
            "decision_reason": decision_reason,
            "contradictory_attributes": contradictions,
            "attribute_evidence": {
                key: round(score, 4)
                for key, score, _ in evidence
            },
            "attribute_weights": weight_evidence,
            "default_attribute_weight": 1.0,
            "weight_selection_note": "equal weights are the transparent uncalibrated baseline unless an explicit weight map is supplied",
            "decision": decision,
            "cluster_decision": "pending",
        }
        pair_evidence.append(row)

        if decision == "correlate":
            accepted.append((
                a.observation_id,
                b.observation_id,
            ))

    # Use conservative, contradiction-aware merging by default. Connected
    # components remain available as an explicit baseline. Refuse a merge if
    # any evaluated cross-cluster candidate is below threshold or ambiguous.
    parent = {item.observation_id: item.observation_id for item, *_ in valid}

    def find(value: str) -> str:
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    score_by_pair = {
        (row["observation_a"], row["observation_b"]): row
        for row in pair_evidence
    }
    for left, right in accepted:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            members_left = [key for key in parent if find(key) == root_left]
            members_right = [key for key in parent if find(key) == root_right]
            cross_evidence = []
            for member_a in members_left:
                for member_b in members_right:
                    key = (member_a, member_b)
                    reverse = (member_b, member_a)
                    row = score_by_pair.get(key) or score_by_pair.get(reverse)
                    if row is not None:
                        cross_evidence.append(row)
            bridge_conflicts = [
                {"observation_a": row["observation_a"],
                 "observation_b": row["observation_b"],
                 "decision": row["decision"],
                 "reason": row["decision_reason"]}
                for row in cross_evidence
                if row["decision"] != "correlate" or row["contradictory_attributes"]
            ]
            unsafe_bridge = bool(bridge_conflicts)
            if cluster_strategy == "contradiction_aware" and unsafe_bridge:
                linked_row = score_by_pair.get((left, right)) or score_by_pair.get((right, left))
                if linked_row is not None:
                    linked_row["cluster_decision"] = "rejected_bridge"
                    linked_row["bridge_conflicts"] = bridge_conflicts
                continue
            linked_row = score_by_pair.get((left, right)) or score_by_pair.get((right, left))
            if linked_row is not None:
                linked_row["cluster_decision"] = "merged"
            parent[root_right] = root_left
    groups: dict[str, list[str]] = {}
    for observation_id in parent:
        groups.setdefault(find(observation_id), []).append(observation_id)
    clusters = sorted((sorted(ids) for ids in groups.values()), key=lambda ids: ids[0])
    return CorrelationResult(clusters, pair_evidence, errors)


if __name__ == "__main__":
    p1 = Provenance("Archive-A", "https://example.org/about",
                    "https://archive-a.example/capture/1", "2024-01-10T10:00:00Z", "artifact-1")
    p2 = Provenance("Archive-B", "https://example.org/about",
                    "https://archive-b.example/capture/2", "2024-02-01T10:00:00Z", "artifact-2")
    data = [
        EntityObservation("obs-1", "organization",
                          {"name": "Example Research Group", "domain": "example.org"}, p1),
        EntityObservation("obs-2", "organization",
                          {"name": "Example Research Group", "domain": "example.org"}, p2),
    ]
    print(correlate_archived_entities(data))


