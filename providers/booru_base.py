import json
import re
import time
import zlib
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests
from PIL import Image

import config as _cfg
import library_service
from providers.base import (
    BaseSourceProvider, FeedMode, ProviderError, UnavailableIllustError,
)
from source_accounts import SourceAccountConfig


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif"}
NON_IMAGE_EXTS = {".mp4", ".webm", ".zip", ".swf", ".mp3", ".wav", ".flv"}


def sanitize_filename(name: str, max_len: int = 60) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return cleaned[:max_len] if cleaned else "unknown"


class BooruProviderBase(BaseSourceProvider):
    """Shared HTTP / cookie / cache / library persistence for booru sites.

    Subclasses (Danbooru-family, Gelbooru, Moebooru/Yande.re) only need to
    implement ``fetch_online_feed``, ``get_illust_detail`` and the
    site-specific access/login pieces; downloading, DB persistence and media
    caching are handled here with source-scoped paths and identifiers.
    """

    supports_anonymous_browse = True
    supports_bookmarks = False
    supports_follow = False
    supports_following_list = False
    supports_bookmark_tag_sync = False
    supports_auto_download = False
    supports_placeholder_repair = False
    supports_artist_page = True
    supports_tag_update = False

    def __init__(self, proxy: str = "", config=None):
        self._config = config
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })
        self._proxy = proxy or ""
        self._apply_proxy()
        self._account = SourceAccountConfig(config, self.source_id) if config is not None else None
        self._user_name = ""
        self._logged_in = False
        self._artist_tags: Dict[int, str] = {}
        self._load_account()

    # ------------------------------------------------------------ proxy / account
    def _apply_proxy(self):
        proxy = (self._proxy or "").strip()
        self._session.proxies = {"http": proxy, "https": proxy} if proxy else {}

    def set_proxy(self, proxy: str) -> None:
        self._proxy = proxy or ""
        self._apply_proxy()

    def _load_account(self):
        if self._account is None:
            return
        try:
            cookies = self._account.get("cookies", []) or []
            self._apply_cookies(cookies)
            self._user_name = (self._account.get("user_name", "") or "").strip()
            self._logged_in = bool(self._account.get("logged_in", False))
        except Exception:
            pass

    def _apply_cookies(self, cookies):
        for c in cookies or []:
            try:
                self._session.cookies.set(
                    c.get("name", ""), c.get("value", ""),
                    domain=c.get("domain") or None, path=c.get("path") or "/",
                )
            except Exception:
                continue

    def export_cookies(self) -> List[dict]:
        out = []
        for c in self._session.cookies:
            out.append({
                "name": c.name, "value": c.value, "domain": c.domain,
                "path": c.path or "/", "expires": c.expires,
            })
        return out

    def persist_cookies(self, auto_save: bool = True):
        if self._account is None:
            return
        try:
            self._account.set("cookies", self.export_cookies(), auto_save=auto_save)
        except Exception:
            pass

    def apply_account_info(self, info: dict) -> None:
        info = info or {}
        if info.get("cookies"):
            self._apply_cookies(info.get("cookies"))
        if info.get("user_name"):
            self._user_name = str(info.get("user_name"))
        if "logged_in" in info:
            self._logged_in = bool(info.get("logged_in"))
        elif info.get("user_name"):
            self._logged_in = True

    @property
    def is_logged_in(self) -> bool:
        return bool(self._logged_in and self._user_name)

    # ------------------------------------------------------------ HTTP helpers
    def _ensure_access(self):
        """Hook for sites with anti-bot gates; default no-op."""
        return None

    def _maybe_recover_response(self, resp, url, params=None):
        """Hook to detect an unexpected verification page; default passthrough."""
        return resp

    def _get(self, url: str, params=None, timeout: int = 30):
        self._ensure_access()
        resp = self._session.get(url, params=params, timeout=timeout)
        recovered = self._maybe_recover_response(resp, url, params)
        return recovered

    def _get_json(self, path: str, params=None, timeout: int = 30):
        url = path if path.startswith("http") else f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"
        resp = self._get(url, params=params, timeout=timeout)
        if resp.status_code == 401:
            raise ProviderError(f"{self.display_name} 需要登录后访问（HTTP 401）")
        if resp.status_code == 404:
            raise UnavailableIllustError("作品不存在或已被删除（HTTP 404）")
        if resp.status_code != 200:
            raise ProviderError(f"{self.display_name} 请求失败：HTTP {resp.status_code}")
        try:
            return resp.json()
        except Exception as e:
            raise ProviderError(f"{self.display_name} 返回了非 JSON 内容：{e}")

    def download_image_bytes(self, url: str, timeout: int = 30, retries: int = 4,
                             progress_cb=None) -> bytes:
        last_err = None
        for attempt in range(max(1, retries)):
            try:
                self._ensure_access()
                resp = self._session.get(
                    url, stream=True, timeout=timeout,
                    headers={"Referer": self.base_url.rstrip("/") + "/"},
                )
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype:
                    self._maybe_recover_response(resp, url, None)
                    resp.close()
                    if attempt >= 1:
                        raise ProviderError("站点返回了验证页面而非图片")
                    continue
                if resp.status_code != 200:
                    code = resp.status_code
                    resp.close()
                    raise ProviderError(f"图片下载失败：HTTP {code}")
                total = int(resp.headers.get("Content-Length") or 0)
                buf = bytearray()
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        buf.extend(chunk)
                        if progress_cb:
                            try:
                                progress_cb(len(buf), total)
                            except Exception:
                                pass
                resp.close()
                if not buf:
                    raise ProviderError("图片内容为空")
                return bytes(buf)
            except Exception as e:
                last_err = e
                if attempt + 1 < retries:
                    time.sleep(0.8 * (attempt + 1))
        raise ProviderError(f"图片下载失败：{last_err}")

    # ------------------------------------------------------------ media caches
    def get_preview_url(self, illust: dict, page_index: int) -> str:
        return illust.get("large_url") or super().get_preview_url(illust, page_index)

    def get_cached_thumb_path(self, illust_id: int) -> Optional[Path]:
        for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            p = _cfg.THUMB_CACHE_DIR / f"{self.source_id}_{int(illust_id)}{ext}"
            if p.exists() and p.stat().st_size > 0:
                return p
        return None

    def download_thumbnail_to_cache(self, illust_id: int, url: str) -> Optional[Path]:
        if not url:
            return None
        cached = self.get_cached_thumb_path(illust_id)
        if cached:
            return cached
        ext = Path(urlparse(url).path).suffix or ".jpg"
        cache_path = _cfg.THUMB_CACHE_DIR / f"{self.source_id}_{int(illust_id)}{ext}"
        try:
            data = self.download_image_bytes(url, timeout=15, retries=2)
            cache_path.write_bytes(data)
            return cache_path
        except Exception:
            return None

    # ------------------------------------------------------------ artist helpers
    @staticmethod
    def artist_id_for_tag(tag: str) -> int:
        tag = (tag or "").strip().lower()
        if not tag:
            return 0
        return (zlib.crc32(tag.encode("utf-8")) & 0x7FFFFFFF) or 1

    def remember_artist(self, tag: str) -> int:
        tag = (tag or "").strip().lower()
        aid = self.artist_id_for_tag(tag)
        if aid and tag:
            self._artist_tags[aid] = tag
        return aid

    def register_artist(self, artist_id: int, artist_name: str = "", artist_account: str = ""):
        tag = (artist_account or "").strip().lower().replace(" ", "_")
        if not tag and artist_name:
            tag = artist_name.strip().lower().replace(" ", "_")
        if tag and int(artist_id or 0):
            self._artist_tags[int(artist_id)] = tag

    def resolve_artist_tag(self, artist_id, artist_name: str = "") -> str:
        tag = self._artist_tags.get(int(artist_id or 0), "")
        if not tag and artist_name:
            tag = artist_name.strip().lower().replace(" ", "_")
        return tag

    def work_url(self, illust_id: int) -> str:
        return f"{self.base_url.rstrip('/')}/posts/{int(illust_id)}"

    def artist_url(self, artist_id: int) -> str:
        tag = self._artist_tags.get(int(artist_id or 0), "")
        if not tag:
            return ""
        return f"{self.base_url.rstrip('/')}/posts?tags={tag}"

    # ------------------------------------------------------------ library save
    def download_illust_to_library(self, illust, download_dir, db, skip_existing=True,
                                   write_sidecar_json=True, delay=0.2, stop_check=None,
                                   progress_cb=None):
        illust = dict(illust)
        illust["source"] = self.source_id
        iid = int(illust["illust_id"])
        links = library_service.resolve_work_links(db, self, illust)
        decision = library_service.precheck_exact_duplicate(
            db, self.source_id, illust, links, self._config
        )
        if decision and decision["action"] == "skip":
            return 0, 1

        urls = [u for u in (illust.get("original_urls") or []) if u]
        if not urls and illust.get("large_url"):
            urls = [illust["large_url"]]
        if not urls:
            raise UnavailableIllustError(f"作品 #{iid} 无可用原图链接，已跳过下载")
        artist_folder = sanitize_filename(
            f"{illust.get('artist_name', 'artist')}_{illust.get('artist_id', 0)}"
        )
        target_dir = Path(download_dir) / self.source_id / artist_folder
        target_dir.mkdir(parents=True, exist_ok=True)
        db.upsert_illust(illust, illust.get("tags", []), source=self.source_id)
        # Foreign keys are enforced: write work_links only after the parent
        # illusts row exists.
        library_service.record_work_links_for(db, self, illust, links=links)
        downloaded = skipped = 0
        for idx, url in enumerate(urls):
            if stop_check and stop_check():
                break
            if skip_existing and db.has_image(iid, idx, source=self.source_id):
                skipped += 1
                continue
            if (
                library_service.get_auto_skip(self._config)
                and library_service.is_page_suppressed(
                    db, self.source_id, iid, idx, links=links
                )
            ):
                skipped += 1
                continue
            ext = Path(urlparse(url).path).suffix.lower() or ".jpg"
            if ext in NON_IMAGE_EXTS:
                if idx == 0:
                    raise UnavailableIllustError(
                        f"作品 #{iid} 是视频/压缩包格式（{ext}），暂不支持入库"
                    )
                continue
            file_path = target_dir / f"{iid}_p{idx}{ext}"
            if skip_existing and file_path.exists() and file_path.stat().st_size > 0:
                try:
                    with Image.open(file_path) as im:
                        w, h = im.size
                except Exception:
                    w, h = illust.get("width", 0), illust.get("height", 0)
                db.upsert_image(iid, idx, str(file_path), url, w, h,
                                file_path.stat().st_size, source=self.source_id)
                result = library_service.register_saved_image(
                    db, self.source_id, iid, idx, str(file_path), self._config
                )
                if (
                    int(illust.get("page_count", 1) or 1) > 1
                    or not library_service.get_auto_skip(self._config)
                ):
                    library_service.record_exact_link_pair(
                        db, self.source_id, iid, idx, None, links
                    )
                if self._config is not None:
                    try:
                        library_service.resolve_artist_links_for_illust(
                            db, self, illust
                        )
                    except Exception:
                        pass
                skipped += 1
                continue

            def _img_prog(done, total, _idx=idx, _cnt=len(urls)):
                if progress_cb:
                    progress_cb(iid, _idx + 1, _cnt, done, total)

            data = self.download_image_bytes(url, timeout=60, progress_cb=_img_prog)
            file_path.write_bytes(data)
            try:
                with Image.open(file_path) as im:
                    w, h = im.size
            except Exception:
                w, h = illust.get("width", 0), illust.get("height", 0)
            db.upsert_image(iid, idx, str(file_path), url, w, h, len(data),
                            source=self.source_id)
            result = library_service.register_saved_image(
                db, self.source_id, iid, idx, str(file_path), self._config
            )
            if (
                int(illust.get("page_count", 1) or 1) > 1
                or not library_service.get_auto_skip(self._config)
            ):
                library_service.record_exact_link_pair(
                    db, self.source_id, iid, idx, None, links
                )
            if self._config is not None:
                try:
                    library_service.resolve_artist_links_for_illust(
                        db, self, illust
                    )
                except Exception:
                    pass
            if result["deleted"]:
                skipped += 1
            else:
                downloaded += 1
            if delay > 0 and idx < len(urls) - 1:
                time.sleep(delay)

        if write_sidecar_json:
            meta = {
                "source": self.source_id, "illust_id": iid,
                "title": illust.get("title", ""),
                "artist_id": illust.get("artist_id", 0),
                "artist_name": illust.get("artist_name", ""),
                "artist_account": illust.get("artist_account", ""),
                "create_date": illust.get("create_date", ""),
                "page_count": illust.get("page_count", 1),
                "width": illust.get("width", 0), "height": illust.get("height", 0),
                "total_bookmarks": illust.get("total_bookmarks", 0),
                "tags": illust.get("tags", []),
                "source_url": self.work_url(iid),
            }
            (target_dir / f"{iid}.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return downloaded, skipped
