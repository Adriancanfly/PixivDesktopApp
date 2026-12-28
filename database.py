import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


DEFAULT_SOURCE = "pixiv"


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS artists (
    source TEXT NOT NULL DEFAULT 'pixiv',
    artist_id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    account TEXT NOT NULL DEFAULT '',
    is_followed INTEGER NOT NULL DEFAULT 0,
    exclude_auto_download INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, artist_id)
);

CREATE TABLE IF NOT EXISTS illusts (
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

CREATE TABLE IF NOT EXISTS images (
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
    UNIQUE (source, illust_id, page_index),
    FOREIGN KEY (source, illust_id) REFERENCES illusts(source, illust_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    translated_name TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS illust_tags (
    source TEXT NOT NULL DEFAULT 'pixiv',
    illust_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (source, illust_id, tag_id),
    FOREIGN KEY (source, illust_id) REFERENCES illusts(source, illust_id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_illusts_artist ON illusts(source, artist_id);
CREATE INDEX IF NOT EXISTS idx_illusts_orientation ON illusts(source, orientation);
CREATE INDEX IF NOT EXISTS idx_illusts_date ON illusts(create_date);
CREATE INDEX IF NOT EXISTS idx_images_orientation ON images(orientation);
CREATE INDEX IF NOT EXISTS idx_tags_name ON tags(name);

CREATE TABLE IF NOT EXISTS online_bookmarks (
    source TEXT NOT NULL DEFAULT 'pixiv',
    illust_id INTEGER NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    synced_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, illust_id)
);

CREATE TABLE IF NOT EXISTS sync_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS failed_downloads (
    source TEXT NOT NULL DEFAULT 'pixiv',
    illust_id INTEGER NOT NULL,
    source_mode TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    artist_id INTEGER NOT NULL DEFAULT 0,
    artist_name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, illust_id)
);
"""


class Database:
    """Thread-safe SQLite storage for downloaded artworks, images, and tags.

    Every artwork/artist row is scoped by ``source`` (provider ``source_id``,
    e.g. ``"pixiv"``, ``"atfbooru"``) so numeric IDs from different sites can
    never collide.  All methods default to ``source="pixiv"`` so legacy Pixiv
    call sites keep working unchanged; new providers pass their own
    ``source_id`` explicitly (or include ``"source"`` in the artwork dict).
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_schema()

    @staticmethod
    def _norm_source(source) -> str:
        if not source:
            return DEFAULT_SOURCE
        return str(source).strip() or DEFAULT_SOURCE

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            self._local.conn = conn
        return conn

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> set:
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        return row is not None

    def _init_schema(self):
        conn = self._conn()
        conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            legacy = (
                self._table_exists(conn, "illusts")
                and "source" not in self._table_columns(conn, "illusts")
            )
            if legacy:
                self._migrate_legacy_schema(conn)
            else:
                conn.executescript(_SCHEMA_SQL)
        finally:
            conn.execute("PRAGMA foreign_keys = ON;")
        conn.commit()

    def _migrate_legacy_schema(self, conn: sqlite3.Connection):
        """Migrate pre-multi-source databases (no ``source`` column) in place.

        Existing rows are assigned to source ``pixiv``.  Foreign keys are
        disabled by the caller while the tables are rebuilt.
        """
        if not self._table_exists(conn, "illusts"):
            return
        illust_cols = self._table_columns(conn, "illusts")
        artist_cols = self._table_columns(conn, "artists")
        if "source" in illust_cols and "source" in artist_cols:
            return

        # Compatibility with very old v1.x databases.
        if "is_bookmarked" not in illust_cols:
            conn.execute("ALTER TABLE illusts ADD COLUMN is_bookmarked INTEGER NOT NULL DEFAULT 0")
        if "exclude_auto_download" not in artist_cols:
            conn.execute(
                "ALTER TABLE artists ADD COLUMN exclude_auto_download INTEGER NOT NULL DEFAULT 0"
            )

        legacy_tables = [
            "illust_tags", "images", "illusts", "artists",
            "online_bookmarks", "failed_downloads",
        ]
        for table in legacy_tables:
            if self._table_exists(conn, table):
                conn.execute(f"ALTER TABLE {table} RENAME TO {table}__legacy")

        conn.executescript(_SCHEMA_SQL)

        def copy(table: str, columns: str, select_expr: str):
            if self._table_exists(conn, f"{table}__legacy"):
                conn.execute(
                    f"INSERT INTO {table} ({columns}) SELECT {select_expr} FROM {table}__legacy"
                )

        copy(
            "artists",
            "source, artist_id, name, account, is_followed, exclude_auto_download, updated_at",
            "'pixiv', artist_id, name, account, is_followed, exclude_auto_download, updated_at",
        )
        copy(
            "illusts",
            "source, illust_id, artist_id, title, type, create_date, page_count, width, height, "
            "orientation, total_bookmarks, total_view, sanity_level, x_restrict, caption, "
            "is_bookmarked, downloaded_at, tags_updated_at",
            "'pixiv', illust_id, artist_id, title, type, create_date, page_count, width, height, "
            "orientation, total_bookmarks, total_view, sanity_level, x_restrict, caption, "
            "is_bookmarked, downloaded_at, tags_updated_at",
        )
        copy(
            "images",
            "id, source, illust_id, page_index, file_path, original_url, width, height, orientation, file_size",
            "id, 'pixiv', illust_id, page_index, file_path, original_url, width, height, orientation, file_size",
        )
        copy("illust_tags", "source, illust_id, tag_id", "'pixiv', illust_id, tag_id")
        copy(
            "online_bookmarks",
            "source, illust_id, tags_json, synced_at",
            "'pixiv', illust_id, tags_json, synced_at",
        )
        copy(
            "failed_downloads",
            "source, illust_id, source_mode, title, artist_id, artist_name, reason, retry_count, last_attempt_at",
            "'pixiv', illust_id, source_mode, title, artist_id, artist_name, reason, retry_count, last_attempt_at",
        )

        for table in legacy_tables:
            if self._table_exists(conn, f"{table}__legacy"):
                conn.execute(f"DROP TABLE {table}__legacy")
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

    def upsert_artist(self, artist_id, name, account="", is_followed=None,
                      source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        row = conn.execute(
            "SELECT is_followed FROM artists WHERE source=? AND artist_id=?",
            (source, artist_id),
        ).fetchone()
        followed = (1 if is_followed else 0) if is_followed is not None else (
            row["is_followed"] if row else 0
        )
        conn.execute(
            """
            INSERT INTO artists (source, artist_id, name, account, is_followed, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, artist_id) DO UPDATE SET
                name = excluded.name,
                account = CASE WHEN excluded.account != '' THEN excluded.account ELSE artists.account END,
                is_followed = ?, updated_at = excluded.updated_at
            """,
            (source, artist_id, name, account, followed, now, followed),
        )
        conn.commit()

    def upsert_illust(self, illust, tags, source=None):
        source = self._norm_source(source or illust.get("source"))
        now = datetime.now().isoformat(timespec="seconds")
        w = int(illust.get("width", 0) or 0)
        h = int(illust.get("height", 0) or 0)
        art = int(illust["artist_id"])
        self.upsert_artist(art, illust.get("artist_name", ""),
                           illust.get("artist_account", ""), source=source)
        conn = self._conn()
        cols = ("source, illust_id, artist_id, title, type, create_date, page_count, "
                "width, height, orientation, total_bookmarks, total_view, sanity_level, "
                "x_restrict, caption, is_bookmarked, downloaded_at, tags_updated_at")
        vals = (source, int(illust["illust_id"]), art, illust.get("title", ""),
                illust.get("type", "illust"), illust.get("create_date", ""),
                int(illust.get("page_count", 1) or 1), w, h, self.calc_orientation(w, h),
                int(illust.get("total_bookmarks", 0) or 0),
                int(illust.get("total_view", 0) or 0),
                int(illust.get("sanity_level", 2) or 2),
                int(illust.get("x_restrict", 0) or 0), illust.get("caption", ""),
                1 if illust.get("is_bookmarked") else 0, now, now)
        sql = f"INSERT INTO illusts ({cols}) VALUES ({','.join('?' * len(vals))}) "
        sql += "ON CONFLICT(source, illust_id) DO UPDATE SET "
        upd = [c.strip() for c in cols.split(",")
               if c.strip() not in ("source", "illust_id", "downloaded_at")]
        sql += ", ".join(f"{c}=excluded.{c}" for c in upd)
        conn.execute(sql, vals)
        conn.commit()
        self.replace_illust_tags(int(illust["illust_id"]), tags, source=source)

    def upsert_image(self, illust_id, page_index, file_path, original_url,
                     width, height, file_size, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO images (source, illust_id, page_index, file_path,
                original_url, width, height, orientation, file_size)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, illust_id, page_index) DO UPDATE SET
                file_path=excluded.file_path, original_url=excluded.original_url,
                width=excluded.width, height=excluded.height,
                orientation=excluded.orientation, file_size=excluded.file_size
            """,
            (source, illust_id, page_index, file_path, original_url, width, height,
             self.calc_orientation(width, height), file_size),
        )
        conn.commit()

    def replace_illust_tags(self, illust_id, tags, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        old_rows = conn.execute(
            "SELECT t.name FROM tags t JOIN illust_tags it ON it.tag_id=t.id "
            "WHERE it.source=? AND it.illust_id=?",
            (source, illust_id),
        ).fetchall()
        old_set = {r["name"] for r in old_rows}
        new_map = {}
        for t in tags or []:
            name = (t.get("name") or "").strip()
            if name:
                new_map[name] = (t.get("translated_name") or "").strip()
        new_set = set(new_map.keys())
        added, removed = sorted(new_set - old_set), sorted(old_set - new_set)
        conn.execute("DELETE FROM illust_tags WHERE source=? AND illust_id=?",
                     (source, illust_id))
        for name, translated in new_map.items():
            conn.execute(
                "INSERT INTO tags (name, translated_name) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET translated_name=CASE "
                "WHEN excluded.translated_name!='' THEN excluded.translated_name "
                "ELSE tags.translated_name END",
                (name, translated),
            )
            tag_row = conn.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO illust_tags (source, illust_id, tag_id) VALUES (?,?,?)",
                (source, illust_id, tag_row["id"]),
            )
        now = datetime.now().isoformat(timespec="seconds")
        conn.execute("UPDATE illusts SET tags_updated_at=? WHERE source=? AND illust_id=?",
                     (now, source, illust_id))
        conn.commit()
        return added, removed

    def update_illust_stats(self, illust_id, title, total_bookmarks, total_view,
                            x_restrict, tags, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            "UPDATE illusts SET title=?, total_bookmarks=?, total_view=?, x_restrict=? "
            "WHERE source=? AND illust_id=?",
            (title, total_bookmarks, total_view, x_restrict, source, illust_id),
        )
        conn.commit()
        return self.replace_illust_tags(illust_id, tags, source=source)

    def has_image(self, illust_id, page_index, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT file_path FROM images WHERE source=? AND illust_id=? AND page_index=?",
            (source, illust_id, page_index),
        ).fetchone()
        if row and Path(row["file_path"]).exists():
            return row["file_path"]
        return None

    def get_all_illust_ids(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT illust_id FROM illusts WHERE source=? ORDER BY illust_id DESC", (source,)
        ).fetchall()
        return [r["illust_id"] for r in rows]

    def get_illust_detail(self, illust_id, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        row = conn.execute(
            "SELECT i.*, a.name AS artist_name, a.account AS artist_account, "
            "COALESCE(a.is_followed, 0) AS artist_is_followed FROM illusts i "
            "LEFT JOIN artists a ON a.source=i.source AND a.artist_id=i.artist_id "
            "WHERE i.source=? AND i.illust_id=?",
            (source, illust_id),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["images"] = [dict(im) for im in conn.execute(
            "SELECT * FROM images WHERE source=? AND illust_id=? ORDER BY page_index ASC",
            (source, illust_id),
        ).fetchall()]
        d["tags"] = [dict(t) for t in conn.execute(
            "SELECT t.name, t.translated_name FROM tags t "
            "JOIN illust_tags it ON it.tag_id=t.id "
            "WHERE it.source=? AND it.illust_id=? ORDER BY t.name COLLATE NOCASE ASC",
            (source, illust_id),
        ).fetchall()]
        return d

    def query_illusts(self, selected_tags=None, excluded_tags=None, orientation="all",
                      artist_id=None, keyword="", sort_by="date_desc",
                      include_r18=True, only_bookmarked=False, limit=500, offset=0,
                      source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        clauses = ["i.source = ?",
                   "EXISTS (SELECT 1 FROM images im WHERE im.source=i.source "
                   "AND im.illust_id=i.illust_id)"]
        params = [source]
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
        kw = (keyword or "").strip()
        if kw:
            like = f"%{kw}%"
            clauses.append(
                "(i.title LIKE ? OR a.name LIKE ? OR CAST(i.illust_id AS TEXT) LIKE ? "
                "OR EXISTS (SELECT 1 FROM illust_tags it2 JOIN tags t2 ON t2.id=it2.tag_id "
                "WHERE it2.source=i.source AND it2.illust_id=i.illust_id "
                "AND (t2.name LIKE ? OR t2.translated_name LIKE ?)))"
            )
            params.extend([like, like, like, like, like])
        for tag_name in selected_tags or []:
            clauses.append(
                "EXISTS (SELECT 1 FROM illust_tags it JOIN tags t ON t.id=it.tag_id "
                "WHERE it.source=i.source AND it.illust_id=i.illust_id AND t.name=?)"
            )
            params.append(tag_name)
        for tag_name in excluded_tags or []:
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM illust_tags itx JOIN tags tx ON tx.id=itx.tag_id "
                "WHERE itx.source=i.source AND itx.illust_id=i.illust_id AND tx.name=?)"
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
        sql = (
            "SELECT i.*, a.name AS artist_name, a.account AS artist_account, "
            "(SELECT im.file_path FROM images im WHERE im.source=i.source "
            "AND im.illust_id=i.illust_id ORDER BY im.page_index ASC LIMIT 1) AS cover_path "
            "FROM illusts i LEFT JOIN artists a ON a.source=i.source AND a.artist_id=i.artist_id "
            f"WHERE {' AND '.join(clauses)} ORDER BY {order_sql} LIMIT ? OFFSET ?"
        )
        params.extend([limit, offset])
        results = []
        for r in conn.execute(sql, params).fetchall():
            d = dict(r)
            rows = conn.execute(
                "SELECT t.name, t.translated_name FROM tags t "
                "JOIN illust_tags it ON it.tag_id=t.id "
                "WHERE it.source=? AND it.illust_id=? ORDER BY t.name COLLATE NOCASE ASC",
                (source, d["illust_id"]),
            ).fetchall()
            d["tags"] = [dict(t) for t in rows]
            results.append(d)
        return results

    def get_all_tags(self, search="", limit=300, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        base = ("SELECT t.name, t.translated_name, COUNT(it.illust_id) AS cnt "
                "FROM tags t JOIN illust_tags it ON it.tag_id=t.id "
                "WHERE it.source=? ")
        params = [source]
        if search.strip():
            like = f"%{search.strip()}%"
            base += "AND (t.name LIKE ? OR t.translated_name LIKE ?) "
            params.extend([like, like])
        base += "GROUP BY t.id ORDER BY cnt DESC, t.name COLLATE NOCASE ASC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(base, params).fetchall()]

    def get_all_artists(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT a.artist_id, a.name, COUNT(i.illust_id) AS cnt FROM artists a "
            "JOIN illusts i ON i.source=a.source AND i.artist_id=a.artist_id "
            "WHERE a.source=? GROUP BY a.artist_id ORDER BY cnt DESC, a.name COLLATE NOCASE ASC",
            (source,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        def one(sql, extra=()):
            return conn.execute(sql, (source, *extra)).fetchone()[0]
        return {
            "illusts": one("SELECT COUNT(*) FROM illusts WHERE source=?"),
            "images": one("SELECT COUNT(*) FROM images WHERE source=?"),
            "tags": one("SELECT COUNT(DISTINCT tag_id) FROM illust_tags WHERE source=?"),
            "artists": one("SELECT COUNT(DISTINCT artist_id) FROM illusts WHERE source=?"),
            "landscape": one("SELECT COUNT(*) FROM illusts WHERE source=? AND orientation='landscape'"),
            "portrait": one("SELECT COUNT(*) FROM illusts WHERE source=? AND orientation='portrait'"),
            "square": one("SELECT COUNT(*) FROM illusts WHERE source=? AND orientation='square'"),
        }

    def delete_illust(self, illust_id, delete_files=False, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        if delete_files:
            for r in conn.execute(
                "SELECT file_path FROM images WHERE source=? AND illust_id=?",
                (source, illust_id),
            ).fetchall():
                try:
                    p = Path(r["file_path"])
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
        conn.execute("DELETE FROM illusts WHERE source=? AND illust_id=?", (source, illust_id))
        conn.commit()

    def set_illust_bookmarked(self, illust_id, is_bookmarked, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            "UPDATE illusts SET is_bookmarked=? WHERE source=? AND illust_id=?",
            (1 if is_bookmarked else 0, source, int(illust_id)),
        )
        conn.commit()

    def set_artist_followed(self, artist_id, is_followed, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            "INSERT INTO artists (source, artist_id, name, account, is_followed, updated_at) "
            "VALUES (?, ?, '', '', ?, ?) "
            "ON CONFLICT(source, artist_id) DO UPDATE SET is_followed=excluded.is_followed",
            (source, int(artist_id), 1 if is_followed else 0, now),
        )
        conn.commit()

    def is_artist_followed(self, artist_id, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT is_followed FROM artists WHERE source=? AND artist_id=?",
            (source, int(artist_id)),
        ).fetchone()
        return bool(row["is_followed"]) if row else False

    def is_artist_excluded_from_auto(self, artist_id, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT exclude_auto_download FROM artists WHERE source=? AND artist_id=?",
            (source, int(artist_id)),
        ).fetchone()
        return bool(row["exclude_auto_download"]) if row else False

    def set_artist_excluded_from_auto(self, artist_id, excluded, name="", account="",
                                      source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO artists (source, artist_id, name, account, is_followed,
                                 exclude_auto_download, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(source, artist_id) DO UPDATE SET
                name = CASE WHEN excluded.name != '' THEN excluded.name ELSE artists.name END,
                account = CASE WHEN excluded.account != '' THEN excluded.account ELSE artists.account END,
                exclude_auto_download = excluded.exclude_auto_download,
                updated_at = excluded.updated_at
            """,
            (source, int(artist_id), name or "", account or "", 1 if excluded else 0, now),
        )
        conn.commit()

    def get_excluded_auto_artist_ids(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT artist_id FROM artists WHERE source=? AND exclude_auto_download=1",
            (source,),
        ).fetchall()
        return {int(r["artist_id"]) for r in rows}

    def get_bookmarked_top_tags(self, limit=10, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT t.name, t.translated_name, COUNT(it.illust_id) AS cnt FROM tags t "
            "JOIN illust_tags it ON it.tag_id=t.id "
            "JOIN illusts i ON i.source=it.source AND i.illust_id=it.illust_id "
            "WHERE i.source=? AND i.is_bookmarked=1 GROUP BY t.id "
            "ORDER BY cnt DESC, t.name COLLATE NOCASE ASC LIMIT ?",
            (source, int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _sync_key(key, source):
        return key if source == DEFAULT_SOURCE else f"{source}:{key}"

    def get_sync_meta(self, key, default="", source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT value FROM sync_meta WHERE key=?",
            (self._sync_key(key, source),),
        ).fetchone()
        return row["value"] if row else default

    def set_sync_meta(self, key, value, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            "INSERT INTO sync_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (self._sync_key(key, source), value),
        )
        conn.commit()

    def get_online_bookmark_ids(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT illust_id FROM online_bookmarks WHERE source=?", (source,)
        ).fetchall()
        return {int(r["illust_id"]) for r in rows}

    @staticmethod
    def _clean_tags(tags):
        return [
            {"name": (t.get("name") or "").strip(),
             "translated_name": (t.get("translated_name") or "").strip()}
            for t in (tags or []) if (t.get("name") or "").strip()
        ]

    def upsert_online_bookmark(self, illust_id, tags, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            "INSERT INTO online_bookmarks (source, illust_id, tags_json, synced_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(source, illust_id) DO UPDATE SET "
            "tags_json=excluded.tags_json, synced_at=excluded.synced_at",
            (source, int(illust_id),
             json.dumps(self._clean_tags(tags), ensure_ascii=False), now),
        )
        conn.commit()

    def upsert_online_bookmarks_batch(self, items, source=None):
        if not items:
            return
        now = datetime.now().isoformat(timespec="seconds")
        rows = []
        for il in items:
            src = self._norm_source(source if source is not None else il.get("source"))
            rows.append((
                src, int(il["illust_id"]),
                json.dumps(self._clean_tags(il.get("tags")), ensure_ascii=False), now,
            ))
        conn = self._conn()
        conn.executemany(
            "INSERT INTO online_bookmarks (source, illust_id, tags_json, synced_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(source, illust_id) DO UPDATE SET "
            "tags_json=excluded.tags_json, synced_at=excluded.synced_at",
            rows,
        )
        conn.commit()

    def remove_online_bookmark(self, illust_id, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            "DELETE FROM online_bookmarks WHERE source=? AND illust_id=?",
            (source, int(illust_id)),
        )
        conn.commit()

    def get_online_bookmark_stats(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT COUNT(*) AS cnt FROM online_bookmarks WHERE source=?", (source,)
        ).fetchone()
        return {
            "count": int(row["cnt"]) if row else 0,
            "last_synced_at": self.get_sync_meta("last_bookmarks_sync", "", source=source),
        }

    def get_online_bookmarked_top_tags(self, limit=10, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT tags_json FROM online_bookmarks WHERE source=?", (source,)
        ).fetchall()
        counts = {}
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

    def remap_image_paths(self, old_dir, new_dir):
        old_p = Path(old_dir).resolve()
        new_p = Path(new_dir).resolve()
        old_str = str(old_p).rstrip("/\\")
        old_lower = old_str.lower()
        conn = self._conn()
        updates = []
        for r in conn.execute("SELECT id, file_path FROM images").fetchall():
            fp = r["file_path"] or ""
            try:
                fp_resolved = str(Path(fp).resolve())
            except Exception:
                fp_resolved = fp
            if fp_resolved.lower().startswith(old_lower):
                rel = fp_resolved[len(old_str):].lstrip("/\\")
                updates.append((str(new_p / rel), r["id"]))
        if updates:
            conn.executemany("UPDATE images SET file_path=? WHERE id=?", updates)
            conn.commit()
        return len(updates)

    def record_failed_download(self, illust_id, source_mode="", title="", artist_id=0,
                               artist_name="", reason="", source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO failed_downloads (source, illust_id, source_mode, title,
                artist_id, artist_name, reason, retry_count, last_attempt_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(source, illust_id) DO UPDATE SET
                source_mode = CASE WHEN excluded.source_mode != '' THEN excluded.source_mode ELSE failed_downloads.source_mode END,
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE failed_downloads.title END,
                artist_id = CASE WHEN excluded.artist_id > 0 THEN excluded.artist_id ELSE failed_downloads.artist_id END,
                artist_name = CASE WHEN excluded.artist_name != '' THEN excluded.artist_name ELSE failed_downloads.artist_name END,
                reason = excluded.reason,
                retry_count = failed_downloads.retry_count + 1,
                last_attempt_at = excluded.last_attempt_at
            """,
            (source, int(illust_id), source_mode or "", title or "",
             int(artist_id or 0), artist_name or "", (reason or "")[:300], now),
        )
        conn.commit()

    def clear_failed_download(self, illust_id, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            "DELETE FROM failed_downloads WHERE source=? AND illust_id=?",
            (source, int(illust_id)),
        )
        conn.commit()

    def get_failed_downloads(self, source_mode=None, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        if source_mode:
            rows = conn.execute(
                "SELECT * FROM failed_downloads WHERE source=? AND (source_mode=? OR source_mode='') "
                "ORDER BY last_attempt_at ASC",
                (source, source_mode),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM failed_downloads WHERE source=? ORDER BY last_attempt_at ASC",
                (source,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_incomplete_local_illust_ids(self, source=DEFAULT_SOURCE):
        source = self._norm_source(source)
        conn = self._conn()
        rows = conn.execute(
            "SELECT illust_id, page_count FROM illusts WHERE source=? ORDER BY illust_id DESC",
            (source,),
        ).fetchall()
        incomplete = []
        for r in rows:
            iid = int(r["illust_id"])
            expected = max(1, int(r["page_count"] or 1))
            img_rows = conn.execute(
                "SELECT page_index, file_path, file_size FROM images WHERE source=? AND illust_id=?",
                (source, iid),
            ).fetchall()
            if len(img_rows) < expected:
                incomplete.append(iid)
                continue
            ok_count = 0
            for im in img_rows:
                fp = Path(im["file_path"] or "")
                try:
                    if fp.exists() and fp.stat().st_size > 0:
                        ok_count += 1
                except Exception:
                    pass
            if ok_count < expected:
                incomplete.append(iid)
        return incomplete

    def get_suspect_placeholder_illusts(self, source=DEFAULT_SOURCE):
        from pixiv_client import is_placeholder_url, is_suspect_placeholder_meta

        source = self._norm_source(source)
        conn = self._conn()
        rows = conn.execute(
            "SELECT i.illust_id, i.title, i.artist_id, i.width, i.height, i.page_count, "
            "i.is_bookmarked, (SELECT COUNT(*) FROM illust_tags it WHERE it.source=i.source "
            "AND it.illust_id=i.illust_id) AS tag_cnt FROM illusts i WHERE i.source=? "
            "ORDER BY i.illust_id DESC",
            (source,),
        ).fetchall()
        suspects = []
        for r in rows:
            iid = int(r["illust_id"])
            img_rows = conn.execute(
                "SELECT page_index, file_path, original_url, width, height, file_size "
                "FROM images WHERE source=? AND illust_id=? ORDER BY page_index ASC",
                (source, iid),
            ).fetchall()
            if not img_rows:
                suspects.append({
                    "illust_id": iid, "title": r["title"] or "",
                    "is_bookmarked": bool(r["is_bookmarked"]),
                    "confirmed_url": False, "reason": "数据库有记录但无图片文件", "paths": [],
                })
                continue
            confirmed_url = hit_heuristic = False
            paths = []
            for im in img_rows:
                fp = im["file_path"] or ""
                if fp:
                    paths.append(fp)
                orig_url = im["original_url"] or ""
                if orig_url and is_placeholder_url(orig_url):
                    confirmed_url = True
                elif is_suspect_placeholder_meta(
                    original_url=orig_url, title=r["title"] or "",
                    tag_count=int(r["tag_cnt"] or 0),
                    width=int(im["width"] or r["width"] or 0),
                    height=int(im["height"] or r["height"] or 0),
                    file_size=int(im["file_size"] or 0),
                ):
                    hit_heuristic = True
            if confirmed_url or hit_heuristic:
                suspects.append({
                    "illust_id": iid, "title": r["title"] or "",
                    "is_bookmarked": bool(r["is_bookmarked"]),
                    "confirmed_url": confirmed_url,
                    "reason": "URL 命中官方占位图" if confirmed_url else "无标题且无标签（疑似占位图）",
                    "paths": paths,
                })
        return suspects
