"""Rounded artwork thumbnails and circular artist avatars."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QWidget


def cover_pixmap(pixmap: QPixmap, width: int, height: int) -> QPixmap:
    """Scale ``pixmap`` to completely fill ``width`` x ``height`` and crop the overflow.

    This gives every thumbnail a square, edge-to-edge appearance; images whose
    aspect ratio is not 1:1 show a centered portion instead of being letterboxed.
    """
    if pixmap is None or pixmap.isNull() or width <= 0 or height <= 0:
        return QPixmap()
    scaled = pixmap.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    return scaled.copy(x, y, width, height)


class ArtworkLabel(QLabel):
    def __init__(self, text="", parent=None, radius: int = 14):
        super().__init__(text, parent)
        self.artwork = QPixmap()
        self._radius = int(radius)

    def setPixmap(self, pixmap):
        self.artwork = QPixmap(pixmap)
        super().setPixmap(self.artwork)

    def setCoverPixmap(self, pixmap: QPixmap):
        """Display a center-cropped cover image filling the whole label."""
        return self.setCoverPixmapSize(pixmap, self.width(), self.height())

    def setCoverPixmapSize(self, pixmap: QPixmap, width: int, height: int):
        covered = cover_pixmap(pixmap, int(width), int(height))
        if not covered.isNull():
            self.setFixedSize(int(width), int(height))
            self.setPixmap(covered)
        return covered

    def paintEvent(self, event):
        if self.artwork.isNull():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()).adjusted(0, 0, -0.5, -0.5), self._radius, self._radius)
        painter.setClipPath(clip)
        size = self.artwork.deviceIndependentSize()
        pos = QPointF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2)
        painter.drawPixmap(pos, self.artwork)


class AvatarLabel(QWidget):
    """Small circular artist avatar with a graceful letter fallback."""

    def __init__(self, name: str = "", size: int = 22, parent=None):
        super().__init__(parent)
        self._size = int(size)
        self._pixmap = QPixmap()
        self._name = (name or "").strip()
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_name(self, name: str):
        self._name = (name or "").strip()
        self.update()

    def set_avatar(self, path: str):
        if not path:
            return
        pm = QPixmap(path)
        if not pm.isNull():
            self._pixmap = pm
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        path = QPainterPath()
        path.addEllipse(rect)
        if not self._pixmap.isNull():
            painter.save()
            painter.setClipPath(path)
            scaled = cover_pixmap(self._pixmap, w, h)
            painter.drawPixmap(0, 0, scaled)
            painter.restore()
            painter.setPen(QPen(QColor(255, 255, 255, 86), 1))
            painter.drawEllipse(rect)
            return
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor(110, 180, 255, 150))
        grad.setColorAt(1.0, QColor(150, 110, 235, 130))
        painter.fillPath(path, grad)
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1))
        painter.drawEllipse(rect)
        initial = ""
        for ch in self._name:
            if not ch.isspace():
                initial = ch.upper()
                break
        if initial:
            font = painter.font()
            font.setPixelSize(max(9, int(self._size * 0.48)))
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(self.rect(), Qt.AlignCenter, initial)
