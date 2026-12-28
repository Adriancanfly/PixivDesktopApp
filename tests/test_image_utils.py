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

    def test_bad_file_returns_none(self):
        tmp = Path(tempfile.mkdtemp()); p = tmp / "bad.png"; p.write_bytes(b"not an image")
        self.assertIsNone(compute_image_hashes(p))


if __name__ == "__main__":
    unittest.main()
