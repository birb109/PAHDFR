import csv
import hashlib
import tempfile
import unittest
from pathlib import Path

from scripts.report_dataset_b_agreement import build_report
from scripts.report_dataset_b_ground_truth import build_reports
from scripts.validate_dataset_b import SCHEMAS, validate_dataset
from src.hdfr.dataset_b.review_store import DatasetBReviewStore


def write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class DatasetBWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "dataset_b"
        ground_truth = self.root / "ground_truth"
        metadata = self.root / "metadata"
        raw = self.root / "raw"
        ground_truth.mkdir(parents=True)
        metadata.mkdir()
        raw.mkdir()
        self.db = Path(self.temporary.name) / "review.db"

        write_csv(
            ground_truth / "entities.csv",
            [
                "entity_id", "canonical_name", "target_domains", "observation_start",
                "observation_end", "description", "canonical_url",
                "official_identity_source", "wayback_enabled", "commoncrawl_enabled",
            ],
            [{
                "entity_id": "E1",
                "canonical_name": "Example",
                "target_domains": "example.org",
                "observation_start": "2020",
                "observation_end": "2025",
                "canonical_url": "https://example.org/",
                "official_identity_source": "https://example.org/about",
                "wayback_enabled": "true",
                "commoncrawl_enabled": "true",
            }],
        )
        write_csv(
            ground_truth / "event_review_assignments.csv",
            [
                "round_id", "entity_id", "observation_start", "observation_end",
                "reviewer_a_id", "reviewer_a_status", "reviewer_b_id",
                "reviewer_b_status", "adjudicator_id", "adjudication_status", "notes",
            ],
            [{
                "round_id": "round-1",
                "entity_id": "E1",
                "observation_start": "2020",
                "observation_end": "2025",
                "reviewer_a_id": "reviewer A",
                "reviewer_a_status": "not_started",
                "reviewer_b_id": "reviewer B",
                "reviewer_b_status": "not_started",
                "adjudicator_id": "Adjudicator",
                "adjudication_status": "not_started",
            }],
        )
        write_csv(
            ground_truth / "event_candidates.csv",
            [
                "candidate_id", "entity_id", "event_type", "candidate_event_time",
                "candidate_event_end_time", "temporal_precision", "source_title",
                "source_uri", "source_publication_date", "evidence_quote",
                "candidate_status", "discovery_method", "notes",
            ],
            [{
                "candidate_id": "EV-CAND-0001",
                "entity_id": "E1",
                "event_type": "release",
                "candidate_event_time": "2022-05-01",
                "temporal_precision": "day",
                "source_title": "Official announcement",
                "source_publication_date": "2022-05-01",
                "source_uri": "https://example.org/news/1",
                "evidence_quote": "The release was made on May 1, 2022.",
                "candidate_status": "pending",
                "discovery_method": "manual_official_source",
            }],
        )
        write_csv(
            ground_truth / "duplicate_labels.csv",
            [
                "duplicate_id", "artifact_id_1", "artifact_id_2", "is_duplicate",
                "duplicate_type", "annotation_status", "reviewer_a_id",
                "reviewer_a_decision", "reviewer_b_id", "reviewer_b_decision",
                "adjudicator_id", "annotator", "notes",
            ],
            [{
                "duplicate_id": "DUP-1",
                "artifact_id_1": "E1_CC_01",
                "artifact_id_2": "E1_CC_02",
                "duplicate_type": "exact_byte_duplicate_candidate",
                "annotation_status": "pending",
            }],
        )
        for artifact_id in ("E1_CC_01", "E1_CC_02"):
            (raw / f"{artifact_id}.html").write_text(
                f"<html>{artifact_id}</html>", encoding="utf-8"
            )
        snapshot_rows = []
        for index, artifact_id in enumerate(("E1_CC_01", "E1_CC_02"), start=1):
            relative = f"raw/{artifact_id}.html"
            snapshot_rows.append({
                "artifact_id": artifact_id,
                "source_uri": f"https://example.org/{index}",
                "archive_uri": f"https://archive.example/{index}",
                "archive_source": "common_crawl",
                "capture_time": f"2022-0{index}-01T00:00:00+00:00",
                "collection_time": "2026-01-01T00:00:00+00:00",
                "html_path": relative,
                "content_hash": hashlib.sha256(
                    (raw / f"{artifact_id}.html").read_bytes()
                ).hexdigest(),
                "event_time": "",
            })
        snapshot_fields = [
            "artifact_id", "source_uri", "archive_uri", "archive_source",
            "capture_time", "collection_time", "html_path", "content_hash", "event_time",
        ]
        write_csv(metadata / "snapshots.csv", snapshot_fields, snapshot_rows)
        for relative_path, fields in SCHEMAS.items():
            path = self.root / relative_path
            if not path.exists():
                write_csv(path, fields, [])
        write_csv(
            ground_truth / "event_review_decisions.csv",
            SCHEMAS["ground_truth/event_review_decisions.csv"],
            [],
        )
        write_csv(
            ground_truth / "event_adjudication_decisions.csv",
            SCHEMAS["ground_truth/event_adjudication_decisions.csv"],
            [],
        )
        write_csv(
            ground_truth / "events.csv",
            [
                "event_id", "candidate_id", "entity_id", "event_type", "event_date",
                "event_end_date", "temporal_precision", "previous_value", "new_value",
                "description", "citation_uri", "source_title", "source_publication_date",
                "evidence_quote", "reviewer_1_id", "reviewer_2_id", "adjudicator_id",
                "adjudication_status", "verification_status",
            ],
            [],
        )
        self.store = DatasetBReviewStore(self.db, self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_event_ground_truth_requires_adjudication_and_is_immutable(self) -> None:
        for reviewer_id in ("reviewer A", "reviewer B"):
            self.store.submit_event_review({
                "candidate_id": "EV-CAND-0001",
                "entity_id": "E1",
                "reviewer_id": reviewer_id,
                "decision_status": "verified",
                "event_type": "release",
                "event_time": "2022-05-01",
                "temporal_precision": "day",
                "source_title": "Official announcement",
                "source_publication_date": "2022-05-01",
                "source_uri": "https://example.org/news/1",
                "evidence_quote": "The release was made on May 1, 2022.",
                "rationale": "Official source states the event date.",
            })
        self.store.export_outputs()
        with (self.root / "ground_truth" / "event_review_decisions.csv").open(
            encoding="utf-8-sig", newline=""
        ) as handle:
            exported_reviews = list(csv.DictReader(handle))
        self.assertTrue(all(row["submitted_at"] for row in exported_reviews))
        with (self.root / "ground_truth" / "dataset_b_ground_truth.csv").open(
            encoding="utf-8-sig", newline=""
        ) as handle:
            self.assertEqual(list(csv.DictReader(handle)), [])

        with self.assertRaisesRegex(ValueError, "immutable"):
            self.store.submit_event_review({
                "candidate_id": "EV-CAND-0001",
                "entity_id": "E1",
                "reviewer_id": "reviewer A",
                "decision_status": "not_event",
                "rationale": "Attempt to overwrite.",
            })

        self.store.submit_event_adjudication({
            "candidate_id": "EV-CAND-0001",
            "entity_id": "E1",
            "adjudicator_id": "Adjudicator",
            "outcome": "accept",
            "event_type": "release",
            "event_time": "2022-05-01",
            "temporal_precision": "day",
            "source_title": "Official announcement",
            "source_publication_date": "2022-05-01",
            "source_uri": "https://example.org/news/1",
            "evidence_quote": "The release was made on May 1, 2022.",
            "rationale": "Both reviews cite the official event date.",
        })
        self.store.export_outputs()
        with (self.root / "ground_truth" / "dataset_b_ground_truth.csv").open(
            encoding="utf-8-sig", newline=""
        ) as handle:
            final_rows = list(csv.DictReader(handle))
        self.assertEqual(len(final_rows), 1)
        self.assertEqual(final_rows[0]["verification_status"], "verified")

    def test_duplicate_candidates_stay_pending_until_adjudicated(self) -> None:
        self.store.submit_duplicate_review({
            "duplicate_id": "DUP-1",
            "reviewer_id": "reviewer A",
            "duplicate_decision": "duplicate",
            "duplicate_type": "exact_byte_duplicate",
            "rationale": "The displayed HTML bytes are identical.",
        })
        self.store.submit_duplicate_review({
            "duplicate_id": "DUP-1",
            "reviewer_id": "reviewer B",
            "duplicate_decision": "not_duplicate",
            "duplicate_type": "non_duplicate",
            "rationale": "The records represent distinct capture events.",
        })
        self.store.export_outputs()
        labels_path = self.root / "ground_truth" / "duplicate_labels.csv"
        with labels_path.open(encoding="utf-8-sig", newline="") as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row["annotation_status"], "disagreement")
        self.assertEqual(row["is_duplicate"], "")

        self.store.submit_duplicate_adjudication({
            "duplicate_id": "DUP-1",
            "adjudicator_id": "Adjudicator",
            "is_duplicate": "true",
            "duplicate_type": "exact_byte_duplicate",
            "rationale": "Adjudicated under the benchmark's byte-duplicate definition.",
        })
        self.store.export_outputs()
        with labels_path.open(encoding="utf-8-sig", newline="") as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row["annotation_status"], "adjudicated")
        self.assertEqual(row["is_duplicate"], "true")

    def test_export_refuses_to_overwrite_csv_reviews_missing_from_sqlite(self) -> None:
        decisions_path = self.root / "ground_truth" / "event_review_decisions.csv"
        decision = {
            "candidate_id": "EV-CAND-0001",
            "entity_id": "E1",
            "reviewer_id": "reviewer A",
            "decision_status": "verified",
            "event_type": "release",
            "event_time": "2022-05-01",
            "event_end_time": "",
            "temporal_precision": "day",
            "source_title": "Official announcement",
            "source_uri": "https://example.org/news/1",
            "source_publication_date": "",
            "evidence_quote": "The release was made on May 1, 2022.",
            "rationale": "Reviewed source.",
        }
        write_csv(decisions_path, list(decision), [decision])

        with self.assertRaisesRegex(ValueError, "Refusing to overwrite review data"):
            self.store.export_outputs()

        with decisions_path.open(encoding="utf-8", newline="") as handle:
            self.assertEqual(
                next(csv.DictReader(handle))["reviewer_id"],
                "reviewer A",
            )

    def test_agreement_report_emits_confusion_and_noncomputable_kappa(self) -> None:
        self.store.submit_event_review({
            "candidate_id": "EV-CAND-0001",
            "entity_id": "E1",
            "reviewer_id": "reviewer A",
            "decision_status": "verified",
            "event_type": "release",
            "event_time": "2022-05-01",
            "temporal_precision": "day",
            "source_title": "Official announcement",
            "source_publication_date": "2022-05-01",
            "source_uri": "https://example.org/news/1",
            "evidence_quote": "The release was made on May 1, 2022.",
            "rationale": "Official source.",
        })
        self.store.submit_event_review({
            "candidate_id": "EV-CAND-0001",
            "entity_id": "E1",
            "reviewer_id": "reviewer B",
            "decision_status": "verified",
            "event_type": "release",
            "event_time": "2022-05-02",
            "temporal_precision": "day",
            "source_title": "Official announcement",
            "source_publication_date": "2022-05-01",
            "source_uri": "https://example.org/news/1",
            "evidence_quote": "The release was made on May 1, 2022.",
            "rationale": "Independent review.",
        })
        self.store.export_outputs()
        report = build_report(self.root)
        self.assertEqual(report["metrics"]["event_existence"]["paired_count"], 1)
        self.assertIsNone(report["metrics"]["event_existence"]["cohens_kappa"])
        self.assertEqual(
            report["metrics"]["event_dates"]["exact_date_agreement_count"], 0
        )
        self.assertEqual(
            report["metrics"]["event_dates"]["precision_aware_temporal_deviation_days"],
            [1.0],
        )

    def test_validator_reports_pending_human_annotations_as_warning(self) -> None:
        report = validate_dataset(self.root)
        self.assertEqual(report["status"], "WARNING", report["errors"])
        self.assertEqual(report["counts"]["verified_ground_truth_records"], 0)
        self.assertFalse(report["errors"])
        self.assertTrue(any("no independent event reviews" in warning for warning in report["warnings"]))

    def test_indeterminate_reviews_are_excluded_from_existence_agreement(self) -> None:
        self.store.submit_event_review({
            "candidate_id": "EV-CAND-0001",
            "entity_id": "E1",
            "reviewer_id": "reviewer A",
            "decision_status": "verified",
            "event_type": "release",
            "event_time": "2022-05-01",
            "temporal_precision": "day",
            "source_title": "Official announcement",
            "source_publication_date": "2022-05-01",
            "source_uri": "https://example.org/news/1",
            "evidence_quote": "The release was made on May 1, 2022.",
            "rationale": "Official source states the event date.",
        })
        self.store.submit_event_review({
            "candidate_id": "EV-CAND-0001",
            "entity_id": "E1",
            "reviewer_id": "reviewer B",
            "decision_status": "unknown",
            "rationale": "The defined source search did not establish a date.",
        })
        self.store.export_outputs()

        report = build_report(self.root)

        self.assertEqual(report["metrics"]["event_decision_status"]["paired_count"], 1)
        self.assertEqual(report["metrics"]["event_existence"]["paired_count"], 0)
        self.assertEqual(
            report["event_existence_pairs_excluded_as_indeterminate"], 1
        )
        self.assertEqual(
            report["event_review_coverage"]["complete_pair"], 1
        )
        self.assertEqual(report["metrics"]["event_dates"]["verified_date_pair_count"], 0)
        validation = validate_dataset(self.root)
        self.assertEqual(validation["status"], "WARNING", validation["errors"])

    def test_coverage_reports_keep_candidates_pending_without_human_reviews(self) -> None:
        reports = build_reports(self.root)

        self.assertEqual(reports["summary"]["event_candidate_count"], 1)
        self.assertEqual(reports["summary"]["event_review_decision_count"], 0)
        self.assertFalse(reports["summary"]["recorded_candidate_workflow_complete"])
        self.assertEqual(
            reports["summary"]["secondary_label_candidate_counts"],
            {
                "entity": 0,
                "entity_match": 0,
                "change": 0,
                "metadata_quality": 0,
            },
        )
        candidate = reports["event_candidate_coverage"][0]
        self.assertEqual(candidate["reviewer_a_status"], "not_submitted")
        self.assertEqual(candidate["adjudication_outcome"], "not_adjudicated")
        self.assertEqual(
            reports["entity_coverage"][0]["event_review_assignment_status"],
            "placeholder_ids",
        )
        self.assertEqual(reports["duplicate_review_status"][0]["is_duplicate"], "")

    def test_event_adjudicator_must_differ_from_reviewers(self) -> None:
        for reviewer_id in ("reviewer A", "reviewer B"):
            self.store.submit_event_review({
                "candidate_id": "EV-CAND-0001",
                "entity_id": "E1",
                "reviewer_id": reviewer_id,
                "decision_status": "unknown",
                "rationale": "Review completed without a date.",
            })

        with self.assertRaisesRegex(ValueError, "differ from both reviewers"):
            self.store.submit_event_adjudication({
                "candidate_id": "EV-CAND-0001",
                "entity_id": "E1",
                "adjudicator_id": "reviewer A",
                "outcome": "unresolved",
                "rationale": "Adjudicator must be independent.",
            })

    def test_validator_rejects_duplicate_reviewer_assignments(self) -> None:
        assignments_path = self.root / "ground_truth" / "event_review_assignments.csv"
        with assignments_path.open(encoding="utf-8", newline="") as handle:
            assignments = list(csv.DictReader(handle))
        assignments[0]["reviewer_b_id"] = assignments[0]["reviewer_a_id"]
        write_csv(assignments_path, list(assignments[0]), assignments)

        report = validate_dataset(self.root)

        self.assertIn(
            "E1: Reviewer A and Reviewer B IDs must differ",
            report["errors"],
        )

    def test_validator_loads_integrity_audit_without_changing_manifest_hashes(self) -> None:
        snapshots_path = self.root / "metadata" / "snapshots.csv"
        with snapshots_path.open(encoding="utf-8", newline="") as handle:
            snapshots = list(csv.DictReader(handle))
        audit_rows = [
            {
                "artifact_id": row["artifact_id"],
                "manifest_sha256": row["content_hash"],
                "local_payload_sha256": "0" * 64,
                "lf_normalized_sha256": "0" * 64,
                "audit_status": "unresolved_mismatch",
                "hash_match_status": "mismatch",
                "investigation_status": "requires_manual_review",
            }
            for row in snapshots
        ]
        write_csv(
            self.root / "metadata" / "integrity_audit.csv",
            SCHEMAS["metadata/integrity_audit.csv"],
            audit_rows,
        )

        report = validate_dataset(self.root)

        self.assertEqual(report["counts"]["unresolved_hash_mismatches"], 2)
        self.assertTrue(any("do not infer tampering" in warning for warning in report["warnings"]))
        with snapshots_path.open(encoding="utf-8", newline="") as handle:
            after = list(csv.DictReader(handle))
        self.assertEqual(
            [row["content_hash"] for row in after],
            [row["content_hash"] for row in snapshots],
        )


if __name__ == "__main__":
    unittest.main()
