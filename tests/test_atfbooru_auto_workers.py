import unittest

from providers.atfbooru_provider import AutoApiAccessError
from workers import (
    AutoDownloadBookmarksWorker,
    AutoDownloadFollowingWorker,
    DownloadArtistAllWorker,
    OnlineFeedWorker,
    _client_source,
    _download_illust,
    _fetch_auto_feed,
    _get_artist_illusts,
    _resolve_auto_illust,
    _retry_missed_and_failed,
)


def _work(iid=1, artist_id=7, artist_name="Artist", account="artist_tag"):
    return {
        "illust_id": iid,
        "source": "atfbooru",
        "title": f"Work {iid}",
        "artist_id": artist_id,
        "artist_name": artist_name,
        "artist_account": account,
        "x_restrict": 0,
        "page_count": 1,
        "tags": [],
        "original_urls": [f"https://booru.allthefallen.moe/data/original/{iid}.jpg"],
        "large_url": "",
        "thumb_url": "",
    }


class _Signal:
    def __init__(self):
        self.messages = []

    def emit(self, *args):
        self.messages.append(args if len(args) != 1 else args[0])


class _AutoApiClient:
    source_id = "atfbooru"
    auto_download_uses_api = True

    def __init__(self, works=None, artists=None):
        self.works = list(works or [_work()])
        self.artists = list(artists or [])
        self.artist_calls = []
        self.feed_calls = []
        self.download_calls = []
        self.resolve_calls = []
        self.feed_error = None

    def get_all_following_artists(self, include_private=True, delay=0.35):
        return list(self.artists)

    def fetch_following_artists_page(self, restrict="public", next_qs=None):
        return [], None

    def get_artist_illusts(
        self,
        artist_id,
        max_pages=0,
        delay=0.35,
        stop_check=None,
        artist_name="",
        artist_account="",
    ):
        self.artist_calls.append(
            {
                "artist_id": artist_id,
                "artist_name": artist_name,
                "artist_account": artist_account,
            }
        )
        return list(self.works)

    def fetch_auto_feed(self, **kwargs):
        self.feed_calls.append(kwargs)
        if self.feed_error is not None:
            raise self.feed_error
        return list(self.works), None

    def resolve_auto_downloadable_illust(self, illust_or_id):
        self.resolve_calls.append(illust_or_id)
        if isinstance(illust_or_id, dict):
            return illust_or_id
        return _work(int(illust_or_id))

    def download_illust_to_library(self, **kwargs):
        self.download_calls.append(kwargs)
        return 1, 0


class _SourceRecordingDb:
    def __init__(self, failed=None):
        self.calls = []
        self.failed = list(failed or [])

    def _record(self, name, args, kwargs):
        self.calls.append((name, args, kwargs))

    def get_failed_downloads(self, **kwargs):
        self._record("get_failed_downloads", (), kwargs)
        return list(self.failed)

    def get_incomplete_local_illust_ids(self, **kwargs):
        self._record("get_incomplete_local_illust_ids", (), kwargs)
        return []

    def upsert_artist(self, *args, **kwargs):
        self._record("upsert_artist", args, kwargs)

    def get_excluded_auto_artist_ids(self, **kwargs):
        self._record("get_excluded_auto_artist_ids", (), kwargs)
        return set()

    def is_artist_excluded_from_auto(self, artist_id, **kwargs):
        self._record("is_artist_excluded_from_auto", (artist_id,), kwargs)
        return False

    def get_online_bookmark_ids(self, **kwargs):
        self._record("get_online_bookmark_ids", (), kwargs)
        return set()

    def upsert_online_bookmarks_batch(self, items, **kwargs):
        self._record("upsert_online_bookmarks_batch", (items,), kwargs)

    def set_illust_bookmarked(self, illust_id, state, **kwargs):
        self._record("set_illust_bookmarked", (illust_id, state), kwargs)

    def clear_failed_download(self, illust_id, **kwargs):
        self._record("clear_failed_download", (illust_id,), kwargs)

    def record_failed_download(self, illust_id, **kwargs):
        self._record("record_failed_download", (illust_id,), kwargs)

    def calls_named(self, name):
        return [c for c in self.calls if c[0] == name]


