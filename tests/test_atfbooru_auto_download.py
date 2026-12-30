import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from config import Config
from database import Database
from providers.atfbooru_provider import (
    ATFBooruProvider,
    AutoApiAccessError,
    AutoApiBudgetExceeded,
    AutoApiRateLimiter,
)
from providers.base import ProviderError, UnavailableIllustError


class _Response:
    def __init__(
        self,
        status_code=200,
        json_data=None,
        text="",
        content_type="application/json",
        headers=None,
    ):
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.headers = {"Content-Type": content_type}
        if headers:
            self.headers.update(headers)
        self.content = text.encode("utf-8")
        self.closed = False

    def json(self):
        return self._json_data

    def iter_content(self, chunk_size=65536):
        if self.content:
            yield self.content

    def close(self):
        self.closed = True


def _post(post_id, **extra):
    data = {
        "id": post_id,
        "file_ext": "jpg",
        "file_url": f"https://booru.allthefallen.moe/data/original/{post_id}.jpg",
        "large_file_url": f"https://booru.allthefallen.moe/data/sample/{post_id}.jpg",
        "preview_file_url": f"https://booru.allthefallen.moe/data/180x180/{post_id}.jpg",
        "tag_string_artist": "artist",
        "tag_string": "artist",
        "created_at": "2026-01-01T00:00:00Z",
    }
    data.update(extra)
    return data


def _png_bytes():
    buf = BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


def _provider_with_cookie():
    provider = ATFBooruProvider()
    provider._session.cookies.set(
        "atf-anti-bot", "ok", domain=".allthefallen.moe", path="/"
    )
    provider._auto_limiter = AutoApiRateLimiter(
        min_interval=0.0,
        hourly_limit=1000,
        clock=lambda: 0.0,
        sleep=lambda _s: None,
    )
    return provider


