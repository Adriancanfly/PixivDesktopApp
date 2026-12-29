import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QProgressBar, QStackedWidget,
    QStatusBar, QVBoxLayout, QWidget,
)

from cache_utils import cleanup_cache
from config import Config, DB_PATH
from database import Database
from providers import create_default_registry
from source_accounts import SourceAccountConfig
from ui.appearance_dialog import appearance_options
from ui.background import BackgroundRenderer
from ui.download_manager import DownloadManagerWidget
from ui.duplicate_review import DuplicateReviewWidget
from ui.liquid_glass import LiquidGlassPanel
from ui.local_gallery import LocalGalleryWidget
from ui.online_browser import OnlineBrowserWidget
from ui.settings_dialog import SettingsDialog
from ui.dialogs import info as show_info
from ui.rollback_dialog import RollbackDialog
from ui.sidebar import NavigationSidebar
from ui.styles import apply_glass_style
from ui.update_dialog import CheckGithubUpdateThread, UpdateDialog
from ui.window_chrome import FramelessMainWindow, WindowTitleBar
from updater import list_pending_update_zips
from version import APP_VERSION, UPDATE_GITHUB_REPO


class MainWindow(FramelessMainWindow):
    def __init__(self):
        super().__init__()
        self.config = Config()
        self.background_renderer = BackgroundRenderer()
        self._apply_appearance(appearance_options(self.config))
        self.db = Database(DB_PATH)
        self.registry = create_default_registry(
            proxy=self.config.get("proxy", ""), config=self.config
        )
        self.pixiv_provider = self.registry.get("pixiv")
        if self.pixiv_provider is not None and hasattr(self.pixiv_provider, "client"):
            self.pixiv_provider.client.set_token_update_callback(self._on_pixiv_token_refreshed)
        sources = self.registry.list_all()
        saved_source = self.config.get("active_source", "pixiv")
        self.source_id = saved_source if self.registry.get(saved_source) else sources[0].source_id
        self._restore_workers = {}
        self._update_check_worker = None
        self._latest_update_info = None
        self._resuming_pending = False
        self._local_dirty = False
        self._duplicate_dirty = False
        self.setWindowTitle(f"画廊 · v{APP_VERSION}")
        self.setMinimumSize(760, 500)
        self.resize(1360, 860)
        self._build_ui()
        self._try_auto_cleanup_cache()
        self._try_auto_login()
        self._try_auto_check_update()
        self._resume_pending_task_on_startup()

    def _apply_appearance(self, options):
        self.background_renderer.configure(options)
        apply_glass_style(
            options["background_glass"],
            ambient=self.background_renderer.ambient_color(),
            blur_radius=options.get("background_blur_radius", 24),
        )
        self.update()
        return self.background_renderer

    def paintEvent(self, event):
        super().paintEvent(event)
        if hasattr(self, "background_renderer"):
            painter = QPainter(self)
            self.background_renderer.paint(painter, self.rect())

    def _build_ui(self):
        central = QWidget()
        central.setObjectName("appSurface")
        central.setMouseTracking(True)
        self.setCentralWidget(central)
        frame = QVBoxLayout(central)
        frame.setContentsMargins(10, 4, 10, 8)
        frame.setSpacing(0)
        self.title_bar = WindowTitleBar(self, APP_VERSION)
        frame.addWidget(self.title_bar)
        body = QWidget()
        outer = QHBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        frame.addWidget(body, 1)
        self.sidebar = NavigationSidebar(self.registry, self.config, self.source_id)
        outer.addWidget(self.sidebar)

        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(16, 8, 16, 6)
        column.setSpacing(10)
        header = LiquidGlassPanel(
            content, radius=22, tone="hero", blur=20, object_name="heroPanel"
        )
        heading = QHBoxLayout(header)
        heading.setContentsMargins(20, 10, 20, 10)
        heading.setSpacing(14)
        heading_text = QVBoxLayout()
        heading_text.setSpacing(3)
        self.page_title = QLabel()
        self.page_title.setObjectName("pageTitle")
        self.page_subtitle = QLabel()
        self.page_subtitle.setObjectName("pageSubtitle")
        heading_text.addWidget(self.page_title)
        heading_text.addWidget(self.page_subtitle)
        heading.addLayout(heading_text, 1)
        self.header_chip = QLabel("")
        self.header_chip.setObjectName("headerChip")
        self.header_chip.setAlignment(Qt.AlignCenter)
        heading.addWidget(self.header_chip, 0, Qt.AlignVCenter)
        column.addWidget(header)

        self.stack = QStackedWidget()
        self.local_page = LocalGalleryWidget(
            self.db, self.registry, self.config
        )
        self.online_page = OnlineBrowserWidget(self.registry, self.db, self.config)
        self.duplicate_page = DuplicateReviewWidget(
            self.registry, self.db, self.config
        )
        self.download_page = DownloadManagerWidget(self.registry, self.db, self.config)
        for page in (
            self.local_page,
            self.online_page,
            self.duplicate_page,
            self.download_page,
        ):
            self.stack.addWidget(page)
        column.addWidget(self.stack, 1)
        outer.addWidget(content, 1)

        self.sidebar.page_changed.connect(self._switch_page)
        self.sidebar.source_changed.connect(self._switch_source)
        self.sidebar.login_requested.connect(self._open_login)
        self.sidebar.settings_requested.connect(self._open_settings)
        self.sidebar.update_requested.connect(self._open_update_dialog)
        self.sidebar.rollback_requested.connect(self._open_rollback_dialog)
        self.local_page.progress_changed.connect(self._update_status_progress)
        self.local_page.open_artist_online.connect(self._open_artist_online)
        self.online_page.illust_downloaded.connect(self._mark_library_dirty)
        self.online_page.status_changed.connect(lambda msg: self.statusBar().showMessage(msg, 5000))
        self.online_page.progress_changed.connect(self._update_status_progress)
        self.online_page.bookmarked_illust.connect(self._on_online_bookmarked)
        self.online_page.priority_enqueue_cb = lambda item: (
            self.source_id == self.download_page.source_id
            and self.download_page.enqueue_priority_download(item)
        )
        self.download_page.library_dirty.connect(self._mark_library_dirty)
        self.download_page.library_updated.connect(self._on_library_updated)
        self.download_page.progress_changed.connect(self._update_status_progress)
        self.duplicate_page.status_changed.connect(
            lambda msg: self.statusBar().showMessage(msg, 6000)
        )
        self.duplicate_page.progress_changed.connect(self._update_status_progress)
        self.duplicate_page.library_changed.connect(self._mark_local_dirty)

        status = QStatusBar()
        status.setMouseTracking(True)
        status.setSizeGripEnabled(False)
        self.setStatusBar(status)
        self.global_progress = QProgressBar()
        self.global_progress.setFixedWidth(220)
        self.global_progress.setFormat("%p%")
        self.global_progress.setVisible(False)
        status.addPermanentWidget(self.global_progress)
        status.showMessage("就绪")
        self.online_page.set_source(self.source_id)
        self.download_page.set_source(self.source_id)
        self._switch_page(0)
        self._refresh_update_btn_label()

    def _mark_library_dirty(self, *_args):
        self._local_dirty = True
        self._duplicate_dirty = True

    def _mark_local_dirty(self, *_args):
        self._local_dirty = True

    def _on_library_updated(self, *_args):
        self._mark_library_dirty()
        self._refresh_visible_library_page()

    def _refresh_visible_library_page(self):
        index = self.stack.currentIndex()
        if index == 0 and self._local_dirty:
            self._local_dirty = False
            self.local_page.refresh_all()
        elif index == 2 and self._duplicate_dirty:
            self._duplicate_dirty = False
            refresher = getattr(self.duplicate_page, "refresh_groups_async", None)
            if callable(refresher):
                refresher()
            else:
                self.duplicate_page.refresh_groups()

    def _switch_page(self, index):
        self.sidebar.select_page(index)
        self.stack.setCurrentIndex(index)
        provider = self.registry.get(self.source_id)
        source_name = provider.display_name if provider else self.source_id
        title, subtitle = (
            ("本地资料库", "浏览已保存的作品、画师与标签"),
            ("在线探索", f"在 {source_name} 浏览作品、关注与收藏"),
            ("跨站点查重", "仅比较不同站点的相似图片并处理重复"),
            ("自动下载", f"{source_name} 同步、下载与占位图修复"),
        )[index]
        self.page_title.setText(title)
        self.page_subtitle.setText(subtitle)
        chip = (
            "本地归档",
            f"{source_name} 在线",
            "跨站点查重",
            f"{source_name} 同步",
        )[index]
        self.header_chip.setText(chip)
        if index == 1:
            self.online_page.ensure_auto_loaded()
        self._refresh_visible_library_page()

    def _switch_source(self, source_id):
        if not self.registry.get(source_id) or source_id == self.source_id:
            return
        self.source_id = source_id
        self.config.set("active_source", source_id)
        self.sidebar.refresh_source(source_id)
        self.download_page.set_source(source_id)
        self.online_page.set_source(source_id)
        self._switch_page(self.stack.currentIndex())
        self._maybe_resume_pending_for(source_id)

    def _open_artist_online(self, source_id, artist_id, artist_name):
        if self.source_id != source_id:
            self._switch_source(source_id)
        self._switch_page(1)
        self.online_page._has_auto_loaded = True
        self.online_page.load_artist(artist_id, artist_name)

    def _refresh_update_btn_label(self):
        button = self.sidebar.update_button
        if self._latest_update_info and self._latest_update_info.get("has_update"):
            button.setText(f"软件更新 · v{self._latest_update_info.get('latest_version', '')}")
            return
        count = len(list_pending_update_zips())
        button.setText(f"软件更新 · {count} 待安装" if count else "软件更新")

    def _try_auto_cleanup_cache(self):
        days = int(self.config.get("thumb_cache_days", 30) or 0)
        if days > 0:
            try:
                cleanup_cache(max_age_days=days)
            except Exception:
                pass

    def _try_auto_login(self):
        for provider in self.registry.list_all():
            sid = provider.source_id
            worker = provider.create_restore_worker(SourceAccountConfig(self.config, sid))
            if worker is None:
                continue
            self._restore_workers[sid] = worker
            worker.finished_ok.connect(lambda info, s=sid: self._on_logged_in(s, info))
            worker.failed.connect(lambda _err, s=sid: self.statusBar().showMessage(
                f"{self.registry.get(s).display_name} 自动登录失败，请重新登录", 8000))
            worker.start()

    def _try_auto_check_update(self):
        if not self.config.get("auto_check_update", True):
            return
        if not UPDATE_GITHUB_REPO or "/" not in UPDATE_GITHUB_REPO:
            return
        self._update_check_worker = CheckGithubUpdateThread(
            UPDATE_GITHUB_REPO, proxy=self.config.get("proxy", ""))
        self._update_check_worker.finished_ok.connect(self._on_auto_update_checked)
        self._update_check_worker.start()

    def _on_auto_update_checked(self, info):
        self._latest_update_info = info
        self._refresh_update_btn_label()
        if info.get("has_update"):
            self.statusBar().showMessage(
                f"检测到新版本 v{info['latest_version']}，可在侧栏打开软件更新。", 10000)

    def _open_login(self, source_id):
        provider = self.registry.get(source_id)
        if not provider:
            return
        worker = self._restore_workers.get(source_id)
        if worker and worker.isRunning():
            show_info(self, "正在登录", f"{provider.display_name} 正在恢复登录。")
            return
        dialog = provider.create_login_dialog(SourceAccountConfig(self.config, source_id), self)
        if dialog is None:
            show_info(self, "账号", f"{provider.display_name} 尚未提供登录界面。")
            return
        dialog.logged_in.connect(lambda info: self._on_logged_in(source_id, info))
        dialog.exec()

    def _on_logged_in(self, source_id, info):
        account = SourceAccountConfig(self.config, source_id)
        provider = self.registry.get(source_id)
        for key, value in (info or {}).items():
            # Persist every JSON-serialisable credential field so new sites can
            # store cookies / api keys / usernames without touching this code.
            try:
                json.dumps(value)
            except (TypeError, ValueError):
                continue
            account.set(key, value, auto_save=False)
        self.config.save()
        if provider is not None:
            try:
                provider.apply_account_info(info or {})
            except Exception:
                pass
        self.sidebar.refresh_source(self.source_id)
        name = info.get("user_name") or info.get("user_account") or "已登录"
        self.statusBar().showMessage(f"{provider.display_name} · {name}", 5000)
        if source_id == self.source_id:
            self.online_page._has_auto_loaded = False
            if self.stack.currentIndex() == 1:
                self.online_page.ensure_auto_loaded()
        self._maybe_resume_pending_for(source_id)

    def _resume_pending_task_on_startup(self):
        task = self.config.get("pending_download_task")
        if not isinstance(task, dict):
            return
        source_id = task.get("source_id") or "pixiv"
        provider = self.registry.get(source_id)
        if provider is None or not provider.is_logged_in:
            return
        self._maybe_resume_pending_for(source_id)

    def _maybe_resume_pending_for(self, source_id):
        if self._resuming_pending:
            return False
        task = self.config.get("pending_download_task")
        if not isinstance(task, dict):
            return False
        task_source = task.get("source_id") or "pixiv"
        if task_source != source_id:
            return False
        self._resuming_pending = True
        try:
            if not self.download_page.resume_pending_task_if_any():
                return False
            if self.source_id != source_id:
                self._switch_source(source_id)
            self.statusBar().showMessage(
                f"已恢复上次未完成的 {source_id} 下载任务", 8000
            )
            return True
        finally:
            self._resuming_pending = False

    def _on_pixiv_token_refreshed(self, token: str):
        """Persist a rotated Pixiv refresh_token so the next launch stays logged in."""
        if not token:
            return
        try:
            SourceAccountConfig(self.config, "pixiv").set("refresh_token", token, auto_save=True)
        except Exception:
            pass

    def _is_busy_for_migration(self) -> bool:
        for page in (
            self.download_page,
            self.local_page,
            self.online_page,
            self.duplicate_page,
        ):
            try:
                if hasattr(page, "is_busy") and page.is_busy():
                    return True
            except Exception:
                pass
        for worker in self._restore_workers.values():
            try:
                if worker is not None and worker.isRunning():
                    return True
            except RuntimeError:
                pass
        return False

    def _open_settings(self):
        dialog = SettingsDialog(
            self.config,
            self.registry,
            db=self.db,
            parent=self,
            appearance_preview=self._apply_appearance,
            busy_check=self._is_busy_for_migration,
        )
        if dialog.exec():
            self.registry.set_proxy_all(self.config.get("proxy", ""))
            self.download_page.reload_options_from_config()
            self.local_page.refresh_all()
            self._local_dirty = False
            if self.online_page.current_mode != "following_artists" and self.online_page.items:
                self.online_page._rerender_filtered_items()

    def _open_update_dialog(self):
        dialog = UpdateDialog(self.config, initial_info=self._latest_update_info,
                              on_before_restart=self._shutdown_workers, parent=self)
        dialog.exec()
        self._refresh_update_btn_label()

    def _open_rollback_dialog(self):
        dialog = RollbackDialog(self.config, on_before_restart=self._shutdown_workers, parent=self)
        dialog.exec()
        self._refresh_update_btn_label()

    def _update_status_progress(self, cur, total, msg):
        self.global_progress.setVisible(total > 0)
        if total > 0:
            self.global_progress.setMaximum(total)
            self.global_progress.setValue(cur)
        if msg:
            self.statusBar().showMessage(msg, 6000)

    def _on_online_bookmarked(self, illust):
        if (
            self.source_id == self.download_page.source_id
            and self.download_page.running_mode() == "bookmarks"
        ):
            if self.download_page.enqueue_priority_download(illust):
                self.statusBar().showMessage(f"已优先排入作品 #{illust['illust_id']}", 6000)

    def _shutdown_workers(self):
        for page in (
            self.download_page,
            self.local_page,
            self.online_page,
            self.duplicate_page,
        ):
            try:
                page.shutdown()
            except Exception:
                pass
        for worker in [*self._restore_workers.values(), self._update_check_worker]:
            if worker is not None:
                try:
                    if worker.isRunning():
                        worker.wait(2000)
                except RuntimeError:
                    pass

    def closeEvent(self, event):
        self._shutdown_workers()
        super().closeEvent(event)
