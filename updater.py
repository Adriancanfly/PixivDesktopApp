import html
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import quote, unquote, urljoin, urlparse
from urllib.request import getproxies

import requests


GITHUB_API_BASE = "https://api.github.com"
GITHUB_WEB_BASE = "https://github.com"
USER_AGENT = "PixivDesktopApp-Updater"
_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class _GitHubNotFoundError(RuntimeError):
    pass


class _GitHubRateLimitError(RuntimeError):
    pass


class _GitHubNetworkError(RuntimeError):
    pass


def is_frozen_app() -> bool:
    """True when running from a packaged PyInstaller executable."""
    return bool(getattr(sys, "frozen", False))


# In a one-file executable __file__ points into a temporary extraction folder;
# keep updates/ and backups/ next to the .exe instead.
APP_DIR = Path(sys.executable).resolve().parent if is_frozen_app() else Path(__file__).resolve().parent
UPDATES_DIR = APP_DIR / "updates"
BACKUPS_DIR = APP_DIR / "backups"

UPDATES_DIR.mkdir(parents=True, exist_ok=True)
BACKUPS_DIR.mkdir(parents=True, exist_ok=True)

# Never overwrite user data, downloads, virtual env, git metadata, backups, or updates folder
PROTECTED_TOP_DIRS = {
    "data",
    "downloads",
    ".venv",
    "venv",
    ".git",
    "backups",
    "updates",
    "__pycache__",
}
PROTECTED_EXTS = {".db", ".db-wal", ".db-shm"}


def _split_version(version_str: str) -> Tuple[Tuple[int, ...], bool, int]:
    """Parse a version tag like 'v1.14.3' or '1.14.4-beta1'.

    Returns (core_nums, is_stable, prerelease_num).
    Stable releases rank above pre-releases with the same core version.
    """
    raw = (version_str or "").strip().lstrip("vV")
    m = re.match(r"^(\d+(?:\.\d+)*)(?:[-._]?(?:alpha|beta|rc|pre|dev)(\d*))?", raw, re.IGNORECASE)
    if not m:
        nums = re.findall(r"\d+", raw)
        return (tuple(int(n) for n in nums) if nums else (0,)), True, 0
    core = tuple(int(n) for n in m.group(1).split("."))
    has_pre = re.search(r"[-._]?(?:alpha|beta|rc|pre|dev)", raw, re.IGNORECASE) is not None
    if has_pre:
        pre_num = int(m.group(2)) if m.group(2) else 0
        return core, False, pre_num
    return core, True, 0


def parse_version(version_str: str) -> Tuple[int, ...]:
    """Parse a version tag like 'v1.3.0' or '1.2.1' into a comparable tuple of ints."""
    core, _is_stable, _pre = _split_version(version_str)
    return core


def is_newer_version(latest: str, current: str) -> bool:
    l_core, l_stable, l_pre = _split_version(latest)
    c_core, c_stable, c_pre = _split_version(current)
    max_len = max(len(l_core), len(c_core))
    l_pad = l_core + (0,) * (max_len - len(l_core))
    c_pad = c_core + (0,) * (max_len - len(c_core))
    if l_pad != c_pad:
        return l_pad > c_pad
    if l_stable != c_stable:
        return l_stable
    return l_pre > c_pre


def normalize_github_repo(repo_input: str) -> str:
    """Accept 'owner/repo' or full URL 'https://github.com/owner/repo'."""
    s = (repo_input or "").strip().rstrip("/")
    m = re.search(r"github\.com/([^/]+/[^/]+?)(?:\.git)?$", s)
    if m:
        return m.group(1)
    return s


def _normalize_proxy(proxy: str) -> str:
    value = (proxy or "").strip()
    if value and "://" not in value:
        value = "http://" + value
    return value


def _resolve_github_proxies(proxy: str = "") -> dict:
    explicit = _normalize_proxy(proxy)
    if explicit:
        return {"http": explicit, "https": explicit}
    try:
        system = getproxies() or {}
    except Exception:
        system = {}
    http_proxy = _normalize_proxy(system.get("http") or system.get("https") or "")
    https_proxy = _normalize_proxy(system.get("https") or system.get("http") or "")
    result = {}
    if http_proxy:
        result["http"] = http_proxy
    if https_proxy:
        result["https"] = https_proxy
    return result


def _new_github_session(proxy: str = "") -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    proxies = _resolve_github_proxies(proxy)
    if proxies:
        session.proxies.update(proxies)
    return session


def _request_timeout(timeout) -> Tuple[float, float]:
    if isinstance(timeout, tuple):
        return timeout
    try:
        read_timeout = max(1.0, float(timeout))
    except (TypeError, ValueError):
        read_timeout = 15.0
    return (min(10.0, read_timeout), read_timeout)


def _retry_after_seconds(resp) -> Optional[float]:
    headers = getattr(resp, "headers", None) or {}
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, min(float(raw), 5.0))
    except (TypeError, ValueError):
        return None


def _response_text(resp, encoding: str = "utf-8") -> str:
    content = getattr(resp, "content", None)
    if isinstance(content, (bytes, bytearray)) and content:
        return bytes(content).decode(encoding, errors="replace")
    return getattr(resp, "text", "") or ""


def _response_excerpt(resp, limit: int = 240) -> str:
    text = _response_text(resp)
    return " ".join(text.split())[:limit]


def _friendly_request_error(exc: Exception) -> str:
    detail = " ".join(str(exc).split())
    if len(detail) > 180:
        detail = detail[:177] + "..."
    suffix = f"（{detail}）" if detail else ""
    if isinstance(exc, requests.exceptions.ProxyError):
        return f"无法通过代理连接 GitHub，请检查代理地址、端口和代理服务是否正常{suffix}"
    if isinstance(exc, requests.exceptions.SSLError):
        return f"连接 GitHub 的 HTTPS 校验失败，请检查系统时间、证书或代理设置{suffix}"
    if isinstance(exc, requests.exceptions.Timeout):
        return f"连接 GitHub 超时，请检查网络或代理后重试{suffix}"
    if isinstance(exc, (requests.exceptions.InvalidURL, requests.exceptions.MissingSchema)):
        return f"网络请求地址或代理格式无效{suffix}"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return f"连接 GitHub 失败，请检查网络或代理设置{suffix}"
    return f"访问 GitHub 失败{suffix}"