class _FakeClock:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class ATFBooruAutoApiTests(unittest.TestCase):
    def test_atfbooru_advertises_api_only_auto_download(self):
        self.assertTrue(ATFBooruProvider.supports_auto_download)
        self.assertTrue(ATFBooruProvider.auto_download_uses_api)

    def test_rate_limiter_enforces_interval_and_excludes_media_from_api_quota(self):
        clock = _FakeClock()
        limiter = AutoApiRateLimiter(
            min_interval=1.0,
            hourly_limit=2,
            clock=clock.clock,
            sleep=clock.sleep,
        )
        limiter.acquire(api=True)
        limiter.acquire(api=False)
        self.assertEqual(clock.sleeps, [1.0])
        limiter.acquire(api=False)
        self.assertEqual(limiter.api_requests_last_hour(), 1)

    def test_rate_limiter_hourly_budget_raises(self):
        clock = _FakeClock()
        limiter = AutoApiRateLimiter(
            min_interval=0.0,
            hourly_limit=2,
            clock=clock.clock,
            sleep=clock.sleep,
        )
        limiter.acquire(api=True)
        limiter.acquire(api=True)
        with self.assertRaises(AutoApiBudgetExceeded):
            limiter.acquire(api=True)
        self.assertEqual(limiter.api_requests_last_hour(), 2)

    def test_auto_api_requires_antibot_cookie_without_solving_pow(self):
        provider = ATFBooruProvider()
        with patch.object(provider._session, "get") as session_get, patch.object(
            provider, "_solve_verification"
        ) as solver, patch.object(provider, "_ensure_access") as ensure:
            with self.assertRaises(ProviderError) as ctx:
                provider._auto_api_get_json("/posts.json")
        self.assertIn("验证", str(ctx.exception))
        self.assertIn("登录", str(ctx.exception))
        self.assertEqual(session_get.call_count, 0)
        self.assertEqual(solver.call_count, 0)
        self.assertEqual(ensure.call_count, 0)

    def test_auto_api_challenge_html_invalidates_cookie_and_never_solves_pow(self):
        provider = _provider_with_cookie()
        response = _Response(
            200,
            text="<html><div id='challenge_id'>abc</div></html>",
            content_type="text/html; charset=utf-8",
        )
        with patch.object(
            provider._session, "get", return_value=response
        ), patch.object(provider, "_solve_verification") as solver, patch.object(
            provider, "_ensure_access"
        ) as ensure:
            with self.assertRaises(ProviderError) as ctx:
                provider._auto_api_get_json("/posts.json")
        message = str(ctx.exception)
        self.assertIn("验证", message)
        self.assertIn("登录", message)
        self.assertTrue(response.closed)
        self.assertFalse(provider._has_antibot_cookie())
        self.assertEqual(solver.call_count, 0)
        self.assertEqual(ensure.call_count, 0)

    def test_auto_api_retries_429_then_returns_json(self):
        provider = _provider_with_cookie()
        responses = [
            _Response(429, text="slow down", headers={"Retry-After": "2"}),
            _Response(200, json_data=[_post(1)]),
        ]
        calls = []

        def fake_get(url, params=None, timeout=None):
            calls.append((url, params, timeout))
            return responses.pop(0)

        with patch.object(provider._session, "get", side_effect=fake_get), patch(
            "providers.atfbooru_provider.time.sleep", return_value=None
        ) as sleep:
            result = provider._auto_api_get_json("/posts.json", params={"limit": 100})

        self.assertEqual(result, [_post(1)])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "https://booru.allthefallen.moe/posts.json")
        self.assertEqual(calls[0][1], {"limit": 100})
        sleep.assert_called_with(2.0)

    def test_auto_api_404_becomes_unavailable_illust(self):
        provider = _provider_with_cookie()
        response = _Response(404, text="not found")
        with patch.object(
            provider._session, "get", return_value=response
        ):
            with self.assertRaises(UnavailableIllustError):
                provider._auto_api_get_json("/posts/999.json")
        self.assertTrue(response.closed)

    def test_auto_api_404_html_does_not_invalidate_cookie(self):
        provider = _provider_with_cookie()
        response = _Response(
            404,
            text="<!DOCTYPE html><html><body>Not Found</body></html>",
            content_type="text/html; charset=utf-8",
        )
        with patch.object(provider._session, "get", return_value=response):
            with self.assertRaises(UnavailableIllustError):
                provider._auto_api_get_json("/posts/999.json")
        self.assertTrue(response.closed)
        self.assertTrue(provider._has_antibot_cookie())

    def test_auto_api_403_html_invalidates_cookie(self):
        provider = _provider_with_cookie()
        response = _Response(
            403,
            text="<!DOCTYPE html><html><body>challenge</body></html>",
            content_type="text/html; charset=utf-8",
        )
        with patch.object(provider._session, "get", return_value=response):
            with self.assertRaises(AutoApiAccessError):
                provider._auto_api_get_json("/posts.json")
        self.assertTrue(response.closed)
        self.assertFalse(provider._has_antibot_cookie())

    def test_auto_api_403_closes_response_and_invalidates_cookie(self):
        provider = _provider_with_cookie()
        response = _Response(403, text="forbidden")
        with patch.object(provider._session, "get", return_value=response):
            with self.assertRaises(AutoApiAccessError):
                provider._auto_api_get_json("/posts.json")
        self.assertTrue(response.closed)
        self.assertFalse(provider._has_antibot_cookie())

    def test_auto_api_detects_html_body_with_json_content_type(self):
        provider = _provider_with_cookie()
        response = _Response(
            200,
            text="  \n<!DOCTYPE html><html><body>challenge</body></html>",
            content_type="application/json",
        )
        with patch.object(
            provider._session, "get", return_value=response
        ), patch.object(provider, "_solve_verification") as solver:
            with self.assertRaises(AutoApiAccessError):
                provider._auto_api_get_json("/posts.json")
        self.assertTrue(response.closed)
        self.assertFalse(provider._has_antibot_cookie())
        solver.assert_not_called()


