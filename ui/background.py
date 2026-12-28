"""Render a user-selected background without blurring foreground content."""
from pathlib import Path
import hashlib
import os
import shutil
import tempfile

from PIL import Image, ImageFilter, ImageOps
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

import config as _cfg


def background_path(value):
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else _cfg.DATA_DIR / path


def store_background(value):
    """Keep a managed copy so moving the original does not break the setting."""
    source = background_path(value)
    if not source:
        return ""
    with Image.open(source) as image:
        image.verify()
        fmt = image.format
    extensions = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "BMP": ".bmp"}
    if fmt not in extensions:
        raise ValueError("请选择 JPEG、PNG、WebP 或 BMP 图片。")
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    folder = _cfg.DATA_DIR / "backgrounds"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (digest.hexdigest() + extensions[fmt])
    if not target.exists():
        fd, temporary = tempfile.mkstemp(dir=folder, suffix=".tmp")
        os.close(fd)
        try:
            shutil.copyfile(source, temporary)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return target.relative_to(_cfg.DATA_DIR).as_posix()


class BackgroundRenderer:
    def __init__(self):
        self._key = None
        self._pixmap = QPixmap()
        self._source_key = None
        self._source_image = None
        self._image_mean = None
        self._ambient = (36, 37, 42)
        self._scrim = 0
        self.color = QColor("#24252a")
        self.opacity = 0.75

    def configure(self, options):
        color = QColor(options.get("background_color", "#24252a"))
        self.color = color if color.isValid() else QColor("#24252a")
        self.opacity = max(0, min(100, int(options.get("background_image_opacity", 75)))) / 100
        path = background_path(options.get("background_image", ""))
        blur = bool(options.get("background_glass", True))
        radius = max(0, min(60, int(options.get("background_blur_radius", 24))))
        key = (str(path), blur, radius)
        if key == self._key:
            self._update_scrim()
            return
        self._key = key
        self._pixmap = QPixmap()
        self._image_mean = None
        if not path or not path.is_file():
            self._source_key = self._source_image = None
            self._update_scrim()
            return
        try:
            if self._source_key != str(path) or self._source_image is None:
                with Image.open(path) as original:
                    image = ImageOps.exif_transpose(original).convert("RGB")
                    image.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
                self._source_key, self._source_image = str(path), image
            image = self._source_image
            if blur and radius:
                image = image.filter(ImageFilter.GaussianBlur(radius))
            self._image_mean = image.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
            data = image.tobytes("raw", "RGB")
            qimage = QImage(data, image.width, image.height, image.width * 3,
                            QImage.Format_RGB888).copy()
            self._pixmap = QPixmap.fromImage(qimage)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            pass
        self._update_scrim()

    def _update_scrim(self):
        base = (self.color.red(), self.color.green(), self.color.blue())
        image = self._image_mean or base
        rgb = [a * (1 - self.opacity) + b * self.opacity for a, b in zip(base, image)]
        self._ambient = tuple(max(0, min(255, int(round(v)))) for v in rgb)
        brightness = sum(c * w for c, w in zip(rgb, (0.2126, 0.7152, 0.0722)))
        # Keep light backgrounds readable with the app's light foreground text.
        self._scrim = max(0, min(180, round(255 * (brightness - 105) / max(1, brightness - 18))))

    def ambient_color(self):
        """Effective background colour (base blended with the image mean)."""
        return self._ambient

    def paint(self, painter, rect):
        target = QRectF(rect)
        painter.fillRect(target, self.color)
        if target.isEmpty():
            return
        if not self._pixmap.isNull() and self.opacity:
            width, height = self._pixmap.width(), self._pixmap.height()
            scale = max(target.width() / width, target.height() / height)
            crop_width, crop_height = target.width() / scale, target.height() / scale
            source = QRectF((width - crop_width) / 2, (height - crop_height) / 2,
                            crop_width, crop_height)
            painter.save()
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.setOpacity(self.opacity)
            painter.drawPixmap(target, self._pixmap, source)
            painter.restore()
        if self._scrim:
            painter.fillRect(target, QColor(18, 18, 24, self._scrim))
