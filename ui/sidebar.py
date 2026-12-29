from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSizePolicy, QToolButton, QVBoxLayout,
)

from .liquid_glass import LiquidGlassPanel
from .music_icons import music_icon


class SidebarMenuButton(QToolButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#b9bdca"), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 16, self.height() // 2
        painter.drawLine(x - 3, y - 1, x, y + 2)
        painter.drawLine(x, y + 2, x + 3, y - 1)


class NavigationSidebar(LiquidGlassPanel):
    page_changed = Signal(int)
    source_changed = Signal(str)
    login_requested = Signal(str)
    settings_requested = Signal()
    update_requested = Signal()
    rollback_requested = Signal()

    def __init__(self, registry, config, source_id, parent=None):
        super().__init__(
            parent, radius=24, tone="sidebar", blur=24, object_name="sidebar"
        )
        self.registry = registry
        self.config = config
        self.source_id = source_id
        self.setFixedWidth(236)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 20, 16, 16)
        layout.setSpacing(8)

        brand = QHBoxLayout()
        brand.setSpacing(12)
        mark = QLabel()
        mark.setObjectName("brandMark")
        mark.setFixedSize(42, 42)
        mark.setAlignment(Qt.AlignCenter)
        mark.setPixmap(music_icon("brand", "#ffffff").pixmap(24, 24))
        brand.addWidget(mark)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        title = QLabel("画廊")
        title.setObjectName("brandLabel")
        brand_text.addWidget(title)
        subtitle = QLabel("ART GALLERY")
        subtitle.setObjectName("brandSub")
        brand_text.addWidget(subtitle)
        brand.addLayout(brand_text)
        brand.addStretch()
        layout.addLayout(brand)
        layout.addSpacing(18)

        layout.addWidget(self._caption("站点"))
        self.source_button = self._menu_button("sourceButton", "source")
        self.source_menu = QMenu(self.source_button)
        self.source_button.setMenu(self.source_menu)
        self.source_button.setPopupMode(QToolButton.InstantPopup)
        self.source_menu.aboutToShow.connect(self._populate_sources)
        layout.addWidget(self.source_button)
        layout.addSpacing(14)
        layout.addWidget(self._caption("浏览"))

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.nav_buttons = []
        for index, (label, icon) in enumerate((
            ("本地资料库", "library"), ("在线探索", "explore"),
            ("跨站点查重", "duplicate"), ("自动下载", "download"),
        )):
            button = QPushButton(label)
            button.setObjectName("navBtn")
            button.setCheckable(True)
            button.setIcon(music_icon(icon, "#C2C5D1"))
            button.setIconSize(QSize(19, 19))
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, i=index: self.page_changed.emit(i))
            button.toggled.connect(lambda checked, b=button, n=icon: b.setIcon(
                music_icon(n, "#FFFFFF" if checked else "#C2C5D1")))
            self.group.addButton(button)
            self.nav_buttons.append(button)
            layout.addWidget(button)

        layout.addStretch()
        for label, icon, signal in (
            ("设置", "settings", self.settings_requested),
            ("软件更新", "update", self.update_requested),
            ("版本回退", "rollback", self.rollback_requested),
        ):
            button = QPushButton(label)
            button.setObjectName("navBtn")
            button.setIcon(music_icon(icon, "#C2C5D1"))
            button.setIconSize(QSize(19, 19))
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, s=signal: s.emit())
            layout.addWidget(button)
            if icon == "update":
                self.update_button = button
            elif icon == "rollback":
                self.rollback_button = button

        divider = QFrame()
        divider.setObjectName("sideDivider")
        divider.setFixedHeight(1)
        layout.addSpacing(6)
        layout.addWidget(divider)
        layout.addWidget(self._caption("账号"))
        self.account_button = self._menu_button("accountButton", "account")
        self.account_menu = QMenu(self.account_button)
        self.account_button.setMenu(self.account_menu)
        self.account_button.setPopupMode(QToolButton.InstantPopup)
        self.account_menu.aboutToShow.connect(self._populate_accounts)
        layout.addWidget(self.account_button)
        self.select_page(0)
        self.refresh_source(source_id)

    def _caption(self, text):
        label = QLabel(text)
        label.setObjectName("sideCaption")
        return label

    def _menu_button(self, name, icon):
        button = SidebarMenuButton()
        button.setObjectName(name)
        button.setIcon(music_icon(icon, "#c2c5d1"))
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        button.setCursor(Qt.PointingHandCursor)
        return button

    def _populate_sources(self):
        self.source_menu.clear()
        for provider in self.registry.list_all():
            action = self.source_menu.addAction(provider.display_name)
            action.setCheckable(True)
            action.setChecked(provider.source_id == self.source_id)
            action.triggered.connect(
                lambda _checked=False, sid=provider.source_id: self.source_changed.emit(sid))

    def _populate_accounts(self):
        self.account_menu.clear()
        for provider in self.registry.list_all():
            sid = provider.source_id
            account = self._account_name(sid)
            label = f"{provider.display_name} · {account}" if account else f"{provider.display_name} · 登录"
            action = self.account_menu.addAction(label)
            action.triggered.connect(
                lambda _checked=False, source=sid: self.login_requested.emit(source))

    def _account_name(self, source_id):
        provider = self.registry.get(source_id)
        if not provider or not provider.is_logged_in:
            return ""
        if source_id == "pixiv":
            account = self.config.data
        else:
            account = (self.config.get("source_accounts", {}) or {}).get(source_id, {})
        return account.get("user_name") or account.get("user_account") or "已登录"

    def refresh_source(self, source_id):
        self.source_id = source_id
        provider = self.registry.get(source_id)
        name = provider.display_name if provider else source_id
        self.source_button.setText(name)
        self.source_button.setToolTip("切换站点")
        account = self._account_name(source_id)
        self.account_button.setText(account or "登录账号")
        self.account_button.setToolTip(f"{name} 账号及其他站点账号")

    def select_page(self, index):
        self.nav_buttons[index].setChecked(True)
