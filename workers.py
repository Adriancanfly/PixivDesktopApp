import os
import threading
from collections import deque
import time
from concurrent.futures import (
    FIRST_COMPLETED,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
from typing import List, Optional

from pathlib import Path
from PySide6.QtCore import QThread, Signal

import config as _cfg
from image_utils import HashIndex, compute_image_hashes
from providers.base import UnavailableIllustError


_BASE_COMPUTE_IMAGE_HASHES = compute_image_hashes


class HashScanWorker(QThread):
    """Compute missing local image hashes and create review-only candidates."""

    progress = Signal(int, int, str)
    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(self, db, config, use_processes=True, max_workers=None):
        super().__init__()
        self.db = db
        self.config = config
        self._stop_event = threading.Event()
        self._use_processes = bool(use_processes)
        self._max_workers = max_workers

    def stop(self):
        self._stop_event.set()

    def _config_value(self, key, default):
        if self.config is None:
            return default
        getter = getattr(self.config, "get", None)
        if callable(getter):
            return getter(key, default)
        if isinstance(self.config, dict):
            return self.config.get(key, default)
        return default

    @staticmethod
    def _ref(row):
        return {
            "source": row["source"],
            "illust_id": int(row["illust_id"]),
            "page_index": int(row["page_index"]),
        }

    def _process_worker_count(self, item_count):
        if self._max_workers is not None:
            limit = max(1, int(self._max_workers))
        else:
            limit = min(3, max(1, os.cpu_count() or 1))
        return max(1, min(limit, max(1, item_count)))

    def _iter_hash_results(self, items):
        """Yield hash results from a bounded process pool, with safe fallback.

        Only plain file paths are sent to child processes; ``Database`` and Qt
        objects stay in this worker thread.  If multiprocessing is unavailable
        (or the hash function is monkeypatched in tests), remaining items are
        hashed sequentially instead of failing the whole scan.
        """
        total = len(items)
        if total == 0:
            return

        use_pool = (
            self._use_processes
            and total > 0
            and compute_image_hashes is _BASE_COMPUTE_IMAGE_HASHES
        )
        if not use_pool:
            for index, item in enumerate(items):
                if self._stop_event.is_set():
                    return
                yield index, item, compute_image_hashes(item["file_path"])
            return

        worker_count = self._process_worker_count(total)
        executor = None
        pending = {}
        processed = set()
        next_index = 0
        try:
            executor = ProcessPoolExecutor(max_workers=worker_count)
            while next_index < total and len(pending) < worker_count:
                if self._stop_event.is_set():
                    break
                pending[
                    executor.submit(
                        compute_image_hashes, items[next_index]["file_path"]
                    )
                ] = next_index
                next_index += 1

            while pending and not self._stop_event.is_set():
                done, _ = wait(
                    tuple(pending.keys()),
                    timeout=0.1,
                    return_when=FIRST_COMPLETED,
                )
                if not done:
                    continue
                for future in done:
                    index = pending.pop(future)
                    item = items[index]
                    try:
                        data = future.result()
                    except Exception:
                        # A single broken pool worker should not abort a scan;
                        # recompute this item in the current process.
                        data = compute_image_hashes(item["file_path"])
                    if index in processed:
                        continue
                    processed.add(index)
                    yield index, item, data
                    while (
                        next_index < total
                        and len(pending) < worker_count
                        and not self._stop_event.is_set()
                    ):
                        pending[
                            executor.submit(
                                compute_image_hashes,
                                items[next_index]["file_path"],
                            )
                        ] = next_index
                        next_index += 1
        except Exception:
            # ProcessPoolExecutor can be unavailable in restricted or
            # misconfigured environments.  Fall through to sequential hashing.
            pass
        finally:
            if executor is not None:
                for future in pending:
                    future.cancel()
                try:
                    executor.shutdown(wait=True, cancel_futures=True)
                except Exception:
                    pass

        if self._stop_event.is_set():
            return
        for index, item in enumerate(items):
            if index in processed:
                continue
            if self._stop_event.is_set():
                return
            yield index, item, compute_image_hashes(item["file_path"])

    def run(self):
        scanned = 0
        failed = 0
        pairs_added = 0
        stopped = False
        try:
            items = self.db.get_images_missing_hashes()

            total = len(items)
            computed = []
            if total:
                mode = "多进程" if self._use_processes else "后台"
                self.progress.emit(
                    0, total, f"正在{mode}扫描相似图片（共 {total} 张）…"
                )
            completed = 0
            for _index, item, data in self._iter_hash_results(items):
                if self._stop_event.is_set():
                    stopped = True
                    break
                completed += 1
                label = (
                    f"扫描相似图片 {completed}/{total} "
                    f"({item['source']} #{item['illust_id']})"
                )
                self.progress.emit(completed, total, label)
                if not data:
                    failed += 1
                    continue

                self.db.upsert_image_hash(
                    item["source"], item["illust_id"], item["page_index"], data
                )
                scanned += 1
                computed.append((item, data))

            if self._stop_event.is_set():
                stopped = True

            try:
                threshold = int(self._config_value("dedup_phash_threshold", 8))
            except (TypeError, ValueError):
                threshold = 8
            threshold = max(0, threshold)
            if self._stop_event.is_set():
                stopped = True
                records = []
            else:
                records = [
                    record for record in self.db.get_image_hashes()
                    if record.get("phash")
                ]
            by_source = {}
            for record in records:
                by_source.setdefault(str(record["source"]), []).append(record)
            indexes = {
                source: HashIndex(source_records)
                for source, source_records in by_source.items()
            }
            seen_pairs = set()
            for item, data in computed:
                if self._stop_event.is_set():
                    stopped = True
                    break
                current = self._ref(item)
                current_source = str(current["source"])
                hits = []
                for source, index in indexes.items():
                    if source == current_source:
                        continue
                    hits.extend(index.query(
                        data["phash"],
                        data["aspect"],
                        threshold=threshold,
                    ))
                hits.sort(key=lambda hit: (hit[1], hit[2]))
                for record, distance, aspect_delta in hits:
                    if self._stop_event.is_set():
                        stopped = True
                        break
                    other = {
                        "source": record["source"],
                        "illust_id": int(record["illust_id"]),
                        "page_index": int(record["page_index"]),
                    }
                    if (
                        str(other["source"]) == current_source
                        or other == current
                    ):
                        continue
                    pair_key = tuple(sorted((
                        (
                            str(current["source"]),
                            int(current["illust_id"]),
                            int(current["page_index"]),
                        ),
                        (
                            str(other["source"]),
                            int(other["illust_id"]),
                            int(other["page_index"]),
                        ),
                    )))
                    if pair_key in seen_pairs:
                        continue
                    seen_pairs.add(pair_key)
                    self.db.add_duplicate_pair(
                        current,
                        other,
                        distance,
                        aspect_delta,
                        reason="hash_similar",
                        origin="scan",
                    )
                    pairs_added += 1
                if stopped:
                    break

            if not stopped and self._stop_event.is_set():
                stopped = True
            self.finished_summary.emit({
                "scanned": scanned,
                "failed": failed,
                "pairs_added": pairs_added,
                "stopped": stopped,
            })
        except Exception as exc:
            self.failed.emit(str(exc))


class PairRebuildWorker(QThread):
    """Rebuild cross-site pHash candidates without blocking the UI thread."""

    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(self, db, threshold):
        super().__init__()
        try:
            self.threshold = int(threshold)
        except (TypeError, ValueError):
            self.threshold = 8
        self.db = db
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        try:
            import library_service

            rebuilt = library_service.rebuild_scan_pairs(
                self.db,
                self.threshold,
                stop_check=self._stop_event.is_set,
            )
            self.finished_summary.emit({
                "rebuilt": rebuilt,
                "stopped": self._stop_event.is_set(),
            })
        except Exception as exc:
            self.failed.emit(str(exc))




def _remove_local_thumb_cache(illust_id: int):
    try:
        files = list(_cfg.LOCAL_THUMB_CACHE_DIR.glob(f"{int(illust_id)}_*.jpg"))
        files += list(_cfg.LOCAL_THUMB_CACHE_DIR.glob(f"*_{int(illust_id)}_*.jpg"))
        for f in files:
            try:
                f.unlink()
            except Exception:
                pass
    except Exception:
        pass


def _client_source(client) -> str:
    source = getattr(client, "source_id", None)
    if source:
        return str(source)
    inner = getattr(client, "client", None)
    source = getattr(inner, "source_id", None) if inner is not None else None
    return str(source) if source else "pixiv"


def _download_illust(
    client,
    *,
    illust,
    download_dir,
    db,
    skip_existing=True,
    write_sidecar_json=True,
    delay=0.2,
    stop_check=None,
    progress_cb=None,
):
    kwargs = {
        "illust": illust,
        "download_dir": download_dir,
        "db": db,
        "skip_existing": skip_existing,
        "write_sidecar_json": write_sidecar_json,
        "delay": delay,
        "stop_check": stop_check,
        "progress_cb": progress_cb,
    }
    if getattr(client, "auto_download_uses_api", False):
        kwargs["auto_download"] = True
    return client.download_illust_to_library(**kwargs)


def _resolve_auto_illust(client, illust_or_id):
    resolver = getattr(client, "resolve_auto_downloadable_illust", None)
    if resolver is not None:
        resolved = resolver(illust_or_id)
        if isinstance(resolved, tuple):
            return resolved
        return resolved, ("ok" if resolved else "unavailable")
    return client.resolve_downloadable_illust(illust_or_id)


def _fetch_auto_feed(
    client,
    *,
    mode,
    keyword="",
    ranking_mode="",
    search_sort="date_desc",
    artist_id=None,
    artist_name="",
    artist_account="",
    next_qs=None,
):
    auto_fetch = getattr(client, "fetch_auto_feed", None)
    if auto_fetch is not None:
        return auto_fetch(
            mode=mode,
            keyword=keyword,
            ranking_mode=ranking_mode,
            search_sort=search_sort,
            artist_id=artist_id,
            artist_name=artist_name,
            artist_account=artist_account,
            next_qs=next_qs,
        )
    return client.fetch_online_feed(
        mode=mode,
        keyword=keyword,
        ranking_mode=ranking_mode,
        search_sort=search_sort,
        artist_id=artist_id,
        artist_name=artist_name,
        artist_account=artist_account,
        next_qs=next_qs,
    )


def _get_artist_illusts(
    client,
    artist_id,
    *,
    max_pages=0,
    delay=0.35,
    stop_check=None,
    artist_name="",
    artist_account="",
):
    kwargs = {
        "max_pages": max_pages,
        "delay": delay,
        "stop_check": stop_check,
    }
    if getattr(client, "auto_download_uses_api", False):
        kwargs["artist_name"] = artist_name
        kwargs["artist_account"] = artist_account
    return client.get_artist_illusts(int(artist_id), **kwargs)


def _retry_missed_and_failed(
    client,
    db,
    config,
    source_mode: str,
    include_r18: bool,
    stop_check,
    log_msg,
    progress,
    illust_saved,
) -> dict:
    """Retry previously failed downloads and incomplete local artworks before main scan."""
    source = _client_source(client)
    failed_rows = db.get_failed_downloads(source_mode=source_mode, source=source)
    incomplete_ids = db.get_incomplete_local_illust_ids(source=source)

    seen = set()
    queue = []
    for r in failed_rows:
        iid = int(r["illust_id"])
        if iid not in seen:
            seen.add(iid)
            queue.append((iid, "failed"))
    for iid in incomplete_ids:
        iid = int(iid)
        if iid not in seen:
            seen.add(iid)
            queue.append((iid, "incomplete"))

    if not queue:
        return {"dl": 0, "sk": 0, "unavail": 0, "err": 0}

    download_dir = config.get("download_dir")
    write_sidecar = bool(config.get("write_sidecar_json", True))
    dl_delay = float(config.get("download_delay_sec", 0.25))

    log_msg.emit(
        f"🔍 检测到 {len(queue)} 件上次遗漏或失败的作品（失败记录 {len(failed_rows)} / 本地缺页 {len(incomplete_ids)}），开始补检…"
    )
    dl_total = 0
    sk_total = 0
    unavail_total = 0
    err_total = 0

    for idx, (iid, kind) in enumerate(queue, start=1):
        if stop_check():
            break
        progress.emit(idx, len(queue), f"补检遗漏/失败 {idx}/{len(queue)} (#{iid})")
        try:
            resolved, status = _resolve_auto_illust(client, iid)
        except UnavailableIllustError as e:
            unavail_total += 1
            db.clear_failed_download(iid, source=source)
            log_msg.emit(f"  ⊘ 跳过补下 #{iid}：{e}")
            continue
        except Exception as e:
            if getattr(e, "abort_auto_download", False):
                raise
            err_total += 1
            db.record_failed_download(
                iid, source_mode=source_mode, reason=str(e), source=source
            )
            continue

        if status == "unavailable" or not resolved:
            if status == "unavailable":
                unavail_total += 1
                db.clear_failed_download(iid, source=source)
                log_msg.emit(f"  ⊘ 跳过补下 #{iid}：作品已删除、私密或受限制")
            else:
                err_total += 1
                db.record_failed_download(
                    iid, source_mode=source_mode,
                    reason="校验失败（网络错误）", source=source,
                )
            continue

        if not include_r18 and int(resolved.get("x_restrict", 0) or 0) > 0:
            continue

        if source_mode == "bookmarks":
            resolved["is_bookmarked"] = True

        try:
            dl_cnt, sk_cnt = _download_illust(
                client,
                illust=resolved,
                download_dir=download_dir,
                db=db,
                skip_existing=True,
                write_sidecar_json=write_sidecar,
                delay=dl_delay,
                stop_check=stop_check,
            )
            db.clear_failed_download(iid, source=source)
            if source_mode == "bookmarks":
                db.set_illust_bookmarked(iid, True, source=source)
            dl_total += dl_cnt
            sk_total += sk_cnt
            if dl_cnt > 0:
                tag_label = "失败重试" if kind == "failed" else "遗漏补全"
                log_msg.emit(f"  ✓ [{tag_label}] #{iid} 《{resolved.get('title', '')}》 (+{dl_cnt} 张)")
                illust_saved.emit(iid)
        except UnavailableIllustError as e:
            unavail_total += 1
            db.clear_failed_download(iid, source=source)
            log_msg.emit(f"  ⊘ {e}")
        except Exception as e:
            if getattr(e, "abort_auto_download", False):
                raise
            err_total += 1
            db.record_failed_download(
                iid,
                source_mode=source_mode,
                title=resolved.get("title", ""),
                artist_id=int(resolved.get("artist_id", 0) or 0),
                artist_name=resolved.get("artist_name", ""),
                reason=str(e),
                source=source,
            )
            log_msg.emit(f"  ! 补检下载 #{iid} 仍失败: {e}")

    log_msg.emit(
        f"补检完成：补下 {dl_total} 张 | 跳过无效 {unavail_total} 件 | 仍失败 {err_total} 件"
    )
    return {"dl": dl_total, "sk": sk_total, "unavail": unavail_total, "err": err_total}


class LoginWorker(QThread):
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, client, refresh_token: str, proxy: str = ""):
        super().__init__()
        self.client = client
        self.refresh_token = refresh_token
        self.proxy = proxy

    def run(self):
        try:
            self.client.set_proxy(self.proxy)
            info = self.client.login_with_refresh_token(self.refresh_token)
            self.finished_ok.emit(info)
        except Exception as e:
            self.failed.emit(str(e))


