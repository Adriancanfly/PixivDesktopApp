import tempfile, unittest
from pathlib import Path
from PIL import Image
import numpy as np
from image_utils import compute_image_hashes, hamming_hex, HashIndex


class ImageUtilsTests(unittest.TestCase):
    def test_hashes_and_sha256(self):
        tmp = Path(tempfile.mkdtemp())
        p1, p2 = tmp / "a.png", tmp / "b.jpg"
        arr = np.zeros((240, 180, 3), dtype=np.uint8)
        arr[40:200, 30:150] = (220, 60, 40)
        arr[80:120, 60:100] = (20, 180, 220)
        Image.fromarray(arr).save(p1)
        Image.fromarray(arr).save(p2, "JPEG", quality=75)
        h1 = compute_image_hashes(p1)
        h2 = compute_image_hashes(p2)
        self.assertEqual(len(h1["phash"]), 16)
        self.assertNotEqual(h1["sha256"], h2["sha256"])  # bytes differ after JPEG
        self.assertLessEqual(hamming_hex(h1["phash"], h2["phash"]), 8)

    def test_distinct_images_are_far(self):
        tmp = Path(tempfile.mkdtemp())
        a, b = tmp / "a.png", tmp / "b.png"
        arr = np.full((200, 200, 3), 255, dtype=np.uint8); arr[:100] = 0
        Image.fromarray(arr).save(a)
        arr2 = np.full((200, 200, 3), 255, dtype=np.uint8); arr2[:, :100] = 0
        Image.fromarray(arr2).save(b)
        self.assertGreater(hamming_hex(
            compute_image_hashes(a)["phash"], compute_image_hashes(b)["phash"]), 8)

    def test_hash_index_finds_candidate(self):
        tmp = Path(tempfile.mkdtemp()); p = tmp / "x.png"
        Image.fromarray(np.random.default_rng(1).integers(0, 255, (160, 160, 3), dtype=np.uint8)).save(p)
        h = compute_image_hashes(p)
        idx = HashIndex([{"key": ("pixiv", 1, 0), "phash": h["phash"], "aspect": h["aspect"]}])
        hits = idx.query(h["phash"], h["aspect"], threshold=0)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][1], 0)
        self.assertEqual(idx.query(h["phash"], 2.5, threshold=8), [])  # aspect rejected

    def test_hash_index_large_corpus_exact_near_and_aspect(self):
        rng = np.random.default_rng(20261228)
        raw = rng.integers(0, 1 << 32, size=(1000, 2), dtype=np.uint64)
        values = (raw[:, 0] << np.uint64(32)) | raw[:, 1]
        target = 0x0123456789ABCDEF
        near5 = target ^ 0x1F  # differs from target in 5 bits
        records = [
            {"key": index, "phash": f"{int(value):016x}", "aspect": 1.0}
            for index, value in enumerate(values)
        ]
        records.extend([
            {"key": "exact", "phash": f"{target:016x}", "aspect": 1.0},
            {"key": "near5", "phash": f"{near5:016x}", "aspect": 1.0},
            {"key": "near5_aspect", "phash": f"{near5:016x}", "aspect": 1.05},
            {"key": "aspect_far", "phash": f"{target:016x}", "aspect": 1.6},
        ])
        index = HashIndex(records)

        exact_hits = index.query(f"{target:016x}", 1.0, threshold=0)
        self.assertEqual(
            [(hit[0]["key"], hit[1], hit[2]) for hit in exact_hits],
            [("exact", 0, 0.0)],
        )

        near_hits = index.query(f"{target:016x}", 1.0, threshold=8)
        self.assertEqual(
            [hit[0]["key"] for hit in near_hits],
            ["exact", "near5", "near5_aspect"],
        )
        self.assertEqual([hit[1] for hit in near_hits], [0, 5, 5])
        self.assertGreater(near_hits[2][2], near_hits[1][2])
        self.assertNotIn("aspect_far", [hit[0]["key"] for hit in near_hits])

        far_hits = index.query(f"{target:016x}", 1.6, threshold=0)
        self.assertEqual([hit[0]["key"] for hit in far_hits], ["aspect_far"])

    def test_bad_file_returns_none(self):
        tmp = Path(tempfile.mkdtemp()); p = tmp / "bad.png"; p.write_bytes(b"not an image")
        with self.assertLogs("image_utils", level="WARNING") as logs:
            self.assertIsNone(compute_image_hashes(p))
        self.assertTrue(any("bad.png" in message for message in logs.output))


if __name__ == "__main__":
    unittest.main()