class _PixivLikeClient:
    source_id = "pixiv"

    def get_artist_illusts(self, artist_id, max_pages=0, delay=0.35, stop_check=None):
        return [{"illust_id": 3, "source": "pixiv"}]

    def download_illust_to_library(self, **kwargs):
        self.last_download = kwargs
        return 1, 0

    def resolve_downloadable_illust(self, illust_or_id):
        return {"illust_id": int(illust_or_id), "source": "pixiv"}, "ok"

    def fetch_online_feed(self, **kwargs):
        self.last_feed = kwargs
        return [], None


class _OnlineFeedClient:
    def __init__(self):
        self.calls = []

    def fetch_online_feed(self, **kwargs):
        self.calls.append(kwargs)
        return [], None


class AutoWorkerHelperTests(unittest.TestCase):
    def test_client_source_prefers_provider_source(self):
        self.assertEqual(_client_source(_AutoApiClient()), "atfbooru")
        self.assertEqual(_client_source(_PixivLikeClient()), "pixiv")

    def test_download_helper_only_passes_auto_download_for_api_providers(self):
        auto = _AutoApiClient()
        _download_illust(auto, illust=_work(), download_dir="d", db=object())
        self.assertTrue(auto.download_calls[-1].get("auto_download"))

        pixiv = _PixivLikeClient()
        _download_illust(pixiv, illust=_work(), download_dir="d", db=object())
        self.assertNotIn("auto_download", pixiv.last_download)

    def test_auto_resolution_prefers_dedicated_api_method(self):
        client = _AutoApiClient()
        resolved, status = _resolve_auto_illust(client, 5)
        self.assertEqual(status, "ok")
        self.assertEqual(resolved["illust_id"], 5)
        self.assertEqual(client.resolve_calls, [5])

    def test_auto_feed_prefers_dedicated_api_method(self):
        client = _AutoApiClient(works=[_work(8)])
        items, cursor = _fetch_auto_feed(client, mode="bookmarks", next_qs=None)
        self.assertEqual([i["illust_id"] for i in items], [8])
        self.assertIsNone(cursor)
        self.assertEqual(client.feed_calls[0]["mode"], "bookmarks")

    def test_artist_listing_passes_account_only_for_api_provider(self):
        client = _AutoApiClient()
        _get_artist_illusts(
            client, 7, artist_name="Artist", artist_account="artist_tag"
        )
        self.assertEqual(client.artist_calls[-1]["artist_account"], "artist_tag")

        pixiv = _PixivLikeClient()
        items = _get_artist_illusts(
            pixiv, 9, artist_name="P", artist_account="p"
        )
        self.assertEqual(items[0]["illust_id"], 3)

    def test_online_feed_worker_forwards_artist_account(self):
        client = _OnlineFeedClient()
        worker = OnlineFeedWorker(
            client=client,
            mode="artist",
            artist_id=7,
            artist_name="Bob Artist",
            artist_account="bob_artist",
        )
        worker.run()
        self.assertEqual(client.calls[0]["mode"], "artist")
        self.assertEqual(client.calls[0]["artist_id"], 7)
        self.assertEqual(client.calls[0]["artist_name"], "Bob Artist")
        self.assertEqual(client.calls[0]["artist_account"], "bob_artist")


