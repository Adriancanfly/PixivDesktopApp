import webbrowser

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pixiv_client import (
    build_login_url,
    create_pkce_pair,
    exchange_code_for_token,
    extract_code_from_input,
)
from ui.dialogs import error, warn
from ui.glass import GlassDialog
from workers import LoginWorker


class LoginDialog(GlassDialog):
    logged_in = Signal(dict)

    def __init__(self, client, config, parent=None):
        super().__init__(parent, title="登录 Pixiv", resizable=False)
        self.client = client
        self.config = config
        self._code_verifier = ""
        self._worker = None

        self.setMinimumWidth(560)
        self._build_ui()

    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(24, 6, 24, 22)
        layout.setSpacing(14)

        title = QLabel("Pixiv 账号")
        title.setProperty("role", "dialogTitle")
        layout.addWidget(title)

        intro = QLabel(
            "使用官方 OAuth 授权登录，或直接粘贴已有的 Refresh Token。"
            "登录凭证仅保存在本地 data/config.json 中。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("pageSubtitle")
        layout.addWidget(intro)

        # Proxy row
        proxy_row = QHBoxLayout()
        proxy_row.addWidget(QLabel("代理地址（可选）："))
        self.proxy_edit = QLineEdit(self.config.get("proxy", ""))
        self.proxy_edit.setPlaceholderText("例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:7890")
        proxy_row.addWidget(self.proxy_edit)
        layout.addLayout(proxy_row)

        tabs = QTabWidget()

        # Tab 1: OAuth PKCE browser login
        pkce_tab = QWidget()
        pkce_layout = QVBoxLayout(pkce_tab)
        pkce_layout.setSpacing(10)

        guide = QLabel(
            "步骤：\n"
            "1. 点击下方「打开 Pixiv 网页登录」，在浏览器完成登录。\n"
            "2. 登录成功后按 F12 打开开发者工具 → Network（网络），"
            "找到 callback?code=... 请求，复制 code 参数（或整条链接）。\n"
            "3. 粘贴到下方输入框并点击「换取 Token 并登录」。"
        )
        guide.setWordWrap(True)
        guide.setProperty("role", "body")
        pkce_layout.addWidget(guide)

        open_btn = QPushButton("打开 Pixiv 网页登录")
        open_btn.setObjectName("primaryBtn")
        open_btn.clicked.connect(self._open_oauth_page)
        pkce_layout.addWidget(open_btn)

        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("粘贴授权 code 或包含 code=... 的回调 URL")
        pkce_layout.addWidget(self.code_edit)

        self.exchange_btn = QPushButton("换取 Token 并登录")
        self.exchange_btn.clicked.connect(self._exchange_code_and_login)
        pkce_layout.addWidget(self.exchange_btn)
        pkce_layout.addStretch()

        tabs.addTab(pkce_tab, "网页授权登录 (推荐)")

        # Tab 2: Direct refresh_token
        token_tab = QWidget()
        token_layout = QFormLayout(token_tab)
        self.token_edit = QLineEdit(self.config.get("refresh_token", ""))
        self.token_edit.setPlaceholderText("粘贴 Pixiv refresh_token")
        self.token_edit.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        token_layout.addRow("Refresh Token：", self.token_edit)

        self.token_login_btn = QPushButton("使用 Refresh Token 登录")
        self.token_login_btn.setObjectName("primaryBtn")
        self.token_login_btn.clicked.connect(self._login_with_token)
        token_layout.addRow("", self.token_login_btn)

        tabs.addTab(token_tab, "Refresh Token 登录")
        layout.addWidget(tabs)

        self.status_label = QLabel("")
        self.status_label.setProperty("role", "muted")
        navigation_hint = QLabel("提示：登录凭证仅保存在本地，不会上传。")
        navigation_hint.setProperty("role", "hint")
        layout.addWidget(self.status_label)
        layout.addWidget(navigation_hint)

    def _open_oauth_page(self):
        verifier, challenge = create_pkce_pair()
        self._code_verifier = verifier
        url = build_login_url(challenge)
        webbrowser.open(url)
        self.status_label.setText("已在默认浏览器打开 Pixiv 登录页，请完成授权后粘贴 code。")

    def _exchange_code_and_login(self):
        if not self._code_verifier:
            warn(self, "提示", "请先点击「打开 Pixiv 网页登录」。")
            return
        code = extract_code_from_input(self.code_edit.text())
        if not code:
            warn(self, "提示", "请粘贴有效的授权 code 或回调链接。")
            return
        proxy = self.proxy_edit.text().strip()
        self.config.set("proxy", proxy)
        self.status_label.setText("正在换取 Refresh Token…")
        self.exchange_btn.setEnabled(False)
        try:
            token_data = exchange_code_for_token(code, self._code_verifier, proxy=proxy)
            rt = token_data.get("refresh_token") or ""
            if not rt:
                raise RuntimeError(f"未返回 refresh_token: {token_data}")
            self.token_edit.setText(rt)
            self._start_login_worker(rt, proxy)
        except Exception as e:
            self.exchange_btn.setEnabled(True)
            self.status_label.setText("")
            error(self, "换取 Token 失败", str(e))

    def _login_with_token(self):
        rt = self.token_edit.text().strip()
        proxy = self.proxy_edit.text().strip()
        if not rt:
            warn(self, "提示", "请输入 Refresh Token。")
            return
        self.config.set("proxy", proxy)
        self._start_login_worker(rt, proxy)

    def _start_login_worker(self, rt: str, proxy: str):
        self.status_label.setText("正在登录 Pixiv…")
        self.token_login_btn.setEnabled(False)
        self.exchange_btn.setEnabled(False)
        self._worker = LoginWorker(self.client, rt, proxy)
        self._worker.finished_ok.connect(self._on_login_ok)
        self._worker.failed.connect(self._on_login_failed)
        self._worker.start()

    def _on_login_ok(self, info: dict):
        self.config.set("refresh_token", info["refresh_token"], auto_save=False)
        self.config.set("user_id", info["user_id"], auto_save=False)
        self.config.set("user_name", info["user_name"], auto_save=False)
        self.config.set("user_account", info["user_account"], auto_save=True)
        self.logged_in.emit(info)
        self.accept()

    def _on_login_failed(self, err: str):
        self.token_login_btn.setEnabled(True)
        self.exchange_btn.setEnabled(True)
        self.status_label.setText("")
        error(self, "登录失败", f"无法登录 Pixiv：\n{err}")
