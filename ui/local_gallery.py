from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Set

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

import config as _cfg
from ui import theme
from ui.artwork_label import ArtworkLabel, AvatarLabel
from ui.dialogs import ask, error, info, success
from ui.image_viewer import ImageViewerDialog
from ui.liquid_glass import LiquidGlassPanel
from ui.music_icons import music_icon
from workers import AvatarBatchWorker, BookmarkToggleWorker, UpdateTagsWorker



PAGE_SIZE = 60
MEMORY_CACHE_MAX = 300

ORIENT_BADGE = {
    "landscape": "横图",
    "portrait": "竖图",
    "square": "方图",
    "unknown": "未知",
}


class _ThumbSignals(QObject):
    loaded = Signal(int, str, int, QImage)  # gen_id, source, illust_id, QImage


class _LocalThumbTask(QRunnable):
    """Thread-safe background thumbnail decoder + disk cache generator."""

    def __init__(
        self, gen_id: int, illust_id: int, src_path: str, signals: _ThumbSignals,
        source: str = "pixiv",
    ):
        super().__init__()
        self.gen_id = gen_id
        self.illust_id = illust_id
        self.src_path = src_path
        self.signals = signals
        self.source = source or "pixiv"

    def run(self):
        src = Path(self.src_path)
        if not src.exists():
            return
        try:
            mtime = int(src.stat().st_mtime)
            cache_file = (
                _cfg.LOCAL_THUMB_CACHE_DIR
                / f"{self.source}_{self.illust_id}_{mtime}.jpg"
            )
            img = QImage()
            if cache_file.exists():
                img.load(str(cache_file))
            if img.isNull():
                # Decode & downscale off main thread
                full = QImage(str(src))
                if full.isNull():
                    return
                img = full.scaled(400, 356, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                # Save small cached thumbnail for instant future loads
                try:
                    img.save(str(cache_file), "JPG", 85)
                except Exception:
                    pass
            self.signals.loaded.emit(self.gen_id, self.source, self.illust_id, img)
        except Exception:
            return


class LocalIllustCard(LiquidGlassPanel):
    clicked = Signal(int)
    bookmark_clicked = Signal(int, bool)
    artist_clicked = Signal(int, str)

    THUMB_SIZE = 192
    CARD_WIDTH = 208
    CARD_HEIGHT = 268

    def __init__(
        self, illust: dict, cached_pixmap: Optional[QPixmap] = None, parent=None,
        show_bookmark: bool = True,
    ):
        super().__init__(
            parent, radius=18, tone="card", blur=14, hoverable=True, object_name="card"
        )
        self.illust_id = illust["illust_id"]
        self.source = str(illust.get("source") or "pixiv")
        self.artist_id = int(illust.get("artist_id", 0) or 0)
        self.artist_name = illust.get("artist_name", "") or "未知画师"
        self.is_bookmarked = bool(illust.get("is_bookmarked", 0))
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 9)
        layout.setSpacing(6)

        # Square cover thumbnail (non-square images are center-cropped).
        self.thumb_lbl = ArtworkLabel("加载中…", radius=10)
        self.thumb_lbl.setFixedSize(self.THUMB_SIZE, self.THUMB_SIZE)
        self.thumb_lbl.setAlignment(Qt.AlignCenter)
        self.thumb_lbl.setProperty("role", "hint")
        if cached_pixmap is not None and not cached_pixmap.isNull():
            self.set_pixmap(cached_pixmap)
        layout.addWidget(self.thumb_lbl)

        # Small source badge keeps the origin visible in the unified gallery.
        self.source_badge = QLabel(self.thumb_lbl)
        self.source_badge.setObjectName("sourceBadge")
        self.source_badge.setText(str(illust.get("_source_display_name") or self.source))
        self.source_badge.setProperty("role", "hint")
        self.source_badge.setStyleSheet(
            "QLabel#sourceBadge { background: rgba(0, 0, 0, 150); "
            "color: white; border-radius: 6px; padding: 2px 6px; }"
        )
        self.source_badge.adjustSize()
        self.source_badge.move(6, 6)
        self.source_badge.raise_()

        # Favorite heart floating on the bottom-right of the square artwork.
        self.heart_btn = QPushButton(self.thumb_lbl)
        self.heart_btn.setObjectName("cardHeartBtn")
        self.heart_btn.setFixedSize(28, 28)
        self.heart_btn.move(self.THUMB_SIZE - 28 - 7, self.THUMB_SIZE - 28 - 7)
        self.heart_btn.setCursor(Qt.PointingHandCursor)
        self.heart_btn.setToolTip("收藏 / 取消收藏")
        self.heart_btn.clicked.connect(
            lambda: self.bookmark_clicked.emit(self.illust_id, not self.is_bookmarked)
        )
        self._refresh_heart()
        self.heart_btn.setVisible(bool(show_bookmark))
        self.heart_btn.raise_()

        # Title (single line, elided).
        title = illust.get("title", "") or "无标题"
        self.title_lbl = QLabel(self)
        self.title_lbl.setObjectName("workCardTitle")
        self.title_lbl.setFixedHeight(20)
        self.title_lbl.setToolTip(title)
        self.title_lbl.setText(
            self.title_lbl.fontMetrics().elidedText(title, Qt.ElideRight, self.THUMB_SIZE - 2)
        )
        layout.addWidget(self.title_lbl)

        # Artist row: round avatar + clickable artist name.
        artist_row = QHBoxLayout()
        artist_row.setContentsMargins(0, 0, 0, 0)
        artist_row.setSpacing(7)
        self.avatar_lbl = AvatarLabel(self.artist_name, 22)
        artist_row.addWidget(self.avatar_lbl)
        self.artist_btn = QPushButton(self)
        self.artist_btn.setObjectName("workCardArtist")
        self.artist_btn.setCursor(Qt.PointingHandCursor)
        self.artist_btn.setFlat(True)
        self.artist_btn.setToolTip(self.artist_name)
        self.artist_btn.setText(
            self.artist_btn.fontMetrics().elidedText(self.artist_name, Qt.ElideRight, 160)
        )
        self.artist_btn.clicked.connect(
            lambda: self.artist_clicked.emit(self.artist_id, self.artist_name)
        )
        artist_row.addWidget(self.artist_btn, 1)
        layout.addLayout(artist_row)
        layout.addStretch(1)

    def _refresh_heart(self):
        self.heart_btn.setText("♥" if self.is_bookmarked else "♡")
        theme.set_prop(self.heart_btn, "active", bool(self.is_bookmarked))

    def set_bookmarked(self, state: bool):
        self.is_bookmarked = bool(state)
        self._refresh_heart()

    def set_avatar(self, path: str):
        if path:
            self.avatar_lbl.set_avatar(path)

    def set_pixmap(self, pm: QPixmap):
        self.thumb_lbl.setCoverPixmapSize(pm, self.THUMB_SIZE, self.THUMB_SIZE)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.illust_id)
        super().mousePressEvent(event)


