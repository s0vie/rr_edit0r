"""the editor window: header, slots, tabs, console, status bar. file work runs on workers"""

from __future__ import annotations

import base64
import ctypes
import datetime
import logging
import sys
import time
import traceback
from html import escape
from pathlib import Path

from PySide6 import __version__ as PYSIDE_VERSION
from PySide6.QtCore import (Qt, QTimer, QObject, Signal, QRunnable, QThreadPool, QByteArray, QAbstractTableModel,
                            QModelIndex, QUrl)
from PySide6.QtGui import QIcon, QDesktopServices, QGuiApplication, QKeySequence, QShortcut, QColor
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
                               QLineEdit, QSpinBox, QComboBox, QTableWidget, QTableWidgetItem, QTableView,
                               QHeaderView, QAbstractItemView, QTabWidget, QSplitter, QScrollArea, QButtonGroup,
                               QFileDialog, QApplication, QSizePolicy)

import mod_manager as mm
import save_editor as se
import save_inspector as si
from . import theme as T
from .console import ConsoleView
from .settings import Settings
from .widgets import GlitchTitle, VcrOsd, CrtOverlay, BootOverlay, NeonDialog, WebBadge, DropZone, card, label
from .videos_tab import VideosTab
from .lights_tab import LightsTab
from .coop_window import CoopWindow
import coop_link as cl
import video_tools as vt

VERSION = se.EDITOR_VERSION
APP_TITLE = "RETRO RE-EDIT0R"
APP_SUB = f"save editor for Retro Rewind: Video Store Simulator · v{VERSION}"
WEBSITE = "https://s0vie.online/"

HINTS = [
    "every edit backs up the slot first -- ◀◀ REWIND can undo any of them",
    "close the game before editing -- the OSD reads ▶ PLAY while it's running",
    "▶ PLAY SOLO starts the plain game -- edits lock until you quit",
    "☺ PLAY CO-OP opens your store to Steam friends, or takes you into one of theirs",
    "the console shows every step; untick BYTE DETAIL for a quieter log",
    "▲ TAPES exports a slot as a .zip you can carry to another PC",
    "⌕ INSPECT lists every field in a save -- handy right after a game update",
    "drag mods onto the window to install them -- ⚙ MODS switches them on and off",
    "▣ TV puts your own videos on the in-game TV -- paste a YouTube link or drop a video file",
    "✦ LIGHTS recolors the store live while you play -- even in time with your music",
    "F5 rescans the save folder",
]

log = logging.getLogger("rr")


def resource_path(*parts: str) -> str:
    """assets next to app.py, or in pyinstaller's temp dir when frozen"""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return str(base / "assets" / Path(*parts))


def say(tag, msg, level=logging.INFO):
    log.log(level, msg, extra={"tag": tag})


def money(v) -> str:
    return "--" if v is None else f"${v:,.2f}"


# ----- background jobs -----

class _JobSignals(QObject):
    done = Signal(object)
    failed = Signal(object)


class Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = _JobSignals()
        self.setAutoDelete(False)

    def run(self):
        try:
            result = self.fn()
        except Exception as e:      # reported in the GUI thread
            e.rr_traceback = traceback.format_exc()
            self.signals.failed.emit(e)
            return
        self.signals.done.emit(result)


# ----- inspector table model -----

TYPE_COLORS = {"Int": T.OSD, "Int64": T.OSD, "Double": T.OSD, "Float": T.OSD, "Bool": T.CYAN, "Str": T.PINK,
               "Name": T.PINK, "Struct": T.MUTED, "Array": T.WARN, "Map": T.WARN, "Set": T.WARN, "Byte": T.CYAN}


class PropModel(QAbstractTableModel):
    HEAD = ("OFFSET", "NAME", "TYPE", "VALUE")

    def __init__(self):
        super().__init__()
        self.all: list[si.PropEntry] = []
        self.view: list[si.PropEntry] = []
        self._keys: dict[int, str] = {}
        self.text = ""
        self.type = ""

    def set_rows(self, rows):
        self.beginResetModel()
        self.all = rows
        self._keys = {id(e): f"{e.name}\n{e.value}".lower() for e in rows}
        self._apply()
        self.endResetModel()

    def set_filter(self, text, type_):
        self.beginResetModel()
        self.text, self.type = text.strip().lower(), type_
        self._apply()
        self.endResetModel()

    def _apply(self):
        t, ty = self.text, self.type
        keys = self._keys
        self.view = [e for e in self.all if (not ty or e.type == ty) and (not t or t in keys[id(e)])]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.view)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        e = self.view[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (f"0x{e.offset:08X}", e.name, e.type, e.value)[c]
        if role == Qt.ItemDataRole.ForegroundRole:
            if c == 0:
                return QColor(T.BORDER_HI)
            if c == 2:
                return QColor(T.CYAN_MID)
            if c == 3:
                return QColor(TYPE_COLORS.get(e.type, T.TEXT))
        if role == Qt.ItemDataRole.ToolTipRole and c in (1, 3):
            return (e.name, e.value)[c == 3]
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEAD[section]
        return None

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        key = [lambda e: e.offset, lambda e: e.name.lower(), lambda e: e.type, lambda e: e.value.lower()][column]
        self.layoutAboutToBeChanged.emit()
        rev = order == Qt.SortOrder.DescendingOrder
        self.all.sort(key=key, reverse=rev)
        self.view.sort(key=key, reverse=rev)
        self.layoutChanged.emit()


def _item(text, color=None, align=None, data=None):
    it = QTableWidgetItem(text)
    if color:
        it.setForeground(QColor(color))
    if align:
        it.setTextAlignment(align)
    if data is not None:
        it.setData(Qt.ItemDataRole.UserRole, data)
    return it


def _table(columns, stretch_col):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(26)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.setShowGrid(False)
    t.setWordWrap(False)
    h = t.horizontalHeader()
    h.setHighlightSections(False)
    for i in range(len(columns)):
        h.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch if i == stretch_col
                               else QHeaderView.ResizeMode.ResizeToContents)
    return t


RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
CENTER = Qt.AlignmentFlag.AlignCenter


# ----- main window -----

