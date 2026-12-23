from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from cache_utils import cleanup_cache
from config import Config, DB_PATH
from database import Database
from providers import create_default_registry
from ui.download_manager import DownloadManagerWidget
from ui.local_gallery import LocalGalleryWidget
from ui.login_dialog import LoginDialog
from ui.online_browser import OnlineBrowserWidget
from ui.settings_dialog import SettingsDialog
from ui.update_dialog import CheckGithubUpdateThread, UpdateDialog
from updater import list_pending_update_zips
from version import APP_VERSION, UPDATE_GITHUB_REPO
from workers import LoginWorker


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.config = Config()
        self.db = Database(DB_PATH)
        self.registry = create_default_registry(proxy=self.config.get("proxy", ""))
        self.pixiv_provider = self.registry.get("pixiv")
        self._auto_login_worker = None
        self._update_check_worker = None
        self._latest_update_info: Optional[dict] = None

        self.setWindowTitle(f"Pixiv 画廊助手 v{APP_VERSION}（支持多站点扩展）")
        self.resize(1320, 840)

        self._build_ui()
        self._try_auto_cleanup_cache()
        self._try_auto_login()
        self._try_auto_check_update()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(210)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 18, 14, 14)
        sb_layout.setSpacing(8)

        brand = QLabel("Pixiv 画廊助手")
        brand.setObjectName("brandLabel")
        sb_layout.addWidget(brand)

        sub = QLabel(f"v{APP_VERSION} · 多站点可扩展")
        sub.setStyleSheet("color: #64748b; font-size: 11px; margin-bottom: 10px;")
        sb_layout.addWidget(sub)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        self.btn_local = self._make_nav_btn("本地浏览", 0)
        self.btn_online = self._make_nav_btn("线上浏览", 1)
        self.btn_download = self._make_nav_btn("自动下载", 2)

        sb_layout.addWidget(self.btn_local)
        sb_layout.addWidget(self.btn_online)
        sb_layout.addWidget(self.btn_download)
        sb_layout.addStretch()

        self.account_label = QLabel("未登录 Pixiv")
        self.account_label.setWordWrap(True)
        self.account_label.setStyleSheet(
            "background-color: #18202c; color: #94a3b8; border-radius: 8px; "
            "padding: 8px 10px; font-size: 12px;"
        )
        sb_layout.addWidget(self.account_label)

        self.login_btn = QPushButton("登录 Pixiv")
        self.login_btn.setObjectName("primaryBtn")
        self.login_btn.clicked.connect(self._open_login)
        sb_layout.addWidget(self.login_btn)

        settings_btn = QPushButton("设置")
        settings_btn.clicked.connect(self._open_settings)
        sb_layout.addWidget(settings_btn)

        self.update_btn = QPushButton("软件更新")
        self.update_btn.clicked.connect(self._open_update_dialog)
        sb_layout.addWidget(self.update_btn)
        self._refresh_update_btn_label()

        main_layout.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.local_page = LocalGalleryWidget(self.db, self.pixiv_provider, self.config)
        self.online_page = OnlineBrowserWidget(self.registry, self.db, self.config)
        self.download_page = DownloadManagerWidget(self.registry, self.db, self.config)

        self.stack.addWidget(self.local_page)
        self.stack.addWidget(self.online_page)
        self.stack.addWidget(self.download_page)
        main_layout.addWidget(self.stack, 1)

        self.local_page.progress_changed.connect(self._update_status_progress)
        self.local_page.open_artist_online.connect(self._open_artist_online)
        self.online_page.illust_downloaded.connect(lambda _id: self.local_page.refresh_all())
        self.online_page.status_changed.connect(lambda msg: self.statusBar().showMessage(msg, 5000))
        self.online_page.progress_changed.connect(self._update_status_progress)
        self.online_page.bookmarked_illust.connect(self._on_online_bookmarked)
        self.online_page.priority_enqueue_cb = self.download_page.enqueue_priority_download
        self.download_page.library_updated.connect(self.local_page.refresh_all)
        self.download_page.progress_changed.connect(self._update_status_progress)

        status = QStatusBar()
        self.setStatusBar(status)
        self.global_progress = QProgressBar()
        self.global_progress.setFixedWidth(220)
        self.global_progress.setFormat("%p%")
        self.global_progress.setVisible(False)
        status.addPermanentWidget(self.global_progress)
        status.showMessage("就绪")

        self.btn_local.setChecked(True)
        self.stack.setCurrentIndex(0)

    def _make_nav_btn(self, text: str, page_index: int) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("navBtn")
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(lambda _c=False, idx=page_index: self._switch_page(idx))
        self.nav_group.addButton(btn)
        return btn

    def _switch_page(self, page_index: int):
        self.stack.setCurrentIndex(page_index)
        if page_index == 1:
            self.online_page.ensure_auto_loaded()

    def _open_artist_online(self, artist_id: int, artist_name: str):
        self.btn_online.setChecked(True)
        self.stack.setCurrentIndex(1)
        self.online_page._has_auto_loaded = True
        self.online_page.load_artist(artist_id, artist_name)

    def _refresh_update_btn_label(self):
        if self._latest_update_info and self._latest_update_info.get("has_update"):
            ver = self._latest_update_info.get("latest_version", "")
            self.update_btn.setText(f"软件更新 (新 v{ver})")
            self.update_btn.setStyleSheet(
                "QPushButton { background-color: #164e3f; color: #6ee7b7; border: 1px solid #34d399; font-weight: 600; }"
            )
            return
        pending_cnt = len(list_pending_update_zips())
        self.update_btn.setText(f"软件更新 ({pending_cnt} 待装)" if pending_cnt else "软件更新")
        self.update_btn.setStyleSheet("")

    def _try_auto_cleanup_cache(self):
        days = int(self.config.get("thumb_cache_days", 30) or 0)
        if days > 0:
            try:
                cleanup_cache(max_age_days=days)
            except Exception:
                pass

    def _try_auto_login(self):
        rt = self.config.get("refresh_token", "").strip()
        if not rt:
            return
        self.account_label.setText("正在自动登录…")
        self._auto_login_worker = LoginWorker(
            self.pixiv_provider.client, rt, self.config.get("proxy", "")
        )
        self._auto_login_worker.finished_ok.connect(self._on_logged_in)
        self._auto_login_worker.failed.connect(
            lambda _e: self.account_label.setText("自动登录失败，请重新登录")
        )
        self._auto_login_worker.start()

    def _try_auto_check_update(self):
        if not self.config.get("auto_check_update", True):
            return
        if not UPDATE_GITHUB_REPO or "/" not in UPDATE_GITHUB_REPO:
            return
        self._update_check_worker = CheckGithubUpdateThread(
            UPDATE_GITHUB_REPO, proxy=self.config.get("proxy", "")
        )
        self._update_check_worker.finished_ok.connect(self._on_auto_update_checked)
        self._update_check_worker.start()

    def _on_auto_update_checked(self, info: dict):
        self._latest_update_info = info
        self._refresh_update_btn_label()
        if info.get("has_update"):
            self.statusBar().showMessage(
                f"检测到 GitHub 新版本 v{info['latest_version']}，点击左下角「软件更新」即可自动安装。",
                10000,
            )

    def _open_login(self):
        dlg = LoginDialog(self.pixiv_provider.client, self.config, self)
        dlg.logged_in.connect(self._on_logged_in)
        dlg.exec()

    def _on_logged_in(self, info: dict):
        name = info.get("user_name") or info.get("user_account") or "已登录"
        uid = info.get("user_id", "")
        self.account_label.setText(f"已登录：{name}\nID：{uid}")
        self.account_label.setStyleSheet(
            "background-color: #0d2b45; color: #7dd3fc; border-radius: 8px; "
            "padding: 8px 10px; font-size: 12px;"
        )
        self.login_btn.setText("切换账号")
        self.statusBar().showMessage(f"欢迎回来，{name}！", 5000)
        if self.download_page.resume_pending_task_if_any():
            self.statusBar().showMessage(
                "🔄 已自动恢复上次未完成的下载任务（优先检查新增收藏/关注画师）",
                8000,
            )

    def _open_settings(self):
        dlg = SettingsDialog(self.config, self.registry, db=self.db, parent=self)
        if dlg.exec():
            self.registry.set_proxy_all(self.config.get("proxy", ""))
            self.local_page.refresh_all()
            if self.online_page.current_mode != "following_artists" and self.online_page.items:
                self.online_page._rerender_filtered_items()

    def _open_update_dialog(self):
        dlg = UpdateDialog(
            self.config,
            initial_info=self._latest_update_info,
            on_before_restart=self._shutdown_workers,
            parent=self,
        )
        dlg.exec()
        self._refresh_update_btn_label()

    def _update_status_progress(self, cur: int, total: int, msg: str):
        if total > 0:
            self.global_progress.setVisible(True)
            self.global_progress.setMaximum(total)
            self.global_progress.setValue(cur)
        else:
            self.global_progress.setVisible(False)
        if msg:
            self.statusBar().showMessage(msg, 6000)

    def _on_online_bookmarked(self, illust: dict):
        if self.download_page.running_mode() == "bookmarks":
            if self.download_page.enqueue_priority_download(illust):
                self.statusBar().showMessage(
                    f"⚡ 新收藏 #{illust['illust_id']} 已插队到下载队列最前面，下一张立即下载",
                    6000,
                )

    def _shutdown_workers(self):
        for page in (self.download_page, self.local_page, self.online_page):
            try:
                page.shutdown()
            except Exception:
                pass
        for attr in ("_auto_login_worker", "_update_check_worker"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    if w.isRunning():
                        w.wait(2000)
                except RuntimeError:
                    pass

    def closeEvent(self, event):
        self._shutdown_workers()
        super().closeEvent(event)
