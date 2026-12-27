import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import List, Optional

from PIL import Image
from PySide6.QtCore import QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

import config as _cfg
from workers import BookmarkToggleWorker, FollowArtistWorker, SingleDownloadWorker


def _is_valid_image_file(path: Path) -> bool:
    """Verify local image exists, is non-empty, and can be fully decoded."""
    if not path.exists():
        return False
    try:
        if path.stat().st_size < 128:
            return False
        with Image.open(path) as im:
            im.load()
        return True
    except Exception:
        return False


def _to_fast_preview_url(original_url: str, fallback_large_url: str = "", page_index: int = 0) -> str:
    """Prefer Pixiv's fast compressed large/master1200 URL for previews (5-15x faster than raw PNG)."""
    if page_index == 0 and fallback_large_url:
        return fallback_large_url
    if "/img-original/" in original_url:
        # Convert .../img-original/img/.../123_p0.png -> .../img-master/img/.../123_p0_master1200.jpg
        stem = original_url.replace("/img-original/", "/img-master/", 1)
        dot = stem.rfind(".")
        if dot > 0:
            return stem[:dot] + "_master1200.jpg"
    return fallback_large_url or original_url


class CircularProgressRing(QWidget):
    """Sleek animated circular progress indicator with optional percentage text."""

    def __init__(self, size: int = 84, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._percent: Optional[int] = None  # None = indeterminate spinning arc
        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60fps
        self._timer.timeout.connect(self._tick)

    def start(self):
        self._percent = None
        if not self._timer.isActive():
            self._timer.start()
        self.show()

    def stop(self):
        self._timer.stop()
        self.hide()

    def set_percent(self, pct: int):
        self._percent = max(0, min(100, int(pct)))
        self.update()

    def _tick(self):
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        margin = 8
        rect = QRectF(margin, margin, self.width() - margin * 2, self.height() - margin * 2)

        # Background track ring
        track_pen = QPen(QColor("#243040"), 6)
        track_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(track_pen)
        painter.drawEllipse(rect)

        # Active arc
        arc_pen = QPen(QColor("#0096fa"), 6)
        arc_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(arc_pen)
        if self._percent is not None:
            span = -int(self._percent * 360 / 100 * 16)
            painter.drawArc(rect, 90 * 16, span)
            painter.setPen(QColor("#e6ecf5"))
            f = QFont()
            f.setPointSize(12)
            f.setBold(True)
            painter.setFont(f)
            painter.drawText(rect, Qt.AlignCenter, f"{self._percent}%")
        else:
            painter.drawArc(rect, (90 - self._angle) * 16, -95 * 16)


class _OnlinePreviewStreamWorker(QThread):
    progress = Signal(int, int, int)          # illust_id, page_idx, pct (-1 indeterminate)
    finished_ok = Signal(int, int, str, bool) # illust_id, page_idx, path, repaired_local
    failed = Signal(int, int, str)

    def __init__(
        self,
        provider,
        db,
        illust_id: int,
        page_index: int,
        preview_url: str,
        original_url: str,
        repair_local_path: Optional[str] = None,
    ):
        super().__init__()
        self.provider = provider
        self.db = db
        self.illust_id = illust_id
        self.page_index = page_index
        self.preview_url = preview_url
        self.original_url = original_url
        self.repair_local_path = repair_local_path

    def run(self):
        client = self.provider.client if hasattr(self.provider, "client") else self.provider

        def _prog(done, total):
            if total > 0:
                self.progress.emit(self.illust_id, self.page_index, int(done * 100 / total))
            else:
                self.progress.emit(self.illust_id, self.page_index, -1)

        # Case A: Repair missing/corrupted local original file in-place
        if self.repair_local_path and self.original_url:
            try:
                data = client.download_image_bytes(self.original_url, timeout=45, progress_cb=_prog)
                target = Path(self.repair_local_path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                try:
                    with Image.open(target) as im:
                        w, h = im.size
                except Exception:
                    w, h = 0, 0
                self.db.upsert_image(
                    self.illust_id,
                    self.page_index,
                    str(target),
                    self.original_url,
                    w,
                    h,
                    len(data),
                )
                self.finished_ok.emit(self.illust_id, self.page_index, str(target), True)
                return
            except Exception:
                # Fall through to fast preview URL if original repair temporarily failed
                pass

        # Case B: Fast preview cache (master1200 / large_url)
        ext = ".jpg"
        cache_path = _cfg.ONLINE_PREVIEW_CACHE_DIR / f"{self.illust_id}_p{self.page_index}_fast{ext}"
        if cache_path.exists() and _is_valid_image_file(cache_path):
            self.finished_ok.emit(self.illust_id, self.page_index, str(cache_path), False)
            return

        for url in (self.preview_url, self.original_url):
            if not url:
                continue
            try:
                data = client.download_image_bytes(url, timeout=30, progress_cb=_prog)
                cache_path.write_bytes(data)
                self.finished_ok.emit(self.illust_id, self.page_index, str(cache_path), False)
                return
            except Exception:
                continue

        self.failed.emit(self.illust_id, self.page_index, "图片加载失败，请检查网络或重试")


class OnlineImageViewerDialog(QDialog):
    bookmark_changed = Signal(int, bool)
    follow_changed = Signal(int, bool)
    illust_downloaded = Signal(int)
    artist_requested = Signal(int, str)
    tag_clicked = Signal(str)

    def __init__(self, illust: dict, provider, db, config, already_saved: bool = False, parent=None):
        super().__init__(parent)
        self.illust = dict(illust)
        self.provider = provider
        self.db = db
        self.config = config
        self.illust_id = illust["illust_id"]
        self.artist_id = illust["artist_id"]
        self.is_bookmarked = bool(illust.get("is_bookmarked", False))
        self.is_followed = bool(
            illust.get("artist_is_followed", False)
            or db.is_artist_followed(self.artist_id)
        )
        self.already_saved = already_saved

        urls = list(illust.get("original_urls") or [])
        if not urls and illust.get("large_url"):
            urls = [illust["large_url"]]
        if not urls and illust.get("thumb_url"):
            urls = [illust["thumb_url"]]
        self.original_urls: List[str] = urls
        self.large_url: str = illust.get("large_url") or ""
        self.page_idx = 0
        self._actual_size = False
        self._current_pixmap: Optional[QPixmap] = None
        self._active_workers: List = []

        self.setWindowTitle(f"在线预览 #{self.illust_id} - {illust.get('title', '')}")
        self.resize(1120, 760)
        self._build_ui()
        self._load_current_page()

        QShortcut(QKeySequence(Qt.Key_Left), self, self._prev_page)
        QShortcut(QKeySequence(Qt.Key_Right), self, self._next_page)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.close)

    def _track_worker(self, w):
        self._active_workers.append(w)
        w.finished.connect(lambda ww=w: self._release_worker(ww))

    def _release_worker(self, w):
        try:
            self._active_workers.remove(w)
        except ValueError:
            pass
        try:
            w.deleteLater()
        except RuntimeError:
            pass

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setSpacing(12)

        left = QVBoxLayout()

        # Stacked viewer: page 0 = image scroll, page 1 = animated circular progress overlay
        self.view_stack = QStackedLayout()
        view_host = QWidget()
        view_host.setStyleSheet("background-color: #0d1015; border-radius: 8px;")
        view_host.setLayout(self.view_stack)

        self.img_scroll = QScrollArea()
        self.img_scroll.setWidgetResizable(True)
        self.img_scroll.setAlignment(Qt.AlignCenter)
        self.img_label = QLabel()
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setStyleSheet("background-color: #0d1015; color: #94a3b8;")
        self.img_scroll.setWidget(self.img_label)

        # Loading overlay with circular animated progress ring
        loading_page = QWidget()
        loading_page.setStyleSheet("background-color: #0d1015;")
        lp_layout = QVBoxLayout(loading_page)
        lp_layout.setAlignment(Qt.AlignCenter)
        lp_layout.setSpacing(14)

        self.spinner = CircularProgressRing(size=86)
        lp_layout.addWidget(self.spinner, 0, Qt.AlignCenter)

        self.loading_text = QLabel("正在加载高清预览…")
        self.loading_text.setAlignment(Qt.AlignCenter)
        self.loading_text.setStyleSheet("color: #cbd5e1; font-size: 13px;")
        lp_layout.addWidget(self.loading_text)

        self.view_stack.addWidget(self.img_scroll)
        self.view_stack.addWidget(loading_page)
        left.addWidget(view_host, 1)

        nav_row = QHBoxLayout()
        self.prev_btn = QPushButton("← 上一张")
        self.prev_btn.clicked.connect(self._prev_page)
        self.page_label = QLabel("1 / 1")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.source_badge = QLabel("")
        self.source_badge.setStyleSheet("color: #64748b; font-size: 11px;")
        self.next_btn = QPushButton("下一张 →")
        self.next_btn.clicked.connect(self._next_page)
        self.zoom_btn = QPushButton("原始分辨率")
        self.zoom_btn.setCheckable(True)
        self.zoom_btn.setToolTip("显示原始分辨率（若原图大于屏幕则自动限制在屏幕内以完整显示）")
        self.zoom_btn.toggled.connect(self._toggle_actual_size)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.page_label, 1)
        nav_row.addWidget(self.source_badge)
        nav_row.addWidget(self.zoom_btn)
        nav_row.addWidget(self.next_btn)
        left.addLayout(nav_row)
        root.addLayout(left, 3)

        side = QFrame()
        side.setFixedWidth(300)
        side.setStyleSheet("QFrame { background-color: #10141a; border-radius: 8px; }")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 14, 14, 14)
        sl.setSpacing(10)

        title = QLabel(self.illust.get("title", "无标题"))
        title.setWordWrap(True)
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #ffffff;")
        sl.addWidget(title)

        w = self.illust.get("width", 0)
        h = self.illust.get("height", 0)
        orient = "横图" if w > h else ("竖图" if h > w else "方图")
        artist_name = self.illust.get("artist_name", "")
        self.artist_btn = QPushButton(f"画师：{artist_name} ({self.artist_id})  ↗")
        self.artist_btn.setCursor(Qt.PointingHandCursor)
        self.artist_btn.setToolTip("点击跳转到该画师主页")
        self.artist_btn.setStyleSheet(
            "QPushButton { text-align: left; background-color: #18202c; color: #7dd3fc; "
            "border: 1px solid #263547; border-radius: 6px; padding: 6px 8px; font-weight: 600; }"
            "QPushButton:hover { background-color: #1f334a; color: #ffffff; }"
        )
        self.artist_btn.clicked.connect(self._go_to_artist)
        sl.addWidget(self.artist_btn)

        meta = QLabel(
            f"作品 ID：{self.illust_id}\n"
            f"方向：{orient} ({w}×{h})\n"
            f"页数：{len(self.original_urls)} 张\n"
            f"收藏：{self.illust.get('total_bookmarks', 0)}\n"
            f"发布日期：{(self.illust.get('create_date') or '')[:10]}"
        )
        meta.setWordWrap(True)
        meta.setStyleSheet("color: #b7c2d3; line-height: 1.5;")
        sl.addWidget(meta)

        self.bookmark_btn = QPushButton()
        self._refresh_bookmark_btn()
        self.bookmark_btn.clicked.connect(self._toggle_bookmark)
        sl.addWidget(self.bookmark_btn)

        self.follow_btn = QPushButton()
        self._refresh_follow_btn()
        self.follow_btn.clicked.connect(self._toggle_follow)
        sl.addWidget(self.follow_btn)

        self.dl_btn = QPushButton("已下载" if self.already_saved else "下载原图并打标")
        if not self.already_saved:
            self.dl_btn.setObjectName("primaryBtn")
        self.dl_btn.clicked.connect(self._download_work)
        sl.addWidget(self.dl_btn)

        tag_title = QLabel("作品标签（点击搜索）：")
        tag_title.setStyleSheet("font-weight: 600; color: #4db8ff; margin-top: 6px;")
        sl.addWidget(tag_title)

        tag_scroll = QScrollArea()
        tag_scroll.setWidgetResizable(True)
        tag_box_w = QWidget()
        tag_box = QVBoxLayout(tag_box_w)
        tag_box.setContentsMargins(0, 0, 0, 0)
        tag_box.setSpacing(4)
        tags = self.illust.get("tags") or []
        if not tags:
            tag_box.addWidget(QLabel("暂无标签"))
        else:
            for t in tags:
                tname = t["name"]
                lbl_txt = tname + (f"  ({t['translated_name']})" if t.get("translated_name") else "")
                btn = QPushButton(f"#{lbl_txt}")
                btn.setCursor(Qt.PointingHandCursor)
                btn.setToolTip(f"点击搜索标签：{tname}")
                btn.setStyleSheet(
                    "QPushButton { text-align: left; background-color: #1c2430; color: #d5e2f2; "
                    "border: 1px solid #283242; border-radius: 6px; padding: 5px 8px; font-size: 12px; }"
                    "QPushButton:hover { background-color: #1f334a; color: #7dd3fc; border-color: #0096fa; }"
                )
                btn.clicked.connect(lambda _c=False, tn=tname: self._on_tag_clicked(tn))
                tag_box.addWidget(btn)
        tag_box.addStretch()
        tag_scroll.setWidget(tag_box_w)
        sl.addWidget(tag_scroll, 1)

        open_btn = QPushButton("在浏览器打开作品")
        work_url = self.provider.work_url(self.illust_id) if self.provider else ""
        open_btn.setEnabled(bool(work_url))
        open_btn.clicked.connect(lambda: webbrowser.open(work_url) if work_url else None)
        sl.addWidget(open_btn)

        self.open_dir_btn = QPushButton("打开所在文件夹", self)
        self.open_dir_btn.clicked.connect(self._open_folder)
        sl.addWidget(self.open_dir_btn)
        if not self.already_saved:
            self.open_dir_btn.hide()
        root.addWidget(side)

    def _refresh_bookmark_btn(self):
        if self.is_bookmarked:
            self.bookmark_btn.setText("♥ 已收藏（点击取消）")
            self.bookmark_btn.setStyleSheet(
                "QPushButton { background-color: #6b1d36; color: #fda4af; border: 1px solid #f43f5e; font-weight: 600; padding: 8px; }"
            )
        else:
            self.bookmark_btn.setText("♡ 收藏（小红心）")
            self.bookmark_btn.setStyleSheet(
                "QPushButton { background-color: #202733; color: #f472b6; border: 1px solid #3c2939; font-weight: 600; padding: 8px; }"
            )

    def _refresh_follow_btn(self):
        if self.is_followed:
            self.follow_btn.setText("✓ 已关注画师（点击取消）")
            self.follow_btn.setStyleSheet(
                "QPushButton { background-color: #0d2b45; color: #7dd3fc; border: 1px solid #0096fa; font-weight: 600; padding: 8px; }"
            )
        else:
            self.follow_btn.setText("+ 关注画师")
            self.follow_btn.setStyleSheet(
                "QPushButton { background-color: #202733; color: #e6ecf5; border: 1px solid #303b4c; font-weight: 600; padding: 8px; }"
            )

    def _toggle_bookmark(self):
        if not self.provider or not self.provider.is_logged_in:
            QMessageBox.information(self, "需要登录", "请先登录当前站点后再收藏。")
            return
        self.bookmark_btn.setEnabled(False)
        w = BookmarkToggleWorker(self.provider, self.db, self.illust_id, not self.is_bookmarked)
        self._track_worker(w)
        w.finished_ok.connect(self._on_bookmark_ok)
        w.failed.connect(self._on_bookmark_failed)
        w.start()

    def _on_bookmark_ok(self, illust_id: int, new_state: bool):
        self.bookmark_btn.setEnabled(True)
        self.is_bookmarked = new_state
        self.illust["is_bookmarked"] = new_state
        self._refresh_bookmark_btn()
        self.bookmark_changed.emit(illust_id, new_state)

    def _on_bookmark_failed(self, err: str):
        self.bookmark_btn.setEnabled(True)
        QMessageBox.critical(self, "收藏操作失败", err)

    def _toggle_follow(self):
        if not self.provider or not self.provider.is_logged_in:
            QMessageBox.information(self, "需要登录", "请先登录当前站点后再关注画师。")
            return
        self.follow_btn.setEnabled(False)
        w = FollowArtistWorker(self.provider, self.db, self.artist_id, not self.is_followed)
        self._track_worker(w)
        w.finished_ok.connect(self._on_follow_ok)
        w.failed.connect(self._on_follow_failed)
        w.start()

    def _on_follow_ok(self, artist_id: int, new_state: bool):
        self.follow_btn.setEnabled(True)
        self.is_followed = new_state
        self.illust["artist_is_followed"] = new_state
        self._refresh_follow_btn()
        self.follow_changed.emit(artist_id, new_state)

    def _on_follow_failed(self, err: str):
        self.follow_btn.setEnabled(True)
        QMessageBox.critical(self, "关注操作失败", err)

    def _download_work(self):
        if not self.provider or not self.provider.is_logged_in:
            return
        self.dl_btn.setEnabled(False)
        self.dl_btn.setText("正在下载…")
        w = SingleDownloadWorker(self.provider, self.db, self.config, self.illust)
        self._track_worker(w)
        w.finished_ok.connect(self._on_dl_ok)
        w.failed.connect(self._on_dl_failed)
        w.start()

    def _on_dl_ok(self, illust_id: int, _dl: int, _sk: int):
        self.dl_btn.setEnabled(True)
        self.already_saved = True
        self.dl_btn.setText("已下载")
        self.dl_btn.setObjectName("")
        self.dl_btn.style().unpolish(self.dl_btn)
        self.dl_btn.style().polish(self.dl_btn)
        self.open_dir_btn.setVisible(True)
        self.illust_downloaded.emit(illust_id)

    def _on_dl_failed(self, err: str):
        self.dl_btn.setEnabled(True)
        self.dl_btn.setText("下载原图并打标")
        QMessageBox.critical(self, "下载失败", err)

    def _load_current_page(self):
        if not self.original_urls:
            self.spinner.stop()
            self.view_stack.setCurrentIndex(0)
            self.img_label.setText("无可用图片")
            self.page_label.setText("0 / 0")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return

        self.page_label.setText(f"{self.page_idx + 1} / {len(self.original_urls)}")
        self.prev_btn.setEnabled(self.page_idx > 0)
        self.next_btn.setEnabled(self.page_idx < len(self.original_urls) - 1)
        self._current_pixmap = None

        # 1. Local-first: check DB record for this exact page
        repair_target: Optional[str] = None
        local_row = self.db.get_illust_detail(self.illust_id)
        if local_row:
            for im in local_row.get("images") or []:
                if int(im.get("page_index", -1)) == self.page_idx:
                    local_path = Path(im.get("file_path", ""))
                    if _is_valid_image_file(local_path):
                        pm = QPixmap(str(local_path))
                        if not pm.isNull():
                            self._current_pixmap = pm
                            self.spinner.stop()
                            self.view_stack.setCurrentIndex(0)
                            self.source_badge.setText(f"来源：本地原图 ({pm.width()}×{pm.height()})")
                            self._render_scaled()
                            return
                    # Local record exists but file is missing or corrupted -> auto-repair!
                    repair_target = str(local_path) if str(local_path) else None
                    break

        # 2. Show animated circular loading ring
        self.view_stack.setCurrentIndex(1)
        self.spinner.start()
        if repair_target:
            self.loading_text.setText("检测到本地图片缺失或损坏，正在重新下载并修复…")
            self.source_badge.setText("正在修复本地文件…")
        else:
            self.loading_text.setText("正在加载高清预览…")
            self.source_badge.setText("来源：在线预览")

        orig_url = self.original_urls[self.page_idx]
        fast_url = _to_fast_preview_url(orig_url, self.large_url, self.page_idx)

        w = _OnlinePreviewStreamWorker(
            provider=self.provider,
            db=self.db,
            illust_id=self.illust_id,
            page_index=self.page_idx,
            preview_url=fast_url,
            original_url=orig_url,
            repair_local_path=repair_target,
        )
        self._track_worker(w)
        w.progress.connect(self._on_preview_progress)
        w.finished_ok.connect(self._on_preview_loaded)
        w.failed.connect(self._on_preview_failed)
        w.start()

    def _on_preview_progress(self, illust_id: int, page_index: int, pct: int):
        if illust_id != self.illust_id or page_index != self.page_idx:
            return
        if pct >= 0:
            self.spinner.set_percent(pct)

    def _on_preview_loaded(self, illust_id: int, page_index: int, path: str, repaired_local: bool):
        if illust_id != self.illust_id or page_index != self.page_idx:
            return
        self.spinner.stop()
        pm = QPixmap(path)
        self.view_stack.setCurrentIndex(0)
        if not pm.isNull():
            self._current_pixmap = pm
            res_s = f" ({pm.width()}×{pm.height()})"
            self.source_badge.setText(("已修复本地原图" if repaired_local else "来源：在线预览") + res_s)
            self._render_scaled()
        else:
            self.img_label.setText("图片解码失败")

    def _on_preview_failed(self, illust_id: int, page_index: int, err: str):
        if illust_id != self.illust_id or page_index != self.page_idx:
            return
        self.spinner.stop()
        self.view_stack.setCurrentIndex(0)
        self.img_label.setText(err)

    def _toggle_actual_size(self, checked: bool):
        self._actual_size = checked
        self.zoom_btn.setText("适应窗口" if checked else "原始分辨率")
        self._render_scaled()

    def _render_scaled(self):
        pm = self._current_pixmap
        if pm is None or pm.isNull():
            return
        if self._actual_size:
            self.img_scroll.setWidgetResizable(True)
            scr = self.screen()
            if scr is not None:
                avail = scr.availableGeometry()
                max_w = max(400, avail.width() - 360)
                max_h = max(300, avail.height() - 120)
            else:
                max_w, max_h = 1600, 920
            if pm.width() > max_w or pm.height() > max_h:
                shown = pm.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            else:
                shown = pm
            target_win_w = min(avail.width() - 24, shown.width() + 344) if scr is not None else shown.width() + 344
            target_win_h = min(avail.height() - 40, shown.height() + 92) if scr is not None else shown.height() + 92
            if self.width() < target_win_w or self.height() < target_win_h:
                self.resize(max(self.width(), target_win_w), max(self.height(), target_win_h))
            self.img_label.setPixmap(shown)
        else:
            self.img_scroll.setWidgetResizable(True)
            tw = max(200, self.img_scroll.viewport().width() - 12)
            th = max(200, self.img_scroll.viewport().height() - 12)
            self.img_label.setPixmap(
                pm.scaled(tw, th, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._render_scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._actual_size:
            self._render_scaled()

    def _prev_page(self):
        if self.page_idx > 0:
            self.page_idx -= 1
            self._load_current_page()

    def _next_page(self):
        if self.page_idx < len(self.original_urls) - 1:
            self.page_idx += 1
            self._load_current_page()

    def _go_to_artist(self):
        self.artist_requested.emit(self.artist_id, self.illust.get("artist_name", ""))
        self.accept()

    def _on_tag_clicked(self, tag_name: str):
        self.tag_clicked.emit(tag_name)
        self.accept()

    def _open_folder(self):
        local_row = self.db.get_illust_detail(self.illust_id)
        if not local_row or not local_row.get("images"):
            QMessageBox.information(self, "提示", "未在本地找到该作品的文件记录。")
            return
        target_path = None
        for im in local_row["images"]:
            if int(im.get("page_index", -1)) == self.page_idx:
                p_cur = Path(im.get("file_path", ""))
                if p_cur.exists():
                    target_path = p_cur
                    break
        if target_path is None:
            for im in local_row["images"]:
                p_any = Path(im.get("file_path", ""))
                if p_any.exists():
                    target_path = p_any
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
