"""Token-generated application stylesheet (iOS 26 "Liquid Glass" refresh).

All colours and surfaces are derived from :mod:`ui.theme` so the global
glass switch and the ambient background colour update every widget
consistently.  Structural panels (sidebar, toolbars, cards, …) are painted
by :class:`ui.liquid_glass.LiquidGlassPanel`; this stylesheet keeps them
transparent and only styles the controls living on top of the glass.
"""
from __future__ import annotations

from . import theme


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(theme._clamp(v) for v in rgb)


def build_stylesheet(glass: bool | None = None) -> str:
    glass = theme.is_glass_enabled() if glass is None else bool(glass)
    ambient = theme.ambient_rgb()

    deep = theme.mix(ambient, (8, 9, 13), 0.86)
    dialog_solid = theme.mix(ambient, (16, 18, 26), 0.74)
    sidebar_s = theme.surface_rgb(0.46)
    panel_s = theme.surface_rgb(0.50)
    field_s = theme.mix(ambient, (8, 10, 16), 0.78)
    menu_s = theme.mix(ambient, (14, 16, 24), 0.68)

    if glass:
        sidebar_bg = theme.rgba(sidebar_s, 158)
        dialog_solid = theme.mix(ambient, (16, 18, 26), 0.74)
        field_focus = "rgba(14, 18, 30, 168)"
        menu_bg = "rgba(18, 20, 30, 242)"
        list_bg = "rgba(8, 10, 17, 104)"
        soft_panel = "rgba(10, 12, 20, 104)"
        input_bg = (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(10, 13, 24, 128), stop:1 rgba(30, 36, 56, 84))"
        )
        panel_fill = (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 24), stop:0.35 rgba(255, 255, 255, 12), "
            "stop:1 rgba(255, 255, 255, 8))"
        )
    else:
        sidebar_bg = _hex(sidebar_s)
        field_focus = _hex(theme.mix(field_s, (255, 255, 255), 0.05))
        menu_bg = _hex(menu_s)
        list_bg = _hex(theme.mix(field_s, (0, 0, 0), 0.05))
        soft_panel = _hex(panel_s)
        input_bg = _hex(field_s)
        panel_fill = _hex(panel_s)

    dialog_solid_hex = _hex(dialog_solid)
    border = "rgba(255, 255, 255, 26)" if glass else "rgba(255, 255, 255, 18)"
    border_soft = "rgba(255, 255, 255, 16)" if glass else "rgba(255, 255, 255, 12)"
    border_strong = "rgba(255, 255, 255, 48)" if glass else "rgba(255, 255, 255, 30)"
    if glass:
        btn_bg = (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 34), stop:0.5 rgba(255, 255, 255, 20), "
            "stop:1 rgba(255, 255, 255, 12))"
        )
        btn_hover = (
            "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            "stop:0 rgba(255, 255, 255, 54), stop:1 rgba(255, 255, 255, 24))"
        )
        btn_pressed = "rgba(255, 255, 255, 20)"
    else:
        btn_bg = "#2c2f3d"
        btn_hover = "#363a4b"
        btn_pressed = "#272a36"
    btn_border = "rgba(255, 255, 255, 36)" if glass else "rgba(255, 255, 255, 18)"

    T = theme.TEXT
    T2 = theme.TEXT_SECONDARY
    T3 = theme.TEXT_TERTIARY

    return f"""
* {{ outline: none; }}
QWidget {{
    color: {T};
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}}
QMainWindow {{ background: {_hex(deep)}; }}
QDialog {{ background: {dialog_solid_hex}; }}
QDialog#glassDialog {{ background: transparent; }}
QLabel {{ background: transparent; }}
QToolTip {{
    background: {menu_bg}; color: {T}; border: 1px solid {border_strong};
    border-radius: 10px; padding: 7px 10px; font-size: 12px;
}}

/* ---- Window chrome ---- */
#windowTitleBar {{ background: transparent; }}
#windowCaption {{ color: {T}; font-size: 12px; font-weight: 600; }}
#windowVersion {{
    color: #EEF1F8; font-size: 10px; font-weight: 700;
    background: rgba(16, 20, 32, 96); border: 1px solid rgba(255, 255, 255, 52);
    border-radius: 8px; padding: 2px 8px;
}}
QToolButton#windowControl, QToolButton#windowClose {{
    background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 4px;
}}
QToolButton#windowControl:hover {{
    background: rgba(255, 255, 255, 30); border-color: rgba(255, 255, 255, 26);
}}
QToolButton#windowClose:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FF6259, stop:1 #E5484D);
    border-color: rgba(255, 255, 255, 60);
}}

/* ---- Glass dialogs ---- */
#glassTitleBar {{ background: transparent; }}
#glassTitle {{ color: {T}; font-size: 15px; font-weight: 700; }}
QToolButton#dialogClose {{
    background: rgba(255, 255, 255, 22); border: 1px solid {border_soft};
    border-radius: 14px; padding: 4px;
}}
QToolButton#dialogClose:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FF6259, stop:1 #E5484D);
    border-color: rgba(255, 255, 255, 70);
}}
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
    border-radius: 22px;
}}
#brandLabel {{ color: {T}; font-size: 21px; font-weight: 800; }}
#brandSub {{ color: #C9CEDF; font-size: 10px; font-weight: 700; }}
#brandMark {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #4DB2FF, stop:0.45 #0A84FF, stop:1 #BF5AF2);
    border: 1px solid rgba(255, 255, 255, 70);
    border-radius: 13px;
}}
#sideCaption {{
    color: #C6CBDB; font-size: 10px; font-weight: 700; letter-spacing: 1.4px; padding-left: 6px;
}}
#sideDivider {{ background: {border_soft}; max-height: 1px; min-height: 1px; border: none; }}
QPushButton#navBtn, QToolButton#sideAction {{
    text-align: left; padding: 11px 13px; border: 1px solid transparent;
    border-radius: 13px; background: transparent; color: {T2};
    font-size: 13px; font-weight: 600;
}}
QPushButton#navBtn:hover, QToolButton#sideAction:hover {{
    background: rgba(255, 255, 255, 22);
    border-color: rgba(255, 255, 255, 18);
    color: {T};
}}
QPushButton#navBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(90, 175, 255, 138), stop:1 rgba(10, 132, 255, 86));
    border: 1px solid rgba(160, 214, 255, 130);
    color: #FFFFFF; font-weight: 700;
}}
QToolButton#sourceButton, QToolButton#accountButton {{
    text-align: left; padding: 10px 26px 10px 12px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 30), stop:1 rgba(255, 255, 255, 12));
    color: {T};
    border: 1px solid {border}; border-radius: 13px; font-weight: 600;
}}
QToolButton#sourceButton:hover, QToolButton#accountButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 48), stop:1 rgba(255, 255, 255, 20));
    border-color: {border_strong};
}}
QToolButton::menu-indicator {{ image: none; width: 0px; }}

/* ---- Menus ---- */
QMenu {{
    background: {menu_bg}; color: {T}; border: 1px solid {border_strong};
    border-radius: 14px; padding: 7px;
}}
QMenu::item {{ padding: 8px 28px 8px 12px; border-radius: 9px; margin: 1px 2px; }}
QMenu::item:selected {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(90, 175, 255, 120), stop:1 rgba(10, 132, 255, 86));
    color: #FFFFFF;
}}
QMenu::item:disabled {{ color: {T3}; }}
QMenu::separator {{ height: 1px; background: {border_soft}; margin: 6px 8px; }}

/* ---- Buttons ---- */
QPushButton {{
    background: {btn_bg}; color: {T}; border: 1px solid {btn_border};
    border-radius: 11px; padding: 8px 15px; font-weight: 600;
}}
QPushButton:hover {{ background: {btn_hover}; border-color: {border_strong}; }}
QPushButton:pressed {{ background: {btn_pressed}; }}
QPushButton:disabled {{
    background: rgba(255, 255, 255, 8); color: rgba(255, 255, 255, 72);
    border-color: transparent;
}}
QPushButton:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(90, 175, 255, 120), stop:1 rgba(10, 132, 255, 80));
    border-color: rgba(160, 214, 255, 130);
    color: #FFFFFF;
}}
QPushButton#primaryBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #5CB4FF, stop:0.48 #1E90FF, stop:1 #0A84FF);
    color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 86);
    border-radius: 11px; font-weight: 700;
}}
QPushButton#primaryBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #74C2FF, stop:0.48 #2E9BFF, stop:1 #1A8CFF);
    border-color: rgba(255, 255, 255, 120);
}}
QPushButton#primaryBtn:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0A7AEC, stop:1 #0071E3);
}}
QPushButton#primaryBtn:disabled {{
    background: rgba(10, 132, 255, 58); color: rgba(255, 255, 255, 120); border-color: transparent;
}}
QPushButton#primaryBtn[downloaded="true"] {{
    background: rgba(48, 209, 88, 30); color: #7CE8A4;
    border: 1px solid rgba(48, 209, 88, 85); font-weight: 600;
}}
QPushButton#dangerBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 105, 95, 76), stop:1 rgba(255, 69, 58, 40));
    color: #FFB4AE;
    border: 1px solid rgba(255, 105, 95, 120); font-weight: 600;
}}
QPushButton#dangerBtn:hover {{ background: rgba(255, 69, 58, 86); }}
QPushButton#dangerBtn:disabled {{
    background: rgba(255, 69, 58, 16); color: rgba(255, 154, 147, 80);
    border-color: transparent;
}}
QPushButton[variant="pink"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 100, 135, 72), stop:1 rgba(255, 55, 95, 36));
    color: #FFB3C4;
    border: 1px solid rgba(255, 95, 130, 115); font-weight: 600;
}}
QPushButton[variant="pink"]:hover {{ background: rgba(255, 55, 95, 76); }}
QPushButton[variant="pink"]:checked,
QPushButton[variant="pink"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 110, 145, 140), stop:1 rgba(255, 55, 95, 96));
    color: #FFE3EA; border-color: rgba(255, 130, 160, 165);
}}
QPushButton[variant="pink"][active="false"] {{
    background: rgba(255, 55, 95, 26); color: #FFA8BB; border-color: rgba(255, 55, 95, 72);
}}
QPushButton[variant="blue"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(90, 175, 255, 76), stop:1 rgba(10, 132, 255, 38));
    color: #9BD6FF;
    border: 1px solid rgba(110, 185, 255, 110); font-weight: 600;
}}
QPushButton[variant="blue"]:hover {{ background: rgba(10, 132, 255, 72); }}
QPushButton[variant="blue"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(100, 180, 255, 140), stop:1 rgba(10, 132, 255, 90));
    color: #EAF5FF; border-color: rgba(150, 210, 255, 165);
}}
QPushButton[variant="blue"][active="false"] {{
    background: rgba(255, 255, 255, 20); color: {T}; border-color: {border_strong};
}}
QPushButton[variant="blue"]:checked, QPushButton[variant="green"]:checked {{
    background: rgba(10, 132, 255, 84); color: #FFFFFF; border-color: rgba(150, 210, 255, 165);
}}
QPushButton#circleIconButton {{ border-radius: 13px; padding: 0; font-size: 13px; font-weight: 700; }}
QPushButton#pillToolBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 34), stop:1 rgba(255, 255, 255, 14));
    color: {T}; border: 1px solid rgba(255, 255, 255, 44);
    border-radius: 16px; padding: 6px 13px; font-size: 12px; font-weight: 600;
}}
QPushButton#pillToolBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 58), stop:1 rgba(255, 255, 255, 26));
    border-color: rgba(255, 255, 255, 78);
}}
QPushButton#pillToolBtn:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(100, 180, 255, 150), stop:1 rgba(10, 132, 255, 96));
    border-color: rgba(170, 220, 255, 160); color: #FFFFFF;
}}
QFrame#onlinePopup QLineEdit {{
    padding: 5px 10px; font-size: 12px; border-radius: 10px;
}}
QFrame#onlinePopup QPushButton[size="small"] {{
    padding: 4px 9px; font-size: 11px; border-radius: 9px;
}}
QPushButton[variant="tag"] {{
    background: rgba(255, 255, 255, 16); color: {T2}; text-align: left;
    border: 1px solid {border_soft}; border-radius: 10px; padding: 5px 10px;
    font-size: 12px; font-weight: 500;
}}
QPushButton[variant="tag"]:hover {{
    background: rgba(10, 132, 255, 50); color: #A9DBFF;
    border-color: rgba(10, 132, 255, 120);
}}
QPushButton[align="left"] {{ text-align: left; }}
QPushButton[variant="green"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(80, 225, 130, 70), stop:1 rgba(48, 209, 88, 34));
    color: #8BF0AF;
    border: 1px solid rgba(80, 220, 125, 110); font-weight: 600;
}}
QPushButton[variant="green"]:hover {{ background: rgba(48, 209, 88, 66); }}
QPushButton[variant="green"]:disabled {{
    background: rgba(48, 209, 88, 14); color: rgba(124, 232, 164, 80);
    border-color: transparent;
}}
QPushButton[variant="orange"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 180, 60, 76), stop:1 rgba(255, 159, 10, 38));
    color: #FFC98A;
    border: 1px solid rgba(255, 175, 60, 115); font-weight: 600;
}}
QPushButton[variant="orange"]:hover {{ background: rgba(255, 159, 10, 72); }}
QPushButton[variant="link"] {{
    background: transparent; border: none; padding: 2px 0;
    color: {T3}; text-align: left; font-size: 11px; font-weight: 500;
}}
QPushButton[variant="link"]:hover {{ background: transparent; color: #8FD8FF; }}
QPushButton[size="small"] {{ padding: 4px 11px; font-size: 11px; border-radius: 9px; }}
QPushButton[size="tiny"] {{ padding: 2px 8px; font-size: 12px; border-radius: 9px; }}
QPushButton[variant="tool"] {{ padding: 2px; border-radius: 9px; }}
QPushButton#tagChip {{
    background: rgba(255, 255, 255, 18); color: {T2}; border: 1px solid transparent;
    border-radius: 12px; padding: 5px 11px; font-size: 12px; font-weight: 500; text-align: left;
}}
QPushButton#tagChip:hover {{ background: rgba(255, 255, 255, 32); color: {T}; }}
QPushButton#tagChip:checked {{
    background: rgba(10, 132, 255, 62); color: #FFFFFF;
    border-color: rgba(120, 190, 255, 130);
}}
QPushButton#tagChip[filter="include"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(90, 175, 255, 96), stop:1 rgba(10, 132, 255, 54));
    color: #B5DFFF;
    border: 1px solid rgba(120, 190, 255, 135); font-weight: 700;
}}
QPushButton#tagChip[filter="exclude"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 100, 90, 84), stop:1 rgba(255, 69, 58, 42));
    color: #FFB8B1;
    border: 1px solid rgba(255, 110, 100, 120); font-weight: 700;
}}
QPushButton#tagChip[filter="neutral"] {{
    background: rgba(255, 255, 255, 18); color: {T2}; border: 1px solid transparent;
}}

/* ---- Inputs ---- */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {input_bg}; color: {T};
    border: 1px solid {border}; border-radius: 12px; padding: 8px 12px;
    selection-background-color: rgba(10, 132, 255, 140); selection-color: #FFFFFF;
}}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QComboBox:hover,
QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {border_strong};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid rgba(100, 180, 255, 190); background: {field_focus};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: rgba(255, 255, 255, 90); background: rgba(255, 255, 255, 8);
}}
QLineEdit#searchField {{ padding-left: 14px; font-size: 13px; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox QAbstractItemView {{
    background: {menu_bg}; color: {T}; border: 1px solid {border_strong};
    border-radius: 12px; padding: 5px; outline: none;
    selection-background-color: rgba(10, 132, 255, 90);
}}
QListWidget {{
    background: {list_bg}; border: 1px solid {border_soft}; border-radius: 14px; padding: 5px;
    outline: none; color: {T2};
}}
QListWidget::item {{ padding: 8px 10px; border-radius: 9px; }}
QListWidget::item:hover {{ background: rgba(255, 255, 255, 18); }}
QListWidget::item:selected {{
    background: rgba(10, 132, 255, 68); color: #FFFFFF;
}}
QListWidget::item:disabled {{ color: {T3}; }}
QListWidget#tagList {{
    background: transparent; border: none; padding: 0; border-radius: 0;
}}
QCheckBox {{ color: {T2}; spacing: 9px; background: transparent; }}
QCheckBox::indicator {{
    width: 18px; height: 18px; border-radius: 6px;
    border: 1px solid rgba(255, 255, 255, 70); background: rgba(255, 255, 255, 12);
}}
QCheckBox::indicator:hover {{ border-color: rgba(160, 210, 255, 160); background: rgba(255, 255, 255, 22); }}
QCheckBox::indicator:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #5CB4FF, stop:1 #0A84FF);
    border-color: rgba(190, 228, 255, 190);
}}
QCheckBox::indicator:disabled {{
    background: rgba(255, 255, 255, 8); border-color: rgba(255, 255, 255, 24);
}}

/* ---- Scroll areas & bars ---- */
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; border: none; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; border: none; }}
QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 62); border: none; border-radius: 4px;
    margin: 3px 3px; min-height: 38px;
}}
QScrollBar::handle:horizontal {{
    background: rgba(255, 255, 255, 62); border: none; border-radius: 4px;
    margin: 3px 3px; min-width: 38px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: rgba(255, 255, 255, 128);
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; background: transparent; border: none; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; background: transparent; border: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; border: none; }}
QSplitter::handle {{ background: transparent; border: none; image: none; }}
QSplitter::handle:horizontal {{ width: 14px; }}
QSplitter::handle:vertical {{ height: 14px; }}
QSplitter::handle:hover {{ background: rgba(255, 255, 255, 22); border-radius: 5px; }}

/* ---- Surfaces painted by LiquidGlassPanel (transparent in QSS) ---- */
QFrame#sidebar, QFrame#localTagPanel, QFrame#onlineFilterBar, QFrame#onlineTagPanel,
QFrame#onlineArtistHeader, QFrame#onlineToolbar, QFrame#sidePanel, QFrame#card,
QFrame#heroPanel, QFrame#toolbarPanel, QFrame#introPanel, QFrame#logPanel {{
    background: transparent; border: none;
}}

/* ---- Plain glass surfaces (fallback for regular QFrame panels) ---- */
QFrame#panel, QFrame#onlineBox, QFrame#dialogSection {{
    background: {panel_fill}; border: 1px solid {border}; border-radius: 18px;
}}
QFrame#sheet {{ background: {soft_panel}; border: 1px solid {border_soft}; border-radius: 14px; }}
QFrame#viewHost, QLabel#imageLabel {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(5, 7, 12, 214), stop:1 rgba(12, 14, 22, 224));
    color: {T3}; border-radius: 16px;
}}
QFrame#viewHost {{ border: 1px solid {border}; }}
QFrame#headerCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(10, 132, 255, 34), stop:1 rgba(191, 90, 242, 26));
    border: 1px solid {border}; border-radius: 18px;
}}

/* ---- Hero header ---- */
QLabel#pageTitle {{ color: {T}; font-size: 26px; font-weight: 800; }}
QLabel#pageSubtitle {{ color: #E0E4F0; font-size: 13px; font-weight: 500; }}
QLabel#headerChip {{
    color: #D8ECFF; font-size: 11px; font-weight: 700;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(120, 190, 255, 90), stop:1 rgba(10, 132, 255, 44));
    border: 1px solid rgba(150, 210, 255, 110);
    border-radius: 14px; padding: 6px 14px;
}}

/* ---- Work cards (square cover + title + artist + heart) ---- */
QLabel#workCardTitle {{
    color: #F7F8FC; font-size: 13px; font-weight: 700; background: transparent;
}}
QPushButton#workCardArtist {{
    color: #DCE1EE; font-size: 12px; font-weight: 500; text-align: left;
    background: transparent; border: none; padding: 0; border-radius: 6px;
}}
QPushButton#workCardArtist:hover {{ color: #9BD8FF; background: transparent; }}
QPushButton#cardHeartBtn {{
    background: rgba(10, 12, 20, 132);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 92);
    border-radius: 14px; padding: 0; margin: 0;
    font-size: 15px; font-weight: 800;
}}
QPushButton#cardHeartBtn:hover {{
    background: rgba(16, 20, 32, 190);
    border-color: rgba(255, 255, 255, 155);
}}
QPushButton#cardHeartBtn[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 100, 140, 232), stop:1 rgba(255, 45, 95, 208));
    border-color: rgba(255, 214, 226, 190);
    color: #FFFFFF;
}}

/* ---- Labels ---- */
QLabel[role="dialogTitle"] {{ color: {T}; font-size: 20px; font-weight: 700; }}
QLabel[role="title"] {{ color: {T}; font-size: 18px; font-weight: 700; }}
QLabel[role="section"] {{ color: {T}; font-size: 14px; font-weight: 700; }}
QLabel[role="cardTitle"] {{ color: {T}; font-size: 13px; font-weight: 600; }}
QLabel[role="body"] {{ color: {T2}; font-size: 13px; }}
QLabel[role="muted"] {{ color: {T2}; font-size: 12px; }}
QLabel[role="hint"] {{ color: #C3C8D9; font-size: 11px; }}
QLabel[role="caption"] {{ color: {T2}; font-size: 11px; font-weight: 500; }}
QLabel#pageHint {{ color: #D6DBE8; font-size: 12px; font-weight: 500; }}
QLabel[role="accent"] {{ color: #8FD8FF; font-size: 12px; font-weight: 600; }}
QLabel[role="success"] {{ color: #7CE8A4; font-size: 13px; font-weight: 600; }}
QLabel[role="danger"] {{ color: #FF9A93; font-size: 12px; font-weight: 600; }}
QLabel[role="warning"] {{ color: #FFC078; font-size: 12px; }}
QLabel[role="meta"] {{ color: #B7C2D3; font-size: 13px; }}
QLabel[role="emptyTitle"] {{ color: {T}; font-size: 20px; font-weight: 700; }}
QLabel[role="emptyHint"] {{ color: {T2}; font-size: 13px; }}

/* ---- Badges ---- */
QLabel[badge] {{
    border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 600;
    background: rgba(255, 255, 255, 18); color: {T2};
}}
QLabel[badge="landscape"] {{ background: rgba(48, 209, 88, 44); color: #7CE8A4; }}
QLabel[badge="portrait"] {{ background: rgba(191, 90, 242, 50); color: #D9B2FF; }}
QLabel[badge="square"] {{ background: rgba(255, 214, 10, 44); color: #FFE27A; }}
QLabel[badge="unknown"] {{ background: rgba(255, 255, 255, 20); color: {T3}; }}
QLabel[badge="pages"] {{ background: rgba(10, 132, 255, 48); color: #8FD8FF; }}
QLabel[badge="r18"] {{ background: rgba(255, 55, 95, 56); color: #FFA8BB; }}
QLabel[badge="id"] {{
    background: transparent; color: {T3}; font-size: 11px; font-weight: 500; padding: 0;
}}
QLabel[badge="heart"] {{
    background: transparent; color: #FF4D7E; font-size: 13px; font-weight: 700; padding: 0;
}}
QLabel[badge="count"] {{
    background: transparent; color: #FF8FB0; font-size: 11px; font-weight: 600; padding: 0;
}}
QLabel[badge="source"] {{ background: transparent; color: {T3}; font-size: 11px; padding: 0; }}
QLabel#avatarLarge {{
    background: rgba(255, 255, 255, 16); border: 1px solid {border};
    border-radius: 32px; color: {T3}; font-size: 11px;
}}
QLabel#avatarSmall {{
    background: rgba(255, 255, 255, 16); border: 1px solid {border};
    border-radius: 28px; color: {T3}; font-size: 11px;
}}

/* ---- Progress / tabs / status / slider / message boxes ---- */
QProgressBar {{
    background: rgba(255, 255, 255, 16); border: 1px solid {border_soft}; border-radius: 6px;
    text-align: center; color: {T2}; font-size: 11px; min-height: 12px;
}}
QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #0A84FF, stop:0.6 #3EA8FF, stop:1 #7DE0FF);
    border-radius: 5px;
}}
QPlainTextEdit#logConsole {{
    background: transparent; border: none; border-radius: 0; padding: 4px 6px;
    color: #C9CEDC; font-family: "Cascadia Mono", "Consolas", "JetBrains Mono", monospace;
    font-size: 12px;
}}
QTabWidget::pane {{
    border: 1px solid {border}; border-radius: 16px; background: {soft_panel}; top: -1px;
}}
QTabBar::tab {{
    background: transparent; color: {T3}; padding: 8px 17px; border-radius: 11px;
    margin-right: 4px; font-weight: 500;
}}
QTabBar::tab:hover {{ color: {T}; background: rgba(255, 255, 255, 14); }}
QTabBar::tab:selected {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 42), stop:1 rgba(255, 255, 255, 20));
    color: #FFFFFF; font-weight: 600; border: 1px solid {border};
}}
QStatusBar {{ background: transparent; border: none; color: {T3}; padding: 3px 16px 4px 16px; font-size: 12px; }}
QStatusBar::item {{ border: none; }}
QSlider::groove:horizontal {{ height: 6px; background: rgba(255, 255, 255, 28); border-radius: 3px; }}
QSlider::sub-page:horizontal {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0A84FF, stop:1 #7DE0FF);
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    width: 18px; height: 18px; margin: -6px 0;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #DCE6F5);
    border: 1px solid rgba(255, 255, 255, 140); border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{ background: #F2F8FF; }}
QSlider::handle:horizontal:disabled {{ background: rgba(255, 255, 255, 90); }}
QMessageBox {{ background-color: {dialog_solid_hex}; }}
QMessageBox QLabel {{ color: {T}; min-width: 240px; }}
QMessageBox QPushButton {{ min-width: 78px; }}
QProgressDialog {{ background-color: {dialog_solid_hex}; }}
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
