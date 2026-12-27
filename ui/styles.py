DARK_QSS = """
QWidget {
    color: #f0eff3;
    font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}
QMainWindow { background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
    stop:0 #292a30, stop:1 #191a1e); }
QDialog { background: #232429; }
#appSurface, QLabel { background: transparent; }
#windowTitleBar { background: transparent; }
#windowCaption { color: #a9abb5; font-size: 11px; font-weight: 600; }
QToolButton#windowControl, QToolButton#windowClose {
    background: transparent; border: none; border-radius: 7px; padding: 4px;
}
QToolButton#windowControl:hover { background: rgba(225, 228, 240, 40); }
QToolButton#windowClose:hover { background: #c54d60; }
#sidebar { background: #303139; border: none; border-radius: 14px; }
#brandLabel { color: #f5f4f8; font-size: 19px; font-weight: 700; }
#brandMark { background: #555965; border-radius: 10px; }
#sideCaption { color: #a3a3af; font-size: 11px; font-weight: 600; }
#sideDivider { background: rgba(220, 222, 235, 35); max-height: 1px; }
#pageTitle { color: #faf9fc; font-size: 30px; font-weight: 700; }
#pageSubtitle { color: #b0b0bc; font-size: 13px; }
QPushButton#navBtn, QToolButton#sideAction {
    text-align: left; padding: 10px 12px; border: none;
    border-radius: 9px; background: transparent; color: #d0cfd8; font-size: 14px;
}
QPushButton#navBtn:hover, QToolButton#sideAction:hover { background: rgba(225, 228, 240, 23); color: white; }
QPushButton#navBtn:checked { background: rgba(225, 228, 240, 35); color: #ffffff; font-weight: 600; }
QToolButton#sourceButton, QToolButton#accountButton {
    text-align: left; padding: 10px 24px 10px 10px; background: rgba(225, 228, 240, 20);
    color: #f0eff3; border: none; border-radius: 10px; font-weight: 600;
}
QToolButton#sourceButton:hover, QToolButton#accountButton:hover { background: rgba(225, 228, 240, 36); }
QToolButton::menu-indicator { image: none; width: 0px; }
QMenu { background: #303139; color: #f0eff3; border: 1px solid #454650; padding: 5px; }
QMenu::item { padding: 8px 24px 8px 12px; border-radius: 5px; }
QMenu::item:selected { background: #484a56; color: white; }
QMenu::item:disabled { color: #9999a5; }
QPushButton {
    background: rgba(225, 228, 240, 22); color: #efedf3; border: none;
    border-radius: 9px; padding: 7px 13px;
}
QPushButton:hover { background: rgba(225, 228, 240, 38); }
QPushButton:pressed { background: rgba(225, 228, 240, 52); }
QPushButton:disabled { background: rgba(225, 228, 240, 10); color: #777783; }
QPushButton#primaryBtn { background: #626777; color: white; border: none; font-weight: 600; }
QPushButton#primaryBtn:hover { background: #747b8d; }
QPushButton#dangerBtn { background: #88394b; color: #ffe5eb; border: none; }
QPushButton#tagChip { background: rgba(225, 228, 240, 20); color: #dedde5;
    border: none; border-radius: 12px; padding: 3px 10px; font-size: 12px; }
QPushButton#tagChip:checked { background: #626777; color: white; }
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: rgba(12, 12, 17, 90); color: #f0eff3; border: 1px solid rgba(225, 228, 240, 20);
    border-radius: 9px; padding: 7px 10px; selection-background-color: #626777;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus { border-color: #a4a8b9; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #303139; color: #f0eff3; selection-background-color: #484a56; }
QListWidget { background: rgba(12, 12, 17, 50); border: none; border-radius: 9px; padding: 4px; outline: none; }
QListWidget::item { padding: 6px 8px; border-radius: 6px; }
QListWidget::item:hover { background: rgba(225, 228, 240, 20); }
QListWidget::item:selected { background: rgba(225, 228, 240, 32); color: white; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; border: none; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; border: none; }
QScrollBar::handle:vertical { background: rgba(220, 222, 235, 95); border: none;
    border-radius: 3px; margin: 2px 3px; min-height: 32px; }
QScrollBar::handle:horizontal { background: rgba(220, 222, 235, 95); border: none;
    border-radius: 3px; margin: 3px 2px; min-width: 32px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background: rgba(235, 237, 246, 175); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; background: transparent; border: none; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; background: transparent; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; border: none; }
QSplitter::handle { background: transparent; border: none; image: none; }
QSplitter::handle:horizontal { width: 10px; }
QSplitter::handle:vertical { height: 10px; }
QSplitter::handle:hover { background: rgba(225, 228, 240, 20); border-radius: 4px; }
QFrame#card { background: #282a31; border: none; border-radius: 12px; }
QFrame#card:hover { background: rgba(225, 228, 240, 18); }
QFrame#localTagPanel, QFrame#onlineFilterBar, QFrame#onlineTagPanel, QFrame#onlineArtistHeader {
    background: #292a30; border: none; border-radius: 12px;
}
QProgressBar { background: rgba(12, 12, 17, 90); border: none; border-radius: 6px; text-align: center; color: #f0eff3; }
QProgressBar::chunk { background: #858b9d; border-radius: 5px; }
QTabWidget::pane { border: 1px solid #454650; border-radius: 9px; background: #232429; }
QTabBar::tab { background: #303139; color: #b0b0bc; padding: 9px 16px; border-radius: 6px; }
QTabBar::tab:selected { background: #484a56; color: white; }
QStatusBar { background: transparent; border: none; color: #a9abb5; padding: 2px 8px; }
QStatusBar::item { border: none; }
QSlider::groove:horizontal { height: 5px; background: #454650; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #858b9d; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: #dedfe8; border-radius: 7px; }
"""

GLASS_QSS = """
#sidebar { background: rgba(32, 34, 42, 150); border: 1px solid rgba(230, 233, 245, 35); }
QFrame#card { background: rgba(30, 32, 40, 105); border: 1px solid rgba(230, 233, 245, 22); }
QFrame#card:hover { background: rgba(65, 68, 80, 135); border-color: rgba(230, 233, 245, 55); }
QFrame#localTagPanel, QFrame#onlineFilterBar, QFrame#onlineTagPanel, QFrame#onlineArtistHeader {
    background: rgba(32, 34, 42, 135); border: 1px solid rgba(230, 233, 245, 25);
}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: rgba(20, 22, 30, 135);
}
"""


def apply_glass_style(enabled):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None or app.property("galleryGlass") == bool(enabled):
        return
    app.setProperty("galleryGlass", bool(enabled))
    app.setStyleSheet(DARK_QSS + (GLASS_QSS if enabled else ""))
