import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from config import Config
from database import Database
import library_service as ls
from workers import HashScanWorker


class HashScanLogicTests(unittest.TestCase):
    def test_scan_creates_pairs_and_ignores(self):
        tmp = Path(tempfile.mkdtemp())
        db = Database(tmp / "lib.db")
        cfg = Config(tmp / "config.json")
        arr = np.zeros((160, 160, 3), dtype=np.uint8)
        arr[:80] = 220
        paths = []
        for i, (src, quality) in enumerate(
            [("pixiv", None), ("atfbooru", 70)]
        ):
            path = tmp / f"{i}.{'png' if quality is None else 'jpg'}"
            if quality is None:
                Image.fromarray(arr).save(path)
            else:
                Image.fromarray(arr).save(path, "JPEG", quality=quality)
            paths.append(path)
            db.upsert_illust(
                {
                    "source": src,
                    "illust_id": i + 1,
                    "artist_id": 1,
                    "artist_name": "A",
                    "title": str(i),
                    "width": 160,
                    "height": 160,
                },
                [],
                source=src,
            )
            db.upsert_image(
                i + 1,
                0,
                str(path),
                "u",
                160,
                160,
                path.stat().st_size,
                source=src,
            )

        self.assertEqual(len(db.get_images_missing_hashes()), 2)
        ls.register_saved_image(db, "pixiv", 1, 0, str(paths[0]), cfg)
        result = ls.register_saved_image(db, "atfbooru", 2, 0, str(paths[1]), cfg)
        self.assertFalse(result["deleted"])
        groups = db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)

        pair_id = groups[0]["pair_ids"][0]
        db.ignore_duplicate_pair(pair_id)
        self.assertEqual(db.get_pending_duplicate_groups(), [])

    def test_hash_scan_worker_skips_same_source_candidates(self):
        class FakeDB:
            def __init__(self):
                self.pair_calls = 0

            def get_images_missing_hashes(self):
                return [{
                    "source": "pixiv",
                    "illust_id": 1,
                    "page_index": 0,
                    "file_path": "fake.png",
                }]

            def upsert_image_hash(self, *args, **kwargs):
                pass

            def get_image_hashes(self):
                return [
                    {
                        "source": "pixiv",
                        "illust_id": index + 2,
                        "page_index": 0,
                        "phash": "0" * 16,
                        "aspect": 1.0,
                    }
                    for index in range(5)
                ]

            def add_duplicate_pair(self, *args, **kwargs):
                self.pair_calls += 1

        fake_db = FakeDB()
        worker = HashScanWorker(fake_db, {"dedup_phash_threshold": 8})
        summaries = []
        worker.finished_summary.connect(summaries.append)
        with patch(
            "workers.compute_image_hashes",
            return_value={"phash": "0" * 16, "aspect": 1.0},
        ):
            worker.run()

        self.assertEqual(fake_db.pair_calls, 0)
        self.assertEqual(summaries[0]["pairs_added"], 0)


class DuplicateReviewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            cls.QApplication = None
            return
        cls.QApplication = QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        if self.QApplication is None:
            self.skipTest("PySide6 is not installed")
        from providers.registry import ProviderRegistry
        from ui.duplicate_review import DuplicateReviewWidget

        self.tmp = Path(tempfile.mkdtemp())
        self.db = Database(self.tmp / "lib.db")
        self.cfg = Config(self.tmp / "config.json")
        self.widget = DuplicateReviewWidget(
            ProviderRegistry(), self.db, self.cfg
        )

    def tearDown(self):
        if getattr(self, "widget", None) is not None:
            self.widget.shutdown()
            self.widget.close()
            self.widget.deleteLater()
            self.app.processEvents()

    def _add_hashed_work(self, source, illust_id, phash):
        image_path = self.tmp / f"{source}_{illust_id}.png"
        Image.new("RGB", (50, 50), (20, 30, 40)).save(image_path)
        self.db.upsert_illust(
            {
                "source": source,
                "illust_id": illust_id,
                "artist_id": 1,
                "artist_name": "A",
                "title": str(illust_id),
                "width": 50,
                "height": 50,
            },
            [],
            source=source,
        )
        self.db.upsert_image(
            illust_id,
            0,
            str(image_path),
            "u",
            50,
            50,
            image_path.stat().st_size,
            source=source,
        )
        self.db.upsert_image_hash(
            source,
            illust_id,
            0,
            {
                "sha256": f"{source}{illust_id}",
                "phash": phash,
                "dhash": "0" * 16,
                "width": 50,
                "height": 50,
                "aspect": 1.0,
            },
        )

    def _wait_until(self, predicate, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        self.app.processEvents()
        return predicate()

    def test_async_refresh_does_not_block_ui_thread(self):
        calls = []

        def slow_groups():
            time.sleep(0.25)
            calls.append(1)
            return []

        with patch.object(
            self.db, "get_pending_duplicate_groups", side_effect=slow_groups
        ):
            started = time.perf_counter()
            self.widget.refresh_groups_async()
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 0.15)
            self.assertEqual(calls, [])
            self.assertTrue(self._wait_until(lambda: len(calls) == 1))
        self.app.processEvents()
        self.assertTrue(self._wait_until(lambda: not self.widget.is_refreshing()))

    def test_threshold_change_without_hashes_does_not_crash(self):
        self.widget.threshold_spin.setValue(5)
        self.app.processEvents()
        self.assertEqual(self.cfg.get("dedup_phash_threshold"), 5)
        self.assertEqual(self.widget.groups, [])
        self.assertEqual(self.widget.threshold_spin.value(), 5)

    def test_threshold_change_rebuilds_candidate_pairs(self):
        self._add_hashed_work("pixiv", 1, "0" * 16)
        self._add_hashed_work("atfbooru", 2, "000000000000001f")

        self.widget.threshold_spin.setValue(2)
        self.assertTrue(
            self._wait_until(
                lambda: self.cfg.get("dedup_phash_threshold") == 2
                and not self.widget.is_refreshing()
                and not self.widget.is_rebuilding_pairs()
            )
        )
        self.assertEqual(self.cfg.get("dedup_phash_threshold"), 2)
        self.assertEqual(self.widget.groups, [])
        self.assertEqual(
            self.db._conn().execute(
                "SELECT COUNT(*) FROM duplicate_pairs"
            ).fetchone()[0],
            0,
        )

        self.widget.threshold_spin.setValue(8)
        self.assertTrue(
            self._wait_until(
                lambda: len(self.widget.groups) == 1
                and not self.widget.is_refreshing()
                and not self.widget.is_rebuilding_pairs()
            )
        )
        self.assertEqual(self.cfg.get("dedup_phash_threshold"), 8)
        self.assertEqual(len(self.widget.groups), 1)
        self.assertEqual(self.widget.groups[0]["distance"], 5)
        row = self.db._conn().execute(
            "SELECT reason, origin FROM duplicate_pairs"
        ).fetchone()
        self.assertEqual((row["reason"], row["origin"]), ("hash_similar", "scan"))

    def test_hash_scan_worker_checks_stop_inside_candidate_loop(self):
        class FakeDB:
            def __init__(self):
                self.pair_calls = 0
                self.worker = None

            def get_images_missing_hashes(self):
                return [{
                    "source": "pixiv",
                    "illust_id": 1,
                    "page_index": 0,
                    "file_path": "fake.png",
                }]

            def upsert_image_hash(self, *args, **kwargs):
                pass

            def get_image_hashes(self):
                return [
                    {
                        "source": "atfbooru",
                        "illust_id": index + 2,
                        "page_index": 0,
                        "phash": "0" * 16,
                        "aspect": 1.0,
                    }
                    for index in range(100)
                ]

            def add_duplicate_pair(self, *args, **kwargs):
                self.pair_calls += 1
                if self.worker is not None:
                    self.worker.stop()

        class FakeIndex:
            def __init__(self, records):
                self.records = records

            def query(self, *args, **kwargs):
                return [(record, 1, 0.0) for record in self.records]

        fake_db = FakeDB()
        worker = HashScanWorker(fake_db, {"dedup_phash_threshold": 8})
        fake_db.worker = worker
        summaries = []
        worker.finished_summary.connect(summaries.append)
        with patch(
            "workers.compute_image_hashes",
            return_value={"phash": "0" * 16, "aspect": 1.0},
        ), patch("workers.HashIndex", FakeIndex):
            worker.run()

        self.assertEqual(fake_db.pair_calls, 1)
        self.assertEqual(len(summaries), 1)
        self.assertTrue(summaries[0]["stopped"])
        self.assertEqual(summaries[0]["pairs_added"], 1)


if __name__ == "__main__":
    unittest.main()
