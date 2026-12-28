from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from ui.dialogs import error
from ui.glass import GlassDialog


class _BooruLoginWorker(QThread):
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, provider, username: str, password: str):
        super().__init__()
        self.provider = provider
        self.username = username
        self.password = password

    def run(self):
        try:
            self.finished_ok.emit(self.provider.login(self.username, self.password))
        except Exception as e:
            self.failed.emit(str(e))


class BooruLoginDialog(GlassDialog):
    """Reusable username/password login dialog for booru-style providers."""

    logged_in = Signal(dict)

    def __init__(self, provider, account_config, parent=None):
        super().__init__(
            parent, title=f"登录 {provider.display_name}", resizable=False
        )
        self.provider = provider
        self.config = account_config
        self._worker = None
        self.setMinimumWidth(480)
        self._build_ui()

    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(24, 6, 24, 22)
        layout.setSpacing(12)

        title = QLabel(f"{self.provider.display_name} 账号")
        title.setProperty("role", "dialogTitle")
        layout.addWidget(title)

        intro = QLabel(
            "使用站点账号密码登录（登录页无验证码）。\n"
            "程序会自动完成站点人机验证并保存登录 Cookie；登录后可浏览包含 R-18 的完整内容。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("pageSubtitle")
        layout.addWidget(intro)

        form = QFormLayout()
        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("用户名")
        self.user_edit.setText(str(self.config.get("user_name", "") or ""))
        form.addRow("用户名：", self.user_edit)

        self.pass_edit = QLineEdit()
        self.pass_edit.setPlaceholderText("密码（仅用于本次登录，不会保存明文）")
        self.pass_edit.setEchoMode(QLineEdit.Password)
        self.pass_edit.returnPressed.connect(self._do_login)
        form.addRow("密码：", self.pass_edit)
        layout.addLayout(form)

        self.login_btn = QPushButton("登录")
        self.login_btn.setObjectName("primaryBtn")
        self.login_btn.setCursor(self.cursor())
        self.login_btn.clicked.connect(self._do_login)
        layout.addWidget(self.login_btn)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        layout.addWidget(self.status_label)

        hint = QLabel("提示：仅保存登录后的 Cookie 与用户名，密码不会写入本地配置。")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def _do_login(self):
        if self._worker is not None and self._worker.isRunning():
            return
        username = self.user_edit.text().strip()
        password = self.pass_edit.text()
        if not username or not password:
            error(self, "提示", "请输入用户名和密码。")
            return
        self.login_btn.setEnabled(False)
        self.user_edit.setEnabled(False)
        self.pass_edit.setEnabled(False)
        self.status_label.setText("正在完成人机验证并登录，可能需要几秒钟…")
        self._worker = _BooruLoginWorker(self.provider, username, password)
        self._worker.finished_ok.connect(self._on_login_ok)
        self._worker.failed.connect(self._on_login_failed)
        self._worker.start()

    def _on_login_ok(self, info: dict):
        self.status_label.setText("登录成功")
        self.logged_in.emit(info)
        self.accept()

    def _on_login_failed(self, err: str):
        self.login_btn.setEnabled(True)
        self.user_edit.setEnabled(True)
        self.pass_edit.setEnabled(True)
        self.status_label.setText("")
        error(self, "登录失败", err)

    def reject(self):
        if self._worker is not None and self._worker.isRunning():
            self.status_label.setText("正在登录中，请稍候…")
            return
        super().reject()
