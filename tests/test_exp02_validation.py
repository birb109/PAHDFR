from __future__ import annotations

import unittest

from scripts.validate_exp02 import audit, pair_key, text_relation


class Exp02ValidationTests(unittest.TestCase):
    def test_pair_key_detects_reversed_order_as_same_pair(self) -> None:
        self.assertEqual(pair_key("A_S01", "A_S02"), pair_key("A_S02", "A_S01"))

    def test_visible_text_relation_ignores_css_and_detects_text_changes(self) -> None:
        before = b"<html><head></head><body><p>same words</p></body></html>"
        styled = (
            b"<html><head><style>p { color: red; }</style></head>"
            b"<body><p>same words</p></body></html>"
        )
        added = b"<html><body><p>same words extra</p></body></html>"
        deleted = b"<html><body><p>same</p></body></html>"

        self.assertEqual(text_relation(before, styled), "identical")
        self.assertEqual(text_relation(before, added), "addition_only")
        self.assertEqual(text_relation(before, deleted), "deletion_only")

    def test_audit_identifies_payload_conflicts_without_relabeling_them(self) -> None:
        report, pairs = audit()

        self.assertEqual(report["comparison_pairs"], 316)
        self.assertEqual(report["unique_artifacts_referenced"], 500)
        self.assertEqual(report["duplicate_pair_count"], 0)
        self.assertEqual(report["self_pair_count"], 0)
        self.assertEqual(report["missing_ground_truth_count"], 0)
        self.assertEqual(report["unsupported_evidence_count"], 6)
        self.assertEqual(len(pairs), 316)
        self.assertIn(
            "CH_E023_S06",
            {finding["pair_id"] for finding in report["evidence_findings"]},
        )


if __name__ == "__main__":
    unittest.main()
