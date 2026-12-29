import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta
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
    links_checked_at TEXT NOT NULL DEFAULT '',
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
    origin_url TEXT NOT NULL DEFAULT '',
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

CREATE TABLE IF NOT EXISTS work_links (
    source TEXT NOT NULL,
    illust_id INTEGER NOT NULL,
    link_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, illust_id, link_type, external_id),
    FOREIGN KEY (source, illust_id) REFERENCES illusts(source, illust_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_work_links_external
    ON work_links(link_type, external_id);

CREATE TABLE IF NOT EXISTS artist_links (
    source TEXT NOT NULL,
    artist_id INTEGER NOT NULL,
    link_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, artist_id, link_type, external_id),
    FOREIGN KEY (source, artist_id) REFERENCES artists(source, artist_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_artist_links_external
    ON artist_links(link_type, external_id);

CREATE TABLE IF NOT EXISTS image_hashes (
    source TEXT NOT NULL,
    illust_id INTEGER NOT NULL,
    page_index INTEGER NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    phash TEXT NOT NULL DEFAULT '',
    dhash TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    aspect REAL NOT NULL DEFAULT 0,
    computed_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, illust_id, page_index),
    FOREIGN KEY (source, illust_id) REFERENCES illusts(source, illust_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS duplicate_pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_a TEXT NOT NULL,
    illust_a INTEGER NOT NULL,
    page_a INTEGER NOT NULL,
    source_b TEXT NOT NULL,
    illust_b INTEGER NOT NULL,
    page_b INTEGER NOT NULL,
    distance INTEGER NOT NULL DEFAULT 0,
    aspect_delta REAL NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'scan',
    fresh_source TEXT,
    fresh_illust INTEGER,
    fresh_page INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT '',
    UNIQUE (source_a, illust_a, page_a, source_b, illust_b, page_b)
);

CREATE INDEX IF NOT EXISTS idx_duplicate_pairs_status
    ON duplicate_pairs(status, origin, created_at);

CREATE TABLE IF NOT EXISTS duplicate_suppressions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    illust_id INTEGER NOT NULL,
    page_index INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    kept_source TEXT,
    kept_illust_id INTEGER,
    kept_page_index INTEGER,
    sha256 TEXT NOT NULL DEFAULT '',
    phash TEXT NOT NULL DEFAULT '',
    external_type TEXT,
    external_id TEXT,
    created_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_duplicate_suppressions_ref
    ON duplicate_suppressions(source, illust_id);
CREATE INDEX IF NOT EXISTS idx_duplicate_suppressions_external
    ON duplicate_suppressions(external_type, external_id);
CREATE INDEX IF NOT EXISTS idx_duplicate_suppressions_sha256
    ON duplicate_suppressions(sha256);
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
                self._ensure_additive_columns(conn)
            self._backfill_external_links(conn)
        finally:
            # ``PRAGMA foreign_keys`` is a no-op inside a transaction.  The
            # schema creation / backfill above opens an implicit transaction,
            # so commit first and only then re-enable enforcement.  Otherwise
            # foreign keys would silently stay disabled for the whole process.
            conn.commit()
            conn.execute("PRAGMA foreign_keys = ON;")
        conn.commit()
        if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("SQLite foreign key enforcement could not be enabled")

    @staticmethod
    def _ensure_additive_columns(conn: sqlite3.Connection):
        if "origin_url" not in Database._table_columns(conn, "illusts"):
            conn.execute(
                "ALTER TABLE illusts ADD COLUMN origin_url TEXT NOT NULL DEFAULT ''"
            )
        if "links_checked_at" not in Database._table_columns(conn, "artists"):
            conn.execute(
                "ALTER TABLE artists ADD COLUMN links_checked_at TEXT NOT NULL DEFAULT ''"
            )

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
    def _backfill_external_links(conn: sqlite3.Connection):
        """Idempotently derive external links from all existing artwork rows."""
        now = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            "INSERT OR IGNORE INTO artist_links "
            "(source, artist_id, link_type, external_id, url, updated_at) "
            "SELECT 'pixiv', artist_id, 'pixiv_user', CAST(artist_id AS TEXT), "
            "'https://www.pixiv.net/users/' || artist_id, ? "
            "FROM artists WHERE source='pixiv'",
            (now,),
        )
        conn.execute(
            "INSERT OR IGNORE INTO work_links "
            "(source, illust_id, link_type, external_id, url, updated_at) "
            "SELECT 'pixiv', illust_id, 'pixiv_illust', CAST(illust_id AS TEXT), "
            "'https://www.pixiv.net/artworks/' || illust_id, ? "
            "FROM illusts WHERE source='pixiv'",
            (now,),
        )
        pixiv_artwork_re = re.compile(r"pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)", re.I)
        for row in conn.execute(
            "SELECT source, illust_id, caption FROM illusts "
            "WHERE source != 'pixiv' AND caption != ''"
        ).fetchall():
            for match in pixiv_artwork_re.finditer(row["caption"] or ""):
                external_id = match.group(1)
                conn.execute(
                    "INSERT OR IGNORE INTO work_links "
                    "(source, illust_id, link_type, external_id, url, updated_at) "
                    "VALUES (?, ?, 'pixiv_illust', ?, ?, ?)",
                    (
                        row["source"], row["illust_id"], external_id,
                        f"https://www.pixiv.net/artworks/{external_id}", now,
                    ),
                )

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
                "x_restrict, caption, is_bookmarked, downloaded_at, tags_updated_at, origin_url")
        vals = (source, int(illust["illust_id"]), art, illust.get("title", ""),
                illust.get("type", "illust"), illust.get("create_date", ""),
                int(illust.get("page_count", 1) or 1), w, h, self.calc_orientation(w, h),
                int(illust.get("total_bookmarks", 0) or 0),
                int(illust.get("total_view", 0) or 0),
                int(illust.get("sanity_level", 2) or 2),
                int(illust.get("x_restrict", 0) or 0), illust.get("caption", ""),
                1 if illust.get("is_bookmarked") else 0, now, now,
                illust.get("origin_url", "") or "")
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
                      source=DEFAULT_SOURCE, canonical_artist=None):
        conn = self._conn()
        clauses = ["EXISTS (SELECT 1 FROM images im WHERE im.source=i.source "
                   "AND im.illust_id=i.illust_id)"]
        params = []
        if source is None:
            clauses.insert(0, "1=1")
        else:
            source = self._norm_source(source)
            clauses.insert(0, "i.source = ?")
            params.append(source)
        if orientation in ("landscape", "portrait", "square"):
            clauses.append("i.orientation = ?")
            params.append(orientation)
        if artist_id is not None:
            clauses.append("i.artist_id = ?")
            params.append(artist_id)
        if canonical_artist is not None:
            members = self._canonical_artist_members(canonical_artist, source=source)
            if not members:
                clauses.append("0=1")
            else:
                placeholders = ",".join("?" for _ in members)
                clauses.append(
                    "(i.source || ':' || CAST(i.artist_id AS TEXT)) "
                    f"IN ({placeholders})"
                )
                params.extend(f"{src}:{aid}" for src, aid in members)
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
                (d["source"], d["illust_id"]),
            ).fetchall()
            d["tags"] = [dict(t) for t in rows]
            results.append(d)
        return results

    def get_all_tags(self, search="", limit=300, source=DEFAULT_SOURCE):
        conn = self._conn()
        base = ("SELECT t.name, t.translated_name, COUNT(it.illust_id) AS cnt "
                "FROM tags t JOIN illust_tags it ON it.tag_id=t.id ")
        params = []
        if source is None:
            base += "WHERE 1=1 "
        else:
            source = self._norm_source(source)
            base += "WHERE it.source=? "
            params.append(source)
        if search.strip():
            like = f"%{search.strip()}%"
            base += "AND (t.name LIKE ? OR t.translated_name LIKE ?) "
            params.extend([like, like])
        base += "GROUP BY t.id ORDER BY cnt DESC, t.name COLLATE NOCASE ASC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(base, params).fetchall()]

    def get_all_artists(self, source=DEFAULT_SOURCE):
        params = []
        where = "1=1"
        if source is not None:
            source = self._norm_source(source)
            where = "a.source=?"
            params.append(source)
        rows = self._conn().execute(
            "SELECT a.source, a.artist_id, a.name, COUNT(i.illust_id) AS cnt FROM artists a "
            "JOIN illusts i ON i.source=a.source AND i.artist_id=a.artist_id "
            f"WHERE {where} GROUP BY a.source, a.artist_id "
            "ORDER BY cnt DESC, a.name COLLATE NOCASE ASC",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self, source=DEFAULT_SOURCE):
        conn = self._conn()
        params = []
        where = "1=1"
        if source is not None:
            source = self._norm_source(source)
            where = "source=?"
            params.append(source)
        def one(sql):
            return conn.execute(sql.format(where=where), params).fetchone()[0]
        return {
            "illusts": one("SELECT COUNT(*) FROM illusts WHERE {where}"),
            "images": one("SELECT COUNT(*) FROM images WHERE {where}"),
            "tags": one("SELECT COUNT(DISTINCT tag_id) FROM illust_tags WHERE {where}"),
            "artists": one(
                "SELECT COUNT(*) FROM (SELECT DISTINCT source, artist_id "
                "FROM illusts WHERE {where})"
            ),
            "landscape": one("SELECT COUNT(*) FROM illusts WHERE {where} AND orientation='landscape'"),
            "portrait": one("SELECT COUNT(*) FROM illusts WHERE {where} AND orientation='portrait'"),
            "square": one("SELECT COUNT(*) FROM illusts WHERE {where} AND orientation='square'"),
        }

    def record_work_links(self, source, illust_id, links):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            "DELETE FROM work_links WHERE source=? AND illust_id=?",
            (source, int(illust_id)),
        )
        seen = set()
        for link in links or []:
            link_type = str(link.get("link_type") or "").strip()
            external_id = str(link.get("external_id") or "").strip()
            if not link_type or not external_id or (link_type, external_id) in seen:
                continue
            seen.add((link_type, external_id))
            conn.execute(
                "INSERT INTO work_links "
                "(source, illust_id, link_type, external_id, url, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source, int(illust_id), link_type, external_id,
                 str(link.get("url") or ""), now),
            )
        conn.commit()

    def get_work_links(self, source, illust_id):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT link_type, external_id, url FROM work_links "
            "WHERE source=? AND illust_id=? ORDER BY link_type, external_id",
            (source, int(illust_id)),
        ).fetchall()
        return [dict(row) for row in rows]

    def find_works_by_link(self, link_type, external_id, exclude_source=None,
                           exclude_illust_id=None):
        params = [link_type, str(external_id)]
        clauses = ["wl.link_type=?", "wl.external_id=?"]
        if exclude_source is not None and exclude_illust_id is not None:
            clauses.append("NOT (wl.source=? AND wl.illust_id=?)")
            params.extend([self._norm_source(exclude_source), int(exclude_illust_id)])
        elif exclude_source is not None:
            clauses.append("wl.source != ?")
            params.append(self._norm_source(exclude_source))
        elif exclude_illust_id is not None:
            clauses.append("wl.illust_id != ?")
            params.append(int(exclude_illust_id))
        rows = self._conn().execute(
            "SELECT DISTINCT wl.source, wl.illust_id, i.artist_id, i.title, i.page_count, "
            "(SELECT im.file_path FROM images im "
            " WHERE im.source=i.source AND im.illust_id=i.illust_id "
            " ORDER BY im.page_index LIMIT 1) AS file_path "
            "FROM work_links wl JOIN illusts i "
            "ON i.source=wl.source AND i.illust_id=wl.illust_id "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY wl.source, wl.illust_id",
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def record_artist_links(self, source, artist_id, links):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            "INSERT OR IGNORE INTO artists (source, artist_id) VALUES (?, ?)",
            (source, int(artist_id)),
        )
        conn.execute(
            "DELETE FROM artist_links WHERE source=? AND artist_id=?",
            (source, int(artist_id)),
        )
        seen = set()
        for link in links or []:
            link_type = str(link.get("link_type") or "").strip()
            external_id = str(link.get("external_id") or "").strip()
            if not link_type or not external_id or (link_type, external_id) in seen:
                continue
            seen.add((link_type, external_id))
            conn.execute(
                "INSERT INTO artist_links "
                "(source, artist_id, link_type, external_id, url, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source, int(artist_id), link_type, external_id,
                 str(link.get("url") or ""), now),
            )
        conn.commit()

    def get_artist_links(self, source, artist_id):
        source = self._norm_source(source)
        rows = self._conn().execute(
            "SELECT link_type, external_id, url FROM artist_links "
            "WHERE source=? AND artist_id=? ORDER BY link_type, external_id",
            (source, int(artist_id)),
        ).fetchall()
        return [dict(row) for row in rows]

    def mark_artist_links_checked(self, source, artist_id):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            "INSERT OR IGNORE INTO artists (source, artist_id) VALUES (?, ?)",
            (source, int(artist_id)),
        )
        conn.execute(
            "UPDATE artists SET links_checked_at=? WHERE source=? AND artist_id=?",
            (now, source, int(artist_id)),
        )
        conn.commit()

    def artists_needing_links(self, source, cooldown_hours=24):
        source = self._norm_source(source)
        cutoff = (datetime.now() - timedelta(hours=float(cooldown_hours))).isoformat(
            timespec="seconds"
        )
        rows = self._conn().execute(
            "SELECT * FROM artists WHERE source=? "
            "AND (links_checked_at='' OR links_checked_at IS NULL OR links_checked_at < ?) "
            "ORDER BY artist_id",
            (source, cutoff),
        ).fetchall()
        return [dict(row) for row in rows]

    def artist_exists(self, source, artist_id) -> bool:
        """Return whether an artist row exists for ``source``/``artist_id``."""
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT 1 FROM artists WHERE source=? AND artist_id=?",
            (source, int(artist_id)),
        ).fetchone()
        return row is not None

    def _canonical_artist_map(self, source=None):
        conn = self._conn()
        params = []
        where = "1=1"
        if source is not None:
            source = self._norm_source(source)
            where = "a.source=?"
            params.append(source)
        artist_rows = conn.execute(
            "SELECT a.source, a.artist_id FROM artists a "
            f"WHERE {where} ORDER BY a.source, a.artist_id",
            params,
        ).fetchall()
        canonical_map = {
            (row["source"], int(row["artist_id"])): f"{row['source']}:{row['artist_id']}"
            for row in artist_rows
        }
        link_params = []
        link_where = "1=1"
        if source is not None:
            link_where = "source=?"
            link_params.append(source)
        for row in conn.execute(
            "SELECT source, artist_id, external_id FROM artist_links "
            f"WHERE {link_where} AND link_type='pixiv_user' "
            "ORDER BY source, artist_id, external_id",
            link_params,
        ).fetchall():
            key = (row["source"], int(row["artist_id"]))
            canonical_map[key] = f"pixiv:{row['external_id']}"
        return canonical_map

    def _canonical_artist_members(self, canonical_key, source=None):
        return [
            key for key, value in self._canonical_artist_map(source=source).items()
            if value == canonical_key
        ]

    def get_unified_artists(self, source=None):
        conn = self._conn()
        params = []
        where = "1=1"
        if source is not None:
            source = self._norm_source(source)
            where = "a.source=?"
            params.append(source)
        rows = conn.execute(
            "SELECT a.source, a.artist_id, a.name, COUNT(i.illust_id) AS count "
            "FROM artists a LEFT JOIN illusts i "
            "ON i.source=a.source AND i.artist_id=a.artist_id "
            f"WHERE {where} GROUP BY a.source, a.artist_id, a.name "
            "HAVING COUNT(i.illust_id) > 0 "
            "ORDER BY a.source, a.artist_id",
            params,
        ).fetchall()
        canonical_map = self._canonical_artist_map(source=source)
        grouped = {}
        for row in rows:
            key = (row["source"], int(row["artist_id"]))
            canonical_key = canonical_map.get(key, f"{row['source']}:{row['artist_id']}")
            group = grouped.setdefault(
                canonical_key,
                {"canonical_key": canonical_key, "name": "", "count": 0,
                 "sources": [], "source_counts": {}},
            )
            group["count"] += int(row["count"] or 0)
            if row["source"] not in group["sources"]:
                group["sources"].append(row["source"])
            group["source_counts"][row["source"]] = (
                group["source_counts"].get(row["source"], 0) + int(row["count"] or 0)
            )
            if row["name"] and (
                not group["name"] or (row["source"] == "pixiv" and
                                      group.get("_name_source") != "pixiv")
            ):
                group["name"] = row["name"]
                group["_name_source"] = row["source"]
        for group in grouped.values():
            group.pop("_name_source", None)
            group["sources"].sort()
            group["sources"] = ",".join(group["sources"])
        return sorted(grouped.values(), key=lambda item: (-item["count"], item["name"].lower()))

    def upsert_image_hash(self, source, illust_id, page_index, data: dict):
        source = self._norm_source(source)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO image_hashes
                (source, illust_id, page_index, sha256, phash, dhash,
                 width, height, aspect, computed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, illust_id, page_index) DO UPDATE SET
                sha256=excluded.sha256, phash=excluded.phash, dhash=excluded.dhash,
                width=excluded.width, height=excluded.height, aspect=excluded.aspect,
                computed_at=excluded.computed_at
            """,
            (source, int(illust_id), int(page_index), str(data.get("sha256") or ""),
             str(data.get("phash") or ""), str(data.get("dhash") or ""),
             int(data.get("width", 0) or 0), int(data.get("height", 0) or 0),
             float(data.get("aspect", 0) or 0), now),
        )
        conn.commit()

    def get_image_hashes(self, source=None, missing_only=False):
        conn = self._conn()
        params = []
        source_clause = ""
        if source is not None:
            source_clause = " AND i.source=?"
            params.append(self._norm_source(source))
        if missing_only:
            rows = conn.execute(
                "SELECT i.source, i.illust_id, i.page_index, i.file_path "
                "FROM images i LEFT JOIN image_hashes h "
                "ON h.source=i.source AND h.illust_id=i.illust_id "
                "AND h.page_index=i.page_index "
                "WHERE h.source IS NULL" + source_clause +
                " ORDER BY i.source, i.illust_id, i.page_index",
                params,
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT h.* FROM image_hashes h WHERE 1=1" +
                (" AND h.source=?" if source is not None else "") +
                " ORDER BY h.source, h.illust_id, h.page_index",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_images_missing_hashes(self):
        """Return local image rows that do not have a computed hash yet."""
        rows = self._conn().execute(
            """
            SELECT i.source, i.illust_id, i.page_index, i.file_path
            FROM images i
            LEFT JOIN image_hashes h
              ON h.source=i.source
             AND h.illust_id=i.illust_id
             AND h.page_index=i.page_index
            WHERE h.sha256 IS NULL
            ORDER BY i.source, i.illust_id, i.page_index
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def get_image_hash(self, source, illust_id, page_index):
        source = self._norm_source(source)
        row = self._conn().execute(
            "SELECT * FROM image_hashes WHERE source=? AND illust_id=? AND page_index=?",
            (source, int(illust_id), int(page_index)),
        ).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _image_ref_key(ref):
        return (str(ref.get("source") or DEFAULT_SOURCE),
                int(ref["illust_id"]), int(ref["page_index"]))

    def add_duplicate_pair(self, ref_a, ref_b, distance, aspect_delta, reason,
                           origin, fresh=None, status="pending"):
        a = self._image_ref_key(ref_a)
        b = self._image_ref_key(ref_b)
        if b < a:
            a, b = b, a
        fresh_key = self._image_ref_key(fresh) if fresh else None
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO duplicate_pairs
                (source_a, illust_a, page_a, source_b, illust_b, page_b,
                 distance, aspect_delta, reason, origin, fresh_source, fresh_illust,
                 fresh_page, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_a, illust_a, page_a, source_b, illust_b, page_b)
            DO UPDATE SET distance=excluded.distance,
                aspect_delta=excluded.aspect_delta, reason=excluded.reason,
                origin=excluded.origin, fresh_source=excluded.fresh_source,
                fresh_illust=excluded.fresh_illust, fresh_page=excluded.fresh_page,
                status=CASE WHEN duplicate_pairs.status IN ('ignored', 'resolved')
                            THEN duplicate_pairs.status
                            ELSE excluded.status END,
                created_at=excluded.created_at
            """,
            (*a, *b, int(distance), float(aspect_delta), reason, origin,
             *(fresh_key if fresh_key else (None, None, None)), status, now),
        )
        row = conn.execute(
            "SELECT id FROM duplicate_pairs WHERE source_a=? AND illust_a=? "
            "AND page_a=? AND source_b=? AND illust_b=? AND page_b=?",
            (*a, *b),
        ).fetchone()
        conn.commit()
        return int(row["id"])

    def get_pending_duplicate_groups(self):
        conn = self._conn()
        pair_rows = conn.execute(
            "SELECT * FROM duplicate_pairs WHERE status='pending' "
            "AND source_a != source_b "
            "ORDER BY created_at DESC, id DESC"
        ).fetchall()
        if not pair_rows:
            return []

        parent = {}

        def find(value):
            parent.setdefault(value, value)
            while parent[value] != value:
                parent[value] = parent[parent[value]]
                value = parent[value]
            return value

        def union(left, right):
            left, right = find(left), find(right)
            if left != right:
                parent[right] = left

        def endpoint(row, suffix):
            return (row[f"source_{suffix}"], int(row[f"illust_{suffix}"]),
                    int(row[f"page_{suffix}"]))

        for row in pair_rows:
            union(endpoint(row, "a"), endpoint(row, "b"))

        groups = {}
        for row in pair_rows:
            root = find(endpoint(row, "a"))
            group = groups.setdefault(root, {"pairs": [], "endpoints": set()})
            group["pairs"].append(row)
            group["endpoints"].update((endpoint(row, "a"), endpoint(row, "b")))

        result = []
        for group in groups.values():
            pairs = group["pairs"]
            fresh_refs = {
                (row["fresh_source"], int(row["fresh_illust"]), int(row["fresh_page"]))
                for row in pairs
                if row["origin"] == "download" and row["fresh_source"] is not None
            }
            fresh_ref = sorted(fresh_refs)[0] if fresh_refs else None
            origin = "download" if any(row["origin"] == "download" for row in pairs) else "scan"
            latest = max(row["created_at"] for row in pairs)
            items = []
            for ref in sorted(group["endpoints"]):
                row = conn.execute(
                    "SELECT i.source, i.illust_id, im.page_index, im.file_path, "
                    "i.title, COALESCE(a.name, '') AS artist_name, im.width, im.height "
                    "FROM images im JOIN illusts i "
                    "ON i.source=im.source AND i.illust_id=im.illust_id "
                    "LEFT JOIN artists a ON a.source=i.source AND a.artist_id=i.artist_id "
                    "WHERE im.source=? AND im.illust_id=? AND im.page_index=?",
                    ref,
                ).fetchone()
                if row:
                    item = dict(row)
                    item["is_fresh"] = ref in fresh_refs
                    items.append(item)
            if not items:
                # Ghost group: both endpoints' image rows are gone (for
                # example after an external deletion).  Nothing is left to
                # review, so do not surface an empty card.
                continue
            result.append({
                "pair_ids": [int(row["id"]) for row in pairs],
                "distance": min(int(row["distance"]) for row in pairs),
                "origin": origin,
                "fresh_ref": (
                    {"source": fresh_ref[0], "illust_id": fresh_ref[1],
                     "page_index": fresh_ref[2]}
                    if fresh_ref else None
                ),
                "items": items,
                "_latest": latest,
            })
        result.sort(key=lambda group: (
            0 if group["origin"] == "download" else 1,
            -datetime.fromisoformat(group["_latest"]).timestamp(),
            group["distance"],
        ))
        for group in result:
            group.pop("_latest", None)
        return result

    def set_duplicate_pair_status(self, pair_id, status):
        conn = self._conn()
        conn.execute("UPDATE duplicate_pairs SET status=? WHERE id=?",
                     (status, int(pair_id)))
        conn.commit()

    def ignore_duplicate_pair(self, pair_id):
        self.set_duplicate_pair_status(pair_id, "ignored")

    def record_suppression(self, source, illust_id, page_index, reason,
                           kept_ref=None, sha256="", phash="", links=None):
        source = self._norm_source(source)
        kept = self._image_ref_key(kept_ref) if kept_ref else (None, None, None)
        now = datetime.now().isoformat(timespec="seconds")
        conn = self._conn()
        normalized_links = []
        for link in links or []:
            link_type = str(link.get("link_type") or link.get("external_type") or "").strip()
            external_id = str(link.get("external_id") or "").strip()
            if link_type and external_id and (link_type, external_id) not in normalized_links:
                normalized_links.append((link_type, external_id))
        if not normalized_links:
            normalized_links = [(None, None)]
        for external_type, external_id in normalized_links:
            conn.execute(
                """
                INSERT INTO duplicate_suppressions
                    (source, illust_id, page_index, reason, kept_source,
                     kept_illust_id, kept_page_index, sha256, phash,
                     external_type, external_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (source, int(illust_id), int(page_index), reason, *kept,
                 str(sha256 or ""), str(phash or ""), external_type, external_id, now),
            )
        conn.commit()

    def find_suppression(self, source, illust_id, page_index, links=None, sha256=""):
        conn = self._conn()
        source = self._norm_source(source)
        illust_id = int(illust_id)
        page_index = int(page_index)
        # A suppression row stores both the removed work and the work the
        # user chose to keep.  Never let that row suppress the kept work
        # itself, whether it is looked up by reference, shared link or hash.
        # ``IS`` is used so NULL kept columns never compare equal.
        kept_params = (source, illust_id, page_index)
        exclude_kept = (
            " AND NOT (kept_source IS ? AND kept_illust_id IS ? "
            "AND kept_page_index IS ?)"
        )
        row = conn.execute(
            "SELECT * FROM duplicate_suppressions "
            "WHERE source=? AND illust_id=? AND page_index=? "
            + exclude_kept +
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (source, illust_id, page_index, *kept_params),
        ).fetchone()
        if row:
            return dict(row)
        for link in links or []:
            link_type = link.get("link_type") or link.get("external_type")
            external_id = link.get("external_id")
            if not link_type or not external_id:
                continue
            row = conn.execute(
                "SELECT * FROM duplicate_suppressions "
                "WHERE external_type=? AND external_id=? AND page_index=? "
                + exclude_kept +
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (str(link_type), str(external_id), page_index, *kept_params),
            ).fetchone()
            if row:
                return dict(row)
        if sha256:
            row = conn.execute(
                "SELECT * FROM duplicate_suppressions WHERE sha256=?"
                + exclude_kept +
                " "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (str(sha256), *kept_params),
            ).fetchone()
            if row:
                return dict(row)
        return None

    def delete_image_row(self, source, illust_id, page_index):
        source = self._norm_source(source)
        conn = self._conn()
        conn.execute(
            "DELETE FROM image_hashes WHERE source=? AND illust_id=? AND page_index=?",
            (source, int(illust_id), int(page_index)),
        )
        conn.execute(
            "DELETE FROM images WHERE source=? AND illust_id=? AND page_index=?",
            (source, int(illust_id), int(page_index)),
        )
        conn.commit()

    def delete_work_if_empty(self, source, illust_id):
        source = self._norm_source(source)
        conn = self._conn()
        row = conn.execute(
            "SELECT 1 FROM images WHERE source=? AND illust_id=? LIMIT 1",
            (source, int(illust_id)),
        ).fetchone()
        if row:
            return False
        cur = conn.execute(
            "DELETE FROM illusts WHERE source=? AND illust_id=?",
            (source, int(illust_id)),
        )
        conn.commit()
        return cur.rowcount > 0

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
