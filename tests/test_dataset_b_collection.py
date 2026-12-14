import csv
import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.collect_dataset_b import (
    extract_arc_payload,
    extract_publication_time,
    extract_warc_payload,
    load_entities,
    target_patterns,
    write_artifact,
)
from scripts.annotate_dataset_b_publication_times import (
    annotate_dataset,
    read_snapshots,
)


class CommonCrawlPayloadTests(unittest.TestCase):
    def test_expanded_entities_have_canonical_sources_and_archive_configuration(self) -> None:
        entities = {row["entity_id"]: row for row in load_entities()}
        self.assertEqual(len(entities), 10)
        self.assertEqual(
            entities["R008"]["canonical_url"],
            "https://www.python.org/psf/",
        )
        self.assertEqual(
            entities["R009"]["canonical_name"],
            "Wikimedia Foundation",
        )
        self.assertEqual(
            entities["R010"]["canonical_name"],
            "Internet Society",
        )
        self.assertTrue(entities["R008"]["wayback_enabled"])
        self.assertTrue(entities["R008"]["commoncrawl_enabled"])
        self.assertIn("python.org/psf/*", target_patterns("python.org/psf"))

    def test_collector_refuses_to_overwrite_an_existing_artifact_payload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            history = root / "metadata" / "payload_transformations.jsonl"
            with (
                patch("scripts.collect_dataset_b.DATASET_DIR", root),
                patch("scripts.collect_dataset_b.TRANSFORMATION_HISTORY", history),
            ):
                row = write_artifact(
                    "R008",
                    "WB",
                    1,
                    {"timestamp": "20200101000000", "original": "https://python.org/"},
                    b"<html>fixture</html>",
                    b"replay fixture",
                    "wayback_replay_response_body",
                    ["fixture transformation"],
                )
                path = root / row["html_path"]
                before = path.read_bytes()
                with self.assertRaises(FileExistsError):
                    write_artifact(
                        "R008",
                        "WB",
                        1,
                        {"timestamp": "20200101000000", "original": "https://python.org/"},
                        b"<html>replacement</html>",
                        b"replacement source",
                        "wayback_replay_response_body",
                        ["must not overwrite"],
                    )
                self.assertEqual(path.read_bytes(), before)

    def test_extracts_body_and_records_warc_and_last_modified_metadata(self) -> None:
        body = b"<html>verified fixture</html>"
        response = (
            b"HTTP/1.1 200 OK\r\n"
            b"Last-Modified: Tue, 15 Nov 1994 12:45:26 GMT\r\n"
            b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
            + body
        )
        warc = (
            b"WARC/1.0\r\n"
            b"WARC-Type: response\r\n"
            b"WARC-Record-ID: <urn:uuid:dataset-b-test>\r\n\r\n"
            + response
        )

        extracted, record_id, last_modified = extract_warc_payload(
            gzip.compress(warc)
        )

        self.assertEqual(extracted, body)
        self.assertEqual(record_id, "<urn:uuid:dataset-b-test>")
        self.assertEqual(last_modified, "1994-11-15T12:45:26+00:00")

    def test_decodes_chunked_body_only_when_present(self) -> None:
        chunked_body = b"5\r\nhello\r\n0\r\n\r\n"
        warc = (
            b"WARC/1.0\r\nWARC-Type: response\r\n\r\n"
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
            + chunked_body
        )
        extracted, _, _ = extract_warc_payload(gzip.compress(warc))
        self.assertEqual(extracted, b"hello")

    def test_extracts_legacy_arc_http_body(self) -> None:
        body = b"<html>legacy ARC fixture</html>"
        response = (
            b"HTTP/1.1 200 OK\r\n"
            b"Last-Modified: Tue, 15 Nov 1994 12:45:26 GMT\r\n"
            b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
            + body
        )
        arc_header = (
            b"https://example.org/ 127.0.0.1 20081115123456 text/html "
            + str(len(response)).encode("ascii")
            + b"\n"
        )

        extracted, last_modified = extract_arc_payload(
            gzip.compress(arc_header + response)
        )

        self.assertEqual(extracted, body)
        self.assertEqual(last_modified, "1994-11-15T12:45:26+00:00")

    def test_extracts_publication_time_after_unrelated_meta_tags(self) -> None:
        html = (
            b'<meta charset="utf-8">'
            b'<meta name="viewport" content="width=device-width">'
            b'<meta property="article:published_time" '
            b'content="2014-05-22T11:23:03+00:00">'
        )

        self.assertEqual(
            extract_publication_time(html),
            "2014-05-22T11:23:03+00:00",
        )

    def test_extracts_schema_publication_time(self) -> None:
        html = (
            b'<meta itemprop="datePublished" content="2017-05-04">'
        )

        self.assertEqual(
            extract_publication_time(html),
            "2017-05-04T00:00:00+00:00",
        )

    def test_normalizes_french_and_spanish_publication_dates(self) -> None:
        french = b'<meta property="article:published_time" content="18 mars 2022">'
        spanish = b'<meta property="article:published_time" content="6 de Septiembre de 2023">'

        self.assertEqual(
            extract_publication_time(french),
            "2022-03-18T00:00:00+00:00",
        )
        self.assertEqual(
            extract_publication_time(spanish),
            "2023-09-06T00:00:00+00:00",
        )

    def test_does_not_expand_year_only_metadata_to_a_full_date(self) -> None:
        html = b'<meta name="dc.date" content="2014">'

        self.assertEqual(extract_publication_time(html), "")

    def test_backfills_only_explicit_metadata_without_touching_event_time(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw_dir = root / "raw"
            metadata_dir = root / "metadata"
            raw_dir.mkdir()
            metadata_dir.mkdir()
            html_path = raw_dir / "article.html"
            html_path.write_bytes(
                b'<meta property="article:published_time" '
                b'content="2020-03-04T10:00:00-05:00">'
            )
            (raw_dir / "legacy.html").write_bytes(b"<html>no date metadata</html>")
            snapshots_path = metadata_dir / "snapshots.csv"
            fieldnames = [
                "artifact_id",
                "source_uri",
                "archive_uri",
                "html_path",
                "content_hash",
                "capture_time",
                "publication_time",
                "event_time",
                "publication_time_source",
                "publication_time_status",
            ]
            rows = [
                {
                    "artifact_id": "A",
                    "source_uri": "https://example.org/article",
                    "archive_uri": "https://archive.example.org/capture",
                    "html_path": "raw/article.html",
                    "content_hash": "declared-hash",
                    "capture_time": "2021-01-01T00:00:00+00:00",
                    "publication_time": "",
                    "event_time": "",
                    "publication_time_source": "",
                    "publication_time_status": "missing",
                },
                {
                    "artifact_id": "B",
                    "source_uri": "https://example.org/legacy",
                    "archive_uri": "",
                    "html_path": "raw/legacy.html",
                    "content_hash": "other-declared-hash",
                    "capture_time": "",
                    "publication_time": "2010-01-01T00:00:00+00:00",
                    "event_time": "",
                    "publication_time_source": "",
                    "publication_time_status": "",
                },
            ]
            with snapshots_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)

            self.assertEqual(annotate_dataset(root), 1)

            output_rows = {
                row["artifact_id"]: row
                for row in read_snapshots(snapshots_path)[1]
            }
            self.assertEqual(
                output_rows["A"]["publication_time"],
                "2020-03-04T15:00:00+00:00",
            )
            self.assertEqual(
                output_rows["A"]["publication_time_source"],
                "meta:article:published_time",
            )
            self.assertEqual(
                output_rows["A"]["publication_time_candidate"],
                "2020-03-04T15:00:00+00:00",
            )
            self.assertEqual(
                output_rows["A"]["publication_time_status"],
                "unverified_candidate",
            )
            self.assertEqual(output_rows["A"]["event_time"], "")
            self.assertEqual(
                output_rows["A"]["content_hash"],
                "declared-hash",
            )
            self.assertEqual(
                output_rows["B"]["publication_time"],
                "2010-01-01T00:00:00+00:00",
            )
            log_records = [
                json.loads(line)
                for line in (
                    metadata_dir / "publication_time_annotation_log.jsonl"
                ).read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(log_records), 1)
            self.assertFalse(log_records[0]["event_time_changed"])
            self.assertFalse(log_records[0]["manifest_hash_changed"])
            self.assertEqual(annotate_dataset(root), 0)

    def test_preserves_legacy_publication_time_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw_dir = root / "raw"
            metadata_dir = root / "metadata"
            raw_dir.mkdir()
            metadata_dir.mkdir()
            (raw_dir / "article.html").write_bytes(
                b'<meta property="article:published_time" '
                b'content="2020-03-04T10:00:00-05:00">'
            )
            snapshots_path = metadata_dir / "snapshots.csv"
            fieldnames = [
                "artifact_id",
                "html_path",
                "publication_time",
                "event_time",
                "content_hash",
            ]
            row = {
                "artifact_id": "A",
                "html_path": "raw/article.html",
                "publication_time": "2019-01-01T00:00:00+00:00",
                "event_time": "",
                "content_hash": "original-hash",
            }
            with snapshots_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerow(row)

            self.assertEqual(annotate_dataset(root), 1)

            output = read_snapshots(snapshots_path)[1][0]
            self.assertEqual(
                output["publication_time"],
                "2019-01-01T00:00:00+00:00",
            )
            self.assertEqual(
                output["publication_time_candidate"],
                "2020-03-04T15:00:00+00:00",
            )
            self.assertEqual(
                output["publication_time_status"],
                "unresolved_conflict",
            )
            self.assertEqual(output["event_time"], "")
            self.assertEqual(output["content_hash"], "original-hash")
            self.assertEqual(annotate_dataset(root), 0)


if __name__ == "__main__":
    unittest.main()
