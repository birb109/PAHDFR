from __future__ import annotations

import csv
import hashlib
from pathlib import Path
import tempfile
import unittest

from src.hdfr.collection.algorithm.dataset_a_loader import DatasetALoader


class DatasetALoaderTests(unittest.TestCase):
    def test_withholds_ground_truth_event_time_from_algorithm_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_dir:
            dataset_dir = Path(temporary_dir) / "dataset_a"
            metadata_dir = dataset_dir / "metadata"
            raw_dir = dataset_dir / "raw"
            metadata_dir.mkdir(parents=True)
            raw_dir.mkdir()
            html_path = raw_dir / "snapshot.html"
            content = b"<html><body>snapshot</body></html>"
            html_path.write_bytes(content)
            capture_time = "2021-01-01T00:00:00Z"
            publication_time = "2020-12-25T00:00:00Z"
            event_time = "2020-12-01T00:00:00Z"
            metadata_path = metadata_dir / "snapshots.csv"
            with metadata_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=[
                        "artifact_id", "source_uri", "archive_uri", "source_name",
                        "capture_time", "publication_time", "event_time",
                        "html_path", "content_hash",
                    ],
                )
                writer.writeheader()
                writer.writerow({
                    "artifact_id": "E001_S01",
                    "source_uri": "https://example.test/",
                    "archive_uri": "https://archive.example.test/E001_S01",
                    "source_name": "Dataset A",
                    "capture_time": capture_time,
                    "publication_time": publication_time,
                    "event_time": event_time,
                    "html_path": "raw/snapshot.html",
                    "content_hash": hashlib.sha256(content).hexdigest(),
                })

            loader = DatasetALoader(
                dataset_dir,
                Path(temporary_dir) / "artifacts.sqlite",
            )
            [artifact] = loader._read_and_validate("2021-01-02T00:00:00Z")

            self.assertIsNone(artifact["event_time"])
            self.assertEqual(artifact["capture_time"], capture_time)
            self.assertEqual(artifact["publication_time"], publication_time)


if __name__ == "__main__":
    unittest.main()