class AutoDownloadFollowingWorker(QThread):
    log_msg = Signal(str)
    progress = Signal(int, int, str)  # current, total, label (percentage = current/total)
    illust_saved = Signal(int)
    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        client,
        db,
        config,
        include_private: bool = True,
        include_r18: bool = True,
        max_pages_per_artist: int = 0,
    ):
        super().__init__()
        self.client = client
        self.db = db
        self.config = config
        self._source = _client_source(client)
        self.include_private = include_private
        self.include_r18 = include_r18
        self.max_pages_per_artist = max_pages_per_artist
        self._stop_flag = False
        self._pq_lock = threading.Lock()
        self._priority_queue = deque()
        self._known_artist_ids = set()
        self._last_remote_artist_check = 0.0
        self._remote_artist_poll_sec = 120.0  # Check page 1 of following every 2 min

    def _poll_new_following_artists(self, req_delay: float):
        now = time.monotonic()
        if now - self._last_remote_artist_check < self._remote_artist_poll_sec:
            return
        self._last_remote_artist_check = now
        try:
            new_artists_page, _ = self.client.fetch_following_artists_page(restrict="public")
        except Exception as e:
            if getattr(e, "abort_auto_download", False):
                raise
            return
        fresh = [a for a in (new_artists_page or []) if a.get("artist_id") not in self._known_artist_ids]
        for a in fresh:
            aid = a["artist_id"]
            aname = a.get("name", "")
            self._known_artist_ids.add(aid)
            try:
                self.db.upsert_artist(
                    aid, aname, a.get("account", ""), is_followed=True,
                    source=self._source,
                )
                if self.db.is_artist_excluded_from_auto(aid, source=self._source):
                    self.log_msg.emit(
                        f"  ⊘ 检测到新关注画师 {aname} (ID: {aid})，但已设为排除自动下载，已跳过。"
                    )
                    continue
                illusts = _get_artist_illusts(
                    self.client,
                    aid,
                    max_pages=self.max_pages_per_artist,
                    delay=req_delay,
                    stop_check=self._is_stopped,
                    artist_name=aname,
                    artist_account=a.get("account", ""),
                )
                if illusts:
                    for il in reversed(illusts):
                        self.enqueue_priority(il)
                    self.log_msg.emit(
                        f"  ⚡ 检测到外部新关注画师：{aname} (ID: {aid})，已将 {len(illusts)} 件作品插队至队列最前面！"
                    )
            except Exception as e:
                if getattr(e, "abort_auto_download", False):
                    raise
                pass

    def enqueue_priority(self, illust: dict):
        with self._pq_lock:
            iid = illust.get("illust_id")
            self._priority_queue = deque(x for x in self._priority_queue if x.get("illust_id") != iid)
            self._priority_queue.appendleft(dict(illust))

    def _pop_priority(self):
        with self._pq_lock:
            return self._priority_queue.popleft() if self._priority_queue else None

    def _drain_priority_queue(self, download_dir, skip_existing, write_sidecar, dl_delay, counters):
        while not self._stop_flag:
            pil = self._pop_priority()
            if pil is None:
                break
            if not self.include_r18 and int(pil.get("x_restrict", 0) or 0) > 0:
                continue
            iid = pil["illust_id"]
            self.log_msg.emit(f"  ⚡ 优先插队下载：#{iid} 《{pil.get('title', '')}》")

            def _pprog(_iid, p_num, p_tot, done, total_b):
                if total_b > 0:
                    pct = int(done * 100 / total_b)
                    self.progress.emit(pct, 100, f"⚡ 插队下载 #{_iid} ({p_num}/{p_tot}) {pct}%")
                else:
                    self.progress.emit(p_num, max(1, p_tot), f"⚡ 插队下载 #{_iid} ({p_num}/{p_tot})")

            try:
                dl_cnt, sk_cnt = _download_illust(
                    self.client,
                    illust=pil,
                    download_dir=download_dir,
                    db=self.db,
                    skip_existing=skip_existing,
                    write_sidecar_json=write_sidecar,
                    delay=dl_delay,
                    stop_check=self._is_stopped,
                    progress_cb=_pprog,
                )
                self.db.clear_failed_download(iid, source=self._source)
                counters["dl"] += dl_cnt
                counters["sk"] += sk_cnt
                if dl_cnt > 0:
                    self.log_msg.emit(f"  ✓ ⚡ 插队完成 #{iid} ({dl_cnt} 张)")
                    self.illust_saved.emit(iid)
            except UnavailableIllustError as e:
                self.db.clear_failed_download(iid, source=self._source)
                self.log_msg.emit(f"  ⊘ ⚡ {e}")
            except Exception as e:
                if getattr(e, "abort_auto_download", False):
                    raise
                counters["err"] += 1
                self.db.record_failed_download(
                    iid,
                    source_mode="following",
                    title=pil.get("title", ""),
                    artist_id=int(pil.get("artist_id", 0) or 0),
                    artist_name=pil.get("artist_name", ""),
                    reason=str(e),
                    source=self._source,
                )
                self.log_msg.emit(f"  ! ⚡ 插队下载 #{iid} 失败: {e}")

    def stop(self):
        self._stop_flag = True

    def _is_stopped(self) -> bool:
        return self._stop_flag

    def run(self):
        try:
            download_dir = self.config.get("download_dir")
            skip_existing = bool(self.config.get("skip_existing", True))
            write_sidecar = bool(self.config.get("write_sidecar_json", True))
            req_delay = float(self.config.get("request_delay_sec", 0.4))
            dl_delay = float(self.config.get("download_delay_sec", 0.25))

            self.log_msg.emit("正在获取关注画师列表…")
            artists = self.client.get_all_following_artists(
                include_private=self.include_private, delay=req_delay
            )
            for a in artists:
                self._known_artist_ids.add(a["artist_id"])
                self.db.upsert_artist(
                    a["artist_id"], a["name"], a.get("account", ""), is_followed=True,
                    source=self._source,
                )
            self._last_remote_artist_check = time.monotonic()

            excluded_ids = self.db.get_excluded_auto_artist_ids(source=self._source)
            total_artists = len(artists)
            excl_note = f"（其中 {len(excluded_ids)} 位已设排除自动下载）" if excluded_ids else ""
            self.log_msg.emit(f"共找到 {total_artists} 位关注画师{excl_note}，开始扫描作品…")

            retry_stats = _retry_missed_and_failed(
                client=self.client,
                db=self.db,
                config=self.config,
                source_mode="following",
                include_r18=self.include_r18,
                stop_check=self._is_stopped,
                log_msg=self.log_msg,
                progress=self.progress,
                illust_saved=self.illust_saved,
            )
            total_downloaded = retry_stats["dl"]
            total_skipped = retry_stats["sk"]
            total_errors = retry_stats["err"]

            for idx, artist in enumerate(artists, start=1):
                if self._stop_flag:
                    self.log_msg.emit("用户已停止任务。")
                    break

                aid = artist["artist_id"]
                aname = artist["name"]
                if aid in excluded_ids or self.db.is_artist_excluded_from_auto(
                    aid, source=self._source
                ):
                    self.log_msg.emit(
                        f"[{idx}/{total_artists}] ⊘ 跳过已排除自动下载画师: {aname} (ID: {aid})"
                    )
                    continue
                self.progress.emit(idx, max(1, total_artists), f"画师 {idx}/{total_artists}: {aname}")
                self.log_msg.emit(f"[{idx}/{total_artists}] 扫描画师: {aname} (ID: {aid})")

                try:
                    illusts = _get_artist_illusts(
                        self.client,
                        aid,
                        max_pages=self.max_pages_per_artist,
                        delay=req_delay,
                        stop_check=self._is_stopped,
                        artist_name=aname,
                        artist_account=artist.get("account", ""),
                    )
                except Exception as e:
                    if getattr(e, "abort_auto_download", False):
                        raise
                    total_errors += 1
                    self.log_msg.emit(f"  ! 获取画师 {aname} 作品失败: {e}")
                    continue

                total_works = max(1, len(illusts))
                self.log_msg.emit(f"  发现 {len(illusts)} 个静态作品，开始下载并打标签…")
                for w_idx, il in enumerate(illusts, start=1):
                    if self._stop_flag:
                        break
                    self._poll_new_following_artists(req_delay)
                    c_box = {"dl": 0, "sk": 0, "err": 0}
                    self._drain_priority_queue(download_dir, skip_existing, write_sidecar, dl_delay, c_box)
                    total_downloaded += c_box["dl"]
                    total_skipped += c_box["sk"]
                    total_errors += c_box["err"]
                    if not self.include_r18 and il.get("x_restrict", 0) > 0:
                        continue

                    def _on_img_prog(iid, p_num, p_tot, done, total_b, _aname=aname, _wi=w_idx, _wt=total_works):
                        if total_b > 0:
                            pct = int(done * 100 / total_b)
                            self.progress.emit(
                                pct, 100, f"下载 #{iid} ({p_num}/{p_tot}) · {_aname} [{_wi}/{_wt}] {pct}%"
                            )
                        else:
                            self.progress.emit(
                                p_num, max(1, p_tot), f"下载 #{iid} ({p_num}/{p_tot}) · {_aname} [{_wi}/{_wt}]"
                            )

                    try:
                        dl_cnt, sk_cnt = _download_illust(
                            self.client,
                            illust=il,
                            download_dir=download_dir,
                            db=self.db,
                            skip_existing=skip_existing,
                            write_sidecar_json=write_sidecar,
                            delay=dl_delay,
                            stop_check=self._is_stopped,
                            progress_cb=_on_img_prog,
                        )
                        self.db.clear_failed_download(
                            il["illust_id"], source=self._source
                        )
                        total_downloaded += dl_cnt
                        total_skipped += sk_cnt
                        if dl_cnt > 0:
                            tag_names = "、".join(t["name"] for t in il.get("tags", [])[:5])
                            self.log_msg.emit(
                                f"  ✓ 已下载 #{il['illust_id']} 《{il['title']}》 ({dl_cnt} 张) 标签: {tag_names}"
                            )
                            self.illust_saved.emit(il["illust_id"])
                    except UnavailableIllustError as e:
                        self.db.clear_failed_download(
                            il["illust_id"], source=self._source
                        )
                        self.log_msg.emit(f"  ⊘ {e}")
                    except Exception as e:
                        if getattr(e, "abort_auto_download", False):
                            raise
                        total_errors += 1
                        self.db.record_failed_download(
                            il["illust_id"],
                            source_mode="following",
                            title=il.get("title", ""),
                            artist_id=int(il.get("artist_id", 0) or 0),
                            artist_name=il.get("artist_name", ""),
                            reason=str(e),
                            source=self._source,
                        )
                        self.log_msg.emit(f"  ! 下载 #{il['illust_id']} 失败: {e}")

            # Drain priority items enqueued while the last work/artist was being processed.
            tail_box = {"dl": 0, "sk": 0, "err": 0}
            self._drain_priority_queue(download_dir, skip_existing, write_sidecar, dl_delay, tail_box)
            total_downloaded += tail_box["dl"]
            total_skipped += tail_box["sk"]
            total_errors += tail_box["err"]

            self.finished_summary.emit(
                {
                    "artists": total_artists,
                    "downloaded": total_downloaded,
                    "skipped": total_skipped,
                    "errors": total_errors,
                    "stopped": self._stop_flag,
                }
            )
        except Exception as e:
            self.failed.emit(str(e))


