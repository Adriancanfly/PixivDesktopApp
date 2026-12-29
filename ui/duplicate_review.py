from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import (
    QObject,
    QRunnable,
    QSize,
    Qt,
    QThread,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QImage, QImageReader, QPixmap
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
from workers import HashScanWorker, PairRebuildWorker


GROUP_PAGE_SIZE = 12
THUMB_SIZE = 180
THUMB_CACHE_MAX = 300


class _RefreshGroupsWorker(QThread):
    """Load pending groups and missing-hash count off the UI thread."""

    loaded = Signal(int, object, int)
    failed = Signal(int, str)

    def __init__(self, db, request_id, parent=None):
        super().__init__(parent)
        self.db = db
        self.request_id = int(request_id)

    def run(self):
        try:
            groups = self.db.get_pending_duplicate_groups()
            try:
                missing = len(self.db.get_images_missing_hashes())
            except Exception:
                missing = -1
            self.loaded.emit(self.request_id, groups, missing)
        except Exception as exc:
            self.failed.emit(self.request_id, str(exc))


class _DuplicateThumbSignals(QObject):
    loaded = Signal(int, str, QImage)


class _DuplicateThumbTask(QRunnable):
    """Decode and center-crop a duplicate-card thumbnail off the UI thread."""

    def __init__(self, generation, path, signals):
        super().__init__()
        self.generation = int(generation)
        self.path = str(path)
        self.signals = signals

    def _emit_empty(self):
        self.signals.loaded.emit(self.generation, self.path, QImage())

    def run(self):
        source = Path(self.path)
        try:
            if not source.is_file():
                self._emit_empty()
                return
        except OSError:
            self._emit_empty()
            return
        reader = QImageReader(self.path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and size.width() > 0 and size.height() > 0:
            target = size.scaled(
                QSize(THUMB_SIZE, THUMB_SIZE), Qt.KeepAspectRatioByExpanding
            )
            max_edge = THUMB_SIZE * 4
            if max(target.width(), target.height()) > max_edge:
                target = size.scaled(
                    QSize(max_edge, max_edge), Qt.KeepAspectRatio
                )
            reader.setScaledSize(target)
        image = reader.read()
        if image.isNull():
            image = QImage(self.path)
        if image.isNull():
            self._emit_empty()
            return
        image = image.scaled(
            THUMB_SIZE,
            THUMB_SIZE,
            Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        left = max(0, (image.width() - THUMB_SIZE) // 2)
        top = max(0, (image.height() - THUMB_SIZE) // 2)
        cropped = image.copy(left, top, THUMB_SIZE, THUMB_SIZE)
        self.signals.loaded.emit(self.generation, self.path, cropped)


class DuplicateReviewWidget(QWidget):
    """Review-only cross-site similarity candidates.

    Perceptual hashes only create candidates, and only between different
    sources (same-site look-alikes are usually intentional variations).  This
    page is the sole place where a user can confirm removal of a similar image.
    """

    library_changed = Signal()
    status_changed = Signal(str)
    progress_changed = Signal(int, int, str)

    def __init__(self, registry, db, config, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.db = db
        self.config = config
        self._shutting_down = False
        self._scan_worker = None
        self._pair_rebuild_worker = None
        self._pending_threshold = None
        self._refresh_worker = None
        self._refresh_request_id = 0
        self._refresh_pending = False
        self._status_after_refresh = None
        self.groups = []
        self.group_cards = []
        self._render_limit = GROUP_PAGE_SIZE
        self._thumb_generation = 0
        self._thumb_cache = OrderedDict()
        self._thumb_labels = {}
        self._thumb_signals = _DuplicateThumbSignals(self)
        self._thumb_signals.loaded.connect(self._on_thumbnail_loaded)
        self._thumb_pool = QThreadPool(self)
        self._thumb_pool.setMaxThreadCount(
            min(3, max(1, QThreadPool.globalInstance().maxThreadCount()))
        )
        self._threshold_timer = QTimer(self)
        self._threshold_timer.setSingleShot(True)
        self._threshold_timer.setInterval(180)
        self._threshold_timer.timeout.connect(self._start_pair_rebuild)

        self._build_ui()
        self.refresh_groups_async()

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
        title = QLabel("跨站点查重")
        title.setProperty("role", "section")
        intro.addWidget(title)
        hint = QLabel("仅比较不同站点的相似图片；感知哈希只生成候选，不会自动删除")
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

        self.scan_button = QPushButton("扫描跨站点相似图片")
        self.scan_button.setObjectName("primaryBtn")
        self.scan_button.clicked.connect(self.start_scan)
        toolbar.addWidget(self.scan_button)

        self.stop_button = QPushButton("停止扫描")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_scan)
        toolbar.addWidget(self.stop_button)

        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(lambda: self.refresh_groups_async())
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
        self.groups_layout = QVBoxLayout()
        self.groups_layout.setSpacing(12)
        self.content_layout.addLayout(self.groups_layout)
        self.load_more_button = QPushButton("加载更多")
        self.load_more_button.clicked.connect(self.load_more_groups)
        self.load_more_button.setVisible(False)
        self.content_layout.addWidget(self.load_more_button)
        self.content_layout.addStretch()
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

    def refresh_groups_async(self, status_message=None):
        if self._shutting_down:
            return
        if status_message is not None:
            self._status_after_refresh = status_message
        self._refresh_request_id += 1
        self._refresh_pending = True
        self._start_refresh_worker()

    def _start_refresh_worker(self):
        if self._shutting_down:
            return
        if self._refresh_worker is not None:
            return
        if not self._refresh_pending:
            return
        self._refresh_pending = False
        worker = _RefreshGroupsWorker(
            self.db, self._refresh_request_id, self
        )
        worker.loaded.connect(self._on_groups_loaded)
        worker.failed.connect(self._on_groups_failed)
        worker.finished.connect(self._on_refresh_worker_finished)
        self._refresh_worker = worker
        self._set_status("正在刷新查重候选…")
        worker.start()

    def _on_groups_loaded(self, request_id, groups, missing):
        if self._shutting_down or int(request_id) != self._refresh_request_id:
            return
        self._update_scan_button(missing)
        threshold = int(self.threshold_spin.value())
        self.groups = [
            group for group in groups
            if int(group.get("distance", 0) or 0) <= threshold
        ]
        self._render_limit = GROUP_PAGE_SIZE
        self._render_groups()
        status = self._status_after_refresh
        self._status_after_refresh = None
        if status:
            self._set_status(status)
        elif not self.groups:
            self._set_status("暂无待处理候选")
        else:
            self._set_status(f"待处理 {len(self.groups)} 组")

    def _on_groups_failed(self, request_id, message):
        if self._shutting_down or int(request_id) != self._refresh_request_id:
            return
        self._status_after_refresh = None
        self.groups = []
        self._render_groups()
        self._set_status(f"刷新失败：{message}")

    def _on_refresh_worker_finished(self):
        worker = self._refresh_worker
        self._refresh_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._shutting_down:
            return
        if self._refresh_pending:
            self._start_refresh_worker()

    def is_refreshing(self):
        if self._refresh_pending:
            return True
        worker = self._refresh_worker
        return worker is not None and worker.isRunning()

    def refresh_groups(self):
        """Synchronous compatibility path; UI interactions use the async one."""
        if self._shutting_down:
            return
        try:
            groups = self.db.get_pending_duplicate_groups()
            try:
                missing = len(self.db.get_images_missing_hashes())
            except Exception:
                missing = -1
        except Exception as exc:
            self._update_scan_button()
            self.groups = []
            self._render_groups()
            self._set_status(f"刷新失败：{exc}")
            return
        self._update_scan_button(missing)
        threshold = int(self.threshold_spin.value())
        self.groups = [
            group for group in groups
            if int(group.get("distance", 0) or 0) <= threshold
        ]
        self._render_limit = GROUP_PAGE_SIZE
        self._render_groups()
        status = self._status_after_refresh
        self._status_after_refresh = None
        if status:
            self._set_status(status)
        elif not self.groups:
            self._set_status("暂无待处理候选")
        else:
            self._set_status(f"待处理 {len(self.groups)} 组")

    def _render_groups(self):
        self._thumb_generation += 1
        self._thumb_labels = {}
        self._thumb_pool.clear()
        self._clear_layout(self.groups_layout)
        self.group_cards = []
        if not self.groups:
            empty = QLabel("暂无待处理跨站点相似图片，点击「扫描跨站点相似图片」")
            empty.setObjectName("duplicateEmptyState")
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(180)
            empty.setProperty("role", "hint")
            self.groups_layout.addWidget(empty)
            self.load_more_button.setVisible(False)
            return

        visible = self.groups[: self._render_limit]
        for group in visible:
            card = self._create_group_card(group)
            self.group_cards.append(card)
            self.groups_layout.addWidget(card)

        remaining = len(self.groups) - len(visible)
        if remaining > 0:
            self.load_more_button.setText(f"加载更多（还有 {remaining} 组）")
            self.load_more_button.setVisible(True)
        else:
            self.load_more_button.setVisible(False)

    def load_more_groups(self):
        if self._render_limit >= len(self.groups):
            return
        self._render_limit += GROUP_PAGE_SIZE
        self._render_groups()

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
        thumb.setFixedSize(THUMB_SIZE, THUMB_SIZE)
        thumb.setAlignment(Qt.AlignCenter)
        path = str(item.get("file_path") or "")
        if not path:
            thumb.setText("文件缺失")
            thumb.setProperty("role", "hint")
        elif path in self._thumb_cache:
            self._thumb_cache.move_to_end(path)
            thumb.setPixmap(self._thumb_cache[path])
        else:
            thumb.setText("加载中…")
            thumb.setProperty("role", "hint")
            self._thumb_labels.setdefault(path, []).append(thumb)
            self._thumb_pool.start(
                _DuplicateThumbTask(
                    self._thumb_generation, path, self._thumb_signals
                )
            )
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

    def _on_thumbnail_loaded(self, generation, path, image):
        if self._shutting_down or int(generation) != self._thumb_generation:
            return
        labels = self._thumb_labels.pop(path, None) or []
        if image is None or image.isNull():
            for label in labels:
                try:
                    label.setText("文件缺失")
                except RuntimeError:
                    pass
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            return
        self._thumb_cache[path] = pixmap
        self._thumb_cache.move_to_end(path)
        while len(self._thumb_cache) > THUMB_CACHE_MAX:
            self._thumb_cache.popitem(last=False)
        for label in labels:
            try:
                label.setPixmap(pixmap)
            except RuntimeError:
                pass

    def _ignore_group(self, group):
        for pair_id in group.get("pair_ids", []):
            self.db.ignore_duplicate_pair(pair_id)
        self._status_after_refresh = "已忽略该候选组"
        self.refresh_groups_async()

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

        deleted = len(deleted_paths)
        if delete_errors or (expected > 0 and deleted == 0):
            error(
                self,
                "删除失败",
                "删除失败（文件可能被占用或无权限）",
            )
            self._status_after_refresh = "删除失败（文件可能被占用或无权限）"
            self.refresh_groups_async()
            return
        if deleted < expected:
            info(
                self,
                "部分删除失败",
                f"部分删除失败（已删除 {deleted}/{expected} 个文件）",
            )
            self.library_changed.emit()
            self._status_after_refresh = f"部分删除失败（已删除 {deleted}/{expected} 个文件）"
            self.refresh_groups_async()
            return

        self.library_changed.emit()
        self._status_after_refresh = f"已删除 {deleted}/{expected} 个文件"
        self.refresh_groups_async()

    def _on_threshold_changed(self, value):
        threshold = int(value)
        self._config_set("dedup_phash_threshold", threshold)
        self._pending_threshold = threshold
        self._set_status(f"阈值已更新为 {threshold}，正在重建候选…")
        self._threshold_timer.start()

    def _start_pair_rebuild(self):
        if self._shutting_down:
            return
        if self._pair_rebuild_worker is not None:
            return
        threshold = self._pending_threshold
        if threshold is None:
            threshold = int(self.threshold_spin.value())
        self._pending_threshold = None
        worker = PairRebuildWorker(self.db, threshold)
        worker.finished_summary.connect(self._on_pair_rebuild_finished)
        worker.failed.connect(self._on_pair_rebuild_failed)
        worker.finished.connect(self._on_pair_rebuild_worker_finished)
        self._pair_rebuild_worker = worker
        worker.start()

    def _on_pair_rebuild_finished(self, summary):
        if self._shutting_down:
            return
        worker = self._pair_rebuild_worker
        if worker is not None:
            threshold = int(getattr(worker, "threshold", self.threshold_spin.value()))
        else:
            threshold = int(self.threshold_spin.value())
        pending = self._pending_threshold
        if pending is not None and int(pending) != threshold:
            self._status_after_refresh = None
            self._set_status(f"阈值已更新为 {int(pending)}，正在重建候选…")
            return
        self._pending_threshold = None
        self._threshold_timer.stop()
        if summary.get("stopped"):
            self._status_after_refresh = "候选重建已停止"
        else:
            rebuilt = int(summary.get("rebuilt", 0) or 0)
            self._status_after_refresh = (
                f"已更新阈值 {threshold}，已重建候选（{rebuilt} 组）"
            )
        self.refresh_groups_async()

    def _on_pair_rebuild_failed(self, message):
        if self._shutting_down:
            return
        self._pending_threshold = None
        self._threshold_timer.stop()
        self._status_after_refresh = f"阈值已保存，但重建候选失败：{message}"
        self.refresh_groups_async()

    def _on_pair_rebuild_worker_finished(self):
        worker = self._pair_rebuild_worker
        self._pair_rebuild_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._shutting_down:
            return
        if self._pending_threshold is not None:
            self._threshold_timer.stop()
            self._start_pair_rebuild()

    def is_rebuilding_pairs(self):
        if self._threshold_timer.isActive():
            return True
        if self._pending_threshold is not None:
            return True
        worker = self._pair_rebuild_worker
        return worker is not None and worker.isRunning()

    def _update_scan_button(self, missing=None):
        if missing is None or int(missing) < 0:
            try:
                missing = len(self.db.get_images_missing_hashes())
            except Exception:
                missing = 0
        missing = int(missing)
        self.scan_button.setText(
            f"扫描跨站点相似图片 ({missing})" if missing else "扫描跨站点相似图片"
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
        if self._shutting_down:
            return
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
        if summary.get("stopped"):
            message = "扫描已停止"
        else:
            message = (
                f"扫描完成：{summary.get('scanned', 0)} 张，"
                f"新增候选 {summary.get('pairs_added', 0)} 组"
            )
            if summary.get("failed"):
                message += f"，失败 {summary['failed']} 张"
        self._status_after_refresh = message
        self.refresh_groups_async()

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
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return True
        worker = self._pair_rebuild_worker
        return worker is not None and worker.isRunning()

    def shutdown(self):
        self._shutting_down = True
        self._threshold_timer.stop()
        self._pending_threshold = None
        self.stop_scan()
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_worker.wait(3000)
        rebuild_worker = self._pair_rebuild_worker
        if rebuild_worker is not None:
            try:
                rebuild_worker.stop()
            except Exception:
                pass
            if rebuild_worker.isRunning():
                rebuild_worker.wait(3000)
        refresh_worker = self._refresh_worker
        if refresh_worker is not None and refresh_worker.isRunning():
            refresh_worker.wait(3000)
        try:
            self._thumb_pool.clear()
            self._thumb_pool.waitForDone(3000)
        except Exception:
            pass
        self.scan_button.setEnabled(True)
        self.stop_button.setEnabled(False)
