import hashlib
import html as html_lib
import re
import threading
import time
from collections import deque

from providers.base import FeedMode, ProviderError, UnavailableIllustError
from providers.booru_base import BooruProviderBase
from source_accounts import SourceAccountConfig


_PIXIV_ARTWORK_RE = re.compile(
    r"pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)", re.I
)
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
        links.append({
            "link_type": "pixiv_illust",
            "external_id": str(pid),
            "url": f"https://www.pixiv.net/artworks/{pid}",
        })
    else:
        match = _PIXIV_ARTWORK_RE.search(post.get("source") or "")
        if match:
            pid = match.group(1)
            links.append({
                "link_type": "pixiv_illust",
                "external_id": pid,
                "url": f"https://www.pixiv.net/artworks/{pid}",
            })
    return links


def extract_artist_links_from_html(html: str):
    links, seen = [], set()
    for match in _PIXIV_USER_RE.finditer(html or ""):
        uid = match.group(1)
        if ("pixiv_user", uid) not in seen:
            seen.add(("pixiv_user", uid))
            links.append({
                "link_type": "pixiv_user",
                "external_id": uid,
                "url": f"https://www.pixiv.net/users/{uid}",
            })
    for match in _PIXIV_STACC_RE.finditer(html or ""):
        slug = match.group(1)
        if ("pixiv_stacc", slug) not in seen:
            seen.add(("pixiv_stacc", slug))
            links.append({
                "link_type": "pixiv_stacc",
                "external_id": slug,
                "url": f"https://www.pixiv.net/stacc/{slug}",
            })
    return links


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


def _parse_current_user(html: str):
    """Parse Danbooru's <body data-current-user-id/name> attributes."""
    uid, name = 0, ""
    text = html or ""
    m = re.search(r'data-current-user-id="(\d+)"', text)
    if m:
        uid = int(m.group(1))
    m = re.search(r'data-current-user-name="([^"]*)"', text)
    if m:
        name = html_lib.unescape(m.group(1)).strip()
    return uid, name


class AutoApiBudgetExceeded(ProviderError):
    """Raised when the hourly official-API request budget is exhausted."""

    abort_auto_download = True


class AutoApiAccessError(ProviderError):
    """Raised when automatic downloads need fresh manual verification/login."""

    abort_auto_download = True


