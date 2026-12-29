import unittest
from unittest.mock import patch

from ui.download_manager import DownloadManagerWidget
from ui.main_window import MainWindow
from ui.online_browser import OnlineBrowserWidget


class _Config:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value, auto_save=False):
        self.values[key] = value


class _CheckBox:
    def __init__(self):
        self.checked = False

    def setChecked(self, value):
        self.checked = bool(value)


class _Spin:
    def __init__(self):
        self.value = 0

    def setValue(self, value):
        self.value = int(value)


class _Button:
    def __init__(self):
        self.enabled = True
        self.text = ""

    def setEnabled(self, value):
        self.enabled = bool(value)

    def setText(self, value):
        self.text = value


class _Provider:
    def __init__(self, *, auto=False, repair=False, logged_in=True, name="ATFBooru"):
        self.supports_auto_download = auto
        self.supports_placeholder_repair = repair
        self.is_logged_in = logged_in
        self.display_name = name


class _Registry:
    def __init__(self, providers):
        self.providers = dict(providers)

    def get(self, source_id):
        return self.providers.get(source_id)


class _FakeDownloadManager:
    _active_provider = DownloadManagerWidget._active_provider
    _auto_supported = DownloadManagerWidget._auto_supported
    _repair_supported = DownloadManagerWidget._repair_supported
    _set_running_ui = DownloadManagerWidget._set_running_ui
    _save_pending_task = DownloadManagerWidget._save_pending_task
    resume_pending_task_if_any = DownloadManagerWidget.resume_pending_task_if_any

    def __init__(self, providers, pending=None):
        self.registry = _Registry(providers)
        self.config = _Config({"pending_download_task": pending})
        self.source_id = "pixiv"
        self._worker = None
        self._running = False
        self.logs = []
        self.started = []
        self.priv_cb = _CheckBox()
        self.r18_cb = _CheckBox()
        self.max_pages_spin = _Spin()
        self.start_btn = _Button()
        self.start_bm_btn = _Button()
        self.repair_btn = _Button()
        self.stop_btn = _Button()
        self.set_source_calls = []

    def is_running(self):
        return self._running

    def set_source(self, source_id):
        self.source_id = source_id
        self.set_source_calls.append(source_id)

    def _append_log(self, msg):
        self.logs.append(msg)

    def start_bookmarks_sync(self):
        self.started.append("bookmarks")

    def start_sync(self):
        self.started.append("following")


class DownloadManagerSourceTests(unittest.TestCase):
    def test_pending_task_records_source_id(self):
        manager = _FakeDownloadManager({})
        manager.source_id = "atfbooru"
        manager._save_pending_task("bookmarks", include_r18=True)
        task = manager.config.get("pending_download_task")
        self.assertEqual(task["source_id"], "atfbooru")
        self.assertEqual(task["mode"], "bookmarks")

    def test_resume_pending_task_uses_task_source_provider(self):
        providers = {
            "pixiv": _Provider(auto=True, logged_in=False, name="Pixiv"),
            "atfbooru": _Provider(auto=True, logged_in=True),
        }
        manager = _FakeDownloadManager(
            providers,
            pending={
                "mode": "bookmarks",
                "source_id": "atfbooru",
                "include_private": False,
                "include_r18": True,
                "max_pages": 3,
            },
        )

        ok = manager.resume_pending_task_if_any()

        self.assertTrue(ok)
        self.assertEqual(manager.source_id, "atfbooru")
        self.assertIn("atfbooru", manager.set_source_calls)
        self.assertEqual(manager.started, ["bookmarks"])
        self.assertFalse(manager.priv_cb.checked)
        self.assertTrue(manager.r18_cb.checked)
        self.assertEqual(manager.max_pages_spin.value, 3)

    def test_legacy_pending_task_without_source_defaults_to_pixiv(self):
        providers = {
            "pixiv": _Provider(auto=True, logged_in=True, name="Pixiv"),
        }
        manager = _FakeDownloadManager(
            providers,
            pending={"mode": "following", "include_r18": True},
        )

        ok = manager.resume_pending_task_if_any()

        self.assertTrue(ok)
        self.assertEqual(manager.source_id, "pixiv")
        self.assertEqual(manager.started, ["following"])

    def test_running_ui_gates_auto_and_repair_buttons_independently(self):
        providers = {
            "atfbooru": _Provider(auto=True, repair=False),
            "pixiv": _Provider(auto=True, repair=True, name="Pixiv"),
        }
        manager = _FakeDownloadManager(providers)

        manager.source_id = "atfbooru"
        manager._set_running_ui(False)
        self.assertTrue(manager.start_btn.enabled)
        self.assertTrue(manager.start_bm_btn.enabled)
        self.assertFalse(manager.repair_btn.enabled)

        manager.source_id = "pixiv"
        manager._set_running_ui(False)
        self.assertTrue(manager.start_btn.enabled)
        self.assertTrue(manager.repair_btn.enabled)


