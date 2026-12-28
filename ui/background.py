"""Render a user-selected background without blurring foreground content."""
from pathlib import Path
import hashlib
import os
import shutil
import tempfile

from PIL import Image, ImageFilter, ImageOps
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QRadialGradient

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
        # Cache of full-window frosted renders used as liquid-glass backdrops.
        self._frost_cache = {}
        self._frost_size = (0, 0)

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
        self._frost_cache.clear()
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
        self._paint_aurora(painter, target)

    def _paint_aurora(self, painter, target):
        """Soft ambient colour mesh so translucent glass has something to refract."""
        if target.width() <= 0 or target.height() <= 0:
            return
        has_image = (not self._pixmap.isNull()) and bool(self.opacity)
        strength = 0.55 if has_image else 1.0
        span = max(target.width(), target.height())
        blobs = (
            # (center x, center y, radius, colour, alpha)
            (0.10, 0.04, 0.62, (10, 132, 255), 66),
            (0.90, 0.02, 0.54, (191, 90, 242), 46),
            (0.74, 0.96, 0.58, (50, 173, 230), 34),
            (0.20, 0.92, 0.50, (255, 55, 95), 22),
            (0.50, 0.36, 0.46, (64, 210, 255), 14),
        )
        painter.save()
        painter.setPen(Qt.NoPen)
        for cx, cy, radius, colour, alpha in blobs:
            center = QPointF(
                target.left() + target.width() * cx,
                target.top() + target.height() * cy,
            )
            gradient = QRadialGradient(center, span * radius)
            a = max(0, min(255, int(alpha * strength * (1.0 - self._scrim / 320.0))))
            gradient.setColorAt(0.0, QColor(colour[0], colour[1], colour[2], a))
            gradient.setColorAt(0.45, QColor(colour[0], colour[1], colour[2], int(a * 0.42)))
            gradient.setColorAt(1.0, QColor(colour[0], colour[1], colour[2], 0))
            painter.fillRect(target, gradient)
        painter.restore()

    # -- Liquid-glass backdrop helpers ----------------------------------------
    def _render_full(self, width: int, height: int) -> QImage:
        image = QImage(max(1, width), max(1, height), QImage.Format_RGB32)
        image.fill(self.color)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        self.paint(painter, QRectF(0, 0, max(1, width), max(1, height)))
        painter.end()
        return image

    def frosted_full(self, width: int, height: int, radius: int) -> QPixmap:
        """Render the whole window background with extra gaussian frosting."""
        width, height = max(1, int(width)), max(1, int(height))
        if self._frost_size != (width, height):
            self._frost_size = (width, height)
            self._frost_cache.clear()
        # Quantise radii so we only keep a few full-size textures in memory.
        bucket = 12 if radius <= 14 else (18 if radius <= 20 else 24)
        key = (
            self._key, self._source_key, self._scrim, self.color.rgb(),
            round(self.opacity, 3), bucket, width, height,
        )
        cached = self._frost_cache.get(key)
        if cached is not None:
            return cached
        image = self._render_full(width, height)
        rgba = image.convertToFormat(QImage.Format_RGBA8888)
        raw = bytes(rgba.constBits())
        pil = Image.frombuffer("RGBA", (width, height), raw, "raw", "RGBA", 0, 1).convert("RGB")
        blurred = pil.filter(ImageFilter.GaussianBlur(float(bucket)))
        raw = blurred.tobytes("raw", "RGB")
        out_image = QImage(raw, width, height, width * 3, QImage.Format_RGB888).copy()
        result = QPixmap.fromImage(out_image)
        # Keep memory bounded: one cached texture per radius bucket for the
        # current size / appearance, so switching between cards and panels
        # never has to re-blur the whole window.
        keep_tail = (self._key, self._source_key, self._scrim, self.color.rgb(),
                     round(self.opacity, 3))
        for old_key in [k for k in self._frost_cache
                        if k[:5] != keep_tail or k[6:8] != (width, height)]:
            self._frost_cache.pop(old_key, None)
        self._frost_cache[key] = result
        return result

    def frosted_region(self, window_width: int, window_height: int, rect, radius: int) -> QPixmap:
        """Return the frosted backdrop underneath ``rect`` (window coordinates)."""
        full = self.frosted_full(window_width, window_height, radius)
        if full.isNull():
            return QPixmap()
        source = QRect(rect).intersected(full.rect())
        if source.isEmpty():
            return QPixmap()
        return full.copy(source)
