import unittest
from pathlib import Path

from workers import ThumbBatchWorker


class _FallbackProvider:
    def __init__(self):
        self.calls = []

    def download_thumbnail_to_cache(self, illust_id, url):
        self.calls.append((illust_id, url))
        if "180x180" in url:
            return None
        return Path("fallback.jpg")


class ThumbBatchWorkerTests(unittest.TestCase):
    def test_fetch_one_falls_back_to_large_url_when_thumbnail_fails(self):
        provider = _FallbackProvider()
        worker = ThumbBatchWorker(provider, [], max_workers=1)
        result = worker._fetch_one({
            "illust_id": 7,
            "thumb_url": "https://example.test/data/180x180/7.jpg",
            "large_url": "https://example.test/data/sample/7.jpg",
        })

        self.assertEqual(
            provider.calls,
            [
                (7, "https://example.test/data/180x180/7.jpg"),
                (7, "https://example.test/data/sample/7.jpg"),
            ],
        )
        self.assertEqual(result, (7, "fallback.jpg"))

    def test_fetch_one_deduplicates_urls_and_falls_back_to_original(self):
        provider = _FallbackProvider()
        worker = ThumbBatchWorker(provider, [], max_workers=1)
        result = worker._fetch_one({
            "illust_id": 8,
            "thumb_url": "https://example.test/data/180x180/8.jpg",
            "large_url": "https://example.test/data/180x180/8.jpg",
            "original_urls": [
                "https://example.test/data/original/8.jpg",
                "https://example.test/data/original/8-alt.jpg",
            ],
        })

        self.assertEqual(
            provider.calls,
            [
                (8, "https://example.test/data/180x180/8.jpg"),
                (8, "https://example.test/data/original/8.jpg"),
            ],
        )
        self.assertEqual(result, (8, "fallback.jpg"))


if __name__ == "__main__":
    unittest.main()
