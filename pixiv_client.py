import base64
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import requests
from requests.adapters import HTTPAdapter
from PIL import Image
from pixivpy3 import AppPixivAPI

import config as _cfg
import library_service

# Official Pixiv App OAuth constants used by pixivpy3 / mobile clients
CLIENT_ID = "MOBrBDS8blbauoSck0ZfDbtuzpyT"
CLIENT_SECRET = "lsACyCD94FhDUtGTXi3QzcFE2uU1hqtDaKeqrdwj"
HASH_SECRET = "28c1fdd170a5204386cb1313c7077b34f83e4aaf4aa829ce78c231e05b0bae2c"
REDIRECT_URI = "https://app-api.pixiv.net/web/v1/users/auth/pixiv/callback"
AUTH_URL = "https://app-api.pixiv.net/web/v1/login"
TOKEN_URL = "https://oauth.secure.pixiv.net/auth/token"
USER_AGENT = "PixivAndroidApp/5.0.234 (Android 11; Pixel 5)"


def sanitize_filename(name: str, max_len: int = 60) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return cleaned[:max_len] if cleaned else "unknown"


def create_pkce_pair() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_login_url(code_challenge: str) -> str:
    return (
        f"{AUTH_URL}?code_challenge={code_challenge}"
        f"&code_challenge_method=S256&client=pixiv-android"
    )


def extract_code_from_input(text: str) -> str:
    raw = (text or "").strip()
    m = re.search(r"(?:^|[?&])code=([^&\s#]+)", raw)
    if m:
        return m.group(1).strip()
    if raw.startswith("http") or raw.startswith("pixiv://"):
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        if "code" in qs and qs["code"]:
            return qs["code"][0].strip()
    return raw


def exchange_code_for_token(
    code: str, code_verifier: str, proxy: str = ""
) -> dict:
    proxies = {"http": proxy, "https": proxy} if proxy else None
    local_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    client_hash = hashlib.md5((local_time + HASH_SECRET).encode("utf-8")).hexdigest()
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded",
        "App-OS": "android",
        "App-OS-Version": "11",
        "App-Version": "5.0.234",
        "X-Client-Time": local_time,
        "X-Client-Hash": client_hash,
    }
    data = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "code": code,
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "include_policy": "true",
        "redirect_uri": REDIRECT_URI,
    }
    resp = requests.post(
        TOKEN_URL, data=data, headers=headers, proxies=proxies, timeout=20
    )
    if not resp.ok:
        raise RuntimeError(
            f"HTTP {resp.status_code}: {resp.text[:500]}"
        )
    return resp.json()


WEB_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_PLACEHOLDER_PATTERNS = (
    "s.pximg.net/common/images/limit_",
    "/common/images/limit_",
    "limit_unknown_",
    "limit_mypixiv_",
    "limit_r18_",
    "limit_r18g_",
    "limit_sanity_level_",
    "limit_non_public_",
    "limit_ai_",
    "common/images/no_profile",
)


from providers.base import UnavailableIllustError


def is_placeholder_url(url: str) -> bool:
    u = (url or "").strip().lower()
    if not u:
        return True
    return any(pat in u for pat in _PLACEHOLDER_PATTERNS)


def is_unavailable_illust(illust: dict) -> bool:
    if not isinstance(illust, dict):
        return True
    if illust.get("visible") is False:
        return True
    urls = illust.get("original_urls") or []
    valid = [u for u in urls if u and not is_placeholder_url(u)]
    return len(valid) == 0


def is_suspect_placeholder_meta(
    original_url: str,
    title: str = "",
    tag_count: int = 0,
    width: int = 0,
    height: int = 0,
    file_size: int = 0,
) -> bool:
    """Return True if a stored image row looks like a Pixiv placeholder image."""
    if original_url and is_placeholder_url(original_url):
        return True
    no_meta = not (title or "").strip() and int(tag_count or 0) == 0
    is_sq = int(width or 0) > 0 and int(width or 0) == int(height or 0)
    is_small = 0 <= int(file_size or 0) < 150_000
    if no_meta and (is_sq or is_small):
        return True
    return False


