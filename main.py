import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from ui.styles import apply_glass_style


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("PixivDesktopApp")
    apply_glass_style(True, force=True)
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
