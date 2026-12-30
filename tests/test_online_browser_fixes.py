import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from config import Config
from database import Database
from providers.atfbooru_provider import ATFBooruProvider
from ui.online_browser import OnlineBrowserWidget


def _tiny_png(directory: Path, name: str) -> Path:
    path = directory / name
    Image.new("RGB", (8, 8), (30, 60, 90)).save(path, "PNG")
    return path


def _work(illust_id: int, artist_id: int = 1, **extra) -> dict:
    data = {
        "source": "atfbooru",
        "illust_id": illust_id,
        "artist_id": artist_id,
        "artist_name": f"Artist {artist_id}",
        "artist_account": f"artist_{artist_id}",
        "title": f"Work {illust_id}",
        "tags": [{"name": "original", "translated_name": ""}],
        "is_bookmarked": False,
        "bookmark_state_known": True,
        "x_restrict": 0,
    }
    data.update(extra)
    return data


class _Registry:
    def __init__(self, provider):
        self.provider = provider

    def get(self, _source_id):
        return self.provider

    def list_all(self):
        return [self.provider]


class _ProviderTests(unittest.TestCase):
    def test_online_feed_obeys_manual_blacklist_switch(self):
        provider = ATFBooruProvider()
        provider._blacklist = ["blocked"]
        provider._blacklist_loaded = True
        posts = [
            {"id": 1, "file_ext": "jpg", "tag_string": "artist blocked",
             "tag_string_artist": "artist", "file_url": "https://x/1.jpg"},
            {"id": 2, "file_ext": "jpg", "tag_string": "artist",
             "tag_string_artist": "artist", "file_url": "https://x/2.jpg"},
        ]

        with patch.object(provider, "_get_json", return_value=posts) as get_json:
            items, _ = provider.fetch_online_feed()
        self.assertEqual([i["illust_id"] for i in items], [2])
        self.assertIn("-blocked", get_json.call_args.kwargs["params"]["tags"])

        provider.set_blacklist_enabled(False)
        self.assertFalse(provider.is_blacklist_enabled())
        with patch.object(provider, "_get_json", return_value=posts) as get_json:
            items, _ = provider.fetch_online_feed()
        self.assertEqual([i["illust_id"] for i in items], [1, 2])
        self.assertNotIn(
            "-blocked", get_json.call_args.kwargs["params"].get("tags", "")
        )

    def test_blacklist_enabled_flag_persists_in_account_config(self):
        tmp = Path(tempfile.mkdtemp())
        config = Config(tmp / "config.json")
        provider = ATFBooruProvider(config=config)
        provider.set_blacklist_enabled(False)
        self.assertFalse(provider.is_blacklist_enabled())

        restored = ATFBooruProvider(config=Config(tmp / "config.json"))
        self.assertFalse(restored.is_blacklist_enabled())
        restored.set_blacklist_enabled(True)
        self.assertTrue(
            ATFBooruProvider(config=Config(tmp / "config.json")).is_blacklist_enabled()
        )

    def test_automatic_download_paths_ignore_blacklist(self):
        provider = ATFBooruProvider()
        provider._blacklist = ["blocked"]
        provider._blacklist_loaded = True
        provider._logged_in = True
        provider._profile_checked = True
        provider._user_name = "tester"
        provider._user_id = 42
        posts = [
            {"id": 10, "file_ext": "jpg", "tag_string": "artist blocked",
             "tag_string_artist": "artist", "file_url": "https://x/10.jpg"},
        ]
        with patch.object(
            provider, "_auto_api_get_json", return_value=posts
        ) as api:
            artist_items = provider.get_artist_illusts(
                1, artist_name="artist", delay=0.0
            )
            feed_items, _ = provider.fetch_auto_feed(
                mode="bookmarks", next_qs={"page": 1}
            )
        self.assertEqual([w["illust_id"] for w in artist_items], [10])
        self.assertEqual([w["illust_id"] for w in feed_items], [10])
        for call in api.call_args_list:
            tags = (call.kwargs.get("params") or {}).get("tags", "")
            self.assertNotIn("-blocked", tags)


