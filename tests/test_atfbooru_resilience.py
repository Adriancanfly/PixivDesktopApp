import time
import unittest
from unittest.mock import patch

import requests

from providers.atfbooru_provider import ATFBooruProvider
from providers.base import ProviderError


class _Response:
    def __init__(self, status_code=200, json_data=None, text="", content_type="application/json"):
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.headers = {"Content-Type": content_type}
        self.content = text.encode("utf-8")

    def json(self):
        return self._json_data


def _post(post_id, **extra):
    data = {
        "id": post_id,
        "file_ext": "jpg",
        "file_url": f"https://booru.allthefallen.moe/data/original/{post_id}.jpg",
        "large_file_url": f"https://booru.allthefallen.moe/data/sample/{post_id}.jpg",
        "preview_file_url": f"https://booru.allthefallen.moe/data/180x180/{post_id}.jpg",
        "tag_string_artist": "artist",
    }
    data.update(extra)
    return data


class ATFBooruFeedResilienceTests(unittest.TestCase):
    def test_feed_skips_posts_without_any_media_url_and_uses_media_variants(self):
        provider = ATFBooruProvider()
        posts = [
            {
                "id": 1,
                "file_ext": "png",
                "is_pending": True,
                "tag_string_artist": "artist",
            },
            _post(2),
            {
                "id": 3,
                "file_ext": "jpg",
                "tag_string_artist": "artist",
                "media_asset": {
                    "variants": [
                        {
                            "type": "180x180",
                            "url": "https://booru.allthefallen.moe/data/180x180/variant-3.jpg",
                        },
                        {
                            "type": "original",
                            "url": "https://booru.allthefallen.moe/data/original/variant-3.jpg",
                        },
                    ]
                },
            },
        ]
        with patch.object(provider, "_get_json", return_value=posts):
            items, _cursor = provider.fetch_online_feed()

        self.assertEqual([item["illust_id"] for item in items], [2, 3])
        self.assertEqual(
            items[1]["thumb_url"],
            "https://booru.allthefallen.moe/data/180x180/variant-3.jpg",
        )
        self.assertEqual(
            items[1]["large_url"],
            "https://booru.allthefallen.moe/data/original/variant-3.jpg",
        )

    def test_get_retries_connection_reset_and_returns_successful_response(self):
        provider = ATFBooruProvider()
        provider._session.cookies.set(
            "atf-anti-bot", "ok", domain=".allthefallen.moe", path="/"
        )
        attempts = []

        def fake_get(url, params=None, timeout=None):
            attempts.append(url)
            if len(attempts) < 3:
                raise requests.exceptions.ConnectionError(
                    "Connection aborted.",
                    ConnectionResetError(10054, "remote host reset the connection"),
                )
            return _Response(200, json_data={"ok": True})

        with patch.object(provider._session, "get", side_effect=fake_get), patch(
            "providers.booru_base.time.sleep", return_value=None
        ):
            response = provider._get("https://booru.allthefallen.moe/posts.json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(attempts), 3)

    def test_get_reports_friendly_error_after_connection_retries_exhausted(self):
        provider = ATFBooruProvider()
        provider._session.cookies.set(
            "atf-anti-bot", "ok", domain=".allthefallen.moe", path="/"
        )

        def fake_get(url, params=None, timeout=None):
            raise requests.exceptions.ConnectionError(
                "Connection aborted.",
                ConnectionResetError(10054, "remote host reset the connection"),
            )

        with patch.object(provider._session, "get", side_effect=fake_get), patch(
            "providers.booru_base.time.sleep", return_value=None
        ):
            with self.assertRaises(ProviderError) as ctx:
                provider._get("https://booru.allthefallen.moe/posts.json")

        message = str(ctx.exception)
        self.assertIn("ATFBooru", message)
        self.assertIn("自动重试", message)
        self.assertNotIn("10054", message)

    def test_expired_antibot_cookie_is_not_treated_as_valid(self):
        provider = ATFBooruProvider()
        provider._session.cookies.set(
            "atf-anti-bot",
            "expired",
            domain=".allthefallen.moe",
            path="/",
            expires=int(time.time()) - 60,
        )
        self.assertFalse(provider._has_antibot_cookie())


class ATFBooruBookmarkTests(unittest.TestCase):
    def _logged_in_provider(self):
        provider = ATFBooruProvider()
        provider._logged_in = True
        provider._user_name = "tester"
        provider._user_id = 42
        provider._profile_checked = True
        return provider

    def test_supports_bookmarks_capability(self):
        self.assertTrue(ATFBooruProvider.supports_bookmarks)

    def test_get_csrf_token_parses_and_caches_meta_tag(self):
        provider = self._logged_in_provider()
        response = _Response(
            200,
            text='<html><head><meta name="csrf-token" content="token-123"></head></html>',
            content_type="text/html",
        )
        with patch.object(provider, "_get", return_value=response) as request:
            self.assertEqual(provider._get_csrf_token(), "token-123")
            self.assertEqual(provider._get_csrf_token(), "token-123")

        self.assertEqual(request.call_count, 1)

    def test_add_bookmark_posts_post_id_with_csrf_header(self):
        provider = self._logged_in_provider()
        response = _Response(200, text="ok", content_type="text/javascript")
        with patch.object(provider, "_get_csrf_token", return_value="csrf-token"), patch.object(
            provider, "_request", return_value=response
        ) as request:
            provider.add_bookmark(12345)

        args, kwargs = request.call_args
        self.assertEqual(args[0], "POST")
        self.assertEqual(args[1], "https://booru.allthefallen.moe/favorites.js")
        self.assertEqual(kwargs["data"], {"post_id": 12345})
        self.assertEqual(kwargs["headers"]["X-CSRF-Token"], "csrf-token")

    def test_remove_bookmark_deletes_favorite_endpoint(self):
        provider = self._logged_in_provider()
        response = _Response(200, text="ok", content_type="text/javascript")
        with patch.object(provider, "_get_csrf_token", return_value="csrf-token"), patch.object(
            provider, "_request", return_value=response
        ) as request:
            provider.remove_bookmark(54321)

        args, kwargs = request.call_args
        self.assertEqual(args[0], "DELETE")
        self.assertEqual(
            args[1], "https://booru.allthefallen.moe/favorites/54321.js"
        )
        self.assertEqual(kwargs["headers"]["X-CSRF-Token"], "csrf-token")

    def test_bookmark_requires_login(self):
        provider = ATFBooruProvider()
        with self.assertRaises(ProviderError) as ctx:
            provider.add_bookmark(12345)
        self.assertIn("登录", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
