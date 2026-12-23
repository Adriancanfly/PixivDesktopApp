import time
from pathlib import Path
from typing import Tuple

import config


def format_size(num_bytes: int) -> str:
    n = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024.0:
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return f"{n:.1f} TB"


def get_cache_stats() -> Tuple[int, int]:
    cnt = 0
    total_b = 0
    for d in config.get_cache_dirs():
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if p.is_file():
                try:
                    total_b += p.stat().st_size
                    cnt += 1
                except OSError:
                    pass
    return cnt, total_b


def cleanup_cache(max_age_days: int = 30) -> Tuple[int, int]:
    """Delete cached thumbnails/previews/avatars older than max_age_days (0 = delete all)."""
    now = time.time()
    cutoff = 0 if max_age_days <= 0 else now - max_age_days * 86400
    deleted = 0
    freed = 0
    for d in config.get_cache_dirs():
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if not p.is_file():
                continue
            try:
                st = p.stat()
                if max_age_days <= 0 or st.st_mtime < cutoff:
                    p.unlink()
                    deleted += 1
                    freed += st.st_size
            except OSError:
                pass
    return deleted, freed
