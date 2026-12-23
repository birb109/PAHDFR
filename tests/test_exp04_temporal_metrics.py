from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from src.hdfr.experiments.exp04_temporal_reconstruction import (
    bootstrap_mae_ci,
    build_predictions,
    score_predictions,
)


UTC = timezone.utc


class Exp04TemporalMetricTests(unittest.TestCase):
    def test_midpoint_baseline_does_not_apply_the_provenance_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_dir:
            root = Path(temporary_dir)
            dataset = root / "data" / "dataset_a"
            for artifact_id, name in (
                ("E001_S01", "Example"),
                ("E001_S02", "Example International"),
            ):
                html_path = dataset / "raw" / "E001" / f"{artifact_id}.html"
                html_path.parent.mkdir(parents=True, exist_ok=True)
                html_path.write_text(
                    f"<title>{name}</title><h1>{name}</h1>",
                    encoding="utf-8",
                )

            snapshots = [
                {
                    "artifact_id": "E001_S02",
                    "capture_time": "2020-03-31T00:00:00Z",
                    "publication_time": "2020-03-24T00:00:00Z",
                    "source_uri": "https://example.test/",
                    "archive_uri": "",
                    "html_path": "raw/E001/E001_S02.html",
                },
                {
                    "artifact_id": "E001_S01",
                    "capture_time": "2020-01-01T00:00:00Z",
                    "publication_time": "2019-12-25T00:00:00Z",
                    "source_uri": "https://example.test/",
                    "archive_uri": "https://archive.test/E001_S01",
                    "html_path": "raw/E001/E001_S01.html",
                },
            ]

            simple = build_predictions(snapshots, root, "simple_midpoint")
            proposed = build_predictions(snapshots, root, "proposed")
            capture = build_predictions(snapshots, root, "capture")

            self.assertEqual(len(simple), 1)
            self.assertEqual(len(proposed), 0)
            self.assertEqual(simple[0]["artifact_before"], "E001_S01")
            self.assertEqual(simple[0]["artifact_after"], "E001_S02")
            self.assertEqual(
                simple[0]["predicted_time"],
                datetime(2020, 2, 15, tzinfo=UTC),
            )
            self.assertEqual(
                capture[0]["predicted_time"],
                datetime(2020, 3, 31, tzinfo=UTC),
            )

    def test_scoring_reports_false_positives_and_false_negatives(self) -> None:
        predictions = [
            {
                "entity_id": "E001",
                "event_type": "rename",
                "artifact_before": "E001_S01",
                "artifact_after": "E001_S02",
                "predicted_time": datetime(2020, 2, 1, tzinfo=UTC),
                "midpoint_estimate": datetime(2020, 2, 1, tzinfo=UTC),
                "interval_start": datetime(2020, 1, 1, tzinfo=UTC),
                "interval_end": datetime(2020, 3, 1, tzinfo=UTC),
                "provenance_complete": True,
            },
            {
                "entity_id": "E002",
                "event_type": "rename",
                "artifact_before": "E002_S01",
                "artifact_after": "E002_S02",
                "predicted_time": datetime(2020, 2, 1, tzinfo=UTC),
                "midpoint_estimate": datetime(2020, 2, 1, tzinfo=UTC),
                "interval_start": datetime(2020, 1, 1, tzinfo=UTC),
                "interval_end": datetime(2020, 3, 1, tzinfo=UTC),
                "provenance_complete": True,
            },
        ]
        ground_truth = [
            {
                "event_id": "EV_E001_RENAME",
                "entity_id": "E001",
                "event_type": "rename",
                "before_artifact_id": "E001_S01",
                "after_artifact_id": "E001_S02",
                "_date": datetime(2020, 2, 1, tzinfo=UTC),
            },
            {
                "event_id": "EV_E003_RENAME",
                "entity_id": "E003",
                "event_type": "rename",
                "before_artifact_id": "E003_S01",
                "after_artifact_id": "E003_S02",
                "_date": datetime(2020, 2, 1, tzinfo=UTC),
            },
        ]

        result, matched, false_positives, false_negatives = score_predictions(
            "Simple Midpoint Baseline", "test", predictions, ground_truth
        )

        self.assertEqual(result["matched_events"], 1)
        self.assertEqual(result["false_positives"], 1)
        self.assertEqual(result["false_negatives"], 1)
        self.assertEqual(len(matched), 1)
        self.assertEqual(len(false_positives), 1)
        self.assertEqual(len(false_negatives), 1)
        self.assertEqual(bootstrap_mae_ci([1.0, 2.0]), bootstrap_mae_ci([1.0, 2.0]))


if __name__ == "__main__":
    unittest.main()