class UpdateTagsWorker(QThread):
    progress = Signal(int, int, str)
    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(self, client, db, illust_ids: List[int], delay: float = 0.45, source=None):
        super().__init__()
        self.client = client
        self.db = db
        self.illust_ids = illust_ids
        self.delay = delay
        self.source = source or getattr(client, "source_id", "pixiv") or "pixiv"
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def run(self):
        try:
            total = len(self.illust_ids)
            updated_works = 0
            added_tags_total = 0
            errors = 0

            for idx, iid in enumerate(self.illust_ids, start=1):
                if self._stop_flag:
                    break
                self.progress.emit(idx, total, f"正在更新标签 {idx}/{total} (#{iid})")
                try:
                    detail = self.client.get_illust_detail(iid)
                    added, _removed = self.db.update_illust_stats(
                        illust_id=iid,
                        title=detail.get("title", ""),
                        total_bookmarks=detail.get("total_bookmarks", 0),
                        total_view=detail.get("total_view", 0),
                        x_restrict=detail.get("x_restrict", 0),
                        tags=detail.get("tags", []),
                        source=self.source,
                    )
                    if added:
                        updated_works += 1
                        added_tags_total += len(added)
                except Exception:
                    errors += 1
                if self.delay > 0 and idx < total:
                    time.sleep(self.delay)

            self.finished_summary.emit(
                {
                    "checked": total,
                    "updated_works": updated_works,
                    "added_tags": added_tags_total,
                    "errors": errors,
                    "stopped": self._stop_flag,
                }
            )
        except Exception as e:
            self.failed.emit(str(e))


