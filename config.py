import json
import sys
import threading
from pathlib import Path

def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


# When packaged as a PyInstaller executable, __file__ lives in a temporary
# extraction folder.  Keep user data next to the .exe so it survives updates.
APP_DIR = Path(sys.executable).resolve().parent if _is_frozen() else Path(__file__).resolve().parent
# Bundled read-only resources (icon, etc.) are extracted to sys._MEIPASS.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
DATA_DIR = APP_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_PATH = DATA_DIR / "config.json"
DEFAULT_DOWNLOAD_DIR = str(APP_DIR / "downloads")
DEFAULT_CACHE_DIR = str(DATA_DIR)
DB_PATH = DATA_DIR / "pixiv_library.db"


def _read_saved_cache_dir() -> Path:
    if CONFIG_PATH.exists():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            raw = (loaded.get("cache_dir") or "").strip() if isinstance(loaded, dict) else ""
            if raw:
                return Path(raw)
        except Exception:
            pass
    return Path(DEFAULT_CACHE_DIR)


CACHE_BASE_DIR = _read_saved_cache_dir()
THUMB_CACHE_DIR = CACHE_BASE_DIR / "thumb_cache"
ONLINE_PREVIEW_CACHE_DIR = CACHE_BASE_DIR / "online_preview_cache"
LOCAL_THUMB_CACHE_DIR = CACHE_BASE_DIR / "local_thumb_cache"
AVATAR_CACHE_DIR = CACHE_BASE_DIR / "avatar_cache"

for _d in (THUMB_CACHE_DIR, ONLINE_PREVIEW_CACHE_DIR, LOCAL_THUMB_CACHE_DIR, AVATAR_CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def set_cache_base_dir(new_dir: str):
    """Update active cache directory paths in-place after user changes/migrates cache dir."""
    global CACHE_BASE_DIR, THUMB_CACHE_DIR, ONLINE_PREVIEW_CACHE_DIR, LOCAL_THUMB_CACHE_DIR, AVATAR_CACHE_DIR
    CACHE_BASE_DIR = Path(new_dir)
    THUMB_CACHE_DIR = CACHE_BASE_DIR / "thumb_cache"
    ONLINE_PREVIEW_CACHE_DIR = CACHE_BASE_DIR / "online_preview_cache"
    LOCAL_THUMB_CACHE_DIR = CACHE_BASE_DIR / "local_thumb_cache"
    AVATAR_CACHE_DIR = CACHE_BASE_DIR / "avatar_cache"
    for _d in (THUMB_CACHE_DIR, ONLINE_PREVIEW_CACHE_DIR, LOCAL_THUMB_CACHE_DIR, AVATAR_CACHE_DIR):
        _d.mkdir(parents=True, exist_ok=True)


def get_cache_dirs():
    return (THUMB_CACHE_DIR, ONLINE_PREVIEW_CACHE_DIR, LOCAL_THUMB_CACHE_DIR, AVATAR_CACHE_DIR)


DEFAULT_CONFIG = {
    "refresh_token": "",
    "user_id": 0,
    "user_name": "",
    "user_account": "",
    "download_dir": DEFAULT_DOWNLOAD_DIR,
    "cache_dir": DEFAULT_CACHE_DIR,
    "proxy": "",
    "include_private_following": True,
    "include_r18": True,
    "show_r18": True,
    "pending_download_task": None,
    "write_sidecar_json": True,
    "request_delay_sec": 0.4,
    "download_delay_sec": 0.25,
    "max_pages_per_artist": 0,
    "skip_existing": True,
    "auto_skip_exact_duplicates": True,
    "dedup_phash_threshold": 8,
    "local_source_filter": "all",
    "theme": "dark",
    "background_color": "#24252a",
    "background_image": "",
    "background_glass": True,
    "background_blur_radius": 24,
    "background_image_opacity": 75,
    "auto_check_update": True,
    "thumb_cache_days": 30,  # 0 = 永久保留
}


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self):
        with self._lock:
            if self.path.exists():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        self.data.update(loaded)
                except Exception:
                    pass
            Path(self.data["download_dir"]).mkdir(parents=True, exist_ok=True)
            Path(self.data.get("cache_dir") or DEFAULT_CACHE_DIR).mkdir(parents=True, exist_ok=True)

    def save(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    def get(self, key, default=None):
        with self._lock:
            return self.data.get(key, default)

    def set(self, key, value, auto_save: bool = True):
        with self._lock:
            self.data[key] = value
            if auto_save:
                self.save()
