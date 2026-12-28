import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from config import Config
from database import Database
import library_service as ls


class HashScanLogicTests(unittest.TestCase):
    def test_scan_creates_pairs_and_ignores(self):
        tmp = Path(tempfile.mkdtemp())
        db = Database(tmp / "lib.db")
        cfg = Config(tmp / "config.json")
        arr = np.zeros((160, 160, 3), dtype=np.uint8)
        arr[:80] = 220
        paths = []
        for i, (src, quality) in enumerate(
            [("pixiv", None), ("atfbooru", 70)]
        ):
            path = tmp / f"{i}.{'png' if quality is None else 'jpg'}"
            if quality is None:
                Image.fromarray(arr).save(path)
            else:
                Image.fromarray(arr).save(path, "JPEG", quality=quality)
            paths.append(path)
            db.upsert_illust(
                {
                    "source": src,
                    "illust_id": i + 1,
                    "artist_id": 1,
                    "artist_name": "A",
                    "title": str(i),
                    "width": 160,
                    "height": 160,
                },
                [],
                source=src,
            )
            db.upsert_image(
                i + 1,
                0,
                str(path),
                "u",
                160,
                160,
                path.stat().st_size,
                source=src,
            )

        self.assertEqual(len(db.get_images_missing_hashes()), 2)
        ls.register_saved_image(db, "pixiv", 1, 0, str(paths[0]), cfg)
        result = ls.register_saved_image(db, "atfbooru", 2, 0, str(paths[1]), cfg)
        self.assertFalse(result["deleted"])
        groups = db.get_pending_duplicate_groups()
        self.assertEqual(len(groups), 1)

        pair_id = groups[0]["pair_ids"][0]
        db.ignore_duplicate_pair(pair_id)
        self.assertEqual(db.get_pending_duplicate_groups(), [])


if __name__ == "__main__":
    unittest.main()
