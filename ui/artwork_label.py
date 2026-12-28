"""Rounded, unblurred artwork thumbnails."""
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel


class ArtworkLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.artwork = QPixmap()

    def setPixmap(self, pixmap):
        self.artwork = QPixmap(pixmap)
        super().setPixmap(pixmap)

    def paintEvent(self, event):
        if self.artwork.isNull():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()).adjusted(0, 0, -0.5, -0.5), 12, 12)
        painter.setClipPath(clip)
        size = self.artwork.deviceIndependentSize()
        pos = QPointF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2)
        painter.drawPixmap(pos, self.artwork)