def _close_response(resp):
    close = getattr(resp, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _request_with_retry(
    session,
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout=15,
    stream: bool = False,
    max_attempts: int = 3,
):
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            resp = session.get(
                url,
                headers=headers,
                timeout=_request_timeout(timeout),
                stream=stream,
                allow_redirects=True,
            )
        except requests.exceptions.RequestException as exc:
            if attempt + 1 >= attempts:
                raise _GitHubNetworkError(_friendly_request_error(exc)) from exc
            time.sleep(0.5 * (2 ** attempt))
            continue

        if resp.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
            delay = _retry_after_seconds(resp)
            if delay is None:
                delay = 0.5 * (2 ** attempt)
            _close_response(resp)
            time.sleep(min(delay, 5.0))
            continue
        return resp
    raise _GitHubNetworkError("连接 GitHub 失败，请稍后重试。")


def _local_name(tag: str) -> str:
    return (tag or "").rsplit("}", 1)[-1]


def _html_to_text(raw_html: str) -> str:
    text = raw_html or ""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    for level in range(1, 5):
        text = re.sub(rf"(?i)<h{level}[^>]*>", f"\n{'#' * level} ", text)
        text = re.sub(rf"(?i)</h{level}\s*>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "• ", text)
    text = re.sub(r"(?i)</(p|div|li|tr)\s*>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = html.unescape(text).replace("\r\n", "\n").replace("\r", "\n")
    lines: List[str] = []
    previous_blank = False
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            if lines and not previous_blank:
                lines.append("")
            previous_blank = True
            continue
        lines.append(line)
        previous_blank = False
    return "\n".join(lines).strip()


def _extract_tag_from_url(url: str) -> str:
    match = re.search(r"/releases/tag/([^/?#]+)", url or "")
    return unquote(match.group(1)) if match else ""


def _parse_atom_releases(xml_text: str) -> List[dict]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise RuntimeError("GitHub Releases 订阅源解析失败。") from exc

    entries: List[dict] = []
    for node in root.iter():
        if _local_name(node.tag) != "entry":
            continue
        title = ""
        updated = ""
        link = ""
        content_html = ""
        for child in node:
            name = _local_name(child.tag)
            if name == "title":
                title = "".join(child.itertext()).strip()
            elif name == "updated":
                updated = (child.text or "").strip()
            elif name == "link":
                href = child.attrib.get("href", "")
                rel = child.attrib.get("rel", "alternate")
                if href and (rel in ("alternate", "") or not link):
                    link = href
            elif name == "content":
                content_html = child.text or ""
        tag_name = _extract_tag_from_url(link)
        if not tag_name or not re.match(r"^[vV]?\d", tag_name):
            continue
        entries.append(
            {
                "tag_name": tag_name,
                "release_name": title or tag_name,
                "notes": _html_to_text(content_html),
                "html_url": link or f"{GITHUB_WEB_BASE}/releases/tag/{quote(tag_name, safe='')}",
                "updated": updated,
                "published_at": updated[:10],
            }
        )
    return entries


class _AnchorHrefParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: List[str] = []

    def handle_starttag(self, tag, attrs):
        if (tag or "").lower() != "a":
            return
        for name, value in attrs:
            if (name or "").lower() == "href" and value:
                self.hrefs.append(value)
                break


def _parse_release_assets(html_text: str, clean_repo: str, tag: str) -> Tuple[str, str]:
    parser = _AnchorHrefParser()
    try:
        parser.feed(html_text or "")
    except Exception:
        return "", ""
    repo_prefix = f"/{clean_repo.strip('/').lower()}/releases/download/"
    for raw_href in parser.hrefs:
        href = html.unescape(raw_href or "").strip()
        if not href:
            continue
        absolute = urljoin(GITHUB_WEB_BASE + "/", href).split("#", 1)[0]
        path = urlparse(absolute).path
        path_lower = path.lower()
        if not path_lower.startswith(repo_prefix):
            continue
        asset_name = unquote(path.rsplit("/", 1)[-1])
        if asset_name.lower().endswith(".zip"):
            return absolute, asset_name
    return "", ""


def _codeload_zip_url(clean_repo: str, tag_name: str) -> str:
    return f"{GITHUB_WEB_BASE}/{clean_repo}/archive/refs/tags/{quote(tag_name, safe='')}.zip"


def _fetch_atom_releases(session, clean_repo: str, timeout=15) -> List[dict]:
    url = f"{GITHUB_WEB_BASE}/{clean_repo}/releases.atom"
    resp = _request_with_retry(
        session,
        url,
        headers={"Accept": "application/atom+xml, application/xml;q=0.9, */*;q=0.8"},
        timeout=timeout,
    )
    try:
        if resp.status_code == 404:
            raise _GitHubNotFoundError("GitHub Releases 订阅源不存在 (HTTP 404)")
        if not resp.ok:
            raise RuntimeError(
                f"GitHub Releases 订阅源请求失败 (HTTP {resp.status_code})：{_response_excerpt(resp)}"
            )
        return _parse_atom_releases(_response_text(resp))
    finally:
        _close_response(resp)


def _fetch_latest_web_tag(session, clean_repo: str, timeout=15) -> str:
    url = f"{GITHUB_WEB_BASE}/{clean_repo}/releases/latest"
    try:
        resp = _request_with_retry(
            session,
            url,
            headers={"Accept": "text/html,application/xhtml+xml"},
            timeout=timeout,
            stream=True,
        )
    except _GitHubNetworkError:
        return ""
    try:
        if resp.status_code == 404 or not resp.ok:
            return ""
        final_url = getattr(resp, "url", "") or url
        return _extract_tag_from_url(final_url)
    finally:
        _close_response(resp)


def _fetch_release_assets(session, clean_repo: str, tag: str, timeout=15) -> Tuple[str, str]:
    url = (
        f"{GITHUB_WEB_BASE}/{clean_repo}/releases/expanded_assets/"
        f"{quote(tag, safe='')}"
    )
    resp = _request_with_retry(
        session,
        url,
        headers={"Accept": "text/html,application/xhtml+xml"},
        timeout=timeout,
    )
    try:
        if resp.status_code == 404:
            return "", ""
        if not resp.ok:
            raise RuntimeError(
                f"GitHub Release 资源列表请求失败 (HTTP {resp.status_code})：{_response_excerpt(resp)}"
            )
        return _parse_release_assets(_response_text(resp), clean_repo, tag)
    finally:
        _close_response(resp)


def _api_get_json(session, url: str, timeout=15):
    resp = _request_with_retry(
        session,
        url,
        headers={"Accept": "application/vnd.github+json"},
        timeout=timeout,
    )
    try:
        if resp.status_code == 404:
            raise _GitHubNotFoundError("GitHub API 返回 404")
        if resp.status_code in (403, 429):
            excerpt = _response_excerpt(resp)
            headers = getattr(resp, "headers", None) or {}
            remaining = headers.get("X-RateLimit-Remaining")
            if str(remaining) == "0" or "rate limit" in excerpt.lower():
                raise _GitHubRateLimitError(
                    f"GitHub API 匿名请求已达到限流上限 (HTTP {resp.status_code})"
                )
            raise RuntimeError(
                f"GitHub API 请求失败 (HTTP {resp.status_code})：{excerpt}"
            )
        if not resp.ok:
            raise RuntimeError(
                f"GitHub API 请求失败 (HTTP {resp.status_code})：{_response_excerpt(resp)}"
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise RuntimeError("GitHub API 返回了无法解析的数据。") from exc
    finally:
        _close_response(resp)


def _check_github_update_api(
    clean_repo: str, current_version: str, session, timeout=15
) -> dict:
    data = _api_get_json(
        session, f"{GITHUB_API_BASE}/repos/{clean_repo}/releases/latest", timeout
    )
    tag_name = (data.get("tag_name") or "").strip()
    if not tag_name:
        raise RuntimeError("GitHub Release 缺少版本号。")
    release_name = (data.get("name") or tag_name).strip()
    notes = (data.get("body") or "").strip()
    html_url = data.get("html_url") or f"{GITHUB_WEB_BASE}/{clean_repo}/releases"

    download_url, asset_name = _pick_release_asset(data.get("assets"))
    if not download_url and not is_frozen_app():
        download_url = _codeload_zip_url(clean_repo, tag_name)
        asset_name = f"{clean_repo.replace('/', '_')}_{tag_name}.zip"

    return {
        "repo": clean_repo,
        "has_update": is_newer_version(tag_name, current_version),
        "current_version": current_version,
        "latest_version": tag_name.lstrip("vV") or tag_name,
        "tag_name": tag_name,
        "release_name": release_name,
        "notes": notes,
        "html_url": html_url,
        "download_url": download_url,
        "asset_name": asset_name,
        "source": "api",
    }


def _check_github_update_web(
    clean_repo: str, current_version: str, session, timeout=15
) -> dict:
    entries = _fetch_atom_releases(session, clean_repo, timeout=timeout)
    if not entries:
        raise _GitHubNotFoundError("GitHub Releases 订阅源中没有可用版本")

    tag_name = _fetch_latest_web_tag(session, clean_repo, timeout=timeout)
    if not tag_name:
        stable_entries = [
            entry for entry in entries if _split_version(entry["tag_name"])[1]
        ]
        if not stable_entries:
            raise _GitHubNotFoundError("没有找到稳定版本 Release")
        tag_name = max(
            stable_entries, key=lambda entry: _split_version(entry["tag_name"])
        )["tag_name"]

    entry = next(
        (
            item
            for item in entries
            if item["tag_name"].lower() == tag_name.lower()
        ),
        None,
    )
    download_url, asset_name = _fetch_release_assets(
        session, clean_repo, tag_name, timeout=timeout
    )
    if not download_url and not is_frozen_app():
        download_url = _codeload_zip_url(clean_repo, tag_name)
        asset_name = f"{clean_repo.replace('/', '_')}_{tag_name}.zip"

    return {
        "repo": clean_repo,
        "has_update": is_newer_version(tag_name, current_version),
        "current_version": current_version,
        "latest_version": tag_name.lstrip("vV") or tag_name,
        "tag_name": tag_name,
        "release_name": (entry or {}).get("release_name") or tag_name,
        "notes": (entry or {}).get("notes") or "",
        "html_url": (
            (entry or {}).get("html_url")
            or f"{GITHUB_WEB_BASE}/{clean_repo}/releases/tag/{quote(tag_name, safe='')}"
        ),
        "download_url": download_url,
        "asset_name": asset_name,
        "source": "web",
    }


def _raise_lookup_failure(clean_repo: str, api_exc, web_exc, list_mode: bool):
    if list_mode:
        not_found = (
            f"未在 GitHub 仓库 {clean_repo} 找到任何 Release（请确认仓库名正确且已发布过版本）。"
        )
    else:
        not_found = (
            f"未在 GitHub 仓库 {clean_repo} 找到已发布的 Release"
            "（请确认仓库名正确且已发布至少一个 Release）。"
        )
    if isinstance(api_exc, _GitHubNotFoundError) and isinstance(web_exc, _GitHubNotFoundError):
        raise RuntimeError(not_found) from web_exc
    if isinstance(web_exc, _GitHubNotFoundError):
        raise RuntimeError(not_found) from web_exc
    message = str(web_exc) or "访问 GitHub 失败。"
    if isinstance(api_exc, _GitHubRateLimitError) and "限流" not in message:
        message += "（GitHub API 匿名额度已用尽，回退通道也未能完成请求）"
    raise RuntimeError(message) from web_exc


def check_github_update(
    repo: str, current_version: str, proxy: str = "", timeout: int = 15
) -> dict:
    """Query the latest GitHub Release, falling back to github.com when API is limited."""
    clean_repo = normalize_github_repo(repo)
    if "/" not in clean_repo:
        raise ValueError("GitHub 仓库格式应为：用户名/仓库名（例如 yourname/PixivDesktopApp）")

    with _new_github_session(proxy) as session:
        try:
            return _check_github_update_api(clean_repo, current_version, session, timeout=timeout)
        except Exception as api_exc:
            try:
                return _check_github_update_web(
                    clean_repo, current_version, session, timeout=timeout
                )
            except Exception as web_exc:
                _raise_lookup_failure(clean_repo, api_exc, web_exc, list_mode=False)


def _pick_release_asset(assets) -> Tuple[str, str]:
    """Pick the single release archive asset (it contains both source and the exe)."""
    for asset in assets or []:
        name = asset.get("name") or ""
        if name.lower().endswith(".zip") and asset.get("browser_download_url"):
            return asset["browser_download_url"], name
    return "", ""


def download_github_release_asset(
    download_url: str,
    asset_name: str,
    proxy: str = "",
    progress_cb=None,
    timeout: int = 60,
) -> Path:
    """Download any release asset into updates/ and return its local Path."""
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r'[<>:"/\\|?*]', "_", asset_name or "update.bin")
    dest = UPDATES_DIR / safe_name
    part_path = dest.with_name(dest.name + ".part")
    attempts = 3

    def cleanup_part():
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass

    with _new_github_session(proxy) as session:
        for attempt in range(attempts):
            resp = None
            try:
                resp = session.get(
                    download_url,
                    headers={"Accept": "application/octet-stream, */*"},
                    stream=True,
                    timeout=_request_timeout(timeout),
                    allow_redirects=True,
                )
                status = resp.status_code
                if status in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                    delay = _retry_after_seconds(resp)
                    if delay is None:
                        delay = 0.5 * (2 ** attempt)
                    _close_response(resp)
                    resp = None
                    if progress_cb:
                        progress_cb(0, 0)
                    time.sleep(min(delay, 5.0))
                    continue
                if status == 404:
                    raise RuntimeError("下载更新包失败：文件不存在或已被删除 (HTTP 404)。")
                if status in (403, 429):
                    excerpt = _response_excerpt(resp)
                    suffix = f"：{excerpt}" if excerpt else ""
                    raise RuntimeError(
                        f"下载更新包失败：GitHub 请求被限流 (HTTP {status})，"
                        f"请稍后重试或检查代理设置{suffix}"
                    )
                if not resp.ok:
                    raise RuntimeError(
                        f"下载更新包失败 (HTTP {status})：{_response_excerpt(resp)}"
                    )

                headers = getattr(resp, "headers", None) or {}
                total = int(headers.get("content-length", 0) or 0)
                done = 0
                with open(part_path, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        done += len(chunk)
                        if progress_cb:
                            progress_cb(done, total)
                encoding = str(headers.get("Content-Encoding") or "").lower()
                if total and encoding in ("", "identity") and done < total:
                    raise requests.exceptions.ChunkedEncodingError(
                        f"下载不完整（{done}/{total} 字节）"
                    )
                try:
                    os.replace(part_path, dest)
                except OSError as exc:
                    raise RuntimeError(f"保存更新包失败：{exc}") from exc
                return dest
            except RuntimeError:
                cleanup_part()
                raise
            except requests.exceptions.RequestException as exc:
                cleanup_part()
                if attempt + 1 >= attempts:
                    raise _GitHubNetworkError(
                        "下载更新包失败：" + _friendly_request_error(exc)
                    ) from exc
                if progress_cb:
                    progress_cb(0, 0)
                time.sleep(0.6 * (2 ** attempt))
            except OSError as exc:
                cleanup_part()
                raise RuntimeError(f"保存更新包失败：{exc}") from exc
            finally:
                if resp is not None:
                    _close_response(resp)

    cleanup_part()
    raise _GitHubNetworkError("下载更新包失败：重试多次后仍未完成，请检查网络或代理设置。")


def download_github_release_zip(
    download_url: str,
    asset_name: str,
    proxy: str = "",
    progress_cb=None,
    timeout: int = 60,
) -> Path:
    """Download a release .zip into updates/ and return its local Path."""
    name = asset_name or "update.zip"
    if not name.lower().endswith(".zip"):
        name += ".zip"
    return download_github_release_asset(
        download_url, name, proxy=proxy, progress_cb=progress_cb, timeout=timeout
    )


def extract_exe_from_zip(zip_path: Path, dest_dir: Optional[Path] = None) -> Path:
    """Extract the bundled application (exe + optional _internal folder).

    Release archives contain the application folder built by PyInstaller
    (PixivDesktopApp.exe together with _internal/) next to the source files.
    Only those runtime files are extracted into the staging directory.
    """
    zip_path = Path(zip_path)
    stage_root = Path(dest_dir) if dest_dir is not None else (UPDATES_DIR / "pending_app")
    if stage_root.exists():
        shutil.rmtree(stage_root, ignore_errors=True)
    stage_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            base = name.rsplit("/", 1)[-1]
            if base.lower().endswith(".exe"):
                members.append((base, name, info))
        if not members:
            raise RuntimeError("该压缩包中不包含可执行文件（PixivDesktopApp.exe）。")
        chosen_base, chosen_name, chosen_info = next(
            (item for item in members if item[0].lower() == "pixivdesktopapp.exe"),
            members[0],
        )
        prefix = chosen_name.rsplit("/", 1)[0] + "/" if "/" in chosen_name else ""
        target = stage_root / chosen_base
        with zf.open(chosen_info, "r") as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        # Extract the PyInstaller runtime folder (_internal) next to the exe.
        internal_prefix = prefix + "_internal/"
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if not name.startswith(internal_prefix):
                continue
            rel = name[len(prefix):]
            rel_path = Path(rel)
            if ".." in rel_path.parts or rel_path.is_absolute():
                continue
            dest = stage_root / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return target


def list_pending_update_zips() -> List[Path]:
    """List .zip update packages dropped into the updates/ folder, newest first."""
    if not UPDATES_DIR.exists():
        return []
    zips = [p for p in UPDATES_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".zip"]
    zips.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return zips


def _detect_strip_prefix(zf: zipfile.ZipFile) -> str:
    """If all files inside zip share a single top-level directory (e.g. PixivDesktopApp/), return it."""
    top_dirs = set()
    has_root_file = False
    for info in zf.infolist():
        if info.is_dir():
            continue
        parts = Path(info.filename).parts
        if len(parts) <= 1:
            has_root_file = True
            break
        top_dirs.add(parts[0])
    if not has_root_file and len(top_dirs) == 1:
        return next(iter(top_dirs)) + "/"
    return ""


def _read_version_from_zip(zf: zipfile.ZipFile, prefix: str) -> Optional[str]:
    target = prefix + "version.py"
    try:
        raw = zf.read(target).decode("utf-8", errors="ignore")
        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', raw)
        if m:
            return m.group(1)
    except KeyError:
        pass
    return None


def inspect_update_zip(zip_path: Path) -> dict:
    """Inspect an update zip without modifying anything."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _detect_strip_prefix(zf)
        new_version = _read_version_from_zip(zf, prefix)
        files: List[str] = []
        skipped: List[str] = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            rel = name[len(prefix):] if (prefix and name.startswith(prefix)) else name
            rel = rel.lstrip("/")
            if not rel:
                continue
            top = Path(rel).parts[0]
            if top in PROTECTED_TOP_DIRS or Path(rel).suffix.lower() in PROTECTED_EXTS:
                skipped.append(rel)
                continue
            if ".." in Path(rel).parts:
                skipped.append(rel)
                continue
            files.append(rel)
    return {
        "zip_path": zip_path,
        "new_version": new_version,
        "file_count": len(files),
        "skipped_count": len(skipped),
        "has_requirements": "requirements.txt" in files,
    }


def _read_version_file() -> str:
    """Read APP_VERSION from the on-disk version.py (or empty string)."""
    try:
        raw = (APP_DIR / "version.py").read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', raw)
        if m:
            return m.group(1)
    except OSError:
        pass
    return ""


def _zip_has_runtime_payload(zip_path: Path) -> bool:
    """Return True when the zip contains a packaged exe or PyInstaller runtime."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _detect_strip_prefix(zf)
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            rel = raw_name[len(prefix):] if (prefix and raw_name.startswith(prefix)) else raw_name
            rel = rel.lstrip("/")
            if not rel:
                continue
            rel_path = Path(rel)
            if rel_path.suffix.lower() == ".exe":
                return True
            if rel_path.parts and rel_path.parts[0].lower() == "_internal":
                return True
    return False


def _read_zip_version(zip_path: Path) -> Optional[str]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        return _read_version_from_zip(zf, _detect_strip_prefix(zf))


def _archive_applied_zip(zip_path: Path, timestamp: str):
    try:
        if zip_path.resolve().parent == UPDATES_DIR.resolve():
            applied_dir = BACKUPS_DIR / "applied_zips"
            applied_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(zip_path), str(applied_dir / f"{timestamp}_{zip_path.name}"))
    except Exception:
        pass


def _write_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dest: Path):
    temp_path = dest.with_name(dest.name + ".pixiv_tmp")
    try:
        with zf.open(info, "r") as src, open(temp_path, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.replace(temp_path, dest)
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass


def _write_manifest(backup_dir: Path, payload: dict):
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "manifest.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def _is_runtime_rel_path(rel_path: Path) -> bool:
    if not rel_path.parts:
        return False
    if rel_path.parts[0].lower() == "_internal":
        return True
    return len(rel_path.parts) == 1 and rel_path.suffix.lower() == ".exe"


def _atomic_copy_file(src: Path, dest: Path):
    temp_path = dest.with_name(dest.name + ".pixiv_tmp")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, temp_path)
        os.replace(temp_path, dest)
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass


def _runtime_exe_path() -> Path:
    if is_frozen_app():
        return Path(sys.executable).resolve()
    return (APP_DIR / "PixivDesktopApp.exe").resolve()


def _copy_runtime_snapshot(dest_dir: Path) -> List[str]:
    """Copy the current packaged exe and _internal folder into a backup directory."""
    dest_dir = Path(dest_dir)
    backed_up: List[str] = []
    exe_path = _runtime_exe_path()
    if exe_path.is_file():
        target = dest_dir / exe_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe_path, target)
        backed_up.append(exe_path.name)
    internal = APP_DIR / "_internal"
    if internal.is_dir():
        target_internal = dest_dir / "_internal"
        if target_internal.exists():
            shutil.rmtree(target_internal, ignore_errors=True)
        shutil.copytree(internal, target_internal)
        for file in sorted(target_internal.rglob("*")):
            if file.is_file():
                backed_up.append(file.relative_to(dest_dir).as_posix())
    return backed_up


def _backup_runtime_file_count(backup_dir: Path) -> int:
    count = 0
    if any(p.is_file() for p in backup_dir.glob("*.exe")):
        count += 1
    internal = backup_dir / "_internal"
    if internal.is_dir():
        count += sum(1 for p in internal.rglob("*") if p.is_file())
    return count


def _stage_runtime_from_backup(backup_dir: Path, log_cb=None):
    """Stage an older exe + _internal from a backup for replacement after exit."""
    if not is_frozen_app():
        return None
    exe_name = Path(sys.executable).name
    source_exe: Optional[Path] = None
    for candidate in sorted(backup_dir.glob("*.exe")):
        if not candidate.is_file():
            continue
        if candidate.name.lower() == exe_name.lower():
            source_exe = candidate
            break
        if source_exe is None:
            source_exe = candidate
    if source_exe is None:
        raise RuntimeError("备份中没有可执行文件，无法安全替换打包版程序。")

    stage_dir = UPDATES_DIR / "pending_app"
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged_exe = stage_dir / exe_name
    shutil.copy2(source_exe, staged_exe)
    source_internal = backup_dir / "_internal"
    if source_internal.is_dir():
        shutil.copytree(source_internal, stage_dir / "_internal")
    stage_exe_update(staged_exe, log_cb=log_cb)
    return staged_exe


def apply_update_zip(
    zip_path: Path,
    log_cb=None,
) -> Tuple[dict, bool]:
    """Apply an update zip safely with automatic backup.

    Returns (summary_dict, requirements_changed).
    """
    def log(msg: str):
        if log_cb:
            log_cb(msg)

    zip_path = Path(zip_path)
    if not zip_path.exists():
        raise FileNotFoundError(f"找不到更新包：{zip_path}")

    frozen = is_frozen_app()
    has_runtime_payload = _zip_has_runtime_payload(zip_path)
    if frozen and not has_runtime_payload:
        raise RuntimeError(
            "当前是打包版程序，所选压缩包不包含可执行文件（PixivDesktopApp.exe），无法安装。"
            "请下载 Releases 中完整的更新包。"
        )

    req_before = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
    from_version = _read_version_file()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = BACKUPS_DIR / f"backup_{timestamp}"
    suffix = 1
    while backup_dir.exists():
        suffix += 1
        backup_dir = BACKUPS_DIR / f"backup_{timestamp}_{suffix}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    updated_files: List[str] = []
    created_files: List[str] = []
    skipped_files: List[str] = []
    runtime_backup: List[str] = []
    source_updated_count = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _detect_strip_prefix(zf)
        new_version = _read_version_from_zip(zf, prefix)
        log(f"解析更新包：{zip_path.name}（目标版本：{new_version or '增量补丁'}）")

        if frozen:
            log("检测到打包版运行文件，将采用退出后替换方式，不直接覆盖正在运行的程序。")
            log("正在从更新包提取新版本程序文件…")
            exe_path = extract_exe_from_zip(zip_path)
            log("正在备份当前程序与运行库…")
            runtime_backup = _copy_runtime_snapshot(backup_dir)
            updated_files.extend(runtime_backup)
            log("正在准备延迟替换脚本（退出后自动替换并重启）…")
            stage_exe_update(exe_path, log_cb=log_cb)

        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            rel = raw_name[len(prefix):] if (prefix and raw_name.startswith(prefix)) else raw_name
            rel = rel.lstrip("/")
            if not rel:
                continue

            rel_path = Path(rel)
            if stat.S_ISLNK(info.external_attr >> 16):
                skipped_files.append(rel)
                continue
            if ".." in rel_path.parts or rel_path.is_absolute():
                skipped_files.append(rel)
                continue
            if rel_path.parts[0] in PROTECTED_TOP_DIRS or rel_path.suffix.lower() in PROTECTED_EXTS:
                skipped_files.append(rel)
                continue
            if _is_runtime_rel_path(rel_path) or (not frozen and rel_path.suffix.lower() == ".exe"):
                if not frozen:
                    skipped_files.append(rel)
                continue

            dest = (APP_DIR / rel_path).resolve()
            try:
                dest.relative_to(APP_DIR.resolve())
            except ValueError:
                skipped_files.append(rel)
                continue
            existed = dest.exists()
            if existed:
                bkp = backup_dir / rel_path
                bkp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, bkp)

            dest.parent.mkdir(parents=True, exist_ok=True)
            _write_zip_member(zf, info, dest)
            if existed:
                updated_files.append(rel_path.as_posix())
                source_updated_count += 1
            else:
                created_files.append(rel_path.as_posix())
                source_updated_count += 1

    if frozen:
        log(
            f"已备份 {len(runtime_backup)} 个当前程序/运行库文件，"
            f"更新 {source_updated_count} 个源文件，跳过受保护文件 {len(skipped_files)} 个。"
        )
        log("新版本程序文件已就绪，重启后自动替换正在运行的程序与 _internal 运行库。")
    else:
        log(f"已更新 {len(updated_files)} 个文件，跳过受保护文件 {len(skipped_files)} 个。")
    log(f"原文件已备份至：{backup_dir}")

    req_after = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
    req_changed = req_after != req_before and bool(req_after)

    if req_changed and frozen:
        log("检测到 requirements.txt 有变化；打包版依赖随 _internal 一起替换，无需单独安装。")
    elif req_changed:
        log("检测到 requirements.txt 有变化，正在同步依赖…")
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(APP_DIR / "requirements.txt")],
                check=True,
                capture_output=True,
                text=True,
                timeout=300,
            )
            log("依赖更新完成。")
        except Exception as e:
            log(f"依赖自动安装提示：{e}（重启时可重新运行 run.bat 或手动安装）")

    to_version = _read_version_file() or new_version or from_version
    _write_manifest(
        backup_dir,
        {
            "kind": "update",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "from_version": from_version,
            "to_version": to_version,
            "source_zip": zip_path.name,
            "updated_files": updated_files,
            "created_files": created_files,
            "skipped_files": skipped_files,
            "requirements_changed": req_changed,
            "method": "exe_replace" if frozen else "direct",
            "runtime_backup": bool(frozen and runtime_backup),
        },
    )

    _archive_applied_zip(zip_path, timestamp)

    summary = {
        "updated_count": len(updated_files),
        "created_count": len(created_files),
        "skipped_count": len(skipped_files),
        "backup_dir": str(backup_dir),
        "new_version": new_version,
        "from_version": from_version,
        "to_version": to_version,
        "method": "exe_replace" if frozen else "direct",
    }
    if frozen:
        summary["updated_count"] = source_updated_count + 1
        summary["pending_exe"] = str(Path(sys.executable).resolve())
    return summary, (req_changed and not frozen)


