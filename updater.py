import json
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

    # Source installs update from the source .zip; the packaged .exe updates
    # itself from the Windows executable asset.
    download_url = ""
    asset_name = ""
    download_url, asset_name = _pick_release_asset(data.get("assets"))
    if not download_url and not is_frozen_app() and data.get("zipball_url"):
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


def _write_manifest(backup_dir: Path, payload: dict):
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / "manifest.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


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
            if (
                rel_path.parts[0] in PROTECTED_TOP_DIRS
                or rel_path.suffix.lower() in PROTECTED_EXTS
                or (
                    not is_frozen_app()
                    and (rel_path.suffix.lower() == ".exe" or rel_path.parts[0] == "_internal")
                )
            ):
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
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if existed:
                updated_files.append(rel)
            else:
                created_files.append(rel)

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
        },
    )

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
            "created_count": len(created_files),
            "skipped_count": len(skipped_files),
            "backup_dir": str(backup_dir),
            "new_version": new_version,
            "from_version": from_version,
            "to_version": to_version,
        },
        req_changed,
    )


# =============================================================================
# Version rollback
# =============================================================================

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

    api_url = f"https://api.github.com/repos/{clean_repo}/releases?per_page={int(per_page)}"
    proxies = {"http": proxy, "https": proxy} if proxy else None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "PixivDesktopApp-Updater",
    }
    resp = requests.get(api_url, headers=headers, proxies=proxies, timeout=timeout)
    if resp.status_code == 404:
        raise RuntimeError(
            f"未在 GitHub 仓库 {clean_repo} 找到任何 Release（请确认仓库名正确且已发布过版本）。"
        )
    if not resp.ok:
        raise RuntimeError(f"GitHub API 请求失败 (HTTP {resp.status_code})：{resp.text[:240]}")

    releases: List[dict] = []
    for item in resp.json() or []:
        if item.get("draft"):
            continue
        tag_name = (item.get("tag_name") or "").strip()
        if not tag_name or not re.match(r"^[vV]?\d", tag_name):
            continue
        if not is_newer_version(current_version, tag_name):
            continue

        download_url = ""
        asset_name = ""
        download_url, asset_name = _pick_release_asset(item.get("assets"))
        has_asset = bool(download_url)
        if not download_url and not is_frozen_app() and item.get("zipball_url"):
            download_url = item["zipball_url"]
            asset_name = f"{clean_repo.replace('/', '_')}_{tag_name}.zip"

        releases.append(
            {
                "repo": clean_repo,
                "tag_name": tag_name,
                "version": tag_name.lstrip("vV") or tag_name,
                "release_name": (item.get("name") or tag_name).strip(),
                "notes": (item.get("body") or "").strip(),
                "html_url": item.get("html_url") or f"https://github.com/{clean_repo}/releases",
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

    label = f"备份 {backup_dir.name}"
    if info.get("to_version"):
        label += f"（回退至 v{info['to_version']}）"
    log(f"开始回退：{label}")

    # 1) Restore files that existed before the update / rollback.
    for rel in info.get("updated_files") or []:
        rel_path = _safe_relative_path(rel)
        if rel_path is None:
            errors.append(f"跳过不安全的路径：{rel}")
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
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            restored += 1
        except OSError as e:
            errors.append(f"还原失败 {rel}：{e}")

    # 2) Remove files that were newly created by the reverted update.
    for rel in info.get("created_files") or []:
        rel_path = _safe_relative_path(rel)
        if rel_path is None:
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
        },
    )
    log(f"回退前的当前版本已备份至：{pre_dir}（可再次回退恢复）")

    # 4) Sync dependencies when requirements.txt was restored to an older version.
    req_after = (APP_DIR / "requirements.txt").read_bytes() if (APP_DIR / "requirements.txt").exists() else b""
    if req_after != req_before and req_after:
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

    to_version = _read_version_file()
    log(f"回退完成，当前版本：{('v' + to_version) if to_version else '未知'}")

    return {
        "backup_name": backup_dir.name,
        "restored_count": restored,
        "deleted_count": deleted,
        "from_version": current_version,
        "to_version": to_version,
        "pre_rollback_backup": str(pre_dir),
        "errors": errors,
    }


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
        "setlocal",
        f'set "TARGET_DIR={target.parent}"',
        f'set "STAGE_DIR={stage_dir}"',
        f'set "EXE_NAME={target.name}"',
        "ping -n 2 127.0.0.1 >nul",
        ":retry",
        'copy /Y "%STAGE_DIR%\\%EXE_NAME%" "%TARGET_DIR%\\%EXE_NAME%" >nul 2>nul',
        "if errorlevel 1 (",
        "  ping -n 2 127.0.0.1 >nul",
        "  goto retry",
        ")",
        'if not exist "%STAGE_DIR%\\_internal" goto launch',
        'robocopy "%STAGE_DIR%\\_internal" "%TARGET_DIR%\\_internal" /MIR /NFL /NDL /NJH /NJS /NP >nul',
        "if errorlevel 8 (",
        "  ping -n 2 127.0.0.1 >nul",
        "  goto retry",
        ")",
        ":launch",
        'start "" "%TARGET_DIR%\\%EXE_NAME%"',
        'rmdir /s /q "%STAGE_DIR%" >nul 2>nul',
        'del "%~f0" >nul 2>nul',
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
