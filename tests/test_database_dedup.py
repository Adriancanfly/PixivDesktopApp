import sqlite3
import tempfile
import unittest
from pathlib import Path

from database import Database


def _mk_work(db, source, iid, artist_id, name, file_path, tags=None):
    illust = {"source": source, "illust_id": iid, "artist_id": artist_id,
              "artist_name": name, "title": f"{source}-{iid}", "width": 100, "height": 200,
              "origin_url": ""}
    db.upsert_illust(illust, tags or [{"name": "t1"}], source=source)
    db.upsert_image(iid, 0, str(file_path), "http://x/" + str(iid), 100, 200, 10, source=source)


class DatabaseDedupTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.tmp = tmp
        self.db = Database(tmp / "lib.db")

    def test_links_and_unified_artists(self):
        _mk_work(self.db, "pixiv", 101, 7, "PixArtist", self.tmp / "p.jpg")
        _mk_work(self.db, "atfbooru", 101, 7, "ATFArtist", self.tmp / "a.jpg")
        self.db.record_work_links("pixiv", 101, [{"link_type": "pixiv_illust", "external_id": "101", "url": ""}])
        self.db.record_work_links("atfbooru", 101, [{"link_type": "pixiv_illust", "external_id": "101", "url": ""}])
        hits = self.db.find_works_by_link("pixiv_illust", "101", exclude_source="atfbooru")
        self.assertEqual([(h["source"], h["illust_id"]) for h in hits], [("pixiv", 101)])
        hits = self.db.find_works_by_link(
            "pixiv_illust", "101", exclude_source="atfbooru", exclude_illust_id=101
        )
        self.assertEqual([(h["source"], h["illust_id"]) for h in hits], [("pixiv", 101)])
        self.db.record_artist_links("pixiv", 7, [{"link_type": "pixiv_user", "external_id": "7", "url": ""}])
        self.db.record_artist_links("atfbooru", 7, [{"link_type": "pixiv_user", "external_id": "7", "url": ""}])
        unified = self.db.get_unified_artists()
        self.assertEqual(len(unified), 1)
        self.assertEqual(unified[0]["canonical_key"], "pixiv:7")
        self.assertEqual(unified[0]["count"], 2)
        self.assertEqual(unified[0]["sources"], "atfbooru,pixiv")
        self.assertEqual(self.db.get_stats(source=None)["artists"], 2)
        self.assertEqual(len(self.db.query_illusts(source=None)), 2)
        self.assertEqual(len(self.db.query_illusts(source=None, canonical_artist="pixiv:7")), 2)
        self.assertEqual(len(self.db.query_illusts(source="atfbooru")), 1)

    def test_hashes_pairs_suppression(self):
        _mk_work(self.db, "pixiv", 1, 10, "A", self.tmp / "1.jpg")
        _mk_work(self.db, "atfbooru", 2, 20, "B", self.tmp / "2.jpg")
        self.db.upsert_image_hash("pixiv", 1, 0, {"sha256": "aa", "phash": "0000000000000000",
                                                   "dhash": "0" * 16, "width": 100, "height": 200, "aspect": 0.5})
        self.assertEqual(len(self.db.get_image_hashes(missing_only=True)), 1)
        pid = self.db.add_duplicate_pair(
            {"source": "atfbooru", "illust_id": 2, "page_index": 0},
            {"source": "pixiv", "illust_id": 1, "page_index": 0},
            distance=2, aspect_delta=0.01, reason="hash_similar", origin="download",
            fresh={"source": "atfbooru", "illust_id": 2, "page_index": 0},
        )
        pid2 = self.db.add_duplicate_pair(
            {"source": "pixiv", "illust_id": 1, "page_index": 0},
            {"source": "atfbooru", "illust_id": 2, "page_index": 0},
            distance=2, aspect_delta=0.01, reason="hash_similar", origin="download",
            fresh={"source": "atfbooru", "illust_id": 2, "page_index": 0},
        )
        self.assertEqual(pid, pid2)
        groups = self.db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["origin"], "download")
        self.assertEqual(len(groups[0]["items"]), 2)
        self.assertTrue(any(i["is_fresh"] for i in groups[0]["items"]))
        self.db.record_suppression("atfbooru", 2, 0, "hash_duplicate",
                                   kept_ref={"source": "pixiv", "illust_id": 1, "page_index": 0},
                                   sha256="bb", phash="0" * 16,
                                   links=[{"link_type": "pixiv_illust", "external_id": "1"}])
        self.assertIsNotNone(self.db.find_suppression("atfbooru", 2, 0))
        self.assertIsNotNone(self.db.find_suppression("x", 9, 0, links=[{"link_type": "pixiv_illust", "external_id": "1"}]))
        self.assertIsNone(self.db.find_suppression("x", 9, 0))
        self.db.set_duplicate_pair_status(pid, "resolved")
        self.assertEqual(self.db.get_pending_duplicate_groups(), [])

    def test_legacy_migration_preserves_rows_and_backfills_links(self):
        db_path = self.tmp / "legacy.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE artists (
                artist_id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
                account TEXT NOT NULL DEFAULT '', is_followed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE illusts (
                illust_id INTEGER PRIMARY KEY, artist_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '', type TEXT NOT NULL DEFAULT 'illust',
                create_date TEXT NOT NULL DEFAULT '', page_count INTEGER NOT NULL DEFAULT 1,
                width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
                orientation TEXT NOT NULL DEFAULT 'unknown',
                total_bookmarks INTEGER NOT NULL DEFAULT 0, total_view INTEGER NOT NULL DEFAULT 0,
                sanity_level INTEGER NOT NULL DEFAULT 2, x_restrict INTEGER NOT NULL DEFAULT 0,
                caption TEXT NOT NULL DEFAULT '', is_bookmarked INTEGER NOT NULL DEFAULT 0,
                downloaded_at TEXT NOT NULL DEFAULT '', tags_updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE images (
                id INTEGER PRIMARY KEY AUTOINCREMENT, illust_id INTEGER NOT NULL,
                page_index INTEGER NOT NULL, file_path TEXT NOT NULL,
                original_url TEXT NOT NULL DEFAULT '', width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0, orientation TEXT NOT NULL DEFAULT 'unknown',
                file_size INTEGER NOT NULL DEFAULT 0,
                UNIQUE (illust_id, page_index)
            );
            INSERT INTO artists VALUES (7, 'Legacy Artist', '', 0, '');
            INSERT INTO illusts VALUES
                (101, 7, 'Legacy Work', 'illust', '', 1, 100, 200, 'portrait',
                 0, 0, 2, 0, 'See https://www.example.net/artworks/5 and https://www.pixiv.net/en/artworks/777', 0, '', '');
            INSERT INTO images (illust_id, page_index, file_path, original_url, width, height,
                                orientation, file_size)
                VALUES (101, 0, 'legacy.jpg', '', 100, 200, 'portrait', 10);
        """)
        conn.commit()
        conn.close()

        db = Database(db_path)
        detail = db.get_illust_detail(101)
        self.assertEqual(detail["title"], "Legacy Work")
        self.assertEqual(detail["artist_name"], "Legacy Artist")
        self.assertEqual(detail["images"][0]["file_path"], "legacy.jpg")
        self.assertEqual(db.get_work_links("pixiv", 101)[0]["external_id"], "101")
        self.assertEqual(db.get_artist_links("pixiv", 7)[0]["external_id"], "7")
        self.assertEqual(
            db.get_work_links("pixiv", 101)[0]["url"],
            "https://www.pixiv.net/artworks/101",
        )
        self.assertEqual(
            db.find_works_by_link("pixiv_illust", "101")[0]["title"],
            "Legacy Work",
        )

    def test_existing_multisource_schema_backfills_links(self):
        db_path = self.tmp / "existing_multisource.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE artists (
                source TEXT NOT NULL DEFAULT 'pixiv',
                artist_id INTEGER NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                account TEXT NOT NULL DEFAULT '',
                is_followed INTEGER NOT NULL DEFAULT 0,
                exclude_auto_download INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (source, artist_id)
            );
            CREATE TABLE illusts (
                source TEXT NOT NULL DEFAULT 'pixiv',
                illust_id INTEGER NOT NULL,
                artist_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                type TEXT NOT NULL DEFAULT 'illust',
                create_date TEXT NOT NULL DEFAULT '',
                page_count INTEGER NOT NULL DEFAULT 1,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                orientation TEXT NOT NULL DEFAULT 'unknown',
                total_bookmarks INTEGER NOT NULL DEFAULT 0,
                total_view INTEGER NOT NULL DEFAULT 0,
                sanity_level INTEGER NOT NULL DEFAULT 2,
                x_restrict INTEGER NOT NULL DEFAULT 0,
                caption TEXT NOT NULL DEFAULT '',
                is_bookmarked INTEGER NOT NULL DEFAULT 0,
                downloaded_at TEXT NOT NULL DEFAULT '',
                tags_updated_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (source, illust_id)
            );
            CREATE TABLE images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL DEFAULT 'pixiv',
                illust_id INTEGER NOT NULL,
                page_index INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                original_url TEXT NOT NULL DEFAULT '',
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                orientation TEXT NOT NULL DEFAULT 'unknown',
                file_size INTEGER NOT NULL DEFAULT 0,
                UNIQUE (source, illust_id, page_index)
            );
            INSERT INTO artists (source, artist_id, name) VALUES
                ('pixiv', 7, 'PixArtist'), ('atfbooru', 7, 'ATFArtist');
            INSERT INTO illusts
                (source, illust_id, artist_id, title, width, height, orientation, caption)
                VALUES
                ('pixiv', 101, 7, 'Pix Work', 100, 200, 'portrait', ''),
                ('atfbooru', 101, 7, 'ATF Work', 100, 200, 'portrait',
                 'source: https://www.pixiv.net/en/artworks/777');
            INSERT INTO images
                (source, illust_id, page_index, file_path, width, height, orientation, file_size)
                VALUES
                ('pixiv', 101, 0, 'pixiv.jpg', 100, 200, 'portrait', 10),
                ('atfbooru', 101, 0, 'atf.jpg', 100, 200, 'portrait', 10);
        """)
        conn.commit()
        conn.close()

        db = Database(db_path)
        table_names = {
            row["name"] for row in db._conn().execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        self.assertTrue({"artist_links", "work_links"}.issubset(table_names))
        self.assertEqual(db.get_artist_links("pixiv", 7)[0]["external_id"], "7")
        self.assertEqual(db.get_work_links("pixiv", 101)[0]["external_id"], "101")
        self.assertEqual(db.get_work_links("atfbooru", 101)[0]["external_id"], "777")

        reopened = Database(db_path)
        self.assertEqual(len(reopened.get_artist_links("pixiv", 7)), 1)
        self.assertEqual(len(reopened.get_work_links("atfbooru", 101)), 1)


if __name__ == "__main__":
    unittest.main()