class MainWindow(QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.args = args
        self.settings = Settings()
        self.pool = QThreadPool.globalInstance()
        self._jobs: set[Job] = set()
        self.saves_dir: Path | None = None
        self.project = se.DEFAULT_PROJECT
        self.slots: list[se.SaveSlot] = []
        self.reports: dict[str, se.SlotReport] = {}
        self.selected: se.SaveSlot | None = None
        self.backups: list[tuple[se.BackupInfo, se.SaveStats | None]] = []
        self._backup_stats: dict[tuple, se.SaveStats | None] = {}
        self._settling = False      # a write finished but its follow-up re-reads haven't yet
        self._active: list[tuple] = []   # (job, kind, label) for running read/write jobs
        self.inspect_for: str | None = None
        self.game_running = False
        self.layout_g: mm.GameLayout | None = None
        self.mods: list[mm.Mod] = []
        self.writing = 0
        self.reading = 0
        self._watch_busy = False
        self._hint_i = 0

        QApplication.instance().setStyleSheet(T.stylesheet())
        self.setWindowTitle(f"s0vie's Retro Re-Edit0r v{VERSION}")
        self.setWindowIcon(QIcon(resource_path("vhs_Logo.ico")))
        self.setMinimumSize(1150, 660)

        self.root = QWidget()
        self.root.setObjectName("root")
        self.root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCentralWidget(self.root)
        lay = QVBoxLayout(self.root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._build_header())
        lay.addWidget(self._build_source_bar())

        self.console = ConsoleView(resource_path("vhs_Logo.png"))
        log.setLevel(logging.DEBUG)
        log.propagate = False
        log.addHandler(self.console.handler)

        self.body_split = QSplitter(Qt.Orientation.Horizontal)
        self.body_split.setHandleWidth(6)
        self.body_split.addWidget(self._build_slots_panel())
        self.body_split.addWidget(self._build_tabs())
        self.body_split.setStretchFactor(0, 4)
        self.body_split.setStretchFactor(1, 5)
        self.body_split.setSizes([480, 640])

        self.main_split = QSplitter(Qt.Orientation.Vertical)
        self.main_split.setHandleWidth(6)
        body_wrap = QWidget()
        bw = QVBoxLayout(body_wrap)
        bw.setContentsMargins(10, 10, 10, 4)
        bw.addWidget(self.body_split)
        self.main_split.addWidget(body_wrap)
        con_wrap = QWidget()
        cw = QVBoxLayout(con_wrap)
        cw.setContentsMargins(10, 2, 10, 8)
        con_frame, con_lay = card("")
        con_lay.setContentsMargins(0, 0, 0, 0)
        con_lay.itemAt(0).widget().hide()
        con_lay.addWidget(self.console)
        cw.addWidget(con_frame)
        self.main_split.addWidget(con_wrap)
        self.main_split.setStretchFactor(0, 3)
        self.main_split.setStretchFactor(1, 2)
        self.main_split.setSizes([470, 260])
        lay.addWidget(self.main_split, 1)

        lay.addWidget(self._build_status_bar())
        self.crt = CrtOverlay(self.root)

        # drops land on the window, so text boxes mustn't swallow them
        self.setAcceptDrops(True)
        for w in self.findChildren(QLineEdit):
            w.setAcceptDrops(False)
        self.console.text.setAcceptDrops(False)

        QShortcut(QKeySequence("F5"), self, activated=self.scan)

        self.watch_timer = QTimer(self)
        self.watch_timer.timeout.connect(self._watch_game)
        self.watch_timer.start(2500)
        self.hint_timer = QTimer(self)
        self.hint_timer.timeout.connect(self._next_hint)
        self.hint_timer.start(8000)

        self.coop = CoopWindow(self, resource_path("vhs_Logo.ico"))
        self._restore_layout()
        self._refresh_state()

    # ----- layout -----

    def _build_header(self):
        w = QWidget()
        w.setObjectName("header")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        hl = QHBoxLayout(w)
        hl.setContentsMargins(16, 6, 14, 6)
        hl.setSpacing(18)
        self.title = GlitchTitle("s0vie's", APP_TITLE, APP_SUB)
        hl.addWidget(self.title)
        hl.addStretch(1)
        self.play_btn = self._btn("▶ PLAY SOLO", self._play_game, "primary", "start Retro Rewind through Steam")
        self.coop_btn = self._btn("☺ PLAY CO-OP", self._open_coop, "", "host your store for friends, or visit theirs")
        plays = QHBoxLayout()
        plays.setSpacing(6)
        for b in (self.play_btn, self.coop_btn):
            b.setMinimumWidth(148)
            plays.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        hl.addLayout(plays)
        self.osd = VcrOsd()
        hl.addWidget(self.osd, 0, Qt.AlignmentFlag.AlignVCenter)
        badge_col = QVBoxLayout()
        badge_col.setSpacing(1)
        self.badge = WebBadge(resource_path("rgb_sovie.gif"), WEBSITE, scale=2)
        self.badge.setToolTip("s0vie.online -- opens in your browser")
        badge_col.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignHCenter)
        cap = QLabel("▸ s0vie.online")
        cap.setObjectName("cap")
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge_col.addWidget(cap)
        hl.addLayout(badge_col)
        return w

    def _build_source_bar(self):
        w = QWidget()
        w.setObjectName("sourcebar")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        hl = QHBoxLayout(w)
        hl.setContentsMargins(16, 8, 16, 8)
        hl.setSpacing(8)
        hl.addWidget(label("TAPE SOURCE", "fieldLabel"))
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("the game's install folder, or its SaveGames folder")
        self.path_edit.returnPressed.connect(self.scan)
        hl.addWidget(self.path_edit, 1)
        self.browse_btn = self._btn("BROWSE…", self._browse, tip="pick the game folder or the SaveGames folder")
        self.detect_btn = self._btn("⌖ AUTO-DETECT", self._auto_detect, tip="find the game through your Steam libraries")
        self.scan_btn = self._btn("▶ SCAN", self.scan, "primary", "read every save slot (F5)")
        self.open_btn = self._btn("OPEN SAVES", self._open_saves, tip="open the save folder in Explorer")
        for b in (self.browse_btn, self.detect_btn, self.scan_btn, self.open_btn):
            hl.addWidget(b)
        return w

    def _build_slots_panel(self):
        frame, lay = card("SAVE SLOTS")
        self.slot_table = _table(("STORE", "LAST PLAYED", "LV", "MONEY", "CHECK"), 0)
        self.slot_table.horizontalHeaderItem(0).setToolTip("the store name you picked in-game · hover a row for its "
                                                           "save file name")
        self.slot_table.itemSelectionChanged.connect(self._on_select)
        lay.addWidget(self.slot_table, 1)
        self.slot_info = QLabel("no tape loaded -- ▶ SCAN to read your saves")
        self.slot_info.setObjectName("muted")
        self.slot_info.setWordWrap(True)
        self.slot_info.setTextFormat(Qt.TextFormat.RichText)
        self.slot_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.slot_info.setMinimumHeight(86)
        self.slot_info.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self.slot_info)
        return frame

    def _build_tabs(self):
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        # build order matters (tv + lights use the others' widgets), tab order doesn't
        edit = self._build_edit_tab()
        rewind = self._build_rewind_tab()
        tapes = self._build_tapes_tab()
        inspect = self._build_inspect_tab()
        mods = self._build_mods_tab()
        self.videos_tab = VideosTab(self)
        self.lights_tab = LightsTab(self)
        for page, title in ((edit, "▶ EDIT"), (self.videos_tab, "▣ TV"), (mods, "⚙ MODS"),
                            (self.lights_tab, "✦ LIGHTS"), (rewind, "◀◀ REWIND"), (inspect, "⌕ INSPECT"),
                            (tapes, "▲ TAPES")):
            self.tabs.addTab(page, title)
        return self.tabs

    def _build_edit_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # money
        mf, ml = card("$ MONEY")
        top = QHBoxLayout()
        top.addWidget(label("REAL MONEY", "fieldLabel"))
        self.money_now = label("--", "big")
        top.addWidget(self.money_now)
        top.addStretch(1)
        ml.addLayout(top)

        seg = QHBoxLayout()
        seg.setSpacing(4)
        self.mode_group = QButtonGroup(self)
        self.mode_btns = {}
        for key, text in (("add", "+ ADD"), ("remove", "− REMOVE"), ("set", "= SET")):
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_group.addButton(b)
            self.mode_btns[key] = b
            seg.addWidget(b, 1)
        self.mode_btns["add"].setChecked(True)
        self.mode_group.buttonToggled.connect(lambda *_: self._update_money_preview())
        ml.addLayout(seg)

        arow = QHBoxLayout()
        arow.setSpacing(6)
        arow.addWidget(label("$", "bigPink"))
        self.amount = QLineEdit()
        self.amount.setObjectName("amount")
        self.amount.setPlaceholderText("0.00")
        self.amount.textChanged.connect(self._update_money_preview)
        self.amount.returnPressed.connect(self._apply_money)
        arow.addWidget(self.amount, 1)
        self.money_btn = self._btn("+ ADD MONEY", self._apply_money, "primary")
        self.money_btn.setMinimumWidth(170)
        arow.addWidget(self.money_btn)
        ml.addLayout(arow)

        chips = QHBoxLayout()
        chips.setSpacing(4)
        for v in (100, 1000, 10000, 100000):
            c = QPushButton(f"{v:,}")
            c.setObjectName("chip")
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            c.clicked.connect(lambda _=False, v=v: self.amount.setText(f"{v}"))
            chips.addWidget(c)
        self.all_chip = QPushButton("ALL")
        self.all_chip.setObjectName("chip")
        self.all_chip.setToolTip("fill in this save's whole balance")
        self.all_chip.clicked.connect(self._fill_all)
        chips.addWidget(self.all_chip)
        clear = QPushButton("CLEAR")
        clear.setObjectName("chip")
        clear.clicked.connect(self.amount.clear)
        chips.addWidget(clear)
        chips.addStretch(1)
        ml.addLayout(chips)
        self.money_preview = label("pick a slot, then type an amount", "hint", wrap=True)
        ml.addWidget(self.money_preview)
        lay.addWidget(mf)

        # level
        lf, ll = card("★ LEVEL")
        lrow = QHBoxLayout()
        lrow.setSpacing(8)
        lrow.addWidget(label("CURRENT", "fieldLabel"))
        self.level_now = label("--", "big")
        lrow.addWidget(self.level_now)
        lrow.addWidget(label(f"/ {se.MAX_LEVEL}", "muted"))
        lrow.addStretch(1)
        self.level_spin = QSpinBox()
        self.level_spin.setRange(se.MIN_LEVEL, se.MAX_LEVEL)
        self.level_spin.setValue(se.MAX_LEVEL)
        self.level_spin.setMinimumWidth(80)
        self.level_spin.valueChanged.connect(lambda *_: self._sync_actions())
        lrow.addWidget(self.level_spin)
        self.level_btn = self._btn("SET LEVEL", lambda: self._apply_level(self.level_spin.value()), "primary")
        lrow.addWidget(self.level_btn)
        self.max_btn = self._btn(f"MAX ★ {se.MAX_LEVEL}", lambda: self._apply_level(se.MAX_LEVEL))
        lrow.addWidget(self.max_btn)
        ll.addLayout(lrow)
        ll.addWidget(label("XP is left as it is -- the game doesn't tie it to your level.", "hint", wrap=True))
        lay.addWidget(lf)

        # menu preview
        pf, pl = card("▤ SAVE-SELECT PREVIEW")
        self.preview_info = label("--", "muted", wrap=True)
        self.preview_info.setTextFormat(Qt.TextFormat.RichText)
        pl.addWidget(self.preview_info)
        prow = QHBoxLayout()
        self.sync_btn = self._btn("SYNC PREVIEW TO REAL MONEY", self._apply_sync)
        prow.addWidget(self.sync_btn)
        prow.addStretch(1)
        pl.addLayout(prow)
        pl.addWidget(label("The save-select screen reads a separate money field. Every money edit syncs it "
                           "automatically; use this when normal play has made it drift.", "hint", wrap=True))
        lay.addWidget(pf)

        # season
        sf, sl = card("☼ SEASON")
        srow = QHBoxLayout()
        srow.setSpacing(8)
        srow.addWidget(label("TODAY", "fieldLabel"))
        self.season_now = label("--", "big")
        srow.addWidget(self.season_now)
        srow.addStretch(1)
        self.season_btn = self._btn("▶▶ SKIP TO SEASON END", self._apply_season, "danger",
                                    "jump to the last day of this season")
        srow.addWidget(self.season_btn)
        sl.addLayout(srow)
        self.season_sub = label("", "muted", wrap=True)
        sl.addWidget(self.season_sub)

        drow = QHBoxLayout()
        drow.setSpacing(8)
        drow.addWidget(label("WAKE UP ON DAY", "fieldLabel"))
        drow.addStretch(1)
        self.day_spin = QSpinBox()
        self.day_spin.setRange(1, se.SEASON_LENGTH)
        self.day_spin.setValue(1)
        self.day_spin.setMinimumWidth(80)
        self.day_spin.valueChanged.connect(lambda *_: self._sync_actions())
        drow.addWidget(self.day_spin)
        self.day_btn = self._btn("▶ SET UP", lambda: self._apply_day(self.day_spin.value()), "primary",
                                 "set the save to the night before that day -- sleep once in-game to wake up on it")
        drow.addWidget(self.day_btn)
        sl.addLayout(drow)

        sl.addWidget(label("The game only truly starts a day when you sleep into it (the day + season banner): "
                           "that's when the save-select menu updates and the day's new releases and computer "
                           "bundles show up. So both buttons set you up on the night BEFORE, and you sleep once "
                           f"in-game. SKIP → day {se.SEASON_LENGTH}, sleep → day 1 of the next season. WAKE UP ON "
                           "DAY → the day before it, sleep → that day. Days only go forward. ◀◀ REWIND undoes "
                           "any of this.", "hint", wrap=True))
        lay.addWidget(sf)
        lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _build_rewind_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        lay.addWidget(label("Every edit backs the slot up first, and the game keeps its own autosave backups too. "
                            "Pick a point on the tape and rewind to it. The current save gets backed up before "
                            "the rewind, so a rewind can be undone too.", "hint", wrap=True))
        self.backup_table = _table(("WHEN", "WHAT", "BY", "LV", "MONEY", "SIZE"), 1)
        self.backup_table.itemSelectionChanged.connect(self._sync_actions)
        self.backup_table.itemDoubleClicked.connect(lambda *_: self._apply_rewind())
        lay.addWidget(self.backup_table, 1)
        row = QHBoxLayout()
        self.rewind_btn = self._btn("◀◀ REWIND TO SELECTED", self._apply_rewind, "danger")
        row.addWidget(self.rewind_btn)
        row.addWidget(self._btn("⟳ REFRESH", self._load_backups))
        row.addStretch(1)
        self.backup_count = label("", "hint")
        row.addWidget(self.backup_count)
        lay.addLayout(row)
        return page

    def _build_tapes_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        ef, el = card("● RECORD A TAPE  ·  EXPORT")
        el.addWidget(label("Packs the selected slot into one .zip: the save plus a label with its level, money and a "
                           "checksum. Use it to move a save to another PC, share it, or keep a copy somewhere safe.",
                           "hint", wrap=True))
        r = QHBoxLayout()
        self.export_btn = self._btn("● EXPORT SELECTED SLOT…", self._export, "primary")
        r.addWidget(self.export_btn)
        r.addStretch(1)
        el.addLayout(r)
        lay.addWidget(ef)

        imf, iml = card("▶ PLAY A TAPE  ·  IMPORT")
        iml.addWidget(label("Loads a tape (.zip from EXPORT) or a raw .sav into a slot. The tape is checked first. "
                            "If the slot already has a save, it's backed up before being replaced.",
                            "hint", wrap=True))
        r = QHBoxLayout()
        self.import_btn = self._btn("▲ IMPORT TAPE…", self._import, "danger")
        r.addWidget(self.import_btn)
        r.addStretch(1)
        iml.addLayout(r)
        lay.addWidget(imf)
        lay.addStretch(1)
        return page

    def _build_inspect_tab(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.inspect_btn = self._btn("⌕ READ SLOT", self._inspect, "primary", "list every field in the selected slot")
        top.addWidget(self.inspect_btn)
        self.inspect_filter = QLineEdit()
        self.inspect_filter.setPlaceholderText("filter by name or value…  (try: money, level, unlock)")
        top.addWidget(self.inspect_filter, 1)
        self.inspect_type = QComboBox()
        self.inspect_type.addItem("all types", "")
        self.inspect_type.setMinimumWidth(190)
        top.addWidget(self.inspect_type)
        lay.addLayout(top)

        self.prop_model = PropModel()
        self.prop_view = QTableView()
        self.prop_view.setModel(self.prop_model)
        self.prop_view.verticalHeader().setVisible(False)
        self.prop_view.verticalHeader().setDefaultSectionSize(22)
        self.prop_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.prop_view.setAlternatingRowColors(True)
        self.prop_view.setShowGrid(False)
        self.prop_view.setWordWrap(False)
        self.prop_view.setSortingEnabled(True)
        self.prop_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        h = self.prop_view.horizontalHeader()
        h.setHighlightSections(False)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        h.setStretchLastSection(True)
        self.prop_view.setColumnWidth(0, 96)
        self.prop_view.setColumnWidth(1, 340)
        self.prop_view.setColumnWidth(2, 70)
        lay.addWidget(self.prop_view, 1)

        bottom = QHBoxLayout()
        bottom.addWidget(self._btn("COPY SELECTED", self._copy_props, "mini"))
        self.inspect_count = label("read-only: nothing on this tab writes to the save", "hint")
        bottom.addWidget(self.inspect_count, 1)
        lay.addLayout(bottom)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(self._apply_inspect_filter)
        self.inspect_filter.textChanged.connect(lambda *_: self._filter_timer.start())
        self.inspect_type.currentIndexChanged.connect(lambda *_: self._apply_inspect_filter())
        return page

    def _build_mods_tab(self):
        page = QWidget()
        self.mods_page = page
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.mods_info = label("game folder: looking…", "muted", wrap=True)
        self.mods_info.setTextFormat(Qt.TextFormat.RichText)
        top.addWidget(self.mods_info, 1)
        top.addWidget(self._btn("GAME FOLDER…", self._pick_game_folder, "mini", "point the mod manager at the game"))
        lay.addLayout(top)

        uf, ul = card("⚙ UE4SS · SCRIPT LOADER")
        urow = QHBoxLayout()
        urow.setSpacing(8)
        self.ue4ss_state = label("--", "muted", wrap=True)
        self.ue4ss_state.setTextFormat(Qt.TextFormat.RichText)
        urow.addWidget(self.ue4ss_state, 1)
        self.ue4ss_btn = self._btn("⬇ GET UE4SS", self._ue4ss_toggle, "primary")
        self.ue4ss_btn.setMinimumWidth(150)
        urow.addWidget(self.ue4ss_btn)
        ul.addLayout(urow)
        ul.addWidget(label(f"Most mods need it (every Lua mod does). One click downloads the official build "
                           f"v{mm.UE4SS_BUILD} from the RE-UE4SS GitHub, checks it against a fixed checksum and "
                           f"installs it. After that it switches on and off like any other mod.", "hint", wrap=True))
        lay.addWidget(uf)

        self.drop_zone = DropZone()
        self.drop_zone.clicked.connect(self._browse_mods)
        lay.addWidget(self.drop_zone)

        self.mod_table = _table(("STATE", "MOD", "TYPE", "FILES", "SIZE", "FROM"), 1)
        self.mod_table.itemSelectionChanged.connect(self._sync_actions)
        self.mod_table.itemDoubleClicked.connect(lambda *_: self._toggle_mod())
        lay.addWidget(self.mod_table, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.mod_on_btn = self._btn("● ENABLE", lambda: self._mod_action("enable"), "primary")
        self.mod_off_btn = self._btn("○ DISABLE", lambda: self._mod_action("disable"))
        self.mod_del_btn = self._btn("✕ UNINSTALL", lambda: self._mod_action("uninstall"), "danger")
        for b in (self.mod_on_btn, self.mod_off_btn, self.mod_del_btn):
            row.addWidget(b)
        row.addWidget(self._btn("⟳", self._load_mods, "mini", "refresh the mod list"))
        row.addStretch(1)
        self.open_paks_btn = self._btn("~mods", lambda: self._open_dir("paks"), "mini", "open Content\\Paks\\~mods")
        self.open_lua_btn = self._btn("LUA MODS", lambda: self._open_dir("lua"), "mini", "open UE4SS's Mods folder")
        row.addWidget(self.open_paks_btn)
        row.addWidget(self.open_lua_btn)
        row.addWidget(self._btn("LIBRARY", lambda: self._open_dir("lib"), "mini",
                                "open the editor's mod library (every mod's original files)"))
        lay.addLayout(row)
        lay.addWidget(label("Every mod's original files are kept in the editor's library, so DISABLE never loses "
                            "one, and ENABLE puts it back after a game update or Steam file check. Close the "
                            "game before changing mods. Lua mods need UE4SS: switch it on in the box above.",
                            "hint", wrap=True))
        return page

    def _build_status_bar(self):
        w = QWidget()
        w.setObjectName("statusbar")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        w.setFixedHeight(26)
        hl = QHBoxLayout(w)
        hl.setContentsMargins(14, 0, 14, 0)
        self.status = label(HINTS[0], "status")
        hl.addWidget(self.status, 1)
        self.status_r = label(f"v{VERSION}", "statusR")
        hl.addWidget(self.status_r)
        return w

    def _btn(self, text, fn, obj="", tip=""):
        b = QPushButton(text)
        if obj:
            b.setObjectName(obj)
        if tip:
            b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda *_: fn())
        return b

    # ----- startup -----

    def start(self):
        # splash built before the window shows, or the ui flashes underneath
        lines = self._boot_lines()
        if self.settings.get("boot_sequence", True) and not getattr(self.args, "no_boot", False):
            boot = BootOverlay(self.root, APP_TITLE, "insert tape · tracking… · click to skip", lines)
            boot.finished.connect(self._after_boot)
            self.show()
            boot.raise_()
        else:
            self.show()
            QTimer.singleShot(150, self._after_boot)

    def _boot_lines(self):
        say("UI", f"Retro Re-Edit0r v{VERSION} · python {sys.version.split()[0]} · PySide6 {PYSIDE_VERSION}")
        lines = [("OK", f"runtime online · python {sys.version.split()[0]} · PySide6 {PYSIDE_VERSION}")]
        path, source = self._auto_path()
        if path:
            self.path_edit.setText(str(path))
            lines.append(("OK", f"tape source ({source}): {path}"))
        else:
            lines.append(("WARN", "couldn't find the game -- paste its install folder or SaveGames folder"))
        sd = se.default_saves_dir()
        if sd:
            n = sum(1 for f in sd.glob("Player_Save*.sav") if se._SLOT_RE.match(f.name))
            lines.append(("OK", f"{n} save slot(s) on the shelf"))
        self.game_running = se.is_game_running(self.project)
        lines.append(("WARN", "RetroRewind is running -- edits stay locked until it closes") if self.game_running
                     else ("OK", "game is closed -- safe to edit"))
        if self.game_running:
            say("GAME", "RetroRewind is running -- edits locked until it closes", logging.WARNING)
        lines.append(("OK", f"auto-backup before every write · last {se.KEEP_LAST_N_BACKUPS} kept per slot"))
        lines.append(("OK", "console online · ready ▶"))
        self._refresh_state()
        return lines

    def _auto_path(self):
        override = getattr(self.args, "saves_dir", None)
        if override:
            return Path(override), "command line"
        last = self.settings.get("last_path") or ""
        if last and Path(last).exists():
            return Path(last), "last used"
        game = se.find_game_install()
        if game:
            return game, "steam library"
        sd = se.default_saves_dir()
        if sd:
            return sd, "default save folder"
        return None, ""

    def _after_boot(self):
        if getattr(self.args, "join", None):
            self.coop.join_steam(self.args.join, "")
            self.coop.open()
        if self.path_edit.text().strip():
            self.scan()
        else:
            self._load_mods()

    # ----- jobs -----

    def _run(self, fn, done, kind="read", failed=None, label=""):
        """fn on a worker. label = what the snow screen says (e.g. RELOADING BACKUPS)"""
        job = Job(fn)
        self._jobs.add(job)
        if kind in ("write", "read"):
            self._active.append((job, kind, label or ("WRITING TO THE SAVE" if kind == "write" else "READING")))
        if kind == "write":
            self.writing += 1
            self._settling = True
        elif kind == "read":
            self.reading += 1

        def finish():
            self._jobs.discard(job)
            self._active[:] = [a for a in self._active if a[0] is not job]
            if kind == "write":
                self.writing -= 1
            elif kind == "read":
                self.reading -= 1
            self._refresh_state()

        def ok(result):
            finish()
            done(result)

        def bad(exc):
            finish()
            (failed or self._job_failed)(exc)

        job.signals.done.connect(ok)
        job.signals.failed.connect(bad)
        self._refresh_state()
        self.pool.start(job)

    def _job_failed(self, exc):
        if isinstance(exc, se.SaveEditorError):
            say("ERROR", str(exc).replace("\n", " "), logging.ERROR)
            NeonDialog.error(self, "THAT DIDN'T WORK", str(exc))
        else:
            tb = getattr(exc, "rr_traceback", "")
            say("ERROR", f"unexpected error: {exc!r}", logging.ERROR)
            for line in tb.strip().splitlines():
                say("ERROR", line, logging.DEBUG)
            NeonDialog.error(self, "UNEXPECTED ERROR",
                             f"{exc}\n\nNothing was changed unless the console says it was written. "
                             "The full traceback is in the console (BYTE DETAIL on).")

    # ----- state -----

    def _report(self) -> se.SlotReport | None:
        return self.reports.get(str(self.selected.path)) if self.selected else None

    def _name(self, slot) -> str:
        """the store name the player typed in-game, falling back to the file name"""
        rep = self.reports.get(str(slot.path)) if slot else None
        return (rep.store_name if rep and rep.store_name else slot.name) if slot else ""

    def _h(self, slot) -> str:
        """in-game name for rich-text dialogs, with the file name in muted text"""
        n = self._name(slot)
        tail = f" <span style='color:{T.MUTED}'>({slot.name})</span>" if n != slot.name else ""
        return f"{escape(n)}{tail}"

    def _tag(self, slot) -> str:
        """in-game name + file name for the console / status bar"""
        n = self._name(slot)
        return f"{n} ({slot.name})" if n != slot.name else slot.name

    def _refresh_state(self):
        if self.writing:
            self.osd.set_state("rec", "WRITING TO THE SAVE…", T.PINK)
        elif self.reading:
            self.osd.set_state("search", "READING…", T.CYAN)
        elif self.game_running:
            self.osd.set_state("play", "GAME RUNNING · EDITS LOCKED", T.WARN)
        elif not self.slots:
            self.osd.set_state("stop", "NO TAPE LOADED", T.MUTED)
        else:
            self.osd.set_state("stop", "SAFE TO EDIT", T.OK)
        self.console.set_recording(bool(self.writing))
        # snow while a write AND its re-reads run, that's where the lag is
        if self.writing or self._settling:
            writes = [a[2] for a in self._active if a[1] == "write"]
            reads = [a[2] for a in self._active if a[1] == "read"]
            if writes:
                self.crt.set_static_text(writes[-1], "● REC · writing to the save")
            elif reads:
                self.crt.set_static_text(reads[-1], "▶▶ SEARCH · re-reading what changed")
            self.crt.set_static(True)
        if self._settling and not self.writing and not self.reading:
            # the write's done-callback queues re-reads after this, check once it has
            QTimer.singleShot(0, self._end_settle)
        self._sync_actions()

    def _end_settle(self):
        if self._settling and not self.writing and not self.reading:
            self._settling = False
            self.crt.set_static_text("✓ DONE", "■ STOP · tracking restored", done=True)
            self.crt.set_static(False)

    def _sync_actions(self):
        rep = self._report()
        idle = not self.writing
        can = bool(self.selected) and idle and not self.game_running and rep is not None
        lock_tip = "close the game first" if self.game_running else ""

        def ok(key):
            c = rep.check(key) if rep else None
            return c is not None and c.status == "ok"

        has_money = can and ok("money")
        self._update_money_preview()
        self.amount.setEnabled(bool(rep) and ok("money"))
        for b in self.mode_btns.values():
            b.setEnabled(bool(rep) and ok("money"))

        has_level = can and ok("level")
        cur = rep.stats.level if rep else None
        self.level_btn.setEnabled(has_level and self.level_spin.value() != cur)
        self.max_btn.setEnabled(has_level and cur != se.MAX_LEVEL)
        self.level_spin.setEnabled(bool(rep) and ok("level"))

        drift = rep is not None and ok("money") and ok("display") and \
            round(rep.stats.money * 100) != round(rep.stats.display_money * 100)
        self.sync_btn.setEnabled(has_money and ok("display") and drift)

        day = rep.stats.season_day if rep else None
        self.season_btn.setEnabled(can and ok("season_day") and day is not None and day < se.SEASON_LENGTH)
        # waking up on day N writes N-1: the earliest pick is 2 days ahead
        self.day_btn.setEnabled(can and ok("season_day") and day is not None and self.day_spin.value() >= day + 2)
        self.day_spin.setEnabled(bool(rep) and ok("season_day"))

        mod = self._selected_mod()
        free = idle and not self.game_running and self.layout_g is not None
        self.mod_on_btn.setEnabled(free and mod is not None and mod.managed and mod.status in ("off", "missing"))
        self.mod_off_btn.setEnabled(free and mod is not None and mod.status in ("on", "missing", "external"))
        self.mod_del_btn.setEnabled(idle and not self.game_running and mod is not None)
        self._sync_ue4ss(free)
        self.open_paks_btn.setEnabled(self.layout_g is not None)
        self.open_lua_btn.setEnabled(bool(self.layout_g and self.layout_g.lua_mods))
        for b in (self.mod_on_btn, self.mod_off_btn, self.mod_del_btn, self.season_btn, self.day_btn):
            b.setToolTip(lock_tip)

        self.rewind_btn.setEnabled(can and self._selected_backup() is not None)
        self.export_btn.setEnabled(bool(self.selected) and idle)
        self.import_btn.setEnabled(self.saves_dir is not None and idle and not self.game_running)
        self.inspect_btn.setEnabled(bool(self.selected) and not self.reading)
        self.scan_btn.setEnabled(not self.writing)
        self.open_btn.setEnabled(self.saves_dir is not None)
        self.play_btn.setEnabled(idle and not self.game_running)
        self.play_btn.setText("▶ RUNNING" if self.game_running else "▶ PLAY SOLO")
        self.play_btn.setToolTip("the game is already running" if self.game_running
                                 else "wait for the save to finish writing" if not idle
                                 else "start Retro Rewind through Steam, without the co-op mod")
        if hasattr(self, "coop"):
            self.coop._sync()
        for b in (self.money_btn, self.level_btn, self.max_btn, self.sync_btn, self.rewind_btn, self.import_btn):
            b.setToolTip(lock_tip)

        if self.saves_dir:
            parts = self.saves_dir.parts
            sd = "…\\" + "\\".join(parts[-3:]) if len(parts) > 3 else str(self.saves_dir)
            self.status_r.setToolTip(str(self.saves_dir))
        else:
            sd = "no save folder"
        self.status_r.setText(f"{sd}  ·  v{VERSION}")

    def _flash(self, text):
        self.status.setText(text)
        self.hint_timer.start(8000)

    def _next_hint(self):
        self._hint_i = (self._hint_i + 1) % len(HINTS)
        self.status.setText(HINTS[self._hint_i])

    # ----- game watcher -----

    def _watch_game(self):
        invite = cl.take_join()         # "Join Game" in Steam, passed on by a second copy of the editor
        if invite:
            self.coop.join_steam(invite, "")
            self._open_coop()
        if self._watch_busy:
            return
        self._watch_busy = True
        project = self.project

        def done(running):
            self._watch_busy = False
            self._set_game_running(bool(running))

        def failed(_e):
            self._watch_busy = False

        self._run(lambda: se.is_game_running(project), done, kind="watch", failed=failed)

    def _set_game_running(self, running):
        if running == self.game_running:
            return
        self.game_running = running
        if running:
            say("GAME", f"{self.project} started -- edits locked until it closes", logging.WARNING)
        else:
            say("GAME", f"{self.project} closed -- safe to edit. rescanning (the game may have saved)")
            if self.saves_dir:
                QTimer.singleShot(1200, self.scan)
        self.coop.on_game(running)
        self._refresh_state()

    def _open_coop(self):
        self.coop.open()

    def _play_game(self):
        """PLAY SOLO: the game without the co-op mod"""
        if self.writing:
            return
        if se.is_game_running(self.project):
            self._set_game_running(True)
            return
        layout = self.layout_g
        if not (layout and cl.setup_state(layout).enabled):
            self._launch_game()
            return

        def done(_r):
            self._load_mods()
            self._launch_game()

        self._run(lambda: cl.switch_off(layout), done, kind="write", label="SWITCHING CO-OP OFF")

    def _launch_game(self):
        """launch through steam (overlay, cloud saves), the exe if steam won't"""
        say("GAME", f"launching Retro Rewind (steam app {se.STEAM_APP_ID})")
        if QDesktopServices.openUrl(QUrl(f"steam://rungameid/{se.STEAM_APP_ID}")):
            self._flash("▶ starting the game through Steam -- edits lock while it runs")
            return
        game = self.layout_g.install if self.layout_g else se.find_game_install()
        exe = game / f"{self.project}.exe" if game else None
        if exe and exe.is_file():
            say("GAME", f"Steam didn't answer, starting {exe} directly", logging.WARNING)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(exe)))
            self._flash("▶ starting the game -- edits lock while it runs")
        else:
            say("GAME", "couldn't launch: Steam didn't answer and the game exe wasn't found", logging.ERROR)
            NeonDialog.ask(self, "CAN'T START THE GAME", "Steam didn't respond and the game's exe couldn't be "
                           "found. Start Retro Rewind from Steam instead.", [("ok", "OK", "")])

    def _guard_game(self) -> bool:
        running = se.is_game_running(self.project)
        self._set_game_running(running)
        if running:
            NeonDialog.ask(self, "GAME IS RUNNING",
                           "RetroRewind is running. Close the game fully before editing a save, or it may "
                           "overwrite your changes when it autosaves or exits.", [("ok", "OK", "")])
            say("GAME", "blocked an edit: the game is running", logging.WARNING)
            return False
        return True

    # ----- source / scan -----

    def _browse(self):
        start = self.path_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Pick the RetroRewind install folder or its SaveGames folder",
                                                  start)
        if chosen:
            self.path_edit.setText(str(Path(chosen)))
            self.scan()

    def _auto_detect(self):
        def work():
            game = se.find_game_install()
            return game or se.default_saves_dir()

        def done(path):
            if path:
                self.path_edit.setText(str(path))
                self.scan()
            else:
                NeonDialog.ask(self, "NOT FOUND", "Couldn't find Retro Rewind in your Steam libraries or the "
                               "default save folder. Paste the game's install folder (or its SaveGames folder) "
                               "into TAPE SOURCE.", [("ok", "OK", "")])

        self._run(work, done)

    def _open_saves(self):
        if self.saves_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saves_dir)))

    def scan(self):
        if self.writing:
            return
        raw = self.path_edit.text().strip().strip('"')
        if not raw:
            NeonDialog.ask(self, "NO TAPE SOURCE", "Paste the game's install folder (or its SaveGames folder), "
                           "or press ⌖ AUTO-DETECT.", [("ok", "OK", "")])
            return
        self.settings.set("last_path", raw)
        say("SCAN", f"scanning {raw}")
        t0 = time.perf_counter()

        def work():
            sd = se.resolve_saves_dir(raw)
            slots = se.list_save_slots(sd)
            reports = {str(s.path): se.check_save(s.path) for s in slots}
            return sd, slots, reports, time.perf_counter() - t0

        self._run(work, self._scan_done, label="RESCANNING SAVE SLOTS")

    def _scan_done(self, res):
        sd, slots, reports, dt = res
        keep = str(self.selected.path) if self.selected else None
        self.saves_dir = sd
        self.project = se.project_name_from_saves_dir(sd)
        self.slots = slots
        self.reports = reports
        self._fill_slots(keep)
        bad = sum(r.status == "error" for r in reports.values())
        warn = sum(r.status == "warn" for r in reports.values())
        summary = f"post-update check: {len(slots) - bad - warn}/{len(slots)} slot(s) fully OK"
        if warn:
            summary += f", {warn} with warnings"
        if bad:
            summary += f", {bad} with ERRORS"
        say("DONE", f"read {len(slots)} slot(s) in {dt:.1f}s · {summary}", logging.WARNING if bad else logging.INFO)
        self._check_game_update(reports)
        self._load_mods()
        if not slots:
            NeonDialog.ask(self, "NO SAVES", f"No Player_SaveN.sav files in:<br>{sd}", [("ok", "OK", "")])
        self._flash(f"loaded {len(slots)} slot(s) from {sd}")

    def _check_game_update(self, reports):
        """this scan's field names / engine vs the last one, to flag a game update"""
        names, engine = {}, ""
        for r in reports.values():
            for prefix, name in r.names.items():
                names.setdefault(prefix, name)
            engine = engine or (r.engine or "")
        if not names:
            return
        known = self.settings.get("known_fields") or {}
        known_engine = self.settings.get("known_engine") or ""
        if not known:
            say("UPDATE", f"recorded {len(names)} field names + engine {engine or '?'} for future update checks")
        else:
            changed = [(p, known[p], n) for p, n in names.items() if p in known and known[p] != n]
            for p, old, new in changed:
                say("UPDATE", f"game update detected: {p}* was {old}, now {new}. Matching by prefix, so edits "
                              f"still find it.", logging.WARNING)
            if known_engine and engine and known_engine != engine:
                say("UPDATE", f"engine changed: {known_engine} -> {engine}", logging.WARNING)
            if not changed and (not known_engine or known_engine == engine):
                say("UPDATE", "save layout matches the last scan: no game update since then")
        self.settings.set("known_fields", {**known, **names}, save=False)
        if engine:
            self.settings.set("known_engine", engine, save=False)
        self.settings.save()

    def _fill_slots(self, keep_path=None):
        t = self.slot_table
        t.blockSignals(True)
        t.setRowCount(0)
        select_row = 0 if self.slots else -1
        for i, s in enumerate(self.slots):
            r = self.reports.get(str(s.path))
            t.insertRow(i)
            name_item = _item(self._name(s), T.OSD, data=str(s.path))
            name_item.setToolTip(s.name)        # the file / default slot name, on hover only
            t.setItem(i, 0, name_item)
            t.setItem(i, 1, _item(s.modified.strftime("%Y-%m-%d %H:%M"), T.MUTED))
            lv = "?" if r is None or r.stats.level is None else str(r.stats.level)
            t.setItem(i, 2, _item(lv, T.CYAN, CENTER))
            t.setItem(i, 3, _item(money(r.stats.money) if r else "?", T.OSD, RIGHT))
            if r is None or r.status == "error":
                chk, col = "✕ ERR", T.ERR
            elif r.status == "warn":
                chk, col = "⚠ WARN", T.WARN
            else:
                chk, col = "✓ OK", T.OK
            it = _item(chk, col, CENTER)
            if r:
                it.setToolTip("\n".join(f"{c.label}: {c.message}" for c in r.checks))
            t.setItem(i, 4, it)
            if keep_path and str(s.path) == keep_path:
                select_row = i
        if select_row >= 0:
            t.selectRow(select_row)     # still blocked: _on_select runs exactly once, below
        t.blockSignals(False)
        self._on_select()

    # ----- selection -----

    def _on_select(self):
        rows = self.slot_table.selectionModel().selectedRows()
        prev = str(self.selected.path) if self.selected else None
        if not rows:
            self.selected = None
        else:
            path = self.slot_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
            self.selected = next((s for s in self.slots if str(s.path) == path), None)
        self._show_slot()
        if self.selected and str(self.selected.path) != prev:
            say("UI", f"selected {self.selected.name}")
        self._load_backups()
        self._refresh_state()

    def _show_slot(self):
        rep = self._report()
        s = self.selected
        if not s or not rep:
            self.slot_info.setText("no slot selected")
            self.money_now.setText("--")
            self.level_now.setText("--")
            self.preview_info.setText("--")
            self.season_now.setText("--")
            self.season_sub.setText("")
            return
        st = rep.stats
        if st.season_day is not None:
            self.season_now.setText(f"day {st.season_day} / {se.SEASON_LENGTH}")
            played = f"{st.days_passed:,} days played" if st.days_passed is not None else ""
            last = " · last day: sleep to start the next season" if st.season_day >= se.SEASON_LENGTH else ""
            self.season_sub.setText(played + last)
            if 1 <= st.season_day <= se.SEASON_LENGTH:
                # days only go forward, tomorrow is one sleep: start 2 days ahead
                first = min(st.season_day + 2, se.SEASON_LENGTH)
                self.day_spin.blockSignals(True)
                self.day_spin.setRange(first, se.SEASON_LENGTH)
                self.day_spin.setValue(first)
                self.day_spin.blockSignals(False)
        elif st.days_passed is not None:
            # the game leaves the day out of the save on day 1
            self.season_now.setText(f"day 1 / {se.SEASON_LENGTH}")
            self.season_sub.setText(f"{st.days_passed:,} days played · day 1: sleep once in-game before "
                                    f"changing the day")
        else:
            self.season_now.setText("--")
            self.season_sub.setText("no season-day field in this save")
        self.money_now.setText(money(st.money))
        self.level_now.setText("--" if st.level is None else str(st.level))
        if st.level is not None:
            self.level_spin.blockSignals(True)
            self.level_spin.setValue(st.level)
            self.level_spin.blockSignals(False)
        checks = "  ".join(
            f"<span style='color:{ {'ok': T.OK, 'warn': T.WARN}.get(c.status, T.ERR) }'>"
            f"{ {'ok': '✓', 'warn': '⚠'}.get(c.status, '✕') } {c.label}</span>" for c in rep.checks)
        xp = "--" if st.experience is None else f"{st.experience:,}"
        self.slot_info.setText(
            f"<span style='color:{T.OSD}'><b>{escape(self._name(s))}</b></span>"
            f"<span style='color:{T.MUTED}'> · {s.name}</span>"
            f"<span style='color:{T.MUTED}'> · {rep.size_bytes / 1048576:.2f} MB · last played "
            f"{s.modified:%Y-%m-%d %H:%M}</span><br>"
            f"<span style='color:{T.MUTED}'>XP</span> {xp} &nbsp; "
            f"<span style='color:{T.MUTED}'>save-select preview</span> {money(st.display_money)}<br>"
            f"{checks}<br>"
            f"<span style='color:{T.BORDER_HI}'>UE {rep.engine or '?'}</span>")
        if st.money is not None and st.display_money is not None:
            same = round(st.money * 100) == round(st.display_money * 100)
            col = T.OK if same else T.WARN
            note = "in step" if same else "drifted"
            self.preview_info.setText(
                f"save-select screen shows <b style='color:{col}'>{money(st.display_money)}</b> · real money "
                f"<b style='color:{T.OSD}'>{money(st.money)}</b> · <span style='color:{col}'>{note}</span>")
        else:
            self.preview_info.setText("this save is missing the money or preview field")

    # ----- money -----

    def _mode(self):
        return next((k for k, b in self.mode_btns.items() if b.isChecked()), "add")

    def _fill_all(self):
        rep = self._report()
        if rep and rep.stats.money is not None:
            self.amount.setText(f"{rep.stats.money:.2f}")

    def _money_plan(self):
        """(mode, cents, old $, new $) or SaveEditorError with a friendly reason"""
        rep = self._report()
        if not rep:
            raise se.SaveEditorError("pick a slot first")
        if rep.stats.money is None:
            raise se.SaveEditorError("this save has no money field yet (play the first day, then save)")
        mode = self._mode()
        cents = se.parse_amount(self.amount.text())
        now = round(rep.stats.money * 100)
        if mode != "set" and cents == 0:
            raise se.SaveEditorError("amount must be more than $0.00")
        new = now + cents if mode == "add" else now - cents if mode == "remove" else cents
        if new < 0:
            raise se.SaveEditorError(f"that's more than this save has ({money(rep.stats.money)}). "
                                     f"Use ALL to empty it, or SET for an exact total")
        return mode, cents, now / 100, new / 100

    def _update_money_preview(self):
        mode = self._mode()
        self.all_chip.setVisible(mode == "remove")
        self.money_btn.setText({"add": "+ ADD MONEY", "remove": "− REMOVE MONEY", "set": "= SET MONEY"}[mode])
        self.money_btn.setObjectName("danger" if mode == "remove" else "primary")
        T.repolish(self.money_btn)
        if not self.amount.text().strip():
            self.money_preview.setObjectName("hint")
            self.money_preview.setText({"add": "type how much to add", "remove": "type how much to take away",
                                        "set": "type the exact total you want"}[mode] if self._report()
                                       else "pick a slot, then type an amount")
            T.repolish(self.money_preview)
            self.money_btn.setEnabled(False)
            return
        try:
            _mode, cents, old, new = self._money_plan()
        except se.SaveEditorError as e:
            self.money_preview.setObjectName("previewBad")
            self.money_preview.setText(f"✕ {e}")
            T.repolish(self.money_preview)
            self.money_btn.setEnabled(False)
            return
        delta = new - old
        sign = "+" if delta >= 0 else "−"
        self.money_preview.setObjectName("preview")
        self.money_preview.setText(f"{money(old)}  ▶  {money(new)}     ({sign}${abs(delta):,.2f})")
        T.repolish(self.money_preview)
        self.money_btn.setEnabled(bool(self.selected) and not self.writing and not self.game_running)

    def _apply_money(self):
        if not self.money_btn.isEnabled():
            return
        try:
            mode, cents, old, new = self._money_plan()
        except se.SaveEditorError as e:
            NeonDialog.error(self, "CAN'T DO THAT", str(e))
            return
        if not self._guard_game():
            return
        slot = self.selected
        verb = {"add": f"ADD ${cents / 100:,.2f} TO", "remove": f"REMOVE ${cents / 100:,.2f} FROM",
                "set": "SET THE MONEY ON"}[mode]
        body = (f"<b>{verb} {self._h(slot)}?</b><br><br>"
                f"real money: <b>{money(old)}</b> &nbsp;▶&nbsp; <b style='color:{T.PINK}'>{money(new)}</b><br>"
                f"<span style='color:{T.MUTED}'>The save-select screen is synced to the new total too. "
                f"The current save is backed up first.</span>")
        btn = {"add": "+ ADD", "remove": "− REMOVE", "set": "= SET"}[mode]
        if NeonDialog.ask(self, "CONFIRM MONEY EDIT", body,
                          [("no", "CANCEL", ""), ("go", btn, "danger" if mode == "remove" else "primary")]) != "go":
            say("UI", "money edit canceled")
            return
        path = slot.path
        verb_ing = {"add": "ADDING", "remove": "REMOVING", "set": "SETTING"}[mode]
        self._run(lambda: se.change_money(path, mode, cents), lambda r: self._money_done(slot, r), "write",
                  label=f"{verb_ing} ${cents / 100:,.2f}" if mode != "set" else f"SETTING MONEY TO ${cents / 100:,.2f}")

    def _money_done(self, slot, r: se.MoneyResult):
        extra = f" · preview {money(r.display[0])} ▶ {money(r.display[1])}" if r.display else ""
        say("DONE", f"{self._tag(slot)}: money {money(r.old)} ▶ {money(r.new)}{extra} · backup {r.backup_path.name}")
        self.amount.clear()
        self._after_write(slot, f"{self._name(slot)}: money is now {money(r.new)} (save-select screen synced)")

    # ----- level / sync -----

    def _apply_level(self, level):
        rep = self._report()
        if not rep or not self._guard_game():
            return
        slot = self.selected
        body = (f"<b>SET {self._h(slot)} TO LEVEL {level}?</b><br><br>"
                f"level: <b>{rep.stats.level}</b> &nbsp;▶&nbsp; <b style='color:{T.PINK}'>{level}</b><br>"
                f"<span style='color:{T.MUTED}'>The current save is backed up first.</span>")
        if NeonDialog.ask(self, "CONFIRM LEVEL EDIT", body,
                          [("no", "CANCEL", ""), ("go", "★ SET LEVEL", "primary")]) != "go":
            say("UI", "level edit canceled")
            return
        path = slot.path

        def done(res):
            old, new, backup = res
            say("DONE", f"{self._tag(slot)}: level {old} ▶ {new} · backup {backup.name}")
            self._after_write(slot, f"{self._name(slot)}: level is now {new}")

        self._run(lambda: se.set_level(path, level), done, "write", label=f"SETTING LEVEL {level}")

    def _apply_sync(self):
        rep = self._report()
        if not rep or not self._guard_game():
            return
        slot = self.selected
        body = (f"<b>SYNC THE SAVE-SELECT PREVIEW ON {self._h(slot)}?</b><br><br>"
                f"preview: <b>{money(rep.stats.display_money)}</b> &nbsp;▶&nbsp; "
                f"<b style='color:{T.PINK}'>{money(rep.stats.money)}</b> (the real money)<br>"
                f"<span style='color:{T.MUTED}'>Only the preview changes. A backup is made first.</span>")
        if NeonDialog.ask(self, "CONFIRM SYNC", body, [("no", "CANCEL", ""), ("go", "SYNC", "primary")]) != "go":
            return
        path = slot.path

        def done(res):
            old, new, backup = res
            say("DONE", f"{self._tag(slot)}: save-select preview {money(old)} ▶ {money(new)} · backup {backup.name}")
            self._after_write(slot, f"{self._name(slot)}: preview now matches the real money")

        self._run(lambda: se.sync_money_display(path), done, "write", label="SYNCING SAVE-SELECT MONEY")

    def _apply_season(self):
        rep = self._report()
        if not rep or not self.season_btn.isEnabled() or not self._guard_game():
            return
        slot = self.selected
        body = (f"<b>SKIP {self._h(slot)} TO THE END OF THIS SEASON?</b><br><br>"
                f"today: <b>day {rep.stats.season_day}</b> &nbsp;▶&nbsp; "
                f"<b style='color:{T.WARN}'>day {se.SEASON_LENGTH}</b> (last day of the season)<br><br>"
                f"<span style='color:{T.MUTED}'>Days played moves forward by the same amount, so the save-select "
                f"menu and release dates keep up. Load the slot and sleep once, and the next season begins on "
                f"day 1. A backup is made first.</span>")
        if NeonDialog.ask(self, "CONFIRM SEASON SKIP", body,
                          [("no", "CANCEL", ""), ("go", "▶▶ SKIP", "danger")]) != "go":
            say("UI", "season skip canceled")
            return
        path = slot.path

        def done(res):
            old, new, backup = res
            say("DONE", f"{self._tag(slot)}: season day {old} ▶ {new} · sleep once in-game to start the next "
                        f"season · backup {backup.name}")
            self._after_write(slot, f"{self._name(slot)}: last day of the season, sleep in-game to roll over")

        self._run(lambda: se.skip_to_season_end(path), done, "write", label="FAST-FORWARDING TO SEASON END")

    def _apply_day(self, day):
        rep = self._report()
        if not rep or not self.day_btn.isEnabled() or not self._guard_game():
            return
        slot = self.selected
        cur = rep.stats.season_day
        night = day - 1
        jump = night - cur
        passed = rep.stats.days_passed
        played = (f"days played: <b>{passed:,}</b> &nbsp;▶&nbsp; <b style='color:{T.PINK}'>{passed + jump:,}</b><br>"
                  if passed is not None else "")
        steps = (
            "Load the slot and <b>open the store</b> right away.",
            "As soon as the day timer starts, <b>close the store</b>.",
            f"<b>Wait until 12 PM</b> in-game.",
            "<b>Close the store</b> and go to sleep.",
            f"You wake up on <b style='color:{T.PINK}'>day {day}</b> with the day + season banner.",
        )
        rows = "".join(
            f"<tr><td width='26' valign='top' style='color:{T.WARN}; font-weight:bold;'>{i}.</td>"
            f"<td style='color:{T.OSD};'>{s}</td></tr>" for i, s in enumerate(steps, 1))
        how = (f"<table width='100%' cellspacing='0' cellpadding='10' "
               f"style='background-color:{T.WARN_DK}; border: 2px solid {T.WARN};'><tr><td>"
               f"<span style='color:{T.WARN}; font-size:11pt; font-weight:bold;'>"
               f"&gt;&gt; FASTEST WAY TO GET TO DAY {day}</span>"
               f"<table cellspacing='0' cellpadding='3' style='margin-top:6px;'>{rows}</table>"
               f"</td></tr></table>")
        body = (f"<b>WAKE {self._h(slot)} UP ON DAY {day}?</b><br><br>"
                f"the save goes to the night before: <b>day {cur}</b> &nbsp;▶&nbsp; "
                f"<b style='color:{T.PINK}'>day {night}</b> ({jump} day{'s' if jump != 1 else ''} skipped)<br>"
                f"{played}<br>{how}"
                f"<p style='margin-top:10px; color:{T.MUTED};'>Sleeping into the day is what makes the save-select "
                f"menu and that day's new releases and computer bundles catch up. The season stays the same. A "
                f"backup is made first.</p>")
        if NeonDialog.ask(self, "WAKE UP ON A DAY", body,
                          [("no", "CANCEL", ""), ("go", "▶ SET UP", "primary")], width=580) != "go":
            say("UI", "day edit canceled")
            return
        path = slot.path

        def done(res):
            old, new, backup = res
            say("DONE", f"{self._tag(slot)}: season day {old} ▶ {new} (the night before day {day}) · sleep once "
                        f"in-game to wake up on day {day} · backup {backup.name}")
            self._after_write(slot, f"{self._name(slot)}: sleep once in-game to wake up on day {day}")

        self._run(lambda: se.wake_up_on_day(path, day), done, "write", label=f"SETTING UP DAY {day}")

    def _after_write(self, slot, flash):
        self.crt.roll(fast=True)
        self.title.kick()
        self._flash("✓ " + flash)
        self._refresh_slot(slot.path)

    def _refresh_slot(self, path: Path):
        def work():
            st = path.stat()
            slot = se.SaveSlot(path.stem, path, st.st_size, datetime.datetime.fromtimestamp(st.st_mtime))
            return slot, se.check_save(path)

        def done(res):
            slot, rep = res
            self.slots = [slot if str(s.path) == str(path) else s for s in self.slots]
            if not any(str(s.path) == str(path) for s in self.slots):
                self.slots.append(slot)
                self.slots.sort(key=lambda s: s.number)
            self.reports[str(path)] = rep
            self._fill_slots(str(path))
            if self.inspect_for == str(path):
                self.inspect_count.setText("this slot changed since it was read: ⌕ READ SLOT again")

        self._run(work, done, label="RELOADING SAVE")

    # ----- rewind -----

    def _load_backups(self):
        slot = self.selected
        self.backup_table.setRowCount(0)
        self.backups = []
        if not slot:
            self.backup_count.setText("")
            return
        self.backup_count.setText("reading backups…")

        cache = dict(self._backup_stats)     # backups never change once written: only read new ones

        def work():
            out, fresh = [], {}
            for b in se.list_backups(slot.path):
                key = (str(b.path), b.size_bytes, b.when.timestamp())
                if key in cache:
                    out.append((b, cache[key]))
                    continue
                try:
                    st = se.get_stats(b.path)
                except Exception:
                    st = None
                fresh[key] = st
                out.append((b, st))
            return out, fresh

        def done(res):
            rows, fresh = res
            self._backup_stats.update(fresh)
            if self.selected is not slot:
                return
            self.backups = rows
            t = self.backup_table
            t.setRowCount(0)
            for i, (b, st) in enumerate(rows):
                t.insertRow(i)
                t.setItem(i, 0, _item(f"{b.when:%Y-%m-%d %H:%M:%S}", T.OSD, data=i))
                t.setItem(i, 1, _item(b.label, T.TEXT))
                t.setItem(i, 2, _item("editor" if b.kind == "editor" else "game",
                                      T.PINK if b.kind == "editor" else T.CYAN, CENTER))
                t.setItem(i, 3, _item("?" if not st or st.level is None else str(st.level), T.CYAN, CENTER))
                t.setItem(i, 4, _item(money(st.money) if st else "?", T.OSD, RIGHT))
                t.setItem(i, 5, _item(f"{b.size_bytes / 1048576:.2f} MB", T.MUTED, RIGHT))
            ed = sum(b.kind == "editor" for b, _ in rows)
            self.backup_count.setText(f"{len(rows)} on the shelf · {ed} by the editor, {len(rows) - ed} by the game")
            self._sync_actions()

        self._run(work, done, label="RELOADING BACKUPS")

    def _selected_backup(self):
        rows = self.backup_table.selectionModel().selectedRows() if self.backup_table.selectionModel() else []
        if not rows:
            return None
        i = self.backup_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        return self.backups[i] if 0 <= i < len(self.backups) else None

    def _apply_rewind(self):
        sel = self._selected_backup()
        rep = self._report()
        if not sel or not rep or not self.rewind_btn.isEnabled() or not self._guard_game():
            return
        b, st = sel
        slot = self.selected
        to = f"level {st.level} · {money(st.money)}" if st else "unknown stats"
        body = (f"<b>REWIND {self._h(slot)}?</b><br><br>"
                f"now: <b>level {rep.stats.level} · {money(rep.stats.money)}</b><br>"
                f"to: &nbsp;<b style='color:{T.WARN}'>{to}</b> &nbsp;<span style='color:{T.MUTED}'>"
                f"({b.label}, {b.when:%Y-%m-%d %H:%M})</span><br><br>"
                f"<span style='color:{T.MUTED}'>Everything in the slot goes back to that point, not just money "
                f"and level. The current save is backed up first, so you can rewind this rewind.</span>")
        if NeonDialog.ask(self, "CONFIRM REWIND", body, [("no", "CANCEL", ""), ("go", "◀◀ REWIND", "danger")]) != "go":
            say("UI", "rewind canceled")
            return
        path, src = slot.path, b.path

        def done(safety):
            say("DONE", f"{self._tag(slot)} rewound to {src.name} · previous save kept as {safety.name}")
            self._after_write(slot, f"{self._name(slot)} rewound to {b.when:%Y-%m-%d %H:%M}")

        self._run(lambda: se.restore_backup(path, src), done, "write", label="REWINDING TAPE")

    # ----- tapes -----

    def _export(self):
        slot = self.selected
        if not slot:
            return
        docs = Path.home() / "Documents"
        default = (docs if docs.exists() else Path.home()) / f"{slot.name}_{datetime.date.today():%Y-%m-%d}.zip"
        dest, _ = QFileDialog.getSaveFileName(self, "Record a tape", str(default), "Retro Rewind tape (*.zip)")
        if not dest:
            return
        dest = Path(dest)
        if dest.suffix.lower() != ".zip":
            dest = dest.with_suffix(dest.suffix + ".zip")

        def done(path):
            say("DONE", f"tape recorded: {path}")
            self._flash(f"✓ tape recorded: {path.name}")
            if NeonDialog.ask(self, "TAPE RECORDED", f"{self._h(slot)} saved to<br><b>{escape(str(path))}</b>",
                              [("open", "OPEN FOLDER", ""), ("ok", "OK", "primary")]) == "open":
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

        self._run(lambda: se.export_slot(slot.path, dest), done, label="RECORDING TAPE")

    def _import(self):
        if not self.saves_dir:
            return
        docs = Path.home() / "Documents"
        src, _ = QFileDialog.getOpenFileName(self, "Play a tape", str(docs if docs.exists() else Path.home()),
                                             "Retro Rewind tapes (*.zip *.sav);;All files (*.*)")
        if src:
            self._run(lambda: se.read_tape(Path(src)), self._tape_loaded, label="CHECKING TAPE")

    def _tape_loaded(self, tape: se.TapeInfo):
        st = tape.report.stats
        m = tape.manifest or {}
        combo = QComboBox()
        used = {s.number: s for s in self.slots}
        for s in self.slots:
            r = self.reports.get(str(s.path))
            desc = f" · lv {r.stats.level} · {money(r.stats.money)}" if r else ""
            combo.addItem(f"{self._tag(s)} -- replace (backed up first){desc}", s.number)
        top = max([4, *used.keys()])
        for n in range(1, top + 2):
            if n not in used:
                combo.addItem(f"Player_Save{n} -- empty slot", n)
        if self.selected:
            combo.setCurrentIndex(max(0, combo.findData(self.selected.number)))
        extra = QWidget()
        el = QVBoxLayout(extra)
        el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(label("PUT IT IN", "fieldLabel"))
        el.addWidget(combo)
        el.addWidget(label("If the game doesn't list a new slot number, import over an existing one instead.",
                           "hint", wrap=True))
        origin = f"recorded {m.get('exported_at', '?')} from {m.get('slot', '?')}" if m else "raw .sav file"
        tape_name = tape.report.store_name or tape.source.name
        body = (f"<b>{escape(tape_name)}</b> <span style='color:{T.MUTED}'>({escape(tape.source.name)} · "
                f"{escape(origin)})</span><br><br>"
                f"level <b>{st.level}</b> · money <b>{money(st.money)}</b> · XP {st.experience or 0:,} · "
                f"{len(tape.data) / 1048576:.2f} MB<br>"
                f"<span style='color:{T.OK}'>✓ checked: real Unreal save with a level field"
                f"{', checksum matches' if m.get('sha256') else ''}</span>")
        if NeonDialog.ask(self, "PLAY THIS TAPE?", body, [("no", "CANCEL", ""), ("go", "▲ IMPORT", "danger")],
                          extra=extra, width=560) != "go":
            say("UI", "import canceled")
            return
        if not self._guard_game():
            return
        n = combo.currentData()
        sd = self.saves_dir

        def done(res):
            target, backup = res
            say("DONE", f"tape imported into {target.name}" + (f" · previous save kept as {backup.name}" if backup
                                                                 else ""))
            self.crt.roll(fast=True)
            self._flash(f"✓ tape imported into {target.name}")
            self.selected = se.SaveSlot(target.stem, target, 0, datetime.datetime.now())
            self.scan()

        self._run(lambda: se.import_tape(tape, sd, n), done, "write", label="IMPORTING TAPE")

    # ----- inspect -----

    def _inspect(self):
        slot = self.selected
        if not slot:
            return
        say("INSPECT", f"reading every field in {slot.name}…")

        def work():
            t0 = time.perf_counter()
            data = slot.path.read_bytes()
            rows = si.scan(data)
            return rows, time.perf_counter() - t0

        def done(res):
            rows, dt = res
            self.inspect_for = str(slot.path)
            self.prop_model.set_rows(rows)
            self.prop_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
            counts = {}
            for e in rows:
                counts[e.type] = counts.get(e.type, 0) + 1
            self.inspect_type.blockSignals(True)
            self.inspect_type.clear()
            self.inspect_type.addItem(f"all types ({len(rows):,})", "")
            for ty, n in sorted(counts.items(), key=lambda kv: -kv[1]):
                self.inspect_type.addItem(f"{ty} ({n:,})", ty)
            self.inspect_type.blockSignals(False)
            self._apply_inspect_filter()
            say("INSPECT", f"{slot.name}: {len(rows):,} fields in {dt:.2f}s · "
                           + ", ".join(f"{n:,} {t}" for t, n in sorted(counts.items(), key=lambda kv: -kv[1])[:6]))

        self._run(work, done)

    def _apply_inspect_filter(self):
        self.prop_model.set_filter(self.inspect_filter.text(), self.inspect_type.currentData() or "")
        if self.prop_model.all:
            name = Path(self.inspect_for).stem if self.inspect_for else ""
            self.inspect_count.setText(f"{name}: showing {len(self.prop_model.view):,} of "
                                       f"{len(self.prop_model.all):,} fields · read-only")

    def _copy_props(self):
        rows = sorted({i.row() for i in self.prop_view.selectionModel().selectedIndexes()})
        if not rows:
            return
        out = ["offset\tname\ttype\tvalue"]
        for r in rows:
            e = self.prop_model.view[r]
            out.append(f"0x{e.offset:08X}\t{e.name}\t{e.type}\t{e.value}")
        QGuiApplication.clipboard().setText("\n".join(out))
        self._flash(f"copied {len(rows)} field(s)")

    # ----- mods -----

    def _load_mods(self):
        cands = []
        if self.layout_g:
            cands.append(self.layout_g.install)
        if self.settings.get("game_dir"):
            cands.append(Path(self.settings.get("game_dir")))
        raw = self.path_edit.text().strip().strip('"')
        if raw:
            cands.append(Path(raw))

        def work():
            layout = None
            for c in cands:
                if not c.exists() or any(se._SLOT_RE.match(f.name) for f in c.glob("Player_Save*.sav")):
                    continue        # a save folder, not the game folder
                try:
                    layout = mm.game_layout(c)
                    break
                except mm.ModError:
                    continue
            if layout is None:
                game = se.find_game_install()
                if game:
                    try:
                        layout = mm.game_layout(game)
                    except mm.ModError:
                        pass
            return layout, mm.list_mods(layout)

        self._run(work, self._mods_loaded, label="RELOADING MODS")

    def _mods_loaded(self, res):
        self.layout_g, self.mods = res
        lay = self.layout_g
        self.videos_tab.set_project(lay.project if lay else None)
        self.lights_tab.set_layout(lay)
        self.coop.refresh()
        on = sum(m.status in ("on", "external") for m in self.mods)
        if lay:
            ue = lay.describe_ue4ss()
            ue_col = T.OK if lay.ue4ss_installed else T.MUTED
            where = str(lay.install)
            where = where if len(where) <= 48 else "…" + where[-46:]
            self.mods_info.setToolTip(str(lay.install))
            self.mods_info.setText(
                f"<span style='color:{T.MUTED}'>game</span> <b style='color:{T.OSD}'>{where}</b> · "
                f"<span style='color:{T.MUTED}'>UE4SS</span> <span style='color:{ue_col}'>{ue}</span> · "
                f"<span style='color:{T.MUTED}'>{on} on / {len(self.mods)} mod(s)</span>")
        else:
            self.mods_info.setText(f"<span style='color:{T.WARN}'>game folder not found</span> -- press "
                                   f"GAME FOLDER… and pick the RetroRewind install folder")
        t = self.mod_table
        t.blockSignals(True)
        t.setRowCount(0)
        states = {"on": ("● ON", T.OK), "off": ("○ OFF", T.MUTED), "missing": ("⚠ MISSING", T.WARN),
                  "external": ("● ON · manual", T.CYAN)}
        kinds = {"pak": "PAK", "lua": "LUA · UE4SS", "loader": "UE4SS LOADER"}
        for i, m in enumerate(self.mods):
            text, col = states.get(m.status, ("?", T.MUTED))
            t.insertRow(i)
            st = _item(text, col, data=i)
            if m.status == "missing":
                st.setToolTip("enabled, but some of its files are gone from the game folder (game update or "
                              "Steam file check?). ENABLE puts them back.")
            elif m.status == "external":
                st.setToolTip("installed by hand, not through the editor. DISABLE moves it into the library.")
            t.setItem(i, 0, st)
            t.setItem(i, 1, _item(m.name, T.OSD))
            t.setItem(i, 2, _item(kinds.get(m.kind, m.kind), T.PINK if m.kind == "pak" else T.CYAN))
            t.setItem(i, 3, _item(str(len(m.files)), T.MUTED, CENTER))
            size = f"{m.size / 1048576:.2f} MB" if m.size >= 1048576 else f"{m.size / 1024:.0f} KB"
            t.setItem(i, 4, _item(size, T.MUTED, RIGHT))
            t.setItem(i, 5, _item(m.source, T.MUTED))
        t.blockSignals(False)
        self._sync_actions()

    UE4SS_LOOK = {   # state -> (status text, color, button text, button style)
        "none": ("not installed", T.MUTED, "⬇ GET UE4SS", "primary"),
        "off": ("in the library, switched off", T.MUTED, "● TURN ON", "primary"),
        "on": ("● ON", T.OK, "○ TURN OFF", ""),
        "missing": ("⚠ files missing from the game (game update or Steam file check?)", T.WARN, "● REPAIR", "primary"),
        "manual": ("● ON · installed by hand", T.CYAN, "INSTALLED BY HAND", ""),
    }

    def _sync_ue4ss(self, free):
        state = mm.ue4ss_state(self.layout_g, self.mods)
        text, col, btn, style = self.UE4SS_LOOK[state]
        lib = mm.ue4ss_entry(self.mods)
        ver = f" <span style='color:{T.MUTED}'>· {escape(lib.source)}</span>" if lib else ""
        self.ue4ss_state.setText(f"<span style='color:{col}'>{text}</span>{ver}")
        self.ue4ss_btn.setText(btn)
        if self.ue4ss_btn.objectName() != style:
            self.ue4ss_btn.setObjectName(style)
            self.ue4ss_btn.style().unpolish(self.ue4ss_btn)
            self.ue4ss_btn.style().polish(self.ue4ss_btn)
        self.ue4ss_btn.setEnabled(free and state != "manual")
        self.ue4ss_btn.setToolTip(
            "close the game first" if self.game_running
            else "set the game folder first" if self.layout_g is None
            else "this UE4SS was copied in by hand; the editor leaves it alone" if state == "manual"
            else "")

    def _ue4ss_toggle(self):
        lay = self.layout_g
        if lay is None or self.writing or not self._guard_game():
            return
        state = mm.ue4ss_state(lay, self.mods)
        lib = mm.ue4ss_entry(self.mods)
        if state == "manual":
            return
        if state == "on":
            lua_on = [m.name for m in self.mods if m.kind == "lua" and m.status in ("on", "external")]
            if lua_on and NeonDialog.ask(
                    self, "TURN OFF UE4SS?",
                    "These Lua mods stop working while UE4SS is off (they stay installed and come back when "
                    "you turn it on again):<br><b>" + escape(", ".join(lua_on)) + "</b>",
                    [("no", "CANCEL", ""), ("go", "○ TURN OFF", "danger")]) != "go":
                return
            fn, what, busy = (lambda: mm.disable(lib.id, lay)), "switched off", "SWITCHING UE4SS OFF"
        elif state in ("off", "missing"):
            fn, what, busy = (lambda: mm.enable(lib.id, lay)), "switched on", "SWITCHING UE4SS ON"
        else:
            fn, what, busy = (lambda: mm.install_ue4ss(lay)), "downloaded and switched on", "DOWNLOADING UE4SS"

        def done(_r):
            say("DONE", f"UE4SS {what}")
            self.crt.roll(fast=True)
            self._flash(f"✓ UE4SS {what}")
            self._load_mods()

        self._run(fn, done, "write", label=busy)

    def _selected_mod(self) -> mm.Mod | None:
        sm = self.mod_table.selectionModel()
        rows = sm.selectedRows() if sm else []
        if not rows:
            return None
        i = self.mod_table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        return self.mods[i] if 0 <= i < len(self.mods) else None

    def _toggle_mod(self):
        m = self._selected_mod()
        if m:
            self._mod_action("enable" if m.status in ("off", "missing") else "disable")

    def _mod_action(self, action):
        mod = self._selected_mod()
        lay = self.layout_g
        if not mod or (lay is None and action != "uninstall") or self.writing or not self._guard_game():
            return
        if action == "enable":
            fn = lambda: mm.enable(mod.id, lay)
        elif action == "disable":
            fn = (lambda: mm.disable(mm.adopt(mod, lay).id, lay)) if not mod.managed else \
                (lambda: mm.disable(mod.id, lay))
        else:
            if mod.managed:
                body = (f"Remove <b>{mod.name}</b> from the game <i>and</i> delete it from the editor's library?"
                        f"<br><span style='color:{T.MUTED}'>To just switch it off, use DISABLE instead.</span>")
            else:
                body = (f"Delete <b>{mod.name}</b> from the game folder?<br><span style='color:{T.WARN}'>"
                        f"It was installed by hand and isn't in the editor's library, so this can't be undone. "
                        f"DISABLE would keep a copy instead.</span>")
            if NeonDialog.ask(self, "UNINSTALL MOD", body,
                              [("no", "CANCEL", ""), ("go", "✕ UNINSTALL", "danger")]) != "go":
                return
            fn = lambda: mm.uninstall(mod, lay)

        def done(_r):
            say("DONE", f"mod '{mod.name}': {action}d")
            self.crt.roll(fast=True)
            self._flash(f"✓ {mod.name}: {action}d")
            self._load_mods()

        self._run(fn, done, "write", label={"enable": "ENABLING MOD", "disable": "DISABLING MOD",
                                            "uninstall": "UNINSTALLING MOD"}[action])

    def _install_mods(self, paths):
        paths = [p for p in paths if p.exists()]
        if not paths or self.writing:
            return
        self.tabs.setCurrentWidget(self.mods_page)
        if not self._guard_game():
            return
        lay = self.layout_g
        if lay is None:
            say("MOD", "game folder unknown: mods go into the library, switch them on once it's set",
                logging.WARNING)
        say("MOD", f"installing {len(paths)} dropped item(s): " + ", ".join(p.name for p in paths))

        def done(added):
            ids = {m.id for m in added}
            off = [m for m in mm.list_mods(None) if m.id in ids and not m.enabled]
            say("DONE", f"installed {len(added)} mod(s): " + ", ".join(f"{m.name} ({m.kind})" for m in added))
            self.crt.roll(fast=True)
            self._flash(f"✓ installed {len(added)} mod(s)")
            self._load_mods()
            if off:
                lua = any(m.kind == "lua" for m in off)
                NeonDialog.ask(self, "ADDED, BUT NOT SWITCHED ON",
                               "In the library but not enabled yet: <b>" + ", ".join(m.name for m in off) + "</b><br>"
                               + ("Lua mods need UE4SS. Press ⬇ GET UE4SS at the top of ⚙ MODS, then ENABLE them."
                                  if lua else "The console says why."), [("ok", "OK", "")])

        self._run(lambda: mm.install_paths(paths, lay), done, "write",
                  label=f"INSTALLING {len(paths)} MOD{'S' if len(paths) != 1 else ''}")

    def _browse_mods(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Pick mods to install", str(Path.home() / "Downloads"),
                                                "Mods (*.pak *.utoc *.ucas *.zip);;All files (*.*)")
        if files:
            self._install_mods([Path(f) for f in files])

    def _pick_game_folder(self):
        start = str(self.layout_g.install) if self.layout_g else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Pick the RetroRewind install folder", start)
        if not chosen:
            return
        try:
            lay = mm.game_layout(Path(chosen))
        except mm.ModError as e:
            NeonDialog.error(self, "NOT THE GAME FOLDER", str(e))
            return
        self.settings.set("game_dir", str(lay.install))
        self.layout_g = lay
        say("MOD", f"game folder set to {lay.install}")
        self._load_mods()

    def _open_dir(self, which):
        lay = self.layout_g
        target = {"paks": lay.mods_paks if lay else None, "lua": lay.lua_mods if lay else None,
                  "lib": mm.LIB_DIR}[which]
        if target is None:
            return
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    # drag & drop anywhere on the window
    def _local_paths(self, mime):
        return [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []

    @staticmethod
    def _all_videos(paths) -> bool:
        return bool(paths) and all(p.suffix.lower() in vt.VIDEO_EXTS for p in paths)

    def _drop_target(self, paths):
        return self.videos_tab.drop_zone if self._all_videos(paths) else self.drop_zone

    def dragEnterEvent(self, e):
        paths = self._local_paths(e.mimeData())
        if paths:
            e.acceptProposedAction()
            videos = self._all_videos(paths)
            self.tabs.setCurrentWidget(self.videos_tab if videos else self.mods_page)
            self._drop_target(paths).set_hot(True)

    def dragMoveEvent(self, e):
        if self._local_paths(e.mimeData()):
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.drop_zone.set_hot(False)
        self.videos_tab.drop_zone.set_hot(False)

    def dropEvent(self, e):
        self.drop_zone.set_hot(False)
        self.videos_tab.drop_zone.set_hot(False)
        paths = self._local_paths(e.mimeData())
        if paths:
            e.acceptProposedAction()
            # let Explorer finish the drag first
            if self._all_videos(paths):
                QTimer.singleShot(0, lambda: self.videos_tab.add_files(paths))
            else:
                QTimer.singleShot(0, lambda: self._install_mods(paths))

    # ----- window -----

    def _restore_layout(self):
        for key, fn in (("geometry", self.restoreGeometry), ("split_main", self.main_split.restoreState),
                        ("split_body", self.body_split.restoreState)):
            raw = self.settings.get(key)
            if raw:
                try:
                    fn(QByteArray(base64.b64decode(raw)))
                except (ValueError, TypeError):
                    pass
        if not self.settings.get("geometry"):
            scr = QGuiApplication.primaryScreen().availableGeometry()
            self.resize(min(1240, scr.width() - 80), min(860, scr.height() - 80))
            self.move(scr.center() - self.rect().center())

    def showEvent(self, e):
        super().showEvent(e)
        try:
            hwnd = int(self.winId())
            dwm = ctypes.windll.dwmapi
            for attr, val in ((20, 1), (35, T.colorref(T.BG)), (36, T.colorref(T.PINK)), (34, T.colorref(T.PINK_DK))):
                v = ctypes.c_int(val)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
        except Exception:
            pass

    def closeEvent(self, e):
        if self.coop.session and self.game_running:
            if NeonDialog.ask(self, "CO-OP IS RUNNING", "Closing the editor cuts the Steam connection, so friends drop out of "
                              "the store. Minimize it instead while you play.",
                              [("quit", "CLOSE ANYWAY", "danger"), ("stay", "KEEP IT OPEN", "")], default="stay") != "quit":
                e.ignore()
                return
        b64 = lambda q: base64.b64encode(bytes(q)).decode()
        self.settings.set("geometry", b64(self.saveGeometry()), save=False)
        self.settings.set("split_main", b64(self.main_split.saveState()), save=False)
        self.settings.set("split_body", b64(self.body_split.saveState()), save=False)
        self.settings.save()
        self.watch_timer.stop()
        self.coop.shutdown()            # steam must not think the game is still running
        self.videos_tab.shutdown()      # stop any download / conversion
        self.lights_tab.shutdown()      # leave a still color, not a frozen rainbow frame
        log.removeHandler(self.console.handler)
        self.pool.waitForDone(5000)   # never quit in the middle of a write
        e.accept()
