import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui import theme
from ui.dialogs import error, info, success
from ui.glass import GlassDialog
from ui.liquid_glass import LiquidGlassPanel
from workers import BookmarkToggleWorker, FollowArtistWorker, UpdateTagsWorker

ORIENT_LABEL = {
    "landscape": "横图",
    "portrait": "竖图",
    "square": "方图",
    "unknown": "未知",
}


class ImageViewerDialog(GlassDialog):
    tags_updated = Signal(int)
    bookmark_changed = Signal(int, bool)
    artist_requested = Signal(int, str)
    tag_clicked = Signal(str)
    blacklist_changed = Signal(list)

    def __init__(self, illust_detail: dict, client, db, parent=None):
        title = f"#{illust_detail['illust_id']} - {illust_detail.get('title', '')}"
        super().__init__(parent, title=title, resizable=True)
        self.detail = illust_detail
        self.client = client
        self.db = db
        self.source_id = (
            illust_detail.get("source")
            or getattr(client, "source_id", "pixiv")
            or "pixiv"
        )
        self.illust_id = illust_detail["illust_id"]
        self.artist_id = illust_detail["artist_id"]
        if client is not None and hasattr(client, "register_artist"):
            try:
                client.register_artist(
                    self.artist_id, illust_detail.get("artist_name", ""),
                    illust_detail.get("artist_account", ""),
                )
            except Exception:
                pass
        self.is_bookmarked = bool(illust_detail.get("is_bookmarked", False))
        self.is_followed = bool(
            illust_detail.get("artist_is_followed", False)
            or db.is_artist_followed(self.artist_id, source=self.source_id)
        )
        self.images = illust_detail.get("images") or []
        self.page_idx = 0
        self._actual_size = False
        self._current_pixmap = None
        self._active_workers: List = []

        self.resize(1120, 780)
        self._build_ui()
        self._render_page()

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

    def _cleanup_workers(self, timeout_ms: int = 1500):
        """Stop and wait for background workers so closing never destroys a running QThread."""
        workers = list(self._active_workers)
        for w in workers:
            try:
                if hasattr(w, "stop"):
                    w.stop()
            except RuntimeError:
                pass
        for w in workers:
            try:
                if w.isRunning():
                    w.wait(timeout_ms)
            except RuntimeError:
                pass

    def done(self, result: int):
        self._cleanup_workers()
        super().done(result)

    def _build_ui(self):
        self.body_layout.setContentsMargins(16, 4, 16, 16)
        self.body_layout.setSpacing(12)
        root = QHBoxLayout()
        root.setSpacing(12)
        self.body_layout.addLayout(root, 1)

        left = QVBoxLayout()
        left.setSpacing(10)
        self.img_scroll = QScrollArea()
        self.img_scroll.setWidgetResizable(True)
        self.img_scroll.setAlignment(Qt.AlignCenter)
        self.img_label = QLabel("加载中…")
        self.img_label.setObjectName("imageLabel")
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_scroll.setWidget(self.img_label)
        left.addWidget(self.img_scroll, 1)

        nav_row = QHBoxLayout()
        self.prev_btn = QPushButton("← 上一张")
        self.prev_btn.clicked.connect(self._prev_page)
        self.page_label = QLabel("1 / 1")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.next_btn = QPushButton("下一张 →")
        self.next_btn.clicked.connect(self._next_page)
        self.zoom_btn = QPushButton("原始分辨率")
        self.zoom_btn.setCheckable(True)
        self.zoom_btn.setToolTip("显示原始分辨率（若原图大于屏幕则自动限制在屏幕内以完整显示）")
        self.zoom_btn.toggled.connect(self._toggle_actual_size)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.page_label, 1)
        nav_row.addWidget(self.zoom_btn)
        nav_row.addWidget(self.next_btn)
        left.addLayout(nav_row)

        root.addLayout(left, 3)

        side = LiquidGlassPanel(self, radius=20, tone="panel", blur=18, object_name="sidePanel")
        side.setFixedWidth(310)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(16, 16, 16, 16)
        side_layout.setSpacing(10)

        title = QLabel(self.detail.get("title", "无标题"))
        title.setWordWrap(True)
        title.setProperty("role", "title")
        side_layout.addWidget(title)

        artist_name = self.detail.get("artist_name", "")
        self.artist_btn = QPushButton(f"画师：{artist_name} ({self.artist_id})  ↗")
        self.artist_btn.setCursor(Qt.PointingHandCursor)
        self.artist_btn.setToolTip("点击跳转到该画师主页")
        self.artist_btn.setProperty("variant", "blue")
        self.artist_btn.setProperty("align", "left")
        self.artist_btn.clicked.connect(self._go_to_artist)
        supports_blacklist = self._blacklist_provider() is not None
        if supports_blacklist:
            self.artist_btn.setToolTip(
                "点击跳转到该画师主页（右键可将画师加入黑名单）"
            )
            self.artist_btn.setContextMenuPolicy(Qt.CustomContextMenu)
            self.artist_btn.customContextMenuRequested.connect(
                self._show_artist_context_menu
            )
        side_layout.addWidget(self.artist_btn)

        orient = ORIENT_LABEL.get(self.detail.get("orientation", "unknown"), "未知")
        meta = QLabel(
            f"作品 ID：{self.illust_id}\n"
            f"方向：{orient} ({self.detail.get('width', 0)}×{self.detail.get('height', 0)})\n"
            f"页数：{len(self.images)} 张\n"
            f"收藏：{self.detail.get('total_bookmarks', 0)}\n"
            f"发布日期：{(self.detail.get('create_date') or '')[:10]}\n"
            f"标签更新：{(self.detail.get('tags_updated_at') or '')[:19].replace('T', ' ')}"
        )
        meta.setProperty("role", "meta")
        meta.setWordWrap(True)
        side_layout.addWidget(meta)

        # Heart Bookmark & Follow Artist
        self.bookmark_btn = QPushButton()
        self.bookmark_btn.setProperty("variant", "pink")
        self._refresh_bookmark_btn()
        self.bookmark_btn.clicked.connect(self._toggle_bookmark)
        self.bookmark_btn.setVisible(
            bool(self.client and getattr(self.client, "supports_bookmarks", False))
        )
        side_layout.addWidget(self.bookmark_btn)

        self.follow_btn = QPushButton()
        self.follow_btn.setProperty("variant", "blue")
        self._refresh_follow_btn()
        self.follow_btn.clicked.connect(self._toggle_follow)
        self.follow_btn.setVisible(
            bool(self.client and getattr(self.client, "supports_follow", False))
        )
        side_layout.addWidget(self.follow_btn)

        tag_title = QLabel(
            "作品标签（左键搜索，右键加入黑名单）："
            if supports_blacklist
            else "作品标签（点击搜索）："
        )
        tag_title.setProperty("role", "accent")
        side_layout.addWidget(tag_title)

        tag_scroll = QScrollArea()
        tag_scroll.setWidgetResizable(True)
        tag_container = QWidget()
        self.tag_box = QVBoxLayout(tag_container)
        self.tag_box.setContentsMargins(0, 0, 0, 0)
        self.tag_box.setSpacing(4)
        self._populate_tags()
        tag_scroll.setWidget(tag_container)
        side_layout.addWidget(tag_scroll, 1)

        self.refresh_btn = QPushButton("更新此作品标签")
        self.refresh_btn.setObjectName("primaryBtn")
        self.refresh_btn.clicked.connect(self._update_this_tags)
        self.refresh_btn.setVisible(
            bool(self.client and getattr(self.client, "supports_tag_update", False))
        )
        side_layout.addWidget(self.refresh_btn)

        work_url = self.client.work_url(self.illust_id) if self.client else ""
        open_web_btn = QPushButton("在浏览器打开作品")
        open_web_btn.setEnabled(bool(work_url))
        open_web_btn.clicked.connect(lambda: webbrowser.open(work_url) if work_url else None)
        side_layout.addWidget(open_web_btn)

        open_dir_btn = QPushButton("打开所在文件夹")
        open_dir_btn.clicked.connect(self._open_folder)
        side_layout.addWidget(open_dir_btn)

        root.addWidget(side)

    def _refresh_bookmark_btn(self):
        if self.is_bookmarked:
            self.bookmark_btn.setText("♥ 已收藏（点击取消）")
        else:
            self.bookmark_btn.setText("♡ 收藏（小红心）")
        theme.set_prop(self.bookmark_btn, "active", bool(self.is_bookmarked))

    def _refresh_follow_btn(self):
        if self.is_followed:
            self.follow_btn.setText("✓ 已关注画师（点击取消）")
        else:
            self.follow_btn.setText("+ 关注画师")
        theme.set_prop(self.follow_btn, "active", bool(self.is_followed))

    def _toggle_bookmark(self):
        if not self.client or not getattr(self.client, "supports_bookmarks", False):
            return
        if not self.client.is_logged_in:
            info(self, "需要登录", "请先登录当前站点账号后再收藏作品。")
            return
        self.bookmark_btn.setEnabled(False)
        target = not self.is_bookmarked
        w = BookmarkToggleWorker(self.client, self.db, self.illust_id, target)
        self._track_worker(w)
        w.finished_ok.connect(self._on_bookmark_ok)
        w.failed.connect(self._on_bookmark_failed)
        w.start()

    def _on_bookmark_ok(self, illust_id: int, new_state: bool):
        self.bookmark_btn.setEnabled(True)
        self.is_bookmarked = new_state
        self.detail["is_bookmarked"] = 1 if new_state else 0
        self._refresh_bookmark_btn()
        self.bookmark_changed.emit(illust_id, new_state)

    def _on_bookmark_failed(self, err: str):
        self.bookmark_btn.setEnabled(True)
        error(self, "收藏操作失败", err)

    def _toggle_follow(self):
        if not self.client or not getattr(self.client, "supports_follow", False):
            return
        if (
            getattr(self.client, "follow_requires_login", True)
            and not self.client.is_logged_in
        ):
            info(self, "需要登录", "请先登录当前站点账号后再关注画师。")
            return
        self.follow_btn.setEnabled(False)
        target = not self.is_followed
        w = FollowArtistWorker(self.client, self.db, self.artist_id, target)
        self._track_worker(w)
        w.finished_ok.connect(self._on_follow_ok)
        w.failed.connect(self._on_follow_failed)
        w.start()

    def _on_follow_ok(self, _artist_id: int, new_state: bool):
        self.follow_btn.setEnabled(True)
        self.is_followed = new_state
        self._refresh_follow_btn()

    def _on_follow_failed(self, err: str):
        self.follow_btn.setEnabled(True)
        error(self, "关注操作失败", err)

    def _populate_tags(self):
        while self.tag_box.count():
            item = self.tag_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        supports_blacklist = self._blacklist_provider() is not None
        tags = self.detail.get("tags") or []
        if not tags:
            self.tag_box.addWidget(QLabel("暂无标签"))
        else:
            for t in tags:
                tname = t["name"]
                display = tname + (f"  ({t['translated_name']})" if t.get("translated_name") else "")
                btn = QPushButton(f"#{display}")
                btn.setCursor(Qt.PointingHandCursor)
                btn.setToolTip(
                    f"左键搜索标签：{tname}\n右键可加入黑名单"
                    if supports_blacklist
                    else f"点击搜索标签：{tname}"
                )
                btn.setProperty("variant", "tag")
                btn.clicked.connect(lambda _c=False, tn=tname: self._on_tag_clicked(tn))
                if supports_blacklist:
                    btn.setContextMenuPolicy(Qt.CustomContextMenu)
                    btn.customContextMenuRequested.connect(
                        lambda pos, tn=tname, b=btn: self._show_tag_context_menu(
                            b, pos, tn
                        )
                    )
                self.tag_box.addWidget(btn)
        self.tag_box.addStretch()

    def _toggle_actual_size(self, checked: bool):
        self._actual_size = checked
        self.zoom_btn.setText("适应窗口" if checked else "原始分辨率")
        self._apply_pixmap_display()

    def _apply_pixmap_display(self):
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
            target_w = max(200, self.img_scroll.viewport().width() - 12)
            target_h = max(200, self.img_scroll.viewport().height() - 12)
            scaled = pm.scaled(
                target_w, target_h, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            self.img_label.setPixmap(scaled)

    def _render_page(self):
        if not self.images:
            self._current_pixmap = None
            self.img_label.setText("未找到图片文件")
            self.page_label.setText("0 / 0")
            self.prev_btn.setEnabled(False)
            self.next_btn.setEnabled(False)
            return

        img_info = self.images[self.page_idx]
        p = Path(img_info["file_path"])
        res_txt = ""
        if p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                self._current_pixmap = pm
                res_txt = f"  ({pm.width()}×{pm.height()})"
                self._apply_pixmap_display()
            else:
                self._current_pixmap = None
                self.img_label.setText(f"无法读取图片：{p.name}")
        else:
            self._current_pixmap = None
            self.img_label.setText(f"文件不存在：{p}")

        self.page_label.setText(f"{self.page_idx + 1} / {len(self.images)}{res_txt}")
        self.prev_btn.setEnabled(self.page_idx > 0)
        self.next_btn.setEnabled(self.page_idx < len(self.images) - 1)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._apply_pixmap_display)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._actual_size:
            self._apply_pixmap_display()

    def _prev_page(self):
        if self.page_idx > 0:
            self.page_idx -= 1
            self._render_page()

    def _next_page(self):
        if self.page_idx < len(self.images) - 1:
            self.page_idx += 1
            self._render_page()

    def _open_folder(self):
        if not self.images:
            return
        target = Path(self.images[self.page_idx]["file_path"]).resolve()
        if target.exists():
            if sys.platform.startswith("win"):
                subprocess.Popen(f'explorer /select,"{target}"')
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target.parent)])
            return
        folder = target.parent
        if not folder.exists():
            return
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", str(folder)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])

    def _update_this_tags(self):
        if not self.client or not getattr(self.client, "supports_tag_update", False):
            return
        if not self.client.is_logged_in:
            info(self, "需要登录", "请先登录当前站点账号后再更新标签。")
            return
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("正在更新…")
        w = UpdateTagsWorker(
            self.client, self.db, [self.illust_id], delay=0.0, source=self.source_id
        )
        self._track_worker(w)
        w.finished_summary.connect(self._on_tags_updated)
        w.failed.connect(self._on_tags_failed)
        w.start()

    def _on_tags_updated(self, summary: dict):
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("更新此作品标签")
        fresh = self.db.get_illust_detail(self.illust_id, source=self.source_id)
        if fresh:
            self.detail = fresh
            self._populate_tags()
        self.tags_updated.emit(self.illust_id)
        success(
            self,
            "标签更新完成",
            f"本次新增标签：{summary.get('added_tags', 0)} 个",
        )

    def _on_tags_failed(self, err: str):
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("更新此作品标签")
        error(self, "更新失败", err)

    def _go_to_artist(self):
        self.artist_requested.emit(self.artist_id, self.detail.get("artist_name", ""))
        self.accept()

    def _on_tag_clicked(self, tag_name: str):
        self.tag_clicked.emit(tag_name)
        self.accept()

    def _blacklist_provider(self):
        provider = self.client
        if provider is not None and getattr(provider, "supports_tag_blacklist", False):
            return provider
        return None

    def _show_tag_context_menu(self, button, pos, tag_name: str):
        if self._blacklist_provider() is None:
            return
        menu = QMenu(self)
        action = menu.addAction(f"加入黑名单：#{tag_name}")
        chosen = menu.exec(button.mapToGlobal(pos))
        if chosen is action:
            self._apply_blacklist_tag(tag_name, "标签")

    def _show_artist_context_menu(self, pos):
        if self._blacklist_provider() is None:
            return
        tag = (
            (self.detail.get("artist_account") or "").strip().lower().replace(" ", "_")
            or (self.detail.get("artist_name") or "").strip().lower().replace(" ", "_")
        )
        if not tag:
            return
        menu = QMenu(self)
        action = menu.addAction(f"将画师加入黑名单：#{tag}")
        chosen = menu.exec(self.artist_btn.mapToGlobal(pos))
        if chosen is action:
            self._apply_blacklist_tag(tag, "画师")

    def _apply_blacklist_tag(self, tag_name: str, kind: str) -> bool:
        provider = self._blacklist_provider()
        tag = (tag_name or "").strip()
        if provider is None or not tag:
            return False
        try:
            if hasattr(provider, "add_blacklist_tag"):
                tags = provider.add_blacklist_tag(tag)
            else:
                tags = list(provider.get_blacklist_tags() or [])
                if not any(str(t).strip().lower() == tag.lower() for t in tags):
                    tags.append(tag)
                    provider.set_blacklist_tags(tags)
        except Exception as e:
            error(self, "加入黑名单失败", str(e))
            return False
        enabled = True
        if hasattr(provider, "is_blacklist_enabled"):
            try:
                enabled = bool(provider.is_blacklist_enabled())
            except Exception:
                enabled = True
        hint = "" if enabled else "\n当前黑名单已关闭，可在在线浏览的「黑名单」中开启。"
        success(
            self,
            "已加入黑名单",
            f"{kind} #{tag} 已加入本地黑名单。{hint}",
        )
        self.blacklist_changed.emit(list(tags))
        return True