# =============================================================================
# Version rollback
# =============================================================================

def _list_github_releases_api(
    clean_repo: str,
    current_version: str,
    session,
    *,
    timeout: int = 15,
    per_page: int = 50,
    max_items: int = 30,
) -> List[dict]:
    data = _api_get_json(
        session,
        f"{GITHUB_API_BASE}/repos/{clean_repo}/releases?per_page={int(per_page)}",
        timeout=timeout,
    )
    releases: List[dict] = []
    for item in data or []:
        if item.get("draft"):
            continue
        tag_name = (item.get("tag_name") or "").strip()
        if not tag_name or not re.match(r"^[vV]?\d", tag_name):
            continue
        if not is_newer_version(current_version, tag_name):
            continue

        download_url, asset_name = _pick_release_asset(item.get("assets"))
        has_asset = bool(download_url)
        if not download_url and not is_frozen_app():
            download_url = _codeload_zip_url(clean_repo, tag_name)
            asset_name = f"{clean_repo.replace('/', '_')}_{tag_name}.zip"

        releases.append(
            {
                "repo": clean_repo,
                "tag_name": tag_name,
                "version": tag_name.lstrip("vV") or tag_name,
                "release_name": (item.get("name") or tag_name).strip(),
                "notes": (item.get("body") or "").strip(),
                "html_url": item.get("html_url") or f"{GITHUB_WEB_BASE}/{clean_repo}/releases",
                "published_at": (item.get("published_at") or "")[:10],
                "prerelease": bool(item.get("prerelease")),
                "download_url": download_url,
                "asset_name": asset_name,
                "has_asset": has_asset,
            }
        )
        if len(releases) >= max_items:
            break

    releases.sort(key=lambda r: _split_version(r["tag_name"]), reverse=True)
    return releases


