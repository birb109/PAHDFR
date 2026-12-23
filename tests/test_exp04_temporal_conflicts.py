from __future__ import annotations

import unittest

from src.hdfr.experiments.exp04_temporal_reconstruction import (
    detect_temporal_conflict,
    evaluate_temporal_conflicts,
)


START = "2021-01-01T00:00:00Z"
END = "2021-04-01T00:00:00Z"
REFERENCE = "2021-02-01T12:00:00Z"


def assertion(case_id: str, source_id: str, value: str, precision: str = "second"):
    return {
        "case_id": case_id,
        "source_id": source_id,
        "time_value": value,
        "precision": precision,
        "reference_start": START,
        "reference_end": END,
    }


def label(case_id: str, truth: str, reference: str = REFERENCE):
    return {
        "case_id": case_id,
        "split": "test",
        "entity_id": "E001",
        "event_id": "EV_E001_RENAME",
        "artifact_id": "E001_S09",
        "temporal_field": "event_time",
        "scenario": "test_case",
        "conflict_type": "test_case",
        "ground_truth_status": truth,
        "source_a": "source_a",
        "source_a_value": REFERENCE,
        "source_b": "source_b",
        "source_b_value": REFERENCE,
        "reference_value": reference,
        "reference_start": START,
        "reference_end": END,
    }


class Exp04TemporalConflictTests(unittest.TestCase):
    def test_detects_disagreement_and_reference_interval_violation(self) -> None:
        status, _ = detect_temporal_conflict([
            assertion("pair", "a", "2021-02-01T12:00:00Z"),
            assertion("pair", "b", "2021-02-02T12:00:00Z"),
        ])
        self.assertEqual(status, "conflict")

        status, reason = detect_temporal_conflict([
            assertion("outside", "a", REFERENCE),
            assertion("outside", "b", "2021-05-01T00:00:00Z"),
        ])
        self.assertEqual(status, "conflict")
        self.assertIn("outside_reference_interval", reason)

    def test_returns_insufficient_when_an_independent_source_is_missing(self) -> None:
        status, reason = detect_temporal_conflict([
            assertion("single", "a", REFERENCE),
        ])
        self.assertEqual(status, "insufficient_data")
        self.assertEqual(reason, "fewer_than_two_sources")

    def test_scores_true_false_and_unresolved_outcomes_on_evaluated_cases(self) -> None:
        labels = [
            label("tp", "conflict"),
            label("fp", "no_conflict"),
            label("fn", "conflict"),
            label("tn", "no_conflict"),
            label("fn_abstain", "conflict"),
            label("insufficient", "insufficient_data"),
        ]
        assertions = [
            assertion("tp", "a", "2021-02-01T12:00:00Z"),
            assertion("tp", "b", "2021-02-02T12:00:00Z"),
            assertion("fp", "a", "2021-02-01", "day"),
            assertion("fp", "b", "2021-02-01T12:00:00Z"),
            assertion("fn", "a", "2021-02-02T12:00:00Z"),
            assertion("fn", "b", "2021-02-02T12:00:00Z"),
            assertion("tn", "a", REFERENCE),
            assertion("tn", "b", REFERENCE),
            assertion("fn_abstain", "a", REFERENCE),
            assertion("insufficient", "a", REFERENCE),
        ]

        audit, metrics = evaluate_temporal_conflicts(labels, assertions)

        test_metrics = next(row for row in metrics if row["split"] == "test")
        self.assertEqual(
            [test_metrics[key] for key in (
                "true_positive", "false_positive", "false_negative", "true_negative",
                "insufficient_data_cases", "system_abstentions_on_evaluable_cases",
            )],
            [1, 1, 2, 1, 1, 1],
        )
        self.assertEqual(test_metrics["precision"], 0.5)
        self.assertEqual(test_metrics["recall"], 1 / 3)
        self.assertEqual(test_metrics["f1"], 0.4)
        self.assertEqual(
            {row["case_id"]: row["evaluation_outcome"] for row in audit},
            {
                "tp": "true_positive",
                "fp": "false_positive",
                "fn": "false_negative",
                "tn": "true_negative",
                "fn_abstain": "false_negative",
                "insufficient": "insufficient_data",
            },
        )


if __name__ == "__main__":
    unittest.main()
