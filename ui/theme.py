"""Design tokens and tiny style helpers shared across the redesigned UI.

The palette follows an iOS-inspired dark appearance: frosted translucent
surfaces, crisp hairline separators, vivid system colours and generous radii.
"""
from __future__ import annotations

from PySide6.QtWidgets import QApplication, QWidget

# ---- Core palette -----------------------------------------------------------
TEXT = "#F5F5F7"
TEXT_SECONDARY = "#B9BBC8"
TEXT_TERTIARY = "#8B8D9E"
ACCENT = "#0A84FF"
ACCENT_HOVER = "#3E9BFF"
ACCENT_PRESSED = "#0071E3"
CYAN = "#64D2FF"
SKY = "#7DD3FC"
PINK = "#FF375F"
PINK_TEXT = "#FF8FA6"
GREEN = "#30D158"
GREEN_TEXT = "#7CE8A4"
ORANGE = "#FF9F0A"
ORANGE_TEXT = "#FFC078"
RED = "#FF453A"
RED_TEXT = "#FF8A80"
PURPLE = "#BF5AF2"
YELLOW = "#FFD60A"
WHITE = "#FFFFFF"

DEEP = (12, 13, 18)

_glass = True
_ambient = (36, 37, 42)
_blur_radius = 24


def _clamp(value) -> int:
    return max(0, min(255, int(round(value))))


def mix(a, b, t: float):
    """Linear blend between two RGB triples (t=0 -> a, t=1 -> b)."""
    return tuple(_clamp(x * (1.0 - t) + y * t) for x, y in zip(a, b))


def rgba(rgb, alpha) -> str:
    return f"rgba({_clamp(rgb[0])}, {_clamp(rgb[1])}, {_clamp(rgb[2])}, {_clamp(alpha)})"


def rgb_str(rgb) -> str:
    return f"{_clamp(rgb[0])}, {_clamp(rgb[1])}, {_clamp(rgb[2])}"


def hex_to_rgb(value, fallback=(36, 37, 42)):
    try:
        raw = (value or "").strip().lstrip("#")
        if len(raw) == 3:
            raw = "".join(ch * 2 for ch in raw)
        if len(raw) >= 6:
            return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    except (TypeError, ValueError):
        pass
    return fallback


# ---- Global material state --------------------------------------------------
def configure(glass: bool, ambient=None, blur_radius=None):
    global _glass, _ambient, _blur_radius
    _glass = bool(glass)
    if ambient is not None:
        values = [int(v) for v in ambient]
        if len(values) >= 3:
            _ambient = tuple(_clamp(v) for v in values[:3])
    if blur_radius is not None:
        _blur_radius = max(0, min(80, int(blur_radius)))


def is_glass_enabled() -> bool:
    return _glass


def ambient_rgb():
    return _ambient


def blur_radius() -> int:
    return _blur_radius


def surface_rgb(depth: float = 0.55):
    """Ambient-tinted dark surface colour used for translucent panels."""
    return mix(_ambient, DEEP, depth)


# ---- Widget helpers ---------------------------------------------------------
def repolish(*widgets):
    """Re-evaluate the stylesheet for widgets whose dynamic properties changed."""
    for widget in widgets:
        if widget is None:
            continue
        try:
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
            widget.update()
        except RuntimeError:
            pass


def set_prop(widget, prop: str, value):
    if widget is None:
        return
    if widget.property(prop) == value:
        return
    widget.setProperty(prop, value)
    repolish(widget)


def set_active(widget, active: bool, prop: str = "active"):
    set_prop(widget, prop, bool(active))


def app_glass_enabled() -> bool:
    app = QApplication.instance()
    return bool(app is not None and app.property("galleryGlass"))


def safe_update(widget: QWidget):
    try:
        widget.update()
    except RuntimeError:
        pass
