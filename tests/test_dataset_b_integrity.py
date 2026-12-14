import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.audit_dataset_b_integrity import (
    audit_dataset,
    read_csv,
    write_report,
    write_summary,
    write_time_report,
    write_unresolved_report,
)


class DatasetBIntegrityAuditTests(unittest.TestCase):
    def test_classifies_without_rewriting_manifest_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "raw").mkdir()
            rows = [
                ("A", b"<p>exact</p>", None),
                ("B", b"<p>one\r\ntwo</p>", b"<p>one\ntwo</p>"),
                ("C", b"<p>local</p>", b"<p>declared</p>"),
            ]
            manifest_rows = []
            original_hashes = {}
            for artifact_id, local_bytes, declared_bytes in rows:
                relative = Path("raw") / f"{artifact_id}.html"
                (root / relative).write_bytes(local_bytes)
                declared = declared_bytes if declared_bytes is not None else local_bytes
                expected_hash = hashlib.sha256(declared).hexdigest()
                original_hashes[artifact_id] = expected_hash
                manifest_rows.append({
                    "artifact_id": artifact_id,
                    "archive_source": "wayback_machine",
                    "html_path": relative.as_posix(),
                    "content_hash": expected_hash,
                })
            metadata = root / "metadata"
            metadata.mkdir()
            with (metadata / "snapshots.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=manifest_rows[0].keys())
                writer.writeheader()
                writer.writerows(manifest_rows)

            audit_rows, _ = audit_dataset(root)

            self.assertEqual(
                [row["audit_status"] for row in audit_rows],
                ["match", "crlf_normalization_match", "unresolved_mismatch"],
            )
            self.assertEqual(
                [row["hash_match_status"] for row in audit_rows],
                ["exact_match", "normalized_match", "mismatch"],
            )
            write_report(root, audit_rows)
            unresolved_path = write_unresolved_report(root, audit_rows)
            summary_path = write_summary(root, audit_rows, metadata / "collection_summary.json")
            self.assertEqual(len(read_csv(unresolved_path)), 1)
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["local_exact_matches"], 1)
            self.assertEqual(summary["normalized_matches"], 1)
            self.assertEqual(summary["unresolved_hash_mismatches"], 1)
            self.assertFalse(summary["manifest_hashes_modified"])
            after = {
                row["artifact_id"]: row["content_hash"]
                for row in read_csv(metadata / "snapshots.csv")
            }
            self.assertEqual(after, original_hashes)

    def test_missing_local_file_is_reported_as_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "raw").mkdir()
            metadata = root / "metadata"
            metadata.mkdir()
            with (metadata / "snapshots.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["artifact_id", "archive_source", "html_path", "content_hash"],
                )
                writer.writeheader()
                writer.writerow({
                    "artifact_id": "MISSING",
                    "archive_source": "wayback_machine",
                    "html_path": "raw/missing.html",
                    "content_hash": "0" * 64,
                })

            rows, _ = audit_dataset(root)

            self.assertEqual(rows[0]["hash_match_status"], "unavailable")
            self.assertEqual(rows[0]["investigation_status"], "requires_reacquisition")

    def test_reports_reacquired_payload_that_differs_from_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "raw").mkdir()
            (root / "raw" / "A.html").write_bytes(b"local\r\npayload")
            declared_hash = hashlib.sha256(b"local\npayload").hexdigest()
            reacquired_html = b"retrieved but different"
            reacquired_source = b"archive range"
            (root / "reacquired_payloads").mkdir()
            (root / "reacquired_payloads" / "A.html").write_bytes(reacquired_html)
            (root / "source_payloads" / "reacquired").mkdir(parents=True)
            (root / "source_payloads" / "reacquired" / "A.arc.gz").write_bytes(
                reacquired_source
            )
            metadata = root / "metadata"
            metadata.mkdir()
            with (metadata / "snapshots.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["artifact_id", "archive_source", "html_path", "content_hash"],
                )
                writer.writeheader()
                writer.writerow({
                    "artifact_id": "A",
                    "archive_source": "common_crawl",
                    "html_path": "raw/A.html",
                    "content_hash": declared_hash,
                })
            reacquisition = {
                "artifact_id": "A",
                "reacquired_html_matches_original_manifest": False,
                "reacquired_html_path": "reacquired_payloads/A.html",
                "reacquired_html_sha256": hashlib.sha256(reacquired_html).hexdigest(),
                "reacquired_source_payload_path": "source_payloads/reacquired/A.arc.gz",
                "reacquired_source_payload_sha256": hashlib.sha256(
                    reacquired_source
                ).hexdigest(),
            }
            (metadata / "reacquisition_log.jsonl").write_text(
                json.dumps(reacquisition) + "\n", encoding="utf-8"
            )

            audit_rows, _ = audit_dataset(root)

            self.assertEqual(audit_rows[0]["audit_status"], "crlf_normalization_match")
            self.assertIn("cause remains unresolved", audit_rows[0]["assessment"])

    def test_time_report_distinguishes_html_candidates_from_legacy_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metadata = root / "metadata"
            metadata.mkdir()
            snapshots = [
                {
                    "artifact_id": "A",
                    "archive_source": "common_crawl",
                    "capture_time": "2021-01-01T00:00:00+00:00",
                    "publication_time": "2020-03-04T15:00:00+00:00",
                    "publication_time_candidate": "2020-03-04T15:00:00+00:00",
                    "publication_time_source": "meta:article:published_time",
                    "publication_time_status": "unverified_candidate",
                    "event_time": "",
                },
                {
                    "artifact_id": "B",
                    "archive_source": "wayback_machine",
                    "capture_time": "2021-01-02T00:00:00+00:00",
                    "publication_time": "2010-01-01T00:00:00+00:00",
                    "publication_time_candidate": "",
                    "publication_time_source": "",
                    "publication_time_status": "",
                    "event_time": "",
                },
            ]
            with (metadata / "snapshots.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=snapshots[0].keys())
                writer.writeheader()
                writer.writerows(snapshots)

            _, counts = write_time_report(root)
            report_rows = read_csv(metadata / "time_annotation_audit.csv")

            self.assertEqual(
                report_rows[0]["publication_time_status"],
                "unverified_html_metadata_candidate",
            )
            self.assertEqual(
                report_rows[0]["publication_time_source"],
                "meta:article:published_time",
            )
            self.assertEqual(
                report_rows[1]["publication_time_status"],
                "unverified_legacy_source_unknown",
            )
            self.assertEqual(counts["event_time:unreviewed"], 2)


if __name__ == "__main__":
    unittest.main()