class _BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.config = Config(self.tmp / "config.json")
        self.db = Database(self.tmp / "library.db")
        self.thumb = _tiny_png(self.tmp, "thumb.png")
        self.avatar = _tiny_png(self.tmp, "avatar.png")
        self.provider = ATFBooruProvider()
        self.provider._blacklist = ["blocked"]
        self.provider._blacklist_loaded = True
        self.provider.get_cached_thumb_path = lambda _iid: self.thumb
        self.provider.get_cached_avatar_path = lambda _aid: self.avatar
        self.browser = OnlineBrowserWidget(
            _Registry(self.provider), self.db, self.config
        )
        self.browser.current_source_id = "atfbooru"
        self.browser.current_mode = "latest"

    def tearDown(self):
        self.browser.close()
        self.browser.deleteLater()
        self.app.processEvents()

    def _pump(self, count: int = 6):
        for _ in range(count):
            self.app.processEvents()

    def test_heart_state_survives_feed_reload_and_page_switch(self):
        items = [_work(101), _work(102)]
        self.browser._on_feed_page_ok(self.browser._feed_gen, 0, items, {"page": 2})
        self.assertFalse(self.browser.cards[101].is_bookmarked)

        self.browser._sync_bookmark_state(101, True)
        self.assertTrue(self.browser.cards[101].is_bookmarked)
        self.assertEqual(self.browser.cards[101].heart_btn.text(), "♥")

        # Fresh payload from the site no longer carries the bookmark flag;
        # the local online bookmark cache must keep the heart lit.
        fresh = [_work(101, is_bookmarked=False), _work(102, is_bookmarked=False)]
        self.browser._on_feed_page_ok(self.browser._feed_gen, 0, fresh, {"page": 2})
        self.assertTrue(self.browser.cards[101].is_bookmarked)
        self.assertEqual(self.browser.cards[101].heart_btn.text(), "♥")
        self.assertTrue(bool(self.browser.cards[101].heart_btn.property("active")))

        # Switching to another page and back keeps the heart too.
        self.browser._on_feed_page_ok(
            self.browser._feed_gen, 1, [_work(201)], None
        )
        self.browser._show_page(0)
        self.assertTrue(self.browser.cards[101].is_bookmarked)
        self.assertEqual(self.browser.cards[101].heart_btn.text(), "♥")

        # Unfavoriting clears the cached state as well.
        self.browser._sync_bookmark_state(101, False)
        self.browser._on_feed_page_ok(
            self.browser._feed_gen,
            0,
            [_work(101, is_bookmarked=False), _work(102, is_bookmarked=False)],
            {"page": 2},
        )
        self.assertFalse(self.browser.cards[101].is_bookmarked)
        self.assertEqual(self.browser.cards[101].heart_btn.text(), "♡")

    def test_bookmarks_mode_marks_cards_as_favorited(self):
        self.browser.current_mode = "bookmarks"
        self.browser._on_feed_page_ok(
            self.browser._feed_gen,
            0,
            [_work(301, is_bookmarked=False, bookmark_state_known=False)],
            None,
        )
        self.assertTrue(self.browser.cards[301].is_bookmarked)
        self.assertEqual(self.browser.cards[301].heart_btn.text(), "♥")

    def test_go_back_restores_previous_page_and_scroll_without_refetch(self):
        self.browser.resize(900, 600)
        self.browser.show()
        self._pump()
        pages = [
            [_work(1000 * p + i, artist_id=p) for i in range(30)]
            for p in range(3)
        ]
        for idx, items in enumerate(pages):
            self.browser._on_feed_page_ok(
                self.browser._feed_gen,
                idx,
                items,
                {"page": idx + 2} if idx < 2 else None,
            )
        self.browser._show_page(2)
        self._pump()
        bar = self.browser.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 300)
        bar.setValue(420)
        self._pump()
        saved_scroll = bar.value()
        self.assertEqual(saved_scroll, 420)
        self.assertEqual(self.browser.page_info_lbl.text(), "第 3 页")

        fetch_calls = []

        def fake_fetch(gen, page_index, cursor):
            fetch_calls.append((gen, page_index, cursor))

        with patch.object(self.browser, "_fetch_feed_page", side_effect=fake_fetch):
            self.browser.load_artist(7, "Artist 7", "artist_7")
            self._pump()
            self.assertEqual(len(fetch_calls), 1)
            self.browser._on_feed_page_ok(
                self.browser._feed_gen, 0, [_work(9001, artist_id=7)], None
            )
            self._pump()
            self.assertEqual(self.browser.current_mode, "artist")

            self.browser._go_back()
            self._pump()

        self.assertEqual(len(fetch_calls), 1)
        self.assertEqual(self.browser.current_mode, "latest")
        self.assertEqual(self.browser._page_index, 2)
        self.assertEqual(self.browser.page_info_lbl.text(), "第 3 页")
        self.assertEqual(len(self.browser._feed_pages), 3)
        self.assertEqual(bar.value(), saved_scroll)

    def test_artist_page_can_add_and_remove_artist_from_blacklist(self):
        self.browser.current_mode = "artist"
        self.browser.current_artist_id = 7
        self.browser.current_artist_name = "Alice"
        self.browser.current_artist_account = "alice_tag"
        self.browser._update_artist_header()
        self.assertFalse(self.browser.artist_blacklist_btn.isHidden())
        self.assertEqual(self.browser.artist_blacklist_btn.text(), "加入黑名单")

        self.browser._toggle_artist_blacklist()
        self.assertIn("alice_tag", self.provider.get_blacklist_tags())
        self.assertEqual(self.browser.artist_blacklist_btn.text(), "移出黑名单")

        self.browser._toggle_artist_blacklist()
        self.assertNotIn("alice_tag", self.provider.get_blacklist_tags())
        self.assertEqual(self.browser.artist_blacklist_btn.text(), "加入黑名单")

    def test_blacklist_button_shows_disabled_state(self):
        self.provider.set_blacklist_enabled(False)
        self.browser._refresh_blacklist_button()
        self.assertIn("（关）", self.browser.blacklist_btn.text())
        self.provider.set_blacklist_enabled(True)
        self.browser._refresh_blacklist_button()
        self.assertNotIn("（关）", self.browser.blacklist_btn.text())

    def test_blacklist_dialog_checkbox_toggles_provider(self):
        from ui.blacklist_dialog import BlacklistDialog

        self.provider.set_blacklist_enabled(True)
        dlg = BlacklistDialog(self.provider, self.browser)
        emitted = []
        dlg.saved.connect(lambda tags: emitted.append(list(tags)))
        self.assertTrue(dlg.enabled_cb.isChecked())
        dlg.enabled_cb.setChecked(False)
        self.assertFalse(self.provider.is_blacklist_enabled())
        self.assertEqual(emitted[-1], ["blocked"])
        dlg.enabled_cb.setChecked(True)
        self.assertTrue(self.provider.is_blacklist_enabled())
        dlg.close()
        dlg.deleteLater()

    def test_online_viewer_adds_right_click_tag_to_blacklist(self):
        from ui.online_viewer import OnlineImageViewerDialog

        illust = _work(501, artist_account="some_artist")
        illust["original_urls"] = []
        illust["large_url"] = ""
        illust["thumb_url"] = ""
        dlg = OnlineImageViewerDialog(
            illust, self.provider, self.db, self.config, parent=self.browser
        )
        emitted = []
        dlg.blacklist_changed.connect(lambda tags: emitted.append(list(tags)))
        with patch("ui.online_viewer.success"):
            self.assertTrue(dlg._apply_blacklist_tag("guro", "标签"))
        self.assertIn("guro", self.provider.get_blacklist_tags())
        self.assertIn("guro", emitted[-1])
        dlg.close()
        dlg.deleteLater()

    def test_local_viewer_adds_tag_to_blacklist(self):
        from ui.image_viewer import ImageViewerDialog

        detail = _work(601)
        detail["images"] = []
        detail["orientation"] = "square"
        dlg = ImageViewerDialog(detail, self.provider, self.db, self.browser)
        emitted = []
        dlg.blacklist_changed.connect(lambda tags: emitted.append(list(tags)))
        with patch("ui.image_viewer.success"):
            self.assertTrue(dlg._apply_blacklist_tag("scat", "标签"))
        self.assertIn("scat", self.provider.get_blacklist_tags())
        self.assertIn("scat", emitted[-1])
        dlg.close()
        dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