def _list_github_releases_web(
    clean_repo: str,
    current_version: str,
    session,
    *,
    timeout: int = 15,
    max_items: int = 30,
) -> List[dict]:
    entries = _fetch_atom_releases(session, clean_repo, timeout=timeout)
    candidates = [
        entry
        for entry in entries
        if re.match(r"^[vV]?\d", entry["tag_name"])
        and is_newer_version(current_version, entry["tag_name"])
    ]
    candidates.sort(key=lambda entry: _split_version(entry["tag_name"]), reverse=True)

    releases: List[dict] = []
    for entry in candidates[:max_items]:
        tag_name = entry["tag_name"]
        download_url, asset_name = _fetch_release_assets(
            session, clean_repo, tag_name, timeout=timeout
        )
        has_asset = bool(download_url)
        if not download_url and not is_frozen_app():
            download_url = _codeload_zip_url(clean_repo, tag_name)
            asset_name = f"{clean_repo.replace('/', '_')}_{tag_name}.zip"
        releases.append(
            {
                "repo": clean_repo,
                "tag_name": tag_name,
                "version": tag_name.lstrip("vV") or tag_name,
                "release_name": entry.get("release_name") or tag_name,
                "notes": entry.get("notes") or "",
                "html_url": entry.get("html_url")
                or f"{GITHUB_WEB_BASE}/{clean_repo}/releases/tag/{quote(tag_name, safe='')}",
                "published_at": entry.get("published_at") or "",
                "prerelease": not _split_version(tag_name)[1],
                "download_url": download_url,
                "asset_name": asset_name,
                "has_asset": has_asset,
            }
        )
    return releases


