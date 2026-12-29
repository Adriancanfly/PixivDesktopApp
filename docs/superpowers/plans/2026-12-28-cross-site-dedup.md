# 跨站点重复检测与统一本地图库 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 Pixiv + ATFBooru 增加跨站精确链接去重、统一本地图库（来源筛选 + 跨站作者归并）、本地查重页面（感知哈希候选 + 新下载置顶 + 删除并记录抑制），保证感知哈希永远不会自动删除或跳过图片。

**Architecture:** 先用 `work_links` / `artist_links` 建立跨站精确身份；用 `image_utils.py` + `image_hashes` / `duplicate_pairs` 做本地相似度候选与复核；用 `library_service.py` 统一下载入库、精确去重、抑制记录与删除逻辑；`LocalGalleryWidget` 改为跨站统一视图，新增 `DuplicateReviewWidget` 页面。

**Tech Stack:** Python 3.12、PySide6、SQLite、Pillow、requests、numpy（新增）、标准库 unittest。

**Spec:** `docs/superpowers/specs/2026-12-28-cross-site-dedup-design.md`

## Global Constraints

- 感知哈希（pHash/dHash）只生成候选，**绝不自动删除、绝不自动跳过、绝不自动合并文件**；自动跳过只允许用于精确身份（同来源已有、跨站 `pixiv_illust` 相同、用户删除留下的抑制记录、SHA-256 完全一致）。
- 自动跳过可通过配置 `auto_skip_exact_duplicates` 关闭（默认 True）；关闭后照常下载并在查重页提示。
- 各站点下载目录保持独立；不改动/迁移已有 Pixiv 文件路径；ATFBooru 保持 `downloads/atfbooru/`，后续新站点使用 `downloads/<source_id>/`。
- 旧数据库迁移必须增量、幂等、保留全部现有数据；数据库默认 `source="pixiv"` 兼容旧调用。
- 新增依赖只允许 `numpy>=1.26`；测试使用标准库 `unittest`，不引入 pytest。
- 所有子进程命令在仓库根目录执行；PowerShell 下用 `python -m unittest ...`。

---

### Task 1: 图像哈希与相似度索引

**Files:**
- Create: `image_utils.py`
- Create: `tests/__init__.py`, `tests/test_image_utils.py`
- Modify: `requirements.txt`（追加 `numpy>=1.26`）
- Modify: `PixivDesktopApp.spec`（`hiddenimports` 追加 `"numpy"`）

**Interfaces:**
- Consumes: 无
- Produces:
  - `compute_image_hashes(path: str | Path) -> Optional[dict]`，返回键：`sha256: str`、`phash: str(16 hex)`、`dhash: str(16 hex)`、`width: int`、`height: int`、`aspect: float`；解码失败返回 `None`。
  - `hamming_hex(a: str, b: str) -> int`
  - `class HashIndex`：`__init__(records: list[dict])`（每条含 `key`、`phash`、`aspect`），`query(phash: str, aspect: float, threshold: int = 8, aspect_tolerance: float = 0.10) -> list[tuple[dict, int, float]]`（按距离升序，返回 `(record, distance, aspect_delta)`）。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_image_utils.py
import tempfile, unittest
from pathlib import Path
from PIL import Image
import numpy as np
from image_utils import compute_image_hashes, hamming_hex, HashIndex


class ImageUtilsTests(unittest.TestCase):
    def test_hashes_and_sha256(self):
        tmp = Path(tempfile.mkdtemp())
        p1, p2 = tmp / "a.png", tmp / "b.jpg"
        arr = np.zeros((240, 180, 3), dtype=np.uint8)
        arr[40:200, 30:150] = (220, 60, 40)
        arr[80:120, 60:100] = (20, 180, 220)
        Image.fromarray(arr).save(p1)
        Image.fromarray(arr).save(p2, "JPEG", quality=75)
        h1 = compute_image_hashes(p1)
        h2 = compute_image_hashes(p2)
        self.assertEqual(len(h1["phash"]), 16)
        self.assertNotEqual(h1["sha256"], h2["sha256"])  # bytes differ after JPEG
        self.assertLessEqual(hamming_hex(h1["phash"], h2["phash"]), 8)

    def test_distinct_images_are_far(self):
        tmp = Path(tempfile.mkdtemp())
        a, b = tmp / "a.png", tmp / "b.png"
        arr = np.full((200, 200, 3), 255, dtype=np.uint8); arr[:100] = 0
        Image.fromarray(arr).save(a)
        arr2 = np.full((200, 200, 3), 255, dtype=np.uint8); arr2[:, :100] = 0
        Image.fromarray(arr2).save(b)
        self.assertGreater(hamming_hex(
            compute_image_hashes(a)["phash"], compute_image_hashes(b)["phash"]), 8)

    def test_hash_index_finds_candidate(self):
        tmp = Path(tempfile.mkdtemp()); p = tmp / "x.png"
        Image.fromarray(np.random.default_rng(1).integers(0, 255, (160, 160, 3), dtype=np.uint8)).save(p)
        h = compute_image_hashes(p)
        idx = HashIndex([{"key": ("pixiv", 1, 0), "phash": h["phash"], "aspect": h["aspect"]}])
        hits = idx.query(h["phash"], h["aspect"], threshold=0)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][1], 0)
        self.assertEqual(idx.query(h["phash"], 2.5, threshold=8), [])  # aspect rejected

    def test_bad_file_returns_none(self):
        tmp = Path(tempfile.mkdtemp()); p = tmp / "bad.png"; p.write_bytes(b"not an image")
        self.assertIsNone(compute_image_hashes(p))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests.test_image_utils -v`
Expected: `ModuleNotFoundError: No module named 'image_utils'`

- [ ] **Step 3: 实现 `image_utils.py`**

```python
import hashlib
import math
from collections import defaultdict
from pathlib import Path
from typing import Optional
import numpy as np
from PIL import Image


def _dct_matrix(n: int) -> np.ndarray:
    k = np.arange(n)[:, None]
    i = np.arange(n)[None, :]
    m = np.cos(np.pi * (2 * i + 1) * k / (2 * n))
    m[0, :] *= 1.0 / math.sqrt(n)
    m[1:, :] *= math.sqrt(2.0 / n)
    return m


_DCT32 = _dct_matrix(32)


def _bits_to_hex(bits: np.ndarray) -> str:
    value = 0
    for bit in bits.ravel():
        value = (value << 1) | (1 if bit else 0)
    return f"{value:016x}"