class OnlineFeedWorker(QThread):
    finished_ok = Signal(list, object)  # illusts, next_qs
    failed = Signal(str)

    def __init__(
        self,
        client,
        mode: str = "follow",
        keyword: str = "",
        ranking_mode: str = "day",
        search_sort: str = "date_desc",
        artist_id: Optional[int] = None,
        artist_name: str = "",
        artist_account: str = "",
        next_qs: Optional[dict] = None,
    ):
        super().__init__()
        self.client = client
        self.mode = mode
        self.keyword = keyword
        self.ranking_mode = ranking_mode
        self.search_sort = search_sort
        self.artist_id = artist_id
        self.artist_name = artist_name
        self.artist_account = artist_account
        self.next_qs = next_qs

    def run(self):
        try:
            illusts, parsed_next = self.client.fetch_online_feed(
                mode=self.mode,
                keyword=self.keyword,
                ranking_mode=self.ranking_mode,
                search_sort=self.search_sort,
                artist_id=self.artist_id,
                artist_name=self.artist_name,
                artist_account=self.artist_account,
                next_qs=self.next_qs,
            )
            self.finished_ok.emit(illusts, parsed_next)
        except Exception as e:
            self.failed.emit(str(e))


class FollowingArtistsPageWorker(QThread):
    finished_ok = Signal(list, object)  # artists, next_qs
    failed = Signal(str)

    def __init__(self, provider, restrict: str = "public", next_qs: Optional[dict] = None):
        super().__init__()
        self.provider = provider
        self.restrict = restrict
        self.next_qs = next_qs

    def run(self):
        try:
            artists, parsed_next = self.provider.fetch_following_artists_page(
                restrict=self.restrict, next_qs=self.next_qs
            )
            self.finished_ok.emit(artists, parsed_next)
        except Exception as e:
            self.failed.emit(str(e))


