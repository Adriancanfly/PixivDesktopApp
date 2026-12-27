DARK_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #202024;
    color: #f4f2f5;
    font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}
QLabel { background: transparent; }
#sidebar { background-color: #29282d; border-right: 1px solid #39383e; }
#brandLabel { color: #faf8fb; font-size: 19px; font-weight: 700; }
#brandMark { background: #fa315a; border-radius: 10px; }
#sideCaption { color: #a29fa8; font-size: 11px; font-weight: 600; }
#sideDivider { background: #414047; max-height: 1px; }
#pageTitle { color: #faf8fb; font-size: 30px; font-weight: 700; }
#pageSubtitle { color: #aaa7b0; font-size: 13px; }
QPushButton#navBtn, QToolButton#sideAction {
    text-align: left; padding: 10px 12px; border: none;
    border-radius: 8px; background: transparent; color: #d5d2da; font-size: 14px;
}
QPushButton#navBtn:hover, QToolButton#sideAction:hover { background: #38373e; color: white; }
QPushButton#navBtn:checked { background: #403038; color: #ff5576; font-weight: 600; }
QToolButton#sourceButton, QToolButton#accountButton {
    text-align: left; padding: 10px; background: #34333a; color: #f3eff5;
    border: 1px solid #44424a; border-radius: 10px; font-weight: 600;
}
QToolButton#sourceButton:hover, QToolButton#accountButton:hover { background: #403d46; }
QToolButton::menu-indicator { image: none; width: 0px; }
QMenu { background: #34333a; color: #f4f2f5; border: 1px solid #4b4952; padding: 5px; }
QMenu::item { padding: 8px 24px 8px 12px; border-radius: 5px; }
QMenu::item:selected { background: #51323e; color: #ff7893; }
QMenu::item:disabled { color: #99969f; }
QPushButton {
    background-color: #35343b; color: #f1eef4; border: 1px solid #45434c;
    border-radius: 8px; padding: 7px 13px;
}
QPushButton:hover { background: #424048; border-color: #57545f; }
QPushButton:pressed { background: #2c2b31; }
QPushButton:disabled { background: #2c2b30; color: #77747e; border-color: #38373e; }
QPushButton#primaryBtn { background: #fa315a; color: white; border: none; font-weight: 600; }
QPushButton#primaryBtn:hover { background: #ff496d; }
QPushButton#dangerBtn { background: #802638; color: #ffe5eb; border: none; }
QPushButton#tagChip { background: #36343d; color: #ddd8e2; border: 1px solid #494650;
    border-radius: 12px; padding: 3px 10px; font-size: 12px; }
QPushButton#tagChip:checked { background: #fa315a; color: white; }
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #2b2a30; color: #f4f2f5; border: 1px solid #414047;
    border-radius: 8px; padding: 7px 10px; selection-background-color: #b92c4a;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus { border-color: #fa315a; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #34333a; color: #f4f2f5; selection-background-color: #51323e; }
QListWidget { background: #28272d; border: 1px solid #3b3942; border-radius: 8px; padding: 4px; outline: none; }
QListWidget::item { padding: 6px 8px; border-radius: 6px; }
QListWidget::item:hover { background: #38363e; }
QListWidget::item:selected { background: #493039; color: #ff6684; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: #202024; width: 8px; margin: 0; }
QScrollBar:horizontal { background: #202024; height: 8px; margin: 0; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: #49464f; border-radius: 4px; min-height: 28px; min-width: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QFrame#card { background: #2c2b31; border: 1px solid #39373f; border-radius: 12px; }
QFrame#card:hover { border-color: #895062; }
QProgressBar { background: #2b2a30; border: 1px solid #414047; border-radius: 6px; text-align: center; color: #f4f2f5; }
QProgressBar::chunk { background: #fa315a; border-radius: 5px; }
QTabWidget::pane { border: 1px solid #414047; border-radius: 8px; background: #202024; }
QTabBar::tab { background: #2b2a30; color: #aaa7b0; padding: 9px 16px; border-radius: 6px; }
QTabBar::tab:selected { background: #48303a; color: #ff6684; }
QStatusBar { background: #29282d; border-top: 1px solid #39383e; color: #aaa7b0; padding: 2px 8px; }
"""
