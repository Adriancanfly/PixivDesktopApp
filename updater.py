import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

import requests

APP_DIR = Path(__file__).resolve().parent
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


def check_github_update(
    repo: str, current_version: str, proxy: str = "", timeout: int = 15
) -> dict:
    """Query GitHub Releases API for the latest release of owner/repo."""
    clean_repo = normalize_github_repo(repo)
    if "/" not in clean_repo:
        raise ValueError("GitHub 仓库格式应为：用户名/仓库名（例如 yourname/PixivDesktopApp）")

    api_url = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    proxies = {"http": proxy, "https": proxy} if proxy else None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "PixivDesktopApp-Updater",
    }
    resp = requests.get(api_url, headers=headers, proxies=proxies, timeout=timeout)
    if resp.status_code == 404:
        raise RuntimeError(
            f"未在 GitHub 仓库 {clean_repo} 找到已发布的 Release（请确认仓库名正确且已发布至少一个 Release）。"
        )
    if not resp.ok:
        raise RuntimeError(f"GitHub API 请求失败 (HTTP {resp.status_code})：{resp.text[:240]}")

    data = resp.json()
    tag_name = (data.get("tag_name") or "").strip()
    release_name = (data.get("name") or tag_name).strip()
    notes = (data.get("body") or "").strip()
    html_url = data.get("html_url") or f"https://github.com/{clean_repo}/releases"

    # Prefer uploaded .zip asset; fallback to GitHub source zipball
    download_url = ""
    asset_name = ""
    for asset in data.get("assets") or []:
        name = asset.get("name") or ""
        if name.lower().endswith(".zip") and asset.get("browser_download_url"):
            download_url = asset["browser_download_url"]
            asset_name = name
            break
    if not download_url and data.get("zipball_url"):
        download_url = data["zipball_url"]
        asset_name = f"{clean_repo.replace('/', '_')}_{tag_name or 'latest'}.zip"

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
    }


def download_github_release_zip(
    download_url: str,
    asset_name: str,
    proxy: str = "",
    progress_cb=None,
    timeout: int = 60,
) -> Path:
    """Download a release .zip into updates/ and return its local Path."""
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r'[<>:"/\\|?*]', "_", asset_name or "update.zip")
    if not safe_name.lower().endswith(".zip"):
        safe_name += ".zip"
    dest = UPDATES_DIR / safe_name

    proxies = {"http": proxy, "https": proxy} if proxy else None
    headers = {"User-Agent": "PixivDesktopApp-Updater"}

    with requests.get(
        download_url, headers=headers, proxies=proxies, stream=True, timeout=timeout
    ) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0) or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done, total)
    return dest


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

    req_before = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = BACKUPS_DIR / f"backup_{timestamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    updated_files: List[str] = []
    skipped_files: List[str] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _detect_strip_prefix(zf)
        new_version = _read_version_from_zip(zf, prefix)
        log(f"解析更新包：{zip_path.name}（目标版本：{new_version or '增量补丁'}）")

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

            dest = (APP_DIR / rel_path).resolve()
            try:
                dest.relative_to(APP_DIR.resolve())
            except ValueError:
                skipped_files.append(rel)
                continue
            if dest.exists():
                bkp = backup_dir / rel_path
                bkp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, bkp)

            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            updated_files.append(rel)

    log(f"已更新 {len(updated_files)} 个文件，跳过受保护文件 {len(skipped_files)} 个。")
    log(f"原文件已备份至：{backup_dir}")

    req_after = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
    req_changed = req_after != req_before and bool(req_after)

    if req_changed:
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

    # Archive applied zip from updates/ folder so it won't re-appear as pending
    try:
        if zip_path.resolve().parent == UPDATES_DIR.resolve():
            applied_dir = BACKUPS_DIR / "applied_zips"
            applied_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(zip_path), str(applied_dir / f"{timestamp}_{zip_path.name}"))
    except Exception:
        pass

    return (
        {
            "updated_count": len(updated_files),
            "skipped_count": len(skipped_files),
            "backup_dir": str(backup_dir),
            "new_version": new_version,
        },
        req_changed,
    )


def restart_app(before_exit=None):
    """Restart the current Python desktop application cleanly."""
    if before_exit is not None:
        try:
            before_exit()
        except Exception:
            pass
    main_script = str(APP_DIR / "main.py")
    subprocess.Popen([sys.executable, main_script], cwd=str(APP_DIR))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)
