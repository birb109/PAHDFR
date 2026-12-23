import csv
import tempfile
import unittest
from pathlib import Path

from scripts.report_dataset_b_agreement import (
    build_report,
    cohens_kappa,
    raw_agreement,
)


class CohenKappaTests(unittest.TestCase):
    def test_perfect_agreement(self) -> None:
        value, note = cohens_kappa([
            ("verified", "verified"),
            ("unknown", "unknown"),
            ("unresolved", "unresolved"),
        ])
        self.assertAlmostEqual(value, 1.0)
        self.assertEqual(note, "")

    def test_expected_agreement_one_is_not_reported_as_zero(self) -> None:
        value, note = cohens_kappa([
            ("verified", "verified"),
            ("verified", "verified"),
        ])
        self.assertIsNone(value)
        self.assertIn("undefined", note)

    def test_no_pairs_has_no_raw_agreement(self) -> None:
        self.assertIsNone(raw_agreement([]))
        value, note = cohens_kappa([])
        self.assertIsNone(value)
        self.assertIn("no complete", note)

    def test_datetime_equivalence_uses_normalized_precision_intervals(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ground_truth = Path(temporary) / "ground_truth"
            ground_truth.mkdir()
            candidate_path = ground_truth / "event_candidates.csv"
            with candidate_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["candidate_id", "candidate_status"])
                writer.writeheader()
                writer.writerow({
                    "candidate_id": "EV-1",
                    "candidate_status": "pending",
                })
            decisions_path = ground_truth / "event_review_decisions.csv"
            with decisions_path.open("w", encoding="utf-8", newline="") as handle:
                fields = [
                    "candidate_id", "reviewer_id", "decision_status", "event_type",
                    "event_time", "temporal_precision",
                ]
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for reviewer_id, event_time in (
                    ("A", "2022-05-01T12:00:00+00:00"),
                    ("B", "2022-05-01T14:00:00+02:00"),
                ):
                    writer.writerow({
                        "candidate_id": "EV-1",
                        "reviewer_id": reviewer_id,
                        "decision_status": "verified",
                        "event_type": "release",
                        "event_time": event_time,
                        "temporal_precision": "datetime",
                    })

            report = build_report(Path(temporary))

            self.assertEqual(
                report["metrics"]["event_dates"]["exact_date_agreement_count"], 1
            )
            self.assertEqual(
                report["metrics"]["event_dates"]["mean_precision_aware_deviation_days"],
                0,
            )


if __name__ == "__main__":
    unittest.main()
