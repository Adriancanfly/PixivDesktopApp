import re
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ui import theme
from ui.artwork_label import ArtworkLabel, AvatarLabel
from ui.dialogs import error, info
from ui.liquid_glass import LiquidGlassPanel
from ui.music_icons import music_icon
from ui.online_viewer import OnlineImageViewerDialog
from providers.base import FeedMode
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


class ArtistCard(LiquidGlassPanel):
    clicked = Signal(int, str)

    def __init__(self, artist: dict, parent=None):
        super().__init__(
            parent, radius=18, tone="card", blur=14, hoverable=True, object_name="card"
        )
        self.artist_id = artist["artist_id"]
        self.artist_name = artist.get("name", "")
        self.setFixedSize(210, 96)
        self.setCursor(Qt.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 10, 10)
        row.setSpacing(10)

        self.avatar_lbl = QLabel("头像")
        self.avatar_lbl.setObjectName("avatarLarge")
        self.avatar_lbl.setFixedSize(64, 64)
        self.avatar_lbl.setAlignment(Qt.AlignCenter)
        row.addWidget(self.avatar_lbl)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        name_lbl = QLabel(self.artist_name)
        name_lbl.setProperty("role", "cardTitle")
        name_lbl.setText(name_lbl.fontMetrics().elidedText(self.artist_name, Qt.ElideRight, 114))
        name_lbl.setToolTip(self.artist_name)
        info_col.addWidget(name_lbl)

        id_lbl = QLabel(f"ID: {self.artist_id}")
        id_lbl.setProperty("badge", "id")
        info_col.addWidget(id_lbl)
        info_col.addStretch()
        row.addLayout(info_col, 1)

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