class ATFBooruAutoListTests(unittest.TestCase):
    def test_post_to_work_without_artist_context_keeps_first_artist(self):
        provider = _provider_with_cookie()
        work = provider._post_to_work(
            _post(1, tag_string_artist="alice_artist bob_artist")
        )
        self.assertEqual(work["artist_id"], provider.remember_artist("alice_artist"))
        self.assertEqual(work["artist_account"], "alice_artist")
        self.assertEqual(work["artist_name"], "alice artist")

    def test_get_artist_illusts_attributes_multi_artist_post_to_requested_artist(self):
        provider = _provider_with_cookie()
        provider._blacklist_loaded = True
        bob_id = provider.remember_artist("bob_artist")
        post = _post(1, tag_string_artist="alice_artist bob_artist")
        with patch.object(provider, "_auto_api_get_json", return_value=[post]):
            works = provider.get_artist_illusts(
                bob_id,
                artist_name="Bob Artist",
                artist_account="bob_artist",
                delay=0.0,
            )
        self.assertEqual(len(works), 1)
        work = works[0]
        self.assertEqual(work["artist_id"], bob_id)
        self.assertEqual(work["artist_account"], "bob_artist")
        self.assertEqual(work["artist_name"], "Bob Artist")
        self.assertEqual(
            {tag["name"] for tag in work["tags"]},
            {"alice_artist", "bob_artist"},
        )

    def test_fetch_auto_feed_artist_attributes_multi_artist_post_to_requested_artist(self):
        provider = _provider_with_cookie()
        provider._blacklist_loaded = True
        bob_id = provider.remember_artist("bob_artist")
        post = _post(2, tag_string_artist="alice_artist bob_artist")
        with patch.object(provider, "_auto_api_get_json", return_value=[post]):
            items, cursor = provider.fetch_auto_feed(
                mode="artist",
                artist_id=bob_id,
                artist_name="Bob Artist",
                artist_account="bob_artist",
                next_qs={"page": 1},
            )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["artist_id"], bob_id)
        self.assertEqual(items[0]["artist_account"], "bob_artist")
        self.assertEqual(items[0]["artist_name"], "Bob Artist")
        self.assertIsNone(cursor)

    def test_fetch_online_feed_artist_attributes_multi_artist_post_to_requested_artist(self):
        provider = _provider_with_cookie()
        provider._blacklist_loaded = True
        bob_id = provider.remember_artist("bob_artist")
        post = _post(3, tag_string_artist="alice_artist bob_artist")
        with patch.object(provider, "_get_json", return_value=[post]):
            items, cursor = provider.fetch_online_feed(
                mode="artist",
                artist_id=bob_id,
                artist_name="Bob Artist",
                artist_account="bob_artist",
            )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["artist_id"], bob_id)
        self.assertEqual(items[0]["artist_account"], "bob_artist")
        self.assertEqual(items[0]["artist_name"], "Bob Artist")
        self.assertIsNone(cursor)

    def test_get_artist_illusts_paginates_official_api_and_ignores_blacklist(self):
        provider = _provider_with_cookie()
        provider.AUTO_API_PAGE_LIMIT = 2
        provider._blacklist = ["blocked"]
        provider._blacklist_loaded = True
        first_page = [_post(1), _post(2)]
        second_page = [_post(3)]
        calls = []

        def fake_api(path, params=None, **kwargs):
            calls.append((path, dict(params or {})))
            return first_page if params["page"] == 1 else second_page

        with patch.object(
            provider, "_auto_api_get_json", side_effect=fake_api
        ), patch.object(provider, "_ensure_user_profile") as profile, patch.object(
            provider, "_ensure_access"
        ) as ensure:
            works = provider.get_artist_illusts(
                123,
                artist_name="Ignored Name",
                artist_account="real_artist",
                delay=0.0,
            )

        self.assertEqual([w["illust_id"] for w in works], [1, 2, 3])
        self.assertEqual([c[0] for c in calls], ["/posts.json", "/posts.json"])
        self.assertEqual(calls[0][1]["limit"], 2)
        self.assertEqual(calls[0][1]["page"], 1)
        self.assertIn("real_artist", calls[0][1]["tags"])
        self.assertNotIn("-blocked", calls[0][1]["tags"])
        self.assertNotIn("blocked", calls[0][1]["tags"])
        self.assertEqual(calls[1][1]["page"], 2)
        profile.assert_not_called()
        ensure.assert_not_called()

    def test_get_artist_illusts_respects_max_pages_and_stop_check(self):
        provider = _provider_with_cookie()
        provider.AUTO_API_PAGE_LIMIT = 2
        provider._blacklist_loaded = True
        pages = []

        def fake_api(path, params=None, **kwargs):
            pages.append(params["page"])
            return [_post(1), _post(2)]

        with patch.object(provider, "_auto_api_get_json", side_effect=fake_api):
            works = provider.get_artist_illusts(
                123, artist_name="Some Artist", max_pages=1, delay=0.0
            )
            self.assertEqual(pages, [1])
            self.assertEqual(len(works), 2)

            pages.clear()
            works = provider.get_artist_illusts(
                123,
                artist_name="Some Artist",
                delay=0.0,
                stop_check=lambda: True,
            )
            self.assertEqual(pages, [])
            self.assertEqual(works, [])

    def test_get_artist_illusts_ignores_blacklist_and_filters_deleted_unsupported_duplicates(self):
        provider = _provider_with_cookie()
        provider.AUTO_API_PAGE_LIMIT = 10
        provider._blacklist = ["blocked"]
        provider._blacklist_loaded = True
        posts = [
            _post(1, tag_string="artist blocked"),
            _post(2, is_deleted=True),
            _post(3, file_ext="mp4"),
            {"id": 4, "file_ext": "jpg", "tag_string_artist": "artist"},
            _post(5),
            _post(5),
            _post(6),
        ]
        with patch.object(provider, "_auto_api_get_json", return_value=posts):
            works = provider.get_artist_illusts(
                1, artist_name="artist", delay=0.0
            )
        self.assertEqual([w["illust_id"] for w in works], [1, 5, 6])

    def test_fetch_auto_feed_bookmarks_requires_verified_real_username(self):
        provider = _provider_with_cookie()
        provider._logged_in = True
        provider._profile_checked = True
        provider._user_name = "user@example.com"
        provider._user_id = 7
        with patch.object(provider, "_auto_api_get_json") as api, patch.object(
            provider, "_ensure_user_profile"
        ) as profile:
            with self.assertRaises(ProviderError) as ctx:
                provider.fetch_auto_feed(mode="bookmarks")
        self.assertIn("登录", str(ctx.exception))
        api.assert_not_called()
        profile.assert_not_called()

        provider._user_name = "tester"
        provider._profile_checked = False
        with patch.object(provider, "_auto_api_get_json") as api:
            with self.assertRaises(ProviderError):
                provider.fetch_auto_feed(mode="bookmarks")
        api.assert_not_called()

    def test_apply_account_info_syncs_user_id_and_profile_state(self):
        provider = ATFBooruProvider()
        provider.apply_account_info({
            "user_name": "tester",
            "user_id": 42,
            "logged_in": True,
        })
        self.assertEqual(provider._user_id, 42)
        self.assertTrue(provider._profile_checked)

        provider.apply_account_info({
            "user_name": "user@example.com",
            "user_id": 42,
            "logged_in": True,
        })
        self.assertFalse(provider._profile_checked)

        provider.apply_account_info({
            "user_name": "tester",
            "user_id": 42,
            "logged_in": False,
        })
        self.assertFalse(provider._profile_checked)

    def test_fetch_auto_feed_bookmarks_queries_ordfav_and_sets_cursor(self):
        provider = _provider_with_cookie()
        provider.AUTO_API_PAGE_LIMIT = 2
        provider._logged_in = True
        provider._profile_checked = True
        provider._user_name = "tester"
        provider._user_id = 42
        provider._blacklist = ["blocked"]
        provider._blacklist_loaded = True
        posts = [
            _post(1, tag_string="artist blocked"),
            _post(2, is_favorited=True),
        ]
        with patch.object(
            provider, "_auto_api_get_json", return_value=posts
        ) as api:
            items, cursor = provider.fetch_auto_feed(
                mode="bookmarks", next_qs={"page": 1}
            )
        self.assertEqual([i["illust_id"] for i in items], [1, 2])
        self.assertTrue(items[1]["is_bookmarked"])
        self.assertEqual(cursor, {"page": 2})
        params = api.call_args.kwargs["params"]
        self.assertEqual(params["limit"], 2)
        self.assertEqual(params["page"], 1)
        self.assertIn("ordfav:tester", params["tags"])
        self.assertNotIn("-blocked", params["tags"])
        self.assertNotIn("blocked", params["tags"])

        with patch.object(
            provider, "_auto_api_get_json", return_value=[_post(3)]
        ):
            items2, cursor2 = provider.fetch_auto_feed(
                mode="bookmarks", next_qs={"page": 2}
            )
        self.assertEqual([i["illust_id"] for i in items2], [3])
        self.assertIsNone(cursor2)

    def test_manual_fetch_online_feed_accepts_bookmarks_alias(self):
        provider = _provider_with_cookie()
        provider._logged_in = True
        provider._profile_checked = True
        provider._user_name = "tester"
        provider._user_id = 42
        provider._blacklist_loaded = True
        with patch.object(provider, "_get_json", return_value=[]) as get_json:
            items, cursor = provider.fetch_online_feed(mode="bookmarks")
        self.assertEqual(items, [])
        self.assertIsNone(cursor)
        params = get_json.call_args.kwargs["params"]
        self.assertIn("ordfav:tester", params["tags"])

    def test_resolve_auto_downloadable_illust_uses_api_posts_endpoint(self):
        provider = _provider_with_cookie()
        with patch.object(
            provider, "_auto_api_get_json", return_value=_post(5)
        ) as api:
            work = provider.resolve_auto_downloadable_illust(5)
        api.assert_called_once_with("/posts/5.json")
        self.assertEqual(work["illust_id"], 5)
        self.assertEqual(work["source"], "atfbooru")

    def test_resolve_auto_downloadable_illust_marks_deleted_unavailable(self):
        provider = _provider_with_cookie()
        with patch.object(
            provider, "_auto_api_get_json", return_value=_post(5, is_deleted=True)
        ):
            with self.assertRaises(UnavailableIllustError):
                provider.resolve_auto_downloadable_illust(5)

    def test_resolve_auto_downloadable_illust_does_not_swallow_access_error(self):
        provider = _provider_with_cookie()
        with patch.object(
            provider,
            "_auto_api_get_json",
            side_effect=AutoApiAccessError("需要重新验证登录"),
        ):
            with self.assertRaises(AutoApiAccessError):
                provider.resolve_auto_downloadable_illust(5)


