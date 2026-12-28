import hashlib
import re
import threading
import time

from providers.base import FeedMode, ProviderError, UnavailableIllustError
from providers.booru_base import BooruProviderBase
from source_accounts import SourceAccountConfig


def _js_string(html: str, name: str):
    m = re.search(r'const\s+' + name + r'\s*=\s*"([^"]*)"', html)
    return m.group(1) if m else None


def _js_prefix(html: str):
    m = re.search(
        r'const\s+powPrefix\s*=\s*"([^"]*)"\.repeat\((\d+)\)', html
    )
    if m:
        return m.group(1) * int(m.group(2))
    m = re.search(r'const\s+powPrefix\s*=\s*"([^"]*)"', html)
    return m.group(1) if m else None


def _html_hidden_value(html: str, name: str) -> str:
    for tag in re.findall(r"<input[^>]*>", html or ""):
        if f'name="{name}"' in tag:
            m = re.search(r'value="([^"]*)"', tag)
            if m:
                return m.group(1)
    return ""


class ATFBooruProvider(BooruProviderBase):
    """booru.allthefallen.moe (Danbooru-based ATFBooru).

    Access flow:
      1. GET / returns a custom proof-of-work verification page.
      2. Solve sha1(powSeed + ":" + nonce) starting with powPrefix, wait the
         required delay and POST the JSON answer with X-Verification-Challenge.
      3. The server sets the ``atf-anti-bot`` cookie (~7 days); it is persisted
         in data/config.json so manual verification is rarely needed.
      4. Explicit/R-18 posts require a logged-in session cookie obtained by
         POST /session (plain username + password form, no captcha).
    """

    source_id = "atfbooru"
    display_name = "ATFBooru"
    base_url = "https://booru.allthefallen.moe"
    PAGE_LIMIT = 60
    COOKIE_NAME = "atf-anti-bot"

    supports_anonymous_browse = True
    supports_bookmarks = False
    supports_follow = False
    supports_artist_page = True
    supports_tag_update = False

    def __init__(self, proxy: str = "", config=None):
        self._verified = False
        self._verify_lock = threading.Lock()
        super().__init__(proxy=proxy, config=config)

    # ------------------------------------------------------------ anti-bot PoW
    def _has_antibot_cookie(self) -> bool:
        return any(c.name == self.COOKIE_NAME for c in self._session.cookies)

    def _ensure_access(self):
        if self._has_antibot_cookie():
            return
        with self._verify_lock:
            if not self._has_antibot_cookie():
                self._solve_verification()

    def _solve_verification(self):
        base = self.base_url.rstrip("/")
        last_err = None
        for _attempt in range(3):
            try:
                t0 = time.time()
                resp = self._session.get(base + "/", timeout=30)
                html = resp.text or ""
                if "challenge_id" not in html:
                    self.persist_cookies()
                    self._verified = True
                    return
                cid = _js_string(html, "challenge_id")
                gen = _js_string(html, "challenge_generated")
                exp = _js_string(html, "challenge_cookie_expires")
                seed = _js_string(html, "powSeed")
                prefix = _js_prefix(html)
                delay = float(_js_string(html, "delay") or 5)
                if not (cid and seed and prefix is not None):
                    raise ProviderError("无法解析站点人机验证参数")
                nonce = 0
                while True:
                    digest = hashlib.sha1(f"{seed}:{nonce}".encode()).hexdigest()
                    if digest.startswith(prefix):
                        break
                    nonce += 1
                    if nonce > 80_000_000:
                        raise ProviderError("人机验证计算超时")
                wait = delay + 0.6 - (time.time() - t0)
                if wait > 0:
                    time.sleep(wait)
                payload = {
                    "challenge_id": cid, "challenge_generated": gen,
                    "challenge_cookie_expires": exp,
                    "pow_nonce": str(nonce), "pow_hash": digest,
                }
                headers = {
                    "X-Requested-With": "XMLHttpRequest",
                    "X-Verification-Challenge": "1",
                    "Origin": base, "Referer": base + "/",
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "SAMEORIGIN",
                }
                r = self._session.post(base + "/", json=payload, headers=headers, timeout=30)
                if r.status_code == 200 and self._has_antibot_cookie():
                    self.persist_cookies()
                    self._verified = True
                    return
                last_err = f"HTTP {r.status_code}"
            except Exception as e:
                last_err = str(e)
            time.sleep(1.0)
        raise ProviderError(f"ATFBooru 人机验证失败：{last_err or '未知错误'}")

    def _maybe_recover_response(self, resp, url, params=None):
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/html" not in ctype:
            return resp
        try:
            text = resp.text or ""
        except Exception:
            text = ""
        if "challenge_id" not in text and "challenge-checkbox" not in text:
            return resp
        try:
            self._session.cookies.clear(domain=".allthefallen.moe", name=self.COOKIE_NAME)
        except Exception:
            pass
        self._solve_verification()
        return self._session.get(url, params=params, timeout=30)

    # ------------------------------------------------------------ login
    def create_login_dialog(self, account_config, parent=None):
        from ui.booru_login_dialog import BooruLoginDialog
        return BooruLoginDialog(self, account_config, parent)

    def login(self, username: str, password: str) -> dict:
        username = (username or "").strip()
        if not username or not password:
            raise ProviderError("请输入用户名和密码")
        self._ensure_access()
        base = self.base_url.rstrip("/")
        r = self._session.get(base + "/session/new", timeout=30)
        r = self._maybe_recover_response(r, base + "/session/new")
        if r.status_code != 200:
            raise ProviderError(f"无法打开登录页：HTTP {r.status_code}")
        html = r.text or ""
        token = _html_hidden_value(html, "authenticity_token")
        if not token:
            m = re.search(r'name="csrf-token"\s+content="([^"]+)"', html)
            token = m.group(1) if m else ""
        if not token:
            raise ProviderError("无法解析登录表单 CSRF Token")
        data = {
            "authenticity_token": token,
            "session[url]": "/",
            "session[name]": username,
            "session[password]": password,
            "commit": "Login",
        }
        resp = self._session.post(
            base + "/session", data=data, timeout=30,
            headers={"Referer": base + "/session/new", "Origin": base},
        )
        page = resp.text or ""
        if 'name="session[password]"' in page and "/session/logout" not in page:
            raise ProviderError("登录失败：用户名或密码错误，或站点要求额外验证")
        uid = 0
        try:
            users = self._get_json("/users.json", {"search[name]": username, "limit": 5})
            for u in users or []:
                if (u.get("name") or "").lower() == username.lower():
                    uid = int(u.get("id") or 0)
                    break
        except Exception:
            pass
        self._user_name = username
        self._logged_in = True
        info = {
            "user_name": username, "user_account": username,
            "user_id": uid, "logged_in": True, "cookies": self.export_cookies(),
        }
        if self._account is not None:
            for key, value in info.items():
                self._account.set(key, value, auto_save=False)
            self._account.set("cookies", info["cookies"], auto_save=True)
        return info

    # ------------------------------------------------------------ feed / mapping
    def get_feed_modes(self):
        return [
            FeedMode("latest", "最新作品"),
            FeedMode("popular", "高分作品"),
            FeedMode("favorites", "我的收藏", requires_login=True),
        ]

    def _post_to_work(self, post: dict):
        if not isinstance(post, dict):
            return None
        ext = (post.get("file_ext") or "").lower()
        if ext in ("mp4", "webm", "zip", "swf"):
            return None
        iid = int(post.get("id") or 0)
        if not iid:
            return None
        rating = (post.get("rating") or "g").lower()
        x_restrict = 2 if rating == "e" else (1 if rating in ("q", "s") else 0)
        artist_tags = (post.get("tag_string_artist") or "").split()
        if artist_tags:
            primary = artist_tags[0]
            artist_name = primary.replace("_", " ")
            artist_account = primary
        else:
            up = int(post.get("uploader_id") or 0)
            primary = f"uploader_{up}" if up else "unknown"
            artist_name = f"上传者 #{up}" if up else "未知画师"
            artist_account = primary
        artist_id = self.remember_artist(primary)
        tags = []
        seen = set()
        for field in (
            "tag_string_artist", "tag_string_copyright", "tag_string_character",
            "tag_string_general", "tag_string_meta",
        ):
            for tag in (post.get(field) or "").split():
                if tag not in seen:
                    seen.add(tag)
                    tags.append({"name": tag, "translated_name": ""})
        title_bits = (
            (post.get("tag_string_character") or "").split()[:2]
            or (post.get("tag_string_copyright") or "").split()[:2]
        )
        title = " / ".join(b.replace("_", " ") for b in title_bits)
        file_url = post.get("file_url") or ""
        large_url = post.get("large_file_url") or file_url
        preview = post.get("preview_file_url") or large_url
        return {
            "source": self.source_id, "illust_id": iid, "artist_id": artist_id,
            "artist_name": artist_name, "artist_account": artist_account,
            "title": post.get("title") or title, "type": "illust",
            "create_date": (post.get("created_at") or "").replace("T", " ")[:19],
            "page_count": 1,
            "width": int(post.get("image_width") or 0),
            "height": int(post.get("image_height") or 0),
            "total_bookmarks": int(post.get("fav_count") or 0), "total_view": 0,
            "x_restrict": x_restrict, "caption": post.get("source") or "",
            "tags": tags, "thumb_url": preview, "large_url": large_url,
            "original_urls": [file_url] if file_url else [],
            "is_bookmarked": bool(post.get("is_favorited", False)),
            "artist_is_followed": False, "artist_avatar_url": "",
        }

    def fetch_online_feed(self, mode="latest", keyword="", ranking_mode="",
                          search_sort="date_desc", artist_id=None, artist_name="",
                          next_qs=None):
        page = int((next_qs or {}).get("page", 1) or 1)
        kw = (keyword or "").strip()
        parts = []
        if mode == "artist":
            tag = self.resolve_artist_tag(artist_id, artist_name)
            if not tag:
                return [], None
            parts.append(tag)
        elif mode == "favorites":
            if not self.is_logged_in or not self._user_name:
                raise ProviderError("请先登录 ATFBooru 账号后查看收藏")
            parts.append(f"ordfav:{self._user_name}")
            if kw:
                parts.append(kw)
        elif mode == "popular":
            parts.append("order:score")
            if kw:
                parts.append(kw)
        elif kw:
            parts.append(kw)
        params = {"limit": self.PAGE_LIMIT, "page": page}
        tags = " ".join(parts).strip()
        if tags:
            params["tags"] = tags
        data = self._get_json("/posts.json", params=params)
        if not isinstance(data, list):
            raise ProviderError("ATFBooru 返回了意外的作品列表格式")
        items = []
        for post in data:
            work = self._post_to_work(post)
            if work:
                items.append(work)
        next_cursor = {"page": page + 1} if len(data) >= self.PAGE_LIMIT else None
        return items, next_cursor

    def get_illust_detail(self, illust_id: int) -> dict:
        data = self._get_json(f"/posts/{int(illust_id)}.json")
        work = self._post_to_work(data if isinstance(data, dict) else {})
        if not work:
            raise UnavailableIllustError(f"作品 #{illust_id} 不存在或是不支持的格式")
        return work