class AutoWorkerSourceIsolationTests(unittest.TestCase):
    def test_retry_missed_and_failed_uses_api_resolution_and_source(self):
        client = _AutoApiClient()
        db = _SourceRecordingDb(failed=[{"illust_id": 9}])
        log, progress, saved = _Signal(), _Signal(), _Signal()

        stats = _retry_missed_and_failed(
            client=client,
            db=db,
            config={
                "download_dir": "d",
                "write_sidecar_json": False,
                "download_delay_sec": 0.0,
            },
            source_mode="following",
            include_r18=True,
            stop_check=lambda: False,
            log_msg=log,
            progress=progress,
            illust_saved=saved,
        )

        self.assertEqual(stats["dl"], 1)
        self.assertEqual(client.resolve_calls, [9])
        self.assertTrue(client.download_calls[-1].get("auto_download"))
        for name in (
            "get_failed_downloads",
            "get_incomplete_local_illust_ids",
            "clear_failed_download",
        ):
            for _name, _args, kwargs in db.calls_named(name):
                self.assertEqual(kwargs.get("source"), "atfbooru", name)

    def test_following_worker_uses_source_scoped_db_and_api_client(self):
        artist = {
            "artist_id": 7,
            "name": "Artist",
            "account": "artist_tag",
        }
        client = _AutoApiClient(works=[_work()], artists=[artist])
        db = _SourceRecordingDb()
        worker = AutoDownloadFollowingWorker(
            client=client,
            db=db,
            config={
                "download_dir": "d",
                "skip_existing": True,
                "write_sidecar_json": False,
                "request_delay_sec": 0.0,
                "download_delay_sec": 0.0,
            },
        )

        worker.run()

        self.assertTrue(client.download_calls)
        self.assertTrue(client.download_calls[0].get("auto_download"))
        self.assertEqual(client.artist_calls[0]["artist_account"], "artist_tag")
        for name in (
            "upsert_artist",
            "get_excluded_auto_artist_ids",
            "is_artist_excluded_from_auto",
            "clear_failed_download",
        ):
            calls = db.calls_named(name)
            self.assertTrue(calls, name)
            for _name, _args, kwargs in calls:
                self.assertEqual(kwargs.get("source"), "atfbooru", name)

    def test_bookmarks_worker_uses_auto_feed_and_source_scoped_db(self):
        client = _AutoApiClient(works=[_work(11)])
        db = _SourceRecordingDb()
        worker = AutoDownloadBookmarksWorker(
            client=client,
            db=db,
            config={
                "download_dir": "d",
                "skip_existing": True,
                "write_sidecar_json": False,
                "request_delay_sec": 0.0,
                "download_delay_sec": 0.0,
            },
        )

        worker.run()

        self.assertTrue(client.feed_calls)
        self.assertEqual(client.feed_calls[0]["mode"], "bookmarks")
        self.assertTrue(client.download_calls[0].get("auto_download"))
        for name in (
            "get_online_bookmark_ids",
            "upsert_online_bookmarks_batch",
            "set_illust_bookmarked",
            "clear_failed_download",
        ):
            calls = db.calls_named(name)
            self.assertTrue(calls, name)
            for _name, _args, kwargs in calls:
                self.assertEqual(kwargs.get("source"), "atfbooru", name)

    def test_bookmarks_worker_surfaces_access_error_and_stops(self):
        client = _AutoApiClient()
        client.feed_error = AutoApiAccessError("需要重新验证登录")
        db = _SourceRecordingDb()
        failed = []
        worker = AutoDownloadBookmarksWorker(
            client=client,
            db=db,
            config={
                "download_dir": "d",
                "skip_existing": True,
                "write_sidecar_json": False,
                "request_delay_sec": 0.0,
                "download_delay_sec": 0.0,
            },
        )
        worker.failed.connect(failed.append)

        worker.run()

        self.assertEqual(failed, ["需要重新验证登录"])
        self.assertEqual(client.download_calls, [])

    def test_artist_all_worker_passes_account_source_and_auto_download(self):
        client = _AutoApiClient(works=[_work(21)])
        db = _SourceRecordingDb()
        worker = DownloadArtistAllWorker(
            client=client,
            db=db,
            config={
                "download_dir": "d",
                "skip_existing": True,
                "write_sidecar_json": False,
                "request_delay_sec": 0.0,
                "download_delay_sec": 0.0,
            },
            artist_id=7,
            artist_name="Artist",
            artist_account="artist_tag",
        )

        worker.run()

        self.assertEqual(client.artist_calls[0]["artist_account"], "artist_tag")
        self.assertEqual(client.artist_calls[0]["artist_name"], "Artist")
        self.assertTrue(client.download_calls[0].get("auto_download"))
        calls = db.calls_named("clear_failed_download")
        self.assertTrue(calls)
        self.assertEqual(calls[0][2].get("source"), "atfbooru")


if __name__ == "__main__":
    unittest.main()