class ATFBooruAutoLibraryTests(unittest.TestCase):
    def _make_context(self):
        root = Path(tempfile.mkdtemp())
        db = Database(root / "lib.db")
        cfg = Config(root / "config.json")
        provider = _provider_with_cookie()
        provider._config = cfg
        illust = {
            "illust_id": 5,
            "title": "Work 5",
            "artist_id": 7,
            "artist_name": "Artist",
            "artist_account": "artist_tag",
            "page_count": 1,
            "width": 8,
            "height": 8,
            "original_urls": [
                "https://booru.allthefallen.moe/data/original/5.png"
            ],
            "tags": [],
        }
        return root, db, provider, illust

    def test_auto_library_download_skips_remote_artist_link_resolution(self):
        root, db, provider, illust = self._make_context()
        with patch.object(
            provider, "download_image_bytes", return_value=_png_bytes()
        ) as download, patch(
            "providers.booru_base.library_service.resolve_artist_links_for_illust"
        ) as resolver, patch.object(provider, "_solve_verification") as solver, patch.object(
            provider, "_ensure_access"
        ) as ensure:
            result = provider.download_illust_to_library(
                illust,
                str(root / "downloads"),
                db,
                write_sidecar_json=False,
                delay=0,
                auto_download=True,
            )

        self.assertEqual(result, (1, 0))
        self.assertTrue(download.call_args.kwargs.get("auto_download"))
        resolver.assert_not_called()
        solver.assert_not_called()
        ensure.assert_not_called()

    def test_auto_library_download_skips_artist_resolution_for_existing_file(self):
        root, db, provider, illust = self._make_context()
        download_dir = root / "downloads"
        existing = download_dir / "atfbooru" / "Artist_7" / "5_p0.png"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(_png_bytes())
        with patch.object(provider, "download_image_bytes") as download, patch(
            "providers.booru_base.library_service.resolve_artist_links_for_illust"
        ) as resolver:
            result = provider.download_illust_to_library(
                illust,
                str(download_dir),
                db,
                write_sidecar_json=False,
                delay=0,
                auto_download=True,
            )

        self.assertEqual(result, (0, 1))
        download.assert_not_called()
        resolver.assert_not_called()

    def test_manual_library_download_still_resolves_artist_links(self):
        root, db, provider, illust = self._make_context()
        with patch.object(
            provider, "download_image_bytes", return_value=_png_bytes()
        ), patch(
            "providers.booru_base.library_service.resolve_artist_links_for_illust",
            return_value=[],
        ) as resolver:
            result = provider.download_illust_to_library(
                illust,
                str(root / "downloads"),
                db,
                write_sidecar_json=False,
                delay=0,
                auto_download=False,
            )

        self.assertEqual(result, (1, 0))
        resolver.assert_called_once()


