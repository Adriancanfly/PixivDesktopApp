"""iOS 26 style "Liquid Glass" material for PySide6 widgets.

The material is built from five layers:

1. A *refracted* backdrop: the window background (or the parent dialog's
   frosted backdrop) is cropped behind the widget and drawn slightly zoomed.
2. A tinted translucent gradient (lighter on top, deeper at the bottom).
3. A soft specular bloom in the top-left corner plus a faint iridescent
   colour bleed in the bottom-right corner.
4. A very fine grain texture so large panes never look flat.
5. A crisp gradient rim: bright at the top-left, fading through the middle
   and catching light again on the opposite edge — the signature "liquid"
   edge highlight.

The helper :func:`paint_liquid_glass` can be used from any custom
``paintEvent``; :class:`LiquidGlassPanel` is a ready-to-use ``QFrame``
subclass with optional hover glow.  When the glass switch is off, panels
fall back to an opaque surface using the same ambient colour tokens.
"""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QWidget

from . import theme


# Tone presets: (tint_depth_top, tint_depth_bottom, alpha_top, alpha_bottom,
#                 rim_alpha, bloom_alpha, specular_strength)
_TONES = {
    "sidebar": (0.52, 0.68, 122, 162, 128, 36, 1.00),
    "toolbar": (0.54, 0.70, 112, 148, 104, 28, 0.85),
    "hero": (0.52, 0.70, 106, 148, 116, 34, 1.00),
    "panel": (0.52, 0.70, 102, 140, 102, 26, 0.85),
    "card": (0.56, 0.72, 92, 128, 92, 22, 0.80),
    "dialog": (0.46, 0.62, 136, 180, 132, 40, 0.95),
}

_noise_tile: QPixmap | None = None


def _get_noise_tile() -> QPixmap:
    """Small translucent grain tile, generated once and reused everywhere."""
    global _noise_tile
    if _noise_tile is not None:
        return _noise_tile
    size = 96
    rng = random.Random(20260214)
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    for y in range(size):
        for x in range(size):
            value = rng.random()
            if value < 0.5:
                image.setPixelColor(x, y, QColor(255, 255, 255, int(value * 34)))
            else:
                image.setPixelColor(x, y, QColor(0, 0, 0, int((value - 0.5) * 34)))
    _noise_tile = QPixmap.fromImage(image)
    return _noise_tile


def rounded_path(rect: QRectF, radius: float, exponent: float = 4.2, steps: int = 22) -> QPainterPath:
    """Continuous-curvature rounded rectangle (iOS-style squircle).

    Standard circular arcs switch abruptly from a straight edge to a tight
    curve, which reads as a hard "cut" at large radii.  A superellipse corner
    eases the curvature in and out smoothly, giving the soft flowing corner
    used by iOS 26 Liquid Glass.
    """
    path = QPainterPath()
    r = max(0.0, min(float(radius), rect.width() / 2.0, rect.height() / 2.0))
    if r <= 0.01:
        path.addRect(rect)
        return path
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    power = 2.0 / max(2.0, float(exponent))

    def emit(px: float, py: float, first: bool):
        if first:
            path.moveTo(px, py)
        else:
            path.lineTo(px, py)

    def arc(cx, cy, fx, fy):
        for i in range(steps + 1):
            t = (math.pi / 2.0) * i / steps
            emit(cx + fx(t), cy + fy(t), False)

    # Clockwise from the top edge after the top-left corner.
    path.moveTo(left + r, top)
    # Top-right: (right-r, top) -> (right, top+r)
    arc(right - r, top + r,
        lambda t: r * (abs(math.sin(t)) ** power),
        lambda t: -r * (abs(math.cos(t)) ** power))
    # Bottom-right: (right, bottom-r) -> (right-r, bottom)
    arc(right - r, bottom - r,
        lambda t: r * (abs(math.cos(t)) ** power),
        lambda t: r * (abs(math.sin(t)) ** power))
    # Bottom-left: (left+r, bottom) -> (left, bottom-r)
    arc(left + r, bottom - r,
        lambda t: -r * (abs(math.sin(t)) ** power),
        lambda t: r * (abs(math.cos(t)) ** power))
    # Top-left: (left, top+r) -> (left+r, top)
    arc(left + r, top + r,
        lambda t: -r * (abs(math.cos(t)) ** power),
        lambda t: -r * (abs(math.sin(t)) ** power))
    path.closeSubpath()
    return path


