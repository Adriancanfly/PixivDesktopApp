#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立版本回退工具（仅依赖 Python 标准库）。

主程序无法打开时也能运行：双击 rollback.bat 或直接执行：

    python rollback_tool.py            # 图形界面（tkinter 不可用时自动切换为控制台菜单）
    python rollback_tool.py --cli      # 强制控制台菜单
    python rollback_tool.py --list     # 列出当前版本与本地备份
    python rollback_tool.py --restore 备份目录名或路径
    python rollback_tool.py --zip 旧版本.zip
    python rollback_tool.py --online-tag v1.15.0
    python rollback_tool.py --help

本工具不导入主程序任何模块，与 updater.py 共用同一套备份目录与备份清单
（backups/ 与 manifest.json）格式：

* 线上回退：从 GitHub Releases 拉取早于当前版本的发行包并覆盖安装；
* 线下回退：恢复 backups/ 中的本地备份快照，或安装本地旧版本 / 旧更新 zip；
* 每次回退（或安装）前都会先备份当前文件到 backups/pre_rollback_* 或 backups/backup_*，
  因此回退本身也可以再次回退恢复；
* 永远跳过受保护的 data/、downloads/、.venv/ 等目录与 .db 数据库文件。
"""
from __future__ import annotations

import html
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, List, Optional

APP_DIR = Path(__file__).resolve().parent
BACKUPS_DIR = APP_DIR / "backups"
UPDATES_DIR = APP_DIR / "updates"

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
DEFAULT_REPO = "Adriancanfly/PixivDesktopApp"
GITHUB_API_BASE = "https://api.github.com"
GITHUB_WEB_BASE = "https://github.com"
USER_AGENT = "PixivDesktopApp-RollbackTool"
_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}

LogFn = Optional[Callable[[str], None]]


class _GitHubNotFoundError(RuntimeError):
    pass


class _GitHubRateLimitError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------
def _log(log: LogFn, msg: str):
    if log is not None:
        try:
            log(msg)
        except Exception:
            pass


def read_version_file() -> str:
    try:
        raw = (APP_DIR / "version.py").read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', raw)
        if m:
            return m.group(1)
    except OSError:
        pass
    return ""


def read_repo() -> str:
    try:
        raw = (APP_DIR / "version.py").read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'UPDATE_GITHUB_REPO\s*=\s*["\']([^"\']+)["\']', raw)
        if m:
            repo = m.group(1).strip().rstrip("/")
            repo_m = re.search(r"github\.com/([^/]+/[^/]+?)(?:\.git)?$", repo)
            return repo_m.group(1) if repo_m else repo
    except OSError:
        pass
    return DEFAULT_REPO


def split_version(version_str: str):
    """Return (core_tuple, is_stable, prerelease_number) like updater.py."""
    raw = (version_str or "").strip().lstrip("vV")
    m = re.match(
        r"^(\d+(?:\.\d+)*)(?:[-._]?(?:alpha|beta|rc|pre|dev)(\d*))?", raw, re.IGNORECASE
    )
    if not m:
        nums = re.findall(r"\d+", raw)
        return (tuple(int(n) for n in nums) if nums else (0,)), True, 0
    core = tuple(int(n) for n in m.group(1).split("."))
    has_pre = re.search(r"[-._]?(?:alpha|beta|rc|pre|dev)", raw, re.IGNORECASE) is not None
    if has_pre:
        pre_num = int(m.group(2)) if m.group(2) else 0
        return core, False, pre_num
    return core, True, 0


def is_newer_version(a: str, b: str) -> bool:
    a_core, a_stable, a_pre = split_version(a)
    b_core, b_stable, b_pre = split_version(b)
    max_len = max(len(a_core), len(b_core))
    a_pad = a_core + (0,) * (max_len - len(a_core))
    b_pad = b_core + (0,) * (max_len - len(b_core))
    if a_pad != b_pad:
        return a_pad > b_pad
    if a_stable != b_stable:
        return a_stable
    return a_pre > b_pre


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _unique_dir(parent: Path, prefix: str) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = parent / f"{prefix}{timestamp}"
    suffix = 1
    while candidate.exists():
        suffix += 1
        candidate = parent / f"{prefix}{timestamp}_{suffix}"
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def _write_manifest(backup_dir: Path, payload: dict):
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "manifest.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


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


def _target_path(rel_path: Path, app_root: Path) -> Optional[Path]:
    dest = (APP_DIR / rel_path).resolve()
    try:
        dest.relative_to(app_root)
    except ValueError:
        return None
    return dest


def _prune_empty_dirs(start: Path):
    root = APP_DIR.resolve()
    try:
        current = start.resolve()
    except OSError:
        return
    while current != root and root in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def main_python() -> str:
    """Interpreter used to run the main app (prefer the project virtualenv)."""
    for rel in (
        ".venv/Scripts/python.exe",
        "venv/Scripts/python.exe",
        ".venv/bin/python",
        "venv/bin/python",
    ):
        candidate = APP_DIR / rel
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _sync_requirements(log: LogFn):
    req = APP_DIR / "requirements.txt"
    if not req.is_file():
        return
    _log(log, "检测到 requirements.txt 有变化，正在同步依赖…")
    try:
        subprocess.run(
            [main_python(), "-m", "pip", "install", "-r", str(req)],
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )
        _log(log, "依赖同步完成。")
    except Exception as e:  # noqa: BLE001
        _log(log, f"依赖自动安装提示：{e}（可重新运行 run.bat 或手动安装）")


# ---------------------------------------------------------------------------
# ZIP inspection / application
# ---------------------------------------------------------------------------
def _detect_strip_prefix(zf: zipfile.ZipFile) -> str:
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
    try:
        raw = zf.read(prefix + "version.py").decode("utf-8", errors="ignore")
        m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', raw)
        if m:
            return m.group(1)
    except KeyError:
        pass
    return None


def inspect_zip(zip_path: Path) -> dict:
    zip_path = Path(zip_path)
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
            rel_path = Path(rel)
            if (
                ".." in rel_path.parts
                or rel_path.is_absolute()
                or rel_path.parts[0] in PROTECTED_TOP_DIRS
                or rel_path.suffix.lower() in PROTECTED_EXTS
                or stat.S_ISLNK(info.external_attr >> 16)
            ):
                skipped.append(rel)
                continue
            files.append(rel)
    return {
        "zip_path": zip_path,
        "new_version": new_version,
        "file_count": len(files),
        "skipped_count": len(skipped),
    }


def apply_zip(zip_path: Path, log: LogFn = None) -> dict:
    """Install a zip (old-version package) with automatic backup + manifest."""
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise FileNotFoundError(f"找不到安装包：{zip_path}")
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)

    req_file = APP_DIR / "requirements.txt"
    req_before = req_file.read_bytes() if req_file.is_file() else b""
    from_version = read_version_file()
    backup_dir = _unique_dir(BACKUPS_DIR, "backup_")
    updated: List[str] = []
    created: List[str] = []
    skipped: List[str] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _detect_strip_prefix(zf)
        new_version = _read_version_from_zip(zf, prefix)
        _log(log, f"解析安装包：{zip_path.name}（目标版本：{new_version or '未知'}）")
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
                skipped.append(rel)
                continue
            if ".." in rel_path.parts or rel_path.is_absolute():
                skipped.append(rel)
                continue
            if rel_path.parts[0] in PROTECTED_TOP_DIRS or rel_path.suffix.lower() in PROTECTED_EXTS:
                skipped.append(rel)
                continue
            dest = _target_path(rel_path, APP_DIR.resolve())
            if dest is None:
                skipped.append(rel)
                continue
            existed = dest.exists()
            if existed:
                bkp = backup_dir / rel_path
                bkp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, bkp)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if existed:
                updated.append(rel_path.as_posix())
            else:
                created.append(rel_path.as_posix())

    _log(log, f"已写入 {len(updated)} 个覆盖文件、{len(created)} 个新增文件，跳过 {len(skipped)} 个受保护文件。")
    _log(log, f"原文件已备份至：{backup_dir}")

    req_after = req_file.read_bytes() if req_file.is_file() else b""
    req_changed = req_after != req_before and bool(req_after)
    to_version = read_version_file() or new_version or from_version
    _write_manifest(
        backup_dir,
        {
            "kind": "update",
            "created_at": _now_iso(),
            "from_version": from_version,
            "to_version": to_version,
            "source_zip": zip_path.name,
            "updated_files": updated,
            "created_files": created,
            "skipped_files": skipped,
            "requirements_changed": req_changed,
        },
    )

    if req_changed:
        _sync_requirements(log)

    try:
        if zip_path.resolve().parent == UPDATES_DIR.resolve():
            applied_dir = BACKUPS_DIR / "applied_zips"
            applied_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            shutil.move(str(zip_path), str(applied_dir / f"{timestamp}_{zip_path.name}"))
    except Exception:
        pass

    return {
        "updated_count": len(updated),
        "created_count": len(created),
        "skipped_count": len(skipped),
        "backup_dir": str(backup_dir),
        "from_version": from_version,
        "to_version": to_version,
        "new_version": new_version,
    }


# ---------------------------------------------------------------------------
# Local backups
# ---------------------------------------------------------------------------
def inspect_backup(backup_dir: Path) -> dict:
    backup_dir = Path(backup_dir)
    if not backup_dir.is_dir():
        raise FileNotFoundError(f"找不到备份目录：{backup_dir}")
    manifest = {}
    mf = backup_dir / "manifest.json"
    if mf.is_file():
        try:
            loaded = json.loads(mf.read_text(encoding="utf-8"))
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
        updated = []
        for f in sorted(backup_dir.rglob("*")):
            if f.is_file():
                rel = f.relative_to(backup_dir).as_posix()
                if rel != "manifest.json":
                    updated.append(rel)
        created = []
        kind = "legacy"
        created_at = ""
        from_version = to_version = source_zip = ""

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
    if not BACKUPS_DIR.is_dir():
        return []
    entries = []
    for p in BACKUPS_DIR.iterdir():
        if p.is_dir() and (p.name.startswith("backup_") or p.name.startswith("pre_rollback_")):
            try:
                entries.append(inspect_backup(p))
            except Exception:
                continue
    entries.sort(key=lambda e: (e.get("created_at") or "", e.get("name") or ""), reverse=True)
    return entries


def rollback_backup(backup_dir: Path, log: LogFn = None) -> dict:
    """Restore a backup snapshot; snapshot current files into pre_rollback_* first."""
    backup_dir = Path(backup_dir)
    info = inspect_backup(backup_dir)
    app_root = APP_DIR.resolve()
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    current_version = read_version_file()
    pre_dir = _unique_dir(BACKUPS_DIR, "pre_rollback_")

    req_file = APP_DIR / "requirements.txt"
    req_before = req_file.read_bytes() if req_file.is_file() else b""
    pre_updated: List[str] = []
    pre_created: List[str] = []
    restored = 0
    deleted = 0
    errors: List[str] = []

    _log(log, f"开始回退：备份 {backup_dir.name}（记录版本 v{info.get('to_version') or '?'}）")

    for rel in info.get("updated_files") or []:
        rel_path = _safe_relative_path(rel)
        if rel_path is None:
            errors.append(f"跳过不安全的路径：{rel}")
            continue
        src = backup_dir / rel_path
        if not src.is_file():
            _log(log, f"备份中缺少文件，跳过：{rel}")
            continue
        dest = _target_path(rel_path, app_root)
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
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            restored += 1
        except OSError as e:
            errors.append(f"还原失败 {rel}：{e}")

    for rel in info.get("created_files") or []:
        rel_path = _safe_relative_path(rel)
        if rel_path is None:
            continue
        dest = _target_path(rel_path, app_root)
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

    _log(log, f"已还原 {restored} 个文件，移除 {deleted} 个更新时新增的文件。")
    for msg in errors[:12]:
        _log(log, f"提示：{msg}")

    _write_manifest(
        pre_dir,
        {
            "kind": "pre_rollback",
            "created_at": _now_iso(),
            "from_version": current_version,
            "to_version": read_version_file(),
            "source_zip": "",
            "rolled_back_backup": backup_dir.name,
            "updated_files": pre_updated,
            "created_files": pre_created,
            "skipped_files": [],
        },
    )
    _log(log, f"回退前的当前版本已备份至：{pre_dir}（可再次回退恢复）")

    req_after = req_file.read_bytes() if req_file.is_file() else b""
    if req_after != req_before and req_after:
        _sync_requirements(log)

    to_version = read_version_file()
    _log(log, f"回退完成，当前版本：{('v' + to_version) if to_version else '未知'}")
    return {
        "backup_name": backup_dir.name,
        "restored_count": restored,
        "deleted_count": deleted,
        "from_version": current_version,
        "to_version": to_version,
        "pre_rollback_backup": str(pre_dir),
        "errors": errors,
    }


def find_backup(name_or_path: str) -> Path:
    raw = (name_or_path or "").strip().strip('"')
    if not raw:
        raise FileNotFoundError("未指定备份名称或路径")
    direct = Path(raw)
    candidates = []
    if direct.is_absolute():
        candidates.append(direct)
    else:
        candidates.append(BACKUPS_DIR / raw)
        candidates.append(APP_DIR / raw)
        candidates.append(direct)
    for cand in candidates:
        if cand.is_dir():
            return cand
    raise FileNotFoundError(f"找不到备份目录：{raw}（应位于 {BACKUPS_DIR}）")


# ---------------------------------------------------------------------------
# Online releases (GitHub API with github.com web/Atom fallback, stdlib only)
# ---------------------------------------------------------------------------
def _normalize_proxy(proxy: str) -> str:
    value = (proxy or "").strip()
    if value and "://" not in value:
        value = "http://" + value
    return value


def _resolve_proxies(proxy: str = "") -> dict:
    explicit = _normalize_proxy(proxy)
    if explicit:
        return {"http": explicit, "https": explicit}
    try:
        system = urllib.request.getproxies() or {}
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


def _opener(proxy: str = ""):
    proxies = _resolve_proxies(proxy)
    if proxies:
        return urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    return urllib.request.build_opener()


def _retry_after_seconds(headers) -> Optional[float]:
    raw = headers.get("Retry-After") if headers else None
    if not raw:
        return None
    try:
        return max(0.0, min(float(raw), 5.0))
    except (TypeError, ValueError):
        return None


def _friendly_url_error(exc: BaseException) -> str:
    reason = getattr(exc, "reason", exc)
    detail = " ".join(str(reason).split())
    if len(detail) > 180:
        detail = detail[:177] + "..."
    suffix = f"（{detail}）" if detail else ""
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return f"连接 GitHub 超时，请检查网络或代理后重试{suffix}"
    if isinstance(reason, ssl.SSLError):
        return f"连接 GitHub 的 HTTPS 校验失败，请检查系统时间、证书或代理设置{suffix}"
    if isinstance(reason, (ConnectionError, socket.gaierror)):
        return f"连接 GitHub 失败，请检查网络或代理设置{suffix}"
    return f"访问 GitHub 失败{suffix}"


def _http_error_excerpt(e) -> str:
    try:
        body = e.read(2048)
    except Exception:
        body = b""
    if not body:
        return ""
    return " ".join(body.decode("utf-8", errors="replace").split())[:240]


def _open_with_retry(opener, req, timeout: int = 15, attempts: int = 3):
    total_attempts = max(1, int(attempts))
    for attempt in range(total_attempts):
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in _RETRYABLE_STATUS_CODES and attempt + 1 < total_attempts:
                delay = _retry_after_seconds(e.headers)
                if delay is None:
                    delay = 0.5 * (2 ** attempt)
                try:
                    e.read()
                except Exception:
                    pass
                try:
                    e.close()
                except Exception:
                    pass
                time.sleep(min(delay, 5.0))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            if attempt + 1 >= total_attempts:
                raise
            time.sleep(0.5 * (2 ** attempt))
    raise RuntimeError("连接 GitHub 失败，请稍后重试。")


def _http_get_text(url: str, proxy: str = "", timeout: int = 15, headers=None, method: str = "GET"):
    merged = {"User-Agent": USER_AGENT}
    if headers:
        merged.update(headers)
    req = urllib.request.Request(url, headers=merged, method=method)
    opener = _opener(proxy)
    try:
        with _open_with_retry(opener, req, timeout=timeout) as resp:
            body = b"" if method == "HEAD" else resp.read()
            return body.decode("utf-8", errors="replace"), resp.geturl()
    except urllib.error.HTTPError as e:
        excerpt = _http_error_excerpt(e)
        response_headers = getattr(e, "headers", None) or {}
        remaining = response_headers.get("X-RateLimit-Remaining")
        if e.code in (403, 429) and (
            str(remaining) == "0" or "rate limit" in excerpt.lower()
        ):
            raise _GitHubRateLimitError(
                f"GitHub 请求被限流 (HTTP {e.code})"
            ) from e
        if e.code == 404:
            raise _GitHubNotFoundError(f"GitHub 页面不存在 (HTTP 404)：{url}") from e
        suffix = f"：{excerpt}" if excerpt else ""
        raise RuntimeError(f"GitHub 请求失败 (HTTP {e.code}){suffix}") from e
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        raise RuntimeError(_friendly_url_error(e)) from e


def _http_get_json(url: str, proxy: str = "", timeout: int = 15):
    try:
        text, _final_url = _http_get_text(
            url,
            proxy=proxy,
            timeout=timeout,
            headers={"Accept": "application/vnd.github+json"},
        )
        return json.loads(text)
    except _GitHubNotFoundError as e:
        raise _GitHubNotFoundError("GitHub API 返回 404") from e
    except _GitHubRateLimitError as e:
        raise _GitHubRateLimitError(f"GitHub API 匿名请求已达到限流上限 (HTTP 403/429)") from e
    except ValueError as e:
        raise RuntimeError("GitHub API 返回了无法解析的数据。") from e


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
    return urllib.parse.unquote(match.group(1)) if match else ""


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
                "html_url": link
                or f"{GITHUB_WEB_BASE}/releases/tag/{urllib.parse.quote(tag_name, safe='')}",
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


def _parse_release_assets(html_text: str, clean_repo: str, tag: str):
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
        absolute = urllib.parse.urljoin(GITHUB_WEB_BASE + "/", href).split("#", 1)[0]
        path = urllib.parse.urlparse(absolute).path
        if not path.lower().startswith(repo_prefix):
            continue
        asset_name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
        if asset_name.lower().endswith(".zip"):
            return absolute, asset_name
    return "", ""


def _codeload_zip_url(clean_repo: str, tag_name: str) -> str:
    return (
        f"{GITHUB_WEB_BASE}/{clean_repo}/archive/refs/tags/"
        f"{urllib.parse.quote(tag_name, safe='')}.zip"
    )


def _has_bundled_exe() -> bool:
    return (APP_DIR / "PixivDesktopApp.exe").is_file() or (APP_DIR / "_internal").is_dir()


def _fetch_atom_releases(proxy: str, clean_repo: str, timeout: int = 15) -> List[dict]:
    url = f"{GITHUB_WEB_BASE}/{clean_repo}/releases.atom"
    try:
        text, _final = _http_get_text(
            url,
            proxy=proxy,
            timeout=timeout,
            headers={"Accept": "application/atom+xml, application/xml;q=0.9, */*;q=0.8"},
        )
    except _GitHubNotFoundError as e:
        raise _GitHubNotFoundError("GitHub Releases 订阅源不存在 (HTTP 404)") from e
    if not text.strip():
        raise RuntimeError("GitHub Releases 订阅源为空。")
    return _parse_atom_releases(text)


def _fetch_latest_web_tag(proxy: str, clean_repo: str, timeout: int = 15) -> str:
    url = f"{GITHUB_WEB_BASE}/{clean_repo}/releases/latest"
    try:
        _text, final_url = _http_get_text(
            url,
            proxy=proxy,
            timeout=timeout,
            headers={"Accept": "text/html,application/xhtml+xml"},
            method="HEAD",
        )
        return _extract_tag_from_url(final_url)
    except Exception:
        return ""


def _fetch_release_assets(proxy: str, clean_repo: str, tag: str, timeout: int = 15):
    url = (
        f"{GITHUB_WEB_BASE}/{clean_repo}/releases/expanded_assets/"
        f"{urllib.parse.quote(tag, safe='')}"
    )
    try:
        text, _final = _http_get_text(
            url,
            proxy=proxy,
            timeout=timeout,
            headers={"Accept": "text/html,application/xhtml+xml"},
        )
    except _GitHubNotFoundError:
        return "", ""
    return _parse_release_assets(text, clean_repo, tag)


def _list_github_releases_api(
    clean_repo: str,
    current_version: str,
    proxy: str = "",
    timeout: int = 15,
    per_page: int = 50,
    max_items: int = 30,
) -> List[dict]:
    data = _http_get_json(
        f"{GITHUB_API_BASE}/repos/{clean_repo}/releases?per_page={int(per_page)}",
        proxy=proxy,
        timeout=timeout,
    )
    if not isinstance(data, list):
        raise RuntimeError("GitHub API 返回了无法解析的数据。")
    releases: List[dict] = []
    for item in data:
        if item.get("draft"):
            continue
        tag = (item.get("tag_name") or "").strip()
        if not tag or not re.match(r"^[vV]?\d", tag):
            continue
        if not current_version or not is_newer_version(current_version, tag):
            continue
        download_url = ""
        asset_name = ""
        for asset in item.get("assets") or []:
            name = asset.get("name") or ""
            if name.lower().endswith(".zip") and asset.get("browser_download_url"):
                download_url = asset["browser_download_url"]
                asset_name = name
                break
        has_asset = bool(download_url)
        if not download_url and not _has_bundled_exe():
            download_url = item.get("zipball_url") or _codeload_zip_url(clean_repo, tag)
            asset_name = f"{clean_repo.replace('/', '_')}_{tag}.zip"
        releases.append(
            {
                "repo": clean_repo,
                "tag_name": tag,
                "version": tag.lstrip("vV") or tag,
                "release_name": (item.get("name") or tag).strip(),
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
    releases.sort(key=lambda r: split_version(r["tag_name"]), reverse=True)
    return releases


def _list_github_releases_web(
    clean_repo: str,
    current_version: str,
    proxy: str = "",
    timeout: int = 15,
    max_items: int = 30,
) -> List[dict]:
    entries = _fetch_atom_releases(proxy, clean_repo, timeout=timeout)
    candidates = [
        entry
        for entry in entries
        if re.match(r"^[vV]?\d", entry["tag_name"])
        and current_version
        and is_newer_version(current_version, entry["tag_name"])
    ]
    candidates.sort(key=lambda entry: split_version(entry["tag_name"]), reverse=True)
    releases: List[dict] = []
    for entry in candidates[:max_items]:
        tag = entry["tag_name"]
        try:
            download_url, asset_name = _fetch_release_assets(
                proxy, clean_repo, tag, timeout=timeout
            )
        except Exception:
            download_url, asset_name = "", ""
        has_asset = bool(download_url)
        if not download_url and not _has_bundled_exe():
            download_url = _codeload_zip_url(clean_repo, tag)
            asset_name = f"{clean_repo.replace('/', '_')}_{tag}.zip"
        releases.append(
            {
                "repo": clean_repo,
                "tag_name": tag,
                "version": tag.lstrip("vV") or tag,
                "release_name": entry.get("release_name") or tag,
                "notes": entry.get("notes") or "",
                "html_url": entry.get("html_url")
                or f"{GITHUB_WEB_BASE}/{clean_repo}/releases/tag/{urllib.parse.quote(tag, safe='')}",
                "published_at": entry.get("published_at") or "",
                "prerelease": not split_version(tag)[1],
                "download_url": download_url,
                "asset_name": asset_name,
                "has_asset": has_asset,
            }
        )
    return releases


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


def list_github_releases(proxy: str = "", repo: Optional[str] = None) -> List[dict]:
    current_version = read_version_file()
    clean_repo = repo or read_repo()
    if "/" not in clean_repo:
        raise ValueError("GitHub 仓库格式应为：用户名/仓库名")
    try:
        return _list_github_releases_api(clean_repo, current_version, proxy=proxy)
    except Exception as api_exc:
        try:
            return _list_github_releases_web(clean_repo, current_version, proxy=proxy)
        except Exception as web_exc:
            _raise_lookup_failure(clean_repo, api_exc, web_exc, list_mode=True)
            return []


def download_file(
    url: str,
    asset_name: str,
    proxy: str = "",
    progress_cb: Optional[Callable[[int, int], None]] = None,
    timeout: int = 60,
) -> Path:
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r'[<>:"/\\|?*]', "_", asset_name or "rollback.zip")
    if not safe_name.lower().endswith(".zip"):
        safe_name += ".zip"
    dest = UPDATES_DIR / safe_name
    part_path = dest.with_name(dest.name + ".part")
    opener = _opener(proxy)
    attempts = 3

    def cleanup_part():
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass

    for attempt in range(attempts):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/octet-stream, */*",
            },
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                headers = getattr(resp, "headers", None) or {}
                total = int(headers.get("content-length", 0) or 0)
                encoding = str(headers.get("Content-Encoding") or "").lower()
                done = 0
                with open(part_path, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress_cb:
                            try:
                                progress_cb(done, total)
                            except Exception:
                                pass
                if total and encoding in ("", "identity") and done < total:
                    raise RuntimeError(f"下载不完整（{done}/{total} 字节）")
            try:
                os.replace(part_path, dest)
            except OSError as e:
                raise RuntimeError(f"保存更新包失败：{e}") from e
            return dest
        except urllib.error.HTTPError as e:
            cleanup_part()
            excerpt = _http_error_excerpt(e)
            if e.code == 404:
                raise RuntimeError("下载更新包失败：文件不存在或已被删除 (HTTP 404)。") from e
            if e.code in (403, 429):
                suffix = f"：{excerpt}" if excerpt else ""
                raise RuntimeError(
                    f"下载更新包失败：GitHub 请求被限流 (HTTP {e.code})，"
                    f"请稍后重试或检查代理设置{suffix}"
                ) from e
            if e.code in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                delay = _retry_after_seconds(e.headers)
                if delay is None:
                    delay = 0.5 * (2 ** attempt)
                if progress_cb:
                    try:
                        progress_cb(0, 0)
                    except Exception:
                        pass
                time.sleep(min(delay, 5.0))
                continue
            suffix = f"：{excerpt}" if excerpt else ""
            raise RuntimeError(f"下载更新包失败 (HTTP {e.code}){suffix}") from e
        except RuntimeError:
            cleanup_part()
            raise
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            cleanup_part()
            if attempt + 1 >= attempts:
                raise RuntimeError("下载更新包失败：" + _friendly_url_error(e)) from e
            if progress_cb:
                try:
                    progress_cb(0, 0)
                except Exception:
                    pass
            time.sleep(0.6 * (2 ** attempt))
    cleanup_part()
    raise RuntimeError("下载更新包失败：重试多次后仍未完成，请检查网络或代理设置。")


# ---------------------------------------------------------------------------
# Restarting the main app
# ---------------------------------------------------------------------------
def restart_main():
    main_script = APP_DIR / "main.py"
    if not main_script.is_file():
        raise FileNotFoundError(f"找不到主程序入口：{main_script}")
    subprocess.Popen([main_python(), str(main_script)], cwd=str(APP_DIR))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


# ---------------------------------------------------------------------------
# Console mode
# ---------------------------------------------------------------------------
def print_backups():
    entries = list_backups()
    if not entries:
        print("  （暂无本地备份；updates/ 目录下的离线 zip 仍可通过菜单 3 安装）")
        return
    for idx, e in enumerate(entries, 1):
        kind = {"pre_rollback": "回退前备份", "legacy": "旧版备份"}.get(e["kind"], "更新前备份")
        print(
            f"  [{idx}] {e['name']}  [{e['kind']}·{kind}]  "
            f"v{e['from_version'] or '?'} → v{e['to_version'] or '?'}  "
            f"{e['updated_count']} 个还原文件 / {e['created_count']} 个新增文件  "
            f"{e['created_at'].replace('T', ' ')[:19]}"
        )


def console_menu(proxy: str = ""):
    while True:
        print()
        print("=" * 68)
        print(f"  Pixiv 画廊助手 · 独立版本回退工具      当前版本：v{read_version_file() or '?'}")
        print("=" * 68)
        print("  1) 查看本地备份列表")
        print("  2) 从本地备份恢复")
        print("  3) 安装离线旧版本 zip 包")
        print("  4) 线上拉取历史版本并回退 (GitHub Releases)")
        print("  5) 重启主程序")
        print("  0) 退出")
        try:
            choice = input("请选择操作 [0-5]：").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if choice == "0":
            return
        try:
            if choice == "1":
                print_backups()
            elif choice == "2":
                entries = list_backups()
                print_backups()
                if not entries:
                    continue
                raw = input("输入要恢复的备份序号或名称：").strip()
                if not raw:
                    continue
                target = None
                if raw.isdigit() and 1 <= int(raw) <= len(entries):
                    target = entries[int(raw) - 1]["path"]
                else:
                    target = raw
                backup = find_backup(target)
                info = inspect_backup(backup)
                print(
                    f"即将恢复 {backup.name}：还原 {info['updated_count']} 个文件，"
                    f"移除 {info['created_count']} 个新增文件。回退前会自动备份当前版本。"
                )
                if input("确认继续？(y/N)：").strip().lower() not in ("y", "yes"):
                    continue
                summary = rollback_backup(backup, log=lambda m: print("  " + m))
                print(
                    f"完成：还原 {summary['restored_count']}，移除 {summary['deleted_count']}，"
                    f"当前版本 v{summary['to_version'] or '?'}"
                )
                if input("是否立即重启主程序？(y/N)：").strip().lower() in ("y", "yes"):
                    restart_main()
            elif choice == "3":
                raw = input("输入离线旧版本 zip 路径（可直接回车查看 updates/ 目录）：").strip().strip('"')
                if not raw:
                    zips = sorted(UPDATES_DIR.glob("*.zip")) if UPDATES_DIR.is_dir() else []
                    if not zips:
                        print("  updates/ 目录中没有 zip 文件。")
                        continue
                    for i, z in enumerate(zips, 1):
                        try:
                            zi = inspect_zip(z)
                            ver = f"v{zi['new_version']}" if zi["new_version"] else "未知版本"
                        except Exception:
                            ver = "无法读取"
                        print(f"  [{i}] {z.name}  [{ver}]")
                    pick = input("输入序号或完整路径：").strip().strip('"')
                    if pick.isdigit() and 1 <= int(pick) <= len(zips):
                        raw = str(zips[int(pick) - 1])
                    else:
                        raw = pick
                if not raw:
                    continue
                zip_path = Path(raw)
                if not zip_path.is_file() and (UPDATES_DIR / raw).is_file():
                    zip_path = UPDATES_DIR / raw
                zi = inspect_zip(zip_path)
                print(
                    f"即将安装 {zip_path.name}（包内版本 v{zi['new_version'] or '?'}，"
                    f"{zi['file_count']} 个文件，跳过 {zi['skipped_count']} 个受保护文件）。"
                    "当前版本会先自动备份。"
                )
                if input("确认继续？(y/N)：").strip().lower() not in ("y", "yes"):
                    continue
                summary = apply_zip(zip_path, log=lambda m: print("  " + m))
                print(f"完成：写入 {summary['updated_count']} 个文件，当前版本 v{summary['to_version'] or '?'}")
                if input("是否立即重启主程序？(y/N)：").strip().lower() in ("y", "yes"):
                    restart_main()
            elif choice == "4":
                print("  正在获取历史版本列表…")
                releases = list_github_releases(proxy=proxy)
                if not releases:
                    print("  没有找到早于当前版本的历史 Release。")
                    continue
                for i, r in enumerate(releases, 1):
                    flags = []
                    if r["prerelease"]:
                        flags.append("预发布")
                    if not r["has_asset"]:
                        flags.append("源码包")
                    flag_txt = f" [{'/'.join(flags)}]" if flags else ""
                    print(
                        f"  [{i}] v{r['version']}  {r['release_name']}  "
                        f"{r['published_at']}{flag_txt}"
                    )
                pick = input("输入要回退到的版本序号（0 取消）：").strip()
                if not pick.isdigit() or not (1 <= int(pick) <= len(releases)):
                    continue
                rel = releases[int(pick) - 1]
                if rel["notes"]:
                    print("-" * 60)
                    print(rel["notes"][:1500])
                    print("-" * 60)
                if not rel.get("download_url"):
                    print("  该版本没有可下载的 zip 包。")
                    continue
                if input(f"确认回退到 v{rel['version']}？当前版本会先自动备份 (y/N)：").strip().lower() not in ("y", "yes"):
                    continue
                print(f"  正在下载 {rel['asset_name']} …")
                zp = download_file(
                    rel["download_url"],
                    rel["asset_name"],
                    proxy=proxy,
                    progress_cb=lambda d, t: print(
                        f"\r  下载进度：{d // 1024} KB" + (f" / {t // 1024} KB" if t else ""),
                        end="",
                        flush=True,
                    ),
                )
                print()
                summary = apply_zip(zp, log=lambda m: print("  " + m))
                print(f"完成：当前版本 v{summary['to_version'] or '?'}")
                if input("是否立即重启主程序？(y/N)：").strip().lower() in ("y", "yes"):
                    restart_main()
            elif choice == "5":
                restart_main()
            else:
                print("  无效选项。")
        except Exception as e:  # noqa: BLE001
            print(f"  操作失败：{e}")


# ---------------------------------------------------------------------------
# Tkinter GUI
# ---------------------------------------------------------------------------
def run_gui(proxy: str = ""):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    BG = "#14151b"
    PANEL = "#1c1e27"
    FG = "#f2f3f7"
    MUTED = "#9aa0b4"
    ACCENT = "#0a84ff"
    WARN = "#ff9f0a"

    root = tk.Tk()
    root.title("Pixiv 画廊助手 · 版本回退工具")
    root.geometry("900x680")
    root.minsize(780, 580)
    root.configure(bg=BG)
    try:
        root.tk.call("tk", "scaling", 1.15)
    except Exception:
        pass

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", background=PANEL, foreground=FG, padding=(14, 7), borderwidth=0)
    style.map(
        "TNotebook.Tab",
        background=[("selected", "#2a2d3a")],
        foreground=[("selected", "#ffffff")],
    )
    style.configure("TFrame", background=BG)
    style.configure("TPanedwindow", background=BG)
    style.configure("TProgressbar", troughcolor=PANEL, background=ACCENT, borderwidth=0)

    state = {"busy": False, "releases": [], "backups": []}

    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=16, pady=(14, 6))
    tk.Label(
        header, text=f"当前版本：v{read_version_file() or '未知'}", font=("Microsoft YaHei UI", 15, "bold"),
        bg=BG, fg=FG,
    ).pack(side="left")
    tk.Label(
        header, text="独立运行 · 不依赖主程序 · 回退前自动备份当前版本", font=("Microsoft YaHei UI", 9),
        bg=BG, fg=MUTED,
    ).pack(side="left", padx=(14, 0), pady=(5, 0))

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=16, pady=(4, 8))

    # ---------------- online tab ----------------
    online_tab = tk.Frame(notebook, bg=BG)
    notebook.add(online_tab, text="  线上回退（历史版本）  ")
    online_bar = tk.Frame(online_tab, bg=BG)
    online_bar.pack(fill="x", pady=(10, 4), padx=8)
    online_status = tk.Label(
        online_bar, text="正在获取 GitHub 历史版本列表…", bg=BG, fg=MUTED,
        font=("Microsoft YaHei UI", 9), anchor="w",
    )
    online_status.pack(side="left", fill="x", expand=True)
    online_refresh_btn = tk.Button(online_bar, text="刷新列表")
    online_refresh_btn.pack(side="right")

    online_mid = tk.Frame(online_tab, bg=BG)
    online_mid.pack(fill="both", expand=True, padx=8)
    online_listbox = tk.Listbox(
        online_mid, bg=PANEL, fg=FG, selectbackground=ACCENT, selectforeground="#ffffff",
        highlightthickness=0, borderwidth=0, activestyle="none", font=("Microsoft YaHei UI", 10),
        height=12, exportselection=False,
    )
    online_scroll = tk.Scrollbar(online_mid, command=online_listbox.yview)
    online_listbox.configure(yscrollcommand=online_scroll.set)
    online_scroll.pack(side="right", fill="y")
    online_listbox.pack(side="left", fill="both", expand=True)

    tk.Label(online_tab, text="发布说明：", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9), anchor="w").pack(
        fill="x", padx=8, pady=(8, 2)
    )
    notes_text = tk.Text(
        online_tab, height=6, bg=PANEL, fg=FG, wrap="word", relief="flat", borderwidth=0,
        insertbackground=FG, font=("Microsoft YaHei UI", 9), padx=10, pady=8,
    )
    notes_text.pack(fill="x", padx=8)
    notes_text.configure(state="disabled")

    online_actions = tk.Frame(online_tab, bg=BG)
    online_actions.pack(fill="x", padx=8, pady=8)
    open_release_btn = tk.Button(online_actions, text="查看发布页面")
    open_release_btn.pack(side="left")
    online_install_btn = tk.Button(
        online_actions, text="下载并回退到此版本", bg=WARN, fg="#1a1207",
        activebackground="#ffb340", font=("Microsoft YaHei UI", 10, "bold"), relief="flat", padx=14, pady=4,
    )
    online_install_btn.pack(side="right")

    # ---------------- offline tab ----------------
    offline_tab = tk.Frame(notebook, bg=BG)
    notebook.add(offline_tab, text="  线下回退（本地备份 / 离线包）  ")
    offline_bar = tk.Frame(offline_tab, bg=BG)
    offline_bar.pack(fill="x", pady=(10, 4), padx=8)
    tk.Label(
        offline_bar, text="backups/ 本地备份快照（每次更新、回退前都会自动生成）：",
        bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9),
    ).pack(side="left")
    offline_refresh_btn = tk.Button(offline_bar, text="刷新")
    offline_refresh_btn.pack(side="right")
    open_backups_btn = tk.Button(
        offline_bar, text="打开 backups 目录",
        command=lambda: _open_folder(BACKUPS_DIR),
    )
    open_backups_btn.pack(side="right", padx=(0, 6))

    backup_listbox = tk.Listbox(
        offline_tab, bg=PANEL, fg=FG, selectbackground=ACCENT, selectforeground="#ffffff",
        highlightthickness=0, borderwidth=0, activestyle="none", font=("Microsoft YaHei UI", 10),
        height=10, exportselection=False,
    )
    backup_listbox.pack(fill="both", expand=True, padx=8)
    backup_detail = tk.Label(
        offline_tab, text="选择一个备份快照以查看详情。", bg=BG, fg=MUTED,
        font=("Microsoft YaHei UI", 9), justify="left", anchor="w",
    )
    backup_detail.pack(fill="x", padx=8, pady=(6, 2))

    offline_actions = tk.Frame(offline_tab, bg=BG)
    offline_actions.pack(fill="x", padx=8, pady=8)
    browse_zip_btn = tk.Button(offline_actions, text="选择离线旧版本 .zip 包并回退…")
    browse_zip_btn.pack(side="left")
    restore_backup_btn = tk.Button(
        offline_actions, text="恢复到所选备份", bg=WARN, fg="#1a1207",
        activebackground="#ffb340", font=("Microsoft YaHei UI", 10, "bold"), relief="flat", padx=14, pady=4,
    )
    restore_backup_btn.pack(side="right")

    # ---------------- bottom: progress + log ----------------
    bottom = tk.Frame(root, bg=BG)
    bottom.pack(fill="x", padx=16, pady=(0, 12))
    progress = ttk.Progressbar(bottom, mode="determinate")
    progress.pack(fill="x", pady=(0, 6))
    log_text = tk.Text(
        bottom, height=7, bg=PANEL, fg="#d7dbe8", wrap="word", relief="flat",
        borderwidth=0, font=("Consolas", 9), padx=10, pady=8,
    )
    log_text.pack(fill="x")
    log_text.configure(state="disabled")

    def append_log(msg: str):
        def do():
            log_text.configure(state="normal")
            log_text.insert("end", msg + "\n")
            log_text.see("end")
            log_text.configure(state="disabled")
        try:
            root.after(0, do)
        except Exception:
            pass

    def set_status(label: tk.Label, text: str, color: str = MUTED):
        try:
            root.after(0, lambda: label.configure(text=text, fg=color))
        except Exception:
            pass

    def set_busy(busy: bool):
        def do():
            state["busy"] = busy
            flag = "disabled" if busy else "normal"
            for btn in (
                online_refresh_btn, open_release_btn, online_install_btn,
                offline_refresh_btn, browse_zip_btn, restore_backup_btn,
            ):
                try:
                    btn.configure(state=flag)
                except Exception:
                    pass
            if busy:
                progress.configure(mode="indeterminate")
                progress.start(12)
            else:
                progress.stop()
                progress.configure(mode="determinate", value=0)
            if not busy:
                update_selection_buttons()
        try:
            root.after(0, do)
        except Exception:
            pass

    def update_selection_buttons():
        try:
            sel = online_listbox.curselection()
            rel = state["releases"][sel[0]] if sel else None
            online_install_btn.configure(
                state="normal" if (rel and rel.get("download_url") and not state["busy"]) else "disabled"
            )
            open_release_btn.configure(state="normal" if (rel and rel.get("html_url") and not state["busy"]) else "disabled")
            bsel = backup_listbox.curselection()
            restore_backup_btn.configure(
                state="normal" if (bsel and not state["busy"]) else "disabled"
            )
        except Exception:
            pass

    def _open_folder(path: Path):
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("打开失败", str(e))

    # ---------------- releases ----------------
    def display_releases(releases: list):
        state["releases"] = list(releases or [])
        online_listbox.delete(0, "end")
        for rel in state["releases"]:
            flags = []
            if rel.get("prerelease"):
                flags.append("预发布")
            if not rel.get("has_asset"):
                flags.append("源码包")
            flag_txt = f"  [{' / '.join(flags)}]" if flags else ""
            online_listbox.insert(
                "end",
                f"  v{rel['version']}   ·   {rel.get('release_name', '')}   ·   "
                f"{rel.get('published_at', '')}{flag_txt}",
            )
        if state["releases"]:
            online_listbox.selection_set(0)
            online_status.configure(
                text=f"共找到 {len(state['releases'])} 个可回退的历史版本（当前 v{read_version_file()}）",
                fg=MUTED,
            )
        else:
            online_status.configure(
                text="没有找到早于当前版本的历史 Release（当前可能已是最早发布版本）。", fg=MUTED
            )
        update_selection_buttons()
        show_selected_release()

    def fetch_releases():
        if state["busy"]:
            return
        online_refresh_btn.configure(state="disabled")
        online_status.configure(text="正在获取 GitHub 历史版本列表…", fg=ACCENT)
        online_listbox.delete(0, "end")
        state["releases"] = []

        def work():
            try:
                releases = list_github_releases(proxy=proxy)
                root.after(0, display_releases, releases)
            except Exception as e:  # noqa: BLE001
                err = str(e)
                def fail():
                    online_status.configure(text=f"获取失败：{err}", fg="#ff8a80")
                    update_selection_buttons()
                root.after(0, fail)
            finally:
                try:
                    root.after(0, lambda: online_refresh_btn.configure(state="normal"))
                except Exception:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def show_selected_release(_event=None):
        sel = online_listbox.curselection()
        rel = state["releases"][sel[0]] if sel else None
        notes_text.configure(state="normal")
        notes_text.delete("1.0", "end")
        if rel:
            notes_text.insert("1.0", rel.get("notes") or "（该版本暂无发布说明）")
        notes_text.configure(state="disabled")
        update_selection_buttons()

    online_listbox.bind("<<ListboxSelect>>", show_selected_release)

    def open_release_page():
        sel = online_listbox.curselection()
        if sel:
            rel = state["releases"][sel[0]]
            if rel.get("html_url"):
                webbrowser.open(rel["html_url"])

    def start_online_rollback():
        if state["busy"]:
            return
        sel = online_listbox.curselection()
        if not sel:
            return
        rel = state["releases"][sel[0]]
        if not rel.get("download_url"):
            messagebox.showwarning("无法回退", "该版本没有可用的 zip 下载地址。")
            return
        if not messagebox.askyesno(
            "确认线上回退",
            f"即将下载 v{rel['version']} 并用旧版本程序文件覆盖当前版本 v{read_version_file()}。\n\n"
            "• 回退前会自动备份当前版本，可再次回退恢复\n"
            "• 不会修改 data/（登录凭证、数据库）与 downloads/（已下载图片）\n\n确定继续吗？",
        ):
            return
        append_log(f"开始下载历史版本 v{rel['version']}（{rel['asset_name']}）…")
        set_busy(True)
        online_status.configure(text=f"正在下载 v{rel['version']} …", fg=ACCENT)

        def show_dl_progress(done: int, total: int):
            try:
                progress.stop()
                if total > 0:
                    progress.configure(mode="determinate", value=int(done * 100 / total))
                else:
                    progress.configure(mode="determinate", value=0)
            except Exception:
                pass

        def work():
            try:
                def on_prog(done, total):
                    if total > 0:
                        root.after(0, show_dl_progress, done, total)
                zp = download_file(
                    rel["download_url"], rel["asset_name"], proxy=proxy, progress_cb=on_prog
                )
                summary = apply_zip(zp, log=append_log)
                root.after(0, finish_job, summary)
            except Exception as e:  # noqa: BLE001
                root.after(0, fail_job, str(e))

        threading.Thread(target=work, daemon=True).start()

    # ---------------- backups ----------------
    def display_backups():
        try:
            entries = list_backups()
        except Exception as e:  # noqa: BLE001
            append_log(f"读取备份失败：{e}")
            entries = []
        state["backups"] = entries
        backup_listbox.delete(0, "end")
        for e in entries:
            kind = {"pre_rollback": "回退前备份", "legacy": "旧版备份（无清单）"}.get(e["kind"], "更新前备份")
            ver_txt = f"  [v{e['from_version'] or '?'} → v{e['to_version'] or '?'}]"
            counts = f"{e['updated_count']} 个还原文件 + {e['created_count']} 个新增文件"
            backup_listbox.insert(
                "end",
                f"  {e['name']}{ver_txt}  ·  {kind}  ·  {counts}  ·  "
                f"{e['created_at'].replace('T', ' ')[:19]}",
            )
        if entries:
            backup_listbox.selection_set(0)
            show_selected_backup()
        else:
            backup_detail.configure(text="暂无本地备份快照。仍可通过下方按钮安装离线旧版本 zip 包。")
        update_selection_buttons()

    def show_selected_backup(_event=None):
        sel = backup_listbox.curselection()
        if not sel:
            backup_detail.configure(text="选择一个备份快照以查看详情。")
        else:
            e = state["backups"][sel[0]]
            kind = {"pre_rollback": "回退前自动备份", "legacy": "旧版本备份（无 manifest 清单）"}.get(
                e["kind"], "更新前自动备份"
            )
            lines = [
                f"类型：{kind}",
                f"记录版本：v{e['from_version'] or '?'} → v{e['to_version'] or '?'}",
                f"将还原 {e['updated_count']} 个文件，移除 {e['created_count']} 个更新时新增的文件",
            ]
            if e.get("source_zip"):
                lines.append(f"来源安装包：{e['source_zip']}")
            lines.append(f"创建时间：{e['created_at'].replace('T', ' ')[:19]}")
            backup_detail.configure(text="    ".join(lines[:1]) + "\n" + "\n".join(lines[1:]))
        update_selection_buttons()

    backup_listbox.bind("<<ListboxSelect>>", show_selected_backup)

    def restore_selected_backup():
        if state["busy"]:
            return
        sel = backup_listbox.curselection()
        if not sel:
            return
        e = state["backups"][sel[0]]
        if not messagebox.askyesno(
            "确认恢复备份",
            f"即将使用备份 {e['name']} 回退程序文件：\n\n"
            f"记录版本：v{e['from_version'] or '?'} → v{e['to_version'] or '?'}\n"
            f"还原 {e['updated_count']} 个文件，移除 {e['created_count']} 个新增文件。\n\n"
            "回退前当前版本会自动备份，可再次回退恢复。确定继续吗？",
        ):
            return
        append_log(f"开始从备份 {e['name']} 恢复…")
        set_busy(True)

        def work():
            try:
                summary = rollback_backup(Path(e["path"]), log=append_log)
                root.after(0, finish_job, summary)
            except Exception as ex:  # noqa: BLE001
                root.after(0, fail_job, str(ex))

        threading.Thread(target=work, daemon=True).start()

    def browse_zip():
        if state["busy"]:
            return
        start_dir = str(UPDATES_DIR if UPDATES_DIR.is_dir() else APP_DIR)
        filename = filedialog.askopenfilename(
            parent=root, title="选择旧版本 / 离线回退包 (.zip)", initialdir=start_dir,
            filetypes=[("Zip 压缩包", "*.zip"), ("所有文件", "*.*")],
        )
        if not filename:
            return
        zp = Path(filename)
        try:
            zi = inspect_zip(zp)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("无效的回退包", f"无法读取该 zip 包：{e}")
            return
        ver = f"v{zi['new_version']}" if zi.get("new_version") else "未知版本"
        if not messagebox.askyesno(
            "确认离线回退",
            f"确认安装离线包回退：{zp.name}（包内版本：{ver}）？\n\n"
            f"• 将覆盖 {zi['file_count']} 个程序文件（跳过 {zi['skipped_count']} 个受保护文件）\n"
            "• 回退前会自动备份当前版本，可再次回退恢复\n"
            "• 不会修改 data/（登录凭证、数据库）与 downloads/（已下载图片）",
        ):
            return
        append_log(f"开始安装离线回退包：{zp.name}")
        set_busy(True)

        def work():
            try:
                summary = apply_zip(zp, log=append_log)
                root.after(0, finish_job, summary)
            except Exception as ex:  # noqa: BLE001
                root.after(0, fail_job, str(ex))

        threading.Thread(target=work, daemon=True).start()

    def finish_job(summary: dict):
        set_busy(False)
        display_backups()
        to_ver = summary.get("to_version") or ""
        if "restored_count" in summary:
            detail = (
                f"已从备份还原 {summary.get('restored_count', 0)} 个文件，"
                f"移除 {summary.get('deleted_count', 0)} 个新增文件。"
            )
        else:
            detail = f"已覆盖安装 {summary.get('updated_count', 0)} 个文件。"
            if summary.get("created_count"):
                detail += f"（新增 {summary.get('created_count', 0)} 个文件）"
        append_log(f"=== 回退完成：{detail} 当前版本：v{to_ver or '未知'} ===")
        for msg in (summary.get("errors") or [])[:8]:
            append_log(f"提示：{msg}")
        if messagebox.askyesno(
            "回退完成",
            f"{detail}\n当前版本：v{to_ver or '未知'}\n\n是否立即重启主程序以应用回退后的版本？",
        ):
            try:
                restart_main()
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("重启失败", str(e))

    def fail_job(err: str):
        set_busy(False)
        append_log(f"回退失败：{err}")
        messagebox.showerror("回退失败", err)

    # ---------------- wire buttons ----------------
    online_refresh_btn.configure(command=fetch_releases)
    open_release_btn.configure(command=open_release_page)
    online_install_btn.configure(command=start_online_rollback)
    offline_refresh_btn.configure(command=display_backups)
    restore_backup_btn.configure(command=restore_selected_backup)
    browse_zip_btn.configure(command=browse_zip)

    display_backups()
    fetch_releases()
    root.mainloop()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def _print_help():
    print(__doc__)


def _cli_run(args: List[str], proxy: str) -> int:
    if "--list" in args:
        print(f"当前版本：v{read_version_file() or '?'}    应用目录：{APP_DIR}")
        print("本地备份：")
        print_backups()
        return 0
    if "--online" in args or "--online-tag" in args:
        tag = ""
        if "--online-tag" in args:
            idx = args.index("--online-tag")
            if idx + 1 < len(args):
                tag = args[idx + 1]
        print(f"当前版本：v{read_version_file() or '?'}，正在获取历史版本…")
        releases = list_github_releases(proxy=proxy)
        if not tag:
            for i, r in enumerate(releases, 1):
                print(f"  [{i}] v{r['version']}  {r['release_name']}  {r['published_at']}")
            pick = input("输入要回退到的版本序号（0 取消）：").strip()
            if not pick.isdigit() or not (1 <= int(pick) <= len(releases)):
                return 0
            rel = releases[int(pick) - 1]
        else:
            wanted = tag.lstrip("vV")
            rel = next((r for r in releases if r["version"].lstrip("vV") == wanted), None)
            if rel is None:
                print(f"未找到可回退的历史版本：{tag}")
                return 2
        if input(f"确认回退到 v{rel['version']}？(y/N)：").strip().lower() not in ("y", "yes"):
            return 0
        zp = download_file(
            rel["download_url"], rel["asset_name"], proxy=proxy,
            progress_cb=lambda d, t: print(
                f"\r  下载进度：{d // 1024} KB" + (f" / {t // 1024} KB" if t else ""),
                end="", flush=True,
            ),
        )
        print()
        summary = apply_zip(zp, log=lambda m: print("  " + m))
        print(f"完成：当前版本 v{summary['to_version'] or '?'}（备份：{summary['backup_dir']}）")
        return 0
    if "--restore" in args:
        idx = args.index("--restore")
        target = args[idx + 1] if idx + 1 < len(args) else ""
        summary = rollback_backup(find_backup(target), log=lambda m: print("  " + m))
        print(f"完成：还原 {summary['restored_count']} 个文件，移除 {summary['deleted_count']} 个，当前版本 v{summary['to_version'] or '?'}")
        return 0
    if "--zip" in args:
        idx = args.index("--zip")
        target = args[idx + 1] if idx + 1 < len(args) else ""
        zp = Path(target)
        if not zp.is_file() and (UPDATES_DIR / target).is_file():
            zp = UPDATES_DIR / target
        summary = apply_zip(zp, log=lambda m: print("  " + m))
        print(f"完成：当前版本 v{summary['to_version'] or '?'}（备份：{summary['backup_dir']}）")
        return 0
    if "--cli" in args:
        console_menu(proxy)
        return 0
    return -1


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--help" in args or "-h" in args:
        _print_help()
        return 0
    proxy = ""
    if "--proxy" in args:
        idx = args.index("--proxy")
        if idx + 1 < len(args):
            proxy = args[idx + 1]
    elif os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"):
        proxy = ""  # urllib uses environment proxy by default
    try:
        code = _cli_run(args, proxy)
        if code >= 0:
            return code
        # No explicit action: prefer GUI, fall back to console menu.
        if os.name == "nt" or sys.platform == "darwin":
            try:
                import tkinter  # noqa: F401
                run_gui(proxy)
                return 0
            except Exception:
                console_menu(proxy)
                return 0
        console_menu(proxy)
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"操作失败：{e}")
        if os.name == "nt":
            try:
                input("按回车键退出…")
            except (EOFError, KeyboardInterrupt):
                pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
