import hashlib
import logging
import math
from pathlib import Path
from typing import Optional
import numpy as np
from PIL import Image


logger = logging.getLogger(__name__)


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
    except Exception as exc:
        logger.warning("Failed to compute image hashes for %s: %s", path, exc)
        return None


def hamming_hex(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


class HashIndex:
    """Vectorized exact pHash similarity index.

    The previous 32 x 2-bit band index pruned almost nothing (two random
    64-bit hashes share at least one band with very high probability), so
    every query degraded to a full Python scan.  This implementation keeps
    the same public API and return shape but stores hashes as ``np.uint64``
    and computes XOR + popcount for the whole corpus with NumPy.  No band
    pruning is performed: the threshold and aspect masks are exact.
    """

    def __init__(self, records):
        self.records = list(records)
        hashes = np.empty(len(self.records), dtype=np.uint64)
        aspects = np.empty(len(self.records), dtype=np.float64)
        for idx, rec in enumerate(self.records):
            hashes[idx] = np.uint64(int(rec["phash"], 16))
            aspects[idx] = float(rec.get("aspect") or 0)
        self._hashes = hashes
        self._aspects = aspects

    def query(self, phash: str, aspect: float, threshold: int = 8,
              aspect_tolerance: float = 0.10):
        if not self.records:
            return []
        aspect = float(aspect)
        if aspect <= 0:
            return []
        ph = np.uint64(int(phash, 16))
        xor = np.bitwise_xor(self._hashes, ph)
        # View the uint64 words as bytes (order is irrelevant for popcount),
        # expand to bits and sum per record.  Max distance is 64, so uint8
        # is plenty and keeps the reduction cheap.
        dist = np.unpackbits(
            np.ascontiguousarray(xor).view(np.uint8).reshape(-1, 8), axis=1
        ).sum(axis=1, dtype=np.uint8)
        with np.errstate(divide="ignore", invalid="ignore"):
            deltas = np.abs(self._aspects - aspect) / np.maximum(self._aspects, aspect)
        mask = (
            (self._aspects > 0)
            & np.isfinite(deltas)
            & (deltas <= aspect_tolerance)
            & (dist <= threshold)
        )
        hits = [
            (self.records[int(idx)], int(dist[idx]), float(deltas[idx]))
            for idx in np.nonzero(mask)[0]
        ]
        hits.sort(key=lambda x: (x[1], x[2]))
        return hits