def list_github_releases(
    repo: str,
    current_version: str,
    proxy: str = "",
    timeout: int = 15,
    per_page: int = 50,
    max_items: int = 30,
) -> List[dict]:
    """List GitHub Releases that are older than ``current_version`` (newest first)."""
    clean_repo = normalize_github_repo(repo)
    if "/" not in clean_repo:
        raise ValueError("GitHub 仓库格式应为：用户名/仓库名（例如 yourname/PixivDesktopApp）")

    with _new_github_session(proxy) as session:
        try:
            return _list_github_releases_api(
                clean_repo,
                current_version,
                session,
                timeout=timeout,
                per_page=per_page,
                max_items=max_items,
            )
        except Exception as api_exc:
            try:
                return _list_github_releases_web(
                    clean_repo,
                    current_version,
                    session,
                    timeout=timeout,
                    max_items=max_items,
                )
            except Exception as web_exc:
                _raise_lookup_failure(clean_repo, api_exc, web_exc, list_mode=True)
                return []


def _backup_dirs() -> List[Path]:
    if not BACKUPS_DIR.exists():
        return []
    result = []
    for p in BACKUPS_DIR.iterdir():
        if not p.is_dir():
            continue
        if p.name.startswith("backup_") or p.name.startswith("pre_rollback_"):
            result.append(p)
    return result


