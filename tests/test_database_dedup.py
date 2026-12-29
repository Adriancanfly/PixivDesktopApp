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

    def test_foreign_keys_are_enabled_and_delete_illust_cascades(self):
        db_path = self.tmp / "fk.db"
        db = Database(db_path)
        self.assertEqual(
            db._conn().execute("PRAGMA foreign_keys").fetchone()[0], 1
        )
        reopened = Database(db_path)
        self.assertEqual(
            reopened._conn().execute("PRAGMA foreign_keys").fetchone()[0], 1
        )

        image_path = self.tmp / "cascade.png"
        image_path.write_bytes(b"cascade test")
        _mk_work(
            db, "pixiv", 55, 7, "Artist", image_path,
            tags=[{"name": "cascade-tag"}],
        )
        db.record_work_links(
            "pixiv",
            55,
            [{"link_type": "pixiv_illust", "external_id": "55", "url": ""}],
        )
        db.upsert_image_hash(
            "pixiv",
            55,
            0,
            {
                "sha256": "aa",
                "phash": "0" * 16,
                "dhash": "0" * 16,
                "width": 100,
                "height": 200,
                "aspect": 0.5,
            },
        )

        db.delete_illust(55, delete_files=True, source="pixiv")
        self.assertFalse(image_path.exists())
        conn = db._conn()
        for table in ("illusts", "images", "illust_tags", "work_links", "image_hashes"):
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE source=? AND illust_id=?",
                ("pixiv", 55),
            ).fetchone()[0]
            self.assertEqual(count, 0, table)
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_ghost_duplicate_group_is_skipped(self):
        _mk_work(self.db, "pixiv", 1, 10, "A", self.tmp / "1.jpg")
        _mk_work(self.db, "atfbooru", 2, 20, "B", self.tmp / "2.jpg")
        self.db.add_duplicate_pair(
            {"source": "pixiv", "illust_id": 1, "page_index": 0},
            {"source": "atfbooru", "illust_id": 2, "page_index": 0},
            distance=1,
            aspect_delta=0.0,
            reason="hash_similar",
            origin="scan",
        )
        self.assertEqual(len(self.db.get_pending_duplicate_groups()), 1)

        self.db.delete_illust(1, source="pixiv")
        partial = self.db.get_pending_duplicate_groups()
        self.assertEqual(len(partial), 1)
        self.assertEqual(
            [(item["source"], item["illust_id"]) for item in partial[0]["items"]],
            [("atfbooru", 2)],
        )

        self.db.delete_illust(2, source="atfbooru")
        self.assertEqual(self.db.get_pending_duplicate_groups(), [])

    def test_pending_groups_exclude_same_source_pairs(self):
        _mk_work(self.db, "pixiv", 1, 10, "A", self.tmp / "1.jpg")
        _mk_work(self.db, "pixiv", 2, 10, "A", self.tmp / "2.jpg")
        self.db.add_duplicate_pair(
            {"source": "pixiv", "illust_id": 1, "page_index": 0},
            {"source": "pixiv", "illust_id": 2, "page_index": 0},
            distance=1,
            aspect_delta=0.0,
            reason="hash_similar",
            origin="scan",
        )
        self.assertEqual(self.db.get_pending_duplicate_groups(), [])

    def test_add_duplicate_pair_preserves_terminal_status_and_updates_metadata(self):
        a = {"source": "pixiv", "illust_id": 1, "page_index": 0}
        b = {"source": "atfbooru", "illust_id": 2, "page_index": 0}
        pair_id = self.db.add_duplicate_pair(
            a, b, distance=2, aspect_delta=0.01,
            reason="hash_similar", origin="download", fresh=b,
        )
        self.db.ignore_duplicate_pair(pair_id)
        conn = self.db._conn()
        conn.execute(
            "UPDATE duplicate_pairs SET created_at=? WHERE id=?",
            ("2000-01-01T00:00:00", pair_id),
        )
        conn.commit()

        same_id = self.db.add_duplicate_pair(
            b, a, distance=7, aspect_delta=0.05,
            reason="exact_link", origin="scan", fresh=a,
        )
        self.assertEqual(same_id, pair_id)
        row = conn.execute(
            "SELECT * FROM duplicate_pairs WHERE id=?", (pair_id,)
        ).fetchone()
        self.assertEqual(row["status"], "ignored")
        self.assertEqual(row["distance"], 7)
        self.assertAlmostEqual(row["aspect_delta"], 0.05)
        self.assertEqual(row["reason"], "exact_link")
        self.assertEqual(row["origin"], "scan")
        self.assertEqual(
            (row["fresh_source"], row["fresh_illust"], row["fresh_page"]),
            ("pixiv", 1, 0),
        )
        self.assertNotEqual(row["created_at"], "2000-01-01T00:00:00")

        self.db.set_duplicate_pair_status(pair_id, "resolved")
        self.db.add_duplicate_pair(
            a, b, distance=9, aspect_delta=0.1,
            reason="hash_similar", origin="download",
        )
        row = conn.execute(
            "SELECT * FROM duplicate_pairs WHERE id=?", (pair_id,)
        ).fetchone()
        self.assertEqual(row["status"], "resolved")
        self.assertEqual(row["distance"], 9)

    def test_unified_artists_exclude_zero_work_artists_and_artist_exists(self):
        _mk_work(self.db, "pixiv", 1, 10, "A", self.tmp / "1.jpg")
        self.db.upsert_artist(99, "NoWorks")
        self.db.record_artist_links(
            "atfbooru",
            77,
            [{"link_type": "pixiv_user", "external_id": "10", "url": ""}],
        )

        self.assertTrue(self.db.artist_exists("pixiv", 10))
        self.assertTrue(self.db.artist_exists("pixiv", 99))
        self.assertTrue(self.db.artist_exists("atfbooru", 77))
        self.assertFalse(self.db.artist_exists("atfbooru", 10))

        unified = self.db.get_unified_artists()
        self.assertEqual(len(unified), 1)
        self.assertEqual(unified[0]["canonical_key"], "pixiv:10")
        self.assertEqual(unified[0]["count"], 1)
        self.assertEqual(unified[0]["sources"], "pixiv")
        self.assertEqual(len(self.db.get_unified_artists(source="pixiv")), 1)
        self.assertEqual(self.db.get_unified_artists(source="atfbooru"), [])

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