def normalize_illust(raw) -> dict:
    """Convert pixivpy3 JsonDict illust object to a clean Python dict."""
    user = raw.get("user") or {}
    tags_raw = raw.get("tags") or []
    tags = [
        {
            "name": (t.get("name") or "").strip(),
            "translated_name": (t.get("translated_name") or "").strip(),
        }
        for t in tags_raw
        if (t.get("name") or "").strip()
    ]

    page_count = int(raw.get("page_count", 1) or 1)
    visible = raw.get("visible", True)
    if visible is None:
        visible = True
    visible = bool(visible)

    original_urls: List[str] = []
    if page_count == 1:
        meta_single = raw.get("meta_single_page") or {}
        url = (meta_single.get("original_image_url") or "").strip()
        if not url:
            fallback = ((raw.get("image_urls") or {}).get("large") or "").strip()
            if fallback and not is_placeholder_url(fallback):
                url = fallback
        if url and not is_placeholder_url(url):
            original_urls.append(url)
    else:
        for mp in raw.get("meta_pages") or []:
            u = ((mp.get("image_urls") or {}).get("original") or "").strip()
            if u and not is_placeholder_url(u):
                original_urls.append(u)

    image_urls = raw.get("image_urls") or {}
    thumb_raw = image_urls.get("medium") or image_urls.get("square_medium") or ""
    large_raw = image_urls.get("large") or image_urls.get("medium") or ""
    is_unavail = (not visible) or (len(original_urls) == 0)

    return {
        "illust_id": int(raw["id"]),
        "artist_id": int(user.get("id", 0) or 0),
        "artist_name": user.get("name", ""),
        "artist_account": user.get("account", ""),
        "artist_avatar_url": (user.get("profile_image_urls") or {}).get("medium") or "",
        "title": raw.get("title", ""),
        "type": raw.get("type", "illust"),
        "create_date": raw.get("create_date", ""),
        "page_count": page_count,
        "width": int(raw.get("width", 0) or 0),
        "height": int(raw.get("height", 0) or 0),
        "total_bookmarks": int(raw.get("total_bookmarks", 0) or 0),
        "is_bookmarked": bool(raw.get("is_bookmarked", False)),
        "artist_is_followed": bool(user.get("is_followed", False)),
        "total_view": int(raw.get("total_view", 0) or 0),
        "sanity_level": int(raw.get("sanity_level", 2) or 2),
        "x_restrict": int(raw.get("x_restrict", 0) or 0),
        "caption": raw.get("caption", ""),
        "tags": tags,
        "thumb_url": thumb_raw,
        "large_url": large_raw,
        "original_urls": original_urls,
        "visible": visible,
        "is_unavailable": is_unavail,
    }