def inspect_backup(backup_dir: Path) -> dict:
    """Read a backup snapshot's manifest (legacy backups without manifest still work)."""
    backup_dir = Path(backup_dir)
    if not backup_dir.is_dir():
        raise FileNotFoundError(f"找不到备份目录：{backup_dir}")

    manifest = {}
    manifest_file = backup_dir / "manifest.json"
    if manifest_file.is_file():
        try:
            loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError):
            manifest = {}

    if manifest:
        updated = [str(x) for x in (manifest.get("updated_files") or [])]
        created = [str(x) for x in (manifest.get("created_files") or [])]
        kind = str(manifest.get("kind") or "update")
        created_at = str(manifest.get("created_at") or "")
        from_version = str(manifest.get("from_version") or "")
        to_version = str(manifest.get("to_version") or "")
        source_zip = str(manifest.get("source_zip") or "")
    else:
        # Legacy backup produced by older versions: every file is an overwritten file.
        updated = []
        for f in sorted(backup_dir.rglob("*")):
            if f.is_file():
                rel = f.relative_to(backup_dir).as_posix()
                if rel == "manifest.json":
                    continue
                updated.append(rel)
        created = []
        kind = "legacy"
        try:
            mtime = datetime.fromtimestamp(backup_dir.stat().st_mtime)
            created_at = mtime.isoformat(timespec="seconds")
        except OSError:
            created_at = ""
        from_version = ""
        to_version = ""
        source_zip = ""

    if not created_at:
        try:
            created_at = datetime.fromtimestamp(backup_dir.stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            created_at = ""

    return {
        "name": backup_dir.name,
        "path": str(backup_dir),
        "kind": kind,
        "created_at": created_at,
        "from_version": from_version,
        "to_version": to_version,
        "source_zip": source_zip,
        "updated_files": updated,
        "created_files": created,
        "updated_count": len(updated),
        "created_count": len(created),
        "has_manifest": bool(manifest),
    }


def list_backups() -> List[dict]:
    """List local backup snapshots, newest first."""
    entries = []
    for backup_dir in _backup_dirs():
        try:
            entries.append(inspect_backup(backup_dir))
        except Exception:
            continue
    entries.sort(key=lambda e: (e.get("created_at") or "", e.get("name") or ""), reverse=True)
    return entries


def _safe_relative_path(rel: str) -> Optional[Path]:
    rel_path = Path(str(rel).replace("\\", "/"))
    if not rel_path.parts or rel_path.is_absolute():
        return None
    if ".." in rel_path.parts:
        return None
    if rel_path.parts[0] in PROTECTED_TOP_DIRS:
        return None
    if rel_path.suffix.lower() in PROTECTED_EXTS:
        return None
    return rel_path


def _prune_empty_dirs(start: Path):
    root = APP_DIR.resolve()
    current = start
    try:
        current = current.resolve()
    except OSError:
        return
    while current != root and root in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _backup_target_path(pre_dir: Path, rel_path: Path, app_root: Path) -> Optional[Path]:
    dest = (APP_DIR / rel_path).resolve()
    try:
        dest.relative_to(app_root)
    except ValueError:
        return None
    return dest


def rollback_from_backup(backup_dir: Path, log_cb=None) -> dict:
    """Restore a local backup snapshot.

    The current files are first snapshotted into ``backups/pre_rollback_*`` so the
    rollback itself can be undone from the UI / independent rollback tool.
    """
    def log(msg: str):
        if log_cb:
            log_cb(msg)

    backup_dir = Path(backup_dir)
    info = inspect_backup(backup_dir)
    app_root = APP_DIR.resolve()
    current_version = _read_version_file()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    pre_dir = BACKUPS_DIR / f"pre_rollback_{timestamp}"
    suffix = 1
    while pre_dir.exists():
        suffix += 1
        pre_dir = BACKUPS_DIR / f"pre_rollback_{timestamp}_{suffix}"
    pre_dir.mkdir(parents=True, exist_ok=True)

    req_before = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
    pre_updated: List[str] = []
    pre_created: List[str] = []
    restored = 0
    deleted = 0
    errors: List[str] = []
    runtime_staged = False
    runtime_restore_count = 0

    label = f"备份 {backup_dir.name}"
    if info.get("to_version"):
        label += f"（回退至 v{info['to_version']}）"
    log(f"开始回退：{label}")

    backup_has_runtime = (
        (backup_dir / "_internal").is_dir()
        or any(p.is_file() for p in backup_dir.glob("*.exe"))
    )
    if backup_has_runtime:
        if is_frozen_app():
            log("检测到备份包含打包版程序文件，将采用退出后替换方式还原。")
            try:
                pre_runtime = _copy_runtime_snapshot(pre_dir)
                pre_updated.extend(pre_runtime)
                _stage_runtime_from_backup(backup_dir, log_cb=log)
                runtime_staged = True
                runtime_restore_count = _backup_runtime_file_count(backup_dir)
            except Exception as e:
                errors.append(f"打包版程序还原准备失败：{e}")
        else:
            log("当前为源码模式，忽略备份中的打包版程序文件。")

    # 1) Restore files that existed before the update / rollback.
    for rel in info.get("updated_files") or []:
        rel_path = _safe_relative_path(rel)
        if rel_path is None:
            errors.append(f"跳过不安全的路径：{rel}")
            continue
        if _is_runtime_rel_path(rel_path):
            if not backup_has_runtime:
                log(f"备份中缺少文件，跳过：{rel}")
            continue
        src = backup_dir / rel_path
        if not src.is_file():
            log(f"备份中缺少文件，跳过：{rel}")
            continue
        dest = _backup_target_path(pre_dir, rel_path, app_root)
        if dest is None:
            errors.append(f"跳过越界路径：{rel}")
            continue
        try:
            if dest.exists():
                snap = pre_dir / rel_path
                snap.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, snap)
                pre_updated.append(rel_path.as_posix())
            else:
                pre_created.append(rel_path.as_posix())
            _atomic_copy_file(src, dest)
            restored += 1
        except OSError as e:
            errors.append(f"还原失败 {rel}：{e}")

    # 2) Remove files that were newly created by the reverted update.
    for rel in info.get("created_files") or []:
        rel_path = _safe_relative_path(rel)
        if rel_path is None:
            continue
        if _is_runtime_rel_path(rel_path):
            continue
        dest = _backup_target_path(pre_dir, rel_path, app_root)
        if dest is None:
            continue
        try:
            if dest.exists() and dest.is_file():
                snap = pre_dir / rel_path
                snap.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, snap)
                pre_updated.append(rel_path.as_posix())
                dest.unlink()
                deleted += 1
                _prune_empty_dirs(dest.parent)
        except OSError as e:
            errors.append(f"删除新增文件失败 {rel}：{e}")

    restored += runtime_restore_count
    log(f"已还原 {restored} 个文件，移除 {deleted} 个更新时新增的文件。")
    for msg in errors[:12]:
        log(f"提示：{msg}")

    # 3) Snapshot current state so the rollback can be undone.
    _write_manifest(
        pre_dir,
        {
            "kind": "pre_rollback",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "from_version": current_version,
            "to_version": _read_version_file(),
            "source_zip": "",
            "rolled_back_backup": backup_dir.name,
            "updated_files": pre_updated,
            "created_files": pre_created,
            "skipped_files": [],
            "runtime_backup": bool(runtime_staged and pre_updated),
        },
    )
    log(f"回退前的当前版本已备份至：{pre_dir}（可再次回退恢复）")

    # 4) Sync dependencies when requirements.txt was restored to an older version.
    req_after = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
    if req_after != req_before and req_after and not is_frozen_app():
        log("检测到 requirements.txt 已恢复为旧版本，正在同步依赖…")
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(APP_DIR / "requirements.txt")],
                check=True,
                capture_output=True,
                text=True,
                timeout=300,
            )
            log("依赖同步完成。")
        except Exception as e:
            log(f"依赖自动安装提示：{e}（可重新运行 run.bat 或手动安装）")
    elif req_after != req_before and req_after and is_frozen_app():
        log("检测到 requirements.txt 已变化；打包版依赖随 _internal 一起还原，无需单独安装。")

    to_version = _read_version_file()
    log(f"回退完成，当前版本：{('v' + to_version) if to_version else '未知'}")

    summary = {
        "backup_name": backup_dir.name,
        "restored_count": restored,
        "deleted_count": deleted,
        "from_version": current_version,
        "to_version": to_version,
        "pre_rollback_backup": str(pre_dir),
        "errors": errors,
    }
    if runtime_staged:
        summary["method"] = "exe_replace"
        summary["pending_exe"] = str(Path(sys.executable).resolve())
    return summary


