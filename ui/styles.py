DARK_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #14181f;
    color: #e6ecf5;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", sans-serif;
    font-size: 13px;
}

#sidebar {
    background-color: #10141a;
    border-right: 1px solid #242c38;
}

#brandLabel {
    color: #0096fa;
    font-size: 18px;
    font-weight: 700;
    padding: 4px 0;
}

QPushButton#navBtn {
    text-align: left;
    padding: 10px 14px;
    border: none;
    border-radius: 8px;
    background-color: transparent;
    color: #b7c2d3;
    font-size: 14px;
}

QPushButton#navBtn:hover {
    background-color: #1b222c;
    color: #ffffff;
}

QPushButton#navBtn:checked {
    background-color: #0d2b45;
    color: #4db8ff;
    font-weight: 600;
}

QPushButton {
    background-color: #202733;
    color: #e6ecf5;
    border: 1px solid #303b4c;
    border-radius: 6px;
    padding: 6px 14px;
}

QPushButton:hover {
    background-color: #2a3342;
    border-color: #435269;
}

QPushButton:pressed {
    background-color: #1a202a;
}

QPushButton:disabled {
    background-color: #1a1f27;
    color: #5e6b7e;
    border-color: #252d39;
}

QPushButton#primaryBtn {
    background-color: #0096fa;
    color: #ffffff;
    border: none;
    font-weight: 600;
}

QPushButton#primaryBtn:hover {
    background-color: #1ca3ff;
}

QPushButton#dangerBtn {
    background-color: #a93232;
    color: #ffffff;
    border: none;
}

QPushButton#dangerBtn:hover {
    background-color: #c23d3d;
}

QPushButton#tagChip {
    background-color: #1d2531;
    color: #c6d4e6;
    border: 1px solid #2d3849;
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 12px;
}

QPushButton#tagChip:hover {
    border-color: #0096fa;
    color: #ffffff;
}

QPushButton#tagChip:checked {
    background-color: #0096fa;
    color: #ffffff;
    border-color: #0096fa;
    font-weight: 600;
}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #1a2029;
    color: #e6ecf5;
    border: 1px solid #2d3747;
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #0096fa;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {
    border-color: #0096fa;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QListWidget {
    background-color: #141920;
    border: 1px solid #242d3a;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}

QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
}

QListWidget::item:hover {
    background-color: #1e2632;
}

QListWidget::item:selected {
    background-color: #0d2b45;
    color: #4db8ff;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background: #14181f;
    width: 8px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #303b4c;
    min-height: 30px;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #46556c;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: #14181f;
    height: 8px;
}

QScrollBar::handle:horizontal {
    background: #303b4c;
    min-width: 30px;
    border-radius: 4px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}

QFrame#card {
    background-color: #1a202a;
    border: 1px solid #27303f;
    border-radius: 10px;
}

QFrame#card:hover {
    border-color: #0096fa;
}

QProgressBar {
    background-color: #1a2029;
    border: 1px solid #2b3545;
    border-radius: 6px;
    text-align: center;
    color: #e6ecf5;
    height: 18px;
}

QProgressBar::chunk {
    background-color: #0096fa;
    border-radius: 5px;
}

QTabWidget::pane {
    border: 1px solid #242d3a;
    border-radius: 8px;
    background-color: #14181f;
}

QTabBar::tab {
    background-color: #1a2029;
    color: #9aa7b8;
    border: 1px solid #242d3a;
    border-bottom: none;
    padding: 8px 16px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 4px;
}

QTabBar::tab:selected {
    background-color: #0d2b45;
    color: #4db8ff;
    font-weight: 600;
}

QStatusBar {
    background-color: #10141a;
    border-top: 1px solid #242c38;
    color: #9aa7b8;
    padding: 2px 8px;
}
"""
