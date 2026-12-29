import time
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.dialogs import ask, error, info
from ui.liquid_glass import LiquidGlassPanel
from workers import (
    AutoDownloadBookmarksWorker,
    AutoDownloadFollowingWorker,
    RepairPlaceholdersWorker,
)


class DownloadManagerWidget(QWidget):
    library_updated = Signal()
    library_dirty = Signal(int)
    progress_changed = Signal(int, int, str)

    MAX_LOG_LINES = 1000
    PROGRESS_THROTTLE_SEC = 0.2

    def __init__(self, registry, db, config, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.db = db
        self.config = config
        self.source_id = "pixiv"
        self._worker = None
        self._loading_options = False
        self._last_progress_emit = 0.0
        self._run_had_changes = False
        self._build_ui()
        self.priv_cb.toggled.connect(self._on_option_widget_changed)
        self.r18_cb.toggled.connect(self._on_option_widget_changed)
        self.max_pages_spin.valueChanged.connect(self._on_option_widget_changed)

    def _on_option_widget_changed(self, *_args):
        if self._loading_options:
            return
        self._persist_options()

    def _persist_options(self):
        """Keep the download options as the single source of truth in config."""
        self.config.set("include_private_following", self.priv_cb.isChecked(), auto_save=False)
        self.config.set("include_r18", self.r18_cb.isChecked(), auto_save=False)
        self.config.set("max_pages_per_artist", int(self.max_pages_spin.value()), auto_save=True)

    def reload_options_from_config(self):
        """Refresh the visible controls after settings were changed elsewhere."""
        self._loading_options = True
        try:
            self.priv_cb.setChecked(bool(self.config.get("include_private_following", True)))
            self.r18_cb.setChecked(bool(self.config.get("include_r18", True)))
            self.max_pages_spin.setValue(int(self.config.get("max_pages_per_artist", 0) or 0))
        finally:
            self._loading_options = False

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        intro = LiquidGlassPanel(
            self, radius=22, tone="hero", blur=20, object_name="introPanel"
        )
        intro_layout = QVBoxLayout(intro)
        intro_layout.setContentsMargins(22, 18, 22, 18)
        intro_layout.setSpacing(10)

        title = QLabel("自动下载关注画师与我的收藏")
        title.setProperty("role", "title")
        intro_layout.addWidget(title)

        desc = QLabel(
            "支持一键自动下载你在 Pixiv 关注的全部画师作品，或一键自动下载你的全部线上收藏（小红心）。"
            "下载时会同步写入 Pixiv 标签并自动跳过已下载文件，支持增量同步。"
        )
        desc.setWordWrap(True)
        desc.setProperty("role", "body")
        self.intro_desc = desc
        intro_layout.addWidget(desc)

        opts = QHBoxLayout()
        opts.setSpacing(18)
        self.priv_cb = QCheckBox("包含私密关注的画师")
        self.priv_cb.setChecked(bool(self.config.get("include_private_following", True)))
        opts.addWidget(self.priv_cb)

        self.r18_cb = QCheckBox("包含 R-18 作品")
        self.r18_cb.setChecked(bool(self.config.get("include_r18", True)))
        opts.addWidget(self.r18_cb)

        opts.addWidget(QLabel("最大翻页数："))
        self.max_pages_spin = QSpinBox()
        self.max_pages_spin.setRange(0, 500)
        self.max_pages_spin.setValue(int(self.config.get("max_pages_per_artist", 0)))
        self.max_pages_spin.setSpecialValueText("0（全部下载）")
        opts.addWidget(self.max_pages_spin)
        opts.addStretch()
        intro_layout.addLayout(opts)
        root.addWidget(intro)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.setContentsMargins(2, 0, 2, 0)
        self.start_btn = QPushButton("开始自动下载全部关注画师")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.clicked.connect(self.start_sync)
        btn_row.addWidget(self.start_btn)

        self.start_bm_btn = QPushButton("♥ 开始自动下载我的收藏")
        self.start_bm_btn.setProperty("variant", "pink")
        self.start_bm_btn.clicked.connect(self.start_bookmarks_sync)
        btn_row.addWidget(self.start_bm_btn)

        self.repair_btn = QPushButton("🔍 检测并修复占位图")
        self.repair_btn.setToolTip(
            "扫描已下载图片中的「削除済み / 表示できません / マイピク限定」占位图：\n"
            "实际有图会重新下载真实原图，确认不存在则删除记录与文件。"
        )
        self.repair_btn.clicked.connect(self.start_repair_placeholders)
        btn_row.addWidget(self.repair_btn)

        self.stop_btn = QPushButton("停止任务")
        self.stop_btn.setObjectName("dangerBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_sync)
        btn_row.addWidget(self.stop_btn)

        clear_btn = QPushButton("清空日志")
        clear_btn.clicked.connect(lambda: self.log_view.clear())
        btn_row.addWidget(clear_btn)
        btn_row.addStretch()
        root.addLayout(btn_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("taskProgress")
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("等待开始…")
        self.progress_bar.setMinimumHeight(18)
        root.addWidget(self.progress_bar)

        log_panel = LiquidGlassPanel(
            self, radius=18, tone="panel", blur=18, object_name="logPanel"
        )
        log_layout = QVBoxLayout(log_panel)
        log_layout.setContentsMargins(10, 10, 10, 10)
        log_layout.setSpacing(0)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logConsole")
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("同步日志将显示在这里…")
        self.log_view.setMaximumBlockCount(self.MAX_LOG_LINES)
        log_layout.addWidget(self.log_view, 1)
        root.addWidget(log_panel, 1)

    def _set_running_ui(self, running: bool):
        supported = self._auto_supported()
        repair_supported = self._repair_supported()
        self.start_btn.setEnabled(supported and not running)
        self.start_bm_btn.setEnabled(supported and not running)
        self.repair_btn.setEnabled(repair_supported and not running)
        self.stop_btn.setEnabled(running)

    def _active_provider(self):
        return self.registry.get(self.source_id)

    def _auto_supported(self) -> bool:
        provider = self._active_provider()
        return bool(provider and getattr(provider, "supports_auto_download", False))

    def _repair_supported(self) -> bool:
        provider = self._active_provider()
        return bool(
            provider and getattr(provider, "supports_placeholder_repair", False)
        )

    def set_source(self, source_id: str):
        self.source_id = source_id or "pixiv"
        provider = self._active_provider()
        name = provider.display_name if provider else self.source_id
        supported = self._auto_supported()
        if supported:
            self.intro_desc.setText(
                f"支持一键自动下载你在 {name} 关注的全部画师作品，或一键自动下载你的全部线上收藏。"
                "下载时会同步写入标签并自动跳过已下载文件，支持增量同步。"
            )
        else:
            self.intro_desc.setText(
                f"当前站点「{name}」暂不支持自动同步关注/收藏；"
                "可在「在线探索」中浏览并单张下载作品，下载内容会归档到本地资料库的对应站点下。"
            )
        self._set_running_ui(self.is_running())

    def start_sync(self):
        provider = self._active_provider()
        if not provider or not getattr(provider, "supports_auto_download", False):
            info(self, "提示", "当前站点暂不支持自动下载关注画师。")
            return
        if not provider.is_logged_in:
            info(self, "需要登录", f"请先点击左下角登录 {provider.display_name} 账号。")
            return

        self._reset_run_state()
        self._persist_options()
        self._save_pending_task(
            "following",
            include_private=self.priv_cb.isChecked(),
            include_r18=self.r18_cb.isChecked(),
            max_pages=self.max_pages_spin.value(),
        )
        self._set_running_ui(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("正在初始化关注画师同步…")

        self._worker = AutoDownloadFollowingWorker(
            client=provider,
            db=self.db,
            config=self.config,
            include_private=self.priv_cb.isChecked(),
            include_r18=self.r18_cb.isChecked(),
            max_pages_per_artist=self.max_pages_spin.value(),
        )
        self._worker.log_msg.connect(self._append_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.illust_saved.connect(self._on_illust_saved)
        self._worker.finished_summary.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def start_bookmarks_sync(self):
        provider = self._active_provider()
        if not provider or not getattr(provider, "supports_auto_download", False):
            info(self, "提示", "当前站点暂不支持自动下载收藏。")
            return
        if not provider.is_logged_in:
            info(self, "需要登录", f"请先点击左下角登录 {provider.display_name} 账号。")
            return

        self._reset_run_state()
        self._persist_options()
        self._save_pending_task(
            "bookmarks",
            include_private=self.priv_cb.isChecked(),
            include_r18=self.r18_cb.isChecked(),
            max_pages=self.max_pages_spin.value(),
        )
        self._set_running_ui(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("正在初始化收藏下载…")

        self._worker = AutoDownloadBookmarksWorker(
            client=provider,
            db=self.db,
            config=self.config,
            include_r18=self.r18_cb.isChecked(),
            max_pages=self.max_pages_spin.value(),
        )
        self._worker.log_msg.connect(self._append_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.illust_saved.connect(self._on_illust_saved)
        self._worker.finished_summary.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def start_repair_placeholders(self):
        provider = self._active_provider()
        if not provider or not getattr(provider, "supports_placeholder_repair", False):
            info(self, "提示", "当前站点暂不支持占位图修复。")
            return
        if not provider.is_logged_in:
            info(self, "需要登录", f"请先点击左下角登录 {provider.display_name} 账号。")
            return
        if self.is_running():
            return

        suspects = self.db.get_suspect_placeholder_illusts()
        if not suspects:
            info(
                self, "检查完成", "本地图库未发现疑似占位图或异常记录！"
            )
            return

        if not ask(
            self,
            "检测并修复占位图",
            f"在本地检测到 {len(suspects)} 件疑似占位图 / 异常作品。\n"
            "将逐个向 Pixiv 校验（含网页端兜底）：\n"
            "• 实际有图 → 删除旧占位图并重新下载真实原图\n"
            "• 确认已删除/私密/受限 → 删除本地占位图文件与记录\n"
            "• 网络错误 → 保留原文件，绝不误删\n\n"
            "是否立即开始？",
            ok_text="开始修复",
        ):
            return

        self._reset_run_state()
        self._set_running_ui(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("正在扫描并修复占位图…")

        self._worker = RepairPlaceholdersWorker(
            client=provider,
            db=self.db,
            config=self.config,
            delay=float(self.config.get("request_delay_sec", 0.4)),
        )
        self._worker.log_msg.connect(self._append_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.illust_saved.connect(self._on_illust_saved)
        self._worker.finished_summary.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def stop_sync(self):
        self._clear_pending_task()
        if self._worker and self._worker.isRunning():
            self._worker.stop()
            self._append_log("正在请求停止，将在当前图片下载完成后退出…")

    def _append_log(self, msg: str):
        self.log_view.appendPlainText(msg)

    def _reset_run_state(self):
        self._run_had_changes = False
        self._last_progress_emit = 0.0

    def _on_illust_saved(self, illust_id: int):
        self._run_had_changes = True
        self.library_dirty.emit(int(illust_id))

    def _on_progress(self, cur: int, total: int, label: str):
        now = time.monotonic()
        is_final = total <= 0 or cur >= total
        if not is_final and now - self._last_progress_emit < self.PROGRESS_THROTTLE_SEC:
            return
        self._last_progress_emit = now
        if total > 0:
            pct = int(cur * 100 / total)
            self.progress_bar.setValue(pct)
        self.progress_bar.setFormat(label)
        self.progress_changed.emit(cur, total, label)

    def _on_finished(self, summary: dict):
        if summary.get("mode") != "repair":
            self._clear_pending_task()
        self._set_running_ui(False)
        self._last_progress_emit = 0.0
        status_text = "已停止" if summary.get("stopped") else "同步完成"
        self.progress_bar.setFormat(status_text)
        if summary.get("mode") == "repair":
            self._append_log(
                f"=== 占位图修复{status_text} === 检查 {summary.get('checked', 0)} 件 | "
                f"重新下载修复 {summary.get('repaired', 0)} 件 | 删除无效占位图 {summary.get('deleted', 0)} 件 | "
                f"跳过 {summary.get('skipped', 0)} 件 | 失败 {summary.get('errors', 0)} 件"
            )
        elif summary.get("mode") == "bookmarks":
            self._append_log(
                f"=== 收藏{status_text} === 扫描作品 {summary.get('works', 0)} 件 | "
                f"新下载 {summary['downloaded']} 张 | 跳过 {summary['skipped']} 张 | 失败 {summary['errors']} 次"
            )
        else:
            self._append_log(
                f"=== {status_text} === 画师 {summary['artists']} 位 | "
                f"新下载 {summary['downloaded']} 张 | 跳过 {summary['skipped']} 张 | 失败 {summary['errors']} 次"
            )
        self.progress_changed.emit(0, 0, status_text)
        self.library_updated.emit()
        self._run_had_changes = False

    def _on_failed(self, err: str):
        self._set_running_ui(False)
        self._last_progress_emit = 0.0
        self.progress_bar.setFormat("任务出错")
        self._append_log(f"错误：{err}")
        if self._run_had_changes:
            self.library_updated.emit()
        self._run_had_changes = False
        error(self, "同步失败", err)

    def is_running(self) -> bool:
        return bool(self._worker is not None and self._worker.isRunning())

    def running_mode(self) -> str:
        if not self.is_running():
            return ""
        if isinstance(self._worker, AutoDownloadBookmarksWorker):
            return "bookmarks"
        if isinstance(self._worker, AutoDownloadFollowingWorker):
            return "following"
        return "other"

    def enqueue_priority_download(self, illust: dict) -> bool:
        if not self.is_running():
            return False
        if hasattr(self._worker, "enqueue_priority"):
            self._worker.enqueue_priority(illust)
            self._append_log(
                f"⚡ 已插队放到队列最前面：#{illust['illust_id']} 《{illust.get('title', '')}》"
            )
            return True
        return False

    def _save_pending_task(
        self,
        mode: str,
        include_private: bool = True,
        include_r18: bool = True,
        max_pages: int = 0,
        priority_queue=None,
    ):
        self.config.set(
            "pending_download_task",
            {
                "mode": mode,
                "source_id": self.source_id,
                "include_private": bool(include_private),
                "include_r18": bool(include_r18),
                "max_pages": int(max_pages),
                "priority_queue": list(priority_queue or []),
            },
            auto_save=True,
        )

    def _clear_pending_task(self):
        self.config.set("pending_download_task", None, auto_save=True)

    def snapshot_pending_task(self):
        """Called before app exit/update to persist any queued priority items."""
        if not self.is_running():
            return
        task = self.config.get("pending_download_task")
        if not isinstance(task, dict):
            return
        pq_items = []
        if hasattr(self._worker, "_priority_queue") and hasattr(self._worker, "_pq_lock"):
            with self._worker._pq_lock:
                pq_items = list(self._worker._priority_queue)
        task["priority_queue"] = pq_items
        self.config.set("pending_download_task", task, auto_save=True)

    def shutdown(self, timeout_ms: int = 3000):
        """Gracefully snapshot state and stop any running download worker."""
        self.snapshot_pending_task()
        worker = self._worker
        if worker is not None and worker.isRunning():
            if hasattr(worker, "stop"):
                worker.stop()
            worker.wait(timeout_ms)

    def resume_pending_task_if_any(self) -> bool:
        if self.is_running():
            return False
        task = self.config.get("pending_download_task")
        if not isinstance(task, dict):
            return False
        mode = task.get("mode", "")
        if mode not in ("bookmarks", "following"):
            return False
        source_id = task.get("source_id") or "pixiv"
        provider = self.registry.get(source_id)
        if not provider or not provider.is_logged_in:
            return False
        self.set_source(source_id)

        self.priv_cb.setChecked(bool(task.get("include_private", True)))
        self.r18_cb.setChecked(bool(task.get("include_r18", True)))
        self.max_pages_spin.setValue(int(task.get("max_pages", 0)))

        label = "我的收藏" if mode == "bookmarks" else "全部关注画师"
        self._append_log(
            f"🔄 检测到上次未完成的「{label}」下载任务，正在自动续传（优先检查新收藏/新关注画师）…"
        )
        if mode == "bookmarks":
            self.start_bookmarks_sync()
        else:
            self.start_sync()

        # Restore any previously queued priority items at the very front
        pq = task.get("priority_queue") or []
        if pq and self._worker is not None and hasattr(self._worker, "enqueue_priority"):
            for il in reversed(pq):
                self._worker.enqueue_priority(il)
            self._append_log(f"⚡ 已恢复 {len(pq)} 个优先插队作品至队列最前面。")
        return True
