"""the vhs palette, fonts + the global qt stylesheet"""

from PySide6.QtGui import QColor, QFont, QFontDatabase

BG        = "#07060b"
PANEL     = "#0e0b16"
PANEL2    = "#161124"
FIELD     = "#040309"
BORDER    = "#2a2140"
BORDER_HI = "#4d3b78"

PINK      = "#ff2fd6"
PINK_MID  = "#c22aa4"
PINK_DK   = "#4a1240"
CYAN      = "#35f2ff"
CYAN_MID  = "#20a8b8"
CYAN_DK   = "#0c3a42"

TEXT      = "#e9e3ff"
MUTED     = "#7b7398"
OSD       = "#f4f4f4"
OK        = "#46ff7a"
WARN      = "#ffb22e"
WARN_DK   = "#5e3e08"
ERR       = "#ff3d5e"

ANIM_MS = 33

_family = None
_font_cache = {}


def mono_family():
    global _family
    if _family is None:
        fams = set(QFontDatabase.families())
        _family = next((f for f in ("Cascadia Mono", "Cascadia Code", "Consolas", "Courier New")
                        if f in fams), "monospace")
    return _family


def font(size=10, bold=False):
    """monospace font at `size` pt. Cached - don't mutate it"""
    key = (size, bold)
    f = _font_cache.get(key)
    if f is None:
        f = QFont(mono_family())
        f.setPointSizeF(size)
        f.setBold(bold)
        f.setStyleHint(QFont.StyleHint.Monospace)
        _font_cache[key] = f
    return f


def qc(hex_color, alpha=255):
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