class OnlineIllustCard(LiquidGlassPanel):
    download_clicked = Signal(dict)
    artist_clicked = Signal(int, str)
    preview_clicked = Signal(dict)
    bookmark_clicked = Signal(dict)
    open_folder_clicked = Signal(int)

    THUMB_SIZE = 192
    CARD_WIDTH = 208
    CARD_HEIGHT = 268

    def __init__(
        self,
        illust: dict,
        already_saved: bool = False,
        cached_thumb: str = "",
        parent=None,
        provider=None,
        avatar_path: str = "",
        show_bookmark: bool = True,
    ):
        super().__init__(
            parent, radius=18, tone="card", blur=14, hoverable=True, object_name="card"
        )
        self.illust = illust
        self.illust_id = illust["illust_id"]
        self.artist_id = int(illust.get("artist_id", 0) or 0)
        self.is_bookmarked = bool(illust.get("is_bookmarked", False))
        self.already_saved = bool(already_saved)
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 9)
        layout.setSpacing(6)

        # Square cover thumbnail (non-square images are center-cropped).
        self.thumb_lbl = ArtworkLabel("加载缩略图…", radius=10)
        self.thumb_lbl.setFixedSize(self.THUMB_SIZE, self.THUMB_SIZE)
        self.thumb_lbl.setAlignment(Qt.AlignCenter)
        self.thumb_lbl.setCursor(Qt.PointingHandCursor)
        self.thumb_lbl.setToolTip("点击查看大图")
        self.thumb_lbl.setProperty("role", "hint")
        self.thumb_lbl.mousePressEvent = self._on_thumb_click
        if cached_thumb:
            self.set_thumbnail(cached_thumb)
        layout.addWidget(self.thumb_lbl)

        # Favorite heart floating on the bottom-right of the square artwork.
        self.heart_btn = QPushButton(self.thumb_lbl)
        self.heart_btn.setObjectName("cardHeartBtn")
        self.heart_btn.setFixedSize(28, 28)
        self.heart_btn.move(self.THUMB_SIZE - 28 - 7, self.THUMB_SIZE - 28 - 7)
        self.heart_btn.setCursor(Qt.PointingHandCursor)
        self.heart_btn.setToolTip("收藏 / 取消收藏")
        self.heart_btn.clicked.connect(lambda: self.bookmark_clicked.emit(self.illust))
        self._refresh_heart()
        self.heart_btn.setVisible(bool(show_bookmark))
        self.heart_btn.raise_()

        title = illust.get("title", "") or "无标题"
        self.title_lbl = QLabel(self)
        self.title_lbl.setObjectName("workCardTitle")
        self.title_lbl.setFixedHeight(20)
        self.title_lbl.setToolTip(title)
        self.title_lbl.setText(
            self.title_lbl.fontMetrics().elidedText(title, Qt.ElideRight, self.THUMB_SIZE - 2)
        )
        layout.addWidget(self.title_lbl)

        artist_name = illust.get("artist_name", "") or "未知画师"
        artist_row = QHBoxLayout()
        artist_row.setContentsMargins(0, 0, 0, 0)
        artist_row.setSpacing(7)
        self.avatar_lbl = AvatarLabel(artist_name, 22)
        if avatar_path:
            self.avatar_lbl.set_avatar(avatar_path)
        artist_row.addWidget(self.avatar_lbl)
        self.artist_btn = QPushButton(self)
        self.artist_btn.setObjectName("workCardArtist")
        self.artist_btn.setCursor(Qt.PointingHandCursor)
        self.artist_btn.setFlat(True)
        self.artist_btn.setToolTip(artist_name)
        self.artist_btn.setText(
            self.artist_btn.fontMetrics().elidedText(artist_name, Qt.ElideRight, 160)
        )
        self.artist_btn.clicked.connect(
            lambda: self.artist_clicked.emit(self.artist_id, artist_name)
        )
        artist_row.addWidget(self.artist_btn, 1)
        layout.addLayout(artist_row)
        layout.addStretch(1)

    def _on_thumb_click(self, event):
        if event.button() == Qt.LeftButton:
            self.preview_clicked.emit(self.illust)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.preview_clicked.emit(self.illust)
        super().mousePressEvent(event)

    def _refresh_heart(self):
        self.heart_btn.setText("♥" if self.is_bookmarked else "♡")
        theme.set_prop(self.heart_btn, "active", bool(self.is_bookmarked))

    def set_bookmarked(self, state: bool):
        self.is_bookmarked = state
        self.illust["is_bookmarked"] = state
        self._refresh_heart()

    def set_thumbnail(self, path: str):
        pm = QPixmap(path)
        if not pm.isNull():
            self.thumb_lbl.setCoverPixmapSize(pm, self.THUMB_SIZE, self.THUMB_SIZE)

    def set_avatar(self, path: str):
        if path:
            self.avatar_lbl.set_avatar(path)

    def mark_downloaded(self):
        self.already_saved = True
        self.thumb_lbl.setToolTip("点击查看大图 · 已下载")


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
        self.current_artist_account: str = ""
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
        self._card_avatar_worker: Optional[AvatarBatchWorker] = None
        self._bookmark_sync_worker: Optional[SyncOnlineBookmarksWorker] = None
        self._artist_dl_worker: Optional[DownloadArtistAllWorker] = None
        self.priority_enqueue_cb = None
        self._active_workers: List = []
        self._ordered_cards: List[OnlineIllustCard] = []
        self._ordered_artist_cards: List[ArtistCard] = []
        self._feed_pages: List[dict] = []
        self._page_index: int = 0
        self._page_busy: bool = False
        self._scroll_restore_token: int = 0
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(100)
        self._resize_timer.timeout.connect(self._relayout_cards)
        self._build_ui()

    @property
    def active_provider(self):
        return self.registry.get(self.current_source_id)

    @property
    def active_source(self) -> str:
        return self.current_source_id or "pixiv"

    def _provider_ready(self, provider) -> bool:
        """Whether the provider can load feeds / previews / downloads right now."""
        return bool(
            provider
            and (
                provider.is_logged_in
                or getattr(provider, "supports_anonymous_browse", False)
            )
        )

    def _apply_provider_modes(self, provider, reset_mode: bool = True):
        """Populate the mode / ranking selectors from the provider's declaration."""
        modes = list(provider.get_feed_modes()) if provider else [FeedMode("latest", "最新作品")]
        if not modes:
            modes = [FeedMode("latest", "最新作品")]
        ranks = list(provider.get_ranking_modes()) if provider else []

        self.mode_combo.blockSignals(True)
        self.mode_combo.clear()
        for mode in modes:
            self.mode_combo.addItem(mode.label, mode.id)
        self.mode_combo.blockSignals(False)

        self.rank_combo.blockSignals(True)
        self.rank_combo.clear()
        for rank in ranks:
            self.rank_combo.addItem(rank.label, rank.id)
        self.rank_combo.blockSignals(False)

        if reset_mode:
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(0)
            self.mode_combo.blockSignals(False)
            self.current_mode = modes[0].id
        self.rank_combo.setVisible(
            self.current_mode == "ranking" and self.rank_combo.count() > 0
        )

    def _track_worker(self, worker):
        self._active_workers.append(worker)
        worker.finished.connect(lambda w=worker: self._release_worker(w))

    def _release_worker(self, worker):
        if self._thumb_worker is worker:
            self._thumb_worker = None
        if self._avatar_worker is worker:
            self._avatar_worker = None
        if self._card_avatar_worker is worker:
            self._card_avatar_worker = None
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
        for attr in ("_thumb_worker", "_avatar_worker", "_card_avatar_worker"):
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
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # Single compact toolbar row: mode + rank + small search / tag buttons.
        toolbar_panel = LiquidGlassPanel(
            self, radius=20, tone="toolbar", blur=18, object_name="onlineToolbar"
        )
        nav_bar = QHBoxLayout(toolbar_panel)
        nav_bar.setContentsMargins(14, 10, 14, 10)
        nav_bar.setSpacing(8)

        self.back_btn = QPushButton("← 返回")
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
        self.mode_combo.setMinimumWidth(132)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        nav_bar.addWidget(self.mode_combo)

        self.rank_combo = QComboBox()
        self.rank_combo.setVisible(False)
        self.rank_combo.setMinimumWidth(92)
        self.rank_combo.currentIndexChanged.connect(lambda: self._auto_refresh_if_ready())
        nav_bar.addWidget(self.rank_combo)
        self._apply_provider_modes(self.active_provider, reset_mode=True)

        nav_bar.addStretch()

        # Compact pill buttons that open small floating glass popovers.
        self.search_toggle_btn = QPushButton("搜索")
        self.search_toggle_btn.setObjectName("pillToolBtn")
        self.search_toggle_btn.setCheckable(True)
        self.search_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.search_toggle_btn.setIcon(music_icon("search", "#EEF2FB"))
        self.search_toggle_btn.setIconSize(QSize(15, 15))
        self.search_toggle_btn.setToolTip("搜索标签、关键词或画师")
        self.search_toggle_btn.toggled.connect(self._toggle_search_popup)
        nav_bar.addWidget(self.search_toggle_btn)

        self.tag_picker_btn = QPushButton("标签")
        self.tag_picker_btn.setObjectName("pillToolBtn")
        self.tag_picker_btn.setCheckable(True)
        self.tag_picker_btn.setCursor(Qt.PointingHandCursor)
        self.tag_picker_btn.setIcon(music_icon("tag", "#EEF2FB"))
        self.tag_picker_btn.setIconSize(QSize(15, 15))
        self.tag_picker_btn.setToolTip("标签过滤与收藏常用标签")
        self.tag_picker_btn.toggled.connect(self._toggle_tag_panel)
        nav_bar.addWidget(self.tag_picker_btn)

        self.blacklist_btn = QPushButton("黑名单")
        self.blacklist_btn.setObjectName("pillToolBtn")
        self.blacklist_btn.setCursor(Qt.PointingHandCursor)
        self.blacklist_btn.setToolTip("站点标签黑名单：与网站同步并自动排除包含这些标签的作品")
        self.blacklist_btn.clicked.connect(self._open_blacklist_dialog)
        self.blacklist_btn.setVisible(False)
        nav_bar.addWidget(self.blacklist_btn)

        self.go_btn = QPushButton("刷新")
        self.go_btn.clicked.connect(lambda: self.load_feed(reset=True))
        nav_bar.addWidget(self.go_btn)
        root.addWidget(toolbar_panel)

        # ---- Floating search popover (hidden until the small button is clicked)
        self.search_popup = LiquidGlassPanel(
            self, radius=18, tone="panel", blur=18, object_name="onlinePopup"
        )
        self.search_popup.setFixedWidth(372)
        sp_layout = QHBoxLayout(self.search_popup)
        sp_layout.setContentsMargins(12, 10, 12, 10)
        sp_layout.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("searchField")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("搜索标签、关键词或画师…")
        self.search_edit.returnPressed.connect(self._do_search)
        sp_layout.addWidget(self.search_edit, 1)
        self.search_btn = QPushButton("搜索")
        self.search_btn.setObjectName("primaryBtn")
        self.search_btn.setProperty("size", "small")
        self.search_btn.setCursor(Qt.PointingHandCursor)
        self.search_btn.clicked.connect(self._do_search)
        sp_layout.addWidget(self.search_btn)
        self.search_popup.hide()

        # ---- Floating tag / filter popover (hidden until the small button is clicked)
        self.tag_panel = LiquidGlassPanel(
            self, radius=18, tone="panel", blur=18, object_name="onlinePopup"
        )
        self.tag_panel.setFixedWidth(444)
        self.tag_panel.setVisible(False)
        tp_layout = QVBoxLayout(self.tag_panel)
        tp_layout.setContentsMargins(14, 12, 14, 12)
        tp_layout.setSpacing(7)

        filter_head = QHBoxLayout()
        filter_head.setSpacing(6)
        filter_title = QLabel("标签过滤")
        filter_title.setProperty("role", "section")
        filter_head.addWidget(filter_title)
        filter_hint = QLabel("点击标签：1次包含 · 2次排除 · 3次取消")
        filter_hint.setProperty("role", "hint")
        filter_head.addWidget(filter_hint)
        filter_head.addStretch()
        self.clear_filter_btn = QPushButton("清除")
        self.clear_filter_btn.setProperty("size", "small")
        self.clear_filter_btn.setCursor(Qt.PointingHandCursor)
        self.clear_filter_btn.setVisible(False)
        self.clear_filter_btn.clicked.connect(self._clear_tag_filters)
        filter_head.addWidget(self.clear_filter_btn)
        tp_layout.addLayout(filter_head)

        filter_grid = QGridLayout()
        filter_grid.setHorizontalSpacing(6)
        filter_grid.setVerticalSpacing(6)
        inc_lbl = QLabel("包含")
        inc_lbl.setProperty("role", "accent")
        filter_grid.addWidget(inc_lbl, 0, 0)
        self.include_filter_edit = QLineEdit()
        self.include_filter_edit.setPlaceholderText("空格或逗号分隔，如：原创 少女")
        self.include_filter_edit.textChanged.connect(self._on_filter_text_changed)
        filter_grid.addWidget(self.include_filter_edit, 0, 1)
        exc_lbl = QLabel("排除")
        exc_lbl.setProperty("role", "danger")
        filter_grid.addWidget(exc_lbl, 1, 0)
        self.exclude_filter_edit = QLineEdit()
        self.exclude_filter_edit.setPlaceholderText("如：R-18 漫画")
        self.exclude_filter_edit.textChanged.connect(self._on_filter_text_changed)
        filter_grid.addWidget(self.exclude_filter_edit, 1, 1)
        filter_grid.setColumnStretch(1, 1)
        tp_layout.addLayout(filter_grid)

        divider = QFrame()
        divider.setObjectName("sideDivider")
        divider.setFixedHeight(1)
        tp_layout.addWidget(divider)

        tp_head = QHBoxLayout()
        tp_head.setSpacing(6)
        self.fav_sync_lbl = QLabel("收藏常用标签")
        self.fav_sync_lbl.setProperty("role", "muted")
        tp_head.addWidget(self.fav_sync_lbl, 1)
        self.sync_bm_btn = QPushButton("同步")
        self.sync_bm_btn.setProperty("size", "small")
        self.sync_bm_btn.setToolTip("增量抓取线上新增收藏的标签（遇到已缓存的作品即自动停止）")
        self.sync_bm_btn.clicked.connect(lambda: self._start_bookmark_sync(full=False))
        tp_head.addWidget(self.sync_bm_btn)
        self.more_tags_btn = QPushButton("更多")
        self.more_tags_btn.setProperty("size", "small")
        self.more_tags_btn.setCursor(Qt.PointingHandCursor)
        self.more_tags_btn.clicked.connect(self._toggle_more_fav_tags)
        tp_head.addWidget(self.more_tags_btn)
        tp_layout.addLayout(tp_head)

        tp_src = QHBoxLayout()
        tp_src.setSpacing(6)
        self.src_fav_btn = QPushButton("收藏常用")
        self.src_fav_btn.setCheckable(True)
        self.src_fav_btn.setChecked(True)
        self.src_fav_btn.setProperty("size", "small")
        self.src_fav_btn.clicked.connect(lambda: self._set_tag_source("fav"))
        tp_src.addWidget(self.src_fav_btn)
        self.src_artist_btn = QPushButton("画师标签")
        self.src_artist_btn.setCheckable(True)
        self.src_artist_btn.setVisible(False)
        self.src_artist_btn.setProperty("size", "small")
        self.src_artist_btn.clicked.connect(lambda: self._set_tag_source("artist"))
        tp_src.addWidget(self.src_artist_btn)
        tp_src.addStretch()
        self._refresh_tag_source_btns()
        tp_layout.addLayout(tp_src)

        self._fav_tags_host = QWidget()
        self.fav_tags_grid = QGridLayout(self._fav_tags_host)
        self.fav_tags_grid.setContentsMargins(0, 0, 0, 0)
        self.fav_tags_grid.setSpacing(6)
        self.fav_tags_grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.fav_tags_scroll = QScrollArea()
        self.fav_tags_scroll.setWidgetResizable(True)
        self.fav_tags_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.fav_tags_scroll.setWidget(self._fav_tags_host)
        self.fav_tags_scroll.setFixedHeight(162)
        self.fav_tags_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        tp_layout.addWidget(self.fav_tags_scroll)

        # Clicking anywhere outside (or pressing Esc) dismisses the popovers.
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        # Centered Artist Homepage Header Banner (shown only in 'artist' mode)
        self.artist_header = LiquidGlassPanel(
            self, radius=20, tone="hero", blur=18, object_name="onlineArtistHeader"
        )
        self.artist_header.setVisible(False)
        ah_outer = QHBoxLayout(self.artist_header)
        ah_outer.setContentsMargins(18, 12, 18, 12)
        ah_outer.addStretch()

        self.artist_avatar_lbl = QLabel("头像")
        self.artist_avatar_lbl.setObjectName("avatarSmall")
        self.artist_avatar_lbl.setFixedSize(56, 56)
        self.artist_avatar_lbl.setAlignment(Qt.AlignCenter)
        ah_outer.addWidget(self.artist_avatar_lbl)
        ah_outer.addSpacing(12)

        ah_info = QVBoxLayout()
        ah_info.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        self.artist_name_lbl = QLabel("")
        self.artist_name_lbl.setProperty("role", "title")
        name_row.addWidget(self.artist_name_lbl)

        self.artist_ext_btn = QPushButton("↗")
        self.artist_ext_btn.setObjectName("circleIconButton")
        self.artist_ext_btn.setProperty("variant", "blue")
        self.artist_ext_btn.setFixedSize(26, 26)
        self.artist_ext_btn.setCursor(Qt.PointingHandCursor)
        self.artist_ext_btn.setToolTip("在浏览器中打开画师主页")
        self.artist_ext_btn.clicked.connect(self._open_artist_in_browser)
        name_row.addWidget(self.artist_ext_btn)

        self.artist_follow_btn = QPushButton("+ 关注画师")
        self.artist_follow_btn.setCursor(Qt.PointingHandCursor)
        self.artist_follow_btn.setProperty("variant", "blue")
        self.artist_follow_btn.setProperty("active", False)
        self.artist_follow_btn.clicked.connect(self._toggle_header_follow)
        name_row.addWidget(self.artist_follow_btn)

        self.artist_exclude_btn = QPushButton("排除自动下载")
        self.artist_exclude_btn.setCursor(Qt.PointingHandCursor)
        self.artist_exclude_btn.setVisible(False)
        self.artist_exclude_btn.clicked.connect(self._toggle_header_exclude)
        name_row.addWidget(self.artist_exclude_btn)

        self.artist_blacklist_btn = QPushButton("加入黑名单")
        self.artist_blacklist_btn.setCursor(Qt.PointingHandCursor)
        self.artist_blacklist_btn.setVisible(False)
        self.artist_blacklist_btn.setToolTip(
            "将该画师加入标签黑名单（仅影响在线浏览，不影响自动下载）"
        )
        self.artist_blacklist_btn.clicked.connect(self._toggle_artist_blacklist)
        name_row.addWidget(self.artist_blacklist_btn)

        self.artist_dl_all_btn = QPushButton("⬇ 下载全部作品")
        self.artist_dl_all_btn.setCursor(Qt.PointingHandCursor)
        self.artist_dl_all_btn.setToolTip("手动下载该画师的全部静态作品（不受「排除自动下载」影响）")
        self.artist_dl_all_btn.setProperty("variant", "green")
        self.artist_dl_all_btn.clicked.connect(self._toggle_download_artist_all)
        name_row.addWidget(self.artist_dl_all_btn)
        ah_info.addLayout(name_row)

        self.artist_id_lbl = QLabel("")
        self.artist_id_lbl.setProperty("badge", "id")
        ah_info.addWidget(self.artist_id_lbl)
        ah_outer.addLayout(ah_info)
        ah_outer.addStretch()
        root.addWidget(self.artist_header)

        self.hint_label = QLabel("选择浏览模式或输入关键词开始探索。登录入口位于左侧账号菜单。")
        self.hint_label.setObjectName("pageHint")
        self.hint_label.setProperty("role", "muted")
        self.hint_label.setContentsMargins(4, 0, 4, 0)
        root.addWidget(self.hint_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.grid_container)
        self.grid_container.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        root.addWidget(self.scroll, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.prev_page_btn = QPushButton("← 上一页")
        self.prev_page_btn.setEnabled(False)
        self.prev_page_btn.clicked.connect(self._prev_page)
        bottom.addWidget(self.prev_page_btn)
        self.page_info_lbl = QLabel("第 1 页")
        self.page_info_lbl.setProperty("role", "muted")
        self.page_info_lbl.setContentsMargins(10, 0, 10, 0)
        self.page_info_lbl.setAlignment(Qt.AlignCenter)
        bottom.addWidget(self.page_info_lbl)
        self.next_page_btn = QPushButton("下一页 →")
        self.next_page_btn.setEnabled(False)
        self.next_page_btn.clicked.connect(self._next_page)
        bottom.addWidget(self.next_page_btn)
        bottom.addStretch()
        root.addLayout(bottom)

    def ensure_auto_loaded(self):
        """Auto-load the online feed the first time the user enters Online Browse."""
        if self._has_auto_loaded:
            return
        provider = self.active_provider
        if self._provider_ready(provider):
            self._has_auto_loaded = True
            self.load_feed(reset=True)
        elif provider:
            self.hint_label.setText(f"请先在左侧账号菜单登录 {provider.display_name}。")

    def _auto_refresh_if_ready(self):
        provider = self.active_provider
        if self._provider_ready(provider):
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
            btn.setProperty("variant", "blue")
            theme.set_prop(btn, "active", bool(active))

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

    def _tool_popup_button(self, btn, checked: bool):
        btn.blockSignals(True)
        btn.setChecked(checked)
        btn.blockSignals(False)

    def _close_popup(self, popup, btn):
        if popup.isVisible():
            popup.hide()
        if btn.isChecked():
            self._tool_popup_button(btn, False)

    def _close_all_popups(self):
        self._close_popup(self.search_popup, self.search_toggle_btn)
        self._close_popup(self.tag_panel, self.tag_picker_btn)

    def _position_popup(self, popup, anchor):
        popup.adjustSize()
        width, height = popup.width(), popup.height()
        bottom_left = anchor.mapTo(self, QPoint(0, anchor.height()))
        top_right = anchor.mapTo(self, QPoint(anchor.width(), 0))
        x = top_right.x() - width
        x = max(8, min(x, max(8, self.width() - width - 8)))
        y = bottom_left.y() + 6
        if y + height > self.height() - 8:
            above = top_right.y() - height - 6
            y = above if above >= 8 else max(8, self.height() - height - 8)
        popup.move(x, y)

    def _toggle_search_popup(self, checked: bool):
        if not checked:
            self.search_popup.hide()
            return
        self._close_popup(self.tag_panel, self.tag_picker_btn)
        self._position_popup(self.search_popup, self.search_toggle_btn)
        self.search_popup.show()
        self.search_popup.raise_()
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _toggle_tag_panel(self, checked: bool):
        if not checked:
            self.tag_panel.hide()
            self._refresh_tool_buttons()
            return
        self._close_popup(self.search_popup, self.search_toggle_btn)
        self._populate_fav_tags()
        self._position_popup(self.tag_panel, self.tag_picker_btn)
        self.tag_panel.show()
        self.tag_panel.raise_()
        if (
            self._tag_source == "fav"
            and self.active_provider is not None
            and getattr(self.active_provider, "supports_bookmark_tag_sync", False)
            and self.active_provider.is_logged_in
        ):
            stats = self.db.get_online_bookmark_stats(source=self.active_source)
            if stats["count"] == 0:
                self._start_bookmark_sync(full=False)
        self._refresh_tool_buttons()

    def _refresh_tool_buttons(self):
        inc = _split_tag_tokens(self.include_filter_edit.text())
        exc = _split_tag_tokens(self.exclude_filter_edit.text())
        count = len(inc) + len(exc)
        self.tag_picker_btn.setText(f"标签 {count}" if count else "标签")
        self.tag_picker_btn.setToolTip(
            f"已启用 {count} 个标签过滤 · 点击管理" if count else "标签过滤与收藏常用标签"
        )
        self.more_tags_btn.setText("收起" if self._show_all_fav_tags else "更多")

    def _refresh_blacklist_button(self):
        provider = self.active_provider
        supported = bool(
            provider and getattr(provider, "supports_tag_blacklist", False)
        )
        self.blacklist_btn.setVisible(supported)
        if not supported:
            return
        try:
            count = len(provider.get_blacklist_tags())
            enabled = bool(provider.is_blacklist_enabled())
        except Exception:
            count = 0
            enabled = True
        label = f"黑名单 {count}" if count else "黑名单"
        if not enabled:
            label += "（关）"
        self.blacklist_btn.setText(label)
        state_txt = "已启用" if enabled else "已关闭"
        self.blacklist_btn.setToolTip(
            f"标签黑名单当前{state_txt}：仅在线浏览过滤，不影响自动下载"
            "（点击打开设置/开关）"
        )
        self._refresh_artist_blacklist_btn()

    def _open_blacklist_dialog(self):
        provider = self.active_provider
        if not provider or not getattr(provider, "supports_tag_blacklist", False):
            return
        from ui.blacklist_dialog import BlacklistDialog
        dlg = BlacklistDialog(provider, self)
        dlg.saved.connect(self._on_blacklist_saved)
        dlg.exec()

    def _on_blacklist_saved(self, tags):
        self._refresh_blacklist_button()
        self.status_changed.emit(f"标签黑名单已更新（{len(tags)} 个标签）")
        if self._provider_ready(self.active_provider) and self.current_mode != "following_artists":
            self._has_auto_loaded = True
            self.load_feed(reset=True)

    def eventFilter(self, watched, event):
        et = event.type()
        if et == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            if self.search_popup.isVisible() or self.tag_panel.isVisible():
                self._close_all_popups()
                return True
        if et == QEvent.MouseButtonPress and (
            self.search_popup.isVisible() or self.tag_panel.isVisible()
        ):
            if isinstance(watched, QWidget):
                try:
                    gp = event.globalPosition().toPoint()
                    inside = False
                    for w in (
                        self.search_popup, self.tag_panel,
                        self.search_toggle_btn, self.tag_picker_btn,
                    ):
                        if w.isVisible() and w.rect().contains(w.mapFromGlobal(gp)):
                            inside = True
                            break
                    if not inside:
                        self._close_all_popups()
                except RuntimeError:
                    pass
        return super().eventFilter(watched, event)

    def _toggle_more_fav_tags(self):
        self._show_all_fav_tags = not self._show_all_fav_tags
        self.more_tags_btn.setText("收起" if self._show_all_fav_tags else "更多")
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
            self.fav_sync_lbl.setText(f"画师作品标签 · 已加载 {len(self.items)} 件")
            tags = self._get_artist_top_tags(limit=limit)
            empty_msg = "等待画师作品加载后统计标签…"
            tip_prefix = "该画师已加载作品中有"
        else:
            stats = self.db.get_online_bookmark_stats(source=self.active_source)
            last = stats["last_synced_at"][:16].replace("T", " ") if stats["last_synced_at"] else "未同步"
            self.fav_sync_lbl.setText(f"收藏缓存 {stats['count']} 件 · {last}")
            tags = self.db.get_online_bookmarked_top_tags(limit=limit, source=self.active_source)
            empty_msg = "暂无收藏标签，点击「同步」建立缓存。"
            tip_prefix = "线上已同步收藏中共有"

        self._refresh_tool_buttons()

        if not tags:
            empty = QLabel(empty_msg)
            empty.setProperty("role", "hint")
            self.fav_tags_grid.addWidget(empty, 0, 0)
            return

        cols = 2
        for idx, t in enumerate(tags):
            name = t["name"]
            trans = t.get("translated_name") or ""
            base_lbl = f"#{name}" + (f" ({trans})" if trans else "") + f" · {t['cnt']}"
            chip = QPushButton()
            chip.setObjectName("tagChip")
            chip.setCursor(Qt.PointingHandCursor)
            chip.setFixedWidth(190)
            if name in inc_set:
                full_text = f"[+] {base_lbl}"
                chip.setProperty("filter", "include")
            elif name in exc_set:
                full_text = f"[-] {base_lbl}"
                chip.setProperty("filter", "exclude")
            else:
                full_text = base_lbl
                chip.setProperty("filter", "neutral")
            chip.setText(chip.fontMetrics().elidedText(full_text, Qt.ElideRight, 164))
            chip.setToolTip(
                f"{full_text}\n{tip_prefix} {t['cnt']} 件包含此标签（点击：1次包含 / 2次排除 / 3次取消）"
            )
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
        self._refresh_tool_buttons()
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
        self._render_page_cards(reset_scroll=False)

    def _update_pagination_controls(self):
        self.page_info_lbl.setText(f"第 {self._page_index + 1} 页")
        self.prev_page_btn.setEnabled(self._page_index > 0 and not self._page_busy)
        has_cached_next = (self._page_index + 1) < len(self._feed_pages)
        page = self._feed_pages[self._page_index] if 0 <= self._page_index < len(self._feed_pages) else {}
        can_fetch_next = bool(page.get("next_cursor"))
        self.next_page_btn.setEnabled((has_cached_next or can_fetch_next) and not self._page_busy)
        self.go_btn.setEnabled(not self._page_busy)

    def _show_empty_grid(self, text: str):
        self.grid_layout.setAlignment(Qt.AlignCenter)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.setSpacing(10)
        icon = QLabel()
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(music_icon("explore", "#c8cddc").pixmap(36, 36))
        empty_layout.addWidget(icon)
        title = QLabel(text)
        title.setAlignment(Qt.AlignCenter)
        title.setProperty("role", "emptyTitle")
        empty_layout.addWidget(title)
        hint = QLabel("可以切换浏览模式、翻页或调整标签过滤。")
        hint.setAlignment(Qt.AlignCenter)
        hint.setProperty("role", "emptyHint")
        empty_layout.addWidget(hint)
        self.grid_layout.addWidget(empty, 0, 0)

    def _schedule_scroll_restore(self, value: int):
        self._scroll_restore_token += 1
        token = self._scroll_restore_token
        target = max(0, int(value or 0))

        def _apply(attempt: int = 0):
            if token != self._scroll_restore_token:
                return
            try:
                bar = self.scroll.verticalScrollBar()
                maximum = bar.maximum()
                if target <= 0:
                    bar.setValue(0)
                    return
                if maximum >= target or attempt >= 20:
                    bar.setValue(min(target, maximum))
                    return
                if maximum > 0:
                    bar.setValue(maximum)
                # The grid layout may not have reported its final height yet;
                # retry on the next event-loop turn until the target is reachable.
                QTimer.singleShot(0, lambda a=attempt + 1: _apply(a))
            except RuntimeError:
                pass

        QTimer.singleShot(0, _apply)

    def _render_page_cards(
        self, reset_scroll: bool = False, scroll_value: Optional[int] = None
    ):
        provider = self.active_provider
        self._refresh_blacklist_button()
        inc_tokens = _split_tag_tokens(self.include_filter_edit.text())
        exc_tokens = _split_tag_tokens(self.exclude_filter_edit.text())
        filtered = [it for it in self.items if self._matches_tag_filter(it, inc_tokens, exc_tokens)]
        scroll_val = 0 if reset_scroll else self.scroll.verticalScrollBar().value()
        self._stop_media_workers()
        self._clear_grid()
        self._update_pagination_controls()

        prefix = ""
        if self.current_mode == "artist" and self.current_artist_name:
            prefix = f"画师：{self.current_artist_name} · "
        elif self.current_mode == "search":
            prefix = f"搜索「{self.search_edit.text().strip()}」· "
        page_no = self._page_index + 1
        if inc_tokens or exc_tokens:
            self.hint_label.setText(
                f"{prefix}第 {page_no} 页 · 本页 {len(self.items)} 件，过滤后显示 {len(filtered)} 件（点击图片查看大图）"
            )
        else:
            self.hint_label.setText(
                f"{prefix}第 {page_no} 页 · 本页 {len(filtered)} 件在线作品（点击图片查看大图）"
            )

        if not filtered:
            self._show_empty_grid("本页没有符合条件的在线作品")
            return

        self.grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 222)
        bookmark_ids = set()
        if provider is not None and getattr(provider, "supports_bookmarks", False):
            try:
                bookmark_ids = self.db.get_online_bookmark_ids(source=self.active_source)
            except Exception:
                bookmark_ids = set()
        need_thumbs = []
        need_avatars = {}
        for idx, il in enumerate(filtered):
            iid = il["illust_id"]
            if int(iid) in bookmark_ids:
                il["is_bookmarked"] = True
            already = self.db.has_image(iid, 0, source=self.active_source) is not None
            cached = provider.get_cached_thumb_path(iid) if provider else None
            aid = int(il.get("artist_id", 0) or 0)
            avatar_path = None
            if provider and aid:
                try:
                    avatar_path = provider.get_cached_avatar_path(aid)
                except Exception:
                    avatar_path = None
            card = OnlineIllustCard(
                il,
                already_saved=already,
                cached_thumb=str(cached) if cached else "",
                provider=provider,
                avatar_path=str(avatar_path) if avatar_path else "",
                show_bookmark=bool(provider and getattr(provider, "supports_bookmarks", False)),
            )
            card.artist_clicked.connect(self.load_artist)
            card.preview_clicked.connect(self._open_preview)
            card.bookmark_clicked.connect(self._toggle_card_bookmark)
            self.cards[iid] = card
            self._ordered_cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)
            if not cached:
                need_thumbs.append(il)
            if aid and not avatar_path and aid not in need_avatars:
                need_avatars[aid] = il.get("artist_avatar_url") or ""

        gen = self._feed_gen
        if need_thumbs and provider:
            thumb_workers = max(
                1, int(getattr(provider, "thumbnail_concurrency", 6) or 6)
            )
            tworker = ThumbBatchWorker(
                provider, need_thumbs, max_workers=thumb_workers
            )
            self._thumb_worker = tworker
            self._track_worker(tworker)
            tworker.thumb_ready.connect(lambda iid, path, g=gen: self._on_thumb_ready(g, iid, path))
            tworker.start()
        if need_avatars and provider:
            artists = [{"artist_id": aid, "avatar_url": url} for aid, url in need_avatars.items()]
            aworker = AvatarBatchWorker(provider, artists, max_workers=4)
            self._card_avatar_worker = aworker
            self._track_worker(aworker)
            aworker.avatar_ready.connect(
                lambda aid, path, g=gen: self._on_card_avatar_ready(g, aid, path)
            )
            aworker.start()
        if scroll_value is not None:
            self._schedule_scroll_restore(scroll_value)
        elif reset_scroll:
            self._schedule_scroll_restore(0)
        elif scroll_val > 0:
            self._schedule_scroll_restore(scroll_val)

    def _on_card_avatar_ready(self, gen: int, artist_id: int, path: str):
        if gen != self._feed_gen:
            return
        for card in list(self.cards.values()):
            try:
                if card.artist_id == artist_id:
                    card.set_avatar(path)
            except RuntimeError:
                pass

    def _render_artists_page(
        self, reset_scroll: bool = False, scroll_value: Optional[int] = None
    ):
        provider = self.active_provider
        scroll_val = 0 if reset_scroll else self.scroll.verticalScrollBar().value()
        self._stop_media_workers()
        self._clear_grid()
        self._update_pagination_controls()
        artists = list(self.artists)
        page_no = self._page_index + 1
        self.hint_label.setText(
            f"第 {page_no} 页 · 本页 {len(artists)} 位关注画师（点击卡片查看其作品）"
        )
        if not artists:
            self._show_empty_grid("本页没有关注画师")
            return
        self.grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 224)
        need_avatars = []
        for idx, a in enumerate(artists):
            card = ArtistCard(a)
            card.clicked.connect(self.load_artist)
            cached = provider.get_cached_avatar_path(a["artist_id"]) if provider else None
            if cached:
                card.set_avatar(str(cached))
            else:
                need_avatars.append({"artist_id": a["artist_id"], "avatar_url": a.get("avatar_url") or ""})
            self.artist_cards[a["artist_id"]] = card
            self._ordered_artist_cards.append(card)
            self.grid_layout.addWidget(card, idx // cols, idx % cols)
        if need_avatars and provider:
            gen = self._feed_gen
            aw = AvatarBatchWorker(provider, need_avatars, max_workers=6)
            self._avatar_worker = aw
            self._track_worker(aw)
            aw.avatar_ready.connect(lambda aid, path, g=gen: self._on_avatar_ready(g, aid, path))
            aw.start()
        if scroll_value is not None:
            self._schedule_scroll_restore(scroll_value)
        elif reset_scroll:
            self._schedule_scroll_restore(0)
        elif scroll_val > 0:
            self._schedule_scroll_restore(scroll_val)

    def _update_artist_header(self, fallback_avatar_url: str = ""):
        provider = self.active_provider
        self._refresh_blacklist_button()
        is_artist = self.current_mode == "artist" and bool(self.current_artist_id)
        self.artist_header.setVisible(is_artist)
        allow_filters = self.current_mode != "following_artists"
        self.tag_picker_btn.setVisible(allow_filters)
        if not allow_filters:
            self._close_popup(self.tag_panel, self.tag_picker_btn)
        self.sync_bm_btn.setVisible(
            bool(provider and getattr(provider, "supports_bookmark_tag_sync", False))
        )
        self.artist_follow_btn.setVisible(
            bool(provider and getattr(provider, "supports_follow", False))
        )
        self.artist_dl_all_btn.setVisible(
            bool(provider and getattr(provider, "supports_auto_download", False))
        )
        self.artist_blacklist_btn.setVisible(
            bool(
                is_artist
                and provider
                and getattr(provider, "supports_tag_blacklist", False)
            )
        )
        if not is_artist:
            self._artist_follow_hint = None
            self.artist_exclude_btn.setVisible(False)
            return
        self._refresh_artist_blacklist_btn()
        self.artist_name_lbl.setText(self.current_artist_name or f"画师 {self.current_artist_id}")
        self.artist_id_lbl.setText(f"ID: {self.current_artist_id}")
        hint = getattr(self, "_artist_follow_hint", None)
        if hint is not None and hint[0] == self.current_artist_id:
            self._current_artist_followed = bool(hint[1])
        else:
            self._current_artist_followed = bool(
                self.db.is_artist_followed(self.current_artist_id, source=self.active_source)
            )
        self._refresh_header_follow_btn()
        self.artist_avatar_lbl.clear()
        self.artist_avatar_lbl.setText("头像")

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
        view_state = {
            "feed_pages": list(self._feed_pages),
            "items": list(self.items),
            "artists": list(self.artists),
            "next_cursor": self.next_cursor,
            "page_index": int(self._page_index),
            "scroll": int(self.scroll.verticalScrollBar().value()),
            "include_filter": self.include_filter_edit.text(),
            "exclude_filter": self.exclude_filter_edit.text(),
        }
        self._nav_history.append(
            {
                "mode": self.current_mode,
                "artist_id": self.current_artist_id,
                "artist_name": self.current_artist_name,
                "artist_account": self.current_artist_account,
                "keyword": self.search_edit.text().strip(),
                "ranking_mode": self.rank_combo.currentData() or "",
                "view": view_state,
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
        self.current_artist_account = prev.get("artist_account", "")

        self._select_mode_combo(self.current_mode)
        if self.current_mode == "artist" and self.current_artist_id:
            state = self._guess_follow_state(self.current_artist_id)
            self._artist_follow_hint = (
                (self.current_artist_id, state) if state is not None else None
            )
        else:
            self._artist_follow_hint = None
        rank_data = prev.get("ranking_mode") or ""
        rank_idx = self.rank_combo.findData(rank_data)
        if rank_idx >= 0:
            self.rank_combo.blockSignals(True)
            self.rank_combo.setCurrentIndex(rank_idx)
            self.rank_combo.blockSignals(False)
        self.rank_combo.setVisible(
            self.current_mode == "ranking" and self.rank_combo.count() > 0
        )

        self.search_edit.setText(prev["keyword"])
        view = prev.get("view") if isinstance(prev.get("view"), dict) else None
        if view is not None:
            inc = view.get("include_filter")
            exc = view.get("exclude_filter")
            if inc is not None:
                self.include_filter_edit.blockSignals(True)
                self.include_filter_edit.setText(str(inc))
                self.include_filter_edit.blockSignals(False)
            if exc is not None:
                self.exclude_filter_edit.blockSignals(True)
                self.exclude_filter_edit.setText(str(exc))
                self.exclude_filter_edit.blockSignals(False)
        self._tag_source = "artist" if self.current_mode == "artist" else "fav"
        self._refresh_tag_source_btns()
        has_filter = bool(
            _split_tag_tokens(self.include_filter_edit.text())
            or _split_tag_tokens(self.exclude_filter_edit.text())
        )
        self.clear_filter_btn.setVisible(has_filter)
        self._refresh_tool_buttons()
        restore_view = bool(view is not None and view.get("feed_pages"))
        if restore_view:
            # Invalidate any in-flight workers from the page being left before
            # rebuilding widgets for the restored snapshot.
            self._feed_gen += 1
            self._stop_media_workers()
        self._update_artist_header()
        if restore_view:
            # Restore the cached pages in place so the previous page number and
            # scroll position are kept without hitting the network again.
            self._feed_pages = list(view.get("feed_pages") or [])
            self.items = list(view.get("items") or [])
            self.artists = list(view.get("artists") or [])
            self.next_cursor = view.get("next_cursor")
            page_index = int(view.get("page_index", 0) or 0)
            page_index = max(0, min(page_index, len(self._feed_pages) - 1))
            self._page_index = page_index
            self._page_busy = False
            self.go_btn.setEnabled(True)
            self._show_page(
                page_index, scroll_value=int(view.get("scroll", 0) or 0)
            )
        else:
            self.load_feed(reset=True)

    def _select_mode_combo(self, mode: str):
        """Sync the mode combo box with the active mode, including the search result mode."""
        self.mode_combo.blockSignals(True)
        idx = self.mode_combo.findData(mode)
        if idx < 0 and mode == "search":
            self.mode_combo.addItem("搜索结果", "search")
            idx = self.mode_combo.count() - 1
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.blockSignals(False)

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
        provider = self.active_provider
        self._feed_gen += 1
        self._has_auto_loaded = False
        self._nav_history.clear()
        self.back_btn.setVisible(False)
        self.current_artist_id = None
        self.current_artist_name = ""
        self.current_artist_account = ""
        self._artist_follow_hint = None
        self._apply_provider_modes(provider, reset_mode=True)
        self._stop_media_workers()
        self.items.clear()
        self.artists.clear()
        self.next_cursor = None
        self._feed_pages = []
        self._page_index = 0
        self._page_busy = False
        self._clear_grid()
        self._update_artist_header()
        if not self._provider_ready(provider):
            name = provider.display_name if provider else self.current_source_id
            self.hint_label.setText(f"请先在左侧账号菜单登录 {name}。")
            self.go_btn.setEnabled(True)
            self._update_pagination_controls()
        self._auto_refresh_if_ready()

    def _on_mode_changed(self):
        self._nav_history.clear()
        self.back_btn.setVisible(False)
        self.current_mode = self.mode_combo.currentData()
        if self.current_mode == "search" and not self.search_edit.text().strip():
            # Empty search mode selection falls back to the provider's default mode.
            default_mode = self.mode_combo.itemData(0) or "latest"
            self.current_mode = default_mode
            self._select_mode_combo(default_mode)
        self.current_artist_id = None
        self.current_artist_name = ""
        self.current_artist_account = ""
        self._artist_follow_hint = None
        self.rank_combo.setVisible(
            self.current_mode == "ranking" and self.rank_combo.count() > 0
        )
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
        self.current_artist_account = ""
        self._artist_follow_hint = None
        self._select_mode_combo("search")
        self.rank_combo.setVisible(False)
        self._update_artist_header()
        self._close_all_popups()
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

    def _guess_follow_state(self, artist_id):
        for it in self.items:
            if it.get("artist_id") == artist_id and "artist_is_followed" in it:
                return bool(it.get("artist_is_followed"))
        return None

    def _infer_artist_account(self, artist_id, artist_name: str = "") -> str:
        aid = int(artist_id or 0)
        for it in self.items:
            if int(it.get("artist_id", 0) or 0) == aid:
                acc = str(it.get("artist_account") or "").strip()
                if acc:
                    return acc
        for it in self.artists:
            if int(it.get("artist_id", 0) or 0) == aid:
                acc = str(it.get("account") or it.get("artist_account") or "").strip()
                if acc:
                    return acc
        for page in self._feed_pages:
            for it in page.get("items") or []:
                if int(it.get("artist_id", 0) or 0) == aid:
                    acc = str(it.get("artist_account") or "").strip()
                    if acc:
                        return acc
        name = (artist_name or "").strip()
        return name.lower().replace(" ", "_") if name else ""

    def _current_artist_tag(self) -> str:
        tag = (self.current_artist_account or "").strip().lower().replace(" ", "_")
        provider = self.active_provider
        if not tag and self.current_artist_id and provider is not None:
            resolver = getattr(provider, "resolve_artist_tag", None)
            if callable(resolver):
                try:
                    tag = (
                        resolver(self.current_artist_id, self.current_artist_name) or ""
                    ).strip().lower().replace(" ", "_")
                except Exception:
                    tag = ""
        if not tag and (self.current_artist_name or "").strip():
            tag = self.current_artist_name.strip().lower().replace(" ", "_")
        return tag

    def _refresh_artist_blacklist_btn(self):
        provider = self.active_provider
        if not hasattr(self, "artist_blacklist_btn"):
            return
        supported = bool(
            provider and getattr(provider, "supports_tag_blacklist", False)
        )
        is_artist = bool(self.current_mode == "artist" and self.current_artist_id)
        if not (supported and is_artist):
            self.artist_blacklist_btn.setVisible(False)
            return
        self.artist_blacklist_btn.setVisible(True)
        tag = self._current_artist_tag()
        blacklisted = False
        if tag and hasattr(provider, "is_tag_blacklisted"):
            try:
                blacklisted = bool(provider.is_tag_blacklisted(tag))
            except Exception:
                blacklisted = False
        if blacklisted:
            self.artist_blacklist_btn.setText("移出黑名单")
            self.artist_blacklist_btn.setToolTip(
                f"画师标签 #{tag} 已在黑名单中；点击移出"
                "（黑名单仅影响在线浏览，不影响自动下载）"
            )
            theme.set_prop(self.artist_blacklist_btn, "variant", "orange")
        else:
            self.artist_blacklist_btn.setText("加入黑名单")
            self.artist_blacklist_btn.setToolTip(
                f"将画师标签 #{tag or '未知'} 加入黑名单：在线浏览隐藏其作品"
                "（不影响自动下载）"
            )
            theme.set_prop(self.artist_blacklist_btn, "variant", "")

    def _toggle_artist_blacklist(self):
        provider = self.active_provider
        if (
            not provider
            or not getattr(provider, "supports_tag_blacklist", False)
            or not self.current_artist_id
        ):
            return
        tag = self._current_artist_tag()
        if not tag:
            info(self, "无法加入黑名单", "未能确定该画师的站点标签。")
            return
        try:
            blacklisted = any(
                str(t).strip().lower() == tag
                for t in (provider.get_blacklist_tags() or [])
            )
            if blacklisted:
                if hasattr(provider, "remove_blacklist_tag"):
                    provider.remove_blacklist_tag(tag)
                else:
                    provider.set_blacklist_tags(
                        [
                            t
                            for t in (provider.get_blacklist_tags() or [])
                            if str(t).strip().lower() != tag
                        ]
                    )
            else:
                if hasattr(provider, "add_blacklist_tag"):
                    provider.add_blacklist_tag(tag)
                else:
                    tags = list(provider.get_blacklist_tags() or [])
                    tags.append(tag)
                    provider.set_blacklist_tags(tags)
        except Exception as e:
            error(self, "黑名单操作失败", str(e))
            return
        self._refresh_blacklist_button()
        self._refresh_artist_blacklist_btn()
        enabled = True
        if hasattr(provider, "is_blacklist_enabled"):
            try:
                enabled = bool(provider.is_blacklist_enabled())
            except Exception:
                enabled = True
        name = self.current_artist_name or f"画师 {self.current_artist_id}"
        if blacklisted:
            self.status_changed.emit(f"已将画师 #{tag} 移出黑名单")
        else:
            suffix = "" if enabled else "（当前黑名单已关闭，开启后在线浏览才会过滤）"
            self.status_changed.emit(f"已将画师 {name}（#{tag}）加入黑名单{suffix}")

    def load_artist(self, artist_id: int, artist_name: str, artist_account: str = ""):
        if self.current_mode == "artist" and self.current_artist_id == artist_id:
            return
        self._push_history()
        self.current_mode = "artist"
        self.current_artist_id = artist_id
        self.current_artist_name = artist_name
        self.current_artist_account = (
            (artist_account or "").strip()
            or self._infer_artist_account(artist_id, artist_name)
        )
        # Reuse the follow state already present on feed works to avoid a wrong
        # "+ 关注画师" flash before the artist feed returns.
        state = self._guess_follow_state(artist_id)
        self._artist_follow_hint = (artist_id, state) if state is not None else None
        self.rank_combo.setVisible(False)
        self._tag_source = "artist"
        self._refresh_tag_source_btns()
        self._update_artist_header()
        self.hint_label.setText(f"正在浏览画师：{artist_name} (ID: {artist_id})")
        QTimer.singleShot(0, lambda: self.load_feed(reset=True))

    def load_feed(self, reset: bool = True):
        if not reset:
            # Kept for backwards compatibility: "load more" is now paging.
            self._next_page()
            return
        provider = self.active_provider
        if not self._provider_ready(provider):
            return
        self._feed_gen += 1
        self._stop_media_workers()
        self.items.clear()
        self.artists.clear()
        self.next_cursor = None
        self._feed_pages = []
        self._page_index = 0
        self._page_busy = True
        self._clear_grid()
        self._update_artist_header()
        self.go_btn.setEnabled(False)
        self._update_pagination_controls()
        if self.current_mode == "following_artists":
            self.hint_label.setText("正在加载已关注的画师列表…")
        else:
            self.hint_label.setText(f"正在从 {provider.display_name} 加载作品列表…")
        self._fetch_feed_page(self._feed_gen, 0, None)

    def _fetch_feed_page(self, gen: int, page_index: int, cursor: Optional[dict]):
        provider = self.active_provider
        if not self._provider_ready(provider):
            return
        if self.current_mode == "following_artists":
            worker = FollowingArtistsPageWorker(
                provider=provider,
                restrict="public",
                next_qs=cursor,
            )
            self._feed_worker = worker
            self._track_worker(worker)
            worker.finished_ok.connect(
                lambda arts, nc, g=gen, pi=page_index: self._on_artists_page_ok(g, pi, arts, nc)
            )
            worker.failed.connect(lambda err, g=gen: self._on_feed_failed(g, err))
            worker.start()
            return
        worker = OnlineFeedWorker(
            client=provider,
            mode=self.current_mode,
            keyword=self.search_edit.text().strip(),
            ranking_mode=self.rank_combo.currentData() or "",
            artist_id=self.current_artist_id,
            artist_name=self.current_artist_name,
            artist_account=self.current_artist_account,
            next_qs=cursor,
        )
        self._feed_worker = worker
        self._track_worker(worker)
        worker.finished_ok.connect(
            lambda illusts, next_c, g=gen, pi=page_index: self._on_feed_page_ok(g, pi, illusts, next_c)
        )
        worker.failed.connect(lambda err, g=gen: self._on_feed_failed(g, err))
        worker.start()

    def _show_page(self, page_index: int, scroll_value: Optional[int] = None):
        if page_index < 0 or page_index >= len(self._feed_pages):
            return
        self._page_index = page_index
        self._page_busy = False
        page = self._feed_pages[page_index]
        self.next_cursor = page.get("next_cursor")
        if self.current_mode == "following_artists":
            self.artists = list(page.get("artists") or [])
            self.items = []
            self._render_artists_page(reset_scroll=True, scroll_value=scroll_value)
        else:
            self.items = list(page.get("items") or [])
            self.artists = []
            self._render_page_cards(reset_scroll=True, scroll_value=scroll_value)

    def _prev_page(self):
        if self._page_busy or self._page_index <= 0:
            return
        self._show_page(self._page_index - 1)

    def _next_page(self):
        if self._page_busy:
            return
        next_index = self._page_index + 1
        if next_index < len(self._feed_pages):
            self._show_page(next_index)
            return
        if not (0 <= self._page_index < len(self._feed_pages)):
            return
        cursor = self._feed_pages[self._page_index].get("next_cursor")
        if not cursor:
            return
        self._page_busy = True
        self._update_pagination_controls()
        self.hint_label.setText(f"正在加载第 {next_index + 1} 页…")
        self._fetch_feed_page(self._feed_gen, next_index, cursor)

    def _on_artists_page_ok(self, gen: int, page_index: int, artists: list, next_cursor):
        if gen != self._feed_gen:
            return
        seen = set()
        unique = []
        for a in artists or []:
            aid = a.get("artist_id")
            if aid in seen:
                continue
            seen.add(aid)
            unique.append(a)
        page = {"artists": unique, "next_cursor": next_cursor}
        if page_index < len(self._feed_pages):
            self._feed_pages[page_index] = page
        else:
            self._feed_pages.append(page)
        self._show_page(page_index)

    def _on_avatar_ready(self, gen: int, artist_id: int, path: str):
        if gen != self._feed_gen:
            return
        card = self.artist_cards.get(artist_id)
        if card is not None:
            try:
                card.set_avatar(path)
            except RuntimeError:
                pass

    def _on_feed_page_ok(self, gen: int, page_index: int, illusts: list, next_cursor):
        if gen != self._feed_gen:
            return
        items = list(illusts or [])
        page = {"items": items, "next_cursor": next_cursor}
        if page_index < len(self._feed_pages):
            self._feed_pages[page_index] = page
        else:
            self._feed_pages.append(page)
        provider = self.active_provider
        if self.current_mode == "bookmarks" and items:
            for it in items:
                it["is_bookmarked"] = True
            self.db.upsert_online_bookmarks_batch(items, source=self.active_source)
        elif (
            items
            and provider is not None
            and getattr(provider, "feed_reports_bookmark_state", False)
            and getattr(provider, "is_logged_in", False)
        ):
            # Keep the local bookmark cache in sync with sites that return a
            # reliable per-work favorite flag in feed payloads.
            for it in items:
                iid = int(it.get("illust_id") or 0)
                if not iid:
                    continue
                if it.get("is_bookmarked"):
                    self.db.upsert_online_bookmark(
                        iid, it.get("tags") or [], source=self.active_source
                    )
                elif it.get("bookmark_state_known", True):
                    self.db.remove_online_bookmark(iid, source=self.active_source)
        # If we just entered artist mode and didn't have a cached avatar yet, grab it from the first work
        if self.current_mode == "artist" and items:
            first = items[0]
            if not self.current_artist_name and first.get("artist_name"):
                self.current_artist_name = first["artist_name"]
                self.artist_name_lbl.setText(self.current_artist_name)
            if not self.current_artist_account and first.get("artist_account"):
                self.current_artist_account = str(first["artist_account"]).strip()
                self._refresh_artist_blacklist_btn()
            if "artist_is_followed" in first:
                followed_now = bool(first.get("artist_is_followed"))
                self._current_artist_followed = followed_now
                self._artist_follow_hint = (self.current_artist_id, followed_now)
                self._refresh_header_follow_btn()
            if first.get("artist_avatar_url") and self.artist_avatar_lbl.pixmap() is None:
                self._update_artist_header(fallback_avatar_url=first["artist_avatar_url"])
        if self.current_mode == "artist":
            if self.tag_panel.isVisible():
                self._populate_fav_tags()
            else:
                self._refresh_tool_buttons()
        if self.tag_panel.isVisible():
            self._populate_fav_tags()
        self._show_page(page_index)

    def _on_feed_failed(self, gen: int, err: str):
        if gen != self._feed_gen:
            return
        self.go_btn.setEnabled(True)
        self._page_busy = False
        self._update_pagination_controls()
        self.hint_label.setText(f"加载失败：{err}")
        error(self, "在线浏览失败", err)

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
        if not self._provider_ready(provider):
            return
        already = self.db.has_image(illust["illust_id"], 0, source=self.active_source) is not None
        dlg = OnlineImageViewerDialog(illust, provider, self.db, self.config, already_saved=already, parent=self)
        dlg.bookmark_changed.connect(self._sync_bookmark_state)
        dlg.follow_changed.connect(self._sync_follow_state)
        dlg.blacklist_changed.connect(self._on_blacklist_saved)
        dlg.illust_downloaded.connect(lambda iid: self._on_single_dl_ok(iid, 1, 0))
        dlg.artist_requested.connect(self.load_artist)
        dlg.tag_clicked.connect(self._search_by_tag)
        dlg.exec()

    def _toggle_card_bookmark(self, illust: dict):
        provider = self.active_provider
        if not provider or not getattr(provider, "supports_bookmarks", False):
            return
        if not provider.is_logged_in:
            site_name = getattr(provider, "display_name", "当前站点") or "当前站点"
            info(self, "需要登录", f"请先登录 {site_name} 账号后再收藏。")
            return
        target = not bool(illust.get("is_bookmarked", False))
        w = BookmarkToggleWorker(provider, self.db, illust["illust_id"], target)
        self._track_worker(w)
        w.finished_ok.connect(self._sync_bookmark_state)
        w.failed.connect(lambda e: error(self, "收藏失败", e))
        w.start()

    def _sync_bookmark_state(self, illust_id: int, new_state: bool):
        card = self.cards.get(illust_id)
        if card is not None:
            try:
                card.set_bookmarked(new_state)
            except RuntimeError:
                pass
        matched = None
        candidates = list(self.items)
        for pg in self._feed_pages:
            candidates.extend(pg.get("items") or [])
        for entry in self._nav_history:
            view = entry.get("view") if isinstance(entry.get("view"), dict) else None
            if not view:
                continue
            candidates.extend(view.get("items") or [])
            for pg in view.get("feed_pages") or []:
                candidates.extend(pg.get("items") or [])
        for it in candidates:
            if it.get("illust_id") == illust_id:
                it["is_bookmarked"] = new_state
                if matched is None:
                    matched = it
        if new_state:
            tags = (matched or {}).get("tags") or []
            if not tags and card is not None:
                tags = card.illust.get("tags") or []
            self.db.upsert_online_bookmark(
                illust_id, tags, source=self.active_source
            )
            if matched is not None:
                self.bookmarked_illust.emit(matched)
        else:
            self.db.remove_online_bookmark(illust_id, source=self.active_source)
        if self.tag_panel.isVisible():
            self._populate_fav_tags()
        self.status_changed.emit(f"作品 #{illust_id} {'已收藏 ♥' if new_state else '已取消收藏'}")

    def _sync_follow_state(self, artist_id: int, new_state: bool):
        for it in self.items:
            if it.get("artist_id") == artist_id:
                it["artist_is_followed"] = new_state
        if self.current_mode == "artist" and self.current_artist_id == artist_id:
            self._current_artist_followed = new_state
            self._artist_follow_hint = (artist_id, new_state)
            self._refresh_header_follow_btn()
        self.status_changed.emit(f"画师 {artist_id} {'已关注' if new_state else '已取消关注'}")

    def _download_one(self, illust: dict):
        if callable(self.priority_enqueue_cb) and self.priority_enqueue_cb(illust):
            self.status_changed.emit(f"⚡ 作品 #{illust['illust_id']} 已插队到等待下载队列最前面，下一张立即下载")
            return
        provider = self.active_provider
        if not self._provider_ready(provider):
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
        error(self, "下载失败", err)

    def _start_bookmark_sync(self, full: bool = False):
        provider = self.active_provider
        if (
            not provider
            or not provider.is_logged_in
            or not getattr(provider, "supports_bookmark_tag_sync", False)
        ):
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
        if (
            self.current_mode != "following_artists"
            and self.items
            and not self._page_busy
        ):
            self._rerender_filtered_items()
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
        else:
            self.artist_follow_btn.setText("+ 关注画师")
            self.artist_follow_btn.setToolTip("点击关注该画师")
        self.artist_follow_btn.setProperty("variant", "blue")
        theme.set_prop(self.artist_follow_btn, "active", bool(self._current_artist_followed))
        self._refresh_header_exclude_btn()

    def _toggle_header_follow(self):
        provider = self.active_provider
        if (
            not provider
            or not getattr(provider, "supports_follow", False)
            or not self.current_artist_id
        ):
            return
        if getattr(provider, "follow_requires_login", True) and not provider.is_logged_in:
            info(self, "需要登录", "请先登录当前站点账号后再关注画师。")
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
        error(self, "关注操作失败", err)

    def _refresh_header_exclude_btn(self):
        provider = self.active_provider
        if (
            not self._current_artist_followed
            or not self.current_artist_id
            or not (provider and getattr(provider, "supports_auto_download", False))
        ):
            self.artist_exclude_btn.setVisible(False)
            return
        self.artist_exclude_btn.setVisible(True)
        excluded = bool(
            self.db.is_artist_excluded_from_auto(self.current_artist_id, source=self.active_source)
        )
        if excluded:
            self.artist_exclude_btn.setText("⊘ 已排除自动下载")
            self.artist_exclude_btn.setToolTip(
                "已将该画师排除在「自动下载全部关注画师」之外（不影响收藏下载与手动下载）。点击恢复自动下载。"
            )
        else:
            self.artist_exclude_btn.setText("排除自动下载")
            self.artist_exclude_btn.setToolTip(
                "点击将该画师排除在「自动下载全部关注画师」之外（不影响收藏下载与手动下载）。"
            )
        theme.set_prop(self.artist_exclude_btn, "variant", "orange" if excluded else "")

    def _toggle_header_exclude(self):
        if not self.current_artist_id:
            return
        cur = bool(
            self.db.is_artist_excluded_from_auto(self.current_artist_id, source=self.active_source)
        )
        target = not cur
        self.db.set_artist_excluded_from_auto(
            self.current_artist_id,
            target,
            name=self.current_artist_name or "",
            account=self.current_artist_account or "",
            source=self.active_source,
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
            artist_account=self.current_artist_account,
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
        error(self, "下载画师全部作品失败", err)

    def _open_illust_folder(self, illust_id: int):
        local_row = self.db.get_illust_detail(int(illust_id), source=self.active_source)
        if not local_row or not local_row.get("images"):
            info(self, "提示", "未在本地找到该作品的文件记录。")
            return
        target_path = None
        for im in local_row["images"]:
            fp = Path(im.get("file_path", ""))
            if fp.exists():
                target_path = fp
                break
        if target_path is None:
            info(self, "提示", "本地图片文件不存在或已被移动。")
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
                cell_w = 222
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

    def is_busy(self) -> bool:
        for w in list(self._active_workers) + [self._artist_dl_worker]:
            try:
                if w is not None and w.isRunning():
                    return True
            except RuntimeError:
                pass
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._ordered_cards or self._ordered_artist_cards:
            self._resize_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, "search_popup"):
            self._close_all_popups()
