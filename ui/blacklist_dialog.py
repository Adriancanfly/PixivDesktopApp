from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from ui.dialogs import error
from ui.glass import GlassDialog


class _BlacklistWorker(QThread):
    finished_ok = Signal(list, str)
    failed = Signal(str)

    def __init__(self, provider, action: str, tags=None):
        super().__init__()
        self.provider = provider
        self.action = action
        self.tags = tags

    def run(self):
        try:
            if self.action == "fetch":
                tags = self.provider.fetch_site_blacklist()
                self.finished_ok.emit(list(tags), "已从站点同步标签黑名单")
            else:
                tags = self.provider.update_site_blacklist(self.tags or [])
                self.finished_ok.emit(list(tags), "已保存并同步到站点")
        except Exception as e:
            self.failed.emit(str(e))


class BlacklistDialog(GlassDialog):
    """Edit per-site tag blacklist and sync it with the website settings."""

    saved = Signal(list)

    def __init__(self, provider, parent=None):
        super().__init__(
            parent, title=f"{provider.display_name} 标签黑名单", resizable=True
        )
        self.provider = provider
        self._worker = None
        self.setMinimumSize(540, 470)
        self._build_ui()
        self._load_local()

    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(24, 8, 24, 20)
        layout.setSpacing(10)

        title = QLabel("标签黑名单（在线标签排除）")
        title.setProperty("role", "dialogTitle")
        layout.addWidget(title)

        intro = QLabel(
            "每行一个标签。启用后，仅在线浏览列表会排除包含这些标签的作品；"
            "自动下载与画师批量下载不会应用黑名单。"
            "登录后可与站点 Settings → Blacklisted tags 双向同步。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("pageSubtitle")
        layout.addWidget(intro)

        self.enabled_cb = QCheckBox("启用标签黑名单（仅在线浏览过滤，不影响自动下载）")
        try:
            self.enabled_cb.setChecked(bool(self.provider.is_blacklist_enabled()))
        except Exception:
            self.enabled_cb.setChecked(True)
        self.enabled_cb.toggled.connect(self._on_enabled_toggled)
        layout.addWidget(self.enabled_cb)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("每行一个标签，例如：\nguro\nscat\nai-generated")
        self.editor.setMinimumHeight(210)
        layout.addWidget(self.editor, 1)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        layout.addWidget(self.status_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.fetch_btn = QPushButton("从站点同步")
        self.fetch_btn.clicked.connect(self._fetch_from_site)
        row.addWidget(self.fetch_btn)
        row.addStretch()
        self.local_btn = QPushButton("仅保存本地")
        self.local_btn.clicked.connect(self._save_local)
        row.addWidget(self.local_btn)
        self.sync_btn = QPushButton("保存并同步到站点")
        self.sync_btn.setObjectName("primaryBtn")
        self.sync_btn.clicked.connect(self._save_and_sync)
        row.addWidget(self.sync_btn)
        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.accept)
        row.addWidget(self.close_btn)
        layout.addLayout(row)

        self.hint_label = QLabel("")
        self.hint_label.setProperty("role", "hint")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        if not self.provider.is_logged_in:
            self.fetch_btn.setEnabled(False)
            self.sync_btn.setEnabled(False)
            self.hint_label.setText(
                "当前未登录站点账号：可手动编辑并「仅保存本地」；登录后可同步站点黑名单。"
            )
        else:
            self.hint_label.setText(
                "提示：「从站点同步」会覆盖本地列表；「保存并同步到站点」会更新网站 Settings 中的 Blacklisted tags。"
            )

    def _load_local(self):
        tags = self.provider.get_blacklist_tags()
        self.editor.setPlainText("\n".join(tags))
        self.status_label.setText(f"本地已缓存 {len(tags)} 个黑名单标签")

    def _read_tags(self):
        return [ln.strip() for ln in self.editor.toPlainText().splitlines() if ln.strip()]

    def _set_busy(self, busy: bool):
        for btn in (self.fetch_btn, self.local_btn, self.sync_btn, self.close_btn):
            btn.setEnabled(not busy)
        self.enabled_cb.setEnabled(not busy)
        if not busy and not self.provider.is_logged_in:
            self.fetch_btn.setEnabled(False)
            self.sync_btn.setEnabled(False)

    def _on_enabled_toggled(self, checked: bool):
        try:
            self.provider.set_blacklist_enabled(bool(checked))
        except Exception as e:
            error(self, "保存失败", str(e))
            return
        tags = list(self.provider.get_blacklist_tags())
        state = "已启用" if checked else "已关闭"
        self.status_label.setText(f"黑名单{state}（本地已缓存 {len(tags)} 个标签）")
        self.saved.emit(tags)

    def _fetch_from_site(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_busy(True)
        self.status_label.setText("正在从站点读取黑名单…")
        self._worker = _BlacklistWorker(self.provider, "fetch")
        self._worker.finished_ok.connect(self._on_worker_ok)
        self._worker.failed.connect(self._on_worker_failed)
        self._worker.start()

    def _save_local(self):
        tags = self._read_tags()
        try:
            self.provider.set_blacklist_tags(tags)
            cleaned = self.provider.get_blacklist_tags() or tags
        except Exception as e:
            error(self, "保存失败", str(e))
            return
        self.status_label.setText(f"已保存到本地（{len(cleaned)} 个标签）")
        self.saved.emit(list(cleaned))

    def _save_and_sync(self):
        if self._worker is not None and self._worker.isRunning():
            return
        tags = self._read_tags()
        self._set_busy(True)
        self.status_label.setText("正在保存并同步到站点…")
        self._worker = _BlacklistWorker(self.provider, "update", tags)
        self._worker.finished_ok.connect(self._on_worker_ok)
        self._worker.failed.connect(self._on_worker_failed)
        self._worker.start()

    def _on_worker_ok(self, tags, message: str):
        self._set_busy(False)
        self.editor.setPlainText("\n".join(tags))
        self.status_label.setText(f"{message}（{len(tags)} 个标签）")
        self.saved.emit(list(tags))

    def _on_worker_failed(self, err: str):
        self._set_busy(False)
        self.status_label.setText("操作失败")
        error(self, "黑名单操作失败", err)

    def reject(self):
        if self._worker is not None and self._worker.isRunning():
            self.status_label.setText("正在与站点同步，请稍候…")
            return
        super().reject()
