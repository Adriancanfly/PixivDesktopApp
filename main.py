import multiprocessing
import sys

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from config import RESOURCE_DIR
from ui.main_window import MainWindow
from ui.styles import apply_glass_style


def main():
    multiprocessing.freeze_support()
    app = QApplication(sys.argv)
    app.setApplicationName("PixivDesktopApp")
    icon_path = RESOURCE_DIR / "assets" / "app.ico"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    if sys.platform.startswith("win"):
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Adriancanfly.PixivDesktopApp"
            )
        except Exception:
            pass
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
    multiprocessing.freeze_support()
    main()