class ATFBooruAutoMediaTests(unittest.TestCase):
    def test_auto_media_requires_cookie_and_never_solves_pow(self):
        provider = ATFBooruProvider()
        with patch.object(provider, "_solve_verification") as solver, patch.object(
            provider, "_ensure_access"
        ) as ensure:
            with self.assertRaises(ProviderError) as ctx:
                provider.download_image_bytes(
                    "https://booru.allthefallen.moe/data/original/1.jpg",
                    auto_download=True,
                    retries=1,
                )
        self.assertIn("验证", str(ctx.exception))
        solver.assert_not_called()
        ensure.assert_not_called()

    def test_auto_media_html_challenge_raises_without_solving(self):
        provider = _provider_with_cookie()
        media_session = provider._new_http_session()
        response = _Response(
            200,
            text="<html>challenge-checkbox</html>",
            content_type="text/html; charset=utf-8",
        )
        with patch.object(
            media_session, "get", return_value=response
        ), patch.object(
            provider, "_get_media_session", return_value=media_session
        ), patch.object(provider, "_solve_verification") as solver, patch.object(
            provider, "_ensure_access"
        ) as ensure:
            with self.assertRaises(ProviderError) as ctx:
                provider.download_image_bytes(
                    "https://booru.allthefallen.moe/data/original/1.jpg",
                    auto_download=True,
                    retries=1,
                )
        self.assertIn("验证", str(ctx.exception))
        self.assertFalse(provider._has_antibot_cookie())
        solver.assert_not_called()
        ensure.assert_not_called()

    def test_auto_media_spoofed_html_payload_raises_without_solving(self):
        provider = _provider_with_cookie()
        media_session = provider._new_http_session()
        response = _Response(
            200,
            text="\n<!DOCTYPE html><html><body>challenge</body></html>",
            content_type="image/jpeg",
        )
        with patch.object(
            media_session, "get", return_value=response
        ), patch.object(
            provider, "_get_media_session", return_value=media_session
        ), patch.object(provider, "_solve_verification") as solver, patch.object(
            provider, "_ensure_access"
        ) as ensure:
            with self.assertRaises(AutoApiAccessError) as ctx:
                provider.download_image_bytes(
                    "https://booru.allthefallen.moe/data/original/1.jpg",
                    auto_download=True,
                    retries=1,
                )
        self.assertIn("验证", str(ctx.exception))
        self.assertTrue(response.closed)
        self.assertFalse(provider._has_antibot_cookie())
        solver.assert_not_called()
        ensure.assert_not_called()

    def test_auto_media_401_and_403_invalidate_cookie_without_solving(self):
        for status in (401, 403):
            with self.subTest(status=status):
                provider = _provider_with_cookie()
                media_session = provider._new_http_session()
                response = _Response(
                    status,
                    text="<!DOCTYPE html><html><body>denied</body></html>",
                    content_type="text/html; charset=utf-8",
                )
                with patch.object(
                    media_session, "get", return_value=response
                ), patch.object(
                    provider, "_get_media_session", return_value=media_session
                ), patch.object(
                    provider, "_solve_verification"
                ) as solver, patch.object(provider, "_ensure_access") as ensure:
                    with self.assertRaises(AutoApiAccessError) as ctx:
                        provider.download_image_bytes(
                            "https://booru.allthefallen.moe/data/original/1.jpg",
                            auto_download=True,
                            retries=1,
                        )
                self.assertIn("拒绝", str(ctx.exception))
                self.assertTrue(response.closed)
                self.assertFalse(provider._has_antibot_cookie())
                solver.assert_not_called()
                ensure.assert_not_called()

    def test_auto_media_uses_media_limit_without_consuming_api_budget(self):
        provider = _provider_with_cookie()
        provider._auto_limiter = AutoApiRateLimiter(
            min_interval=0.0,
            hourly_limit=1,
            clock=lambda: 0.0,
            sleep=lambda _s: None,
        )
        media_session = provider._new_http_session()
        response = _Response(200, text="image-bytes", content_type="image/jpeg")
        with patch.object(
            media_session, "get", return_value=response
        ), patch.object(provider, "_get_media_session", return_value=media_session):
            data = provider.download_image_bytes(
                "https://booru.allthefallen.moe/data/original/1.jpg",
                auto_download=True,
                retries=1,
            )
        self.assertEqual(data, b"image-bytes")
        self.assertEqual(provider._get_auto_limiter().api_requests_last_hour(), 0)


if __name__ == "__main__":
    unittest.main()