class AutoApiRateLimiter:
    """Thread-safe shared limiter for ATFBooru automatic bulk downloads."""

    def __init__(
        self,
        min_interval: float = 1.0,
        hourly_limit: int = 400,
        clock=None,
        sleep=None,
    ):
        self.min_interval = max(0.0, float(min_interval))
        self.hourly_limit = max(1, int(hourly_limit))
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._lock = threading.Lock()
        self._last_request = None
        self._api_times = deque()

    def _purge(self, now: float):
        cutoff = now - 3600.0
        while self._api_times and self._api_times[0] <= cutoff:
            self._api_times.popleft()

    def acquire(self, api: bool = True):
        with self._lock:
            now = float(self._clock())
            if api:
                self._purge(now)
                if len(self._api_times) >= self.hourly_limit:
                    raise AutoApiBudgetExceeded(
                        "ATFBooru 自动下载已达到每小时 "
                        f"{self.hourly_limit} 次官方 API 请求上限，请稍后再试。"
                    )
            if self._last_request is not None:
                wait = self.min_interval - (now - self._last_request)
                if wait > 0:
                    self._sleep(wait)
                    now = float(self._clock())
            self._last_request = now
            if api:
                self._api_times.append(now)

    def api_requests_last_hour(self) -> int:
        with self._lock:
            self._purge(float(self._clock()))
            return len(self._api_times)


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
    thumbnail_concurrency = 3

    supports_anonymous_browse = True
    supports_bookmarks = True
    supports_follow = True
    supports_following_list = True
    supports_artist_page = True
    supports_tag_update = False
    supports_tag_blacklist = True
    supports_auto_download = True
    auto_download_uses_api = True
    follow_requires_login = False
    LIST_PAGE_SIZE = 24
    AUTO_API_PAGE_LIMIT = 100
    AUTO_API_MIN_INTERVAL = 1.0
    AUTO_API_HOURLY_LIMIT = 400
    _shared_auto_api_limiter = AutoApiRateLimiter(
        min_interval=AUTO_API_MIN_INTERVAL,
        hourly_limit=AUTO_API_HOURLY_LIMIT,
    )

    def __init__(self, proxy: str = "", config=None):
        self._verified = False
        self._verify_lock = threading.RLock()
        self._user_id = 0
        self._profile_checked = False
        self._csrf_token_value = ""
        self._followed = []
        self._blacklist = []
        self._blacklist_loaded = False
        self._blacklist_synced_from_site = False
        super().__init__(proxy=proxy, config=config)
        self._load_local_state()

    def _load_local_state(self):
        if self._account is None:
            return
        try:
            self._user_id = int(self._account.get("user_id", 0) or 0)
            if self._user_id > 0 and self._user_name and "@" not in self._user_name:
                self._profile_checked = True
            self._followed = []
            raw_follows = self._account.get("followed_artists", []) or []
            for a in raw_follows if isinstance(raw_follows, list) else []:
                try:
                    aid = int(a.get("artist_id") or 0)
                    tag = (a.get("tag") or "").strip().lower()
                    if aid and tag:
                        self._followed.append({
                            "artist_id": aid, "tag": tag,
                            "name": a.get("name") or tag.replace("_", " "),
                        })
                        self._artist_tags[aid] = tag
                except Exception:
                    continue
            raw_black = self._account.get("blacklisted_tags", None)
            if raw_black is not None:
                if isinstance(raw_black, str):
                    raw_black = raw_black.splitlines()
                self._blacklist = [str(x).strip() for x in raw_black if str(x).strip()]
                self._blacklist_loaded = True
        except Exception:
            pass

    def apply_account_info(self, info: dict) -> None:
        super().apply_account_info(info)
        info = info or {}
        if info.get("user_id") is not None:
            try:
                self._user_id = int(info.get("user_id") or 0)
            except (TypeError, ValueError):
                self._user_id = 0
        self._csrf_token_value = ""
        self._profile_checked = bool(
            self._logged_in
            and self._user_id > 0
            and self._user_name
            and "@" not in self._user_name
        )

    # ------------------------------------------------------------ anti-bot PoW
    def _has_antibot_cookie(self) -> bool:
        return any(
            c.name == self.COOKIE_NAME and not c.is_expired()
            for c in self._session.cookies
        )

    def _invalidate_access(self):
        for cookie in list(self._session.cookies):
            if cookie.name == self.COOKIE_NAME:
                try:
                    self._session.cookies.clear(
                        cookie.domain, cookie.path, cookie.name
                    )
                except Exception:
                    pass
        self._verified = False

    def _get_auto_limiter(self):
        limiter = getattr(self, "_auto_limiter", None)
        if limiter is not None:
            return limiter
        return type(self)._shared_auto_api_limiter

    def _invalidate_auto_access(self):
        self._invalidate_access()
        try:
            self.persist_cookies()
        except Exception:
            pass

    def _prepare_auto_download_request(self):
        if not self._has_antibot_cookie():
            raise AutoApiAccessError(
                "ATFBooru 自动下载需要有效的反爬验证 Cookie。"
                "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
            )
        self._get_auto_limiter().acquire(api=False)

    def _prepare_auto_media_request(self):
        self._prepare_auto_download_request()

    def _on_auto_media_challenge(self):
        self._invalidate_auto_access()

    def _auto_media_challenge_error(self):
        return AutoApiAccessError(
            "ATFBooru 返回了验证页面而非图片，自动下载已停止。"
            "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
        )

    def _on_auto_media_auth_failure(self, status: int):
        self._invalidate_auto_access()

    def _auto_media_auth_error(self, status: int):
        return AutoApiAccessError(
            f"ATFBooru 图片请求被拒绝（HTTP {status}），自动下载已停止。"
            "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
        )

    def _auto_local_blacklist(self):
        tags = []
        if self._blacklist_loaded:
            tags.extend(self._blacklist)
        if self._account is not None:
            raw = self._account.get("blacklisted_tags", None)
            if raw is not None:
                if isinstance(raw, str):
                    raw = raw.splitlines()
                tags.extend(raw)
        return self._clean_tag_lines(tags)

    @staticmethod
    def _post_tag_set(post: dict):
        tags = set()
        for field in (
            "tag_string",
            "tag_string_artist",
            "tag_string_copyright",
            "tag_string_character",
            "tag_string_general",
            "tag_string_meta",
        ):
            tags.update(str(post.get(field) or "").lower().split())
        return tags

    @staticmethod
    def _close_auto_api_response(resp):
        if resp is None:
            return
        try:
            resp.close()
        except Exception:
            pass

    def _auto_api_get_json(
        self,
        path: str,
        params=None,
        timeout: int = 30,
        retries: int = 3,
    ):
        if not self._has_antibot_cookie():
            raise AutoApiAccessError(
                "ATFBooru 自动下载需要有效的反爬验证 Cookie。"
                "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
            )
        url = (
            path
            if path.startswith("http")
            else f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"
        )
        attempts = max(1, int(retries))
        last_err = None
        for attempt in range(attempts):
            if not self._has_antibot_cookie():
                raise AutoApiAccessError(
                    "ATFBooru 反爬验证 Cookie 已失效。"
                    "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
                )
            self._get_auto_limiter().acquire(api=True)
            try:
                resp = self._session.get(url, params=params, timeout=timeout)
            except self.TRANSIENT_EXCEPTIONS as exc:
                last_err = exc
                if attempt + 1 < attempts:
                    time.sleep(min(4.0, 0.7 * (attempt + 1)))
                    continue
                raise ProviderError(
                    self._network_error_message(exc, attempts)
                ) from exc

            try:
                status = int(resp.status_code)
                if status == 404:
                    raise UnavailableIllustError(
                        "作品不存在或已被删除（HTTP 404）"
                    )
                if status in (401, 403):
                    self._close_auto_api_response(resp)
                    resp = None
                    self._invalidate_auto_access()
                    raise AutoApiAccessError(
                        f"ATFBooru 官方 API 访问被拒绝（HTTP {status}）。"
                        "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
                    )
                ctype = (resp.headers.get("Content-Type") or "").lower()
                try:
                    body_text = resp.text or ""
                except Exception:
                    body_text = ""
                stripped = body_text.lstrip("\ufeff \t\r\n").lower()
                is_html = (
                    "text/html" in ctype
                    or "application/xhtml" in ctype
                    or stripped.startswith(("<!doctype", "<html", "<head"))
                )
                if is_html:
                    self._close_auto_api_response(resp)
                    resp = None
                    self._invalidate_auto_access()
                    raise AutoApiAccessError(
                        "ATFBooru 返回了验证页面而非官方 API 数据，自动下载已停止。"
                        "请先手动打开 ATFBooru 完成验证，并重新登录账号后再试。"
                    )

                if status in (self.TRANSIENT_STATUSES | {421}):
                    if attempt + 1 < attempts:
                        wait = self._retry_after_seconds(resp, attempt)
                        self._close_auto_api_response(resp)
                        resp = None
                        time.sleep(wait)
                        continue

                if status != 200:
                    raise ProviderError(
                        f"ATFBooru 官方 API 请求失败：HTTP {status}"
                    )
                try:
                    return resp.json()
                except Exception as exc:
                    raise ProviderError(
                        f"ATFBooru 官方 API 返回了非 JSON 内容：{exc}"
                    ) from exc
            finally:
                self._close_auto_api_response(resp)
        raise ProviderError(
            self._network_error_message(last_err, attempts)
            if last_err
            else "ATFBooru 官方 API 请求失败"
        )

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
            resp.close()
        except Exception:
            pass
        self._invalidate_access()
        self._ensure_access()
        return self._request("GET", url, params=params, timeout=30, retries=2)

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
        uid, actual_name = _parse_current_user(page)
        if not actual_name:
            try:
                home = self._session.get(base + "/", timeout=30)
                home = self._maybe_recover_response(home, base + "/")
                uid, actual_name = _parse_current_user(home.text or "")
            except Exception:
                pass
        actual_name = actual_name or username
        self._user_name = actual_name
        self._user_id = uid
        self._logged_in = True
        self._profile_checked = bool(actual_name and uid)
        info = {
            "user_name": actual_name, "user_account": actual_name,
            "user_id": uid, "logged_in": True, "cookies": self.export_cookies(),
        }
        if self._account is not None:
            for key, value in info.items():
                self._account.set(key, value, auto_save=False)
            self._account.set("cookies", info["cookies"], auto_save=True)
        self._csrf_token_value = ""
        try:
            self.fetch_site_blacklist()
        except Exception:
            pass
        return info

    # ------------------------------------------------------------ account profile
    def _ensure_user_profile(self) -> bool:
        """Refresh real username / user id from the logged-in page.

        Users may log in with their e-mail address, while favorites search
        (``ordfav:<name>``) requires the actual account username.
        """
        if not self.is_logged_in:
            return False
        if self._profile_checked and self._user_id > 0 and "@" not in self._user_name:
            return True
        text = ""
        try:
            resp = self._get(self.base_url.rstrip("/") + "/", timeout=30)
            if resp.status_code == 200:
                text = resp.text or ""
        except Exception:
            text = ""
        uid, uname = _parse_current_user(text)
        if uid and uname:
            changed = (self._user_name != uname or self._user_id != uid)
            self._user_name = uname
            self._user_id = uid
            self._profile_checked = True
            if self._account is not None and changed:
                for key, value in (
                    ("user_name", uname), ("user_account", uname),
                    ("user_id", uid), ("logged_in", True),
                ):
                    self._account.set(key, value, auto_save=False)
                self._account.set("logged_in", True, auto_save=True)
            return True
        if 'name="session[password]"' in text and "data-current-user-id" not in text:
            self._logged_in = False
            self._csrf_token_value = ""
            self._profile_checked = False
            if self._account is not None:
                self._account.set("logged_in", False, auto_save=True)
            return False
        return self.is_logged_in

    # ------------------------------------------------------------ favorites
    def _get_csrf_token(self, force: bool = False) -> str:
        if self._csrf_token_value and not force:
            return self._csrf_token_value
        resp = self._get(self.base_url.rstrip("/") + "/", timeout=30)
        if resp.status_code != 200:
            raise ProviderError(f"获取 CSRF Token 失败：HTTP {resp.status_code}")
        match = re.search(
            r'<meta\s+name="csrf-token"\s+content="([^"]+)"',
            resp.text or "",
            re.I,
        )
        if not match:
            raise ProviderError("无法解析 ATFBooru CSRF Token，请重新登录后再试")
        self._csrf_token_value = html_lib.unescape(match.group(1))
        return self._csrf_token_value

    def _favorite_action(self, method: str, url: str, data=None, referer: str = ""):
        if not self._ensure_user_profile() or not self.is_logged_in:
            raise ProviderError("请先登录 ATFBooru 账号后再收藏")
        base = self.base_url.rstrip("/")
        headers = {
            "Accept": "text/javascript, application/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": base,
            "Referer": referer or (base + "/"),
        }
        for token_attempt in range(2):
            token = self._get_csrf_token(force=bool(token_attempt))
            request_headers = dict(headers)
            request_headers["X-CSRF-Token"] = token
            resp = self._request(
                method,
                url,
                data=data,
                headers=request_headers,
                timeout=30,
                retries=3,
            )
            if resp.status_code in (401, 403) and token_attempt == 0:
                self._csrf_token_value = ""
                self._profile_checked = False
                if not self._ensure_user_profile() or not self.is_logged_in:
                    break
                continue
            if resp.status_code in (200, 201, 204):
                return
            if resp.status_code == 422:
                raise ProviderError("收藏状态未发生变化，请刷新页面后重试")
            raise ProviderError(f"收藏操作失败：HTTP {resp.status_code}")
        raise ProviderError("收藏失败：ATFBooru 登录状态已失效，请重新登录后再试")

    def add_bookmark(self, illust_id: int, restrict: str = "public") -> None:
        post_id = int(illust_id)
        base = self.base_url.rstrip("/")
        self._favorite_action(
            "POST",
            base + "/favorites.js",
            data={"post_id": post_id},
            referer=f"{base}/posts/{post_id}",
        )

    def remove_bookmark(self, illust_id: int) -> None:
        post_id = int(illust_id)
        base = self.base_url.rstrip("/")
        self._favorite_action(
            "DELETE",
            f"{base}/favorites/{post_id}.js",
            referer=f"{base}/posts/{post_id}",
        )

    # ------------------------------------------------------------ site blacklist
    @staticmethod
    def _clean_tag_lines(tags):
        out, seen = [], set()
        for item in tags or []:
            for line in str(item).splitlines():
                tag = line.strip()
                if tag and tag.lower() not in seen:
                    seen.add(tag.lower())
                    out.append(tag)
        return out

    def get_blacklist_tags(self):
        return list(self._blacklist)

    def set_blacklist_tags(self, tags):
        clean = self._clean_tag_lines(tags)
        self._blacklist = clean
        self._blacklist_loaded = True
        if self._account is not None:
            self._account.set("blacklisted_tags", clean, auto_save=True)

    def _parse_settings_form(self, text: str):
        m = re.search(
            r'<form[^>]*class="[^"]*edit_user[^"]*"[^>]*action="(/users/\d+)"[^>]*>(.*?)</form>',
            text or "", re.S,
        )
        if not m:
            raise ProviderError("无法解析站点设置页表单（登录状态可能已失效）")
        action, form_html = m.group(1), m.group(2)
        tok = ""
        tm = re.search(r'name="authenticity_token"[^>]*value="([^"]+)"', form_html)
        if tm:
            tok = tm.group(1)
        if not tok:
            for tag in re.findall(r"<input[^>]*>", form_html):
                if 'name="authenticity_token"' in tag:
                    vm = re.search(r'value="([^"]+)"', tag)
                    if vm:
                        tok = vm.group(1)
                        break
        if not tok:
            raise ProviderError("无法解析站点设置页 CSRF Token")
        ta = re.search(
            r'<textarea[^>]*name="user\[blacklisted_tags\]"[^>]*>(.*?)</textarea>',
            form_html, re.S,
        )
        raw = html_lib.unescape(ta.group(1)) if ta else ""
        tags = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        return action, tok, tags

    def fetch_site_blacklist(self):
        self._ensure_user_profile()
        if not self.is_logged_in:
            raise ProviderError("请先登录 ATFBooru 账号后再同步黑名单")
        base = self.base_url.rstrip("/")
        resp = self._get(base + "/settings", timeout=30)
        if resp.status_code != 200:
            raise ProviderError(f"获取站点设置失败：HTTP {resp.status_code}")
        try:
            _action, _tok, tags = self._parse_settings_form(resp.text or "")
        except ProviderError:
            raise ProviderError("登录状态已失效，请重新登录 ATFBooru 账号")
        self.set_blacklist_tags(tags)
        self._blacklist_synced_from_site = True
        return list(self._blacklist)

    def update_site_blacklist(self, tags):
        clean = self._clean_tag_lines(tags)
        self._ensure_user_profile()
        if not self.is_logged_in:
            self.set_blacklist_tags(clean)
            raise ProviderError("请先登录 ATFBooru 账号后再同步到站点（已保存到本地）")
        base = self.base_url.rstrip("/")
        resp = self._get(base + "/settings", timeout=30)
        if resp.status_code != 200:
            raise ProviderError(f"获取站点设置失败：HTTP {resp.status_code}")
        try:
            action, token, _current = self._parse_settings_form(resp.text or "")
        except ProviderError:
            raise ProviderError("登录状态已失效，请重新登录 ATFBooru 账号")
        data = {
            "_method": "patch",
            "authenticity_token": token,
            "user[blacklisted_tags]": "\n".join(clean),
        }
        rr = self._session.post(
            base + action, data=data, timeout=30,
            headers={"Referer": base + "/settings", "Origin": base},
        )
        if rr.status_code not in (200, 302, 303):
            raise ProviderError(f"同步黑名单失败：HTTP {rr.status_code}")
        verify = self._get(base + "/settings", timeout=30)
        if verify.status_code != 200:
            raise ProviderError("同步后校验失败，请稍后重试")
        try:
            _a, _t, site_tags = self._parse_settings_form(verify.text or "")
        except ProviderError:
            raise ProviderError("同步后校验失败，请稍后重试")
        if {t.lower() for t in site_tags} != {t.lower() for t in clean}:
            raise ProviderError("站点未接受黑名单更新，请检查标签内容后重试")
        self.set_blacklist_tags(site_tags)
        self._blacklist_synced_from_site = True
        return list(site_tags)

    def _ensure_blacklist_loaded(self):
        if self._blacklist_loaded:
            return
        self._load_local_state()
        if self._blacklist_loaded:
            return
        # Existing logged-in accounts (before blacklist sync existed): pull once.
        if self.is_logged_in:
            self._blacklist_synced_from_site = True
            try:
                self.fetch_site_blacklist()
                return
            except Exception:
                pass
        self._blacklist_loaded = True

    # ------------------------------------------------------------ local follows
    def get_followed_artists(self):
        return [
            {
                "artist_id": int(a["artist_id"]),
                "tag": a["tag"],
                "name": a.get("name") or a["tag"].replace("_", " "),
            }
            for a in self._followed
        ]

    def _save_followed(self):
        if self._account is not None:
            self._account.set(
                "followed_artists", [dict(a) for a in self._followed], auto_save=True
            )

    def is_artist_followed_local(self, artist_id) -> bool:
        aid = int(artist_id or 0)
        return any(int(a["artist_id"]) == aid for a in self._followed)

    def follow_artist(self, artist_id, restrict: str = "public") -> None:
        aid = int(artist_id or 0)
        tag = self._artist_tags.get(aid, "")
        if not tag:
            raise ProviderError("无法确定该画师的标签，请先打开作品详情后再关注")
        if not self.is_artist_followed_local(aid):
            self._followed.append({
                "artist_id": aid, "tag": tag, "name": tag.replace("_", " "),
            })
            self._save_followed()

    def unfollow_artist(self, artist_id) -> None:
        aid = int(artist_id or 0)
        remaining = [a for a in self._followed if int(a["artist_id"]) != aid]
        if len(remaining) != len(self._followed):
            self._followed = remaining
            self._save_followed()

    def get_all_following_artists(self, include_private: bool = True, delay: float = 0.35):
        return [
            {
                "artist_id": int(a["artist_id"]),
                "name": a.get("name") or a["tag"].replace("_", " "),
                "account": a["tag"],
                "avatar_url": "",
            }
            for a in self._followed
        ]

    def fetch_following_artists_page(self, restrict: str = "public", next_qs=None):
        artists = self.get_all_following_artists()
        offset = int((next_qs or {}).get("offset", 0) or 0)
        page = artists[offset:offset + self.LIST_PAGE_SIZE]
        next_cursor = (
            {"offset": offset + self.LIST_PAGE_SIZE}
            if offset + self.LIST_PAGE_SIZE < len(artists) else None
        )
        return page, next_cursor

    # ------------------------------------------------------------ feed / mapping
    def get_feed_modes(self):
        return [
            FeedMode("latest", "最新作品"),
            FeedMode("following", "关注画师新作"),
            FeedMode("following_artists", "关注画师列表"),
            FeedMode("popular", "高分作品"),
            FeedMode("favorites", "我的收藏", requires_login=True),
        ]

    def _post_to_work(
        self,
        post: dict,
        preferred_artist_id=None,
        preferred_artist_name: str = "",
        preferred_artist_account: str = "",
    ):
        if not isinstance(post, dict):
            return None
        if post.get("is_deleted") or post.get("is_banned"):
            return None
        ext = (post.get("file_ext") or "").lower()
        if ext in ("mp4", "webm", "zip", "swf"):
            return None
        iid = int(post.get("id") or 0)
        if not iid:
            return None
        rating = (post.get("rating") or "g").lower()
        x_restrict = 2 if rating == "e" else (1 if rating in ("q", "s") else 0)
        preferred_aid = int(preferred_artist_id or 0)
        preferred_tag = (
            (preferred_artist_account or "").strip().lower().replace(" ", "_")
        )
        if not preferred_tag and preferred_aid:
            preferred_tag = self._artist_tags.get(preferred_aid, "")
        if not preferred_tag and preferred_artist_name:
            preferred_tag = preferred_artist_name.strip().lower().replace(" ", "_")
        if preferred_tag or preferred_aid:
            if preferred_tag:
                artist_account = preferred_tag
                artist_name = (
                    (preferred_artist_name or "").strip()
                    or preferred_tag.replace("_", " ")
                )
            else:
                artist_account = ""
                artist_name = (
                    (preferred_artist_name or "").strip()
                    or f"画师 #{preferred_aid}"
                )
            artist_id = preferred_aid or self.remember_artist(preferred_tag)
            if preferred_tag:
                self.register_artist(artist_id, artist_name, artist_account)
        else:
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
        media_asset = post.get("media_asset") or {}
        variants = {}
        for variant in media_asset.get("variants") or []:
            if not isinstance(variant, dict):
                continue
            kind = str(variant.get("type") or "").strip().lower()
            url = str(variant.get("url") or "").strip()
            if kind and url:
                variants[kind] = url
        file_url = (
            post.get("file_url")
            or variants.get("original")
            or variants.get("sample")
            or ""
        )
        large_url = (
            post.get("large_file_url")
            or variants.get("sample")
            or variants.get("720x720")
            or variants.get("360x360")
            or file_url
            or ""
        )
        preview = (
            post.get("preview_file_url")
            or variants.get("180x180")
            or variants.get("360x360")
            or variants.get("720x720")
            or large_url
            or file_url
            or ""
        )
        if not (preview or large_url or file_url):
            return None
        file_url = file_url or large_url or preview
        try:
            pixiv_id = int(post.get("pixiv_id") or 0)
        except Exception:
            pixiv_id = 0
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
            "origin_url": post.get("source") or "", "pixiv_id": pixiv_id,
            "tags": tags, "thumb_url": preview, "large_url": large_url,
            "original_urls": [file_url] if file_url else [],
            "is_bookmarked": bool(post.get("is_favorited", False)),
            "artist_is_followed": self.is_artist_followed_local(artist_id),
            "artist_avatar_url": "",
        }

    def get_work_links(self, illust):
        post_like = {
            "pixiv_id": illust.get("pixiv_id"),
            "source": illust.get("origin_url") or illust.get("caption", ""),
        }
        return extract_work_links_from_post(post_like)

    def resolve_artist_links(self, artist_id, artist_name="", artist_account=""):
        tag = (artist_account or artist_name or "").strip().lower().replace(" ", "_")
        if not tag:
            return []
        url = self.base_url.rstrip("/") + "/artists/show_or_new"
        try:
            resp = self._get(url, params={"name": tag}, timeout=30)
            if resp.status_code != 200:
                return []
            return extract_artist_links_from_html(resp.text or "")
        except Exception:
            return []

    def get_artist_illusts(
        self,
        artist_id,
        max_pages: int = 0,
        delay: float = 0.35,
        stop_check=None,
        artist_name: str = "",
        artist_account: str = "",
    ):
        aid = int(artist_id or 0)
        tag = (artist_account or "").strip().lower().replace(" ", "_")
        if not tag:
            tag = self._artist_tags.get(aid, "")
        if not tag and artist_name:
            tag = artist_name.strip().lower().replace(" ", "_")
        if not tag:
            return []
        if aid:
            self._artist_tags[aid] = tag

        blacklist = [t.lower() for t in self._auto_local_blacklist()]
        blackset = set(blacklist)
        query_parts = [tag]
        for item in blacklist:
            if not item.startswith("-") and ":" not in item:
                query_parts.append("-" + item)
        query = " ".join(query_parts).strip()
        limit = max(1, int(self.AUTO_API_PAGE_LIMIT))
        results = []
        seen = set()
        page = 1
        while True:
            if stop_check and stop_check():
                break
            if max_pages and page > int(max_pages):
                break
            data = self._auto_api_get_json(
                "/posts.json",
                params={"tags": query, "limit": limit, "page": page},
            )
            if not isinstance(data, list):
                raise ProviderError("ATFBooru 官方 API 返回了意外的作品列表格式")
            for post in data:
                if not isinstance(post, dict):
                    continue
                iid = int(post.get("id") or 0)
                if not iid or iid in seen:
                    continue
                seen.add(iid)
                if blackset and (self._post_tag_set(post) & blackset):
                    continue
                work = self._post_to_work(
                    post,
                    preferred_artist_id=aid,
                    preferred_artist_name=artist_name,
                    preferred_artist_account=tag,
                )
                if work:
                    results.append(work)
            if len(data) < limit:
                break
            if max_pages and page >= int(max_pages):
                break
            page += 1
            if delay > 0:
                time.sleep(delay)
        return results

    def fetch_auto_feed(
        self,
        mode="bookmarks",
        keyword="",
        ranking_mode="",
        search_sort="date_desc",
        artist_id=None,
        artist_name="",
        artist_account="",
        next_qs=None,
    ):
        page = max(1, int((next_qs or {}).get("page", 1) or 1))
        norm_mode = "favorites" if mode == "bookmarks" else (mode or "latest")
        kw = (keyword or "").strip()
        blacklist = [t.lower() for t in self._auto_local_blacklist()]
        blackset = set(blacklist)
        parts = []
        preferred_artist_id = 0
        preferred_artist_name = ""
        preferred_artist_account = ""
        if norm_mode == "favorites":
            username = (self._user_name or "").strip()
            if (
                not self.is_logged_in
                or not self._profile_checked
                or not username
                or "@" in username
            ):
                raise AutoApiAccessError(
                    "ATFBooru 自动下载收藏需要真实登录用户名。"
                    "请重新登录 ATFBooru 账号后再试。"
                )
            parts.append(f"ordfav:{username}")
            if kw:
                parts.append(kw)
        elif norm_mode == "artist":
            tag = (artist_account or "").strip().lower().replace(" ", "_")
            if not tag:
                tag = self.resolve_artist_tag(artist_id, artist_name)
            if not tag:
                return [], None
            preferred_artist_id = int(artist_id or 0)
            preferred_artist_name = artist_name
            preferred_artist_account = tag
            parts.append(tag)
        elif norm_mode == "following":
            tags_list = [
                a["tag"] for a in self.get_followed_artists() if a.get("tag")
            ]
            if not tags_list:
                return [], None
            if len(tags_list) == 1:
                parts.append(tags_list[0])
            else:
                parts.extend("~" + t for t in tags_list)
            if kw:
                parts.append(kw)
        elif norm_mode == "popular":
            parts.append("order:score")
            if kw:
                parts.append(kw)
        elif kw:
            parts.append(kw)
        for item in blacklist:
            if not item.startswith("-") and ":" not in item:
                parts.append("-" + item)
        limit = max(1, int(self.AUTO_API_PAGE_LIMIT))
        params = {"limit": limit, "page": page}
        tags = " ".join(parts).strip()
        if tags:
            params["tags"] = tags
        data = self._auto_api_get_json("/posts.json", params=params)
        if not isinstance(data, list):
            raise ProviderError("ATFBooru 官方 API 返回了意外的作品列表格式")
        items = []
        seen = set()
        for post in data:
            if not isinstance(post, dict):
                continue
            iid = int(post.get("id") or 0)
            if not iid or iid in seen:
                continue
            seen.add(iid)
            if blackset and (self._post_tag_set(post) & blackset):
                continue
            work = self._post_to_work(
                post,
                preferred_artist_id=preferred_artist_id,
                preferred_artist_name=preferred_artist_name,
                preferred_artist_account=preferred_artist_account,
            )
            if not work:
                continue
            if norm_mode == "favorites":
                work["is_bookmarked"] = True
            items.append(work)
        next_cursor = {"page": page + 1} if len(data) >= limit else None
        return items, next_cursor

    def resolve_auto_downloadable_illust(self, illust_or_id):
        if isinstance(illust_or_id, dict):
            return illust_or_id
        iid = int(illust_or_id)
        data = self._auto_api_get_json(f"/posts/{iid}.json")
        work = self._post_to_work(data if isinstance(data, dict) else {})
        if not work:
            raise UnavailableIllustError(f"作品 #{iid} 不存在或是不支持的格式")
        return work

    def fetch_online_feed(self, mode="latest", keyword="", ranking_mode="",
                          search_sort="date_desc", artist_id=None, artist_name="",
                          artist_account="", next_qs=None):
        page = int((next_qs or {}).get("page", 1) or 1)
        kw = (keyword or "").strip()
        norm_mode = "favorites" if mode == "bookmarks" else (mode or "latest")
        self._ensure_blacklist_loaded()
        blacklist = [t.lower() for t in self._clean_tag_lines(self._blacklist)]
        blackset = set(blacklist)
        parts = []
        preferred_artist_id = 0
        preferred_artist_name = ""
        preferred_artist_account = ""
        if norm_mode == "artist":
            tag = (artist_account or "").strip().lower().replace(" ", "_")
            if not tag:
                tag = self.resolve_artist_tag(artist_id, artist_name)
            if not tag:
                return [], None
            preferred_artist_id = int(artist_id or 0)
            preferred_artist_name = artist_name
            preferred_artist_account = tag
            if int(artist_id or 0):
                self._artist_tags[int(artist_id)] = tag
            parts.append(tag)
        elif norm_mode == "following":
            tags_list = [a["tag"] for a in self.get_followed_artists() if a.get("tag")]
            if not tags_list:
                return [], None
            if len(tags_list) == 1:
                parts.append(tags_list[0])
            else:
                parts.extend("~" + t for t in tags_list)
            if kw:
                parts.append(kw)
        elif norm_mode == "favorites":
            if not self._ensure_user_profile():
                raise ProviderError("请先登录 ATFBooru 账号后查看收藏")
            parts.append(f"ordfav:{self._user_name}")
            if kw:
                parts.append(kw)
        elif norm_mode == "popular":
            parts.append("order:score")
            if kw:
                parts.append(kw)
        elif kw:
            parts.append(kw)
        for tag in blacklist:
            if not tag.startswith("-") and ":" not in tag:
                parts.append("-" + tag)
        params = {"limit": self.PAGE_LIMIT, "page": page}
        tags = " ".join(parts).strip()
        if tags:
            params["tags"] = tags
        data = self._get_json("/posts.json", params=params)
        if not isinstance(data, list):
            raise ProviderError("ATFBooru 返回了意外的作品列表格式")
        items = []
        for post in data:
            if blackset:
                post_tags = {t.lower() for t in (post.get("tag_string") or "").split()}
                if post_tags & blackset:
                    continue
            work = self._post_to_work(
                post,
                preferred_artist_id=preferred_artist_id,
                preferred_artist_name=preferred_artist_name,
                preferred_artist_account=preferred_artist_account,
            )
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
