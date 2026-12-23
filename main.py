import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from ui.styles import DARK_QSS


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("PixivDesktopApp")
    app.setStyleSheet(DARK_QSS)
    font = QFont()
    if sys.platform.startswith("win"):
        font.setFamily("Microsoft YaHei UI")
    font.setPointSize(10)
    app.setFont(font)

    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
