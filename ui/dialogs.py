"""Unified glass-styled message boxes replacing raw QMessageBox calls."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton

from .glass import GlassDialog

_KIND = {
    "info": ("i", "info"),
    "success": ("✓", "success"),
    "warning": ("!", "warning"),
    "question": ("?", "question"),
    "error": ("×", "error"),
}


class MessageDialog(GlassDialog):
    def __init__(self, parent, title: str, text: str, kind: str = "info",
                 confirm: bool = False, ok_text: str = "确定", cancel_text: str = "取消"):
        super().__init__(parent, title=title, resizable=False)
        self.setModal(True)
        self.set_body_margins(24, 10, 24, 22)
        self.body_layout.setSpacing(18)
        style_kind = "error" if kind == "critical" else ("question" if confirm else kind)
        symbol, _ = _KIND.get(style_kind, _KIND["info"])

        row = QHBoxLayout()
        row.setSpacing(14)
        icon = QLabel(symbol)
        icon.setObjectName("msgIcon")
        icon.setProperty("kind", style_kind)
        icon.setFixedSize(38, 38)
        icon.setAlignment(Qt.AlignCenter)
        row.addWidget(icon, 0, Qt.AlignTop)

        label = QLabel(text)
        label.setObjectName("msgText")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setMinimumWidth(300)
        label.setMaximumWidth(460)
        row.addWidget(label, 1)
        self.body_layout.addLayout(row)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch()
        if confirm:
            cancel = QPushButton(cancel_text)
            cancel.clicked.connect(self.reject)
            buttons.addWidget(cancel)
        ok = QPushButton(ok_text)
        ok.setObjectName("primaryBtn")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(ok)
        self.body_layout.addLayout(buttons)

    @classmethod
    def show_message(cls, parent, title, text, kind="info"):
        dlg = cls(parent, title, text, kind=kind)
        dlg.exec()
        return dlg

    @classmethod
    def ask(cls, parent, title, text, ok_text="确定", cancel_text="取消") -> bool:
        dlg = cls(parent, title, text, kind="question", confirm=True,
                  ok_text=ok_text, cancel_text=cancel_text)
        return dlg.exec() == QDialog.Accepted


def info(parent, title: str, text: str):
    return MessageDialog.show_message(parent, title, text, kind="info")


def success(parent, title: str, text: str):
    return MessageDialog.show_message(parent, title, text, kind="success")


def warn(parent, title: str, text: str):
    return MessageDialog.show_message(parent, title, text, kind="warning")


def error(parent, title: str, text: str):
    return MessageDialog.show_message(parent, title, text, kind="error")


def ask(parent, title: str, text: str, ok_text: str = "确定", cancel_text: str = "取消") -> bool:
    return MessageDialog.ask(parent, title, text, ok_text=ok_text, cancel_text=cancel_text)


def confirm(parent, title: str, text: str, ok_text: str = "确定", cancel_text: str = "取消") -> bool:
    return MessageDialog.ask(parent, title, text, ok_text=ok_text, cancel_text=cancel_text)
