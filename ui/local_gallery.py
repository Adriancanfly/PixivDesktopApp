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
from ui.artwork_label import ArtworkLabel
from ui.dialogs import ask, error, info, success
from ui.image_viewer import ImageViewerDialog
from ui.liquid_glass import LiquidGlassPanel
from ui.music_icons import music_icon
from workers import UpdateTagsWorker



PAGE_SIZE = 60
MEMORY_CACHE_MAX = 300

ORIENT_BADGE = {
    "landscape": "横图",
    "portrait": "竖图",
    "square": "方图",
    "unknown": "未知",
}


class _ThumbSignals(QObject):
    loaded = Signal(int, int, QImage)  # gen_id, illust_id, QImage


class _LocalThumbTask(QRunnable):
    """Thread-safe background thumbnail decoder + disk cache generator."""

    def __init__(self, gen_id: int, illust_id: int, src_path: str, signals: _ThumbSignals):
        super().__init__()
        self.gen_id = gen_id
        self.illust_id = illust_id
        self.src_path = src_path
        self.signals = signals

    def run(self):
        src = Path(self.src_path)
        if not src.exists():
            return
        try:
            mtime = int(src.stat().st_mtime)
            cache_file = _cfg.LOCAL_THUMB_CACHE_DIR / f"{self.illust_id}_{mtime}.jpg"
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
            self.signals.loaded.emit(self.gen_id, self.illust_id, img)
        except Exception:
            return


