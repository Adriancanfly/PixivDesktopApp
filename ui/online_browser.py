import re
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ui.online_viewer import OnlineImageViewerDialog
from workers import (
    ArtistAvatarWorker,
    AvatarBatchWorker,
    BookmarkToggleWorker,
    DownloadArtistAllWorker,
    FollowArtistWorker,
    FollowingArtistsPageWorker,
    OnlineFeedWorker,
    SingleDownloadWorker,
    SyncOnlineBookmarksWorker,
    ThumbBatchWorker,
)


def _split_tag_tokens(raw: str) -> List[str]:
    return [tok.strip() for tok in re.split(r"[,，\s]+", raw or "") if tok.strip()]


class ArtistCard(QFrame):
    clicked = Signal(int, str)

    def __init__(self, artist: dict, parent=None):
        super().__init__(parent)
        self.artist_id = artist["artist_id"]
        self.artist_name = artist.get("name", "")
        self.setObjectName("card")
        self.setFixedSize(210, 96)
        self.setCursor(Qt.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 10, 10)
        row.setSpacing(10)

        self.avatar_lbl = QLabel("头像")
        self.avatar_lbl.setFixedSize(64, 64)
        self.avatar_lbl.setAlignment(Qt.AlignCenter)
        self.avatar_lbl.setStyleSheet(
            "background-color: #0e1217; border-radius: 32px; color: #64748b; font-size: 11px;"
        )
        row.addWidget(self.avatar_lbl)

        info = QVBoxLayout()
        info.setSpacing(4)
        name_lbl = QLabel(self.artist_name)
        name_lbl.setStyleSheet("color: #f1f5f9; font-weight: 600; font-size: 13px;")
        name_lbl.setText(name_lbl.fontMetrics().elidedText(self.artist_name, Qt.ElideRight, 114))
        name_lbl.setToolTip(self.artist_name)
        info.addWidget(name_lbl)

        id_lbl = QLabel(f"ID: {self.artist_id}")
        id_lbl.setStyleSheet("color: #64748b; font-size: 11px;")
        info.addWidget(id_lbl)
        info.addStretch()
        row.addLayout(info, 1)

    def set_avatar(self, path: str):
        pm = QPixmap(path)
        if not pm.isNull():
            self.avatar_lbl.setPixmap(
                pm.scaled(64, 64, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            )
            self.avatar_lbl.setText("")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.artist_id, self.artist_name)
        super().mousePressEvent(event)


