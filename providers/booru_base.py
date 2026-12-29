import json
import re
import threading
import time
import zlib
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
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

    REQUEST_RETRIES = 3
    TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
    TRANSIENT_EXCEPTIONS = (
        requests.exceptions.ConnectionError,
        requests.exceptions.Timeout,
        requests.exceptions.ChunkedEncodingError,
        requests.exceptions.ContentDecodingError,
    )

    def __init__(self, proxy: str = "", config=None):
        self._config = config
        self._session_lock = threading.RLock()
        self._local = threading.local()
        self._proxy = proxy or ""
        self._session = self._new_http_session()
        self._account = SourceAccountConfig(config, self.source_id) if config is not None else None
        self._user_name = ""
        self._logged_in = False
        self._artist_tags: Dict[int, str] = {}
        self._load_account()

    # ------------------------------------------------------------ proxy / account
    def _new_http_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })
        adapter = HTTPAdapter(pool_connections=12, pool_maxsize=12, max_retries=0)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        self._apply_proxy_to(session)
        return session

    def _apply_proxy_to(self, session: requests.Session):
        proxy = (self._proxy or "").strip()
        session.proxies = {"http": proxy, "https": proxy} if proxy else {}

    def _apply_proxy(self):
        with self._session_lock:
            self._apply_proxy_to(self._session)
        media_session = getattr(self._local, "media_session", None)
        if media_session is not None:
            self._apply_proxy_to(media_session)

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
                extra = {}
                if c.get("expires") is not None:
                    extra["expires"] = c.get("expires")
                self._session.cookies.set(
                    c.get("name", ""), c.get("value", ""),
                    domain=c.get("domain") or None, path=c.get("path") or "/",
                    **extra,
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

    def _invalidate_access(self):
        """Hook for sites whose access cookie / challenge state must be reset."""
        return None

    def _prepare_auto_media_request(self):
        """Hook for providers whose automatic-download media path needs gating."""
        return None

    def _on_auto_media_challenge(self):
        """Hook invoked when automatic media download receives an HTML page."""
        return None

    def _auto_media_challenge_error(self):
        return ProviderError("站点返回了验证页面而非图片")

    def _on_auto_media_auth_failure(self, status: int):
        """Hook invoked when automatic media download gets HTTP 401/403."""
        return None

    def _auto_media_auth_error(self, status: int):
        return ProviderError(f"图片下载失败：HTTP {status}")

    @staticmethod
    def _looks_like_html_payload(chunk: bytes) -> bool:
        if not chunk:
            return False
        head = chunk[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        return head.startswith((b"<!doctype", b"<html", b"<head"))

    @staticmethod
    def _retry_after_seconds(resp, attempt: int) -> float:
        raw = (resp.headers.get("Retry-After") or "").strip() if resp is not None else ""
        if raw.isdigit():
            return min(10.0, float(raw))
        return min(4.0, 0.7 * (attempt + 1))

    def _network_error_message(self, exc: Exception, retries: int) -> str:
        name = self.display_name or self.source_id or "站点"
        if isinstance(exc, requests.exceptions.ProxyError):
            reason = "代理连接失败"
        elif isinstance(exc, requests.exceptions.Timeout):
            reason = "请求超时"
        elif isinstance(exc, requests.exceptions.SSLError):
            reason = "TLS/SSL 握手失败"
        elif isinstance(exc, requests.exceptions.ConnectionError):
            reason = "网络连接中断或被远端重置"
        else:
            reason = "网络请求失败"
        return f"{name} {reason}，已自动重试 {max(1, int(retries))} 次仍失败，请检查网络或代理后重试。"

    def _request(
        self,
        method: str,
        url: str,
        *,
        params=None,
        data=None,
        json=None,
        headers=None,
        timeout: int = 30,
        retries: Optional[int] = None,
    ):
        method = (method or "GET").upper()
        attempts = max(1, int(retries if retries is not None else self.REQUEST_RETRIES))
        last_err = None
        for attempt in range(attempts):
            try:
                self._ensure_access()
                if method == "GET":
                    get_kwargs = {"params": params, "timeout": timeout}
                    if headers is not None:
                        get_kwargs["headers"] = headers
                    resp = self._session.get(url, **get_kwargs)
                else:
                    resp = self._session.request(
                        method,
                        url,
                        params=params,
                        data=data,
                        json=json,
                        headers=headers,
                        timeout=timeout,
                    )
            except self.TRANSIENT_EXCEPTIONS as exc:
                last_err = exc
                if attempt + 1 < attempts:
                    time.sleep(min(4.0, 0.7 * (attempt + 1)))
                    continue
                raise ProviderError(self._network_error_message(exc, attempts)) from exc

            if resp.status_code in self.TRANSIENT_STATUSES and attempt + 1 < attempts:
                wait = self._retry_after_seconds(resp, attempt)
                try:
                    resp.close()
                except Exception:
                    pass
                time.sleep(wait)
                continue
            return resp
        raise ProviderError(self._network_error_message(last_err, attempts))

    def _get(self, url: str, params=None, timeout: int = 30, retries: Optional[int] = None):
        resp = self._request(
            "GET",
            url,
            params=params,
            timeout=timeout,
            retries=retries,
        )
        return self._maybe_recover_response(resp, url, params)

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

    def _get_media_session(self) -> requests.Session:
        session = getattr(self._local, "media_session", None)
        if session is None:
            session = self._new_http_session()
            self._local.media_session = session
        return session

    def _reset_media_session(self, session: requests.Session):
        if getattr(self._local, "media_session", None) is session:
            self._local.media_session = None
        try:
            session.close()
        except Exception:
            pass

    def _sync_media_cookies(self, session: requests.Session):
        session.cookies.clear()
        session.cookies.update(self._session.cookies)
        self._apply_proxy_to(session)

    def download_image_bytes(self, url: str, timeout: int = 30, retries: int = 4,
                             progress_cb=None, auto_download: bool = False) -> bytes:
        last_err = None
        attempts = max(1, int(retries))
        for attempt in range(attempts):
            session = self._get_media_session()
            resp = None
            try:
                if auto_download:
                    self._prepare_auto_media_request()
                else:
                    self._ensure_access()
                self._sync_media_cookies(session)
                resp = session.get(
                    url, stream=True, timeout=timeout,
                    headers={"Referer": self.base_url.rstrip("/") + "/"},
                )
                ctype = (resp.headers.get("Content-Type") or "").lower()
                status = int(resp.status_code)
                if auto_download and status in (401, 403):
                    resp.close()
                    self._on_auto_media_auth_failure(status)
                    raise self._auto_media_auth_error(status)
                if "text/html" in ctype:
                    resp.close()
                    if auto_download:
                        self._on_auto_media_challenge()
                        raise self._auto_media_challenge_error()
                    self._invalidate_access()
                    self._ensure_access()
                    if attempt + 1 < attempts:
                        time.sleep(0.35)
                        continue
                    else:
                        raise ProviderError("站点返回了验证页面而非图片")
                if status != 200:
                    code = status
                    resp.close()
                    if code in self.TRANSIENT_STATUSES:
                        raise requests.HTTPError(f"HTTP {code}", response=resp)
                    raise ProviderError(f"图片下载失败：HTTP {code}")
                total = int(resp.headers.get("Content-Length") or 0)
                buf = bytearray()
                probe = bytearray()
                probe_done = not auto_download
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        buf.extend(chunk)
                        if not probe_done:
                            probe.extend(chunk[: max(0, 1024 - len(probe))])
                            if self._looks_like_html_payload(bytes(probe)):
                                resp.close()
                                self._on_auto_media_challenge()
                                raise self._auto_media_challenge_error()
                            if len(probe) >= 1024:
                                probe_done = True
                        if progress_cb:
                            try:
                                progress_cb(len(buf), total)
                            except Exception:
                                pass
                resp.close()
                if not buf:
                    raise ProviderError("图片内容为空")
                return bytes(buf)
            except (self.TRANSIENT_EXCEPTIONS + (requests.HTTPError, OSError)) as e:
                last_err = e
                self._reset_media_session(session)
                if attempt + 1 < attempts:
                    time.sleep(min(4.0, 0.7 * (attempt + 1)))
                    continue
                if isinstance(e, self.TRANSIENT_EXCEPTIONS):
                    raise ProviderError(self._network_error_message(e, attempts)) from e
                raise ProviderError(f"图片下载失败：{last_err}") from e
            except ProviderError:
                raise
            except Exception as e:
                last_err = e
                try:
                    if resp is not None:
                        resp.close()
                except Exception:
                    pass
                if attempt + 1 < attempts:
                    time.sleep(min(4.0, 0.7 * (attempt + 1)))
                    continue
                raise ProviderError(f"图片下载失败：{last_err}") from e
        raise ProviderError(f"图片下载失败：{last_err or '未知错误'}")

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
            data = self.download_image_bytes(url, timeout=15, retries=3)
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
    def _resolve_artist_links_for_download(self, db, illust, auto_download=False):
        if auto_download or self._config is None:
            return []
        try:
            return library_service.resolve_artist_links_for_illust(
                db, self, illust
            )
        except Exception:
            return []

    def download_illust_to_library(self, illust, download_dir, db, skip_existing=True,
                                   write_sidecar_json=True, delay=0.2, stop_check=None,
                                   progress_cb=None, auto_download=False):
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
                self._resolve_artist_links_for_download(
                    db, illust, auto_download=auto_download
                )
                skipped += 1
                continue

            def _img_prog(done, total, _idx=idx, _cnt=len(urls)):
                if progress_cb:
                    progress_cb(iid, _idx + 1, _cnt, done, total)

            data = self.download_image_bytes(
                url, timeout=60, progress_cb=_img_prog, auto_download=auto_download
            )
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
            self._resolve_artist_links_for_download(
                db, illust, auto_download=auto_download
            )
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
