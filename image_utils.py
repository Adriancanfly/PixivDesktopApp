import hashlib
import math
from collections import defaultdict
from pathlib import Path
from typing import Optional
import numpy as np
from PIL import Image


def _dct_matrix(n: int) -> np.ndarray:
    k = np.arange(n)[:, None]
    i = np.arange(n)[None, :]
    m = np.cos(np.pi * (2 * i + 1) * k / (2 * n))
    m[0, :] *= 1.0 / math.sqrt(n)
    m[1:, :] *= math.sqrt(2.0 / n)
    return m


_DCT32 = _dct_matrix(32)


def _bits_to_hex(bits: np.ndarray) -> str:
    value = 0
    for bit in bits.ravel():
        value = (value << 1) | (1 if bit else 0)
    return f"{value:016x}"


def compute_image_hashes(path) -> Optional[dict]:
    p = Path(path)
    if not p.exists():
        return None
    try:
        digest = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        with Image.open(p) as im:
            im.load()
            width, height = im.size
            gray = im.convert("L")
            small = np.asarray(gray.resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float64)
            coeffs = _DCT32 @ small @ _DCT32.T
            ac = coeffs[:8, :8].ravel()[1:]  # 63 AC coefficients
            med = np.median(ac)
            pbits = np.zeros(64, dtype=np.uint8)
            pbits[:63] = (ac > med).astype(np.uint8)
            pixels = np.asarray(gray.resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
            dbits = (pixels[:, 1:] > pixels[:, :-1]).astype(np.uint8)
        return {
            "sha256": digest.hexdigest(),
            "phash": _bits_to_hex(pbits),
            "dhash": _bits_to_hex(dbits),
            "width": int(width), "height": int(height),
            "aspect": float(width) / float(height) if height else 0.0,
        }
    except Exception:
        return None


def hamming_hex(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


class HashIndex:
    """32 x 2-bit band index for 64-bit pHash candidates (complete for threshold <= 31)."""

    BAND_COUNT = 32
    BAND_BITS = 2

    def __init__(self, records):
        self.records = list(records)
        self.buckets = [defaultdict(list) for _ in range(self.BAND_COUNT)]
        for idx, rec in enumerate(self.records):
            ph = int(rec["phash"], 16)
            for band in range(self.BAND_COUNT):
                self.buckets[band][(ph >> (self.BAND_BITS * band)) & 0x3].append(idx)

    def query(self, phash: str, aspect: float, threshold: int = 8,
              aspect_tolerance: float = 0.10):
        ph = int(phash, 16)
        candidates = set()
        for band in range(self.BAND_COUNT):
            candidates.update(self.buckets[band].get((ph >> (self.BAND_BITS * band)) & 0x3, ()))
        hits = []
        for idx in candidates:
            rec = self.records[idx]
            ra = float(rec.get("aspect") or 0)
            if ra <= 0 or aspect <= 0:
                continue
            delta = abs(ra - aspect) / max(ra, aspect)
            if delta > aspect_tolerance:
                continue
            dist = (ph ^ int(rec["phash"], 16)).bit_count()
            if dist <= threshold:
                hits.append((rec, dist, delta))
        hits.sort(key=lambda x: (x[1], x[2]))
        return hits
