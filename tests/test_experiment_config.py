from __future__ import annotations

import unittest
from datetime import datetime, timezone

from src.hdfr.collection.algorithm.algorithm_2 import (
    EntityObservation,
    Provenance,
    correlate_archived_entities,
)
from src.hdfr.collection.algorithm.content_change import compare_content
from src.hdfr.experiment_config import load_experiment_config


class ExperimentConfigTests(unittest.TestCase):
    def test_official_configuration_values(self) -> None:
        config = load_experiment_config()
        self.assertEqual(config["correlation_threshold"], 0.4)
        self.assertEqual(config["temporal_half_life_days"], 90)
        self.assertEqual(config["temporal_weight"], 0.0)
        self.assertEqual(config["evidence_confidence_threshold"], 0.5)
        self.assertEqual(config["content_similarity_threshold"], 0.92)

    def test_explicit_overrides_are_retained_in_run_configuration(self) -> None:
        config = load_experiment_config(overrides={"correlation_threshold": 0.45})
        self.assertEqual(config["correlation_threshold"], 0.45)
        self.assertEqual(config["_overrides"], {"correlation_threshold": 0.45})

    def test_zero_temporal_weight_makes_half_life_irrelevant_to_score(self) -> None:
        def observation(observation_id: str, artifact_id: str, capture_day: int):
            return EntityObservation(
                observation_id=observation_id,
                entity_type="organization",
                attributes={"name": "Example Organization", "domain": "example.test"},
                provenance=Provenance(
                    archive_service="test",
                    original_url="https://example.test/",
                    capture_uri=f"https://archive.test/{artifact_id}",
                    capture_timestamp=datetime(
                        2020, 1, capture_day, tzinfo=timezone.utc
                    ),
                    artifact_id=artifact_id,
                ),
            )

        observations = [
            observation("obs-a", "artifact-a", 1),
            observation("obs-b", "artifact-b", 31),
        ]
        default_result = correlate_archived_entities(observations).pair_evidence[0]
        short_half_life = correlate_archived_entities(
            observations, threshold=0.4, half_life_days=30, temporal_weight=0
        ).pair_evidence[0]
        long_half_life = correlate_archived_entities(
            observations, threshold=0.4, half_life_days=365, temporal_weight=0
        ).pair_evidence[0]

        self.assertNotEqual(
            short_half_life["temporal_score"], long_half_life["temporal_score"]
        )
        self.assertEqual(short_half_life["score"], long_half_life["score"])
        self.assertEqual(short_half_life["temporal_weight"], 0.0)
        self.assertEqual(default_result["temporal_weight"], 0.0)

    def test_missing_timestamp_is_omitted_from_the_score(self) -> None:
        def observation(observation_id: str, artifact_id: str):
            return EntityObservation(
                observation_id=observation_id,
                entity_type="organization",
                attributes={"name": "Example Organization", "domain": "example.test"},
                provenance=Provenance(
                    archive_service="test",
                    original_url="https://example.test/",
                    capture_uri=f"https://archive.test/{artifact_id}",
                    capture_timestamp=None,
                    artifact_id=artifact_id,
                ),
                extraction_confidence=0.8,
            )

        result = correlate_archived_entities(
            [observation("obs-a", "artifact-a"), observation("obs-b", "artifact-b")]
        )
        evidence = result.pair_evidence[0]

        self.assertEqual(evidence["temporal_reason"], "temporal_evidence_missing")
        self.assertAlmostEqual(
            evidence["score"], round(evidence["identity_score"] * 0.8, 4)
        )

    def test_content_change_default_uses_official_threshold(self) -> None:
        result = compare_content(b"<p>same</p>", b"<p>same</p>")
        self.assertEqual(result["similarity_threshold"], 0.92)


if __name__ == "__main__":
    unittest.main()
