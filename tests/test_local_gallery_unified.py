import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from database import Database


def _insert_work(db, tmp, source, illust_id, artist_id, artist_name):
    image_path = tmp / f"{source}_{illust_id}.png"
    Image.new("RGB", (80, 120), (10, 20, 30)).save(image_path)
    db.upsert_illust(
        {
            "source": source,
            "illust_id": illust_id,
            "artist_id": artist_id,
            "artist_name": artist_name,
            "title": f"{source}-{illust_id}",
            "width": 80,
            "height": 120,
        },
        [],
        source=source,
    )
    db.upsert_image(
        illust_id, 0, str(image_path), "u", 80, 120, 5, source=source
    )


class UnifiedQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = Database(self.tmp / "lib.db")
        for src, iid, aid, name in [
            ("pixiv", 10, 5, "PixA"),
            ("atfbooru", 20, 9001, "AtfA"),
            ("pixiv", 30, 6, "PixB"),
        ]:
            _insert_work(self.db, self.tmp, src, iid, aid, name)
        self.db.record_artist_links(
            "pixiv", 5, [{"link_type": "pixiv_user", "external_id": "5", "url": ""}]
        )
        self.db.record_artist_links(
            "atfbooru",
            9001,
            [{"link_type": "pixiv_user", "external_id": "5", "url": ""}],
        )

    def test_source_and_canonical_filters(self):
        self.assertEqual(len(self.db.query_illusts(source=None)), 3)
        self.assertEqual(len(self.db.query_illusts(source="atfbooru")), 1)
        self.assertEqual(
            len(self.db.query_illusts(source=None, canonical_artist="pixiv:5")), 2
        )
        self.assertEqual(
            len(self.db.query_illusts(source="pixiv", canonical_artist="pixiv:5")),
            1,
        )
        artists = self.db.get_unified_artists()
        self.assertEqual(len(artists), 2)
        self.assertEqual(self.db.get_stats(source=None)["illusts"], 3)
        self.assertEqual(self.db.get_stats(source="pixiv")["illusts"], 2)


class UnifiedGallerySmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            cls.QApplication = None
            return
        cls.QApplication = QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        if self.QApplication is None:
            self.skipTest("PySide6 is not installed")
        from config import Config
        from providers.atfbooru_provider import ATFBooruProvider
        from providers.pixiv_provider import PixivProvider
        from providers.registry import ProviderRegistry
        from ui.local_gallery import LocalGalleryWidget

        self.tmp = Path(tempfile.mkdtemp())
        self.db = Database(self.tmp / "lib.db")
        _insert_work(self.db, self.tmp, "pixiv", 10, 5, "PixA")
        _insert_work(self.db, self.tmp, "atfbooru", 10, 9001, "AtfA")
        self.db.record_artist_links(
            "pixiv", 5, [{"link_type": "pixiv_user", "external_id": "5", "url": ""}]
        )
        self.db.record_artist_links(
            "atfbooru",
            9001,
            [{"link_type": "pixiv_user", "external_id": "5", "url": ""}],
        )
        self.config = Config(self.tmp / "config.json")
        self.config.set("download_dir", str(self.tmp / "downloads"))
        self.registry = ProviderRegistry()
        self.registry.register(PixivProvider(config=self.config))
        self.registry.register(ATFBooruProvider(config=self.config))
        self.widget = LocalGalleryWidget(self.db, self.registry, self.config)
        self.widget.resize(1000, 700)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        if getattr(self, "widget", None) is not None:
            self.widget.shutdown()
            self.widget.close()
            self.widget.deleteLater()
            self.app.processEvents()

    def test_source_filter_and_composite_card_keys(self):
        self.assertEqual(len(self.widget.current_results), 2)
        self.assertEqual(
            set(self.widget.cards_by_source_id),
            {("pixiv", 10), ("atfbooru", 10)},
        )

        self.widget.source_combo.setCurrentIndex(
            self.widget.source_combo.findData("pixiv")
        )
        self.app.processEvents()
        self.assertEqual(len(self.widget.current_results), 1)
        self.assertEqual(set(self.widget.cards_by_source_id), {("pixiv", 10)})

        self.widget.source_combo.setCurrentIndex(0)
        self.app.processEvents()
        artist_index = self.widget.artist_combo.findData("pixiv:5")
        self.assertGreater(artist_index, 0)
        self.widget.artist_combo.setCurrentIndex(artist_index)
        self.app.processEvents()
        self.assertEqual(
            {(row["source"], row["illust_id"]) for row in self.widget.current_results},
            {("pixiv", 10), ("atfbooru", 10)},
        )

    def test_source_filter_change_clears_tag_filters(self):
        self.widget.selected_tags.add("pixiv-only")
        self.widget.excluded_tags.add("old-excluded")
        self.widget._update_active_tags_label()
        self.assertTrue(self.widget.active_tags_label.text())

        self.widget.source_combo.setCurrentIndex(
            self.widget.source_combo.findData("pixiv")
        )
        self.app.processEvents()
        self.assertEqual(self.widget.selected_tags, set())
        self.assertEqual(self.widget.excluded_tags, set())
        self.assertEqual(self.widget.active_tags_label.text(), "")
        self.assertFalse(self.widget.clear_tags_btn.isVisible())
        self.assertEqual(len(self.widget.current_results), 1)


if __name__ == "__main__":
    unittest.main()
