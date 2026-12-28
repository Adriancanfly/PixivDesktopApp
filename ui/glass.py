"""Frameless frosted-glass dialog base class shared by every dialog."""
from __future__ import annotations

from PIL import Image, ImageFilter
from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QSizeGrip, QToolButton,
    QVBoxLayout, QWidget,
)

from . import theme
from .music_icons import music_icon

RADIUS = 18


def _blur_pixmap(pixmap: QPixmap, radius: float) -> QPixmap:
    """Gaussian-blur a pixmap using Pillow (already a project dependency)."""
    if pixmap.isNull():
        return QPixmap()
    image = pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
    width, height = image.width(), image.height()
    if width <= 0 or height <= 0:
        return QPixmap()
    data = bytes(image.constBits())
    pil = Image.frombuffer("RGBA", (width, height), data, "raw", "RGBA", 0, 1).convert("RGB")
    pil = pil.filter(ImageFilter.GaussianBlur(max(1.0, float(radius))))
    raw = pil.tobytes("raw", "RGB")
    out = QImage(raw, width, height, width * 3, QImage.Format_RGB888).copy()
    return QPixmap.fromImage(out)


class _DialogTitleBar(QWidget):
    """Draggable custom title bar for frameless dialogs."""

    def __init__(self, owner: "GlassDialog"):
        super().__init__(owner)
        self.owner = owner
        self._press_global = None
        self.setObjectName("glassTitleBar")
        self.setFixedHeight(42)
        row = QHBoxLayout(self)
        row.setContentsMargins(22, 10, 12, 0)
        row.setSpacing(8)
        self.title_label = QLabel(owner.windowTitle())
        self.title_label.setObjectName("glassTitle")
        row.addWidget(self.title_label, 1)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("dialogClose")
        self.close_button.setIcon(music_icon("close", "#C7CAD8"))
        self.close_button.setFixedSize(28, 28)
        self.close_button.setToolTip("关闭")
        self.close_button.setCursor(Qt.PointingHandCursor)
        self.close_button.clicked.connect(owner.reject)
        row.addWidget(self.close_button)

    def set_title(self, title: str):
        self.title_label.setText(title)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_global is None or not (event.buttons() & Qt.LeftButton):
            return
        current = event.globalPosition().toPoint()
        if (current - self._press_global).manhattanLength() < QApplication.startDragDistance():
            return
        owner = self.owner
        handle = owner.windowHandle()
        if handle is not None and handle.startSystemMove():
            self._press_global = None
            owner._schedule_backdrop()
            return
        owner.move(owner.pos() + (current - self._press_global))
        self._press_global = current
        owner._schedule_backdrop()
        event.accept()

    def mouseReleaseEvent(self, event):
        self._press_global = None
        self.owner._schedule_backdrop()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        event.accept()


class GlassDialog(QDialog):
    """Frameless translucent dialog that blurs the window behind it.

    Subclasses build their content inside ``self.body`` (or its layout
    ``self.body_layout``) after calling ``super().__init__``.
    """

    def __init__(self, parent=None, title: str = "", resizable: bool = True):
        super().__init__(parent)
        self.setObjectName("glassDialog")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(title)
        self._blur_pixmap = QPixmap()
        self._resizable = bool(resizable)
        self._backdrop_timer = QTimer(self)
        self._backdrop_timer.setSingleShot(True)
        self._backdrop_timer.setInterval(90)
        self._backdrop_timer.timeout.connect(self._refresh_backdrop)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._title_bar = _DialogTitleBar(self)
        root.addWidget(self._title_bar)
        self.body = QWidget(self)
        self.body.setObjectName("glassBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(24, 8, 24, 22)
        self.body_layout.setSpacing(14)
        root.addWidget(self.body, 1)

        self._size_grip = QSizeGrip(self)
        self._size_grip.setFixedSize(16, 16)
        self._size_grip.setVisible(self._resizable and False)
        self._size_grip.setToolTip("拖动调整窗口大小")

    # -- public helpers ------------------------------------------------------
    def setWindowTitle(self, title):
        super().setWindowTitle(title)
        bar = getattr(self, "_title_bar", None)
        if bar is not None:
            bar.set_title(title)

    def set_body_margins(self, left, top, right, bottom):
        self.body_layout.setContentsMargins(left, top, right, bottom)

    def set_resizable(self, enabled: bool):
        self._resizable = bool(enabled)
        self._size_grip.setVisible(self._resizable)

    # -- backdrop ------------------------------------------------------------
    def _schedule_backdrop(self):
        timer = getattr(self, "_backdrop_timer", None)
        if timer is not None and self.isVisible():
            timer.start()

    def _refresh_backdrop(self):
        self._blur_pixmap = QPixmap()
        if not theme.is_glass_enabled():
            self.update()
            return
        parent = self.parentWidget()
        window = parent.window() if parent is not None else None
        if window is None or not window.isVisible():
            self.update()
            return
        try:
            shot = window.grab()
            if shot.isNull():
                self.update()
                return
            scale_x = shot.width() / max(1, window.width())
            scale_y = shot.height() / max(1, window.height())
            pos = self.mapToGlobal(QPoint(0, 0)) - window.mapToGlobal(QPoint(0, 0))
            x = int(pos.x() * scale_x)
            y = int(pos.y() * scale_y)
            width = max(1, int(self.width() * scale_x))
            height = max(1, int(self.height() * scale_y))
            canvas = QPixmap(width, height)
            canvas.fill(QColor(*theme.mix(theme.ambient_rgb(), (18, 19, 25), 0.6)))
            painter = QPainter(canvas)
            src = shot.rect().intersected(QRect(x, y, width, height))
            if not src.isEmpty():
                painter.drawPixmap(src.topLeft() - QPoint(x, y), shot, src)
            painter.end()
            radius = max(10, min(64, int(theme.blur_radius()))) * max(1.0, scale_x)
            self._blur_pixmap = _blur_pixmap(canvas, radius)
        except Exception:
            self._blur_pixmap = QPixmap()
        self.update()

    # -- events --------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        if self._resizable:
            self._size_grip.setVisible(True)
            self._size_grip.raise_()
        self._refresh_backdrop()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        grip = getattr(self, "_size_grip", None)
        if grip is not None:
            grip.move(self.width() - grip.width() - 2, self.height() - grip.height() - 2)
            if self._resizable and self.isVisible():
                grip.raise_()
        self._schedule_backdrop()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._schedule_backdrop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = float(RADIUS)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setClipPath(path)
        glass_on = theme.is_glass_enabled()

        if glass_on and not self._blur_pixmap.isNull():
            painter.drawPixmap(self.rect(), self._blur_pixmap)
            tint = QColor(*theme.surface_rgb(0.40))
            tint.setAlpha(176)
            painter.fillRect(self.rect(), tint)
        else:
            base = QColor(*theme.mix(theme.ambient_rgb(), (18, 19, 25), 0.70))
            base.setAlpha(238 if glass_on else 255)
            painter.fillRect(self.rect(), base)

        painter.setClipping(False)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 42 if glass_on else 24), 1))
        painter.drawPath(path)

        inner = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        inner_path = QPainterPath()
        inner_path.addRoundedRect(inner, radius - 1.5, radius - 1.5)
        sheen = QLinearGradient(0, 0, 0, min(120.0, float(self.height())))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 30 if glass_on else 14))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(QPen(sheen, 1))
        painter.drawPath(inner_path)