class LocalIllustCard(LiquidGlassPanel):
    clicked = Signal(int)

    def __init__(self, illust: dict, cached_pixmap: Optional[QPixmap] = None, parent=None):
        super().__init__(
            parent, radius=18, tone="card", blur=14, hoverable=True, object_name="card"
        )
        self.illust_id = illust["illust_id"]
        self.setFixedSize(218, 286)
        self.setCursor(Qt.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Thumbnail placeholder (instant creation, image loaded asynchronously)
        self.thumb_lbl = ArtworkLabel("加载中…")
        self.thumb_lbl.setFixedSize(200, 178)
        self.thumb_lbl.setAlignment(Qt.AlignCenter)
        self.thumb_lbl.setProperty("role", "hint")
        if cached_pixmap is not None and not cached_pixmap.isNull():
            self.set_pixmap(cached_pixmap)
        layout.addWidget(self.thumb_lbl)

        # Badges row
        badge_row = QHBoxLayout()
        badge_row.setSpacing(5)
        orient_key = illust.get("orientation", "unknown")
        if orient_key not in ORIENT_BADGE:
            orient_key = "unknown"
        orient_lbl = QLabel(ORIENT_BADGE[orient_key])
        orient_lbl.setProperty("badge", orient_key)
        badge_row.addWidget(orient_lbl)

        page_count = int(illust.get("page_count", 1) or 1)
        if page_count > 1:
            p_lbl = QLabel(f"{page_count}P")
            p_lbl.setProperty("badge", "pages")
            badge_row.addWidget(p_lbl)

        if illust.get("x_restrict", 0) > 0:
            r_lbl = QLabel("R-18")
            r_lbl.setProperty("badge", "r18")
            badge_row.addWidget(r_lbl)

        if illust.get("is_bookmarked", 0):
            h_lbl = QLabel("♥")
            h_lbl.setProperty("badge", "heart")
            h_lbl.setToolTip("已收藏")
            badge_row.addWidget(h_lbl)

        badge_row.addStretch()
        id_lbl = QLabel(f"#{self.illust_id}")
        id_lbl.setProperty("badge", "id")
        badge_row.addWidget(id_lbl)
        layout.addLayout(badge_row)

        # Title
        title = illust.get("title", "") or "无标题"
        title_lbl = QLabel(title)
        title_lbl.setProperty("role", "cardTitle")
        title_lbl.setMaximumWidth(200)
        elided_title = title_lbl.fontMetrics().elidedText(title, Qt.ElideRight, 198)
        title_lbl.setText(elided_title)
        title_lbl.setToolTip(title)
        layout.addWidget(title_lbl)

        # Artist
        artist = illust.get("artist_name", "")
        artist_lbl = QLabel(artist)
        artist_lbl.setProperty("role", "hint")
        artist_lbl.setText(
            artist_lbl.fontMetrics().elidedText(artist, Qt.ElideRight, 198)
        )
        layout.addWidget(artist_lbl)

        # Tags preview
        tags = illust.get("tags") or []
        tag_str = " ".join(f"#{t['name']}" for t in tags[:4])
        if len(tags) > 4:
            tag_str += f" +{len(tags)-4}"
        tag_lbl = QLabel(tag_str or "无标签")
        tag_lbl.setProperty("role", "caption")
        tag_lbl.setText(
            tag_lbl.fontMetrics().elidedText(tag_lbl.text(), Qt.ElideRight, 198)
        )
        tag_lbl.setToolTip("、".join(t["name"] for t in tags))
        layout.addWidget(tag_lbl)

    def set_pixmap(self, pm: QPixmap):
        self.thumb_lbl.setPixmap(
            pm.scaled(200, 178, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.illust_id)
        super().mousePressEvent(event)


class LocalGalleryWidget(QWidget):
    status_changed = Signal(str)
    progress_changed = Signal(int, int, str)
    open_artist_online = Signal(int, str)

    def __init__(self, db, client, config, parent=None):
        super().__init__(parent)
        self.db = db
        self.client = client
        self.config = config
        self.selected_tags: Set[str] = set()
        self.excluded_tags: Set[str] = set()
        self.current_results: List[dict] = []
        self.current_page: int = 0
        self._has_next_page: bool = False
        self.card_widgets: List[LocalIllustCard] = []
        self.cards_by_id: Dict[int, LocalIllustCard] = {}
        self._mem_cache: "OrderedDict[int, QPixmap]" = OrderedDict()
        self._gen_id = 0
        self._tag_worker: Optional[UpdateTagsWorker] = None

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
        self.refresh_all()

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
        self.refresh_artists()
        self.refresh_tags_list()
        self.refresh_gallery(reset_page=False)

    def refresh_artists(self):
        current = self.artist_combo.currentData()
        self.artist_combo.blockSignals(True)
        self.artist_combo.clear()
        self.artist_combo.addItem("画师：全部", None)
        for a in self.db.get_all_artists():
            self.artist_combo.addItem(f"{a['name']} ({a['cnt']})", a["artist_id"])
            if current is not None and a["artist_id"] == current:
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
        tags = self.db.get_all_tags(search=search, limit=400)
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
        artist_id = self.artist_combo.currentData()
        sort_by = self.sort_combo.currentData() or "downloaded_desc"
        keyword = self.search_edit.text().strip()
        include_r18 = bool(self.config.get("show_r18", True))

        offset = self.current_page * PAGE_SIZE
        rows = self.db.query_illusts(
            selected_tags=list(self.selected_tags) if self.selected_tags else None,
            excluded_tags=list(self.excluded_tags) if self.excluded_tags else None,
            orientation=orientation,
            artist_id=artist_id,
            keyword=keyword,
            sort_by=sort_by,
            include_r18=include_r18,
            only_bookmarked=self.bookmark_filter_btn.isChecked(),
            limit=PAGE_SIZE + 1,
            offset=offset,
        )
        # Clamp to the last valid page if filters/downloads changed the total count.
        if not rows and self.current_page > 0:
            self.current_page -= 1
            self.refresh_gallery(reset_page=False)
            return
        self._has_next_page = len(rows) > PAGE_SIZE
        self.current_results = rows[:PAGE_SIZE]

        stats = self.db.get_stats()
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

        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.card_widgets.clear()
        self.cards_by_id.clear()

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
        cols = max(1, avail_w // 232)

        for idx, il in enumerate(self.current_results):
            iid = il["illust_id"]
            cached_pm = self._mem_cache.get(iid)
            if cached_pm is not None:
                self._mem_cache.move_to_end(iid)
            card = LocalIllustCard(il, cached_pixmap=cached_pm)
            card.clicked.connect(self._open_viewer)
            self.card_widgets.append(card)
            self.cards_by_id[iid] = card
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

            if cached_pm is None and il.get("cover_path"):
                task = _LocalThumbTask(current_gen, iid, il["cover_path"], self._thumb_signals)
                self._pool.start(task)

    def _on_thumb_loaded(self, gen_id: int, illust_id: int, qimg: QImage):
        if gen_id != self._gen_id:
            return
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._mem_cache[illust_id] = pm
        self._mem_cache.move_to_end(illust_id)
        while len(self._mem_cache) > MEMORY_CACHE_MAX:
            self._mem_cache.popitem(last=False)
        card = self.cards_by_id.get(illust_id)
        if card is not None:
            card.set_pixmap(pm)

    def _relayout_cards(self):
        if not self.card_widgets:
            return
        avail_w = max(240, self.scroll.viewport().width() - 24)
        cols = max(1, avail_w // 232)
        for idx, card in enumerate(self.card_widgets):
            self.grid_layout.addWidget(card, idx // cols, idx % cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.card_widgets:
            self._resize_timer.start()

    def _open_viewer(self, illust_id: int):
        detail = self.db.get_illust_detail(illust_id)
        if not detail:
            return
        dlg = ImageViewerDialog(detail, self.client, self.db, self)
        dlg.tags_updated.connect(lambda _id: self.refresh_all())
        dlg.bookmark_changed.connect(lambda _id, _st: self.refresh_gallery(reset_page=False))
        dlg.artist_requested.connect(lambda aid, name: self.open_artist_online.emit(aid, name))
        dlg.tag_clicked.connect(self._search_tag_locally)
        dlg.exec()

    def start_update_tags(self):
        if not self.client.is_logged_in:
            info(self, "需要登录", "请先点击左下角「登录 Pixiv」后再更新标签。")
            return
        if self._tag_worker and self._tag_worker.isRunning():
            self._tag_worker.stop()
            self.update_tags_btn.setText("更新标签")
            return

        ids = self.db.get_all_illust_ids()
        if not ids:
            info(self, "提示", "本地还没有已下载的作品可更新标签。")
            return

        if not ask(
            self,
            "更新标签",
            f"确定从 Pixiv 重新拉取全部已下载作品（{len(ids)} 件）的最新标签吗？",
            ok_text="开始更新",
        ):
            return

        delay = float(self.config.get("request_delay_sec", 0.45))
        self.update_tags_btn.setText("停止更新")
        self._tag_worker = UpdateTagsWorker(self.client, self.db, ids, delay=delay)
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
        return self._pool.activeThreadCount() > 0

    def shutdown(self, timeout_ms: int = 2000):
        """Stop background tag update worker and thumbnail pool cleanly on exit."""
        worker = self._tag_worker
        if worker is not None and worker.isRunning():
            worker.stop()
            worker.wait(timeout_ms)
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
