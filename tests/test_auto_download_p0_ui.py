import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from config import Config
from database import Database
from ui.download_manager import DownloadManagerWidget
from ui.main_window import MainWindow


class _Signal:
    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def emit(self, *args):
        for callback in list(self._callbacks):
            callback(*args)


class _Provider:
    supports_auto_download = True
    supports_placeholder_repair = False
    is_logged_in = True
    display_name = "Pixiv"


class _Registry:
    def __init__(self, provider=None):
        self.provider = provider or _Provider()

    def get(self, _source_id):
        return self.provider


class _FakeWorker:
    def __init__(self, **_kwargs):
        self.log_msg = _Signal()
        self.progress = _Signal()
        self.illust_saved = _Signal()
        self.finished_summary = _Signal()
        self.failed = _Signal()
        self.started = False
        self.running = True

    def start(self):
        self.started = True

    def isRunning(self):
        return self.running

    def stop(self):
        self.running = False


class DownloadManagerResponsivenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.config = Config(self.tmp / "config.json")
        self.db = Database(self.tmp / "library.db")
        self.widget = DownloadManagerWidget(
            _Registry(), self.db, self.config
        )

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()

    def test_log_view_is_bounded(self):
        self.assertEqual(
            self.widget.log_view.maximumBlockCount(),
            DownloadManagerWidget.MAX_LOG_LINES,
        )
        for index in range(DownloadManagerWidget.MAX_LOG_LINES + 50):
            self.widget._append_log(f"line {index}")
        self.assertLessEqual(
            self.widget.log_view.blockCount(),
            DownloadManagerWidget.MAX_LOG_LINES,
        )

    def test_illust_saved_marks_dirty_without_full_refresh(self):
        dirty_ids = []
        updated_count = []
        self.widget.library_dirty.connect(dirty_ids.append)
        self.widget.library_updated.connect(lambda: updated_count.append(1))

        with patch("ui.download_manager.AutoDownloadBookmarksWorker", _FakeWorker):
            self.widget.start_bookmarks_sync()
            worker = self.widget._worker
            worker.illust_saved.emit(101)
            worker.illust_saved.emit(102)
            worker.illust_saved.emit(103)

        self.assertEqual(dirty_ids, [101, 102, 103])
        self.assertEqual(updated_count, [])

        self.widget._on_finished(
            {
                "mode": "bookmarks",
                "downloaded": 3,
                "skipped": 0,
                "errors": 0,
                "stopped": False,
            }
        )
        self.assertEqual(updated_count, [1])

    def test_progress_updates_are_throttled_but_never_drop_completion(self):
        emitted = []
        self.widget.progress_changed.connect(
            lambda cur, total, label: emitted.append((cur, total, label))
        )
        times = [10.0, 10.05, 10.21, 10.22]

        with patch("ui.download_manager.time.monotonic", side_effect=times):
            self.widget._on_progress(10, 100, "10%")
            self.widget._on_progress(20, 100, "20%")
            self.widget._on_progress(30, 100, "30%")
            self.widget._on_progress(100, 100, "done")

        self.assertEqual(
            [item[0] for item in emitted],
            [10, 30, 100],
        )
        self.assertEqual(self.widget.progress_bar.format(), "done")


class _Label:
    def __init__(self):
        self.text = ""

    def setText(self, text):
        self.text = text


class _Sidebar:
    def __init__(self):
        self.selected = []

    def select_page(self, index):
        self.selected.append(index)


class _Stack:
    def __init__(self, current):
        self.index = current

    def currentIndex(self):
        return self.index

    def setCurrentIndex(self, index):
        self.index = index


class _Page:
    def __init__(self):
        self.refresh_count = 0
        self.auto_load_count = 0

    def refresh_all(self):
        self.refresh_count += 1

    def refresh_groups(self):
        self.refresh_count += 1

    def ensure_auto_loaded(self):
        self.auto_load_count += 1


class _FakeMainWindow:
    _mark_library_dirty = MainWindow._mark_library_dirty
    _on_library_updated = MainWindow._on_library_updated
    _refresh_visible_library_page = MainWindow._refresh_visible_library_page
    _switch_page = MainWindow._switch_page

    def __init__(self, current=3):
        self._local_dirty = False
        self._duplicate_dirty = False
        self.stack = _Stack(current)
        self.sidebar = _Sidebar()
        self.local_page = _Page()
        self.online_page = _Page()
        self.duplicate_page = _Page()
        self.registry = _Registry()
        self.source_id = "pixiv"
        self.page_title = _Label()
        self.page_subtitle = _Label()
        self.header_chip = _Label()


class MainWindowRefreshDirtyTests(unittest.TestCase):
    def test_dirty_flag_does_not_refresh_until_visible_page_switch(self):
        window = _FakeMainWindow(current=3)

        window._mark_library_dirty(1)
        self.assertEqual(window.local_page.refresh_count, 0)
        self.assertEqual(window.duplicate_page.refresh_count, 0)

        window._switch_page(0)
        self.assertEqual(window.local_page.refresh_count, 1)
        self.assertEqual(window.duplicate_page.refresh_count, 0)
        self.assertFalse(window._local_dirty)
        self.assertTrue(window._duplicate_dirty)

        window._switch_page(2)
        self.assertEqual(window.duplicate_page.refresh_count, 1)
        self.assertFalse(window._duplicate_dirty)

        window._switch_page(0)
        window._switch_page(2)
        self.assertEqual(window.local_page.refresh_count, 1)
        self.assertEqual(window.duplicate_page.refresh_count, 1)

    def test_library_updated_refreshes_only_current_visible_page(self):
        window = _FakeMainWindow(current=2)

        window._on_library_updated()

        self.assertEqual(window.duplicate_page.refresh_count, 1)
        self.assertEqual(window.local_page.refresh_count, 0)
        self.assertTrue(window._local_dirty)
        self.assertFalse(window._duplicate_dirty)

        window._switch_page(0)
        self.assertEqual(window.local_page.refresh_count, 1)


if __name__ == "__main__":
    unittest.main()