class _StatusBar:
    def __init__(self):
        self.messages = []

    def showMessage(self, msg, timeout=0):
        self.messages.append(msg)


class _FakeMainWindow:
    _maybe_resume_pending_for = MainWindow._maybe_resume_pending_for
    _resume_pending_task_on_startup = MainWindow._resume_pending_task_on_startup

    def __init__(self, pending, provider):
        self.config = _Config({"pending_download_task": pending})
        self.registry = _Registry({"atfbooru": provider})
        self.source_id = "pixiv"
        self._resuming_pending = False
        self.resume_calls = 0
        self.switched = []
        self._status = _StatusBar()

        outer = self

        class _Page:
            def resume_pending_task_if_any(self):
                outer.resume_calls += 1
                return True

        self.download_page = _Page()

    def statusBar(self):
        return self._status

    def _switch_source(self, source_id):
        self.switched.append(source_id)
        self.source_id = source_id


class MainWindowPendingTests(unittest.TestCase):
    def test_startup_resumes_logged_in_atfbooru_pending_task(self):
        window = _FakeMainWindow(
            pending={"mode": "bookmarks", "source_id": "atfbooru"},
            provider=_Provider(auto=True, logged_in=True),
        )

        window._resume_pending_task_on_startup()

        self.assertEqual(window.resume_calls, 1)
        self.assertEqual(window.switched, ["atfbooru"])
        self.assertEqual(window.source_id, "atfbooru")
        self.assertTrue(any("atfbooru" in m for m in window._status.messages))

    def test_login_resume_only_for_matching_pending_source(self):
        window = _FakeMainWindow(
            pending={"mode": "bookmarks", "source_id": "pixiv"},
            provider=_Provider(auto=True, logged_in=True),
        )

        self.assertFalse(window._maybe_resume_pending_for("atfbooru"))
        self.assertEqual(window.resume_calls, 0)


class _LoggedInProvider:
    def __init__(self):
        self.is_logged_in = True
        self.source_id = "atfbooru"


class OnlineBrowserArtistAccountTests(unittest.TestCase):
    def test_infer_artist_account_from_loaded_items(self):
        browser = _FakeBrowser()
        browser.items = [
            {"artist_id": 7, "artist_account": "artist_tag", "artist_name": "Artist"}
        ]
        browser.artists = []
        browser._feed_pages = []

        account = browser._infer_artist_account(7, "Artist")

        self.assertEqual(account, "artist_tag")

    def test_download_artist_all_passes_current_artist_account(self):
        browser = _FakeBrowser()
        browser.current_artist_id = 7
        browser.current_artist_name = "Artist"
        browser.current_artist_account = "artist_tag"
        browser.config = _Config({"include_r18": False})
        browser.db = object()
        browser._artist_dl_worker = None
        browser.artist_dl_all_btn = _Button()
        browser.progress_changed = _Signal()
        browser._track_worker = lambda worker: None
        browser._on_artist_dl_progress = lambda *args: None
        browser._on_artist_dl_ok = lambda *args: None
        browser._on_single_dl_ok = lambda *args: None
        browser._on_artist_dl_finished = lambda *args: None
        browser._on_artist_dl_failed = lambda *args: None

        captured = {}

        class _FakeWorker:
            def __init__(self, **kwargs):
                captured.update(kwargs)
                self.progress = _Signal()
                self.illust_saved = _Signal()
                self.finished_summary = _Signal()
                self.failed = _Signal()

            def start(self):
                captured["started"] = True

            def isRunning(self):
                return False

        with patch("ui.online_browser.DownloadArtistAllWorker", _FakeWorker):
            browser.active_provider = _LoggedInProvider()
            browser._toggle_download_artist_all()

        self.assertEqual(captured["artist_account"], "artist_tag")
        self.assertEqual(captured["artist_name"], "Artist")
        self.assertEqual(captured["artist_id"], 7)
        self.assertTrue(captured["started"])


class _Signal:
    def __init__(self):
        self.messages = []
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def emit(self, *args):
        self.messages.append(args)
        for callback in list(self._callbacks):
            callback(*args)


class _FakeBrowser:
    _infer_artist_account = OnlineBrowserWidget._infer_artist_account
    _toggle_download_artist_all = OnlineBrowserWidget._toggle_download_artist_all


if __name__ == "__main__":
    unittest.main()