def compute_image_hashes(path) -> Optional[dict]:
    p = Path(path)
    if not p.exists():
        return None
    try:
        digest = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        with Image.open(p) as im:
            im.load()
            width, height = im.size
            gray = im.convert("L")
            small = np.asarray(gray.resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float64)
            coeffs = _DCT32 @ small @ _DCT32.T
            ac = coeffs[:8, :8].ravel()[1:]  # 63 AC coefficients
            med = np.median(ac)
            pbits = np.zeros(64, dtype=np.uint8)
            pbits[:63] = (ac > med).astype(np.uint8)
            pixels = np.asarray(gray.resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
            dbits = (pixels[:, 1:] > pixels[:, :-1]).astype(np.uint8)
        return {
            "sha256": digest.hexdigest(),
            "phash": _bits_to_hex(pbits),
            "dhash": _bits_to_hex(dbits),
            "width": int(width), "height": int(height),
            "aspect": float(width) / float(height) if height else 0.0,
        }
    except Exception:
        return None


def hamming_hex(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


class HashIndex:
    """32 x 2-bit band index for 64-bit pHash candidates (complete for threshold <= 31)."""

    BAND_COUNT = 32
    BAND_BITS = 2

    def __init__(self, records):
        self.records = list(records)
        self.buckets = [defaultdict(list) for _ in range(self.BAND_COUNT)]
        for idx, rec in enumerate(self.records):
            ph = int(rec["phash"], 16)
            for band in range(self.BAND_COUNT):
                self.buckets[band][(ph >> (self.BAND_BITS * band)) & 0x3].append(idx)

    def query(self, phash: str, aspect: float, threshold: int = 8,
              aspect_tolerance: float = 0.10):
        ph = int(phash, 16)
        candidates = set()
        for band in range(self.BAND_COUNT):
            candidates.update(self.buckets[band].get((ph >> (self.BAND_BITS * band)) & 0x3, ()))
        hits = []
        for idx in candidates:
            rec = self.records[idx]
            ra = float(rec.get("aspect") or 0)
            if ra <= 0 or aspect <= 0:
                continue
            delta = abs(ra - aspect) / max(ra, aspect)
            if delta > aspect_tolerance:
                continue
            dist = (ph ^ int(rec["phash"], 16)).bit_count()
            if dist <= threshold:
                hits.append((rec, dist, delta))
        hits.sort(key=lambda x: (x[1], x[2]))
        return hits
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m unittest tests.test_image_utils -v`
Expected: 4 tests PASS

- [ ] **Step 5: 提交**

```bash
git add requirements.txt PixivDesktopApp.spec image_utils.py tests/
git commit -m "feat: add perceptual image hashing and candidate index"
```

---

### Task 2: 数据库新表、迁移与跨站查询方法

**Files:**
- Modify: `database.py`（`_SCHEMA_SQL`、`_init_schema`、数据访问方法）
- Create: `tests/test_database_dedup.py`

**Interfaces:**
- Consumes: 现有 `Database`（线程局部连接、`_norm_source`、`_conn`、`_table_exists`、`_table_columns`）
- Produces:
  - 新表：`work_links`、`artist_links`、`image_hashes`、`duplicate_pairs`、`duplicate_suppressions`
  - 新增列：`illusts.origin_url TEXT NOT NULL DEFAULT ''`，`artists.links_checked_at TEXT NOT NULL DEFAULT ''`
  - `record_work_links(source, illust_id, links)` / `get_work_links(source, illust_id)`
  - `find_works_by_link(link_type, external_id, exclude_source=None, exclude_illust_id=None) -> list[dict]`（元素含 `source`, `illust_id`, `artist_id`, `title`, `file_path`）
  - `record_artist_links(source, artist_id, links)` / `get_artist_links(source, artist_id)` / `mark_artist_links_checked(source, artist_id)` / `artists_needing_links(source, cooldown_hours=24) -> list[dict]`
  - `get_unified_artists(source=None) -> list[dict]`（`canonical_key`, `name`, `count`, `sources`, `source_counts`）
  - `query_illusts(..., source=None, canonical_artist=None)`（`source=None` 表示全部来源）
  - `get_stats(source=None)`、`get_all_tags(search="", limit=300, source=None)`、`get_all_artists(source=None)`
  - `upsert_image_hash(source, illust_id, page_index, data: dict)` / `get_image_hashes(source=None, missing_only=False)` / `get_image_hash(source, illust_id, page_index)`
  - `add_duplicate_pair(ref_a, ref_b, distance, aspect_delta, reason, origin, fresh=None, status="pending") -> int`
  - `get_pending_duplicate_groups() -> list[dict]`（见下方结构）
  - `set_duplicate_pair_status(pair_id, status)` / `ignore_duplicate_pair(pair_id)`
  - `record_suppression(source, illust_id, page_index, reason, kept_ref=None, sha256="", phash="", links=None)`
  - `find_suppression(source, illust_id, page_index, links=None, sha256="") -> Optional[dict]`
  - `delete_image_row(source, illust_id, page_index)` / `delete_work_if_empty(source, illust_id) -> bool`

**数据形状约定：**
- `ref = {"source": str, "illust_id": int, "page_index": int}`
- `links = [{"link_type": str, "external_id": str, "url": str}]`
- `get_pending_duplicate_groups()` 返回：
```python
[{
  "pair_ids": [int, ...],
  "distance": int,            # 组内最小距离
  "origin": "download" | "scan",
  "fresh_ref": dict | None,   # origin=download 时新下载作品引用
  "items": [{
      "source": str, "illust_id": int, "page_index": int,
      "file_path": str, "title": str, "artist_name": str,
      "width": int, "height": int, "is_fresh": bool,
  }, ...],
}]
```

- [ ] **Step 1: 写失败测试**

```python
# tests/test_database_dedup.py
import sqlite3, tempfile, unittest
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
        _mk_work(self.db, "atfbooru", 101, 9001, "ATFArtist", self.tmp / "a.jpg")
        self.db.record_work_links("pixiv", 101, [{"link_type": "pixiv_illust", "external_id": "101", "url": ""}])
        self.db.record_work_links("atfbooru", 101, [{"link_type": "pixiv_illust", "external_id": "101", "url": ""}])
        hits = self.db.find_works_by_link("pixiv_illust", "101", exclude_source="atfbooru")
        self.assertEqual([(h["source"], h["illust_id"]) for h in hits], [("pixiv", 101)])
        self.db.record_artist_links("pixiv", 7, [{"link_type": "pixiv_user", "external_id": "7", "url": ""}])
        self.db.record_artist_links("atfbooru", 9001, [{"link_type": "pixiv_user", "external_id": "7", "url": ""}])
        unified = self.db.get_unified_artists()
        self.assertEqual(len(unified), 1)
        self.assertEqual(unified[0]["canonical_key"], "pixiv:7")
        self.assertEqual(unified[0]["count"], 2)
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
        # same unordered pair is normalized to one row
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


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests.test_database_dedup -v`
Expected: FAIL（缺表/缺方法，或 `upsert_illust` 忽略 `origin_url` 不影响）

- [ ] **Step 3: 在 `database.py` 实现**

1. 在 `_SCHEMA_SQL` 中给 `illusts` 定义加 `origin_url TEXT NOT NULL DEFAULT ''`，给 `artists` 加 `links_checked_at TEXT NOT NULL DEFAULT ''`；追加 5 张新表与索引（按设计文档 4.1–4.5 的列名与唯一约束）。
2. `_init_schema()` 在非 legacy 分支执行 `executescript(_SCHEMA_SQL)` 后调用 `_ensure_additive_columns(conn)`：
   - `illusts` 缺 `origin_url` → `ALTER TABLE illusts ADD COLUMN origin_url TEXT NOT NULL DEFAULT ''`
   - `artists` 缺 `links_checked_at` → `ALTER TABLE artists ADD COLUMN links_checked_at TEXT NOT NULL DEFAULT ''`
3. `_migrate_legacy_schema()` 重建后执行回填：
```python
conn.execute(
    "INSERT OR IGNORE INTO artist_links (source, artist_id, link_type, external_id, url, updated_at) "
    "SELECT 'pixiv', artist_id, 'pixiv_user', CAST(artist_id AS TEXT), "
    "'https://www.pixiv.net/users/' || artist_id, ? FROM artists WHERE source='pixiv'",
    (now,),
)
conn.execute(
    "INSERT OR IGNORE INTO work_links (source, illust_id, link_type, external_id, url, updated_at) "
    "SELECT 'pixiv', illust_id, 'pixiv_illust', CAST(illust_id AS TEXT), "
    "'https://www.pixiv.net/artworks/' || illust_id, ? FROM illusts WHERE source='pixiv'",
    (now,),
)
```
并用 Python 正则 `r"pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)"` 扫描 `illusts.caption`（source != 'pixiv' 且非空）回填 `work_links`。
4. 在 `upsert_illust` 的列清单/更新/参数中加入 `origin_url`（`illust.get("origin_url", "")`）。
5. 实现接口列表中的新方法；关键 SQL：
   - `add_duplicate_pair`：先按 `(source, illust_id, page_index)` 字典序规范化 `ref_a/ref_b`，`fresh` 保留触发端；`INSERT ... ON CONFLICT(source_a, illust_a, page_a, source_b, illust_b, page_b) DO UPDATE SET distance=excluded.distance, aspect_delta=excluded.aspect_delta, reason=excluded.reason, origin=excluded.origin, fresh_source=excluded.fresh_source, fresh_illust=excluded.fresh_illust, fresh_page=excluded.fresh_page, status='pending', created_at=excluded.created_at`；返回 `row id`（冲突更新后用 SELECT 取 id）。
   - `find_suppression`：依次按 `(source, illust_id, page_index)`、`links` 的 `(external_type, external_id)`、非空 `sha256` 查询；返回第一个命中。
   - `get_pending_duplicate_groups`：取 `duplicate_pairs WHERE status='pending'`，按共享端点做并查集合并成组；对每个端点 join `images`/`illusts`/`artists` 得到 `file_path`、`title`、`artist_name`、尺寸；`is_fresh` 当端点等于该组任一 `fresh_*`；组排序 `origin='download'` 优先，其次 `created_at DESC`，同源按最小 distance 升序。
   - `get_unified_artists`：SQL 查 `artists` + 各来源作品数；SQL 查 `artist_links` 构建 `canonical_map[(source, artist_id)]`（`link_type='pixiv_user'` → `f"pixiv:{external_id}"`，否则 `f"{source}:{artist_id}"`）；按 canonical_key 聚合，名称优先 Pixiv 来源名字。
   - `query_illusts`：`source=None` 时不加 `i.source = ?` 条件，改为 `clauses=["1=1"]` 并保留 images EXISTS 关联条件；`canonical_artist` 通过 `(i.source || ':' || i.artist_id) IN (canonical_map members)` 或 `EXISTS` 子查询实现（将 canonical_key 对应端点集合作为参数展开）。
   - `get_stats(source=None)`、`get_all_tags(..., source=None)`、`get_all_artists(source=None)` 按 source 是否为空拼接条件。

- [ ] **Step 4: 运行测试**

Run: `python -m unittest tests.test_database_dedup -v`
Expected: PASS；另外运行上阶段手工迁移脚本（`tests` 中新增 legacy schema 迁移用例，断言旧数据保留且 `artist_links/work_links` 自动回填）。

- [ ] **Step 5: 提交**

```bash
git add database.py tests/test_database_dedup.py
git commit -m "feat: add cross-site link, hash, duplicate pair and suppression tables"
```

---

### Task 3: Provider 外部链接解析（作品链接 + ATFBooru 画师 Pixiv 主页）

**Files:**
- Modify: `providers/base.py`
- Modify: `providers/pixiv_provider.py`
- Modify: `providers/atfbooru_provider.py`
- Modify: `providers/booru_base.py`（`origin_url`/`pixiv_id` 透传与可选空实现）
- Create: `tests/test_provider_links.py`

**Interfaces:**
- Consumes: `BaseSourceProvider`、`BooruProviderBase`、现有 ATF `_post_to_work`、`login()`、`_get()`。
- Produces（基类默认实现，子类覆盖）:
  - `BaseSourceProvider.get_work_links(self, illust: dict) -> list[dict]`
  - `BaseSourceProvider.resolve_artist_links(self, artist_id: int, artist_name: str = "", artist_account: str = "") -> list[dict]`
  - `AtfBooruProvider` 模块级纯函数：`extract_work_links_from_post(post: dict) -> list[dict]`、`extract_artist_links_from_html(html: str) -> list[dict]`
  - ATF 归一化作品 dict 新增键：`origin_url`（`post.get("source") or ""`）、`pixiv_id`（int 或 0）。

- [ ] **Step 1: 写失败测试（不访问网络）**

```python
# tests/test_provider_links.py
import unittest
from providers.atfbooru_provider import (
    extract_work_links_from_post, extract_artist_links_from_html,
)


class ProviderLinkTests(unittest.TestCase):
    def test_work_links_pixiv_id_and_source(self):
        a = extract_work_links_from_post({"id": 5, "pixiv_id": 123456, "source": "https://www.pixiv.net/artworks/999"})
        self.assertEqual(a[0]["link_type"], "pixiv_illust")
        self.assertEqual(a[0]["external_id"], "123456")  # pixiv_id wins
        b = extract_work_links_from_post({"id": 6, "pixiv_id": None,
                                          "source": "https://www.pixiv.net/en/artworks/146482569"})
        self.assertEqual(b[0]["external_id"], "146482569")
        c = extract_work_links_from_post({"id": 7, "source": "https://twitter.com/x/status/1"})
        self.assertEqual(c, [])
        d = extract_work_links_from_post({"id": 8, "source": None, "pixiv_id": 0})
        self.assertEqual(d, [])

    def test_artist_html_links(self):
        html = '<a href="https://www.pixiv.net/stacc/fruztal">pixiv</a>' \
               '<a href="https://www.pixiv.net/users/9892909">pixiv2</a>' \
               '<a href="https://twitter.com/fruztal">tw</a>'
        links = extract_artist_links_from_html(html)
        self.assertEqual(links[0], {"link_type": "pixiv_user", "external_id": "9892909",
                                    "url": "https://www.pixiv.net/users/9892909"})
        self.assertTrue(any(l["link_type"] == "pixiv_stacc" and l["external_id"] == "fruztal" for l in links))
        self.assertEqual(extract_artist_links_from_html("<html>none</html>"), [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests.test_provider_links -v`
Expected: ImportError（函数尚未实现）

- [ ] **Step 3: 实现**

1. `providers/base.py`：
```python
    def get_work_links(self, illust: dict) -> List[dict]:
        return []

    def resolve_artist_links(self, artist_id: int, artist_name: str = "",
                             artist_account: str = "") -> List[dict]:
        return []
```
2. `providers/pixiv_provider.py`：
```python
    def get_work_links(self, illust):
        iid = int(illust.get("illust_id") or 0)
        if not iid:
            return []
        return [{"link_type": "pixiv_illust", "external_id": str(iid),
                 "url": self.work_url(iid)}]

    def resolve_artist_links(self, artist_id, artist_name="", artist_account=""):
        aid = int(artist_id or 0)
        if not aid:
            return []
        return [{"link_type": "pixiv_user", "external_id": str(aid),
                 "url": self.artist_url(aid)}]
```
3. `providers/atfbooru_provider.py`：
```python
_PIXIV_ARTWORK_RE = re.compile(r"pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)", re.I)
_PIXIV_USER_RE = re.compile(r"pixiv\.net/users/(\d+)", re.I)
_PIXIV_STACC_RE = re.compile(r"pixiv\.net/stacc/([A-Za-z0-9_\-]+)", re.I)


def extract_work_links_from_post(post: dict):
    links = []
    pid = post.get("pixiv_id")
    try:
        pid = int(pid or 0)
    except Exception:
        pid = 0
    if pid > 0:
        links.append({"link_type": "pixiv_illust", "external_id": str(pid),
                      "url": f"https://www.pixiv.net/artworks/{pid}"})
    else:
        m = _PIXIV_ARTWORK_RE.search(post.get("source") or "")
        if m:
            links.append({"link_type": "pixiv_illust", "external_id": m.group(1),
                          "url": f"https://www.pixiv.net/artworks/{m.group(1)}"})
    return links


def extract_artist_links_from_html(html: str):
    links, seen = [], set()
    for m in _PIXIV_USER_RE.finditer(html or ""):
        uid = m.group(1)
        if ("pixiv_user", uid) not in seen:
            seen.add(("pixiv_user", uid))
            links.append({"link_type": "pixiv_user", "external_id": uid,
                          "url": f"https://www.pixiv.net/users/{uid}"})
    for m in _PIXIV_STACC_RE.finditer(html or ""):
        slug = m.group(1)
        if ("pixiv_stacc", slug) not in seen:
            seen.add(("pixiv_stacc", slug))
            links.append({"link_type": "pixiv_stacc", "external_id": slug,
                          "url": f"https://www.pixiv.net/stacc/{slug}"})
    return links
```
4. ATF `_post_to_work` 返回字典增加 `"origin_url": post.get("source") or ""` 与 `"pixiv_id": int(post.get("pixiv_id") or 0)`（安全 int 转换）；ATF 类实现：
```python
    def get_work_links(self, illust):
        post_like = {"pixiv_id": illust.get("pixiv_id"),
                     "source": illust.get("origin_url") or illust.get("caption", "")}
        return extract_work_links_from_post(post_like)

    def resolve_artist_links(self, artist_id, artist_name="", artist_account=""):
        tag = (artist_account or artist_name or "").strip().lower().replace(" ", "_")
        if not tag:
            return []
        url = self.base_url.rstrip("/") + "/artists/show_or_new"
        resp = self._get(url, params={"name": tag}, timeout=30)
        if resp.status_code != 200:
            return []
        return extract_artist_links_from_html(resp.text or "")
```
`resolve_artist_links` 吞掉网络异常返回 `[]`（`try/except Exception`）。
5. `providers/booru_base.py`：`__init__` 保存 `self._config = config`；`download` 后续任务使用；`_post_to_work` 无需改。

- [ ] **Step 4: 运行测试**

Run: `python -m unittest tests.test_provider_links -v`
Expected: PASS（2 tests）

- [ ] **Step 5: 提交**

```bash
git add providers/base.py providers/pixiv_provider.py providers/atfbooru_provider.py providers/booru_base.py tests/test_provider_links.py
git commit -m "feat: extract cross-site work and artist links in providers"
```

---

### Task 4: 共享入库服务与下载精确去重

**Files:**
- Create: `library_service.py`
- Create: `tests/test_library_service.py`
- Modify: `pixiv_client.py`（`download_illust_to_library`）
- Modify: `providers/booru_base.py`（`download_illust_to_library`）
- Modify: `config.py`（`DEFAULT_CONFIG` 增加 `auto_skip_exact_duplicates: True`、`dedup_phash_threshold: 8`、`local_source_filter: "all"`）

**Interfaces:**
- Consumes: Task 2 的数据库方法、Task 1 的 `compute_image_hashes`/`HashIndex`、Provider `get_work_links`/`resolve_artist_links`。
- Produces（`library_service.py`）:
  - `get_auto_skip(config) -> bool`
  - `record_work_links_for(db, provider, illust) -> list[dict]`（调用 `provider.get_work_links` 并写入 `work_links`）
  - `precheck_exact_duplicate(db, source, illust, links, config) -> Optional[dict]`：返回 `{"action": "skip", "reason": "suppressed"|"linked", "kept": ref|None}` 或 `None`；命中且 `auto_skip_exact_duplicates=False` 时不返回 skip（由保存后生成候选）。
  - `is_page_suppressed(db, source, illust_id, page_index, links=None, sha256="") -> bool`
  - `register_saved_image(db, source, illust_id, page_index, file_path, config=None) -> dict`：写哈希；SHA-256 命中抑制则返回 `{"deleted": True}`；否则查相似并写 `duplicate_pairs(origin='download', fresh=...)`，返回 `{"deleted": False, "hash": dict, "matches": list}`。
  - `record_exact_link_pair(db, source, illust_id, page_index, kept, links)`
  - `record_artist_links_for_work(db, provider, artist_id, artist_name, artist_account, force=False) -> list[dict]`（检查 `artists.links_checked_at` 冷却 24h；写 `artist_links` 并标记 checked）
  - `resolve_artist_links_for_illust(db, provider, illust, delay=0.25)`
  - `delete_duplicate_image(db, source, illust_id, page_index, kept_ref, reason, links=None) -> list[str]`：删除文件、`images` 行、必要时空作品行；写抑制；把关联 pending pairs 标 `resolved`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_library_service.py
import tempfile, unittest
from pathlib import Path
from PIL import Image
import numpy as np
from database import Database
from config import Config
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
        work = {"source": source, "illust_id": iid, "artist_id": 1, "artist_name": "A",
                "title": str(iid), "width": 100, "height": 100}
        self.db.upsert_illust(work, [], source=source)
        if img is not None:
            self.db.upsert_image(iid, 0, str(img), "u", 100, 100, img.stat().st_size, source=source)
        if link_external:
            self.db.record_work_links(source, iid, [{"link_type": "pixiv_illust",
                                                     "external_id": str(link_external), "url": ""}])

    def test_exact_link_skip_and_suppression(self):
        img = self.tmp / "p.png"; Image.new("RGB", (120, 120), (200, 30, 30)).save(img)
        self._add_work("pixiv", 777, link_external=777, img=img)
        illust = {"illust_id": 888, "artist_id": 9, "artist_name": "B",
                  "_links": [{"link_type": "pixiv_illust", "external_id": "777", "url": ""}]}
        decision = ls.precheck_exact_duplicate(self.db, "atfbooru", illust, illust["_links"], self.cfg)
        self.assertEqual(decision["action"], "skip")
        self.assertEqual(decision["reason"], "linked")
        sup = self.db.find_suppression("atfbooru", 888, 0)
        self.assertIsNotNone(sup)
        # once suppression exists, turning auto-skip off allows download
        self.cfg.set("auto_skip_exact_duplicates", False, auto_save=False)
        self.assertIsNone(ls.precheck_exact_duplicate(self.db, "atfbooru", illust, illust["_links"], self.cfg))

    def test_hash_similar_never_skips_and_creates_top_pair(self):
        img1 = self.tmp / "1.png"; arr = np.zeros((160, 160, 3), dtype=np.uint8); arr[:80] = 200
        Image.fromarray(arr).save(img1)
        self._add_work("pixiv", 1, img=img1)
        ls.register_saved_image(self.db, "pixiv", 1, 0, str(img1), self.cfg)
        img2 = self.tmp / "2.jpg"; Image.open(img1).save(img2, "JPEG", quality=70)
        self._add_work("atfbooru", 2)
        res = ls.register_saved_image(self.db, "atfbooru", 2, 0, str(img2), self.cfg)
        self.assertFalse(res["deleted"])
        groups = self.db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["origin"], "download")
        self.assertTrue(any(i["is_fresh"] and i["illust_id"] == 2 for i in groups[0]["items"]))

    def test_delete_duplicate_records_suppression(self):
        img1 = self.tmp / "1.png"; Image.new("RGB", (100, 100), (1, 2, 3)).save(img1)
        self._add_work("pixiv", 1, img=img1)
        files = ls.delete_duplicate_image(self.db, "pixiv", 1, 0,
                                          kept_ref={"source": "atfbooru", "illust_id": 2, "page_index": 0},
                                          reason="hash_duplicate")
        self.assertIn(str(img1), files)
        self.assertFalse(img1.exists())
        self.assertIsNotNone(self.db.find_suppression("pixiv", 1, 0))
        self.assertIsNone(self.db.get_illust_detail(1, source="pixiv"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests.test_library_service -v`
Expected: `ModuleNotFoundError: No module named 'library_service'`

- [ ] **Step 3: 实现 `library_service.py` 与下载器接入**

1. `precheck_exact_duplicate`：
```python
def precheck_exact_duplicate(db, source, illust, links, config):
    if not get_auto_skip(config):
        return None
    iid = int(illust["illust_id"])
    links = links or []
    sup = db.find_suppression(source, iid, 0, links=links)
    if sup:
        return {"action": "skip", "reason": "suppressed", "kept": sup}
    for link in links:
        hits = db.find_works_by_link(link["link_type"], link["external_id"],
                                     exclude_source=source, exclude_illust_id=iid)
        hits = [h for h in hits if h["source"] != source or int(h["illust_id"]) != iid]
        if hits:
            kept = {"source": hits[0]["source"], "illust_id": int(hits[0]["illust_id"]), "page_index": 0}
            db.record_suppression(source, iid, 0, "exact_link", kept_ref=kept, links=links)
            return {"action": "skip", "reason": "linked", "kept": kept}
    return None
```
2. `register_saved_image`：`h = compute_image_hashes(file_path)`；写 `image_hashes`；若 `auto_skip` 开且 `db.find_suppression(source, illust_id, page_index, sha256=h["sha256"])`（或任意外部链接抑制）命中 → 删除刚写文件 + `db.delete_image_row`；否则读取全部已有哈希建立 `HashIndex`（排除自身），`query(h["phash"], h["aspect"], threshold=config.get("dedup_phash_threshold", 8))`，对每个命中调用 `db.add_duplicate_pair(self_ref, other_ref, distance, aspect_delta, "hash_similar", "download", fresh=self_ref)`；返回结果。**不删除、不跳过**。
3. `delete_duplicate_image`：查 `images` 得 `file_path`，仅删该页文件与 `images` 行；调用 `db.record_suppression(source, illust_id, page_index, reason, kept_ref=kept_ref, sha256=hash_row["sha256"] if..., phash=..., links=db.get_work_links(source, illust_id))`；再 `db.delete_work_if_empty(source, illust_id)`；最后把包含 `(source, illust_id, page_index)` 的 pending pairs 置 `resolved`。
4. 在 `pixiv_client.download_illust_to_library` 开头（拿到 `illust_id` 后、写 DB 前）：
```python
links = [{"link_type": "pixiv_illust", "external_id": str(illust_id),
          "url": f"https://www.pixiv.net/artworks/{illust_id}"}]
decision = library_service.precheck_exact_duplicate(db, "pixiv", illust, links, config)
if decision and decision["action"] == "skip":
    return 0, 1
```
注意：Pixiv client 的 `download_illust_to_library` 目前没有 `config` 参数，由 Provider 传入或从 `illust`/全局配置读取；在 `PixivProvider.download_illust_to_library` 增加可选 `config=None` 传递，`workers` 调用处传入 `self.config`（或 `SingleDownloadWorker.config`）。保存每个图片并 `db.upsert_image` 后调用 `library_service.register_saved_image(db, "pixiv", illust_id, idx, str(file_path), config)`；并在保存前 `db.record_work_links("pixiv", illust_id, links)`。
5. 在 `providers/booru_base.py` 同理：`links = self.get_work_links(illust)`，用 `self._config` 调 `precheck_exact_duplicate`，跳过返回 `(0, 1)`（并 `db.record_work_links`）；每页 `db.upsert_image` 后调 `register_saved_image(db, self.source_id, iid, idx, str(file_path), self._config)` 与 `resolve_artist_links_for_illust`（仅当有配置且不频繁）。
6. `config.py::DEFAULT_CONFIG` 增加 3 个键（见 Files 列表）。
7. 注意 `library_service` 不得 import PySide6/UI，保持纯后端可单测。

- [ ] **Step 4: 运行测试**

Run: `python -m unittest tests.test_library_service -v`
Expected: PASS（3 tests）

- [ ] **Step 5: 提交**

```bash
git add library_service.py config.py pixiv_client.py providers/booru_base.py tests/test_library_service.py
git commit -m "feat: add shared library ingest with exact dedup and hash candidate recording"
```

---

### Task 5: 统一本地图库（全部站点 + 来源筛选 + 跨站作者筛选）

**Files:**
- Modify: `ui/local_gallery.py`
- Modify: `ui/main_window.py`
- Modify: `ui/image_viewer.py`（仅确认按 `detail["source"]` 取 Provider）
- Create: `tests/test_local_gallery_unified.py`

**Interfaces:**
- Consumes: Task 2 的 `get_unified_artists`、`query_illusts(source=None, canonical_artist=...)`、`get_stats(source=None)`、`get_all_tags(source=None)`；`registry.get(source_id)`。
- Produces:
  - `LocalGalleryWidget(db, registry, config, parent=None)`（构造签名变更）
  - `LocalGalleryCard`/`LocalIllustCard` 字典键使用 `(source, illust_id)`；`cards_by_source_id: dict[tuple[str,int], LocalIllustCard]`
  - `open_artist_online = Signal(str, int, str)`（`source, artist_id, artist_name`）
  - `LocalGalleryWidget.refresh_artists()` 使用 `db.get_unified_artists(source=None if 来源筛选=all else source_id)`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_local_gallery_unified.py
import tempfile, unittest
from pathlib import Path
from PIL import Image
from database import Database


class UnifiedQueryTests(unittest.TestCase):
    def test_source_and_canonical_filters(self):
        tmp = Path(tempfile.mkdtemp()); db = Database(tmp / "lib.db")
        for src, iid, aid, name in [("pixiv", 10, 5, "PixA"), ("atfbooru", 20, 9001, "AtfA"),
                                     ("pixiv", 30, 6, "PixB")]:
            img = tmp / f"{src}_{iid}.png"; Image.new("RGB", (80, 120), (10, 20, 30)).save(img)
            db.upsert_illust({"source": src, "illust_id": iid, "artist_id": aid,
                              "artist_name": name, "title": f"{src}-{iid}", "width": 80, "height": 120}, [], source=src)
            db.upsert_image(iid, 0, str(img), "u", 80, 120, 5, source=src)
        db.record_artist_links("pixiv", 5, [{"link_type": "pixiv_user", "external_id": "5", "url": ""}])
        db.record_artist_links("atfbooru", 9001, [{"link_type": "pixiv_user", "external_id": "5", "url": ""}])
        self.assertEqual(len(db.query_illusts(source=None)), 3)
        self.assertEqual(len(db.query_illusts(source="atfbooru")), 1)
        self.assertEqual(len(db.query_illusts(source=None, canonical_artist="pixiv:5")), 2)
        self.assertEqual(len(db.query_illusts(source="pixiv", canonical_artist="pixiv:5")), 1)
        artists = db.get_unified_artists()
        self.assertEqual(len(artists), 2)
        self.assertEqual(db.get_stats(source=None)["illusts"], 3)
        self.assertEqual(db.get_stats(source="pixiv")["illusts"], 2)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests.test_local_gallery_unified -v`
Expected: FAIL（方法/参数尚未实现或行为不符）

- [ ] **Step 3: 实现本地图库跨站化**

1. `ui/local_gallery.py`：
   - `__init__(self, db, registry, config, parent=None)`：`self.registry = registry`；移除单一 `self.client/self.source_id` 语义；新增 `self._source_filter = str(config.get("local_source_filter", "all") or "all")`。
   - 工具栏（`orient_combo` 之前或之后）加入 `self.source_combo = QComboBox()`：第一项 `("来源：全部", "all")`，遍历 `self.registry.list_all()` 添加 `(f"来源：{p.display_name}", p.source_id)`；恢复上次选中；变化时保存 config 并 `refresh_all()`。
   - `refresh_artists`：用 `db.get_unified_artists(source=None if filter == "all" else filter)`，`addItem(f"{name} ({count})", canonical_key)`。
   - `refresh_tags_list` / `query_illusts` / `get_stats` 传 `source=None if all else source_filter` 与 `canonical_artist=artist_combo.currentData()`。
   - `_render_grid`：`key = (il["source"], il["illust_id"])`；`cards_by_id[key]`；`LocalIllustCard(il, ...)` 显示来源徽标（卡片底部/角落小标签，使用 `il["source"]` 对应 display_name，查 registry 获取）。`_mem_cache` 键也改为 `(source, illust_id)` 或子目录 cache 文件名已带 source，内存 key 用复合键。
   - 收藏：`card.bookmark_clicked` 连接 `lambda iid, state, src=il["source"]: self._toggle_local_bookmark(src, iid, state)`（或卡片信号带 source）；`_toggle_local_bookmark(source, illust_id, state)` 取 `provider = self.registry.get(source)`，不支持收藏/未登录时提示；worker 传该 provider。
   - 打开预览：`detail = self.db.get_illust_detail(illust_id, source=source)`；`provider = self.registry.get(source)`；`ImageViewerDialog(detail, provider, self.db, self)`。
   - 画师点击：`LocalIllustCard.artist_clicked` 发射时带上 source，widget 转发 `self.open_artist_online.emit(source, aid, name)`。
   - `start_update_tags`：仅当 `source_combo` 选了单一来源且对应 provider `supports_tag_update` 且已登录时显示/启用；在“全部”下隐藏按钮；更新该来源的 ids。
   - `_apply_capabilities` 改为按当前 provider 或隐藏；卡片红心按各作品来源 provider 的 `supports_bookmarks` 显示。
   - `set_provider` 可删除；主窗口不再调用。
2. `ui/main_window.py`：
   - 构造 `self.local_page = LocalGalleryWidget(self.db, self.registry, self.config)`。
   - `_switch_source(source_id)` 移除 `self.local_page.set_provider(provider)`；站点切换只影响在线页与下载页。
   - `_open_artist_online(self, source_id, artist_id, artist_name)`：若 `self.source_id != source_id` 调 `_switch_source(source_id)`；`_switch_page(1)`；`online_page._has_auto_loaded = True`；`online_page.load_artist(artist_id, artist_name)`。
   - `online_page.illust_downloaded` 回调改为 `self.local_page.refresh_all()`（已在，保持）。
3. `ui/image_viewer.py`：确认已通过 `detail.get("source")` 与传入 provider 工作；本地图库传入按作品来源取得的 provider 即可。
4. 冒烟：离屏实例化 `LocalGalleryWidget`（用临时 Config/Database/registry，插入两站作品及作者链接），断言来源筛选 `all/pixiv/atfbooru` 的卡片数量与画师筛选数量正确、卡片键为 `(source, illust_id)`。

- [ ] **Step 4: 运行测试**

Run: `python -m unittest tests.test_local_gallery_unified -v`
Expected: PASS；再运行离屏冒烟脚本确认界面无异常。

- [ ] **Step 5: 提交**

```bash
git add ui/local_gallery.py ui/main_window.py ui/image_viewer.py tests/test_local_gallery_unified.py
git commit -m "feat: unify local gallery across sources with source and author filters"
```

---

### Task 6: 本地查重页面、哈希扫描线程与删除/忽略流程

**Files:**
- Create: `ui/duplicate_review.py`
- Modify: `workers.py`（新增 `HashScanWorker`）
- Modify: `ui/sidebar.py`（新增“本地查重”导航项）
- Modify: `ui/main_window.py`（页面栈新增查重页）
- Modify: `ui/music_icons.py`（如无可用图标，新增简单 `duplicate` 图标或复用现有）
- Modify: `PixivDesktopApp.spec`（`hiddenimports` 追加 `"ui.duplicate_review"`）
- Create: `tests/test_duplicate_review_logic.py`

**Interfaces:**
- Consumes: `Database.get_pending_duplicate_groups`、`get_image_hashes`、`upsert_image_hash`、`add_duplicate_pair`、`ignore_duplicate_pair`、`image_utils.compute_image_hashes`/`HashIndex`、`library_service.delete_duplicate_image`。
- Produces:
  - `HashScanWorker(QThread)`：`progress = Signal(int,int,str)`、`finished_summary = Signal(dict)`、`failed = Signal(str)`；`__init__(self, db, config, force=False)`；`stop()`。
    扫描逻辑：取 `db.get_image_hashes(missing_only=True)` 的待算列表（需在 DB 增加 `get_images_missing_hashes() -> list[dict]` 返回 `source, illust_id, page_index, file_path`）；对每张调用 `compute_image_hashes`；`upsert_image_hash`；在已加载全部哈希的 `HashIndex` 中查询（排除自身、阈值来自 config `dedup_phash_threshold`），对命中 `db.add_duplicate_pair(..., reason="hash_similar", origin="scan")`；完成后 `finished_summary` 返回 `{"scanned": int, "failed": int, "pairs_added": int, "stopped": bool}`。
  - `DuplicateReviewWidget(QWidget)`：`library_changed = Signal()`、`status_changed = Signal(str)`、`progress_changed = Signal(int,int,str)`；`__init__(self, registry, db, config, parent=None)`；`refresh_groups()`、`start_scan()`、`stop_scan()`、`shutdown()`。

- [ ] **Step 1: 写失败测试（逻辑层，不依赖真实 GUI 显示）**

```python
# tests/test_duplicate_review_logic.py
import tempfile, unittest
from pathlib import Path
from PIL import Image
import numpy as np
from database import Database
from config import Config
import library_service as ls


class HashScanLogicTests(unittest.TestCase):
    def test_scan_creates_pairs_and_ignores(self):
        tmp = Path(tempfile.mkdtemp()); db = Database(tmp / "lib.db"); cfg = Config(tmp / "config.json")
        arr = np.zeros((160, 160, 3), dtype=np.uint8); arr[:80] = 220
        paths = []
        for i, (src, q) in enumerate([("pixiv", None), ("atfbooru", 70)]):
            p = tmp / f"{i}.{'png' if q is None else 'jpg'}"
            if q is None:
                Image.fromarray(arr).save(p)
            else:
                Image.fromarray(arr).save(p, "JPEG", quality=q)
            paths.append(p)
            db.upsert_illust({"source": src, "illust_id": i + 1, "artist_id": 1,
                              "artist_name": "A", "title": str(i), "width": 160, "height": 160}, [], source=src)
            db.upsert_image(i + 1, 0, str(p), "u", 160, 160, p.stat().st_size, source=src)
        missing = db.get_images_missing_hashes()
        self.assertEqual(len(missing), 2)
        ls.register_saved_image(db, "pixiv", 1, 0, str(paths[0]), cfg)
        res = ls.register_saved_image(db, "atfbooru", 2, 0, str(paths[1]), cfg)
        self.assertFalse(res["deleted"])
        groups = db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)
        pair_id = groups[0]["pair_ids"][0]
        db.ignore_duplicate_pair(pair_id)
        self.assertEqual(db.get_pending_duplicate_groups(), [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests.test_duplicate_review_logic -v`
Expected: FAIL（`get_images_missing_hashes` 等尚未实现）

- [ ] **Step 3: 实现**

1. `database.py` 增加 `get_images_missing_hashes()`：
```sql
SELECT i.source, i.illust_id, i.page_index, i.file_path
FROM images i
LEFT JOIN image_hashes h
  ON h.source=i.source AND h.illust_id=i.illust_id AND h.page_index=i.page_index
WHERE h.sha256 IS NULL
ORDER BY i.source, i.illust_id, i.page_index
```
2. `workers.py::HashScanWorker`：按 Interfaces 实现；扫描在 `run()` 中执行，每次 emit 进度（每张或每 10 张）；`stop()` 置标志；不使用 UI 组件。
3. `ui/duplicate_review.py`：
   - 顶部工具栏：标题/说明、`扫描相似图片` 按钮、阈值 `QSpinBox`（范围 2–20，读/写 config `dedup_phash_threshold`，变化时重新 `refresh_groups()` 过滤或重算 scan 候选——首版按阈值过滤显示现有 `pending` 组中 `distance <= 阈值` 的组即可，并提示新扫描采用新阈值）、`刷新` 按钮、进度条与状态标签。
   - 内容 `QScrollArea` 列表：若 `get_pending_duplicate_groups()` 返回空 → 空态提示“暂无待处理相似图片，点击「扫描相似图片」”。
   - 每个分组渲染为 `LiquidGlassPanel` 卡片：组头显示“新下载 · 相似度 3/64”或“本地扫描 · 相似度 5/64”，来源徽标、`artist_name`、`作品 #id`；组内按 `items` 横向排列缩略图（`QLabel` 用 `QPixmap(file_path).scaled(180,180, KeepAspectRatioByExpanding, Smooth)` 裁剪成方形，缺文件显示占位）；每张图下方按钮“保留此张”，点击后弹确认（`ui.dialogs.ask`）：“将删除以下 N 张图片及数据库记录，并记录以避免以后自动下载：…”；确认后对组内其他每张调用 `library_service.delete_duplicate_image(db, other.source, other.illust_id, other.page_index, kept_ref=ref, reason="hash_duplicate")`；最后 `refresh_groups()` + `library_changed.emit()`。组级按钮“全部保留/忽略”调用 `db.ignore_duplicate_pair(pid)` 对组内所有 pair 后刷新。
   - 扫描启动：`self._scan_worker = HashScanWorker(self.db, self.config)`；连接 signals；结束时 `refresh_groups()`、更新按钮状态；离开/关闭 `shutdown()` 调 `stop()`+`wait`。
   - 排序由 `get_pending_duplicate_groups()` 负责（`origin='download'` 优先 + `created_at DESC`）。
4. `ui/sidebar.py`：导航项顺序改为 `本地资料库(0)`、`在线探索(1)`、`本地查重(2)`、`自动下载(3)`；把 icon 名传给 `music_icon`（先在 `ui/music_icons.py` 检查可用名称；若没有重复图标可用 `search`/`tag` 或新增简单路径图标，确保返回有效 `QIcon`）。
5. `ui/main_window.py`：
   - `self.duplicate_page = DuplicateReviewWidget(self.registry, self.db, self.config)` 加入 `self.stack` 顺序 0/1/2/3。
   - `_switch_page(index)` 的标题/副标题/胶囊元组扩为 4 项：`("本地资料库", ...), ("在线探索", ...), ("本地查重", "扫描本地相似图片并处理重复"), ("自动下载", ...)`；chip 对应 `"本地归档", f"{source_name} 在线", "相似度查重", f"{source_name} 同步"`。
   - `online_page.illust_downloaded` 回调同时让 `duplicate_page.refresh_groups()`（新下载的相似项能出现在最前）；`download_page.library_updated` 也刷新查重页。
   - `_shutdown_workers()` 加入 `self.duplicate_page.shutdown()`；`closeEvent` 已遍历的页面列表加入 duplicate_page。
   - `_on_logged_in` 中 `self.stack.currentIndex() == 1` 仍指在线页（顺序保持）。
6. `PixivDesktopApp.spec` hiddenimports 追加 `"ui.duplicate_review"`。

- [ ] **Step 4: 运行测试与离屏冒烟**

Run: `python -m unittest tests.test_duplicate_review_logic -v`
Expected: PASS；离屏实例化 `DuplicateReviewWidget`（临时 DB + 两条相似记录 + pending pair），断言分组卡片生成、置顶组为 `origin=download`、点击忽略后列表为空。

- [ ] **Step 5: 提交**

```bash
git add ui/duplicate_review.py workers.py ui/sidebar.py ui/main_window.py ui/music_icons.py PixivDesktopApp.spec database.py tests/test_duplicate_review_logic.py
git commit -m "feat: add local duplicate review page with hash scan and suppression flow"
```

---

### Task 7: 设置界面、回归测试与文档

**Files:**
- Modify: `ui/settings_dialog.py`（增加“下载去重”选项）
- Modify: `README.md`（说明统一本地图库、本地查重、去重规则）
- Create: `tests/test_dedup_regression.py`

**Interfaces:**
- Consumes: `config.get/set`、`DEFAULT_CONFIG` 的 3 个新键、`library_service`/`database`。
- Produces: 设置项保存后立即生效（`config.get("auto_skip_exact_duplicates")` 被下载器读取；`dedup_phash_threshold` 被扫描/查重页读取）。

- [ ] **Step 1: 写失败/回归测试**

```python
# tests/test_dedup_regression.py
import tempfile, unittest
from pathlib import Path
from config import Config, DEFAULT_CONFIG


class ConfigRegressionTests(unittest.TestCase):
    def test_new_defaults(self):
        tmp = Path(tempfile.mkdtemp()); cfg = Config(tmp / "config.json")
        self.assertTrue(cfg.get("auto_skip_exact_duplicates"))
        self.assertEqual(cfg.get("dedup_phash_threshold"), 8)
        self.assertEqual(cfg.get("local_source_filter"), "all")
        cfg.set("auto_skip_exact_duplicates", False)
        self.assertFalse(Config(tmp / "config.json").get("auto_skip_exact_duplicates"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行确认当前失败（如果 Task 4 未加默认键）**

Run: `python -m unittest tests.test_dedup_regression -v`
Expected: 若缺键则 FAIL，补全后 PASS。

- [ ] **Step 3: 实现**

1. `ui/settings_dialog.py` 在常规设置区域加入复选框 `self.auto_skip_dupes_cb = QCheckBox("下载时自动跳过精确重复（同作品 ID / 已删除记录 / 字节完全一致）")`，初始值读 config，`_save()` 写回 `auto_skip_exact_duplicates`；提示文案说明“感知哈希相似永远不会自动跳过，只会在本地查重页提示”。
2. `README.md` 更新“本地资料库”“本地查重”“多站点”说明，明确去重策略与 hash 仅作候选；同步更新 `RELEASE_NOTES.md` 仅在发布版本时进行（本计划不强制发版）。
3. 全量回归运行：
   - `python -m compileall -q .`
   - `python -m unittest discover -s tests -v`
   - 离屏导入 `ui.main_window` 等模块。
   - 可选真实会话回归（使用临时配置副本）：ATFBooru 下载一张带 `pixiv_id` 的作品到已含该 Pixiv 作品的临时库 → 自动跳过并写抑制；下载无链接/相似图 → 正常保存且查重页置顶出现。

- [ ] **Step 4: 提交**

```bash
git add ui/settings_dialog.py README.md tests/test_dedup_regression.py
git commit -m "feat: add dedup settings and document unified library and review page"
```

---

## Self-Review

- **Spec coverage**：设计文档第 4 节数据模型 → Task 2；第 5 节 Provider 解析 → Task 3；第 6 节统一本地库 → Task 5；第 7 节下载去重/抑制 → Task 4；第 8 节查重页/哈希扫描 → Task 1 + Task 6；第 7.4/9 节设置 → Task 4 + Task 7；测试策略 → 各 Task 的测试。
- **硬规则检查**：Task 4 的 `register_saved_image` 只创建 `duplicate_pairs` 不跳过；只有精确链接/已删除抑制/SHA-256 完全一致才在 `precheck_exact_duplicate`/`register_saved_image` 里跳过；Task 6 删除需用户确认并写 `duplicate_suppressions`。
- **命名一致性**：`source/illust_id/page_index`、`work_links/artist_links/image_hashes/duplicate_pairs/duplicate_suppressions`、`auto_skip_exact_duplicates`、`dedup_phash_threshold`、`local_source_filter`、`HashScanWorker`、`DuplicateReviewWidget` 在各任务间保持一致。
