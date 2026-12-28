"""Token-generated application stylesheet.

All colours and surfaces are derived from :mod:`ui.theme` so the global
"Liquid Glass" switch and the ambient background colour update every widget
consistently.  Widgets use semantic object names / dynamic properties instead
of inline hex stylesheets.
"""
from __future__ import annotations

from . import theme


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(theme._clamp(v) for v in rgb)


def build_stylesheet(glass: bool | None = None) -> str:
    glass = theme.is_glass_enabled() if glass is None else bool(glass)
    ambient = theme.ambient_rgb()

    deep = theme.mix(ambient, (8, 9, 13), 0.86)
    dialog_solid = theme.mix(ambient, (18, 19, 25), 0.72)
    sidebar_s = theme.surface_rgb(0.46)
    card_s = theme.surface_rgb(0.62)
    panel_s = theme.surface_rgb(0.50)
    field_s = theme.mix(ambient, (10, 11, 16), 0.74)
    menu_s = theme.mix(ambient, (16, 17, 22), 0.66)

    if glass:
        sidebar_bg = theme.rgba(sidebar_s, 158)
        card_bg = theme.rgba(card_s, 118)
        card_hover = theme.rgba(theme.mix(card_s, (255, 255, 255), 0.08), 156)
        panel_bg = theme.rgba(panel_s, 128)
        dialog_bg = theme.rgba(dialog_solid, 196)
        field_bg = theme.rgba(field_s, 150)
        field_focus = theme.rgba(field_s, 190)
        menu_bg = theme.rgba(menu_s, 236)
        list_bg = theme.rgba(field_s, 105)
        soft_panel = theme.rgba(panel_s, 90)
    else:
        sidebar_bg = _hex(sidebar_s)
        card_bg = _hex(theme.mix(card_s, (0, 0, 0), 0.10))
        card_hover = _hex(theme.mix(card_s, (255, 255, 255), 0.08))
        panel_bg = _hex(panel_s)
        dialog_bg = _hex(dialog_solid)
        field_bg = _hex(field_s)
        field_focus = _hex(theme.mix(field_s, (255, 255, 255), 0.05))
        menu_bg = _hex(menu_s)
        list_bg = _hex(theme.mix(field_s, (0, 0, 0), 0.05))
        soft_panel = _hex(panel_s)

    border = "rgba(255, 255, 255, 24)" if glass else "rgba(255, 255, 255, 16)"
    border_strong = "rgba(255, 255, 255, 44)" if glass else "rgba(255, 255, 255, 28)"
    btn_bg = "rgba(255, 255, 255, 22)" if glass else "#2c2f3d"
    btn_hover = "rgba(255, 255, 255, 40)"
    btn_border = "rgba(255, 255, 255, 30)" if glass else "rgba(255, 255, 255, 18)"

    T = theme.TEXT
    T2 = theme.TEXT_SECONDARY
    T3 = theme.TEXT_TERTIARY

    return f"""
* {{ outline: none; }}
QWidget {{
    color: {T};
    font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}}
QMainWindow {{ background: {_hex(deep)}; }}
QDialog {{ background: {_hex(dialog_solid)}; }}
QDialog#glassDialog {{ background: transparent; }}
QLabel {{ background: transparent; }}
QToolTip {{
    background: {_hex(menu_s)}; color: {T}; border: 1px solid {border_strong};
    border-radius: 8px; padding: 6px 9px; font-size: 12px;
}}

/* ---- Window chrome ---- */
#windowTitleBar {{ background: transparent; }}
#windowCaption {{ color: {T3}; font-size: 11px; font-weight: 600; }}
QToolButton#windowControl, QToolButton#windowClose {{
    background: transparent; border: none; border-radius: 8px; padding: 4px;
}}
QToolButton#windowControl:hover {{ background: rgba(255, 255, 255, 24); }}
QToolButton#windowClose:hover {{ background: #E5484D; }}

/* ---- Glass dialogs ---- */
#glassTitleBar {{ background: transparent; }}
#glassTitle {{ color: {T}; font-size: 14px; font-weight: 600; }}
QToolButton#dialogClose {{
    background: transparent; border: none; border-radius: 8px; padding: 4px;
}}
QToolButton#dialogClose:hover {{ background: rgba(255, 69, 58, 190); }}
#glassBody {{ background: transparent; }}
QLabel#msgIcon {{ border-radius: 19px; font-size: 17px; font-weight: 800; }}
QLabel#msgIcon[kind="info"] {{ background: rgba(10, 132, 255, 56); color: #8CCBFF; }}
QLabel#msgIcon[kind="success"] {{ background: rgba(48, 209, 88, 52); color: #7CE8A4; }}
QLabel#msgIcon[kind="warning"] {{ background: rgba(255, 159, 10, 56); color: #FFC078; }}
QLabel#msgIcon[kind="question"] {{ background: rgba(191, 90, 242, 56); color: #D9B2FF; }}
QLabel#msgIcon[kind="error"] {{ background: rgba(255, 69, 58, 56); color: #FF9A93; }}
QLabel#msgText {{ color: {T}; font-size: 14px; }}
QLabel#statusLabel {{ color: {T2}; font-size: 12px; }}
QLabel#statusLabel[tone="success"] {{ color: #7CE8A4; font-size: 13px; font-weight: 600; }}
QLabel#statusLabel[tone="danger"] {{ color: #FF9A93; font-size: 12px; font-weight: 600; }}
QLabel#statusLabel[tone="info"] {{ color: #8CCBFF; font-size: 12px; }}

/* ---- Sidebar ---- */
QFrame#sidebar {{
    background: {sidebar_bg};
    border: 1px solid {border};
    border-radius: 18px;
}}
#brandLabel {{ color: {T}; font-size: 20px; font-weight: 700; }}
#brandMark {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0A84FF, stop:1 #BF5AF2);
    border-radius: 11px;
}}
#sideCaption {{
    color: {T3}; font-size: 11px; font-weight: 700; letter-spacing: 1px; padding-left: 4px;
}}
#sideDivider {{ background: {border}; max-height: 1px; min-height: 1px; border: none; }}
QPushButton#navBtn, QToolButton#sideAction {{
    text-align: left; padding: 10px 12px; border: 1px solid transparent;
    border-radius: 11px; background: transparent; color: {T2};
    font-size: 13px; font-weight: 500;
}}
QPushButton#navBtn:hover, QToolButton#sideAction:hover {{
    background: rgba(255, 255, 255, 20); color: {T};
}}
QPushButton#navBtn:checked {{
    background: rgba(10, 132, 255, 56);
    border: 1px solid rgba(10, 132, 255, 120);
    color: #FFFFFF; font-weight: 700;
}}
QToolButton#sourceButton, QToolButton#accountButton {{
    text-align: left; padding: 10px 26px 10px 12px;
    background: rgba(255, 255, 255, 16); color: {T};
    border: 1px solid {border}; border-radius: 12px; font-weight: 600;
}}
QToolButton#sourceButton:hover, QToolButton#accountButton:hover {{
    background: rgba(255, 255, 255, 32);
}}
QToolButton::menu-indicator {{ image: none; width: 0px; }}

/* ---- Menus ---- */
QMenu {{
    background: {menu_bg}; color: {T}; border: 1px solid {border_strong};
    border-radius: 12px; padding: 6px;
}}
QMenu::item {{ padding: 8px 26px 8px 12px; border-radius: 8px; }}
QMenu::item:selected {{ background: rgba(10, 132, 255, 68); color: #FFFFFF; }}
QMenu::item:disabled {{ color: {T3}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 5px 8px; }}

/* ---- Buttons ---- */
QPushButton {{
    background: {btn_bg}; color: {T}; border: 1px solid {btn_border};
    border-radius: 10px; padding: 8px 14px; font-weight: 500;
}}
QPushButton:hover {{ background: {btn_hover}; border-color: {border_strong}; }}
QPushButton:pressed {{ background: rgba(255, 255, 255, 32); }}
QPushButton:disabled {{
    background: rgba(255, 255, 255, 8); color: rgba(255, 255, 255, 72);
    border-color: transparent;
}}
QPushButton:checked {{
    background: rgba(10, 132, 255, 60); border-color: rgba(10, 132, 255, 135);
    color: #FFFFFF;
}}
QPushButton#primaryBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2E9BFF, stop:1 #0A84FF);
    color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 44); font-weight: 700;
}}
QPushButton#primaryBtn:hover {{ background: #3E9BFF; }}
QPushButton#primaryBtn:pressed {{ background: #0071E3; }}
QPushButton#primaryBtn:disabled {{
    background: rgba(10, 132, 255, 58); color: rgba(255, 255, 255, 110); border-color: transparent;
}}
QPushButton#primaryBtn[downloaded="true"] {{
    background: rgba(48, 209, 88, 30); color: #7CE8A4;
    border: 1px solid rgba(48, 209, 88, 85); font-weight: 600;
}}
QPushButton#dangerBtn {{
    background: rgba(255, 69, 58, 46); color: #FF9A93;
    border: 1px solid rgba(255, 69, 58, 100); font-weight: 600;
}}
QPushButton#dangerBtn:hover {{ background: rgba(255, 69, 58, 76); }}
QPushButton#dangerBtn:disabled {{
    background: rgba(255, 69, 58, 16); color: rgba(255, 154, 147, 80);
    border-color: transparent;
}}
QPushButton[variant="pink"] {{
    background: rgba(255, 55, 95, 44); color: #FF9DB2;
    border: 1px solid rgba(255, 55, 95, 105); font-weight: 600;
}}
QPushButton[variant="pink"]:hover {{ background: rgba(255, 55, 95, 68); }}
QPushButton[variant="pink"]:checked,
QPushButton[variant="pink"][active="true"] {{
    background: rgba(255, 55, 95, 82); color: #FFD0DB; border-color: rgba(255, 55, 95, 165);
}}
QPushButton[variant="pink"][active="false"] {{
    background: rgba(255, 55, 95, 26); color: #FF9DB2; border-color: rgba(255, 55, 95, 72);
}}
QPushButton[variant="blue"] {{
    background: rgba(10, 132, 255, 40); color: #8CCBFF;
    border: 1px solid rgba(10, 132, 255, 100); font-weight: 600;
}}
QPushButton[variant="blue"]:hover {{ background: rgba(10, 132, 255, 66); }}
QPushButton[variant="blue"][active="true"] {{
    background: rgba(10, 132, 255, 70); color: #D6ECFF; border-color: rgba(10, 132, 255, 165);
}}
QPushButton[variant="blue"][active="false"] {{
    background: rgba(255, 255, 255, 18); color: {T}; border-color: {border_strong};
}}
QPushButton[variant="blue"]:checked, QPushButton[variant="green"]:checked {{
    background: rgba(10, 132, 255, 74); color: #FFFFFF; border-color: rgba(10, 132, 255, 170);
}}
QPushButton#circleIconButton {{ border-radius: 13px; padding: 0; font-size: 13px; font-weight: 700; }}
QPushButton[variant="tag"] {{
    background: rgba(255, 255, 255, 14); color: {T2}; text-align: left;
    border: 1px solid {border}; border-radius: 9px; padding: 5px 9px;
    font-size: 12px; font-weight: 500;
}}
QPushButton[variant="tag"]:hover {{
    background: rgba(10, 132, 255, 44); color: #9BD4FF;
    border-color: rgba(10, 132, 255, 110);
}}
QPushButton[align="left"] {{ text-align: left; }}
QPushButton[variant="green"] {{
    background: rgba(48, 209, 88, 36); color: #7CE8A4;
    border: 1px solid rgba(48, 209, 88, 95); font-weight: 600;
}}
QPushButton[variant="green"]:hover {{ background: rgba(48, 209, 88, 60); }}
QPushButton[variant="green"]:disabled {{
    background: rgba(48, 209, 88, 14); color: rgba(124, 232, 164, 80);
    border-color: transparent;
}}
QPushButton[variant="orange"] {{
    background: rgba(255, 159, 10, 40); color: #FFC078;
    border: 1px solid rgba(255, 159, 10, 105); font-weight: 600;
}}
QPushButton[variant="orange"]:hover {{ background: rgba(255, 159, 10, 66); }}
QPushButton[variant="link"] {{
    background: transparent; border: none; padding: 2px 0;
    color: {T3}; text-align: left; font-size: 11px; font-weight: 500;
}}
QPushButton[variant="link"]:hover {{ background: transparent; color: #7DD3FC; }}
QPushButton[size="small"] {{ padding: 3px 10px; font-size: 11px; border-radius: 9px; }}
QPushButton[size="tiny"] {{ padding: 2px 7px; font-size: 12px; border-radius: 8px; }}
QPushButton[variant="tool"] {{ padding: 2px; border-radius: 8px; }}
QPushButton#tagChip {{
    background: rgba(255, 255, 255, 16); color: {T2}; border: 1px solid transparent;
    border-radius: 11px; padding: 4px 10px; font-size: 12px; font-weight: 500; text-align: left;
}}
QPushButton#tagChip:hover {{ background: rgba(255, 255, 255, 28); color: {T}; }}
QPushButton#tagChip:checked {{
    background: rgba(10, 132, 255, 56); color: #FFFFFF;
    border-color: rgba(10, 132, 255, 125);
}}
QPushButton#tagChip[filter="include"] {{
    background: rgba(10, 132, 255, 60); color: #9BD4FF;
    border: 1px solid rgba(10, 132, 255, 135); font-weight: 700;
}}
QPushButton#tagChip[filter="exclude"] {{
    background: rgba(255, 69, 58, 46); color: #FFA8A0;
    border: 1px solid rgba(255, 69, 58, 110); font-weight: 700;
}}
QPushButton#tagChip[filter="neutral"] {{
    background: rgba(255, 255, 255, 16); color: {T2}; border: 1px solid transparent;
}}

/* ---- Inputs ---- */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {field_bg}; color: {T};
    border: 1px solid {border}; border-radius: 10px; padding: 7px 11px;
    selection-background-color: rgba(10, 132, 255, 130); selection-color: #FFFFFF;
}}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QComboBox:hover {{
    border-color: {border_strong};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid rgba(10, 132, 255, 175); background: {field_focus};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: rgba(255, 255, 255, 90); background: rgba(255, 255, 255, 8);
}}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {_hex(menu_s)}; color: {T}; border: 1px solid {border_strong};
    border-radius: 10px; padding: 4px; outline: none;
    selection-background-color: rgba(10, 132, 255, 80);
}}
QListWidget {{
    background: {list_bg}; border: 1px solid {border}; border-radius: 12px; padding: 5px;
    outline: none; color: {T2};
}}
QListWidget::item {{ padding: 7px 9px; border-radius: 8px; }}
QListWidget::item:hover {{ background: rgba(255, 255, 255, 16); }}
QListWidget::item:selected {{
    background: rgba(10, 132, 255, 62); color: #FFFFFF;
}}
QListWidget::item:disabled {{ color: {T3}; }}
QCheckBox {{ color: {T2}; spacing: 9px; background: transparent; }}
QCheckBox::indicator {{
    width: 17px; height: 17px; border-radius: 5px;
    border: 1px solid rgba(255, 255, 255, 64); background: rgba(255, 255, 255, 10);
}}
QCheckBox::indicator:hover {{ border-color: rgba(255, 255, 255, 125); }}
QCheckBox::indicator:checked {{ background: #0A84FF; border-color: #0A84FF; }}
QCheckBox::indicator:disabled {{
    background: rgba(255, 255, 255, 8); border-color: rgba(255, 255, 255, 24);
}}

/* ---- Scroll areas & bars ---- */
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; border: none; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; border: none; }}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 58); border: none; border-radius: 3px;
    margin: 2px 3px; min-height: 34px;
}}
QScrollBar::handle:horizontal {{
    background: rgba(255, 255, 255, 58); border: none; border-radius: 3px;
    margin: 3px 2px; min-width: 34px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: rgba(255, 255, 255, 120);
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; background: transparent; border: none; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; background: transparent; border: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; border: none; }}
QSplitter::handle {{ background: transparent; border: none; image: none; }}
QSplitter::handle:horizontal {{ width: 12px; }}
QSplitter::handle:vertical {{ height: 12px; }}
QSplitter::handle:hover {{ background: rgba(255, 255, 255, 18); border-radius: 5px; }}

/* ---- Surfaces ---- */
QFrame#card {{
    background: {card_bg}; border: 1px solid {border}; border-radius: 16px;
}}
QFrame#card:hover {{
    background: {card_hover}; border: 1px solid {border_strong};
}}
QFrame#localTagPanel, QFrame#onlineFilterBar, QFrame#onlineTagPanel,
QFrame#onlineArtistHeader, QFrame#panel, QFrame#onlineBox, QFrame#dialogSection {{
    background: {panel_bg}; border: 1px solid {border}; border-radius: 16px;
}}
QFrame#sidePanel {{
    background: {panel_bg}; border: 1px solid {border}; border-radius: 18px;
}}
QFrame#viewHost, QLabel#imageLabel {{
    background: #0B0D13; color: {T3}; border-radius: 14px;
}}
QFrame#viewHost {{ border: 1px solid {border}; }}
QFrame#dialogSection {{ border-radius: 16px; }}
QFrame#headerCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(10, 132, 255, 34), stop:1 rgba(191, 90, 242, 26));
    border: 1px solid {border}; border-radius: 18px;
}}
QFrame#sheet {{ background: {soft_panel}; border: 1px solid {border}; border-radius: 14px; }}

/* ---- Labels ---- */
QLabel#pageTitle {{ color: {T}; font-size: 28px; font-weight: 700; }}
QLabel#pageSubtitle {{ color: {T3}; font-size: 13px; }}
QLabel[role="dialogTitle"] {{ color: {T}; font-size: 20px; font-weight: 700; }}
QLabel[role="title"] {{ color: {T}; font-size: 17px; font-weight: 700; }}
QLabel[role="section"] {{ color: {T}; font-size: 14px; font-weight: 600; }}
QLabel[role="cardTitle"] {{ color: {T}; font-size: 12px; font-weight: 600; }}
QLabel[role="body"] {{ color: {T2}; font-size: 13px; }}
QLabel[role="muted"] {{ color: {T3}; font-size: 12px; }}
QLabel[role="hint"] {{ color: {T3}; font-size: 11px; }}
QLabel[role="caption"] {{ color: {T2}; font-size: 11px; font-weight: 500; }}
QLabel[role="accent"] {{ color: #7DD3FC; font-size: 12px; font-weight: 600; }}
QLabel[role="success"] {{ color: #7CE8A4; font-size: 13px; font-weight: 600; }}
QLabel[role="danger"] {{ color: #FF9A93; font-size: 12px; font-weight: 600; }}
QLabel[role="warning"] {{ color: #FFC078; font-size: 12px; }}
QLabel[role="meta"] {{ color: #B7C2D3; font-size: 13px; }}
QLabel[role="emptyTitle"] {{ color: {T}; font-size: 19px; font-weight: 600; }}
QLabel[role="emptyHint"] {{ color: {T2}; font-size: 13px; }}

/* ---- Badges ---- */
QLabel[badge] {{
    border-radius: 6px; padding: 1px 7px; font-size: 11px; font-weight: 600;
    background: rgba(255, 255, 255, 18); color: {T2};
}}
QLabel[badge="landscape"] {{ background: rgba(48, 209, 88, 40); color: #7CE8A4; }}
QLabel[badge="portrait"] {{ background: rgba(191, 90, 242, 46); color: #D9B2FF; }}
QLabel[badge="square"] {{ background: rgba(255, 214, 10, 40); color: #FFE27A; }}
QLabel[badge="unknown"] {{ background: rgba(255, 255, 255, 20); color: {T3}; }}
QLabel[badge="pages"] {{ background: rgba(10, 132, 255, 44); color: #7DD3FC; }}
QLabel[badge="r18"] {{ background: rgba(255, 55, 95, 52); color: #FFA3B5; }}
QLabel[badge="id"] {{
    background: transparent; color: {T3}; font-size: 11px; font-weight: 500; padding: 0;
}}
QLabel[badge="heart"] {{
    background: transparent; color: #FF4D7E; font-size: 13px; font-weight: 700; padding: 0;
}}
QLabel[badge="count"] {{
    background: transparent; color: #F472B6; font-size: 11px; font-weight: 600; padding: 0;
}}
QLabel[badge="source"] {{ background: transparent; color: {T3}; font-size: 11px; padding: 0; }}
QLabel#avatarLarge {{
    background: rgba(255, 255, 255, 14); border: 1px solid {border};
    border-radius: 32px; color: {T3}; font-size: 11px;
}}
QLabel#avatarSmall {{
    background: rgba(255, 255, 255, 14); border: 1px solid {border};
    border-radius: 28px; color: {T3}; font-size: 11px;
}}

/* ---- Progress / tabs / status / slider / message boxes ---- */
QProgressBar {{
    background: rgba(255, 255, 255, 16); border: none; border-radius: 7px;
    text-align: center; color: {T2}; font-size: 11px; min-height: 14px;
}}
QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0A84FF, stop:1 #64D2FF);
    border-radius: 7px;
}}
QTabWidget::pane {{
    border: 1px solid {border}; border-radius: 14px; background: {soft_panel}; top: -1px;
}}
QTabBar::tab {{
    background: transparent; color: {T3}; padding: 8px 16px; border-radius: 9px;
    margin-right: 4px; font-weight: 500;
}}
QTabBar::tab:hover {{ color: {T}; background: rgba(255, 255, 255, 12); }}
QTabBar::tab:selected {{ background: rgba(255, 255, 255, 24); color: #FFFFFF; font-weight: 600; }}
QStatusBar {{ background: transparent; border: none; color: {T3}; padding: 2px 10px; font-size: 12px; }}
QStatusBar::item {{ border: none; }}
QSlider::groove:horizontal {{ height: 5px; background: rgba(255, 255, 255, 28); border-radius: 3px; }}
QSlider::sub-page:horizontal {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0A84FF, stop:1 #64D2FF);
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    width: 16px; height: 16px; margin: -6px 0; background: #FFFFFF; border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{ background: #EAF4FF; }}
QSlider::handle:horizontal:disabled {{ background: rgba(255, 255, 255, 90); }}
QMessageBox {{ background-color: {_hex(dialog_solid)}; }}
QMessageBox QLabel {{ color: {T}; min-width: 240px; }}
QMessageBox QPushButton {{ min-width: 78px; }}
QProgressDialog {{ background-color: {_hex(dialog_solid)}; }}
QProgressDialog QLabel {{ color: {T}; }}
"""


DARK_QSS = build_stylesheet(theme.is_glass_enabled())
_LAST_KEY = None


def refresh_stylesheet():
    """Re-apply the generated stylesheet on the running QApplication."""
    global DARK_QSS
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    DARK_QSS = build_stylesheet(theme.is_glass_enabled())
    if app is not None:
        app.setProperty("galleryGlass", bool(theme.is_glass_enabled()))
        app.setStyleSheet(DARK_QSS)


def apply_glass_style(enabled, ambient=None, blur_radius=None, force: bool = False):
    """Update material state and regenerate the global stylesheet when needed."""
    global _LAST_KEY
    theme.configure(bool(enabled), ambient=ambient, blur_radius=blur_radius)
    key = (bool(enabled), tuple(theme.ambient_rgb()), int(theme.blur_radius()))
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return
    if not force and app.property("galleryGlass") == bool(enabled) and key == _LAST_KEY:
        return
    _LAST_KEY = key
    refresh_stylesheet()