def paint_liquid_glass(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    *,
    backdrop: QPixmap | None = None,
    tone: str = "panel",
    hover: float = 0.0,
    glass: bool | None = None,
    opacity: float = 1.0,
) -> None:
    """Paint one liquid-glass surface into ``rect`` using ``painter``."""
    glass_on = theme.is_glass_enabled() if glass is None else bool(glass)
    rect = QRectF(rect)
    if rect.isEmpty():
        return
    radius = max(0.0, min(float(radius), rect.width() / 2.0, rect.height() / 2.0))
    hover = max(0.0, min(1.0, float(hover)))
    depth_top, depth_bottom, a_top, a_bottom, rim_a, bloom_a, spec = _TONES.get(
        tone, _TONES["panel"]
    )

    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    if opacity < 1.0:
        painter.setOpacity(painter.opacity() * max(0.0, opacity))

    path = rounded_path(rect, radius)

    if not glass_on:
        # Opaque fallback keeps the same layout and ambient tinting.
        solid = QColor(*theme.surface_rgb(min(0.86, depth_bottom + 0.18)))
        painter.fillPath(path, solid)
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.drawPath(rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius))
        painter.restore()
        return

    has_backdrop = backdrop is not None and not backdrop.isNull()
    painter.setClipPath(path)

    # --- 1. Refracted backdrop ------------------------------------------------
    if has_backdrop:
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        zoom = 1.035 + 0.02 * hover
        src_w = backdrop.width() / zoom
        src_h = backdrop.height() / zoom
        src = QRectF(
            (backdrop.width() - src_w) / 2.0,
            (backdrop.height() - src_h) / 2.0,
            src_w,
            src_h,
        )
        painter.drawPixmap(rect, backdrop, src)
    else:
        # No backdrop available: approximate with an ambient tinted gradient.
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, QColor(*theme.mix(theme.ambient_rgb(), (70, 82, 112), 0.42), 236))
        base.setColorAt(1.0, QColor(*theme.mix(theme.ambient_rgb(), (12, 14, 24), 0.62), 236))
        painter.fillRect(rect, base)

    # --- 2. Tinted translucent gradient --------------------------------------
    extra = int(14 * hover)
    top_color = QColor(*theme.mix(theme.ambient_rgb(), (24, 30, 46), depth_top))
    bottom_color = QColor(*theme.mix(theme.ambient_rgb(), (8, 10, 18), depth_bottom))
    top_color.setAlpha(min(242, a_top + extra))
    bottom_color.setAlpha(min(248, a_bottom + extra))
    tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    tint.setColorAt(0.0, top_color)
    tint.setColorAt(0.55, QColor(
        int((top_color.red() + bottom_color.red()) / 2),
        int((top_color.green() + bottom_color.green()) / 2),
        int((top_color.blue() + bottom_color.blue()) / 2),
        int((top_color.alpha() + bottom_color.alpha()) / 2),
    ))
    tint.setColorAt(1.0, bottom_color)
    painter.fillPath(path, tint)

    # --- 3a. Specular bloom (top-left light source) --------------------------
    bloom_center = QPointF(rect.left() + rect.width() * 0.16, rect.top() + rect.height() * 0.04)
    bloom_radius = max(rect.width(), rect.height()) * (0.78 + 0.12 * hover)
    bloom = QRadialGradient(bloom_center, bloom_radius)
    bloom.setColorAt(0.0, QColor(255, 255, 255, int((bloom_a + 26 * hover) * spec)))
    bloom.setColorAt(0.32, QColor(255, 255, 255, int(bloom_a * 0.34 * spec)))
    bloom.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillPath(path, bloom)

    # --- 3b. Iridescent colour bleed (bottom-right) --------------------------
    bleed_center = QPointF(rect.right() - rect.width() * 0.10, rect.bottom() + rect.height() * 0.08)
    bleed = QRadialGradient(bleed_center, max(rect.width(), rect.height()) * 0.85)
    bleed.setColorAt(0.0, QColor(100, 210, 255, int(20 + 14 * hover)))
    bleed.setColorAt(0.45, QColor(150, 120, 255, int(12 + 8 * hover)))
    bleed.setColorAt(1.0, QColor(150, 120, 255, 0))
    painter.fillPath(path, bleed)

    # Subtle diagonal sheen band across the upper half.
    sheen = QLinearGradient(rect.topLeft(), rect.bottomRight())
    sheen.setColorAt(0.0, QColor(255, 255, 255, int(26 * spec)))
    sheen.setColorAt(0.18, QColor(255, 255, 255, int(8 * spec)))
    sheen.setColorAt(0.42, QColor(255, 255, 255, 0))
    sheen.setColorAt(0.78, QColor(255, 255, 255, 0))
    sheen.setColorAt(1.0, QColor(255, 255, 255, int(14 * spec)))
    painter.fillPath(path, sheen)

    # --- 4. Grain -------------------------------------------------------------
    tile = _get_noise_tile()
    if not tile.isNull():
        painter.save()
        painter.setOpacity(painter.opacity() * 0.28)
        painter.drawTiledPixmap(rect.toRect(), tile)
        painter.restore()

    painter.setClipping(False)

    # --- 5. Liquid rim --------------------------------------------------------
    rim_rect = rect.adjusted(0.6, 0.6, -0.6, -0.6)
    rim_path = rounded_path(rim_rect, max(0.0, radius - 0.6))
    rim_grad = QLinearGradient(rim_rect.topLeft(), rim_rect.bottomRight())
    rim_grad.setColorAt(0.0, QColor(255, 255, 255, min(255, int((rim_a + 38 * hover) * spec))))
    rim_grad.setColorAt(0.22, QColor(255, 255, 255, min(255, int((rim_a * 0.42 + 18 * hover) * spec))))
    rim_grad.setColorAt(0.5, QColor(255, 255, 255, int(14 + 10 * hover)))
    rim_grad.setColorAt(0.78, QColor(190, 225, 255, int(38 + 16 * hover)))
    rim_grad.setColorAt(1.0, QColor(255, 255, 255, int((rim_a * 0.74 + 24 * hover) * spec)))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QBrush(rim_grad), 1.15))
    painter.drawPath(rim_path)

    # Soft inner glow band: a blurred-looking light wash at the top and a
    # gentle shade at the bottom instead of a second hard concentric line.
    inner_rect = rect.adjusted(1.9, 1.9, -1.9, -1.9)
    inner_path = rounded_path(inner_rect, max(0.0, radius - 1.9))
    inner_grad = QLinearGradient(inner_rect.topLeft(), inner_rect.bottomLeft())
    inner_grad.setColorAt(0.0, QColor(255, 255, 255, int((40 + 22 * hover) * spec)))
    inner_grad.setColorAt(0.22, QColor(255, 255, 255, int(12 * spec)))
    inner_grad.setColorAt(0.62, QColor(255, 255, 255, 0))
    inner_grad.setColorAt(1.0, QColor(0, 0, 0, 36))
    painter.setPen(QPen(QBrush(inner_grad), 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(inner_path)

    # Top specular streak: fades in and out smoothly, never stops abruptly.
    if rect.width() > radius * 3:
        y = rect.top() + 1.55
        x0 = rect.left() + radius * 1.05
        x1 = min(rect.right() - radius * 1.05, x0 + rect.width() * 0.46)
        if x1 - x0 > 8:
            glint = QLinearGradient(x0, y, x1, y)
            glint.setColorAt(0.0, QColor(255, 255, 255, 0))
            glint.setColorAt(0.16, QColor(255, 255, 255, int((138 + 40 * hover) * spec)))
            glint.setColorAt(0.55, QColor(255, 255, 255, int((52 + 20 * hover) * spec)))
            glint.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setPen(QPen(QBrush(glint), 1.4, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x0, y), QPointF(x1, y))

    painter.restore()


def _backdrop_for(widget: QWidget, blur: int) -> QPixmap | None:
    """Return the frosted region behind ``widget`` in its own coordinates."""
    try:
        top = widget.window()
    except RuntimeError:
        return None
    if top is None or not top.isVisible():
        return None
    pos = widget.mapTo(top, QPoint(0, 0))
    rect = QRect(pos, widget.size())
    renderer = getattr(top, "background_renderer", None)
    if renderer is not None:
        try:
            return renderer.frosted_region(top.width(), top.height(), rect, blur)
        except Exception:
            return None
    # Dialog backdrop (already blurred and cropped to the dialog size).
    pixmap = getattr(top, "_blur_pixmap", None)
    if pixmap is not None and not pixmap.isNull():
        scale_x = pixmap.width() / max(1, top.width())
        scale_y = pixmap.height() / max(1, top.height())
        source = QRect(
            int(pos.x() * scale_x),
            int(pos.y() * scale_y),
            max(1, int(widget.width() * scale_x)),
            max(1, int(widget.height() * scale_y)),
        ).intersected(pixmap.rect())
        if not source.isEmpty():
            return pixmap.copy(source)
    return None


class LiquidGlassPanel(QFrame):
    """A ``QFrame`` that paints the liquid-glass material behind its children."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        radius: float = 20,
        tone: str = "panel",
        blur: int = 18,
        hoverable: bool = False,
        object_name: str = "",
    ):
        super().__init__(parent)
        if object_name:
            self.setObjectName(object_name)
        self._glass_radius = float(radius)
        self._glass_tone = tone
        self._glass_blur = int(blur)
        self._glass_hoverable = bool(hoverable)
        self._glass_hover = 0.0
        self._glass_hover_target = 0.0
        self._glass_hover_timer = QTimer(self)
        self._glass_hover_timer.setInterval(16)
        self._glass_hover_timer.timeout.connect(self._tick_hover)
        if hoverable:
            self.setAttribute(Qt.WA_Hover, True)

    def set_glass_tone(self, tone: str):
        self._glass_tone = tone
        self.update()

    def _tick_hover(self):
        step = 0.14
        if self._glass_hover < self._glass_hover_target:
            self._glass_hover = min(self._glass_hover_target, self._glass_hover + step)
        elif self._glass_hover > self._glass_hover_target:
            self._glass_hover = max(self._glass_hover_target, self._glass_hover - step)
        else:
            self._glass_hover_timer.stop()
        self.update()

    def enterEvent(self, event):
        if self._glass_hoverable:
            self._glass_hover_target = 1.0
            self._glass_hover_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._glass_hoverable:
            self._glass_hover_target = 0.0
            self._glass_hover_timer.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        glass_on = theme.is_glass_enabled()
        backdrop = _backdrop_for(self, self._glass_blur) if glass_on else None
        paint_liquid_glass(
            painter,
            QRectF(self.rect()),
            self._glass_radius,
            backdrop=backdrop,
            tone=self._glass_tone,
            hover=self._glass_hover,
        )
        painter.end()