class LocalGalleryWidget(QWidget):
    status_changed = Signal(str)
    progress_changed = Signal(int, int, str)
    open_artist_online = Signal(str, int, str)

    def __init__(self, db, registry, config, parent=None):
        super().__init__(parent)
        self.db = db
        self.registry = registry
        self._source_filter = str(config.get("local_source_filter", "all") or "all")
        self.config = config
        self.selected_tags: Set[str] = set()
        self.excluded_tags: Set[str] = set()
        self.current_results: List[dict] = []
        self.current_page: int = 0
        self._has_next_page: bool = False
        self.card_widgets: List[LocalIllustCard] = []
        self.cards_by_source_id: Dict[tuple[str, int], LocalIllustCard] = {}
        # Keep the old attribute as a compatibility alias for callers that only
        # inspect the current page; all internal lookups use composite keys.
        self.cards_by_id = self.cards_by_source_id
        self._mem_cache: "OrderedDict[tuple[str, int], QPixmap]" = OrderedDict()
        self._gen_id = 0
        self._tag_worker: Optional[UpdateTagsWorker] = None
        self._avatar_worker: Optional[AvatarBatchWorker] = None
        self._avatar_workers: List[AvatarBatchWorker] = []
        self._bookmark_workers: List[BookmarkToggleWorker] = []

        # Multithreaded thumbnail pool (uses up to 6 worker threads)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(min(6, max(2, QThreadPool.globalInstance().maxThreadCount())))
        self._thumb_signals = _ThumbSignals()
        self._thumb_signals.loaded.connect(self._on_thumb_loaded)

        # Debounce timer for smooth resize relayout
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(120)
        self._resize_timer.timeout.connect(self._relayout_cards)

        self._build_ui()
        self._apply_capabilities()
        self.refresh_all()

    def _selected_source(self):
        return None if self._source_filter == "all" else self._source_filter

    def _apply_capabilities(self):
        source = self._selected_source()
        provider = self.registry.get(source) if source else None
        providers = [provider] if provider else self.registry.list_all()
        supports_bookmarks = any(
            bool(p and getattr(p, "supports_bookmarks", False)) for p in providers
        )
        supports_tags = bool(
            provider
            and getattr(provider, "supports_tag_update", False)
            and getattr(provider, "is_logged_in", False)
        )
        self.bookmark_filter_btn.setVisible(supports_bookmarks)
        if not supports_bookmarks:
            self.bookmark_filter_btn.setChecked(False)
        self.update_tags_btn.setVisible(supports_tags)
        self.update_tags_btn.setEnabled(supports_tags)
        self.update_tags_btn.setToolTip("从当前站点重新拉取已下载作品的最新标签")

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        # Top toolbar inside a floating glass bar
        toolbar_panel = LiquidGlassPanel(
            self, radius=18, tone="toolbar", blur=18, object_name="toolbarPanel"
        )
        toolbar = QHBoxLayout(toolbar_panel)
        toolbar.setContentsMargins(12, 10, 12, 10)
        toolbar.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("searchField")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("搜索标题、画师、ID 或标签…")
        self.search_edit.returnPressed.connect(lambda: self.refresh_gallery(reset_page=True))
        toolbar.addWidget(self.search_edit, 2)

        self.source_combo = QComboBox()
        self.source_combo.setMinimumWidth(120)
        self.source_combo.addItem("来源：全部", "all")
        for provider in self.registry.list_all():
            self.source_combo.addItem(
                f"来源：{provider.display_name}", provider.source_id
            )
        source_index = self.source_combo.findData(self._source_filter)
        if source_index < 0:
            self._source_filter = "all"
            source_index = 0
        self.source_combo.setCurrentIndex(source_index)
        self.source_combo.currentIndexChanged.connect(self._on_source_filter_changed)
        toolbar.addWidget(self.source_combo)

        self.orient_combo = QComboBox()
        self.orient_combo.addItem("方向：全部", "all")
        self.orient_combo.addItem("横图", "landscape")
        self.orient_combo.addItem("竖图", "portrait")
        self.orient_combo.addItem("方图", "square")
        self.orient_combo.currentIndexChanged.connect(lambda: self.refresh_gallery(reset_page=True))
        toolbar.addWidget(self.orient_combo)

        self.artist_combo = QComboBox()
        self.artist_combo.setMinimumWidth(140)
        self.artist_combo.addItem("画师：全部", None)
        self.artist_combo.currentIndexChanged.connect(lambda: self.refresh_gallery(reset_page=True))
        toolbar.addWidget(self.artist_combo)

        self.bookmark_filter_btn = QPushButton("♥ 仅看收藏")
        self.bookmark_filter_btn.setCheckable(True)
        self.bookmark_filter_btn.setToolTip("只显示已收藏（小红心）的本地作品")
        self.bookmark_filter_btn.toggled.connect(self._on_bookmark_filter_toggled)
        toolbar.addWidget(self.bookmark_filter_btn)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("排序：最新下载", "downloaded_desc")
        self.sort_combo.addItem("发布时间（新→旧）", "date_desc")
        self.sort_combo.addItem("发布时间（旧→新）", "date_asc")
        self.sort_combo.addItem("收藏数（高→低）", "bookmark_desc")
        self.sort_combo.addItem("作品 ID（大→小）", "id_desc")
        self.sort_combo.currentIndexChanged.connect(lambda: self.refresh_gallery(reset_page=True))
        toolbar.addWidget(self.sort_combo)

        search_btn = QPushButton("筛选")
        search_btn.clicked.connect(lambda: self.refresh_gallery(reset_page=True))
        toolbar.addWidget(search_btn)

        self.update_tags_btn = QPushButton("更新标签")
        self.update_tags_btn.setObjectName("primaryBtn")
        self.update_tags_btn.setToolTip("从 Pixiv 重新拉取已下载作品的最新标签")
        self.update_tags_btn.clicked.connect(self.start_update_tags)
        toolbar.addWidget(self.update_tags_btn)

        root.addWidget(toolbar_panel)

        # Stats & active tag chips row
        self.info_row = QHBoxLayout()
        self.stats_label = QLabel("已下载 0 件作品")
        self.stats_label.setProperty("role", "muted")
        self.info_row.addWidget(self.stats_label)
        self.info_row.addSpacing(12)
        self.active_tags_label = QLabel("")
        self.active_tags_label.setProperty("role", "accent")
        self.info_row.addWidget(self.active_tags_label)
        self.info_row.addStretch()
        self.clear_tags_btn = QPushButton("清除标签筛选")
        self.clear_tags_btn.setVisible(False)
        self.clear_tags_btn.clicked.connect(self._clear_selected_tags)
        self.info_row.addWidget(self.clear_tags_btn)
        root.addLayout(self.info_row)

        # Splitter: Left tags panel + Right thumbnail grid
        splitter = QSplitter(Qt.Horizontal)

        tag_panel = LiquidGlassPanel(
            splitter, radius=20, tone="panel", blur=18, object_name="localTagPanel"
        )
        tag_panel.setFixedWidth(244)
        tag_layout = QVBoxLayout(tag_panel)
        tag_layout.setContentsMargins(14, 14, 14, 14)
        tag_layout.setSpacing(9)

        tag_header = QLabel("标签筛选")
        tag_header.setProperty("role", "section")
        tag_layout.addWidget(tag_header)

        tag_hint = QLabel("点击：1次包含 [+] · 2次排除 [-] · 3次取消")
        tag_hint.setWordWrap(True)
        tag_hint.setProperty("role", "hint")
        tag_layout.addWidget(tag_hint)

        self.tag_search_edit = QLineEdit()
        self.tag_search_edit.setPlaceholderText("搜索标签…")
        self.tag_search_edit.textChanged.connect(self.refresh_tags_list)
        tag_layout.addWidget(self.tag_search_edit)

        self.tag_list = QListWidget()
        self.tag_list.setObjectName("tagList")
        self.tag_list.setSelectionMode(QListWidget.NoSelection)
        self.tag_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tag_list.setTextElideMode(Qt.ElideRight)
        self.tag_list.itemClicked.connect(self._on_tag_item_clicked)
        tag_layout.addWidget(self.tag_list, 1)

        splitter.addWidget(tag_panel)

        # Right grid
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.grid_container)
        self.grid_container.setAutoFillBackground(False)
        self.scroll.viewport().setAutoFillBackground(False)
        right_layout.addWidget(self.scroll, 1)

        # Pagination bar
        page_bar = QHBoxLayout()
        page_bar.addStretch()
        self.prev_page_btn = QPushButton("← 上一页")
        self.prev_page_btn.clicked.connect(self._prev_page)
        self.page_info_lbl = QLabel("第 1 页")
        self.page_info_lbl.setProperty("role", "muted")
        self.page_info_lbl.setContentsMargins(10, 0, 10, 0)
        self.next_page_btn = QPushButton("下一页 →")
        self.next_page_btn.clicked.connect(self._next_page)
        page_bar.addWidget(self.prev_page_btn)
        page_bar.addWidget(self.page_info_lbl)
        page_bar.addWidget(self.next_page_btn)
        page_bar.addStretch()
        right_layout.addLayout(page_bar)

        splitter.addWidget(right_panel)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

    def refresh_all(self):
        self._apply_capabilities()
        self.refresh_artists()
        self.refresh_tags_list()
        self.refresh_gallery(reset_page=False)

    def _on_source_filter_changed(self, _index: int):
        self._source_filter = str(self.source_combo.currentData() or "all")
        self.config.set("local_source_filter", self._source_filter)
        self.current_page = 0
        self.selected_tags.clear()
        self.excluded_tags.clear()
        self._update_active_tags_label()
        self._apply_capabilities()
        self.refresh_all()

    def refresh_artists(self):
        current = self.artist_combo.currentData()
        self.artist_combo.blockSignals(True)
        self.artist_combo.clear()
        self.artist_combo.addItem("画师：全部", None)
        for a in self.db.get_unified_artists(source=self._selected_source()):
            self.artist_combo.addItem(f"{a['name']} ({a['count']})", a["canonical_key"])
            if current is not None and a["canonical_key"] == current:
                self.artist_combo.setCurrentIndex(self.artist_combo.count() - 1)
        self.artist_combo.blockSignals(False)

    def _format_tag_item(self, item: QListWidgetItem, name: str, trans: str, cnt: int):
        base = name + (f" ({trans})" if trans else "") + f"  [{cnt}]"
        if name in self.selected_tags:
            item.setText(f"[+] {base}")
            item.setForeground(QColor("#9BD4FF"))
            item.setBackground(QColor(10, 132, 255, 52))
        elif name in self.excluded_tags:
            item.setText(f"[-] {base}")
            item.setForeground(QColor("#FFA8A0"))
            item.setBackground(QColor(255, 69, 58, 44))
        else:
            item.setText(base)
            item.setForeground(QColor(theme.TEXT_SECONDARY))
            item.setBackground(QColor("transparent"))

    def refresh_tags_list(self):
        search = self.tag_search_edit.text().strip()
        tags = self.db.get_all_tags(
            search=search, limit=400, source=self._selected_source()
        )
        self.tag_list.clear()
        for t in tags:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, (t["name"], t.get("translated_name") or "", t["cnt"]))
            self._format_tag_item(item, t["name"], t.get("translated_name") or "", t["cnt"])
            self.tag_list.addItem(item)

    def _on_tag_item_clicked(self, item: QListWidgetItem):
        # 3-state cycle: neutral -> include ([+]) -> exclude ([-]) -> neutral
        name, trans, cnt = item.data(Qt.UserRole)
        if name in self.selected_tags:
            self.selected_tags.discard(name)
            self.excluded_tags.add(name)
        elif name in self.excluded_tags:
            self.excluded_tags.discard(name)
        else:
            self.selected_tags.add(name)
        self._format_tag_item(item, name, trans, cnt)
        self._update_active_tags_label()
        self.refresh_gallery(reset_page=True)

    def _clear_selected_tags(self):
        self.selected_tags.clear()
        self.excluded_tags.clear()
        self.refresh_tags_list()
        self._update_active_tags_label()
        self.refresh_gallery(reset_page=True)

    def _update_active_tags_label(self):
        parts = []
        if self.selected_tags:
            parts.append("包含：" + "、".join(f"#{t}" for t in sorted(self.selected_tags)))
        if self.excluded_tags:
            parts.append("排除：" + "、".join(f"-#{t}" for t in sorted(self.excluded_tags)))
        if parts:
            self.active_tags_label.setText("  |  ".join(parts))
            self.clear_tags_btn.setVisible(True)
        else:
            self.active_tags_label.setText("")
            self.clear_tags_btn.setVisible(False)

    def refresh_gallery(self, reset_page: bool = False):
        if reset_page:
            self.current_page = 0

        orientation = self.orient_combo.currentData() or "all"
        canonical_artist = self.artist_combo.currentData()
        sort_by = self.sort_combo.currentData() or "downloaded_desc"
        keyword = self.search_edit.text().strip()
        include_r18 = bool(self.config.get("show_r18", True))

        offset = self.current_page * PAGE_SIZE
        rows = self.db.query_illusts(
            selected_tags=list(self.selected_tags) if self.selected_tags else None,
            excluded_tags=list(self.excluded_tags) if self.excluded_tags else None,
            orientation=orientation,
            canonical_artist=canonical_artist,
            keyword=keyword,
            sort_by=sort_by,
            include_r18=include_r18,
            only_bookmarked=self.bookmark_filter_btn.isChecked(),
            limit=PAGE_SIZE + 1,
            offset=offset,
            source=self._selected_source(),
        )
        # Clamp to the last valid page if filters/downloads changed the total count.
        if not rows and self.current_page > 0:
            self.current_page -= 1
            self.refresh_gallery(reset_page=False)
            return
        self._has_next_page = len(rows) > PAGE_SIZE
        self.current_results = rows[:PAGE_SIZE]

        stats = self.db.get_stats(source=self._selected_source())
        self.stats_label.setText(
            f"本页 {len(self.current_results)} 件 | 本地总计 {stats['illusts']} 作品 / "
            f"{stats['images']} 张图片（横图 {stats['landscape']} · 竖图 {stats['portrait']} · 方图 {stats['square']}）"
        )
        self.prev_page_btn.setEnabled(self.current_page > 0)
        self.next_page_btn.setEnabled(self._has_next_page)
        self.page_info_lbl.setText(f"第 {self.current_page + 1} 页（每页 {PAGE_SIZE} 件）")
        self._render_grid()

    def _prev_page(self):
        if self.current_page > 0:
            self.current_page -= 1
            self.scroll.verticalScrollBar().setValue(0)
            self.refresh_gallery(reset_page=False)

    def _next_page(self):
        if self._has_next_page:
            self.current_page += 1
            self.scroll.verticalScrollBar().setValue(0)
            self.refresh_gallery(reset_page=False)

    def _render_grid(self):
        self._gen_id += 1
        current_gen = self._gen_id
        self._pool.clear()
        old_avatar_workers = list(self._avatar_workers)
        self._avatar_worker = None
        for old_avatar_worker in old_avatar_workers:
            try:
                old_avatar_worker.stop()
            except RuntimeError:
                pass

        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.card_widgets.clear()
        self.cards_by_source_id.clear()

        if not self.current_results:
            self.grid_layout.setAlignment(Qt.AlignCenter)
            empty = QWidget()
            empty_layout = QVBoxLayout(empty)
            empty_layout.setSpacing(10)
            icon = QLabel()
            icon.setAlignment(Qt.AlignCenter)
            icon.setPixmap(music_icon("library", "#c0c4d4").pixmap(36, 36))
            empty_layout.addWidget(icon)
            title = QLabel("暂无符合条件的作品")
            title.setAlignment(Qt.AlignCenter)
            title.setProperty("role", "emptyTitle")
            empty_layout.addWidget(title)
            hint = QLabel("调整筛选条件，或从在线探索中下载作品。")
            hint.setAlignment(Qt.AlignCenter)
            hint.setProperty("role", "emptyHint")
            empty_layout.addWidget(hint)
            self.grid_layout.addWidget(empty, 0, 0)
            return

        self.grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 222)
        need_avatars: Dict[tuple[str, int], str] = {}

        for idx, il in enumerate(self.current_results):
            iid = il["illust_id"]
            source = str(il.get("source") or "pixiv")
            key = (source, iid)
            provider = self.registry.get(source)
            il["_source_display_name"] = (
                getattr(provider, "display_name", "") or source
            )
            cached_pm = self._mem_cache.get(key)
            if cached_pm is not None:
                self._mem_cache.move_to_end(key)
            card = LocalIllustCard(
                il, cached_pixmap=cached_pm,
                show_bookmark=bool(
                    provider and getattr(provider, "supports_bookmarks", False)
                ),
            )
            card.clicked.connect(
                lambda _iid, src=source: self._open_viewer(src, _iid)
            )
            card.bookmark_clicked.connect(
                lambda _iid, state, src=source: self._toggle_local_bookmark(
                    src, _iid, state
                )
            )
            card.artist_clicked.connect(
                lambda aid, name, src=source: self.open_artist_online.emit(
                    src, aid, name
                )
            )
            aid = card.artist_id
            avatar_path = None
            if provider is not None and aid:
                try:
                    avatar_path = provider.get_cached_avatar_path(aid)
                except Exception:
                    avatar_path = None
            if avatar_path:
                card.set_avatar(str(avatar_path))
            elif provider is not None and aid and (source, aid) not in need_avatars:
                need_avatars[(source, aid)] = card.artist_name
            self.card_widgets.append(card)
            self.cards_by_source_id[key] = card
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

            if cached_pm is None and il.get("cover_path"):
                task = _LocalThumbTask(
                    current_gen, iid, il["cover_path"], self._thumb_signals,
                    source=il.get("source") or "pixiv",
                )
                self._pool.start(task)

        self._avatar_workers = []
        grouped_avatars: Dict[str, List[dict]] = {}
        for (source, artist_id), name in need_avatars.items():
            grouped_avatars.setdefault(source, []).append(
                {"artist_id": artist_id, "avatar_url": "", "name": name}
            )
        for source, artists in grouped_avatars.items():
            provider = self.registry.get(source)
            if provider is None:
                continue
            worker = AvatarBatchWorker(provider, artists, max_workers=4)
            self._avatar_workers.append(worker)
            worker.avatar_ready.connect(
                lambda aid, path, g=current_gen, src=source: self._on_avatar_loaded(
                    g, src, aid, path
                )
            )
            worker.start()
        self._avatar_worker = self._avatar_workers[0] if self._avatar_workers else None

    def _on_avatar_loaded(self, gen_id: int, source: str, artist_id: int, path: str):
        if gen_id != self._gen_id:
            return
        for card in self.card_widgets:
            try:
                if card.source == source and card.artist_id == artist_id:
                    card.set_avatar(path)
            except RuntimeError:
                pass

    def _toggle_local_bookmark(self, source: str, illust_id: int, target_state: bool):
        provider = self.registry.get(source)
        if provider is None or not getattr(provider, "supports_bookmarks", False):
            return
        if not getattr(provider, "is_logged_in", False):
            info(self, "需要登录", "请先登录当前站点后再同步收藏状态。")
            return
        worker = BookmarkToggleWorker(provider, self.db, illust_id, bool(target_state))
        self._bookmark_workers.append(worker)
        worker.finished_ok.connect(
            lambda iid, state, src=source: self._on_local_bookmark_ok(
                src, iid, state
            )
        )
        worker.failed.connect(lambda err: error(self, "收藏失败", err))
        worker.finished.connect(lambda w=worker: self._release_bookmark_worker(w))
        worker.start()

    def _on_local_bookmark_ok(self, source: str, illust_id: int, new_state: bool):
        card = self.cards_by_source_id.get((source, illust_id))
        if card is not None:
            try:
                card.set_bookmarked(new_state)
            except RuntimeError:
                pass
        for il in self.current_results:
            if il.get("source") == source and il.get("illust_id") == illust_id:
                il["is_bookmarked"] = 1 if new_state else 0
        if self.bookmark_filter_btn.isChecked():
            self.refresh_gallery(reset_page=False)
        self.status_changed.emit(f"作品 #{illust_id} {'已收藏 ♥' if new_state else '已取消收藏'}")

    def _release_bookmark_worker(self, worker):
        try:
            self._bookmark_workers.remove(worker)
        except ValueError:
            pass
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def _on_thumb_loaded(
        self, gen_id: int, source: str, illust_id: int, qimg: QImage
    ):
        if gen_id != self._gen_id:
            return
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        key = (source, illust_id)
        self._mem_cache[key] = pm
        self._mem_cache.move_to_end(key)
        while len(self._mem_cache) > MEMORY_CACHE_MAX:
            self._mem_cache.popitem(last=False)
        card = self.cards_by_source_id.get(key)
        if card is not None:
            card.set_pixmap(pm)

    def _relayout_cards(self):
        if not self.card_widgets:
            return
        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 222)
        for idx, card in enumerate(self.card_widgets):
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.card_widgets:
            self._resize_timer.start()

    def _open_viewer(self, source: str, illust_id: int):
        detail = self.db.get_illust_detail(illust_id, source=source)
        if not detail:
            return
        provider = self.registry.get(source)
        dlg = ImageViewerDialog(detail, provider, self.db, self)
        dlg.tags_updated.connect(lambda _id: self.refresh_all())
        dlg.bookmark_changed.connect(lambda _id, _st: self.refresh_gallery(reset_page=False))
        dlg.artist_requested.connect(
            lambda aid, name: self.open_artist_online.emit(source, aid, name)
        )
        dlg.tag_clicked.connect(self._search_tag_locally)
        dlg.exec()

    def start_update_tags(self):
        source = self._selected_source()
        provider = self.registry.get(source) if source else None
        if provider is None or not getattr(provider, "supports_tag_update", False):
            return
        if not getattr(provider, "is_logged_in", False):
            info(self, "需要登录", "请先登录当前站点后再更新标签。")
            return
        if self._tag_worker and self._tag_worker.isRunning():
            self._tag_worker.stop()
            self.update_tags_btn.setText("更新标签")
            return

        ids = self.db.get_all_illust_ids(source=source)
        if not ids:
            info(self, "提示", "本地还没有已下载的作品可更新标签。")
            return

        if not ask(
            self,
            "更新标签",
            f"确定从 {getattr(provider, 'display_name', source)} 重新拉取全部已下载作品（{len(ids)} 件）的最新标签吗？",
            ok_text="开始更新",
        ):
            return

        delay = float(self.config.get("request_delay_sec", 0.45))
        self.update_tags_btn.setText("停止更新")
        self._tag_worker = UpdateTagsWorker(
            provider, self.db, ids, delay=delay, source=source
        )
        self._tag_worker.progress.connect(
            lambda cur, tot, msg: self.progress_changed.emit(cur, tot, msg)
        )
        self._tag_worker.finished_summary.connect(self._on_update_done)
        self._tag_worker.failed.connect(self._on_update_failed)
        self._tag_worker.start()

    def _on_update_done(self, summary: dict):
        self.update_tags_btn.setText("更新标签")
        self.progress_changed.emit(0, 0, "标签更新完成")
        self.refresh_all()
        success(
            self,
            "更新标签完成",
            f"共检查：{summary['checked']} 件作品\n"
            f"标签有新增的作品：{summary['updated_works']} 件\n"
            f"新增标签总数：{summary['added_tags']} 个\n"
            f"失败：{summary['errors']} 件",
        )

    def is_busy(self) -> bool:
        worker = self._tag_worker
        if worker is not None and worker.isRunning():
            return True
        if any(worker.isRunning() for worker in self._avatar_workers):
            return True
        return self._pool.activeThreadCount() > 0

    def shutdown(self, timeout_ms: int = 2000):
        """Stop background tag update worker and thumbnail pool cleanly on exit."""
        worker = self._tag_worker
        if worker is not None and worker.isRunning():
            worker.stop()
            worker.wait(timeout_ms)
        if self._avatar_worker is not None and self._avatar_worker.isRunning():
            self._avatar_worker.stop()
            self._avatar_worker.wait(timeout_ms)
        for aw in list(self._avatar_workers):
            try:
                aw.stop()
                if aw.isRunning():
                    aw.wait(timeout_ms)
            except RuntimeError:
                pass
        for bw in list(self._bookmark_workers):
            try:
                if bw.isRunning():
                    bw.wait(timeout_ms)
            except RuntimeError:
                pass
        self._pool.clear()
        self._pool.waitForDone(timeout_ms)

    def _on_update_failed(self, err: str):
        self.update_tags_btn.setText("更新标签")
        self.progress_changed.emit(0, 0, "")
        error(self, "更新标签失败", err)

    def _search_tag_locally(self, tag_name: str):
        self.search_edit.setText(tag_name)
        self.refresh_gallery(reset_page=True)

    def _on_bookmark_filter_toggled(self, checked: bool):
        theme.set_prop(self.bookmark_filter_btn, "variant", "pink" if checked else "")
        self.refresh_gallery(reset_page=True)