def colorref(hex_color):
    """#rrggbb -> Win32 COLORREF (0x00BBGGRR)"""
    c = QColor(hex_color)
    return c.red() | (c.green() << 8) | (c.blue() << 16)


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def stylesheet():
    f = mono_family()
    return f"""
* {{ font-family: "{f}"; font-size: 10pt; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QWidget {{ background: transparent; }}
QToolTip {{ background: {PANEL2}; color: {CYAN}; border: 1px solid {PINK}; padding: 4px; }}

QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; }}
QFrame#sep {{ background: {PINK_DK}; border: none; }}
QLabel#cardTitle {{ color: {CYAN}; font-weight: bold; font-size: 9pt; letter-spacing: 2px; }}
QLabel#h2 {{ color: {PINK}; font-size: 10pt; font-weight: bold; letter-spacing: 2px; }}
QLabel#big {{ color: {OSD}; font-size: 19pt; font-weight: bold; }}
QLabel#bigPink {{ color: {PINK}; font-size: 19pt; font-weight: bold; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#hint {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#good {{ color: {OK}; }}
QLabel#bad {{ color: {ERR}; }}
QLabel#warn {{ color: {WARN}; }}
QLabel#preview {{ color: {OSD}; font-size: 11pt; font-weight: bold; }}
QLabel#previewBad {{ color: {ERR}; font-size: 9.5pt; font-weight: bold; }}
QLabel#fieldLabel {{ color: {MUTED}; font-size: 8.5pt; letter-spacing: 1px; }}

QWidget#header {{ background: {BG}; border-bottom: 1px solid {PINK_DK}; }}
QWidget#sourcebar {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
QWidget#statusbar {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}
QLabel#status {{ color: {CYAN}; font-size: 8.5pt; }}
QLabel#statusR {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#cap {{ color: {MUTED}; font-size: 7.5pt; }}

QDialog#neon {{ background: {PANEL}; border: 1px solid {PINK}; }}

QPushButton {{
    background: {PANEL}; color: {CYAN}; border: 1px solid {CYAN_DK};
    padding: 6px 14px; letter-spacing: 1px; font-weight: bold;
}}
QPushButton:hover {{ border-color: {PINK}; color: {PINK}; background: {PANEL2}; }}
QPushButton:pressed {{ background: {PINK}; color: {BG}; }}
QPushButton:disabled {{ color: {BORDER_HI}; border-color: {BORDER}; background: {PANEL}; }}
QPushButton#primary {{ color: {PINK}; border-color: {PINK_MID}; }}
QPushButton#primary:hover {{ background: {PINK}; color: {BG}; border-color: {PINK}; }}
QPushButton#primary:disabled {{ color: {BORDER_HI}; border-color: {BORDER}; background: {PANEL}; }}
QPushButton#danger {{ color: {WARN}; border-color: {WARN_DK}; }}
QPushButton#danger:hover {{ background: {WARN}; color: {BG}; border-color: {WARN}; }}
QPushButton#danger:disabled {{ color: {BORDER_HI}; border-color: {BORDER}; background: {PANEL}; }}
QPushButton#seg {{ padding: 7px 0px; color: {MUTED}; border-color: {BORDER}; }}
QPushButton#seg:hover {{ color: {CYAN}; border-color: {CYAN_MID}; background: {PANEL2}; }}
QPushButton#seg:checked {{ color: {PINK}; border: 1px solid {PINK}; background: {PINK_DK}; }}
QPushButton#chip {{ padding: 3px 8px; font-size: 8.5pt; color: {MUTED}; border-color: {BORDER}; font-weight: normal; }}
QPushButton#chip:hover {{ color: {CYAN}; border-color: {CYAN_MID}; }}
QPushButton#mini {{ padding: 2px 8px; font-size: 8.5pt; color: {MUTED}; border-color: {BORDER}; font-weight: normal; }}
QPushButton#mini:hover {{ color: {PINK}; border-color: {PINK_MID}; }}

QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{
    background: {FIELD}; border: 1px solid {BORDER}; padding: 5px 7px;
    selection-background-color: {PINK}; selection-color: {BG};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {CYAN_MID}; }}
QLineEdit:disabled, QSpinBox:disabled {{ color: {MUTED}; }}
QLineEdit#amount {{ font-size: 13pt; font-weight: bold; color: {OSD}; padding: 6px 8px; }}
QSpinBox {{ font-size: 12pt; font-weight: bold; color: {OSD}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 18px; background: {PANEL2}; border: none; }}
QSpinBox::up-arrow {{ image: none; border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-bottom: 5px solid {CYAN}; width: 0; height: 0; }}
QSpinBox::down-arrow {{ image: none; border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid {CYAN}; width: 0; height: 0; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox::down-arrow {{ image: none; border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 6px solid {CYAN}; width: 0; height: 0; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {CYAN_DK};
    selection-background-color: {PINK_DK}; selection-color: {PINK}; }}

QTableView, QTableWidget {{
    background: {FIELD}; alternate-background-color: #0a0812; border: 1px solid {BORDER};
    gridline-color: {BORDER}; selection-background-color: {PINK_DK}; selection-color: {OSD};
    outline: none;
}}
QTableView::item {{ padding: 2px 6px; border: none; }}
QTableView::item:selected {{ background: {PINK_DK}; color: {OSD}; }}
QHeaderView {{ background: {PANEL2}; }}
QHeaderView::section {{
    background: {PANEL2}; color: {CYAN}; border: none; border-right: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER}; padding: 5px 6px; font-weight: bold; font-size: 8.5pt; letter-spacing: 1px;
}}
QTableCornerButton::section {{ background: {PANEL2}; border: none; }}

QTabWidget::pane {{ border: 1px solid {BORDER}; background: {PANEL}; top: -1px; }}
QTabBar::tab {{
    background: {BG}; color: {MUTED}; border: 1px solid {BORDER}; border-bottom: none;
    padding: 7px 16px; margin-right: 3px; font-weight: bold; letter-spacing: 1px;
}}
QTabBar::tab:hover {{ color: {CYAN}; }}
QTabBar::tab:selected {{ color: {PINK}; background: {PANEL}; border-color: {PINK_MID}; border-bottom: 1px solid {PANEL}; }}

QSplitter::handle {{ background: {BG}; }}
QSplitter::handle:hover {{ background: {PINK_DK}; }}

QCheckBox {{ spacing: 7px; color: {MUTED}; font-size: 8.5pt; }}
QCheckBox::indicator {{ width: 11px; height: 11px; border: 1px solid {CYAN_DK}; background: {BG}; }}
QCheckBox::indicator:hover {{ border-color: {PINK}; }}
QCheckBox::indicator:checked {{ background: {CYAN}; border-color: {CYAN}; }}

QSlider::groove:horizontal {{ height: 4px; background: {FIELD}; border: 1px solid {BORDER}; }}
QSlider::sub-page:horizontal {{ background: {PINK_MID}; border: 1px solid {PINK_DK}; }}
QSlider::handle:horizontal {{ width: 10px; margin: -6px 0; background: {CYAN}; border: 1px solid {CYAN_MID}; }}
QSlider::handle:horizontal:hover {{ background: {PINK}; border-color: {PINK}; }}
QSlider::sub-page:horizontal:disabled {{ background: {BORDER}; }}
QSlider::handle:horizontal:disabled {{ background: {BORDER_HI}; border-color: {BORDER}; }}

QProgressBar {{ background: {FIELD}; border: 1px solid {BORDER}; height: 12px; text-align: center;
    color: {OSD}; font-size: 8pt; }}
QProgressBar::chunk {{ background: {PINK_MID}; }}

QLabel#tvScreen {{ background: #000; border: 1px solid {BORDER_HI}; }}
QWidget#consoleLive {{ background: #030207; border-top: 1px solid {PINK_DK}; }}
QLabel#liveTag {{ color: {PINK}; font-weight: bold; font-size: 9pt; letter-spacing: 1px; }}
QLabel#liveBar {{ color: {CYAN}; }}
QLabel#liveText {{ color: {MUTED}; }}

QScrollBar:vertical {{ background: {BG}; width: 9px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {PINK_DK}; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {PINK_MID}; }}
QScrollBar:horizontal {{ background: {BG}; height: 9px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {PINK_DK}; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QMenu {{ background: {PANEL}; border: 1px solid {CYAN_DK}; padding: 3px; }}
QMenu::item {{ padding: 4px 18px 4px 14px; }}
QMenu::item:selected {{ background: {PINK_DK}; color: {PINK}; }}
"""
