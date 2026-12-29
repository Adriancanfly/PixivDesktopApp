import tempfile
import unittest
from pathlib import Path
from io import BytesIO
from unittest.mock import patch

from PIL import Image
import numpy as np

from config import Config
from database import Database
import library_service as ls
from image_utils import compute_image_hashes
from pixiv_client import PixivClient
from providers.booru_base import BooruProviderBase


class _FakeProvider:
    source_id = "atfbooru"

    def get_work_links(self, illust):
        return illust.get("_links", [])


class _FakeBooru(BooruProviderBase):
    source_id = "fakebooru"
    display_name = "Fake Booru"
    base_url = "https://fake.example"

    def get_work_links(self, illust):
        return illust.get("_links", [])

    def get_illust_detail(self, illust_id):
        return {}

    def fetch_online_feed(self, *args, **kwargs):
        return [], None


class LibraryServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = Database(self.tmp / "lib.db")
        self.cfg = Config(self.tmp / "config.json")

    def _add_work(self, source, iid, link_external=None, img=None, page_count=1):
        work = {
            "source": source,
            "illust_id": iid,
            "artist_id": 1,
            "artist_name": "A",
            "title": str(iid),
            "width": 100,
            "height": 100,
            "page_count": page_count,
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

    def test_precheck_only_skips_single_page_and_is_source_scoped(self):
        img = self.tmp / "linked.png"
        Image.new("RGB", (20, 20), (10, 20, 30)).save(img)
        self._add_work("pixiv", 777, link_external=777, img=img, page_count=2)
        links = [{"link_type": "pixiv_illust", "external_id": "777", "url": ""}]
        multi = {"illust_id": 888, "page_count": 2}
        self.assertIsNone(
            ls.precheck_exact_duplicate(
                self.db, "atfbooru", multi, links, self.cfg
            )
        )
        self.assertIsNone(self.db.find_suppression("atfbooru", 888, 0))

        single = {"illust_id": 889, "page_count": 1}
        self.assertIsNone(
            ls.precheck_exact_duplicate(
                self.db, "atfbooru", single, links, self.cfg
            )
        )
        self._add_work("pixiv", 42, img=img)
        same_numeric_id = {
            "illust_id": 42,
            "page_count": 1,
        }
        unrelated_link = [
            {"link_type": "pixiv_illust", "external_id": "42", "url": ""}
        ]
        self.assertIsNone(
            ls.precheck_exact_duplicate(
                self.db, "atfbooru", same_numeric_id, unrelated_link, self.cfg
            )
        )

    def test_page_scoped_link_suppression_and_sha_is_global(self):
        link = [{"link_type": "pixiv_illust", "external_id": "77", "url": ""}]
        self.db.record_suppression("pixiv", 1, 0, "exact_link", links=link)
        self.assertIsNotNone(
            self.db.find_suppression("other", 9, 0, links=link)
        )
        self.assertIsNone(self.db.find_suppression("other", 9, 1, links=link))
        self.db.record_suppression("pixiv", 2, 4, "hash_duplicate", sha256="same")
        self.assertIsNotNone(
            self.db.find_suppression("other", 9, 1, sha256="same")
        )

    def test_register_saved_image_config_none_and_sha_suppression(self):
        old = self.tmp / "old.png"
        Image.new("RGB", (32, 32), (1, 2, 3)).save(old)
        digest = compute_image_hashes(old)["sha256"]
        self.db.record_suppression("pixiv", 7, 0, "hash_duplicate", sha256=digest)

        new = self.tmp / "new.png"
        new.write_bytes(old.read_bytes())
        self._add_work("atfbooru", 8)
        result = ls.register_saved_image(
            self.db, "atfbooru", 8, 3, str(new), config=None
        )
        self.assertTrue(result["deleted"])
        self.assertFalse(new.exists())
        self.assertIsNone(self.db.get_image_hash("atfbooru", 8, 3))

    def test_register_delete_failure_keeps_file_and_db_row(self):
        image = self.tmp / "blocked.png"
        Image.new("RGB", (32, 32), (4, 5, 6)).save(image)
        self._add_work("pixiv", 12, img=image)
        digest = compute_image_hashes(image)["sha256"]
        self.db.record_suppression("pixiv", 12, 0, "hash_duplicate", sha256=digest)
        with patch("library_service.os.remove", side_effect=OSError("denied")):
            result = ls.register_saved_image(
                self.db, "pixiv", 12, 0, str(image), config=None
            )
        self.assertFalse(result["deleted"])
        self.assertTrue(result["delete_failed"])
        self.assertTrue(image.exists())
        self.assertIsNotNone(self.db.get_image_hash("pixiv", 12, 0))
        self.assertTrue(self.db.get_illust_detail(12, source="pixiv")["images"])

    def test_delete_failure_keeps_row_and_does_not_create_suppression(self):
        image = self.tmp / "blocked-delete.png"
        Image.new("RGB", (32, 32), (7, 8, 9)).save(image)
        self._add_work("pixiv", 13, img=image)
        with patch("library_service.os.remove", side_effect=OSError("denied")):
            files = ls.delete_duplicate_image(
                self.db,
                "pixiv",
                13,
                0,
                kept_ref={"source": "atfbooru", "illust_id": 2, "page_index": 0},
                reason="hash_duplicate",
            )
        self.assertEqual(files, [])
        self.assertTrue(image.exists())
        self.assertTrue(self.db.get_illust_detail(13, source="pixiv")["images"])
        self.assertIsNone(self.db.find_suppression("pixiv", 13, 0))

    def test_record_work_links_failure_preserves_cached_links(self):
        self._add_work("atfbooru", 14, link_external=14)

        class BrokenProvider(_FakeProvider):
            def get_work_links(self, illust):
                raise RuntimeError("offline")

        links = ls.record_work_links_for(
            self.db, BrokenProvider(), {"illust_id": 14}
        )
        self.assertEqual(links[0]["external_id"], "14")
        self.assertEqual(
            self.db.get_work_links("atfbooru", 14)[0]["external_id"], "14"
        )

    def test_brand_new_work_links_recorded_after_upsert_with_fk_on(self):
        self.assertEqual(
            self.db._conn().execute("PRAGMA foreign_keys").fetchone()[0], 1
        )
        payload = BytesIO()
        Image.new("RGB", (24, 24), (80, 90, 100)).save(payload, "PNG")

        pixiv = PixivClient()
        pixiv.download_image_bytes = lambda url, **kwargs: payload.getvalue()
        pixiv_illust = {
            "illust_id": 301,
            "page_count": 1,
            "artist_id": 1,
            "artist_name": "A",
            "original_urls": ["https://example/301.png"],
        }
        self.assertEqual(
            pixiv.download_illust_to_library(
                pixiv_illust,
                str(self.tmp / "pixiv-downloads"),
                self.db,
                write_sidecar_json=False,
                delay=0,
                config=self.cfg,
            ),
            (1, 0),
        )
        self.assertEqual(
            [link["external_id"] for link in self.db.get_work_links("pixiv", 301)],
            ["301"],
        )

        booru = _FakeBooru()
        booru.download_image_bytes = lambda url, **kwargs: payload.getvalue()
        booru_illust = {
            "illust_id": 302,
            "page_count": 1,
            "artist_id": 1,
            "artist_name": "A",
            "original_urls": ["https://example/302.png"],
            "_links": [
                {
                    "link_type": "pixiv_illust",
                    "external_id": "777",
                    "url": "https://www.pixiv.net/artworks/777",
                }
            ],
        }
        self.assertEqual(
            booru.download_illust_to_library(
                booru_illust,
                str(self.tmp / "booru-downloads"),
                self.db,
                write_sidecar_json=False,
                delay=0,
            ),
            (1, 0),
        )
        self.assertEqual(
            [
                (link["link_type"], link["external_id"])
                for link in self.db.get_work_links("fakebooru", 302)
            ],
            [("pixiv_illust", "777")],
        )

    def test_kept_work_is_not_suppressed_after_duplicate_deletion(self):
        pixiv_img = self.tmp / "pixiv5.png"
        Image.new("RGB", (40, 40), (10, 20, 30)).save(pixiv_img)
        atf_img = self.tmp / "atf1.png"
        atf_img.write_bytes(pixiv_img.read_bytes())
        self._add_work("pixiv", 5, link_external="5", img=pixiv_img)
        self._add_work("atfbooru", 1, link_external="5", img=atf_img)
        image_hash = compute_image_hashes(atf_img)
        self.db.upsert_image_hash("pixiv", 5, 0, image_hash)
        self.db.upsert_image_hash("atfbooru", 1, 0, image_hash)

        kept = {"source": "pixiv", "illust_id": 5, "page_index": 0}
        files = ls.delete_duplicate_image(
            self.db,
            "atfbooru",
            1,
            0,
            kept_ref=kept,
            reason="hash_duplicate",
        )
        self.assertEqual(files, [str(atf_img)])
        self.assertFalse(atf_img.exists())

        links = [{"link_type": "pixiv_illust", "external_id": "5", "url": ""}]
        self.assertIsNotNone(self.db.find_suppression("atfbooru", 1, 0))
        self.assertIsNone(self.db.find_suppression("pixiv", 5, 0))
        self.assertIsNone(
            self.db.find_suppression("pixiv", 5, 0, links=links)
        )
        self.assertIsNone(
            self.db.find_suppression(
                "pixiv", 5, 0, sha256=image_hash["sha256"]
            )
        )
        self.assertIsNone(
            ls.precheck_exact_duplicate(
                self.db,
                "pixiv",
                {"illust_id": 5, "page_count": 1},
                links,
                self.cfg,
            )
        )
        self.assertFalse(
            ls.is_page_suppressed(
                self.db,
                "pixiv",
                5,
                0,
                links=links,
                sha256=image_hash["sha256"],
            )
        )

    def test_precheck_scans_past_ineligible_first_link_hit(self):
        img = self.tmp / "cover.png"
        Image.new("RGB", (20, 20), (30, 40, 50)).save(img)
        self._add_work("atfbooru", 100, link_external="555", page_count=2)
        self._add_work("pixiv", 200, link_external="555", img=img, page_count=1)
        links = [{"link_type": "pixiv_illust", "external_id": "555", "url": ""}]
        incoming = {"illust_id": 999, "page_count": 1}

        decision = ls.precheck_exact_duplicate(
            self.db, "newcomer", incoming, links, self.cfg
        )
        self.assertIsNotNone(decision)
        self.assertEqual(decision["action"], "skip")
        self.assertEqual(
            decision["kept"],
            {"source": "pixiv", "illust_id": 200, "page_index": 0},
        )
        suppression = self.db.find_suppression("newcomer", 999, 0)
        self.assertIsNotNone(suppression)
        self.assertEqual(suppression["kept_source"], "pixiv")
        self.assertEqual(suppression["kept_illust_id"], 200)

    def test_rebuild_scan_pairs_respects_threshold(self):
        img1 = self.tmp / "hash1.png"
        img2 = self.tmp / "hash2.png"
        Image.new("RGB", (50, 50), (1, 2, 3)).save(img1)
        Image.new("RGB", (50, 50), (4, 5, 6)).save(img2)
        self._add_work("pixiv", 401, img=img1)
        self._add_work("atfbooru", 402, img=img2)
        self.db.upsert_image_hash(
            "pixiv",
            401,
            0,
            {
                "sha256": "a" * 64,
                "phash": "0" * 16,
                "dhash": "0" * 16,
                "width": 50,
                "height": 50,
                "aspect": 1.0,
            },
        )
        self.db.upsert_image_hash(
            "atfbooru",
            402,
            0,
            {
                "sha256": "b" * 64,
                "phash": "000000000000001f",
                "dhash": "0" * 16,
                "width": 50,
                "height": 50,
                "aspect": 1.0,
            },
        )

        self.assertEqual(ls.rebuild_scan_pairs(self.db, threshold=2), 0)
        self.assertEqual(self.db.get_pending_duplicate_groups(), [])

        self.assertEqual(ls.rebuild_scan_pairs(self.db, threshold=8), 1)
        groups = self.db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["distance"], 5)
        self.assertEqual(groups[0]["origin"], "scan")
        row = self.db._conn().execute(
            "SELECT reason, origin FROM duplicate_pairs"
        ).fetchone()
        self.assertEqual((row["reason"], row["origin"]), ("hash_similar", "scan"))

    def test_rebuild_scan_pairs_skips_same_source_matches(self):
        img1 = self.tmp / "same1.png"
        img2 = self.tmp / "same2.png"
        Image.new("RGB", (50, 50), (1, 2, 3)).save(img1)
        Image.new("RGB", (50, 50), (1, 2, 3)).save(img2)
        self._add_work("pixiv", 501, img=img1)
        self._add_work("pixiv", 502, img=img2)
        for iid in (501, 502):
            self.db.upsert_image_hash(
                "pixiv",
                iid,
                0,
                {
                    "sha256": f"same-{iid}",
                    "phash": "0" * 16,
                    "dhash": "0" * 16,
                    "width": 50,
                    "height": 50,
                    "aspect": 1.0,
                },
            )

        self.assertEqual(ls.rebuild_scan_pairs(self.db, threshold=8), 0)
        self.assertEqual(self.db.get_pending_duplicate_groups(), [])
        self.assertEqual(
            self.db._conn().execute(
                "SELECT COUNT(*) FROM duplicate_pairs"
            ).fetchone()[0],
            0,
        )

    def test_register_saved_image_skips_same_source_matches(self):
        img1 = self.tmp / "pixiv-same1.png"
        img2 = self.tmp / "pixiv-same2.png"
        Image.new("RGB", (64, 64), (20, 40, 60)).save(img1)
        Image.new("RGB", (64, 64), (20, 40, 60)).save(img2)
        self._add_work("pixiv", 511, img=img1)
        self._add_work("pixiv", 512, img=img2)
        ls.register_saved_image(self.db, "pixiv", 511, 0, str(img1), self.cfg)

        result = ls.register_saved_image(
            self.db, "pixiv", 512, 0, str(img2), self.cfg
        )

        self.assertEqual(result["matches"], [])
        self.assertEqual(self.db.get_pending_duplicate_groups(), [])

    def test_per_page_suppression_skips_only_suppressed_pixiv_page(self):
        payload = BytesIO()
        Image.new("RGB", (24, 24), (100, 30, 20)).save(payload, "PNG")
        calls = []
        client = PixivClient()
        client.download_image_bytes = lambda url, **kwargs: (
            calls.append(url) or payload.getvalue()
        )
        self.db.record_suppression("pixiv", 15, 0, "manual")
        illust = {
            "illust_id": 15,
            "page_count": 2,
            "artist_id": 1,
            "artist_name": "A",
            "original_urls": ["https://example/0.png", "https://example/1.png"],
        }
        downloaded, skipped = client.download_illust_to_library(
            illust,
            str(self.tmp / "pixiv-downloads"),
            self.db,
            write_sidecar_json=False,
            delay=0,
            config=self.cfg,
        )
        self.assertEqual((downloaded, skipped), (1, 1))
        self.assertEqual(calls, ["https://example/1.png"])
        self.assertIsNone(self.db.get_image_hash("pixiv", 15, 0))
        self.assertIsNotNone(self.db.get_image_hash("pixiv", 15, 1))

    def test_per_page_suppression_skips_only_suppressed_booru_page(self):
        payload = BytesIO()
        Image.new("RGB", (24, 24), (20, 30, 100)).save(payload, "PNG")
        calls = []
        provider = _FakeBooru()
        provider.download_image_bytes = lambda url, **kwargs: (
            calls.append(url) or payload.getvalue()
        )
        self.db.record_suppression("fakebooru", 16, 0, "manual")
        illust = {
            "illust_id": 16,
            "page_count": 2,
            "artist_id": 1,
            "artist_name": "A",
            "original_urls": ["https://example/0.png", "https://example/1.png"],
        }
        downloaded, skipped = provider.download_illust_to_library(
            illust,
            str(self.tmp / "booru-downloads"),
            self.db,
            write_sidecar_json=False,
            delay=0,
        )
        self.assertEqual((downloaded, skipped), (1, 1))
        self.assertEqual(calls, ["https://example/1.png"])


if __name__ == "__main__":
    unittest.main()