class PixivClient:
    """Wrapper around pixivpy3 AppPixivAPI with proxy, session download, and tag helpers."""

    def __init__(self, proxy: str = ""):
        self.proxy = proxy.strip()
        self._config = None
        self.api: Optional[AppPixivAPI] = None
        self.user_id: int = 0
        self.user_name: str = ""
        self.user_account: str = ""
        self.refresh_token: str = ""
        self._session = requests.Session()
        self._session_lock = threading.RLock()
        self._auth_lock = threading.RLock()
        self._token_update_cb = None
        self._configure_proxy(self.proxy)

    def set_token_update_callback(self, callback):
        """Register a callback invoked whenever Pixiv rotates the refresh_token."""
        self._token_update_cb = callback

    def _configure_proxy(self, proxy: str):
        with self._session_lock:
            self.proxy = (proxy or "").strip()
            adapter = HTTPAdapter(pool_connections=12, pool_maxsize=12, max_retries=0)
            self._session.mount("https://", adapter)
            self._session.mount("http://", adapter)
            if self.proxy:
                self._session.proxies = {"http": self.proxy, "https": self.proxy}
            else:
                self._session.proxies = {}

    def _get_session(self) -> requests.Session:
        with self._session_lock:
            return self._session

    def set_proxy(self, proxy: str):
        self._configure_proxy(proxy)
        with self._auth_lock:
            if self.api is not None:
                if self.proxy:
                    self.api.requests_kwargs = {
                        "proxies": {"http": self.proxy, "https": self.proxy},
                        "timeout": 20,
                    }
                else:
                    self.api.requests_kwargs = {"timeout": 20}

    def login_with_refresh_token(self, refresh_token: str) -> dict:
        token = (refresh_token or "").strip()
        if not token:
            raise ValueError("Refresh Token 不能为空")

        req_kwargs = {"timeout": 20}
        if self.proxy:
            req_kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}

        api = AppPixivAPI(**req_kwargs)
        api.set_accept_language("zh-cn")
        auth_res = api.auth(refresh_token=token)
        user_info = auth_res.get("user") or {}

        self.api = api
        self.refresh_token = auth_res.get("refresh_token") or token
        self.user_id = int(user_info.get("id", 0) or 0)
        self.user_name = user_info.get("name", "")
        self.user_account = user_info.get("account", "")
        return {
            "user_id": self.user_id,
            "user_name": self.user_name,
            "user_account": self.user_account,
            "refresh_token": self.refresh_token,
        }

    @property
    def is_logged_in(self) -> bool:
        return self.api is not None and self.user_id > 0

    def _ensure_login(self):
        if not self.is_logged_in:
            raise RuntimeError("尚未登录 Pixiv，请先登录账号。")

    def _reauth_if_needed(self):
        with self._auth_lock:
            if not (self.refresh_token and self.api is not None):
                return
            try:
                res = self.api.auth(refresh_token=self.refresh_token)
            except Exception:
                return
            new_token = ""
            if isinstance(res, dict):
                new_token = (res.get("refresh_token") or "").strip()
            if new_token and new_token != self.refresh_token:
                self.refresh_token = new_token
                cb = self._token_update_cb
                if cb is not None:
                    try:
                        cb(new_token)
                    except Exception:
                        pass

    def get_all_following_artists(
        self, include_private: bool = True, delay: float = 0.35
    ) -> List[dict]:
        self._ensure_login()
        restricts = ["public", "private"] if include_private else ["public"]
        seen = set()
        artists: List[dict] = []

        for restrict in restricts:
            next_qs = {"user_id": self.user_id, "restrict": restrict}
            while next_qs:
                res = self.api.user_following(**next_qs)
                if res.get("error"):
                    self._reauth_if_needed()
                    res = self.api.user_following(**next_qs)
                previews = res.get("user_previews") or []
                for p in previews:
                    u = p.get("user") or {}
                    uid = int(u.get("id", 0) or 0)
                    if uid and uid not in seen:
                        seen.add(uid)
                        artists.append(
                            {
                                "artist_id": uid,
                                "name": u.get("name", ""),
                                "account": u.get("account", ""),
                            }
                        )
                next_url = res.get("next_url")
                next_qs = self.api.parse_qs(next_url) if next_url else None
                if next_qs and delay > 0:
                    time.sleep(delay)
        return artists

    def get_artist_illusts(
        self,
        artist_id: int,
        max_pages: int = 0,
        delay: float = 0.35,
        stop_check=None,
    ) -> List[dict]:
        self._ensure_login()
        results: List[dict] = []
        next_qs = {"user_id": artist_id, "type": "illust"}
        page_num = 0
        while next_qs:
            if stop_check and stop_check():
                break
            res = self.api.user_illusts(**next_qs)
            if res.get("error"):
                self._reauth_if_needed()
                res = self.api.user_illusts(**next_qs)
            illusts = res.get("illusts") or []
            for raw in illusts:
                if raw.get("type") == "ugoira":
                    continue  # 跳过动图，仅下载静态插画/漫画
                results.append(normalize_illust(raw))
            page_num += 1
            if max_pages > 0 and page_num >= max_pages:
                break
            next_url = res.get("next_url")
            next_qs = self.api.parse_qs(next_url) if next_url else None
            if next_qs and delay > 0:
                time.sleep(delay)
        return results

    def add_bookmark(self, illust_id: int, restrict: str = "public") -> None:
        self._ensure_login()
        res = self.api.illust_bookmark_add(illust_id, restrict=restrict)
        if isinstance(res, dict) and res.get("error"):
            self._reauth_if_needed()
            res = self.api.illust_bookmark_add(illust_id, restrict=restrict)
            if isinstance(res, dict) and res.get("error"):
                raise RuntimeError(f"收藏失败：{res.get('error')}")

    def remove_bookmark(self, illust_id: int) -> None:
        self._ensure_login()
        res = self.api.illust_bookmark_delete(illust_id)
        if isinstance(res, dict) and res.get("error"):
            self._reauth_if_needed()
            res = self.api.illust_bookmark_delete(illust_id)
            if isinstance(res, dict) and res.get("error"):
                raise RuntimeError(f"取消收藏失败：{res.get('error')}")

    def follow_artist(self, artist_id: int, restrict: str = "public") -> None:
        self._ensure_login()
        res = self.api.user_follow_add(artist_id, restrict=restrict)
        if isinstance(res, dict) and res.get("error"):
            self._reauth_if_needed()
            res = self.api.user_follow_add(artist_id, restrict=restrict)
            if isinstance(res, dict) and res.get("error"):
                raise RuntimeError(f"关注画师失败：{res.get('error')}")

    def unfollow_artist(self, artist_id: int) -> None:
        self._ensure_login()
        res = self.api.user_follow_delete(artist_id)
        if isinstance(res, dict) and res.get("error"):
            self._reauth_if_needed()
            res = self.api.user_follow_delete(artist_id)
            if isinstance(res, dict) and res.get("error"):
                raise RuntimeError(f"取消关注失败：{res.get('error')}")

    def download_preview_to_cache(self, illust_id: int, page_index: int, url: str) -> Optional[Path]:
        if not url:
            return None
        preview_dir = _cfg.ONLINE_PREVIEW_CACHE_DIR
        preview_dir.mkdir(parents=True, exist_ok=True)
        ext = Path(urlparse(url).path).suffix or ".jpg"
        cache_path = preview_dir / f"{illust_id}_p{page_index}{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            return cache_path
        try:
            data = self.download_image_bytes(url, timeout=30)
            cache_path.write_bytes(data)
            return cache_path
        except Exception:
            return None

    def get_illust_detail(self, illust_id: int) -> dict:
        self._ensure_login()
        res = self.api.illust_detail(illust_id)
        if res.get("error"):
            self._reauth_if_needed()
            res = self.api.illust_detail(illust_id)
        raw = res.get("illust")
        if not raw:
            raise RuntimeError(f"无法获取作品 {illust_id} 详情（可能已删除或设为私密）")
        return normalize_illust(raw)

    def fetch_web_illust_detail(self, illust_id: int) -> Tuple[Optional[dict], str]:
        """Fallback lookup via Pixiv Web Ajax API when App API hides/restricts a work.

        Returns (illust_dict_or_None, status) where status is:
        - "ok": valid downloadable artwork found
        - "unavailable": confirmed deleted / private / restricted / MyPixiv-only
        - "error": transient network/parse error
        """
        headers = {
            "User-Agent": WEB_USER_AGENT,
            "Referer": f"https://www.pixiv.net/artworks/{int(illust_id)}",
            "Accept": "application/json",
            "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8,en;q=0.7",
        }
        url = f"https://www.pixiv.net/ajax/illust/{int(illust_id)}?lang=zh"
        session = self._get_session()
        try:
            resp = session.get(url, headers=headers, timeout=20)
            if resp.status_code in (404, 403):
                return None, "unavailable"
            if resp.status_code != 200:
                return None, "error"
            payload = resp.json()
        except Exception:
            return None, "error"

        if payload.get("error"):
            return None, "unavailable"
        body = payload.get("body") or {}
        if not body:
            return None, "unavailable"

        # If it's a ugoira, treat as unsupported/skip
        if int(body.get("illustType", 0) or 0) == 2:
            return None, "unavailable"

        page_count = int(body.get("pageCount", 1) or 1)
        urls_obj = body.get("urls") or {}
        original_urls: List[str] = []
        if page_count <= 1:
            orig = (urls_obj.get("original") or "").strip()
            if orig and not is_placeholder_url(orig):
                original_urls.append(orig)
        else:
            pages_url = f"https://www.pixiv.net/ajax/illust/{int(illust_id)}/pages?lang=zh"
            try:
                presp = session.get(pages_url, headers=headers, timeout=20)
                if presp.status_code == 200:
                    pdata = presp.json()
                    if not pdata.get("error"):
                        for pitem in pdata.get("body") or []:
                            pu = ((pitem.get("urls") or {}).get("original") or "").strip()
                            if pu and not is_placeholder_url(pu):
                                original_urls.append(pu)
            except Exception:
                return None, "error"

        if not original_urls:
            return None, "unavailable"

        tags_raw = ((body.get("tags") or {}).get("tags") or [])
        tags = []
        for t in tags_raw:
            tname = (t.get("tag") or "").strip()
            if not tname:
                continue
            trans = ""
            tr_obj = t.get("translation") or {}
            if isinstance(tr_obj, dict):
                trans = (tr_obj.get("zh") or tr_obj.get("en") or "").strip()
            tags.append({"name": tname, "translated_name": trans})

        return {
            "illust_id": int(body.get("illustId") or illust_id),
            "artist_id": int(body.get("userId", 0) or 0),
            "artist_name": body.get("userName", "") or "",
            "artist_account": body.get("userAccount", "") or "",
            "artist_avatar_url": "",
            "title": body.get("illustTitle", "") or body.get("title", "") or "",
            "type": "illust",
            "create_date": body.get("createDate", "") or "",
            "page_count": page_count,
            "width": int(body.get("width", 0) or 0),
            "height": int(body.get("height", 0) or 0),
            "total_bookmarks": int(body.get("bookmarkCount", 0) or 0),
            "is_bookmarked": bool(body.get("bookmarkData")),
            "artist_is_followed": False,
            "total_view": int(body.get("viewCount", 0) or 0),
            "sanity_level": int(body.get("sanityLevel", 2) or 2),
            "x_restrict": int(body.get("xRestrict", 0) or 0),
            "caption": body.get("illustComment", "") or "",
            "tags": tags,
            "thumb_url": urls_obj.get("thumb") or urls_obj.get("small") or "",
            "large_url": urls_obj.get("regular") or urls_obj.get("small") or "",
            "original_urls": original_urls,
            "visible": True,
            "is_unavailable": False,
        }, "ok"

    def resolve_downloadable_illust(self, illust_or_id) -> Tuple[Optional[dict], str]:
        """Ensure an artwork has real (non-placeholder) downloadable URLs.

        Checks provided dict -> App API illust_detail -> Web Ajax API fallback.
        Returns (resolved_illust, status): "ok" | "unavailable" | "error".
        """
        if isinstance(illust_or_id, dict):
            iid = int(illust_or_id["illust_id"])
            if not is_unavailable_illust(illust_or_id):
                return illust_or_id, "ok"
            base_bookmarked = bool(illust_or_id.get("is_bookmarked", False))
        else:
            iid = int(illust_or_id)
            base_bookmarked = False

        app_status = "unavailable"
        try:
            detail = self.get_illust_detail(iid)
            if base_bookmarked:
                detail["is_bookmarked"] = True
            if not is_unavailable_illust(detail):
                return detail, "ok"
        except RuntimeError:
            app_status = "unavailable"
        except Exception:
            app_status = "error"

        web_detail, web_status = self.fetch_web_illust_detail(iid)
        if web_status == "ok" and web_detail:
            if base_bookmarked:
                web_detail["is_bookmarked"] = True
            return web_detail, "ok"
        if web_status == "error" or app_status == "error":
            return None, "error"
        return None, "unavailable"

    def fetch_online_feed(
        self,
        mode: str = "follow",
        keyword: str = "",
        ranking_mode: str = "day",
        search_sort: str = "date_desc",
        artist_id: Optional[int] = None,
        next_qs: Optional[dict] = None,
        _retried: bool = False,
    ) -> Tuple[List[dict], Optional[dict]]:
        self._ensure_login()
        if next_qs:
            if mode == "follow":
                res = self.api.illust_follow(**next_qs)
            elif mode == "ranking":
                res = self.api.illust_ranking(**next_qs)
            elif mode == "recommended":
                res = self.api.illust_recommended(**next_qs)
            elif mode == "search":
                res = self.api.search_illust(**next_qs)
            elif mode == "artist":
                res = self.api.user_illusts(**next_qs)
            elif mode == "bookmarks":
                res = self.api.user_bookmarks_illust(**next_qs)
            else:
                res = self.api.illust_recommended(**next_qs)
        else:
            if mode == "follow":
                res = self.api.illust_follow(restrict="all")
            elif mode == "ranking":
                res = self.api.illust_ranking(mode=ranking_mode)
            elif mode == "recommended":
                res = self.api.illust_recommended()
            elif mode == "search":
                res = self.api.search_illust(
                    word=keyword.strip(),
                    search_target="partial_match_for_tags",
                    sort=search_sort,
                )
            elif mode == "artist" and artist_id:
                res = self.api.user_illusts(user_id=artist_id, type="illust")
            elif mode == "bookmarks":
                res = self.api.user_bookmarks_illust(user_id=self.user_id, restrict="public")
            else:
                res = self.api.illust_recommended()

        if res.get("error"):
            if not _retried:
                self._reauth_if_needed()
                return self.fetch_online_feed(
                    mode=mode,
                    keyword=keyword,
                    ranking_mode=ranking_mode,
                    search_sort=search_sort,
                    artist_id=artist_id,
                    next_qs=next_qs,
                    _retried=True,
                )
            raise RuntimeError(f"Pixiv API 请求失败：{res.get('error')}")

        illusts = [normalize_illust(r) for r in (res.get("illusts") or [])]
        next_url = res.get("next_url")
        parsed_next = self.api.parse_qs(next_url) if next_url else None
        return illusts, parsed_next

    def _reset_session(self, failed_session: Optional[requests.Session] = None):
        """Replace the shared HTTP session after a connection failure.

        If another thread already replaced the failed session, keep the newer one so
        parallel thumbnail/download workers do not repeatedly discard each other's pools.
        """
        with self._session_lock:
            if failed_session is not None and self._session is not failed_session:
                return
            old = self._session
            self._session = requests.Session()
            self._configure_proxy(self.proxy)
        try:
            old.close()
        except Exception:
            pass

    def download_image_bytes(self, url: str, timeout: int = 30, retries: int = 4, progress_cb=None) -> bytes:
        if is_placeholder_url(url):
            raise UnavailableIllustError(f"检测到占位图 URL，已拒绝下载：{url}")
        headers = {
            "Referer": "https://app-api.pixiv.net/",
            "User-Agent": USER_AGENT,
        }
        last_err = None
        for attempt in range(1, retries + 1):
            session = self._get_session()
            try:
                # Use keep-alive pool for speed; only reset session when a drop actually happens
                with session.get(url, headers=headers, timeout=timeout, stream=True) as resp:
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length", 0) or 0)
                    chunks = []
                    done = 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        chunks.append(chunk)
                        done += len(chunk)
                        if progress_cb:
                            progress_cb(done, total)
                    return b"".join(chunks)
            except (requests.exceptions.ProxyError,
                    requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout,
                    requests.exceptions.ChunkedEncodingError,
                    requests.HTTPError) as e:
                last_err = e
                if attempt < retries:
                    self._reset_session(session)
                    time.sleep(min(4.0, 0.8 * attempt))
                else:
                    raise last_err

    def download_thumbnail_to_cache(self, illust_id: int, url: str) -> Optional[Path]:
        if not url:
            return None
        ext = Path(urlparse(url).path).suffix or ".jpg"
        cache_path = _cfg.THUMB_CACHE_DIR / f"{illust_id}{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            return cache_path
        try:
            data = self.download_image_bytes(url, timeout=15)
            cache_path.write_bytes(data)
            return cache_path
        except Exception:
            return None

    def download_illust_to_library(
        self,
        illust: dict,
        download_dir: str,
        db,
        skip_existing: bool = True,
        write_sidecar_json: bool = True,
        delay: float = 0.2,
        stop_check=None,
        progress_cb=None,
        config=None,
    ) -> Tuple[int, int]:
        """Download all pages of an artwork, save into SQLite with Pixiv tags.
        Returns (downloaded_count, skipped_count).
        """
        illust_id = int(illust["illust_id"])
        config = config if config is not None else self._config
        links = [{
            "link_type": "pixiv_illust",
            "external_id": str(illust_id),
            "url": f"https://www.pixiv.net/artworks/{illust_id}",
        }]
        decision = library_service.precheck_exact_duplicate(
            db, "pixiv", illust, links, config
        )
        if decision and decision["action"] == "skip":
            return 0, 1

        # Verify artwork is actually available (not deleted / private / placeholder)
        if is_unavailable_illust(illust):
            resolved, status = self.resolve_downloadable_illust(illust)
            if status == "ok" and resolved:
                illust = resolved
            elif status == "unavailable":
                raise UnavailableIllustError(
                    f"作品 #{illust_id} 已删除、设为私密、仅限好P友或受限制，已跳过下载"
                )
            else:
                raise RuntimeError(f"作品 #{illust_id} 校验失败（网络错误，稍后将重试）")

        urls = [u for u in (illust.get("original_urls") or []) if u and not is_placeholder_url(u)]
        if not urls:
            raise UnavailableIllustError(f"作品 #{illust_id} 无可用原图链接，已跳过下载")

        artist_folder = sanitize_filename(
            f"{illust.get('artist_name', 'artist')}_{illust.get('artist_id', 0)}"
        )
        target_dir = Path(download_dir) / artist_folder
        target_dir.mkdir(parents=True, exist_ok=True)

        db.upsert_illust(illust, illust.get("tags", []))
        # Foreign keys are enforced: write work_links only after the parent
        # illusts row exists.
        db.record_work_links("pixiv", illust_id, links)

        downloaded = 0
        skipped = 0

        for idx, url in enumerate(urls):
            if stop_check and stop_check():
                break
            if skip_existing and db.has_image(illust_id, idx, source="pixiv"):
                skipped += 1
                continue
            if (
                library_service.get_auto_skip(config)
                and library_service.is_page_suppressed(
                    db, "pixiv", illust_id, idx, links=links
                )
            ):
                skipped += 1
                continue

            ext = Path(urlparse(url).path).suffix or ".jpg"
            filename = f"{illust_id}_p{idx}{ext}"
            file_path = target_dir / filename

            if skip_existing and file_path.exists() and file_path.stat().st_size > 0:
                try:
                    with Image.open(file_path) as im:
                        w, h = im.size
                except Exception:
                    w, h = illust.get("width", 0), illust.get("height", 0)
                db.upsert_image(
                    illust_id, idx, str(file_path), url, w, h, file_path.stat().st_size,
                    source="pixiv",
                )
                result = library_service.register_saved_image(
                    db, "pixiv", illust_id, idx, str(file_path), config
                )
                if (
                    int(illust.get("page_count", 1) or 1) > 1
                    or not library_service.get_auto_skip(config)
                ):
                    library_service.record_exact_link_pair(
                        db, "pixiv", illust_id, idx, None, links
                    )
                skipped += 1
                continue

            def _img_prog(done, total, _idx=idx, _cnt=len(urls), _iid=illust_id):
                if progress_cb:
                    progress_cb(_iid, _idx + 1, _cnt, done, total)

            data = self.download_image_bytes(url, timeout=45, progress_cb=_img_prog)
            file_path.write_bytes(data)

            try:
                with Image.open(file_path) as im:
                    w, h = im.size
            except Exception:
                w, h = illust.get("width", 0), illust.get("height", 0)

            db.upsert_image(
                illust_id, idx, str(file_path), url, w, h, len(data), source="pixiv"
            )
            result = library_service.register_saved_image(
                db, "pixiv", illust_id, idx, str(file_path), config
            )
            if (
                int(illust.get("page_count", 1) or 1) > 1
                or not library_service.get_auto_skip(config)
            ):
                library_service.record_exact_link_pair(
                    db, "pixiv", illust_id, idx, None, links
                )
            if result["deleted"]:
                skipped += 1
            else:
                downloaded += 1

            if delay > 0 and idx < len(urls) - 1:
                time.sleep(delay)

        if write_sidecar_json:
            meta_path = target_dir / f"{illust_id}.json"
            meta = {
                "illust_id": illust_id,
                "title": illust.get("title", ""),
                "artist_id": illust.get("artist_id", 0),
                "artist_name": illust.get("artist_name", ""),
                "create_date": illust.get("create_date", ""),
                "page_count": illust.get("page_count", 1),
                "width": illust.get("width", 0),
                "height": illust.get("height", 0),
                "total_bookmarks": illust.get("total_bookmarks", 0),
                "tags": illust.get("tags", []),
                "pixiv_url": f"https://www.pixiv.net/artworks/{illust_id}",
            }
            meta_path.write_text(
                json.dumps(meta, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        return downloaded, skipped

    def fetch_following_artists_page(
        self, restrict: str = "public", next_qs: Optional[dict] = None, _retried: bool = False
    ) -> Tuple[List[dict], Optional[dict]]:
        self._ensure_login()
        if next_qs:
            res = self.api.user_following(**next_qs)
        else:
            res = self.api.user_following(user_id=self.user_id, restrict=restrict)
        if res.get("error"):
            if not _retried:
                self._reauth_if_needed()
                return self.fetch_following_artists_page(
                    restrict=restrict, next_qs=next_qs, _retried=True
                )
            raise RuntimeError(f"获取关注画师列表失败：{res.get('error')}")
        artists = []
        for p in res.get("user_previews") or []:
            u = p.get("user") or {}
            uid = int(u.get("id", 0) or 0)
            if not uid:
                continue
            profile_urls = u.get("profile_image_urls") or {}
            artists.append(
                {
                    "artist_id": uid,
                    "name": u.get("name", ""),
                    "account": u.get("account", ""),
                    "avatar_url": profile_urls.get("medium") or "",
                }
            )
        next_url = res.get("next_url")
        parsed_next = self.api.parse_qs(next_url) if next_url else None
        return artists, parsed_next

    def get_cached_thumb_path(self, illust_id: int) -> Optional[Path]:
        for ext in (".jpg", ".png", ".webp", ".jpeg"):
            p = _cfg.THUMB_CACHE_DIR / f"{illust_id}{ext}"
            if p.exists() and p.stat().st_size > 0:
                return p
        return None

    def download_avatar_to_cache(self, artist_id: int, url: str) -> Optional[Path]:
        if not url:
            return None
        ext = Path(urlparse(url).path).suffix or ".jpg"
        cache_path = _cfg.AVATAR_CACHE_DIR / f"{artist_id}{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            return cache_path
        try:
            data = self.download_image_bytes(url, timeout=15, retries=2)
            cache_path.write_bytes(data)
            return cache_path
        except Exception:
            return None

    def get_cached_avatar_path(self, artist_id: int) -> Optional[Path]:
        for ext in (".jpg", ".png", ".webp", ".jpeg"):
            p = _cfg.AVATAR_CACHE_DIR / f"{artist_id}{ext}"
            if p.exists() and p.stat().st_size > 0:
                return p
        return None

    def fetch_artist_avatar_path(self, artist_id: int, fallback_url: str = "") -> Optional[Path]:
        cached = self.get_cached_avatar_path(artist_id)
        if cached:
            return cached
        if fallback_url:
            p = self.download_avatar_to_cache(artist_id, fallback_url)
            if p:
                return p
        if not self.is_logged_in:
            return None
        try:
            res = self.api.user_detail(int(artist_id))
            user = res.get("user") or {}
            url = (user.get("profile_image_urls") or {}).get("medium") or ""
            if url:
                return self.download_avatar_to_cache(artist_id, url)
        except Exception:
            return None
        return None

    def sync_online_bookmarks_incremental(
        self,
        db,
        max_pages: int = 30,
        stop_after_existing: int = 5,
        delay: float = 0.35,
        full: bool = False,
        progress_cb=None,
    ) -> dict:
        """Incrementally sync online Pixiv bookmarks into local SQLite tag cache.

        Pixiv returns bookmarks newest-first. On subsequent syncs we stop early as soon as
        `stop_after_existing` consecutive already-cached bookmark IDs are encountered.
        """
        self._ensure_login()
        existing_ids = set() if full else db.get_online_bookmark_ids()
        next_qs = None
        fetched_pages = 0
        added = 0
        consecutive_existing = 0
        stopped_early = False

        while fetched_pages < max_pages:
            illusts, next_qs = self.fetch_online_feed(mode="bookmarks", next_qs=next_qs)
            fetched_pages += 1
            if not illusts:
                break

            batch_to_save = []
            for il in illusts:
                iid = int(il["illust_id"])
                batch_to_save.append(il)
                if iid in existing_ids:
                    consecutive_existing += 1
                    if not full and existing_ids and consecutive_existing >= stop_after_existing:
                        stopped_early = True
                        break
                else:
                    consecutive_existing = 0
                    added += 1
                    existing_ids.add(iid)

            db.upsert_online_bookmarks_batch(batch_to_save)
            if progress_cb:
                progress_cb(fetched_pages, added, f"已同步第 {fetched_pages} 页，新增 {added} 件收藏…")

            if stopped_early or not next_qs:
                break
            if delay > 0:
                time.sleep(delay)

        from datetime import datetime
        db.set_sync_meta("last_bookmarks_sync", datetime.now().isoformat(timespec="seconds"))
        stats = db.get_online_bookmark_stats()
        return {
            "fetched_pages": fetched_pages,
            "added": added,
            "total": stats["count"],
            "stopped_early": stopped_early,
        }