class SingleDownloadWorker(QThread):
    progress = Signal(int, int, str)  # current, total, label
    finished_ok = Signal(int, int, int)  # illust_id, downloaded, skipped
    failed = Signal(str)

    def __init__(self, client, db, config, illust: dict):
        super().__init__()
        self.client = client
        self.db = db
        self.config = config
        self.illust = illust

    def run(self):
        try:
            def _prog(iid, p_num, p_tot, done, total_b):
                if total_b > 0:
                    pct = int(done * 100 / total_b)
                    self.progress.emit(pct, 100, f"下载 #{iid} ({p_num}/{p_tot}) {pct}%")
                else:
                    self.progress.emit(p_num, max(1, p_tot), f"下载 #{iid} ({p_num}/{p_tot})")

            dl, sk = self.client.download_illust_to_library(
                illust=self.illust,
                download_dir=self.config.get("download_dir"),
                db=self.db,
                skip_existing=bool(self.config.get("skip_existing", True)),
                write_sidecar_json=bool(self.config.get("write_sidecar_json", True)),
                delay=float(self.config.get("download_delay_sec", 0.2)),
                progress_cb=_prog,
            )
            self.finished_ok.emit(self.illust["illust_id"], dl, sk)
        except Exception as e:
            self.failed.emit(str(e))