def apply_rollback_zip(zip_path: Path, log_cb=None):
    """Install an offline older-version zip as a rollback.

    Current files are backed up automatically (``backups/backup_*``), so the
    operation can itself be reverted from the backup list.
    """
    def log(msg: str):
        if log_cb:
            log_cb(msg)

    log("正在使用离线回退包：当前版本会先自动备份，可随时再次回退恢复。")
    summary, req_changed = apply_update_zip(Path(zip_path), log_cb=log_cb)
    summary = dict(summary)
    if summary.get("method") == "exe_replace":
        summary["source"] = "offline_zip"
    else:
        summary["method"] = "offline_zip"
    return summary, req_changed


_PENDING_RELAUNCH_SCRIPT: Optional[Path] = None


def stage_exe_update(new_exe_path: Path, log_cb=None) -> dict:
    """Stage a downloaded application build to replace the running frozen app.

    Supports the onedir layout (PixivDesktopApp.exe + _internal/).  The actual
    swap happens in a tiny batch script after this process exits (Windows
    locks running executables), so the app can update itself without any
    external Python installation.
    """
    global _PENDING_RELAUNCH_SCRIPT

    def log(msg: str):
        if log_cb is not None:
            log_cb(msg)

    if not is_frozen_app():
        raise RuntimeError("当前是源码运行模式，无法使用 exe 覆盖更新。")
    target = Path(sys.executable).resolve()
    source = Path(new_exe_path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"找不到新的程序文件：{source}")
    if source == target:
        raise RuntimeError("新版本文件与当前程序相同。")
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    stage_dir = UPDATES_DIR / "pending_app"
    if source.parent.resolve() != stage_dir.resolve():
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        log("正在准备新版本程序文件…")
        shutil.copyfile(source, stage_dir / target.name)
        sibling_internal = source.parent / "_internal"
        if sibling_internal.is_dir():
            log("正在准备运行库文件（_internal）…")
            shutil.copytree(sibling_internal, stage_dir / "_internal")

    script = UPDATES_DIR / "apply_update.cmd"
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f'set "TARGET_DIR={target.parent}"',
        f'set "STAGE_DIR={stage_dir}"',
        f'set "EXE_NAME={target.name}"',
        'set "TRIES=0"',
        "ping -n 2 127.0.0.1 >nul",
        ":retry_copy",
        'copy /Y "%STAGE_DIR%\\%EXE_NAME%" "%TARGET_DIR%\\%EXE_NAME%" >nul 2>nul',
        "if not errorlevel 1 goto copy_ok",
        "set /a TRIES+=1",
        "if %TRIES% GEQ 30 goto failed",
        "ping -n 2 127.0.0.1 >nul",
        "goto retry_copy",
        ":copy_ok",
        'set "TRIES=0"',
        'if not exist "%STAGE_DIR%\\_internal" goto launch',
        ":retry_internal",
        'robocopy "%STAGE_DIR%\\_internal" "%TARGET_DIR%\\_internal" /MIR /NFL /NDL /NJH /NJS /NP >nul',
        "if not errorlevel 8 goto launch",
        "set /a TRIES+=1",
        "if %TRIES% GEQ 30 goto failed",
        "ping -n 2 127.0.0.1 >nul",
        "goto retry_internal",
        ":launch",
        'start "" "%TARGET_DIR%\\%EXE_NAME%"',
        'rmdir /s /q "%STAGE_DIR%" >nul 2>nul',
        'del "%~f0" >nul 2>nul',
        "exit /b 0",
        ":failed",
        'echo Update failed at %DATE% %TIME% > "%STAGE_DIR%\\..\\apply_update_failed.txt"',
        'start "" "%TARGET_DIR%\\%EXE_NAME%"',
        "exit /b 1",
    ]
    script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    _PENDING_RELAUNCH_SCRIPT = script
    log("新版本已就绪，退出后会自动替换程序与运行库并重新启动。")
    return {
        "new_version": "",
        "updated_count": 1,
        "created_count": 0,
        "errors": [],
        "method": "exe_replace",
        "pending_exe": str(target),
    }


def restart_app(before_exit=None):
    """Restart the current application cleanly (source or packaged build)."""
    global _PENDING_RELAUNCH_SCRIPT
    if before_exit is not None:
        try:
            before_exit()
        except Exception:
            pass
    if is_frozen_app():
        script = _PENDING_RELAUNCH_SCRIPT
        _PENDING_RELAUNCH_SCRIPT = None
        if script is not None and Path(script).is_file():
            flags = 0
            if sys.platform.startswith("win"):
                flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
                    subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
                )
            subprocess.Popen(
                ["cmd", "/c", str(script)],
                cwd=str(Path(script).parent),
                creationflags=flags,
                close_fds=True,
            )
        os._exit(0)
    main_script = str(APP_DIR / "main.py")
    subprocess.Popen([sys.executable, main_script], cwd=str(APP_DIR))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)
