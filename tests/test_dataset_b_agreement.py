import unittest

from scripts.report_dataset_b_agreement import cohens_kappa, raw_agreement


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


if __name__ == "__main__":
    unittest.main()