class OnlineIllustCard(QFrame):
    download_clicked = Signal(dict)
    artist_clicked = Signal(int, str)
    preview_clicked = Signal(dict)
    bookmark_clicked = Signal(dict)
    open_folder_clicked = Signal(int)

    def __init__(self, illust: dict, already_saved: bool = False, cached_thumb: str = "", parent=None, provider=None):
        super().__init__(parent)
        self.illust = illust
        self.illust_id = illust["illust_id"]
        self.is_bookmarked = bool(illust.get("is_bookmarked", False))
        self.setObjectName("card")
        self.setFixedSize(222, 318)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.thumb_lbl = QLabel("加载缩略图…")
        self.thumb_lbl.setFixedSize(204, 178)
        self.thumb_lbl.setAlignment(Qt.AlignCenter)
        self.thumb_lbl.setCursor(Qt.PointingHandCursor)
        self.thumb_lbl.setToolTip("点击查看大图")
        self.thumb_lbl.setStyleSheet(
            "background-color: #19181d; border-radius: 10px; color: #aaa7b0; font-size: 11px;"
        )
        self.thumb_lbl.mousePressEvent = self._on_thumb_click
        if cached_thumb:
            self.set_thumbnail(cached_thumb)
        layout.addWidget(self.thumb_lbl)

        badge_row = QHBoxLayout()
        w, h = illust.get("width", 0), illust.get("height", 0)
        o_text = "横图" if w > h else ("竖图" if h > w else "方图")
        o_lbl = QLabel(o_text)
        o_lbl.setStyleSheet(
            "background-color: #1f334a; color: #7dd3fc; border-radius: 4px; "
            "padding: 1px 6px; font-size: 11px;"
        )
        badge_row.addWidget(o_lbl)
        if illust.get("page_count", 1) > 1:
            p_lbl = QLabel(f"{illust['page_count']}P")
            p_lbl.setStyleSheet(
                "background-color: #2b3442; color: #e2e8f0; border-radius: 4px; "
                "padding: 1px 6px; font-size: 11px;"
            )
            badge_row.addWidget(p_lbl)
        badge_row.addStretch()
        bm_lbl = QLabel(f"♥ {illust.get('total_bookmarks', 0)}")
        bm_lbl.setStyleSheet("color: #f472b6; font-size: 11px;")
        badge_row.addWidget(bm_lbl)
        layout.addLayout(badge_row)

        title = illust.get("title", "") or "无标题"
        title_lbl = QLabel(title)
        title_lbl.setCursor(Qt.PointingHandCursor)
        title_lbl.setStyleSheet("color: #f1f5f9; font-weight: 600; font-size: 12px;")
        title_lbl.setText(title_lbl.fontMetrics().elidedText(title, Qt.ElideRight, 202))
        title_lbl.setToolTip(title)
        title_lbl.mousePressEvent = self._on_thumb_click
        layout.addWidget(title_lbl)

        artist_name = illust.get("artist_name", "")
        artist_btn = QPushButton(artist_name)
        artist_btn.setFlat(True)
        artist_btn.setCursor(Qt.PointingHandCursor)
        artist_btn.setStyleSheet(
            "QPushButton { text-align: left; border: none; padding: 0; color: #94a3b8; font-size: 11px; }"
            "QPushButton:hover { color: #4db8ff; }"
        )
        artist_btn.clicked.connect(
            lambda: self.artist_clicked.emit(illust["artist_id"], artist_name)
        )
        layout.addWidget(artist_btn)

        tags = illust.get("tags") or []
        tag_str = " ".join(f"#{t['name']}" for t in tags[:3])
        tag_lbl = QLabel(tag_str or "无标签")
        tag_lbl.setStyleSheet("color: #ff7893; font-size: 11px;")
        tag_lbl.setText(tag_lbl.fontMetrics().elidedText(tag_lbl.text(), Qt.ElideRight, 202))
        tag_lbl.setToolTip("、".join(t["name"] for t in tags))
        layout.addWidget(tag_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        self.dl_btn = QPushButton("已下载" if already_saved else "下载")
        self.dl_btn.setFixedHeight(28)
        if not already_saved:
            self.dl_btn.setObjectName("primaryBtn")
        self.dl_btn.setStyleSheet("padding: 2px 6px; font-size: 12px;")
        self.dl_btn.clicked.connect(lambda: self.download_clicked.emit(self.illust))
        btn_row.addWidget(self.dl_btn, 1)

        self.folder_btn = QPushButton(self)
        self.folder_btn.setIcon(self.style().standardIcon(QStyle.SP_DirIcon))
        self.folder_btn.setFixedSize(30, 28)
        self.folder_btn.setCursor(Qt.PointingHandCursor)
        self.folder_btn.setToolTip("打开所在文件夹")
        self.folder_btn.setStyleSheet("padding: 2px;")
        self.folder_btn.clicked.connect(lambda: self.open_folder_clicked.emit(self.illust_id))
        btn_row.addWidget(self.folder_btn)
        if not already_saved:
            self.folder_btn.hide()

        self.heart_btn = QPushButton()
        self.heart_btn.setFixedSize(32, 28)
        self.heart_btn.setCursor(Qt.PointingHandCursor)
        self.heart_btn.setToolTip("收藏 / 取消收藏")
        self._refresh_heart()
        self.heart_btn.clicked.connect(lambda: self.bookmark_clicked.emit(self.illust))
        btn_row.addWidget(self.heart_btn)

        open_btn = QPushButton("网页")
        open_btn.setFixedSize(48, 28)
        open_btn.setCursor(Qt.PointingHandCursor)
        open_btn.setStyleSheet("padding: 2px 6px; font-size: 12px;")
        work_url = provider.work_url(self.illust_id) if provider else ""
        open_btn.setEnabled(bool(work_url))
        open_btn.clicked.connect(lambda: webbrowser.open(work_url) if work_url else None)
        btn_row.addWidget(open_btn)
        layout.addLayout(btn_row)

    def _on_thumb_click(self, event):
        if event.button() == Qt.LeftButton:
            self.preview_clicked.emit(self.illust)

    def _refresh_heart(self):
        if self.is_bookmarked:
            self.heart_btn.setText("♥")
            self.heart_btn.setStyleSheet(
                "QPushButton { background-color: #6b1d36; color: #ff4d7e; border: 1px solid #f43f5e; font-size: 14px; padding: 1px; }"
            )
        else:
            self.heart_btn.setText("♡")
            self.heart_btn.setStyleSheet(
                "QPushButton { background-color: #202733; color: #f472b6; border: 1px solid #303b4c; font-size: 14px; padding: 1px; }"
            )

    def set_bookmarked(self, state: bool):
        self.is_bookmarked = state
        self.illust["is_bookmarked"] = state
        self._refresh_heart()

    def set_thumbnail(self, path: str):
        pm = QPixmap(path)
        if not pm.isNull():
            self.thumb_lbl.setPixmap(
                pm.scaled(204, 178, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
            self.thumb_lbl.setText("")

    def mark_downloaded(self):
        self.dl_btn.setText("已下载")
        self.dl_btn.setObjectName("")
        self.dl_btn.style().unpolish(self.dl_btn)
        self.dl_btn.style().polish(self.dl_btn)
        self.folder_btn.setVisible(True)


class OnlineBrowserWidget(QWidget):
    illust_downloaded = Signal(int)
    status_changed = Signal(str)
    progress_changed = Signal(int, int, str)
    bookmarked_illust = Signal(dict)

    def __init__(self, registry, db, config, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.db = db
        self.config = config
        self.current_source_id = "pixiv"
        self.current_mode = "follow"
        self.current_artist_id: Optional[int] = None
        self.current_artist_name: str = ""
        self._current_artist_followed: bool = False
        self.next_cursor: Optional[dict] = None
        self.items: List[dict] = []
        self.artists: List[dict] = []
        self.cards: Dict[int, OnlineIllustCard] = {}
        self.artist_cards: Dict[int, ArtistCard] = {}
        self._nav_history: List[dict] = []
        self._has_auto_loaded = False
        self._show_all_fav_tags = False
        self._tag_source = "fav"  # 'fav' | 'artist'
        self._feed_gen = 0
        self._feed_worker = None
        self._thumb_worker: Optional[ThumbBatchWorker] = None
        self._avatar_worker: Optional[AvatarBatchWorker] = None
        self._bookmark_sync_worker: Optional[SyncOnlineBookmarksWorker] = None
        self._artist_dl_worker: Optional[DownloadArtistAllWorker] = None
        self.priority_enqueue_cb = None
        self._active_workers: List = []
        self._ordered_cards: List[OnlineIllustCard] = []
        self._ordered_artist_cards: List[ArtistCard] = []
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(100)
        self._resize_timer.timeout.connect(self._relayout_cards)
        self._build_ui()

    @property
    def active_provider(self):
        return self.registry.get(self.current_source_id)

    def _track_worker(self, worker):
        self._active_workers.append(worker)
        worker.finished.connect(lambda w=worker: self._release_worker(w))

    def _release_worker(self, worker):
        if self._thumb_worker is worker:
            self._thumb_worker = None
        if self._avatar_worker is worker:
            self._avatar_worker = None
        if self._feed_worker is worker:
            self._feed_worker = None
        if self._bookmark_sync_worker is worker:
            self._bookmark_sync_worker = None
        if self._artist_dl_worker is worker:
            self._artist_dl_worker = None
        try:
            self._active_workers.remove(worker)
        except ValueError:
            pass
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def _stop_media_workers(self):
        for attr in ("_thumb_worker", "_avatar_worker"):
            old = getattr(self, attr, None)
            if old is not None:
                setattr(self, attr, None)
                try:
                    old.stop()
                except RuntimeError:
                    pass

    def shutdown(self, timeout_ms: int = 2000):
        """Stop active media/download workers and wait briefly for clean shutdown."""
        self._stop_media_workers()
        if self._artist_dl_worker is not None:
            try:
                self._artist_dl_worker.stop()
            except RuntimeError:
                pass
        for w in list(self._active_workers):
            try:
                if hasattr(w, "stop"):
                    w.stop()
                if w.isRunning():
                    w.wait(timeout_ms)
            except RuntimeError:
                pass

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Row 1: Navigation bar (Back + Site + Browse Mode + Ranking + Refresh)
        nav_bar = QHBoxLayout()
        nav_bar.setSpacing(8)

        self.back_btn = QPushButton("← 返回上一级")
        self.back_btn.setVisible(False)
        self.back_btn.clicked.connect(self._go_back)
        nav_bar.addWidget(self.back_btn)

        self.site_combo = QComboBox(self)
        for p in self.registry.list_all():
            self.site_combo.addItem(f"站点：{p.display_name}", p.source_id)
        self.site_combo.currentIndexChanged.connect(self._on_site_changed)
        # Site selection is shared with the global sidebar.
        self.site_combo.hide()

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("关注画师新作", "follow")
        self.mode_combo.addItem("我的收藏", "bookmarks")
        self.mode_combo.addItem("关注画师列表", "following_artists")
        self.mode_combo.addItem("每日排行榜", "ranking")
        self.mode_combo.addItem("为你推荐", "recommended")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        nav_bar.addWidget(self.mode_combo)

        self.rank_combo = QComboBox()
        self.rank_combo.addItem("日榜", "day")
        self.rank_combo.addItem("周榜", "week")
        self.rank_combo.addItem("月榜", "month")
        self.rank_combo.addItem("R-18 日榜", "day_r18")
        self.rank_combo.setVisible(False)
        self.rank_combo.currentIndexChanged.connect(lambda: self._auto_refresh_if_ready())
        nav_bar.addWidget(self.rank_combo)

        nav_bar.addStretch()
        self.go_btn = QPushButton("刷新")
        self.go_btn.clicked.connect(lambda: self.load_feed(reset=True))
        nav_bar.addWidget(self.go_btn)
        root.addLayout(nav_bar)

        # Row 2: Independent Tag / Keyword Search bar
        search_bar = QHBoxLayout()
        search_bar.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标签或关键词，按回车搜索")
        self.search_edit.returnPressed.connect(self._do_search)
        search_bar.addWidget(self.search_edit, 1)

        self.search_btn = QPushButton("搜索")
        self.search_btn.setObjectName("primaryBtn")
        self.search_btn.clicked.connect(self._do_search)
        search_bar.addWidget(self.search_btn)

        self.tag_picker_btn = QPushButton("收藏常用标签 ▾")
        self.tag_picker_btn.setCheckable(True)
        self.tag_picker_btn.toggled.connect(self._toggle_tag_panel)
        search_bar.addWidget(self.tag_picker_btn)
        root.addLayout(search_bar)

        # Row 3: Include & Exclude Tag Filter bar (applies to ALL artwork modes + Artist page)
        self.filter_bar = QFrame()
        self.filter_bar.setStyleSheet(
            "QFrame { background-color: #10141a; border: 1px solid #202836; border-radius: 6px; }"
        )
        fb_layout = QHBoxLayout(self.filter_bar)
        fb_layout.setContentsMargins(8, 6, 8, 6)
        fb_layout.setSpacing(8)

        inc_lbl = QLabel("包含标签：")
        inc_lbl.setStyleSheet("color: #7dd3fc; font-size: 12px; border: none;")
        fb_layout.addWidget(inc_lbl)
        self.include_filter_edit = QLineEdit()
        self.include_filter_edit.setPlaceholderText("空格或逗号分隔，如：原创 少女")
        self.include_filter_edit.textChanged.connect(self._on_filter_text_changed)
        fb_layout.addWidget(self.include_filter_edit, 1)

        exc_lbl = QLabel("排除标签：")
        exc_lbl.setStyleSheet("color: #fda4af; font-size: 12px; border: none;")
        fb_layout.addWidget(exc_lbl)
        self.exclude_filter_edit = QLineEdit()
        self.exclude_filter_edit.setPlaceholderText("空格或逗号分隔，如：R-18 漫画")
        self.exclude_filter_edit.textChanged.connect(self._on_filter_text_changed)
        fb_layout.addWidget(self.exclude_filter_edit, 1)

        self.clear_filter_btn = QPushButton("清除过滤")
        self.clear_filter_btn.setVisible(False)
        self.clear_filter_btn.clicked.connect(self._clear_tag_filters)
        fb_layout.addWidget(self.clear_filter_btn)
        root.addWidget(self.filter_bar)

        # Collapsible Favorite Tags Panel (sorted by frequency, default top 10)
        self.tag_panel = QFrame()
        self.tag_panel.setVisible(False)
        self.tag_panel.setStyleSheet(
            "QFrame { background-color: #10141a; border: 1px solid #242d3a; border-radius: 8px; }"
        )
        tp_layout = QVBoxLayout(self.tag_panel)
        tp_layout.setContentsMargins(10, 8, 10, 8)
        tp_layout.setSpacing(6)

        tp_head = QHBoxLayout()
        self.fav_sync_lbl = QLabel("来自线上收藏缓存（增量同步，避免重复全量抓取）")
        self.fav_sync_lbl.setStyleSheet("color: #94a3b8; font-size: 12px; border: none;")
        tp_head.addWidget(self.fav_sync_lbl)

        self.sync_bm_btn = QPushButton("同步新收藏")
        self.sync_bm_btn.setStyleSheet("padding: 2px 10px; font-size: 11px;")
        self.sync_bm_btn.setToolTip("增量抓取线上新增收藏的标签（遇到已缓存的作品即自动停止）")
        self.sync_bm_btn.clicked.connect(lambda: self._start_bookmark_sync(full=False))
        tp_head.addWidget(self.sync_bm_btn)
        tp_head.addStretch()

        self.src_artist_btn = QPushButton("画师标签")
        self.src_artist_btn.setCheckable(True)
        self.src_artist_btn.setVisible(False)
        self.src_artist_btn.setStyleSheet("padding: 2px 10px; font-size: 11px;")
        self.src_artist_btn.clicked.connect(lambda: self._set_tag_source("artist"))
        tp_head.addWidget(self.src_artist_btn)

        self.src_fav_btn = QPushButton("收藏常用标签")
        self.src_fav_btn.setCheckable(True)
        self.src_fav_btn.setChecked(True)
        self.src_fav_btn.setStyleSheet("padding: 2px 10px; font-size: 11px;")
        self.src_fav_btn.clicked.connect(lambda: self._set_tag_source("fav"))
        tp_head.addWidget(self.src_fav_btn)

        action_lbl = QLabel("（点击：1次包含 / 2次排除 / 3次取消）")
        action_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; border: none;")
        tp_head.addWidget(action_lbl)
        self._refresh_tag_source_btns()

        self.more_tags_btn = QPushButton("显示更多")
        self.more_tags_btn.setStyleSheet("padding: 2px 10px; font-size: 11px;")
        self.more_tags_btn.clicked.connect(self._toggle_more_fav_tags)
        tp_head.addWidget(self.more_tags_btn)
        tp_layout.addLayout(tp_head)

        self.fav_tags_grid = QGridLayout()
        self.fav_tags_grid.setSpacing(6)
        tp_layout.addLayout(self.fav_tags_grid)
        root.addWidget(self.tag_panel)

        # Centered Artist Homepage Header Banner (shown only in 'artist' mode)
        self.artist_header = QFrame()
        self.artist_header.setVisible(False)
        self.artist_header.setStyleSheet(
            "QFrame { background-color: #111822; border: 1px solid #263547; border-radius: 10px; }"
        )
        ah_outer = QHBoxLayout(self.artist_header)
        ah_outer.setContentsMargins(16, 10, 16, 10)
        ah_outer.addStretch()

        self.artist_avatar_lbl = QLabel("头像")
        self.artist_avatar_lbl.setFixedSize(56, 56)
        self.artist_avatar_lbl.setAlignment(Qt.AlignCenter)
        self.artist_avatar_lbl.setStyleSheet(
            "background-color: #0e1217; border-radius: 28px; color: #64748b; font-size: 11px; border: 1px solid #2b3b4e;"
        )
        ah_outer.addWidget(self.artist_avatar_lbl)
        ah_outer.addSpacing(12)

        ah_info = QVBoxLayout()
        ah_info.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        self.artist_name_lbl = QLabel("")
        self.artist_name_lbl.setStyleSheet(
            "color: #f8fafc; font-size: 17px; font-weight: 700; border: none;"
        )
        name_row.addWidget(self.artist_name_lbl)

        self.artist_ext_btn = QPushButton("↗")
        self.artist_ext_btn.setFixedSize(26, 26)
        self.artist_ext_btn.setCursor(Qt.PointingHandCursor)
        self.artist_ext_btn.setToolTip("在浏览器中打开画师主页")
        self.artist_ext_btn.setStyleSheet(
            "QPushButton { background-color: #1f334a; color: #7dd3fc; border: 1px solid #2f4f73; "
            "border-radius: 13px; font-size: 13px; font-weight: 700; padding: 0; }"
            "QPushButton:hover { background-color: #0096fa; color: #ffffff; }"
        )
        self.artist_ext_btn.clicked.connect(self._open_artist_in_browser)
        name_row.addWidget(self.artist_ext_btn)

        self.artist_follow_btn = QPushButton("+ 关注画师")
        self.artist_follow_btn.setCursor(Qt.PointingHandCursor)
        self.artist_follow_btn.clicked.connect(self._toggle_header_follow)
        name_row.addWidget(self.artist_follow_btn)

        self.artist_exclude_btn = QPushButton("排除自动下载")
        self.artist_exclude_btn.setCursor(Qt.PointingHandCursor)
        self.artist_exclude_btn.setVisible(False)
        self.artist_exclude_btn.clicked.connect(self._toggle_header_exclude)
        name_row.addWidget(self.artist_exclude_btn)

        self.artist_dl_all_btn = QPushButton("⬇ 下载全部作品")
        self.artist_dl_all_btn.setCursor(Qt.PointingHandCursor)
        self.artist_dl_all_btn.setToolTip("手动下载该画师的全部静态作品（不受「排除自动下载」影响）")
        self.artist_dl_all_btn.setStyleSheet(
            "QPushButton { background-color: #164e3f; color: #6ee7b7; border: 1px solid #10b981; "
            "border-radius: 13px; padding: 3px 12px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: #1c6350; }"
        )
        self.artist_dl_all_btn.clicked.connect(self._toggle_download_artist_all)
        name_row.addWidget(self.artist_dl_all_btn)
        ah_info.addLayout(name_row)

        self.artist_id_lbl = QLabel("")
        self.artist_id_lbl.setStyleSheet("color: #64748b; font-size: 11px; border: none;")
        ah_info.addWidget(self.artist_id_lbl)
        ah_outer.addLayout(ah_info)
        ah_outer.addStretch()
        root.addWidget(self.artist_header)

        self.hint_label = QLabel("选择浏览模式或输入关键词开始探索。登录入口位于左侧账号菜单。")
        self.hint_label.setStyleSheet("color: #9aa7b8; font-size: 12px;")
        root.addWidget(self.hint_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(12)
        self.grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.grid_container)
        root.addWidget(self.scroll, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.more_btn = QPushButton("加载更多")
        self.more_btn.setEnabled(False)
        self.more_btn.clicked.connect(lambda: self.load_feed(reset=False))
        bottom.addWidget(self.more_btn)
        bottom.addStretch()
        root.addLayout(bottom)

    def ensure_auto_loaded(self):
        """Auto-load the online feed the first time the user enters Online Browse while logged in."""
        if self._has_auto_loaded:
            return
        provider = self.active_provider
        if provider and provider.is_logged_in:
            self._has_auto_loaded = True
            self.load_feed(reset=True)
        elif provider:
            self.hint_label.setText(f"请先在左侧账号菜单登录 {provider.display_name}。")

    def _auto_refresh_if_ready(self):
        provider = self.active_provider
        if provider and provider.is_logged_in:
            self._has_auto_loaded = True
            self.load_feed(reset=True)

    def _set_tag_source(self, source: str):
        if source == "artist" and self.current_mode != "artist":
            source = "fav"
        self._tag_source = source
        self._refresh_tag_source_btns()
        if self.tag_panel.isVisible():
            self._populate_fav_tags()

    def _refresh_tag_source_btns(self):
        is_artist = self.current_mode == "artist" and bool(self.current_artist_id)
        self.src_artist_btn.setVisible(is_artist)
        self.sync_bm_btn.setVisible(self._tag_source == "fav")
        for key, btn in (("artist", self.src_artist_btn), ("fav", self.src_fav_btn)):
            active = key == self._tag_source
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    "QPushButton { background-color: #0d2b45; color: #7dd3fc; border: 1px solid #0096fa; "
                    "font-weight: 600; padding: 2px 10px; font-size: 11px; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: #18202c; color: #94a3b8; border: 1px solid #2b3545; "
                    "padding: 2px 10px; font-size: 11px; }"
                )

    def _get_artist_top_tags(self, limit: int = 10) -> List[dict]:
        counts: Dict[str, dict] = {}
        for il in self.items:
            seen = set()
            for t in il.get("tags") or []:
                name = (t.get("name") or "").strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                trans = (t.get("translated_name") or "").strip()
                entry = counts.get(name)
                if entry is None:
                    counts[name] = {"name": name, "translated_name": trans, "cnt": 1}
                else:
                    entry["cnt"] += 1
                    if trans and not entry["translated_name"]:
                        entry["translated_name"] = trans
        ordered = sorted(counts.values(), key=lambda x: (-x["cnt"], x["name"].lower()))
        return ordered[: int(limit)]

    def _toggle_tag_panel(self, checked: bool):
        self.tag_panel.setVisible(checked)
        label_base = "画师标签" if self._tag_source == "artist" else "收藏常用标签"
        self.tag_picker_btn.setText(f"{label_base} {'▴' if checked else '▾'}")
        if checked:
            self._populate_fav_tags()
            if self._tag_source == "fav":
                stats = self.db.get_online_bookmark_stats()
                if stats["count"] == 0 and self.active_provider and self.active_provider.is_logged_in:
                    self._start_bookmark_sync(full=False)

    def _toggle_more_fav_tags(self):
        self._show_all_fav_tags = not self._show_all_fav_tags
        self.more_tags_btn.setText("只看前 10 个" if self._show_all_fav_tags else "显示更多")
        self._populate_fav_tags()

    def _populate_fav_tags(self):
        while self.fav_tags_grid.count():
            item = self.fav_tags_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()

        self._refresh_tag_source_btns()
        limit = 50 if self._show_all_fav_tags else 10
        inc_set = set(_split_tag_tokens(self.include_filter_edit.text()))
        exc_set = set(_split_tag_tokens(self.exclude_filter_edit.text()))

        if self._tag_source == "artist" and self.current_mode == "artist":
            self.fav_sync_lbl.setText(f"画师已加载 {len(self.items)} 件作品的标签统计（按频率降序）：")
            tags = self._get_artist_top_tags(limit=limit)
            empty_msg = "正在等待画师作品加载完成以统计标签…"
            tip_prefix = "该画师已加载作品中有"
        else:
            stats = self.db.get_online_bookmark_stats()
            last = stats["last_synced_at"][:16].replace("T", " ") if stats["last_synced_at"] else "未同步"
            self.fav_sync_lbl.setText(f"线上收藏缓存：{stats['count']} 件（上次同步：{last}）")
            tags = self.db.get_online_bookmarked_top_tags(limit=limit)
            empty_msg = "正在等待同步线上收藏… 点击「同步新收藏」即可建立本地增量缓存。"
            tip_prefix = "线上已同步收藏中共有"

        label_base = "画师标签" if self._tag_source == "artist" else "收藏常用标签"
        self.tag_picker_btn.setText(f"{label_base} {'▴' if self.tag_panel.isVisible() else '▾'}")

        if not tags:
            empty = QLabel(empty_msg)
            empty.setStyleSheet("color: #64748b; font-size: 12px; border: none;")
            self.fav_tags_grid.addWidget(empty, 0, 0)
            return

        cols = 5
        for idx, t in enumerate(tags):
            name = t["name"]
            trans = t.get("translated_name") or ""
            base_lbl = f"#{name}" + (f" ({trans})" if trans else "") + f" · {t['cnt']}"
            chip = QPushButton()
            chip.setObjectName("tagChip")
            chip.setCursor(Qt.PointingHandCursor)
            if name in inc_set:
                chip.setText(f"[+] {base_lbl}")
                chip.setStyleSheet(
                    "QPushButton { background-color: #102a43; color: #7dd3fc; border: 1px solid #0096fa; "
                    "border-radius: 6px; padding: 4px 8px; font-weight: 600; }"
                )
            elif name in exc_set:
                chip.setText(f"[-] {base_lbl}")
                chip.setStyleSheet(
                    "QPushButton { background-color: #3d1622; color: #fda4af; border: 1px solid #f43f5e; "
                    "border-radius: 6px; padding: 4px 8px; font-weight: 600; }"
                )
            else:
                chip.setText(base_lbl)
            chip.setToolTip(f"{tip_prefix} {t['cnt']} 件包含此标签（点击：1次包含 / 2次排除 / 3次取消）")
            chip.clicked.connect(lambda _c=False, tn=name: self._on_fav_tag_clicked(tn))
            self.fav_tags_grid.addWidget(chip, idx // cols, idx % cols)

    def _on_fav_tag_clicked(self, tag_name: str):
        # 3-state cycle: neutral -> include -> exclude -> neutral
        inc = _split_tag_tokens(self.include_filter_edit.text())
        exc = _split_tag_tokens(self.exclude_filter_edit.text())
        if tag_name in inc:
            inc = [x for x in inc if x != tag_name]
            if tag_name not in exc:
                exc.append(tag_name)
        elif tag_name in exc:
            exc = [x for x in exc if x != tag_name]
        else:
            inc.append(tag_name)

        self.include_filter_edit.blockSignals(True)
        self.exclude_filter_edit.blockSignals(True)
        self.include_filter_edit.setText(" ".join(inc))
        self.exclude_filter_edit.setText(" ".join(exc))
        self.include_filter_edit.blockSignals(False)
        self.exclude_filter_edit.blockSignals(False)

        self._on_filter_text_changed()
        if self.tag_panel.isVisible():
            self._populate_fav_tags()

    def _search_by_tag(self, tag_name: str):
        self.search_edit.setText(tag_name)
        self._do_search()

    def _on_filter_text_changed(self):
        has_filter = bool(
            _split_tag_tokens(self.include_filter_edit.text())
            or _split_tag_tokens(self.exclude_filter_edit.text())
        )
        self.clear_filter_btn.setVisible(has_filter)
        if self.current_mode != "following_artists" and self.items:
            self._rerender_filtered_items()
        if self.tag_panel.isVisible():
            self._populate_fav_tags()

    def _clear_tag_filters(self):
        self.include_filter_edit.clear()
        self.exclude_filter_edit.clear()

    def _matches_tag_filter(self, illust: dict, inc_tokens: List[str], exc_tokens: List[str]) -> bool:
        if not bool(self.config.get("show_r18", True)) and int(illust.get("x_restrict", 0) or 0) > 0:
            return False
        if not inc_tokens and not exc_tokens:
            return True
        tag_texts = []
        for t in illust.get("tags") or []:
            nm = (t.get("name") or "").lower()
            tr = (t.get("translated_name") or "").lower()
            if nm:
                tag_texts.append(nm)
            if tr:
                tag_texts.append(tr)

        def _has_tok(tok: str) -> bool:
            tl = tok.lower()
            return any(tl in txt for txt in tag_texts)

        for tok in inc_tokens:
            if not _has_tok(tok):
                return False
        for tok in exc_tokens:
            if _has_tok(tok):
                return False
        return True

    def _rerender_filtered_items(self):
        inc_tokens = _split_tag_tokens(self.include_filter_edit.text())
        exc_tokens = _split_tag_tokens(self.exclude_filter_edit.text())
        filtered = [it for it in self.items if self._matches_tag_filter(it, inc_tokens, exc_tokens)]
        scroll_val = self.scroll.verticalScrollBar().value()
        self._clear_grid()

        prefix = f"画师：{self.current_artist_name} · " if self.current_mode == "artist" and self.current_artist_name else ""
        if self.current_mode == "search":
            prefix = f"搜索「{self.search_edit.text().strip()}」· "
        if inc_tokens or exc_tokens:
            self.hint_label.setText(
                f"{prefix}已加载 {len(self.items)} 件，过滤后显示 {len(filtered)} 件（点击图片查看大图）"
            )
        else:
            self.hint_label.setText(f"{prefix}已加载 {len(self.items)} 件在线作品（点击图片查看大图）")

        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 234)
        provider = self.active_provider
        need_fetch = []
        for idx, il in enumerate(filtered):
            iid = il["illust_id"]
            already = self.db.has_image(iid, 0) is not None
            cached = provider.get_cached_thumb_path(iid) if provider else None
            card = OnlineIllustCard(
                il,
                already_saved=already,
                cached_thumb=str(cached) if cached else "",
            )
            card.download_clicked.connect(self._download_one)
            card.artist_clicked.connect(self.load_artist)
            card.preview_clicked.connect(self._open_preview)
            card.bookmark_clicked.connect(self._toggle_card_bookmark)
            card.open_folder_clicked.connect(self._open_illust_folder)
            self.cards[iid] = card
            self._ordered_cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)
            if not cached:
                need_fetch.append(il)

        if need_fetch:
            gen = self._feed_gen
            tworker = ThumbBatchWorker(provider, need_fetch, max_workers=6)
            self._thumb_worker = tworker
            self._track_worker(tworker)
            tworker.thumb_ready.connect(lambda iid, path, g=gen: self._on_thumb_ready(g, iid, path))
            tworker.start()
        if scroll_val > 0:
            QTimer.singleShot(0, lambda v=scroll_val: self.scroll.verticalScrollBar().setValue(v))

    def _update_artist_header(self, fallback_avatar_url: str = ""):
        is_artist = self.current_mode == "artist" and bool(self.current_artist_id)
        self.artist_header.setVisible(is_artist)
        self.filter_bar.setVisible(self.current_mode != "following_artists")
        if not is_artist:
            return
        self.artist_name_lbl.setText(self.current_artist_name or f"画师 {self.current_artist_id}")
        self.artist_id_lbl.setText(f"ID: {self.current_artist_id}")
        self._current_artist_followed = bool(self.db.is_artist_followed(self.current_artist_id))
        self._refresh_header_follow_btn()
        self.artist_avatar_lbl.clear()
        self.artist_avatar_lbl.setText("头像")

        provider = self.active_provider
        if not provider:
            return
        cached = provider.get_cached_avatar_path(self.current_artist_id)
        if cached:
            self._set_header_avatar(str(cached))
            return
        w = ArtistAvatarWorker(provider, self.current_artist_id, fallback_avatar_url)
        gen = self._feed_gen
        self._track_worker(w)
        w.avatar_ready.connect(lambda aid, path, g=gen: self._on_header_avatar_ready(g, aid, path))
        w.start()

    def _set_header_avatar(self, path: str):
        pm = QPixmap(path)
        if not pm.isNull():
            self.artist_avatar_lbl.setPixmap(
                pm.scaled(56, 56, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            )
            self.artist_avatar_lbl.setText("")

    def _on_header_avatar_ready(self, gen: int, artist_id: int, path: str):
        if gen == self._feed_gen and self.current_mode == "artist" and self.current_artist_id == artist_id:
            self._set_header_avatar(path)

    def _open_artist_in_browser(self):
        provider = self.active_provider
        if self.current_artist_id and provider:
            url = provider.artist_url(self.current_artist_id)
            if url:
                webbrowser.open(url)

    def _push_history(self):
        self._nav_history.append(
            {
                "mode": self.current_mode,
                "artist_id": self.current_artist_id,
                "artist_name": self.current_artist_name,
                "keyword": self.search_edit.text().strip(),
                "ranking_mode": self.rank_combo.currentData() or "day",
            }
        )
        self.back_btn.setVisible(True)

    def _go_back(self):
        if not self._nav_history:
            self.back_btn.setVisible(False)
            return
        prev = self._nav_history.pop()
        self.back_btn.setVisible(bool(self._nav_history))

        self.current_mode = prev["mode"]
        self.current_artist_id = prev["artist_id"]
        self.current_artist_name = prev["artist_name"]

        self.mode_combo.blockSignals(True)
        idx = self.mode_combo.findData(self.current_mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.blockSignals(False)
        self.rank_combo.setVisible(self.current_mode == "ranking")

        self.search_edit.setText(prev["keyword"])
        self._tag_source = "artist" if self.current_mode == "artist" else "fav"
        self._refresh_tag_source_btns()
        self._update_artist_header()
        self.load_feed(reset=True)

    def set_source(self, source_id: str):
        index = self.site_combo.findData(source_id)
        if index < 0 or index == self.site_combo.currentIndex():
            return
        self.site_combo.blockSignals(True)
        self.site_combo.setCurrentIndex(index)
        self.site_combo.blockSignals(False)
        self._on_site_changed()

    def _on_site_changed(self):
        self.current_source_id = self.site_combo.currentData()
        self._feed_gen += 1
        self._has_auto_loaded = False
        self._nav_history.clear()
        self.back_btn.setVisible(False)
        self.current_artist_id = None
        self.current_artist_name = ""
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(0)
        self.mode_combo.blockSignals(False)
        self.current_mode = self.mode_combo.currentData()
        self.rank_combo.setVisible(False)
        self._stop_media_workers()
        self.items.clear()
        self.artists.clear()
        self.next_cursor = None
        self._clear_grid()
        self._update_artist_header()
        provider = self.active_provider
        if not provider or not provider.is_logged_in:
            name = provider.display_name if provider else self.current_source_id
            self.hint_label.setText(f"请先在左侧账号菜单登录 {name}。")
            self.go_btn.setEnabled(True)
            self.more_btn.setEnabled(False)
        self._auto_refresh_if_ready()

    def _on_mode_changed(self):
        self._nav_history.clear()
        self.back_btn.setVisible(False)
        self.current_mode = self.mode_combo.currentData()
        self.current_artist_id = None
        self.current_artist_name = ""
        self.rank_combo.setVisible(self.current_mode == "ranking")
        self._tag_source = "fav"
        self._refresh_tag_source_btns()
        if self.tag_panel.isVisible():
            self._populate_fav_tags()
        self._update_artist_header()
        QTimer.singleShot(0, self._auto_refresh_if_ready)

    def _do_search(self):
        kw = self.search_edit.text().strip()
        if not kw:
            return
        if self.current_mode != "search":
            self._push_history()
        self.current_mode = "search"
        self.current_artist_id = None
        self.current_artist_name = ""
        self.rank_combo.setVisible(False)
        self._update_artist_header()
        self._auto_refresh_if_ready()

    def _clear_grid(self):
        self.grid_container.setUpdatesEnabled(False)
        try:
            while self.grid_layout.count():
                item = self.grid_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.hide()
                    w.deleteLater()
            self.cards.clear()
            self.artist_cards.clear()
            self._ordered_cards.clear()
            self._ordered_artist_cards.clear()
        finally:
            self.grid_container.setUpdatesEnabled(True)

    def load_artist(self, artist_id: int, artist_name: str):
        if self.current_mode == "artist" and self.current_artist_id == artist_id:
            return
        self._push_history()
        self.current_mode = "artist"
        self.current_artist_id = artist_id
        self.current_artist_name = artist_name
        self.rank_combo.setVisible(False)
        self._tag_source = "artist"
        self._refresh_tag_source_btns()
        self._update_artist_header()
        self.hint_label.setText(f"正在浏览画师：{artist_name} (ID: {artist_id})")
        QTimer.singleShot(0, lambda: self.load_feed(reset=True))

    def load_feed(self, reset: bool = True):
        provider = self.active_provider
        if not provider or not provider.is_logged_in:
            return

        if reset:
            self._feed_gen += 1
            self._stop_media_workers()
            self.items.clear()
            self.artists.clear()
            self.next_cursor = None
            self._clear_grid()

        self._update_artist_header()
        gen = self._feed_gen
        self.go_btn.setEnabled(False)
        self.more_btn.setEnabled(False)

        if self.current_mode == "following_artists":
            self.hint_label.setText("正在加载已关注的画师列表…")
            worker = FollowingArtistsPageWorker(
                provider=provider,
                restrict="public",
                next_qs=None if reset else self.next_cursor,
            )
            self._feed_worker = worker
            self._track_worker(worker)
            worker.finished_ok.connect(
                lambda arts, nc, g=gen, r=reset: self._on_artists_ok(g, arts, nc, r)
            )
            worker.failed.connect(lambda err, g=gen: self._on_feed_failed(g, err))
            worker.start()
            return

        self.hint_label.setText(f"正在从 {provider.display_name} 加载作品列表…")
        worker = OnlineFeedWorker(
            client=provider,
            mode=self.current_mode,
            keyword=self.search_edit.text().strip(),
            ranking_mode=self.rank_combo.currentData() or "day",
            artist_id=self.current_artist_id,
            next_qs=None if reset else self.next_cursor,
        )
        self._feed_worker = worker
        self._track_worker(worker)
        worker.finished_ok.connect(
            lambda illusts, next_c, g=gen, r=reset: self._on_feed_ok(g, illusts, next_c, r)
        )
        worker.failed.connect(lambda err, g=gen: self._on_feed_failed(g, err))
        worker.start()

    def _on_artists_ok(self, gen: int, artists: list, next_cursor, _reset: bool):
        if gen != self._feed_gen:
            return
        self.go_btn.setEnabled(True)
        self.next_cursor = next_cursor
        self.more_btn.setEnabled(bool(next_cursor))
        existing_ids = {a["artist_id"] for a in self.artists}
        new_artists = [a for a in artists if a["artist_id"] not in existing_ids]
        start_idx = len(self.artists)
        self.artists.extend(new_artists)
        self.hint_label.setText(f"已加载 {len(self.artists)} 位关注画师（点击卡片查看其作品）")

        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 224)
        for offset, a in enumerate(new_artists):
            idx = start_idx + offset
            card = ArtistCard(a)
            card.clicked.connect(self.load_artist)
            self.artist_cards[a["artist_id"]] = card
            self._ordered_artist_cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

        if new_artists:
            aw = AvatarBatchWorker(self.active_provider, new_artists, max_workers=6)
            self._avatar_worker = aw
            self._track_worker(aw)
            aw.avatar_ready.connect(lambda aid, path, g=gen: self._on_avatar_ready(g, aid, path))
            aw.start()

    def _on_avatar_ready(self, gen: int, artist_id: int, path: str):
        if gen != self._feed_gen:
            return
        card = self.artist_cards.get(artist_id)
        if card is not None:
            try:
                card.set_avatar(path)
            except RuntimeError:
                pass

    def _on_feed_ok(self, gen: int, illusts: list, next_cursor, _reset: bool):
        if gen != self._feed_gen:
            return
        self.go_btn.setEnabled(True)
        self.next_cursor = next_cursor
        self.more_btn.setEnabled(bool(next_cursor))
        existing_ids = {i["illust_id"] for i in self.items}
        new_items = [i for i in illusts if i["illust_id"] not in existing_ids]
        self.items.extend(new_items)
        if self.current_mode == "bookmarks" and new_items:
            self.db.upsert_online_bookmarks_batch(new_items)
            if self.tag_panel.isVisible():
                self._populate_fav_tags()

        # If we just entered artist mode and didn't have a cached avatar yet, grab it from the first work
        if self.current_mode == "artist" and new_items:
            first = new_items[0]
            if not self.current_artist_name and first.get("artist_name"):
                self.current_artist_name = first["artist_name"]
                self.artist_name_lbl.setText(self.current_artist_name)
            if "artist_is_followed" in first:
                followed_now = bool(first.get("artist_is_followed")) or bool(
                    self.db.is_artist_followed(self.current_artist_id)
                )
                self._current_artist_followed = followed_now
                self._refresh_header_follow_btn()
            if first.get("artist_avatar_url") and self.artist_avatar_lbl.pixmap() is None:
                self._update_artist_header(fallback_avatar_url=first["artist_avatar_url"])

        if self.current_mode == "artist":
            if self.tag_panel.isVisible():
                self._populate_fav_tags()
            else:
                self.tag_picker_btn.setText("画师标签 ▾")

        inc_tokens = _split_tag_tokens(self.include_filter_edit.text())
        exc_tokens = _split_tag_tokens(self.exclude_filter_edit.text())
        append_items = [il for il in new_items if self._matches_tag_filter(il, inc_tokens, exc_tokens)]

        start_idx = len(self.cards)
        prefix = f"画师：{self.current_artist_name} · " if self.current_mode == "artist" and self.current_artist_name else ""
        if self.current_mode == "search":
            prefix = f"搜索「{self.search_edit.text().strip()}」· "
        total_shown = start_idx + len(append_items)
        if inc_tokens or exc_tokens:
            self.hint_label.setText(
                f"{prefix}已加载 {len(self.items)} 件，过滤后显示 {total_shown} 件（点击图片查看大图）"
            )
        else:
            self.hint_label.setText(f"{prefix}已加载 {len(self.items)} 件在线作品（点击图片查看大图）")

        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 234)
        provider = self.active_provider
        need_fetch = []
        for offset, il in enumerate(append_items):
            idx = start_idx + offset
            iid = il["illust_id"]
            already = self.db.has_image(iid, 0) is not None
            cached = provider.get_cached_thumb_path(iid) if provider else None
            card = OnlineIllustCard(
                il,
                already_saved=already,
                cached_thumb=str(cached) if cached else "",
                provider=provider,
            )
            card.download_clicked.connect(self._download_one)
            card.artist_clicked.connect(self.load_artist)
            card.preview_clicked.connect(self._open_preview)
            card.bookmark_clicked.connect(self._toggle_card_bookmark)
            card.open_folder_clicked.connect(self._open_illust_folder)
            self.cards[iid] = card
            self._ordered_cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)
            if not cached:
                need_fetch.append(il)

        if need_fetch:
            tworker = ThumbBatchWorker(provider, need_fetch, max_workers=6)
            self._thumb_worker = tworker
            self._track_worker(tworker)
            tworker.thumb_ready.connect(lambda iid, path, g=gen: self._on_thumb_ready(g, iid, path))
            tworker.start()

    def _on_feed_failed(self, gen: int, err: str):
        if gen != self._feed_gen:
            return
        self.go_btn.setEnabled(True)
        self.hint_label.setText(f"加载失败：{err}")
        QMessageBox.critical(self, "在线浏览失败", err)

    def _on_thumb_ready(self, gen: int, illust_id: int, path: str):
        if gen != self._feed_gen:
            return
        card = self.cards.get(illust_id)
        if card is not None:
            try:
                card.set_thumbnail(path)
            except RuntimeError:
                pass

    def _open_preview(self, illust: dict):
        provider = self.active_provider
        if not provider or not provider.is_logged_in:
            return
        already = self.db.has_image(illust["illust_id"], 0) is not None
        dlg = OnlineImageViewerDialog(illust, provider, self.db, self.config, already_saved=already, parent=self)
        dlg.bookmark_changed.connect(self._sync_bookmark_state)
        dlg.follow_changed.connect(self._sync_follow_state)
        dlg.illust_downloaded.connect(lambda iid: self._on_single_dl_ok(iid, 1, 0))
        dlg.artist_requested.connect(self.load_artist)
        dlg.tag_clicked.connect(self._search_by_tag)
        dlg.exec()

    def _toggle_card_bookmark(self, illust: dict):
        provider = self.active_provider
        if not provider or not provider.is_logged_in:
            return
        target = not bool(illust.get("is_bookmarked", False))
        w = BookmarkToggleWorker(provider, self.db, illust["illust_id"], target)
        self._track_worker(w)
        w.finished_ok.connect(self._sync_bookmark_state)
        w.failed.connect(lambda e: QMessageBox.critical(self, "收藏失败", e))
        w.start()

    def _sync_bookmark_state(self, illust_id: int, new_state: bool):
        card = self.cards.get(illust_id)
        if card is not None:
            try:
                card.set_bookmarked(new_state)
            except RuntimeError:
                pass
        matched = None
        for it in self.items:
            if it["illust_id"] == illust_id:
                it["is_bookmarked"] = new_state
                matched = it
        if new_state:
            if matched is not None:
                self.db.upsert_online_bookmark(illust_id, matched.get("tags") or [])
                self.bookmarked_illust.emit(matched)
        else:
            self.db.remove_online_bookmark(illust_id)
        if self.tag_panel.isVisible():
            self._populate_fav_tags()
        self.status_changed.emit(f"作品 #{illust_id} {'已收藏 ♥' if new_state else '已取消收藏'}")

    def _sync_follow_state(self, artist_id: int, new_state: bool):
        for it in self.items:
            if it.get("artist_id") == artist_id:
                it["artist_is_followed"] = new_state
        if self.current_mode == "artist" and self.current_artist_id == artist_id:
            self._current_artist_followed = new_state
            self._refresh_header_follow_btn()
        self.status_changed.emit(f"画师 {artist_id} {'已关注' if new_state else '已取消关注'}")

    def _download_one(self, illust: dict):
        if callable(self.priority_enqueue_cb) and self.priority_enqueue_cb(illust):
            self.status_changed.emit(f"⚡ 作品 #{illust['illust_id']} 已插队到等待下载队列最前面，下一张立即下载")
            return
        provider = self.active_provider
        if not provider or not provider.is_logged_in:
            return
        worker = SingleDownloadWorker(provider, self.db, self.config, illust)
        self._track_worker(worker)
        worker.progress.connect(lambda c, t, msg: self.progress_changed.emit(c, t, msg))
        worker.finished_ok.connect(self._on_single_dl_ok)
        worker.failed.connect(self._on_single_dl_failed)
        worker.start()
        self.progress_changed.emit(0, 100, f"开始下载 #{illust['illust_id']} …")

    def _on_single_dl_ok(self, illust_id: int, dl_cnt: int, sk_cnt: int):
        card = self.cards.get(illust_id)
        if card is not None:
            try:
                card.mark_downloaded()
            except RuntimeError:
                pass
        self.progress_changed.emit(0, 0, f"作品 #{illust_id} 完成（新下载 {dl_cnt} 张，跳过 {sk_cnt} 张）")
        self.illust_downloaded.emit(illust_id)

    def _on_single_dl_failed(self, err: str):
        self.progress_changed.emit(0, 0, "下载失败")
        QMessageBox.critical(self, "下载失败", err)

    def _start_bookmark_sync(self, full: bool = False):
        provider = self.active_provider
        if not provider or not provider.is_logged_in:
            return
        if self._bookmark_sync_worker is not None:
            return
        self.sync_bm_btn.setEnabled(False)
        self.sync_bm_btn.setText("同步中…")
        delay = float(self.config.get("request_delay_sec", 0.35))
        w = SyncOnlineBookmarksWorker(provider, self.db, full=full, delay=delay)
        self._bookmark_sync_worker = w
        self._track_worker(w)
        w.progress.connect(lambda _p, _a, msg: self.fav_sync_lbl.setText(msg))
        w.finished_ok.connect(self._on_bookmark_sync_ok)
        w.failed.connect(self._on_bookmark_sync_failed)
        w.start()

    def _on_bookmark_sync_ok(self, summary: dict):
        self.sync_bm_btn.setEnabled(True)
        self.sync_bm_btn.setText("同步新收藏")
        self._populate_fav_tags()
        mode_txt = "遇到已缓存作品已提前停止" if summary.get("stopped_early") else "已同步完毕"
        self.status_changed.emit(
            f"线上收藏同步完成：本次抓取 {summary['fetched_pages']} 页，新增 {summary['added']} 件，共缓存 {summary['total']} 件（{mode_txt}）"
        )

    def _on_bookmark_sync_failed(self, err: str):
        self.sync_bm_btn.setEnabled(True)
        self.sync_bm_btn.setText("同步新收藏")
        self.fav_sync_lbl.setText(f"同步失败：{err}")

    def _refresh_header_follow_btn(self):
        if self._current_artist_followed:
            self.artist_follow_btn.setText("✓ 已关注")
            self.artist_follow_btn.setToolTip("点击取消关注该画师")
            self.artist_follow_btn.setStyleSheet(
                "QPushButton { background-color: #0d2b45; color: #7dd3fc; border: 1px solid #0096fa; "
                "border-radius: 13px; padding: 3px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #163e63; }"
            )
        else:
            self.artist_follow_btn.setText("+ 关注画师")
            self.artist_follow_btn.setToolTip("点击关注该画师")
            self.artist_follow_btn.setStyleSheet(
                "QPushButton { background-color: #0096fa; color: #ffffff; border: 1px solid #0096fa; "
                "border-radius: 13px; padding: 3px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #21a6ff; }"
            )
        self._refresh_header_exclude_btn()

    def _toggle_header_follow(self):
        provider = self.active_provider
        if not provider or not provider.is_logged_in or not self.current_artist_id:
            return
        self.artist_follow_btn.setEnabled(False)
        target = not self._current_artist_followed
        w = FollowArtistWorker(provider, self.db, self.current_artist_id, target)
        self._track_worker(w)
        w.finished_ok.connect(self._on_header_follow_ok)
        w.failed.connect(self._on_header_follow_failed)
        w.start()

    def _on_header_follow_ok(self, artist_id: int, new_state: bool):
        self.artist_follow_btn.setEnabled(True)
        self._sync_follow_state(artist_id, new_state)

    def _on_header_follow_failed(self, err: str):
        self.artist_follow_btn.setEnabled(True)
        QMessageBox.critical(self, "关注操作失败", err)

    def _refresh_header_exclude_btn(self):
        if not self._current_artist_followed or not self.current_artist_id:
            self.artist_exclude_btn.setVisible(False)
            return
        self.artist_exclude_btn.setVisible(True)
        excluded = bool(self.db.is_artist_excluded_from_auto(self.current_artist_id))
        if excluded:
            self.artist_exclude_btn.setText("⊘ 已排除自动下载")
            self.artist_exclude_btn.setToolTip(
                "已将该画师排除在「自动下载全部关注画师」之外（不影响收藏下载与手动下载）。点击恢复自动下载。"
            )
            self.artist_exclude_btn.setStyleSheet(
                "QPushButton { background-color: #4a2511; color: #fdba74; border: 1px solid #f97316; "
                "border-radius: 13px; padding: 3px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #5f3117; }"
            )
        else:
            self.artist_exclude_btn.setText("排除自动下载")
            self.artist_exclude_btn.setToolTip(
                "点击将该画师排除在「自动下载全部关注画师」之外（不影响收藏下载与手动下载）。"
            )
            self.artist_exclude_btn.setStyleSheet(
                "QPushButton { background-color: #18202c; color: #94a3b8; border: 1px solid #334155; "
                "border-radius: 13px; padding: 3px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: #263142; color: #e2e8f0; }"
            )

    def _toggle_header_exclude(self):
        if not self.current_artist_id:
            return
        cur = bool(self.db.is_artist_excluded_from_auto(self.current_artist_id))
        target = not cur
        self.db.set_artist_excluded_from_auto(
            self.current_artist_id,
            target,
            name=self.current_artist_name or "",
        )
        self._refresh_header_exclude_btn()
        if target:
            self.status_changed.emit(
                f"已将画师 {self.current_artist_name or self.current_artist_id} 排除在「自动下载全部关注画师」之外（不影响收藏/手动下载）"
            )
        else:
            self.status_changed.emit(
                f"已恢复画师 {self.current_artist_name or self.current_artist_id} 参与「自动下载全部关注画师」"
            )

    def _toggle_download_artist_all(self):
        if self._artist_dl_worker is not None and self._artist_dl_worker.isRunning():
            self._artist_dl_worker.stop()
            self.artist_dl_all_btn.setEnabled(False)
            self.artist_dl_all_btn.setText("正在停止…")
            return
        provider = self.active_provider
        if not provider or not provider.is_logged_in or not self.current_artist_id:
            return
        include_r18 = bool(self.config.get("include_r18", True))
        self.artist_dl_all_btn.setText("停止下载…")
        w = DownloadArtistAllWorker(
            client=provider,
            db=self.db,
            config=self.config,
            artist_id=self.current_artist_id,
            artist_name=self.current_artist_name,
            include_r18=include_r18,
        )
        self._artist_dl_worker = w
        self._track_worker(w)
        w.progress.connect(self._on_artist_dl_progress)
        w.illust_saved.connect(lambda iid: self._on_single_dl_ok(iid, 1, 0))
        w.finished_summary.connect(self._on_artist_dl_finished)
        w.failed.connect(self._on_artist_dl_failed)
        w.start()
        self.progress_changed.emit(0, 1, f"正在扫描画师 {self.current_artist_name} 的全部作品…")

    def _on_artist_dl_progress(self, cur: int, total: int, msg: str):
        self.progress_changed.emit(cur, total, msg)
        if total > 0 and self._artist_dl_worker is not None and self._artist_dl_worker.isRunning():
            self.artist_dl_all_btn.setText(f"停止下载 ({cur}/{total})")

    def _on_artist_dl_finished(self, summary: dict):
        self.artist_dl_all_btn.setEnabled(True)
        self.artist_dl_all_btn.setText("⬇ 下载全部作品")
        status_txt = "已停止" if summary.get("stopped") else "完成"
        msg = (
            f"画师 {summary.get('artist_name', '')} 全部下载{status_txt}："
            f"扫描 {summary.get('total_works', 0)} 件 | 新下载 {summary.get('downloaded', 0)} 张 | "
            f"跳过 {summary.get('skipped', 0)} 张 | 无效 {summary.get('unavailable', 0)} 件 | "
            f"失败 {summary.get('errors', 0)} 件"
        )
        self.progress_changed.emit(0, 0, msg)
        self.status_changed.emit(msg)

    def _on_artist_dl_failed(self, err: str):
        self.artist_dl_all_btn.setEnabled(True)
        self.artist_dl_all_btn.setText("⬇ 下载全部作品")
        self.progress_changed.emit(0, 0, "画师作品下载失败")
        QMessageBox.critical(self, "下载画师全部作品失败", err)

    def _open_illust_folder(self, illust_id: int):
        local_row = self.db.get_illust_detail(int(illust_id))
        if not local_row or not local_row.get("images"):
            QMessageBox.information(self, "提示", "未在本地找到该作品的文件记录。")
            return
        target_path = None
        for im in local_row["images"]:
            fp = Path(im.get("file_path", ""))
            if fp.exists():
                target_path = fp
                break
        if target_path is None:
            QMessageBox.information(self, "提示", "本地图片文件不存在或已被移动。")
            return
        target = target_path.resolve()
        if sys.platform.startswith("win"):
            subprocess.Popen(f'explorer /select,"{target}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent)])

    def _relayout_cards(self):
        avail_w = max(240, self.scroll.viewport().width() - 24)
        self.grid_container.setUpdatesEnabled(False)
        try:
            if self.current_mode == "following_artists":
                widgets = self._ordered_artist_cards
                cell_w = 224
            else:
                widgets = self._ordered_cards
                cell_w = 234
            if not widgets:
                return
            cols = max(1, avail_w // cell_w)
            for idx, w in enumerate(widgets):
                try:
                    self.grid_layout.addWidget(w, idx // cols, idx % cols)
                except RuntimeError:
                    pass
        finally:
            self.grid_container.setUpdatesEnabled(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._ordered_cards or self._ordered_artist_cards:
            self._resize_timer.start()
