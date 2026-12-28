import tempfile
import unittest
from pathlib import Path

from PIL import Image
import numpy as np

from config import Config
from database import Database
import library_service as ls


class _FakeProvider:
    source_id = "atfbooru"

    def get_work_links(self, illust):
        return illust.get("_links", [])


class LibraryServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = Database(self.tmp / "lib.db")
        self.cfg = Config(self.tmp / "config.json")

    def _add_work(self, source, iid, link_external=None, img=None):
        work = {
            "source": source,
            "illust_id": iid,
            "artist_id": 1,
            "artist_name": "A",
            "title": str(iid),
            "width": 100,
            "height": 100,
        }
        self.db.upsert_illust(work, [], source=source)
        if img is not None:
            self.db.upsert_image(
                iid, 0, str(img), "u", 100, 100, img.stat().st_size, source=source
            )
        if link_external:
            self.db.record_work_links(
                source,
                iid,
                [
                    {
                        "link_type": "pixiv_illust",
                        "external_id": str(link_external),
                        "url": "",
                    }
                ],
            )

    def test_exact_link_skip_and_suppression(self):
        img = self.tmp / "p.png"
        Image.new("RGB", (120, 120), (200, 30, 30)).save(img)
        self._add_work("pixiv", 777, link_external=777, img=img)
        illust = {
            "illust_id": 888,
            "artist_id": 9,
            "artist_name": "B",
            "_links": [
                {"link_type": "pixiv_illust", "external_id": "777", "url": ""}
            ],
        }
        decision = ls.precheck_exact_duplicate(
            self.db, "atfbooru", illust, illust["_links"], self.cfg
        )
        self.assertEqual(decision["action"], "skip")
        self.assertEqual(decision["reason"], "linked")
        sup = self.db.find_suppression("atfbooru", 888, 0)
        self.assertIsNotNone(sup)
        self.cfg.set("auto_skip_exact_duplicates", False, auto_save=False)
        self.assertIsNone(
            ls.precheck_exact_duplicate(
                self.db, "atfbooru", illust, illust["_links"], self.cfg
            )
        )

    def test_hash_similar_never_skips_and_creates_top_pair(self):
        img1 = self.tmp / "1.png"
        arr = np.zeros((160, 160, 3), dtype=np.uint8)
        arr[:80] = 200
        Image.fromarray(arr).save(img1)
        self._add_work("pixiv", 1, img=img1)
        ls.register_saved_image(self.db, "pixiv", 1, 0, str(img1), self.cfg)
        img2 = self.tmp / "2.jpg"
        Image.open(img1).save(img2, "JPEG", quality=70)
        self._add_work("atfbooru", 2)
        res = ls.register_saved_image(
            self.db, "atfbooru", 2, 0, str(img2), self.cfg
        )
        self.assertFalse(res["deleted"])
        groups = self.db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["origin"], "download")
        self.assertTrue(
            any(i["is_fresh"] and i["illust_id"] == 2 for i in groups[0]["items"])
        )

    def test_delete_duplicate_records_suppression(self):
        img1 = self.tmp / "1.png"
        Image.new("RGB", (100, 100), (1, 2, 3)).save(img1)
        self._add_work("pixiv", 1, img=img1)
        files = ls.delete_duplicate_image(
            self.db,
            "pixiv",
            1,
            0,
            kept_ref={"source": "atfbooru", "illust_id": 2, "page_index": 0},
            reason="hash_duplicate",
        )
        self.assertIn(str(img1), files)
        self.assertFalse(img1.exists())
        self.assertIsNotNone(self.db.find_suppression("pixiv", 1, 0))
        self.assertIsNone(self.db.get_illust_detail(1, source="pixiv"))


if __name__ == "__main__":
    unittest.main()
