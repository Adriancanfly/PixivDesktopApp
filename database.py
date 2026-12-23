import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class Database:
    """Thread-safe SQLite storage for downloaded Pixiv artworks, images, and tags."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            self._local.conn = conn
        return conn

    def _init_schema(self):
        conn = self._conn()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS artists (
                artist_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                account TEXT NOT NULL DEFAULT '',
                is_followed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS illusts (
                illust_id INTEGER PRIMARY KEY,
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
                downloaded_at TEXT NOT NULL DEFAULT '',
                tags_updated_at TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (artist_id) REFERENCES artists(artist_id)
            );

            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                illust_id INTEGER NOT NULL,
                page_index INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                original_url TEXT NOT NULL DEFAULT '',
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                orientation TEXT NOT NULL DEFAULT 'unknown',
                file_size INTEGER NOT NULL DEFAULT 0,
                UNIQUE(illust_id, page_index),
                FOREIGN KEY (illust_id) REFERENCES illusts(illust_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS tags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                translated_name TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS illust_tags (
                illust_id INTEGER NOT NULL,
                tag_id INTEGER NOT NULL,
                PRIMARY KEY (illust_id, tag_id),
                FOREIGN KEY (illust_id) REFERENCES illusts(illust_id) ON DELETE CASCADE,
                FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_illusts_artist ON illusts(artist_id);
            CREATE INDEX IF NOT EXISTS idx_illusts_orientation ON illusts(orientation);
            CREATE INDEX IF NOT EXISTS idx_illusts_date ON illusts(create_date);
            CREATE INDEX IF NOT EXISTS idx_images_orientation ON images(orientation);
            CREATE INDEX IF NOT EXISTS idx_tags_name ON tags(name);

            CREATE TABLE IF NOT EXISTS online_bookmarks (
                illust_id INTEGER PRIMARY KEY,
                tags_json TEXT NOT NULL DEFAULT '[]',
                synced_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS sync_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS failed_downloads (
                illust_id INTEGER PRIMARY KEY,
                source_mode TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                artist_id INTEGER NOT NULL DEFAULT 0,
                artist_name TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                retry_count INTEGER NOT NULL DEFAULT 0,
                last_attempt_at TEXT NOT NULL DEFAULT ''
            );
            """
        )
        # Safe schema migration for existing v1.x databases
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(illusts)").fetchall()}
        if "is_bookmarked" not in cols:
            conn.execute("ALTER TABLE illusts ADD COLUMN is_bookmarked INTEGER NOT NULL DEFAULT 0")
        artist_cols = {r["name"] for r in conn.execute("PRAGMA table_info(artists)").fetchall()}
        if "exclude_auto_download" not in artist_cols:
            conn.execute("ALTER TABLE artists ADD COLUMN exclude_auto_download INTEGER NOT NULL DEFAULT 0")
        conn.commit()

    @staticmethod
    def calc_orientation(width: int, height: int) -> str:
        if width <= 0 or height <= 0:
            return "unknown"
        if width > height:
            return "landscape"
        if height > width:
            return "portrait"
        return "square"

    def upsert_artist(
        self, artist_id: int, name: str, account: str = "", is_followed: Optional[bool] = None
    ):
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        row = conn.execute(
            "SELECT is_followed FROM artists WHERE artist_id = ?", (artist_id,)
        ).fetchone()
        followed_val = (
            (1 if is_followed else 0)
            if is_followed is not None
            else (row["is_followed"] if row else 0)
        )
        conn.execute(
            """
            INSERT INTO artists (artist_id, name, account, is_followed, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(artist_id) DO UPDATE SET
                name = excluded.name,
                account = CASE WHEN excluded.account != '' THEN excluded.account ELSE artists.account END,
                is_followed = ?,
                updated_at = excluded.updated_at
            """,
            (artist_id, name, account, followed_val, now, followed_val),
        )
        conn.commit()

    def upsert_illust(self, illust: dict, tags: List[Dict[str, str]]):
        now = datetime.now().isoformat(timespec="seconds")
        width = int(illust.get("width", 0) or 0)
        height = int(illust.get("height", 0) or 0)
        orientation = self.calc_orientation(width, height)

        artist_id = int(illust["artist_id"])
        self.upsert_artist(
            artist_id,
            illust.get("artist_name", ""),
            illust.get("artist_account", ""),
        )

        conn = self._conn()
        conn.execute(
            """
            INSERT INTO illusts (
                illust_id, artist_id, title, type, create_date, page_count,
                width, height, orientation, total_bookmarks, total_view,
                sanity_level, x_restrict, caption, is_bookmarked, downloaded_at, tags_updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(illust_id) DO UPDATE SET
                artist_id = excluded.artist_id,
                title = excluded.title,
                type = excluded.type,
                create_date = excluded.create_date,
                page_count = excluded.page_count,
                width = excluded.width,
                height = excluded.height,
                orientation = excluded.orientation,
                total_bookmarks = excluded.total_bookmarks,
                total_view = excluded.total_view,
                sanity_level = excluded.sanity_level,
                x_restrict = excluded.x_restrict,
                caption = excluded.caption,
                is_bookmarked = excluded.is_bookmarked,
                tags_updated_at = excluded.tags_updated_at
            """,
            (
                int(illust["illust_id"]),
                artist_id,
                illust.get("title", ""),
                illust.get("type", "illust"),
                illust.get("create_date", ""),
                int(illust.get("page_count", 1) or 1),
                width,
                height,
                orientation,
                int(illust.get("total_bookmarks", 0) or 0),
                int(illust.get("total_view", 0) or 0),
                int(illust.get("sanity_level", 2) or 2),
                int(illust.get("x_restrict", 0) or 0),
                illust.get("caption", ""),
                1 if illust.get("is_bookmarked") else 0,
                now,
                now,
            ),
        )
        conn.commit()
        self.replace_illust_tags(int(illust["illust_id"]), tags)

    def upsert_image(
        self,
        illust_id: int,
        page_index: int,
        file_path: str,
        original_url: str,
        width: int,
        height: int,
        file_size: int,
    ):
        orientation = self.calc_orientation(width, height)
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO images (
                illust_id, page_index, file_path, original_url, width, height, orientation, file_size
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(illust_id, page_index) DO UPDATE SET
                file_path = excluded.file_path,
                original_url = excluded.original_url,
                width = excluded.width,
                height = excluded.height,
                orientation = excluded.orientation,
                file_size = excluded.file_size
            """,
            (illust_id, page_index, file_path, original_url, width, height, orientation, file_size),
        )
        conn.commit()

    def replace_illust_tags(
        self, illust_id: int, tags: List[Dict[str, str]]
    ) -> Tuple[List[str], List[str]]:
        """Replace tags for an artwork and return (added_tag_names, removed_tag_names)."""
        conn = self._conn()
        old_rows = conn.execute(
            """
            SELECT t.name FROM tags t
            JOIN illust_tags it ON it.tag_id = t.id
            WHERE it.illust_id = ?
            """,
            (illust_id,),
        ).fetchall()
        old_set = {r["name"] for r in old_rows}

        new_map: Dict[str, str] = {}
        for t in tags:
            name = (t.get("name") or "").strip()
            if not name:
                continue
            translated = (t.get("translated_name") or "").strip()
            new_map[name] = translated

        new_set = set(new_map.keys())
        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)

        conn.execute("DELETE FROM illust_tags WHERE illust_id = ?", (illust_id,))
        for name, translated in new_map.items():
            conn.execute(
                """
                INSERT INTO tags (name, translated_name) VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    translated_name = CASE
                        WHEN excluded.translated_name != '' THEN excluded.translated_name
                        ELSE tags.translated_name
                    END
                """,
                (name, translated),
            )
            tag_row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO illust_tags (illust_id, tag_id) VALUES (?, ?)",
                (illust_id, tag_row["id"]),
            )

        now = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            "UPDATE illusts SET tags_updated_at = ? WHERE illust_id = ?",
            (now, illust_id),
        )
        conn.commit()
        return added, removed

    def update_illust_stats(
        self,
        illust_id: int,
        title: str,
        total_bookmarks: int,
        total_view: int,
        x_restrict: int,
        tags: List[Dict[str, str]],
    ) -> Tuple[List[str], List[str]]:
        conn = self._conn()
        conn.execute(
            """
            UPDATE illusts SET
                title = ?, total_bookmarks = ?, total_view = ?, x_restrict = ?
            WHERE illust_id = ?
            """,
            (title, total_bookmarks, total_view, x_restrict, illust_id),
        )
        conn.commit()
        return self.replace_illust_tags(illust_id, tags)

    def has_image(self, illust_id: int, page_index: int) -> Optional[str]:
        row = self._conn().execute(
            "SELECT file_path FROM images WHERE illust_id = ? AND page_index = ?",
            (illust_id, page_index),
        ).fetchone()
        if row and Path(row["file_path"]).exists():
            return row["file_path"]
        return None

    def get_all_illust_ids(self) -> List[int]:
        rows = self._conn().execute(
            "SELECT illust_id FROM illusts ORDER BY illust_id DESC"
        ).fetchall()
        return [r["illust_id"] for r in rows]

    def get_illust_detail(self, illust_id: int) -> Optional[dict]:
        conn = self._conn()
        row = conn.execute(
            """
            SELECT i.*, a.name AS artist_name, a.account AS artist_account,
                   COALESCE(a.is_followed, 0) AS artist_is_followed
            FROM illusts i
            LEFT JOIN artists a ON a.artist_id = i.artist_id
            WHERE i.illust_id = ?
            """,
            (illust_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        imgs = conn.execute(
            "SELECT * FROM images WHERE illust_id = ? ORDER BY page_index ASC",
            (illust_id,),
        ).fetchall()
        d["images"] = [dict(im) for im in imgs]
        tags = conn.execute(
            """
            SELECT t.name, t.translated_name FROM tags t
            JOIN illust_tags it ON it.tag_id = t.id
            WHERE it.illust_id = ?
            ORDER BY t.name COLLATE NOCASE ASC
            """,
            (illust_id,),
        ).fetchall()
        d["tags"] = [dict(t) for t in tags]
        return d

    def query_illusts(
        self,
        selected_tags: Optional[List[str]] = None,
        excluded_tags: Optional[List[str]] = None,
        orientation: str = "all",
        artist_id: Optional[int] = None,
        keyword: str = "",
        sort_by: str = "date_desc",
        include_r18: bool = True,
        only_bookmarked: bool = False,
        limit: int = 500,
        offset: int = 0,
    ) -> List[dict]:
        conn = self._conn()
        clauses = ["EXISTS (SELECT 1 FROM images im WHERE im.illust_id = i.illust_id)"]
        params: list = []

        if orientation in ("landscape", "portrait", "square"):
            clauses.append("i.orientation = ?")
            params.append(orientation)

        if artist_id is not None:
            clauses.append("i.artist_id = ?")
            params.append(artist_id)

        if not include_r18:
            clauses.append("i.x_restrict = 0")

        if only_bookmarked:
            clauses.append("i.is_bookmarked = 1")

        kw = keyword.strip()
        if kw:
            like = f"%{kw}%"
            clauses.append(
                """
                (i.title LIKE ? OR a.name LIKE ? OR CAST(i.illust_id AS TEXT) LIKE ?
                 OR EXISTS (
                    SELECT 1 FROM illust_tags it2
                    JOIN tags t2 ON t2.id = it2.tag_id
                    WHERE it2.illust_id = i.illust_id
                      AND (t2.name LIKE ? OR t2.translated_name LIKE ?)
                 ))
                """
            )
            params.extend([like, like, like, like, like])

        if selected_tags:
            for tag_name in selected_tags:
                clauses.append(
                    """
                    EXISTS (
                        SELECT 1 FROM illust_tags it
                        JOIN tags t ON t.id = it.tag_id
                        WHERE it.illust_id = i.illust_id AND t.name = ?
                    )
                    """
                )
                params.append(tag_name)

        if excluded_tags:
            for tag_name in excluded_tags:
                clauses.append(
                    """
                    NOT EXISTS (
                        SELECT 1 FROM illust_tags it_ex
                        JOIN tags t_ex ON t_ex.id = it_ex.tag_id
                        WHERE it_ex.illust_id = i.illust_id AND t_ex.name = ?
                    )
                    """
                )
                params.append(tag_name)

        order_map = {
            "date_desc": "i.create_date DESC, i.illust_id DESC",
            "date_asc": "i.create_date ASC, i.illust_id ASC",
            "downloaded_desc": "i.downloaded_at DESC, i.illust_id DESC",
            "bookmark_desc": "i.total_bookmarks DESC, i.illust_id DESC",
            "id_desc": "i.illust_id DESC",
        }
        order_sql = order_map.get(sort_by, order_map["date_desc"])

        sql = f"""
            SELECT i.*, a.name AS artist_name, a.account AS artist_account,
                   (SELECT im.file_path FROM images im
                    WHERE im.illust_id = i.illust_id ORDER BY im.page_index ASC LIMIT 1) AS cover_path
            FROM illusts i
            LEFT JOIN artists a ON a.artist_id = i.artist_id
            WHERE {' AND '.join(clauses)}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])
        rows = conn.execute(sql, params).fetchall()

        results = []
        for r in rows:
            d = dict(r)
            tag_rows = conn.execute(
                """
                SELECT t.name, t.translated_name FROM tags t
                JOIN illust_tags it ON it.tag_id = t.id
                WHERE it.illust_id = ?
                ORDER BY t.name COLLATE NOCASE ASC
                """,
                (d["illust_id"],),
            ).fetchall()
            d["tags"] = [dict(t) for t in tag_rows]
            results.append(d)
        return results

    def get_all_tags(self, search: str = "", limit: int = 300) -> List[dict]:
        conn = self._conn()
        if search.strip():
            like = f"%{search.strip()}%"
            rows = conn.execute(
                """
                SELECT t.name, t.translated_name, COUNT(it.illust_id) AS cnt
                FROM tags t
                JOIN illust_tags it ON it.tag_id = t.id
                WHERE t.name LIKE ? OR t.translated_name LIKE ?
                GROUP BY t.id
                ORDER BY cnt DESC, t.name COLLATE NOCASE ASC
                LIMIT ?
                """,
                (like, like, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT t.name, t.translated_name, COUNT(it.illust_id) AS cnt
                FROM tags t
                JOIN illust_tags it ON it.tag_id = t.id
                GROUP BY t.id
                ORDER BY cnt DESC, t.name COLLATE NOCASE ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_all_artists(self) -> List[dict]:
        rows = self._conn().execute(
            """
            SELECT a.artist_id, a.name, COUNT(i.illust_id) AS cnt
            FROM artists a
            JOIN illusts i ON i.artist_id = a.artist_id
            GROUP BY a.artist_id
            ORDER BY cnt DESC, a.name COLLATE NOCASE ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> dict:
        conn = self._conn()
        illust_cnt = conn.execute("SELECT COUNT(*) FROM illusts").fetchone()[0]
        image_cnt = conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]
        tag_cnt = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
        artist_cnt = conn.execute(
            "SELECT COUNT(DISTINCT artist_id) FROM illusts"
        ).fetchone()[0]
        landscape_cnt = conn.execute(
            "SELECT COUNT(*) FROM illusts WHERE orientation = 'landscape'"
        ).fetchone()[0]
        portrait_cnt = conn.execute(
            "SELECT COUNT(*) FROM illusts WHERE orientation = 'portrait'"
        ).fetchone()[0]
        square_cnt = conn.execute(
            "SELECT COUNT(*) FROM illusts WHERE orientation = 'square'"
        ).fetchone()[0]
        return {
            "illusts": illust_cnt,
            "images": image_cnt,
            "tags": tag_cnt,
            "artists": artist_cnt,
            "landscape": landscape_cnt,
            "portrait": portrait_cnt,
            "square": square_cnt,
        }

    def delete_illust(self, illust_id: int, delete_files: bool = False):
        conn = self._conn()
        if delete_files:
            rows = conn.execute(
                "SELECT file_path FROM images WHERE illust_id = ?", (illust_id,)
            ).fetchall()
            for r in rows:
                p = Path(r["file_path"])
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
        conn.execute("DELETE FROM illusts WHERE illust_id = ?", (illust_id,))
        conn.commit()

    def set_illust_bookmarked(self, illust_id: int, is_bookmarked: bool):
        conn = self._conn()
        conn.execute(
            "UPDATE illusts SET is_bookmarked = ? WHERE illust_id = ?",
            (1 if is_bookmarked else 0, int(illust_id)),
        )
        conn.commit()

    def set_artist_followed(self, artist_id: int, is_followed: bool):
        conn = self._conn()
        conn.execute(
            "UPDATE artists SET is_followed = ? WHERE artist_id = ?",
            (1 if is_followed else 0, int(artist_id)),
        )
        conn.commit()

    def is_artist_followed(self, artist_id: int) -> bool:
        row = self._conn().execute(
            "SELECT is_followed FROM artists WHERE artist_id = ?", (int(artist_id),)
        ).fetchone()
        return bool(row["is_followed"]) if row else False

    def is_artist_excluded_from_auto(self, artist_id: int) -> bool:
        row = self._conn().execute(
            "SELECT exclude_auto_download FROM artists WHERE artist_id = ?", (int(artist_id),)
        ).fetchone()
        return bool(row["exclude_auto_download"]) if row else False

    def set_artist_excluded_from_auto(
        self, artist_id: int, excluded: bool, name: str = "", account: str = ""
    ):
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        val = 1 if excluded else 0
        conn.execute(
            """
            INSERT INTO artists (artist_id, name, account, is_followed, exclude_auto_download, updated_at)
            VALUES (?, ?, ?, 0, ?, ?)
            ON CONFLICT(artist_id) DO UPDATE SET
                name = CASE WHEN excluded.name != '' THEN excluded.name ELSE artists.name END,
                account = CASE WHEN excluded.account != '' THEN excluded.account ELSE artists.account END,
                exclude_auto_download = excluded.exclude_auto_download,
                updated_at = excluded.updated_at
            """,
            (int(artist_id), name or "", account or "", val, now),
        )
        conn.commit()

    def get_excluded_auto_artist_ids(self) -> set:
        rows = self._conn().execute(
            "SELECT artist_id FROM artists WHERE exclude_auto_download = 1"
        ).fetchall()
        return {int(r["artist_id"]) for r in rows}

    def get_bookmarked_top_tags(self, limit: int = 10) -> List[dict]:
        """Return tags from bookmarked artworks ordered by frequency desc."""
        rows = self._conn().execute(
            """
            SELECT t.name, t.translated_name, COUNT(it.illust_id) AS cnt
            FROM tags t
            JOIN illust_tags it ON it.tag_id = t.id
            JOIN illusts i ON i.illust_id = it.illust_id
            WHERE i.is_bookmarked = 1
            GROUP BY t.id
            ORDER BY cnt DESC, t.name COLLATE NOCASE ASC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_sync_meta(self, key: str, default: str = "") -> str:
        row = self._conn().execute(
            "SELECT value FROM sync_meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def set_sync_meta(self, key: str, value: str):
        conn = self._conn()
        conn.execute(
            "INSERT INTO sync_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()

    def get_online_bookmark_ids(self) -> set:
        rows = self._conn().execute("SELECT illust_id FROM online_bookmarks").fetchall()
        return {int(r["illust_id"]) for r in rows}

    def upsert_online_bookmark(self, illust_id: int, tags: List[Dict[str, str]]):
        now = datetime.now().isoformat(timespec="seconds")
        clean = [
            {
                "name": (t.get("name") or "").strip(),
                "translated_name": (t.get("translated_name") or "").strip(),
            }
            for t in (tags or [])
            if (t.get("name") or "").strip()
        ]
        conn = self._conn()
        conn.execute(
            "INSERT INTO online_bookmarks (illust_id, tags_json, synced_at) VALUES (?, ?, ?) "
            "ON CONFLICT(illust_id) DO UPDATE SET tags_json = excluded.tags_json, synced_at = excluded.synced_at",
            (int(illust_id), json.dumps(clean, ensure_ascii=False), now),
        )
        conn.commit()

    def upsert_online_bookmarks_batch(self, items: List[dict]):
        if not items:
            return
        now = datetime.now().isoformat(timespec="seconds")
        rows = []
        for il in items:
            iid = int(il["illust_id"])
            clean = [
                {
                    "name": (t.get("name") or "").strip(),
                    "translated_name": (t.get("translated_name") or "").strip(),
                }
                for t in (il.get("tags") or [])
                if (t.get("name") or "").strip()
            ]
            rows.append((iid, json.dumps(clean, ensure_ascii=False), now))
        conn = self._conn()
        conn.executemany(
            "INSERT INTO online_bookmarks (illust_id, tags_json, synced_at) VALUES (?, ?, ?) "
            "ON CONFLICT(illust_id) DO UPDATE SET tags_json = excluded.tags_json, synced_at = excluded.synced_at",
            rows,
        )
        conn.commit()

    def remove_online_bookmark(self, illust_id: int):
        conn = self._conn()
        conn.execute("DELETE FROM online_bookmarks WHERE illust_id = ?", (int(illust_id),))
        conn.commit()

    def get_online_bookmark_stats(self) -> dict:
        row = self._conn().execute(
            "SELECT COUNT(*) AS cnt FROM online_bookmarks"
        ).fetchone()
        return {
            "count": int(row["cnt"]) if row else 0,
            "last_synced_at": self.get_sync_meta("last_bookmarks_sync", ""),
        }

    def get_online_bookmarked_top_tags(self, limit: int = 10) -> List[dict]:
        rows = self._conn().execute("SELECT tags_json FROM online_bookmarks").fetchall()
        counts: Dict[str, dict] = {}
        for r in rows:
            try:
                tags = json.loads(r["tags_json"] or "[]")
            except Exception:
                continue
            seen = set()
            for t in tags:
                name = (t.get("name") or "").strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                trans = (t.get("translated_name") or "").strip()
                entry = counts.get(name)
                if entry is None:
                    counts[name] = {"name": name, "translated_name": trans, "cnt": 1}
                else:
                    entry["cnt"] += 1
                    if trans and not entry["translated_name"]:
                        entry["translated_name"] = trans
        ordered = sorted(counts.values(), key=lambda x: (-x["cnt"], x["name"].lower()))
        return ordered[: int(limit)]

    def remap_image_paths(self, old_dir: str, new_dir: str) -> int:
        """Update stored image file_path entries after migrating the download directory."""
        old_p = Path(old_dir).resolve()
        new_p = Path(new_dir).resolve()
        old_str = str(old_p).rstrip("/\\")
        old_lower = old_str.lower()
        conn = self._conn()
        rows = conn.execute("SELECT id, file_path FROM images").fetchall()
        updates = []
        for r in rows:
            fp = r["file_path"] or ""
            try:
                fp_resolved = str(Path(fp).resolve())
            except Exception:
                fp_resolved = fp
            if fp_resolved.lower().startswith(old_lower):
                rel = fp_resolved[len(old_str):].lstrip("/\\")
                new_fp = str(new_p / rel)
                updates.append((new_fp, r["id"]))
        if updates:
            conn.executemany("UPDATE images SET file_path = ? WHERE id = ?", updates)
            conn.commit()
        return len(updates)

    def record_failed_download(
        self,
        illust_id: int,
        source_mode: str = "",
        title: str = "",
        artist_id: int = 0,
        artist_name: str = "",
        reason: str = "",
    ):
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO failed_downloads (
                illust_id, source_mode, title, artist_id, artist_name, reason, retry_count, last_attempt_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(illust_id) DO UPDATE SET
                source_mode = CASE WHEN excluded.source_mode != '' THEN excluded.source_mode ELSE failed_downloads.source_mode END,
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE failed_downloads.title END,
                artist_id = CASE WHEN excluded.artist_id > 0 THEN excluded.artist_id ELSE failed_downloads.artist_id END,
                artist_name = CASE WHEN excluded.artist_name != '' THEN excluded.artist_name ELSE failed_downloads.artist_name END,
                reason = excluded.reason,
                retry_count = failed_downloads.retry_count + 1,
                last_attempt_at = excluded.last_attempt_at
            """,
            (
                int(illust_id),
                source_mode or "",
                title or "",
                int(artist_id or 0),
                artist_name or "",
                (reason or "")[:300],
                now,
            ),
        )
        conn.commit()

    def clear_failed_download(self, illust_id: int):
        conn = self._conn()
        conn.execute("DELETE FROM failed_downloads WHERE illust_id = ?", (int(illust_id),))
        conn.commit()

    def get_failed_downloads(self, source_mode: Optional[str] = None) -> List[dict]:
        conn = self._conn()
        if source_mode:
            rows = conn.execute(
                "SELECT * FROM failed_downloads WHERE source_mode = ? OR source_mode = '' ORDER BY last_attempt_at ASC",
                (source_mode,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM failed_downloads ORDER BY last_attempt_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_incomplete_local_illust_ids(self) -> List[int]:
        """Return illust IDs whose local files are missing, 0-byte, or fewer than page_count."""
        conn = self._conn()
        rows = conn.execute(
            "SELECT illust_id, page_count FROM illusts ORDER BY illust_id DESC"
        ).fetchall()
        incomplete = []
        for r in rows:
            iid = int(r["illust_id"])
            expected = max(1, int(r["page_count"] or 1))
            img_rows = conn.execute(
                "SELECT page_index, file_path, file_size FROM images WHERE illust_id = ?",
                (iid,),
            ).fetchall()
            if len(img_rows) < expected:
                incomplete.append(iid)
                continue
            ok_count = 0
            for im in img_rows:
                fp = Path(im["file_path"] or "")
                if fp.exists():
                    try:
                        if fp.stat().st_size > 0:
                            ok_count += 1
                    except Exception:
                        pass
            if ok_count < expected:
                incomplete.append(iid)
        return incomplete

    def get_suspect_placeholder_illusts(self) -> List[dict]:
        """Find local artworks that are likely Pixiv placeholder images."""
        from pixiv_client import is_placeholder_url, is_suspect_placeholder_meta

        conn = self._conn()
        rows = conn.execute(
            """
            SELECT i.illust_id, i.title, i.artist_id, i.width, i.height, i.page_count, i.is_bookmarked,
                   (SELECT COUNT(*) FROM illust_tags it WHERE it.illust_id = i.illust_id) AS tag_cnt
            FROM illusts i
            ORDER BY i.illust_id DESC
            """
        ).fetchall()
        suspects = []
        for r in rows:
            iid = int(r["illust_id"])
            img_rows = conn.execute(
                "SELECT page_index, file_path, original_url, width, height, file_size FROM images WHERE illust_id = ? ORDER BY page_index ASC",
                (iid,),
            ).fetchall()
            if not img_rows:
                suspects.append({
                    "illust_id": iid,
                    "title": r["title"] or "",
                    "is_bookmarked": bool(r["is_bookmarked"]),
                    "confirmed_url": False,
                    "reason": "数据库有记录但无图片文件",
                    "paths": [],
                })
                continue

            confirmed_url = False
            hit_heuristic = False
            paths = []
            for im in img_rows:
                fp = im["file_path"] or ""
                if fp:
                    paths.append(fp)
                orig_url = im["original_url"] or ""
                if orig_url and is_placeholder_url(orig_url):
                    confirmed_url = True
                elif is_suspect_placeholder_meta(
                    original_url=orig_url,
                    title=r["title"] or "",
                    tag_count=int(r["tag_cnt"] or 0),
                    width=int(im["width"] or r["width"] or 0),
                    height=int(im["height"] or r["height"] or 0),
                    file_size=int(im["file_size"] or 0),
                ):
                    hit_heuristic = True

            if confirmed_url or hit_heuristic:
                suspects.append({
                    "illust_id": iid,
                    "title": r["title"] or "",
                    "is_bookmarked": bool(r["is_bookmarked"]),
                    "confirmed_url": confirmed_url,
                    "reason": "URL 命中官方占位图" if confirmed_url else "无标题且无标签（疑似占位图）",
                    "paths": paths,
                })
        return suspects
