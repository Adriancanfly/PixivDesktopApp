"""Small vector icons used by the desktop navigation."""
from PySide6.QtGui import QIcon, QPixmap


_PATHS = {
    "library": '<rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="10" y="4" width="5" height="16" rx="1.5"/><path d="m17 6 3-1 3 14-3 1z"/>',
    "explore": '<circle cx="12" cy="12" r="9"/><path d="m16 8-2.5 5.5L8 16l2.5-5.5z"/>',
    "duplicate": '<rect x="7" y="7" width="11" height="11" rx="2"/><path d="M5 17H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v1"/>',
    "download": '<path d="M12 3v12m-5-5 5 5 5-5M4 17v3h16v-3"/>',
    "settings": '<path d="M9.5 3h5l.7 3 2 .9 2.6-1.5 2.5 4.3-2.3 2 .1 2.4 2.2 2-2.5 4.3-2.8-1.3-2 .9-.5 2.5h-5L9 19l-2-.9-2.7 1.4-2.5-4.3 2.3-2-.1-2.4-2.2-2 2.5-4.3L7 6l2-.9z"/><circle cx="12" cy="12" r="3"/>',
    "account": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-5 3.6-8 8-8s8 3 8 8"/>',
    "source": '<rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="8" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/><rect x="13" y="13" width="8" height="8" rx="2"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    "tag": '<path d="M3.5 11.5v-7a1 1 0 0 1 1-1h7l9 9-8 8z"/><circle cx="7.8" cy="7.8" r="1.3"/>',
    "update": '<path d="M20 8a8.5 8.5 0 1 0 1 7M20 3v5h-5"/>',
    "rollback": '<path d="M4 8a8.5 8.5 0 1 1-.2 6.5M4 3v5h5"/><path d="M12 8v4l3 2"/>',
    "brand": '<path d="M4 16 10 5l4 7 3-5 4 9H4z" fill="white" stroke="none"/><circle cx="17" cy="5" r="2" fill="white" stroke="none"/>',
    "minimize": '<path d="M5 12h14"/>',
    "maximize": '<rect x="5" y="5" width="14" height="14" rx="1.5"/>',
    "restore": '<path d="M8 8V4h12v12h-4"/><rect x="4" y="8" width="12" height="12" rx="1.5"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
}


def music_icon(name, color="#b9bdca"):
    body = _PATHS.get(name, _PATHS["source"])
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24">'
           f'<g fill="none" stroke="{color}" stroke-width="1.65" stroke-linecap="round" '
           f'stroke-linejoin="round">{body}</g></svg>')
    pixmap = QPixmap()
    pixmap.loadFromData(svg.encode("utf-8"), "SVG")
    return QIcon(pixmap)