class ThumbBatchWorker(QThread):
    thumb_ready = Signal(int, str)  # illust_id, local_path

    def __init__(self, client, items: List[dict], max_workers: int = 6):
        super().__init__()
        self.client = client
        self.items = items
        self.max_workers = max_workers
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def _fetch_one(self, item: dict):
        if self._stop_flag:
            return None
        iid = item["illust_id"]
        original_urls = item.get("original_urls") or []
        original = original_urls[0] if original_urls else ""
        candidates = (
            item.get("thumb_url"),
            item.get("large_url"),
            original,
        )
        seen = set()
        for url in candidates:
            url = str(url or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            try:
                path = self.client.download_thumbnail_to_cache(iid, url)
            except Exception:
                path = None
            if path:
                return (iid, str(path))
        return None

    def run(self):
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = [executor.submit(self._fetch_one, it) for it in self.items]
            for fut in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    res = fut.result()
                    if res:
                        self.thumb_ready.emit(res[0], res[1])
                except Exception:
                    pass


class AvatarBatchWorker(QThread):
    avatar_ready = Signal(int, str)  # artist_id, local_path

    def __init__(self, provider, artists: List[dict], max_workers: int = 6):
        super().__init__()
        self.provider = provider
        self.artists = artists
        self.max_workers = max_workers
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def _fetch_one(self, a: dict):
        if self._stop_flag:
            return None
        aid = a["artist_id"]
        url = a.get("avatar_url") or ""
        path = None
        if hasattr(self.provider, "fetch_artist_avatar_path"):
            path = self.provider.fetch_artist_avatar_path(aid, url)
        elif url:
            path = self.provider.download_avatar_to_cache(aid, url)
        return (aid, str(path)) if path else None

    def run(self):
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = [executor.submit(self._fetch_one, a) for a in self.artists]
            for fut in as_completed(futures):
                if self._stop_flag:
                    break
                try:
                    res = fut.result()
                    if res:
                        self.avatar_ready.emit(res[0], res[1])
                except Exception:
                    pass


class BookmarkToggleWorker(QThread):
    finished_ok = Signal(int, bool)  # illust_id, new_is_bookmarked
    failed = Signal(str)

    def __init__(self, provider, db, illust_id: int, target_state: bool):
        super().__init__()
        self.provider = provider
        self.db = db
        self.illust_id = illust_id
        self.target_state = target_state

    def run(self):
        try:
            if self.target_state:
                self.provider.add_bookmark(self.illust_id)
            else:
                self.provider.remove_bookmark(self.illust_id)
            source = getattr(self.provider, "source_id", "pixiv") or "pixiv"
            self.db.set_illust_bookmarked(self.illust_id, self.target_state, source=source)
            if self.target_state:
                detail = self.db.get_illust_detail(self.illust_id, source=source) or {}
                self.db.upsert_online_bookmark(
                    self.illust_id, detail.get("tags") or [], source=source
                )
            else:
                self.db.remove_online_bookmark(self.illust_id, source=source)
            self.finished_ok.emit(self.illust_id, self.target_state)
        except Exception as e:
            self.failed.emit(str(e))


class FollowArtistWorker(QThread):
    finished_ok = Signal(int, bool)  # artist_id, new_is_followed
    failed = Signal(str)

    def __init__(self, provider, db, artist_id: int, target_state: bool):
        super().__init__()
        self.provider = provider
        self.db = db
        self.artist_id = artist_id
        self.target_state = target_state

    def run(self):
        try:
            if self.target_state:
                self.provider.follow_artist(self.artist_id)
            else:
                self.provider.unfollow_artist(self.artist_id)
            source = getattr(self.provider, "source_id", "pixiv") or "pixiv"
            self.db.set_artist_followed(self.artist_id, self.target_state, source=source)
            self.finished_ok.emit(self.artist_id, self.target_state)
        except Exception as e:
            self.failed.emit(str(e))


class OnlinePreviewWorker(QThread):
    finished_ok = Signal(int, int, str)  # illust_id, page_index, local_path
    failed = Signal(int, int, str)

    def __init__(self, provider, illust_id: int, page_index: int, url: str):
        super().__init__()
        self.provider = provider
        self.illust_id = illust_id
        self.page_index = page_index
        self.url = url

    def run(self):
        path = self.provider.download_preview_to_cache(
            self.illust_id, self.page_index, self.url
        )
        if path:
            self.finished_ok.emit(self.illust_id, self.page_index, str(path))
        else:
            self.failed.emit(self.illust_id, self.page_index, "图片加载失败，请重试")


class ArtistAvatarWorker(QThread):
    avatar_ready = Signal(int, str)  # artist_id, local_path

    def __init__(self, provider, artist_id: int, fallback_url: str = ""):
        super().__init__()
        self.provider = provider
        self.artist_id = artist_id
        self.fallback_url = fallback_url

    def run(self):
        try:
            path = self.provider.fetch_artist_avatar_path(self.artist_id, self.fallback_url)
            if path:
                self.avatar_ready.emit(self.artist_id, str(path))
        except Exception:
            pass


class SyncOnlineBookmarksWorker(QThread):
    progress = Signal(int, int, str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, provider, db, full: bool = False, delay: float = 0.35):
        super().__init__()
        self.provider = provider
        self.db = db
        self.full = full
        self.delay = delay

    def run(self):
        try:
            summary = self.provider.sync_online_bookmarks_incremental(
                db=self.db,
                full=self.full,
                delay=self.delay,
                progress_cb=lambda p, a, m: self.progress.emit(p, a, m),
            )
            self.finished_ok.emit(summary)
        except Exception as e:
            self.failed.emit(str(e))


class AutoDownloadBookmarksWorker(QThread):
    log_msg = Signal(str)
    progress = Signal(int, int, str)
    illust_saved = Signal(int)
    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(self, client, db, config, include_r18: bool = True, max_pages: int = 0):
        super().__init__()
        self.client = client
        self.db = db
        self.config = config
        self._source = _client_source(client)
        self.include_r18 = include_r18
        self.max_pages = max_pages
        self._stop_flag = False
        self._pq_lock = threading.Lock()
        self._priority_queue = deque()
        self._known_bookmark_ids = set()
        self._last_remote_bm_check = 0.0
        self._remote_bm_poll_sec = 60.0  # Check page 1 of online bookmarks every 60s

    def _poll_new_remote_bookmarks(self):
        now = time.monotonic()
        if now - self._last_remote_bm_check < self._remote_bm_poll_sec:
            return
        self._last_remote_bm_check = now
        try:
            page1, _ = _fetch_auto_feed(self.client, mode="bookmarks", next_qs=None)
        except Exception as e:
            if getattr(e, "abort_auto_download", False):
                raise
            return
        fresh = [il for il in (page1 or []) if int(il["illust_id"]) not in self._known_bookmark_ids]
        if not fresh:
            return
        try:
            self.db.upsert_online_bookmarks_batch(fresh, source=self._source)
        except Exception:
            pass
        for il in reversed(fresh):
            iid = int(il["illust_id"])
            self._known_bookmark_ids.add(iid)
            self.enqueue_priority(il)
            self.log_msg.emit(
                f"  ⚡ 检测到外部新收藏：#{iid} 《{il.get('title', '')}》，已插队至队列最前面！"
            )

    def enqueue_priority(self, illust: dict):
        with self._pq_lock:
            iid = illust.get("illust_id")
            self._priority_queue = deque(x for x in self._priority_queue if x.get("illust_id") != iid)
            self._priority_queue.appendleft(dict(illust))

    def _pop_priority(self):
        with self._pq_lock:
            return self._priority_queue.popleft() if self._priority_queue else None

    def _drain_priority_queue(self, download_dir, skip_existing, write_sidecar, dl_delay, counters):
        while not self._stop_flag:
            pil = self._pop_priority()
            if pil is None:
                break
            if not self.include_r18 and int(pil.get("x_restrict", 0) or 0) > 0:
                continue
            iid = pil["illust_id"]
            pil["is_bookmarked"] = True
            self.log_msg.emit(f"  ⚡ 优先插队下载新收藏：#{iid} 《{pil.get('title', '')}》")

            def _pprog(_iid, p_num, p_tot, done, total_b):
                if total_b > 0:
                    pct = int(done * 100 / total_b)
                    self.progress.emit(pct, 100, f"⚡ 插队下载 #{_iid} ({p_num}/{p_tot}) {pct}%")
                else:
                    self.progress.emit(p_num, max(1, p_tot), f"⚡ 插队下载 #{_iid} ({p_num}/{p_tot})")

            try:
                dl, sk = _download_illust(
                    self.client,
                    illust=pil,
                    download_dir=download_dir,
                    db=self.db,
                    skip_existing=skip_existing,
                    write_sidecar_json=write_sidecar,
                    delay=dl_delay,
                    stop_check=lambda: self._stop_flag,
                    progress_cb=_pprog,
                )
                self.db.set_illust_bookmarked(iid, True, source=self._source)
                self.db.clear_failed_download(iid, source=self._source)
                counters["dl"] += dl
                counters["sk"] += sk
                if dl > 0:
                    self.log_msg.emit(f"  ✓ ⚡ 新收藏插队完成 #{iid} ({dl} 张)")
                    self.illust_saved.emit(iid)
            except UnavailableIllustError as e:
                self.db.clear_failed_download(iid, source=self._source)
                self.log_msg.emit(f"  ⊘ ⚡ {e}")
            except Exception as e:
                if getattr(e, "abort_auto_download", False):
                    raise
                counters["err"] += 1
                self.db.record_failed_download(
                    iid,
                    source_mode="bookmarks",
                    title=pil.get("title", ""),
                    artist_id=int(pil.get("artist_id", 0) or 0),
                    artist_name=pil.get("artist_name", ""),
                    reason=str(e),
                    source=self._source,
                )
                self.log_msg.emit(f"  ! ⚡ 插队下载 #{iid} 失败: {e}")

    def stop(self):
        self._stop_flag = True

    def run(self):
        try:
            download_dir = self.config.get("download_dir")
            skip_existing = bool(self.config.get("skip_existing", True))
            write_sidecar = bool(self.config.get("write_sidecar_json", True))
            req_delay = float(self.config.get("request_delay_sec", 0.4))
            dl_delay = float(self.config.get("download_delay_sec", 0.5))

            self.log_msg.emit("开始扫描线上「我的收藏」列表（下载期间每 60 秒自动检测外部新收藏并插队）…")
            try:
                self._known_bookmark_ids = set(
                    self.db.get_online_bookmark_ids(source=self._source)
                )
            except Exception:
                self._known_bookmark_ids = set()
            self._last_remote_bm_check = time.monotonic()
            retry_stats = _retry_missed_and_failed(
                client=self.client,
                db=self.db,
                config=self.config,
                source_mode="bookmarks",
                include_r18=self.include_r18,
                stop_check=lambda: self._stop_flag,
                log_msg=self.log_msg,
                progress=self.progress,
                illust_saved=self.illust_saved,
            )
            next_qs = None
            page = 0
            total_dl = retry_stats["dl"]
            total_sk = retry_stats["sk"]
            total_err = retry_stats["err"]
            total_works = 0

            while True:
                if self._stop_flag:
                    break
                if self.max_pages > 0 and page >= self.max_pages:
                    self.log_msg.emit(f"已达到最大翻页限制（{self.max_pages} 页），停止扫描。")
                    break

                illusts, next_qs = _fetch_auto_feed(
                    self.client, mode="bookmarks", next_qs=next_qs
                )
                page += 1
                if not illusts:
                    break

                # Sync tags into online_bookmarks cache at zero extra API cost
                try:
                    self.db.upsert_online_bookmarks_batch(
                        illusts, source=self._source
                    )
                except Exception:
                    pass

                self.log_msg.emit(f"第 {page} 页：获取到 {len(illusts)} 件收藏作品")
                for _il in illusts:
                    self._known_bookmark_ids.add(int(_il["illust_id"]))
                for idx, il in enumerate(illusts, 1):
                    if self._stop_flag:
                        break
                    self._poll_new_remote_bookmarks()
                    c_box = {"dl": 0, "sk": 0, "err": 0}
                    self._drain_priority_queue(download_dir, skip_existing, write_sidecar, dl_delay, c_box)
                    total_dl += c_box["dl"]
                    total_sk += c_box["sk"]
                    total_err += c_box["err"]
                    if not self.include_r18 and int(il.get("x_restrict", 0) or 0) > 0:
                        continue
                    iid = il["illust_id"]
                    total_works += 1

                    def _img_prog(_iid, p_num, p_tot, done, total_b):
                        if total_b > 0:
                            pct = int(done * 100 / total_b)
                            self.progress.emit(
                                pct, 100, f"收藏下载 #{_iid} ({p_num}/{p_tot}) {pct}%"
                            )
                        else:
                            self.progress.emit(idx, len(illusts), f"收藏下载 #{_iid} ({p_num}/{p_tot})")

                    try:
                        il["is_bookmarked"] = True
                        dl, sk = _download_illust(
                            self.client,
                            illust=il,
                            download_dir=download_dir,
                            db=self.db,
                            skip_existing=skip_existing,
                            write_sidecar_json=write_sidecar,
                            delay=dl_delay,
                            stop_check=lambda: self._stop_flag,
                            progress_cb=_img_prog,
                        )
                        self.db.set_illust_bookmarked(iid, True, source=self._source)
                        self.db.clear_failed_download(iid, source=self._source)
                        total_dl += dl
                        total_sk += sk
                        if dl > 0:
                            self.log_msg.emit(f"  ✓ #{iid} {il.get('title', '')}（新下载 {dl} 张）")
                            self.illust_saved.emit(iid)
                    except UnavailableIllustError as e:
                        self.db.clear_failed_download(iid, source=self._source)
                        self.log_msg.emit(f"  ⊘ {e}")
                    except Exception as e:
                        if getattr(e, "abort_auto_download", False):
                            raise
                        total_err += 1
                        self.db.record_failed_download(
                            iid,
                            source_mode="bookmarks",
                            title=il.get("title", ""),
                            artist_id=int(il.get("artist_id", 0) or 0),
                            artist_name=il.get("artist_name", ""),
                            reason=str(e),
                            source=self._source,
                        )
                        self.log_msg.emit(f"  ✗ #{iid} 下载失败：{e}")

                if not next_qs:
                    break
                if req_delay > 0 and not self._stop_flag:
                    time.sleep(req_delay)

            # Drain priority items enqueued while the last bookmark was being processed.
            tail_box = {"dl": 0, "sk": 0, "err": 0}
            self._drain_priority_queue(download_dir, skip_existing, write_sidecar, dl_delay, tail_box)
            total_dl += tail_box["dl"]
            total_sk += tail_box["sk"]
            total_err += tail_box["err"]

            self.finished_summary.emit(
                {
                    "mode": "bookmarks",
                    "artists": 0,
                    "works": total_works,
                    "downloaded": total_dl,
                    "skipped": total_sk,
                    "errors": total_err,
                    "stopped": self._stop_flag,
                }
            )
        except Exception as e:
            self.failed.emit(str(e))


class RepairPlaceholdersWorker(QThread):
    """Scan local library for Pixiv placeholder images, re-download real works, or delete dead ones."""

    log_msg = Signal(str)
    progress = Signal(int, int, str)
    illust_saved = Signal(int)
    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(self, client, db, config, delay: float = 0.4):
        super().__init__()
        self.client = client
        self.db = db
        self.config = config
        self.delay = delay
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def run(self):
        try:
            download_dir = self.config.get("download_dir")
            write_sidecar = bool(self.config.get("write_sidecar_json", True))
            dl_delay = float(self.config.get("download_delay_sec", 0.25))

            self.log_msg.emit("开始扫描本地图库中的占位图 / 损坏记录…")
            suspects = self.db.get_suspect_placeholder_illusts()
            total = len(suspects)
            if total == 0:
                self.log_msg.emit("✓ 未发现疑似占位图或异常记录，本地图库非常干净！")
                self.finished_summary.emit({
                    "mode": "repair",
                    "checked": 0,
                    "repaired": 0,
                    "deleted": 0,
                    "skipped": 0,
                    "errors": 0,
                    "stopped": False,
                })
                return

            self.log_msg.emit(f"共找到 {total} 件疑似占位图 / 异常作品，开始逐个向 Pixiv 校验（含网页端兜底）…")
            repaired = 0
            deleted = 0
            skipped = 0
            errors = 0

            for idx, item in enumerate(suspects, start=1):
                if self._stop_flag:
                    self.log_msg.emit("用户已停止修复任务。")
                    break
                iid = int(item["illust_id"])
                confirmed_url = bool(item.get("confirmed_url", False))
                was_bookmarked = bool(item.get("is_bookmarked", False))
                self.progress.emit(idx, total, f"校验修复 {idx}/{total} (#{iid})")

                resolved, status = self.client.resolve_downloadable_illust(iid)

                if status == "ok" and resolved:
                    # Delete old placeholder files & thumb cache before re-downloading real artwork
                    for old_fp in item.get("paths") or []:
                        try:
                            p_old = Path(old_fp)
                            if p_old.exists():
                                p_old.unlink()
                        except Exception:
                            pass
                    _remove_local_thumb_cache(iid)

                    if was_bookmarked:
                        resolved["is_bookmarked"] = True

                    try:
                        dl_cnt, _sk = self.client.download_illust_to_library(
                            illust=resolved,
                            download_dir=download_dir,
                            db=self.db,
                            skip_existing=False,
                            write_sidecar_json=write_sidecar,
                            delay=dl_delay,
                            stop_check=lambda: self._stop_flag,
                        )
                        if was_bookmarked:
                            self.db.set_illust_bookmarked(iid, True)
                        self.db.clear_failed_download(iid)
                        if dl_cnt > 0:
                            repaired += 1
                            self.log_msg.emit(
                                f"  ✓ 已重新下载真实图片 #{iid} 《{resolved.get('title', '')}》 ({dl_cnt} 张)"
                            )
                            self.illust_saved.emit(iid)
                        else:
                            skipped += 1
                    except UnavailableIllustError as e:
                        if confirmed_url:
                            _remove_local_thumb_cache(iid)
                            self.db.delete_illust(iid, delete_files=True)
                            self.db.clear_failed_download(iid)
                            deleted += 1
                            self.log_msg.emit(f"  🗑 已删除占位图 #{iid}（{e}）")
                        else:
                            skipped += 1
                            self.log_msg.emit(f"  ⊘ 跳过 #{iid}（{e}）")
                    except Exception as e:
                        errors += 1
                        self.log_msg.emit(f"  ! 修复 #{iid} 下载失败（保留原文件）：{e}")

                elif status == "unavailable":
                    if confirmed_url or not item.get("paths"):
                        _remove_local_thumb_cache(iid)
                        self.db.delete_illust(iid, delete_files=True)
                        self.db.clear_failed_download(iid)
                        deleted += 1
                        self.log_msg.emit(f"  🗑 已删除不存在/受限占位图 #{iid}（{item.get('reason', '')}）")
                    else:
                        skipped += 1
                        self.log_msg.emit(f"  ⊘ 疑似无效 #{iid} 但非官方占位图 URL，安全起见已跳过未删")
                else:
                    errors += 1
                    self.log_msg.emit(f"  ⚠ #{iid} 校验失败（网络错误），保留原文件")

                if self.delay > 0 and idx < total and not self._stop_flag:
                    time.sleep(self.delay)

            self.finished_summary.emit({
                "mode": "repair",
                "checked": total,
                "repaired": repaired,
                "deleted": deleted,
                "skipped": skipped,
                "errors": errors,
                "stopped": self._stop_flag,
            })
        except Exception as e:
            self.failed.emit(str(e))


class DownloadArtistAllWorker(QThread):
    """Download all static artworks for a single artist (manual trigger, ignores auto-download exclusion)."""

    progress = Signal(int, int, str)  # current, total, label
    illust_saved = Signal(int)
    finished_summary = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        client,
        db,
        config,
        artist_id: int,
        artist_name: str = "",
        include_r18: bool = True,
        artist_account: str = "",
    ):
        super().__init__()
        self.client = client
        self.db = db
        self.config = config
        self._source = _client_source(client)
        self.artist_id = int(artist_id)
        self.artist_name = artist_name or f"画师 {artist_id}"
        self.artist_account = artist_account or ""
        self.include_r18 = bool(include_r18)
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def _is_stopped(self) -> bool:
        return self._stop_flag

    def run(self):
        try:
            download_dir = self.config.get("download_dir")
            skip_existing = bool(self.config.get("skip_existing", True))
            write_sidecar = bool(self.config.get("write_sidecar_json", True))
            req_delay = float(self.config.get("request_delay_sec", 0.4))
            dl_delay = float(self.config.get("download_delay_sec", 0.25))

            self.progress.emit(0, 1, f"正在扫描画师 {self.artist_name} 的全部作品列表…")
            illusts = _get_artist_illusts(
                self.client,
                self.artist_id,
                max_pages=0,
                delay=req_delay,
                stop_check=self._is_stopped,
                artist_name=self.artist_name,
                artist_account=self.artist_account,
            )
            total = len(illusts)
            if total == 0:
                self.finished_summary.emit({
                    "artist_id": self.artist_id,
                    "artist_name": self.artist_name,
                    "total_works": 0,
                    "downloaded": 0,
                    "skipped": 0,
                    "unavailable": 0,
                    "errors": 0,
                    "stopped": self._stop_flag,
                })
                return

            dl_total = 0
            sk_total = 0
            unavail_total = 0
            err_total = 0

            for idx, il in enumerate(illusts, start=1):
                if self._stop_flag:
                    break
                if not self.include_r18 and int(il.get("x_restrict", 0) or 0) > 0:
                    sk_total += 1
                    continue
                iid = int(il["illust_id"])
                self.progress.emit(idx, total, f"下载画师作品 {idx}/{total} (#{iid})")
                try:
                    dl_cnt, sk_cnt = _download_illust(
                        self.client,
                        illust=il,
                        download_dir=download_dir,
                        db=self.db,
                        skip_existing=skip_existing,
                        write_sidecar_json=write_sidecar,
                        delay=dl_delay,
                        stop_check=self._is_stopped,
                    )
                    self.db.clear_failed_download(iid, source=self._source)
                    dl_total += dl_cnt
                    sk_total += sk_cnt
                    if dl_cnt > 0:
                        self.illust_saved.emit(iid)
                except UnavailableIllustError:
                    unavail_total += 1
                    self.db.clear_failed_download(iid, source=self._source)
                except Exception as e:
                    if getattr(e, "abort_auto_download", False):
                        raise
                    err_total += 1
                    self.db.record_failed_download(
                        iid,
                        source_mode="manual_artist",
                        title=il.get("title", ""),
                        artist_id=self.artist_id,
                        artist_name=il.get("artist_name", "") or self.artist_name,
                        reason=str(e),
                        source=self._source,
                    )

            self.finished_summary.emit({
                "artist_id": self.artist_id,
                "artist_name": self.artist_name,
                "total_works": total,
                "downloaded": dl_total,
                "skipped": sk_total,
                "unavailable": unavail_total,
                "errors": err_total,
                "stopped": self._stop_flag,
            })
        except Exception as e:
            self.failed.emit(str(e))
