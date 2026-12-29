from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import library_service
from ui.dialogs import ask, error, info
from ui.liquid_glass import LiquidGlassPanel
from workers import HashScanWorker


class DuplicateReviewWidget(QWidget):
    """Review-only local similarity candidates.

    Perceptual hashes only create candidates.  This page is the sole place
    where a user can confirm removal of a similar image.
    """

    library_changed = Signal()
    status_changed = Signal(str)
    progress_changed = Signal(int, int, str)

    def __init__(self, registry, db, config, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.db = db
        self.config = config
        self._scan_worker = None
        self.groups = []
        self.group_cards = []

        self._build_ui()
        self.refresh_groups()

    def _config_get(self, key, default=None):
        getter = getattr(self.config, "get", None)
        if callable(getter):
            return getter(key, default)
        if isinstance(self.config, dict):
            return self.config.get(key, default)
        return default

    def _config_set(self, key, value):
        setter = getattr(self.config, "set", None)
        if callable(setter):
            setter(key, value)
        elif isinstance(self.config, dict):
            self.config[key] = value

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        toolbar_panel = LiquidGlassPanel(
            self, radius=18, tone="toolbar", blur=18, object_name="duplicateToolbar"
        )
        toolbar = QHBoxLayout(toolbar_panel)
        toolbar.setContentsMargins(14, 10, 14, 10)
        toolbar.setSpacing(9)

        intro = QVBoxLayout()
        intro.setSpacing(2)
        title = QLabel("本地查重")
        title.setProperty("role", "section")
        intro.addWidget(title)
        hint = QLabel("感知哈希只生成候选，不会自动删除图片")
        hint.setProperty("role", "hint")
        intro.addWidget(hint)
        toolbar.addLayout(intro, 1)

        threshold_label = QLabel("阈值")
        threshold_label.setProperty("role", "hint")
        toolbar.addWidget(threshold_label)
        self.threshold_spin = QSpinBox()
        self.threshold_spin.setRange(2, 20)
        try:
            threshold = int(self._config_get("dedup_phash_threshold", 8))
        except (TypeError, ValueError):
            threshold = 8
        self.threshold_spin.setValue(max(2, min(20, threshold)))
        self.threshold_spin.setToolTip("pHash 汉明距离阈值，越小越严格")
        self.threshold_spin.valueChanged.connect(self._on_threshold_changed)
        toolbar.addWidget(self.threshold_spin)

        self.scan_button = QPushButton("扫描相似图片")
        self.scan_button.setObjectName("primaryBtn")
        self.scan_button.clicked.connect(self.start_scan)
        toolbar.addWidget(self.scan_button)

        self.stop_button = QPushButton("停止扫描")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_scan)
        toolbar.addWidget(self.stop_button)

        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh_groups)
        toolbar.addWidget(refresh_button)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self.progress_bar.setFixedWidth(150)
        self.progress_bar.setFormat("%v/%m")
        toolbar.addWidget(self.progress_bar)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "hint")
        self.status_label.setMinimumWidth(120)
        toolbar.addWidget(self.status_label)
        root.addWidget(toolbar_panel)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.viewport().setAutoFillBackground(False)
        self.content = QWidget()
        self.content.setAutoFillBackground(False)
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 4, 0)
        self.content_layout.setSpacing(12)
        self.content_layout.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.content)
        root.addWidget(self.scroll, 1)

    def _source_name(self, source):
        provider = self.registry.get(source) if self.registry else None
        return provider.display_name if provider else str(source)

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            elif child_layout is not None:
                DuplicateReviewWidget._clear_layout(child_layout)

    def refresh_groups(self):
        self._update_scan_button()
        threshold = self.threshold_spin.value()
        try:
            groups = self.db.get_pending_duplicate_groups()
        except Exception as exc:
            self.groups = []
            self._render_groups()
            self._set_status(f"刷新失败：{exc}")
            return
        self.groups = [
            group for group in groups
            if int(group.get("distance", 0) or 0) <= threshold
        ]
        self._render_groups()
        if not self.groups:
            self._set_status("暂无待处理候选")
        else:
            self._set_status(f"待处理 {len(self.groups)} 组")

    def _render_groups(self):
        self._clear_layout(self.content_layout)
        self.group_cards = []
        if not self.groups:
            empty = QLabel("暂无待处理相似图片，点击「扫描相似图片」")
            empty.setObjectName("duplicateEmptyState")
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(180)
            empty.setProperty("role", "hint")
            self.content_layout.addWidget(empty)
            self.content_layout.addStretch()
            return

        for group in self.groups:
            card = self._create_group_card(group)
            self.group_cards.append(card)
            self.content_layout.addWidget(card)
        self.content_layout.addStretch()

    def _create_group_card(self, group):
        card = LiquidGlassPanel(
            self.content, radius=18, tone="card", blur=14,
            object_name="duplicateGroupCard",
        )
        card.group_data = group
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        origin_text = "新下载" if group.get("origin") == "download" else "本地扫描"
        heading = QLabel(
            f"{origin_text} · 相似度 {int(group.get('distance', 0) or 0)}/64"
        )
        heading.setProperty("role", "section")
        header.addWidget(heading)
        header.addStretch()
        ignore_button = QPushButton("全部保留/忽略")
        ignore_button.setToolTip("保留组内所有图片，并不再提示这组候选")
        ignore_button.clicked.connect(lambda _checked=False, g=group: self._ignore_group(g))
        header.addWidget(ignore_button)
        layout.addLayout(header)

        items_layout = QHBoxLayout()
        items_layout.setSpacing(12)
        for item in group.get("items", []):
            items_layout.addWidget(self._create_item_widget(group, item))
        items_layout.addStretch()
        layout.addLayout(items_layout)
        return card

    def _create_item_widget(self, group, item):
        widget = QWidget(self.content)
        widget.setFixedWidth(202)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        thumb = QLabel()
        thumb.setFixedSize(180, 180)
        thumb.setAlignment(Qt.AlignCenter)
        path = str(item.get("file_path") or "")
        pixmap = self._thumbnail(path)
        if pixmap is None:
            thumb.setText("文件缺失")
            thumb.setProperty("role", "hint")
        else:
            thumb.setPixmap(pixmap)
        layout.addWidget(thumb, 0, Qt.AlignHCenter)

        badge = "新下载" if item.get("is_fresh") else self._source_name(item.get("source"))
        badge_label = QLabel(badge)
        badge_label.setProperty("role", "accent")
        layout.addWidget(badge_label, 0, Qt.AlignHCenter)

        artist = item.get("artist_name") or "未知画师"
        details = QLabel(
            f"{artist}\n作品 #{item.get('illust_id')} · "
            f"{int(item.get('width', 0) or 0)}×{int(item.get('height', 0) or 0)}"
        )
        details.setAlignment(Qt.AlignCenter)
        details.setWordWrap(True)
        details.setToolTip(path)
        layout.addWidget(details)

        keep_button = QPushButton("保留此张")
        keep_button.clicked.connect(
            lambda _checked=False, g=group, i=item: self._keep_item(g, i)
        )
        layout.addWidget(keep_button)
        return widget

    @staticmethod
    def _thumbnail(path):
        if not path or not Path(path).exists():
            return None
        pixmap = QPixmap(path)
        if pixmap.isNull():
            return None
        size = 180
        scaled = pixmap.scaled(
            size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
        )
        left = max(0, (scaled.width() - size) // 2)
        top = max(0, (scaled.height() - size) // 2)
        return scaled.copy(left, top, size, size)

    def _ignore_group(self, group):
        for pair_id in group.get("pair_ids", []):
            self.db.ignore_duplicate_pair(pair_id)
        self.refresh_groups()
        self._set_status("已忽略该候选组")

    def _keep_item(self, group, kept):
        others = [
            item for item in group.get("items", [])
            if (
                str(item.get("source")) != str(kept.get("source"))
                or int(item.get("illust_id")) != int(kept.get("illust_id"))
                or int(item.get("page_index")) != int(kept.get("page_index"))
            )
        ]
        if not others:
            self._ignore_group(group)
            return
        paths = "\n".join(f"· {item.get('file_path') or '文件缺失'}" for item in others)
        if not ask(
            self,
            "确认删除相似图片",
            f"将删除以下 {len(others)} 张图片及数据库记录，并记录以避免以后自动下载：\n{paths}",
            ok_text="删除并保留此张",
            cancel_text="取消",
        ):
            return

        kept_ref = {
            "source": kept["source"],
            "illust_id": int(kept["illust_id"]),
            "page_index": int(kept["page_index"]),
        }
        expected = len(others)
        deleted_paths = []
        delete_errors = []
        for item in others:
            try:
                deleted_paths.extend(
                    library_service.delete_duplicate_image(
                        self.db,
                        item["source"],
                        item["illust_id"],
                        item["page_index"],
                        kept_ref=kept_ref,
                        reason="hash_duplicate",
                    )
                )
            except Exception as exc:
                delete_errors.append(exc)

        try:
            self.refresh_groups()
        except Exception:
            # A refresh failure must not turn a completed delete into an
            # unhandled exception in the button callback.
            pass

        deleted = len(deleted_paths)
        if delete_errors or (expected > 0 and deleted == 0):
            error(
                self,
                "删除失败",
                "删除失败（文件可能被占用或无权限）",
            )
            self._set_status("删除失败（文件可能被占用或无权限）")
            return
        if deleted < expected:
            info(
                self,
                "部分删除失败",
                f"部分删除失败（已删除 {deleted}/{expected} 个文件）",
            )
            self.library_changed.emit()
            self._set_status(f"部分删除失败（已删除 {deleted}/{expected} 个文件）")
            return

        self.library_changed.emit()
        self._set_status(f"已删除 {deleted}/{expected} 个文件")

    def _on_threshold_changed(self, value):
        threshold = int(value)
        self._config_set("dedup_phash_threshold", threshold)
        try:
            rebuilt = library_service.rebuild_scan_pairs(self.db, threshold)
        except Exception as exc:
            self.refresh_groups()
            self._set_status(f"阈值已保存，但重建候选失败：{exc}")
            return
        self.refresh_groups()
        self._set_status(f"已更新阈值 {threshold}，已重建候选（{rebuilt} 组）")

    def _update_scan_button(self):
        try:
            missing = len(self.db.get_images_missing_hashes())
        except Exception:
            missing = 0
        self.scan_button.setText(
            f"扫描相似图片 ({missing})" if missing else "扫描相似图片"
        )

    def _set_status(self, message):
        self.status_label.setText(message)
        self.status_changed.emit(message)

    def _on_scan_progress(self, current, total, message):
        self.progress_bar.setVisible(total > 0)
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(current)
        self._set_status(message)
        self.progress_changed.emit(current, total, message)

    def start_scan(self):
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        self._scan_worker = HashScanWorker(self.db, self.config)
        self._scan_worker.progress.connect(self._on_scan_progress)
        self._scan_worker.finished_summary.connect(self._on_scan_finished)
        self._scan_worker.failed.connect(self._on_scan_failed)
        self.scan_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self._set_status("正在准备扫描…")
        self._scan_worker.start()

    def _on_scan_finished(self, summary):
        self.scan_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.progress_bar.setVisible(False)
        self.refresh_groups()
        if summary.get("stopped"):
            message = "扫描已停止"
        else:
            message = (
                f"扫描完成：{summary.get('scanned', 0)} 张，"
                f"新增候选 {summary.get('pairs_added', 0)} 组"
            )
            if summary.get("failed"):
                message += f"，失败 {summary['failed']} 张"
        self._set_status(message)

    def _on_scan_failed(self, message):
        self.scan_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.progress_bar.setVisible(False)
        self._set_status(f"扫描失败：{message}")

    def stop_scan(self):
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_worker.stop()
            self._set_status("正在停止扫描…")

    def is_busy(self):
        return self._scan_worker is not None and self._scan_worker.isRunning()

    def shutdown(self):
        self.stop_scan()
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_worker.wait(3000)
        self.scan_button.setEnabled(True)
        self.stop_button.setEnabled(False)
