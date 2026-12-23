import shutil
from pathlib import Path
from typing import Callable, Optional, Tuple


def is_subpath(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def migrate_directory(
    src: Path,
    dst: Path,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[int, int]:
    """Move all files from `src` to `dst`, preserving relative structure.

    Returns `(moved_files, moved_bytes)`.
    """
    src = Path(src).resolve()
    dst = Path(dst).resolve()
    if src == dst:
        return 0, 0
    if not src.exists():
        dst.mkdir(parents=True, exist_ok=True)
        return 0, 0
    if is_subpath(dst, src):
        raise ValueError("目标目录不能是当前目录的子文件夹，请选择其他位置。")

    dst.mkdir(parents=True, exist_ok=True)
    files = [p for p in src.rglob("*") if p.is_file()]
    total = len(files)
    moved_files = 0
    moved_bytes = 0

    for idx, f in enumerate(files, 1):
        rel = f.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        size = f.stat().st_size
        shutil.copy2(str(f), str(target))
        if target.exists() and target.stat().st_size == size:
            try:
                f.unlink()
            except OSError:
                pass
        moved_files += 1
        moved_bytes += size
        if progress_cb:
            progress_cb(idx, total, f"迁移中 {idx}/{total}：{rel.name}")

    # Clean up empty source subdirectories (keep src root itself)
    for d in sorted(src.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if d.is_dir():
            try:
                d.rmdir()
            except OSError:
                pass

    return moved_files, moved_bytes
