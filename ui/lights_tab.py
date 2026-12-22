"""lights tab: live store lights through the rrlights mod (never locks, no saves touched)"""

from __future__ import annotations

import logging
from html import escape

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QComboBox, QSlider,
                               QProgressBar, QScrollArea, QButtonGroup, QCheckBox, QColorDialog)

import light_link as ll
from . import theme as T
from .widgets import NeonDialog, card, label

log = logging.getLogger("rr")

PRESETS = [("MAGENTA", "#ff2bd6"), ("CYAN", "#19e6ff"), ("PURPLE", "#8a2bff"), ("RED", "#ff2a2a"),
           ("GREEN", "#2aff6a"), ("AMBER", "#ffb02a"), ("WARM WHITE", "#fff1e0")]
SLIDERS = [  # key, label, min, max, suffix, tip
    ("bright", "BRIGHTNESS", 0, 300, "%", "100% = the game's own brightness"),
    ("mix", "COLOR STRENGTH", 0, 100, "%", "how much of your color goes into each light; "
                                            "lower keeps some of the game's warm tint"),
    ("speed", "SPEED", 1, 100, "", "how fast RAINBOW and BREATHE move"),
    ("spread", "RAINBOW SPREAD", 0, 90, "°", "0 = every light the same color; higher = a rainbow across the "
                                             "area"),
]
AREA_TIPS = {"main": "the front room: front door, shelves, fridges",
             "counter": "the checkout: the wooden ceiling over the counter + the machines behind it",
             "back": "back store, staff corridor, toilet",
             "xs": "the Extra Storage expansion",
             "out": "your building's outside only: name sign, window signs, canopy + entrance lights",
             "street": "everything outside that isn't your building: street lights, the shops next door",
             "sky": "sun / moon and sky light: changes the whole level"}


def say(tag, msg, level=logging.INFO):
    log.log(level, msg, extra={"tag": tag})


def is_rainbow(lk: ll.Look) -> bool:
    return lk.mode == "RAINBOW" or (lk.mode == "MUSIC" and lk.beat_color == "RAINBOW")


def _hue(h: float) -> str:
    return QColor.fromHsvF(h % 1.0, 0.8, 1.0).name()


def rainbow_brush(phase: float) -> str:
    """a left-to-right rainbow for QSS color / background, drifting with phase"""
    stops = ", ".join(f"stop:{i / 5:.2f} {_hue(phase + i / 5 * 0.85)}" for i in range(6))
    return f"qlineargradient(x1:0, y1:0, x2:1, y2:0, {stops})"


def rainbow_html(text: str, phase: float) -> str:
    n = max(1, len(text) - 1)
    return "".join(c if c == " " else f"<span style='color:{_hue(phase + i / n * 0.85)}'>{escape(c)}</span>"
                   for i, c in enumerate(text))


class LightsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        # per-area settings, lights = the old one-color format (migrated)
        self.s = ll.LightSettings.from_dict(win.settings.get(ll.SETTINGS_KEY) or win.settings.get("lights"))
        self.engine = ll.Engine()
        self.meter: ll.AudioMeter | None = None
        self.layout_g = None
        self.info = ll.mod_info(None)
        self.status = ll.Status()
        self._last_sent: str | None = None
        self._loading = False
        self._phase = 0.0                     # rainbow indicators' drift

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        # ----- the mod -----
        mf, ml = card("✦ LIGHT MOD")
        mrow = QHBoxLayout()
        mrow.setSpacing(8)
        self.mod_state = label("--", "muted", wrap=True)
        self.mod_state.setTextFormat(Qt.TextFormat.RichText)
        mrow.addWidget(self.mod_state, 1)
        self.mod_btn = win._btn("⬇ INSTALL LIGHT MOD", self._mod_button, "primary")
        self.mod_btn.setMinimumWidth(190)
        mrow.addWidget(self.mod_btn)
        ml.addLayout(mrow)
        ml.addWidget(label("A small UE4SS mod that lets this tab recolor the store's lights while you play. "
                           "Install it once with the game closed (it gets UE4SS too if you don't have it); "
                           "after that everything here works live.",
                           "hint", wrap=True))
        lay.addWidget(mf)

        # ----- master switch + areas -----
        zf, zl = card("◉ LIGHTS")
        top = QHBoxLayout()
        top.setSpacing(8)
        self.on_btn = QPushButton()
        self.on_btn.setCheckable(True)
        self.on_btn.setMinimumWidth(170)
        self.on_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.on_btn.toggled.connect(self._on_toggled)
        top.addWidget(self.on_btn)
        top.addStretch(1)
        self.live = label("", "hint")
        self.live.setTextFormat(Qt.TextFormat.RichText)
        top.addWidget(self.live)
        zl.addLayout(top)

        self.area_group = QButtonGroup(self)
        self.area_btns: dict[str, QPushButton] = {}
        agrid = QGridLayout()
        agrid.setHorizontalSpacing(8)
        agrid.setVerticalSpacing(4)
        rows = [("STORE", ["main", "counter", "back", "xs"]), ("OUTSIDE", ["out", "street", "sky"]),
                ("EXPANSIONS", ["a", "b", "c", "d", "e", "f", "g"])]
        for ri, (title, ids) in enumerate(rows):
            agrid.addWidget(label(title, "fieldLabel"), ri, 0)
            row = QHBoxLayout()
            row.setSpacing(4)
            agrid.addLayout(row, ri, 1)
            for a in ids:
                b = QPushButton()
                b.setObjectName("seg")
                b.setCheckable(True)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                self.area_group.addButton(b)
                self.area_btns[a] = b
                row.addWidget(b, 1)
        agrid.addWidget(label("INTERIOR", "fieldLabel"), len(rows), 0)
        prow = QHBoxLayout()
        prow.setSpacing(4)
        agrid.addLayout(prow, len(rows), 1)
        self.level_btns: dict[int, QPushButton] = {}
        for name, pct in ll.INTERIOR_LEVELS:
            b = QPushButton(f"{name} · {pct}%")
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"every inside area (main floor, counter, back rooms, expansions) at {pct}% brightness; "
                         f"colors stay as they are")
            b.clicked.connect(lambda _=False, n=name, p=pct: self._set_interior(n, p))
            prow.addWidget(b, 1)
            self.level_btns[pct] = b
        agrid.setColumnStretch(1, 1)
        zl.addLayout(agrid)
        self.area_btns[self.s.area].setChecked(True)
        self.area_group.buttonClicked.connect(self._on_area_click)
        zl.addWidget(label("Every area has its own color and mode. Expansions you haven't bought yet keep their "
                           "color for when you do.", "hint", wrap=True))
        lay.addWidget(zf)

        # ----- the selected area's look -----
        cf, cl = card("◈ AREA")
        self.look_card = cf
        head = QHBoxLayout()
        head.setSpacing(8)
        self.area_title = label("", "muted")
        self.area_title.setTextFormat(Qt.TextFormat.RichText)
        head.addWidget(self.area_title, 1)
        cl.addLayout(head)
        hrow = QHBoxLayout()
        hrow.setSpacing(8)
        self.area_on = QCheckBox("COLOR THIS AREA")
        self.area_on.setToolTip("unticked = this area keeps the game's own lighting")
        self.area_on.toggled.connect(self._on_area_on)
        hrow.addWidget(self.area_on)
        hrow.addStretch(1)
        hrow.addWidget(win._btn("⧉ COPY TO WHOLE STORE", self._copy_to_store, "mini",
                                "give every part of your building (inside + outside) this area's look"))
        cl.addLayout(hrow)

        seg = QHBoxLayout()
        seg.setSpacing(4)
        self.mode_group = QButtonGroup(self)
        self.mode_btns: dict[str, QPushButton] = {}
        for m in ll.MODES:
            b = QPushButton({"STATIC": "■ STATIC", "RAINBOW": "≋ RAINBOW", "BREATHE": "◐ BREATHE",
                             "MUSIC": "♫ MUSIC"}[m])
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_group.addButton(b)
            self.mode_btns[m] = b
            seg.addWidget(b, 1)
        self.mode_group.buttonToggled.connect(self._on_mode)
        cl.addLayout(seg)

        crow = QHBoxLayout()
        crow.setSpacing(4)
        crow.addWidget(label("COLOR", "fieldLabel"))
        self.swatch = QPushButton()
        self.swatch.setFixedSize(46, 24)
        self.swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.swatch.setToolTip("pick any color")
        self.swatch.clicked.connect(self._pick_color)
        crow.addWidget(self.swatch)
        for name, hexc in PRESETS:
            c = QPushButton(name)
            c.setObjectName("chip")
            c.setCursor(Qt.CursorShape.PointingHandCursor)
            c.setStyleSheet(f"QPushButton#chip {{ color: {hexc}; }}")
            c.clicked.connect(lambda _=False, h=hexc: self._set_color(h))
            crow.addWidget(c)
        crow.addStretch(1)
        cl.addLayout(crow)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.sliders: dict[str, tuple[QSlider, object, str]] = {}
        for i, (key, text, lo, hi, suffix, tip) in enumerate(SLIDERS):
            lab = label(text, "fieldLabel")
            lab.setToolTip(tip)
            grid.addWidget(lab, i, 0)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(lo, hi)
            sl.setToolTip(tip)
            sl.valueChanged.connect(lambda v, k=key: self._on_slider(k, v))
            grid.addWidget(sl, i, 1)
            val = label("", "hint")
            val.setMinimumWidth(40)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(val, i, 2)
            self.sliders[key] = (sl, val, suffix)
        grid.setColumnStretch(1, 1)
        cl.addLayout(grid)

        cl.addWidget(label("LIGHT TYPES", "fieldLabel"))
        tgrid = QGridLayout()
        tgrid.setHorizontalSpacing(14)
        tgrid.setVerticalSpacing(2)
        self.type_boxes: dict[str, QCheckBox] = {}
        for i, (key, text) in enumerate(ll.TYPES):
            box = QCheckBox(text)
            box.toggled.connect(lambda on, k=key: self._on_type(k, on))
            tgrid.addWidget(box, i // 3, i % 3)
            self.type_boxes[key] = box
        cl.addLayout(tgrid)
        cl.addWidget(label("Unticked types in this area keep the game's own lighting. The TVs' glow is always "
                           "left alone.", "hint", wrap=True))
        lay.addWidget(cf)

        # ----- music -----
        af, al = card("♫ MUSIC SYNC")
        arow = QHBoxLayout()
        arow.setSpacing(6)
        arow.addWidget(label("LISTEN TO", "fieldLabel"))
        self.source_box = QComboBox()
        self.source_box.setMinimumWidth(220)
        self.source_box.currentIndexChanged.connect(self._on_source)
        arow.addWidget(self.source_box, 1)
        arow.addWidget(win._btn("⟳", self._fill_sources, "mini", "look for apps playing sound again"))
        al.addLayout(arow)
        brow = QHBoxLayout()
        brow.setSpacing(8)
        brow.addWidget(label("ON A BEAT", "fieldLabel"))
        self.beat_box = QComboBox()
        self.beat_box.addItems(list(ll.BEAT_COLORS))
        self.beat_box.setToolTip("for the area you're editing")
        self.beat_box.currentTextChanged.connect(self._on_beat)
        brow.addWidget(self.beat_box)
        brow.addWidget(label("SENSITIVITY", "fieldLabel"))
        self.sens = QSlider(Qt.Orientation.Horizontal)
        self.sens.setRange(1, 100)
        self.sens.setValue(self.s.sens)
        self.sens.valueChanged.connect(self._on_sens)
        brow.addWidget(self.sens, 1)
        al.addLayout(brow)
        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(10)
        al.addWidget(self.level_bar)
        self.music_hint = label("Follows the volume of the app you pick (the same meter as Windows' volume "
                                "mixer). Nothing is recorded. One music source drives every area set to ♫ MUSIC.",
                                "hint", wrap=True)
        al.addWidget(self.music_hint)
        self.music_card = af
        lay.addWidget(af)

        lay.addWidget(label("Works while the game is running. The game remembers your last setting, so a STATIC "
                            "color comes back next time you play, even with the editor closed. LIGHTS OFF puts "
                            "the game's own lighting back.", "hint", wrap=True))
        lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        outer.addWidget(scroll)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(lambda: self.win.settings.set(ll.SETTINGS_KEY, self.s.to_dict()))

        self.on_btn.blockSignals(True)
        self.on_btn.setChecked(self.s.on)
        self.on_btn.blockSignals(False)
        self._load_look()
        if self.s.any_music():
            self._ensure_meter()
        self._fill_sources()
        self._sync()

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)   # keeps music steady while the game has focus
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.status_timer = QTimer(self)
        self.status_timer.setInterval(1500)
        self.status_timer.timeout.connect(self._poll)
        self.status_timer.start()
        self.rainbow_timer = QTimer(self)
        self.rainbow_timer.setInterval(120)
        self.rainbow_timer.timeout.connect(self._rainbow_tick)
        self.rainbow_timer.start()

    # ----- game folder / mod -----

    def set_layout(self, layout):
        self.layout_g = layout
        self._poll()

    def _poll(self):
        self.info = ll.mod_info(self.layout_g)
        self.status = ll.read_status(self.info.folder)
        self._sync()

    def _mod_button(self):
        st = self.info.state
        if st not in ("no_ue4ss", "missing", "old") or self.win.writing or not self.win._guard_game():
            return
        lay = self.layout_g
        what = "UE4SS + light mod" if st == "no_ue4ss" else "light mod"

        def done(_m):
            say("DONE", f"{what} installed: start the game (▶ PLAY SOLO) and it connects by itself")
            self.win._flash(f"✓ {what} installed -- start the game to use it")
            self._last_sent = None
            self.win._load_mods()

        self.win._run(lambda: ll.install_mod(lay), done, "write",
                      label={"no_ue4ss": "GETTING UE4SS + LIGHT MOD", "old": "UPDATING LIGHT MOD"}.get(
                          st, "INSTALLING LIGHT MOD"))

    # ----- areas -----

    def _on_area_click(self, btn):
        area = next(a for a, b in self.area_btns.items() if b is btn)
        self.s.area = area
        self._load_look()
        self._changed()
        if self.status.owns(area) is False:
            exp = ll.EXPANSION_OF[area]
            name = "Extra Storage" if exp == "Extra Storage" else f"expansion {exp}"
            NeonDialog.ask(self.win, "NOT BOUGHT YET",
                           f"You don't have <b style='color:{T.PINK}'>{name}</b> in your store yet.<br><br>"
                           f"<span style='color:{T.MUTED}'>You can still set it up: its color kicks in by itself "
                           f"once you buy it in the game.</span>",
                           [("ok", "OK", "")])

    def _load_look(self):
        """point every control at the selected area's look"""
        lk = self.s.look()
        self._loading = True
        try:
            self.area_on.setChecked(lk.on)
            self.mode_btns[lk.mode].setChecked(True)
            for key, (sl, _v, _s) in self.sliders.items():
                sl.setValue(getattr(lk, key))
                self._slider_text(key)
            for key, box in self.type_boxes.items():
                box.setChecked(key not in lk.types_off)
            self.beat_box.setCurrentText(lk.beat_color)
        finally:
            self._loading = False
        self._paint_swatch()

    def _on_area_on(self, on):
        if self._loading:
            return
        self.s.look().on = on
        self._changed()

    def _copy_to_store(self):
        src = self.s.look()
        for a in ll.STORE_AREAS:
            if a != self.s.area:
                self.s.looks[a] = src.copy()
        say("LIGHTS", f"{ll.AREA_NAMES[self.s.area].lower()}'s look copied to the whole store")
        self.win._flash("✓ copied to every part of your store")
        self._changed()

    def _set_interior(self, name, pct):
        for a in ll.INTERIOR_AREAS:
            self.s.looks[a].bright = pct
        if self.s.area in ll.INTERIOR_AREAS:
            self._load_look()
        say("LIGHTS", f"interior lights: {name} ({pct}%)")
        self.win._flash(f"✓ inside lights {name} · {pct}%")
        self._changed()

    def _on_type(self, key, on):
        if self._loading:
            return
        lk = self.s.look()
        off = set(lk.types_off)
        (off.discard if on else off.add)(key)
        lk.types_off = [k for k, _t in ll.TYPES if k in off]
        self._changed()

    # ----- controls -----

    def _changed(self):
        self._save_timer.start()
        self._sync()

    def _on_toggled(self, on):
        self.s.on = on
        say("LIGHTS", "lights ON" if on else "lights OFF: the game's own lighting is back")
        self._changed()

    def _on_mode(self, btn, checked):
        if not checked or self._loading:
            return
        self.s.look().mode = next(m for m, b in self.mode_btns.items() if b is btn)
        if self.s.look().mode == "MUSIC":
            self._ensure_meter()
            self._fill_sources()
        self._changed()

    def _set_color(self, hexc):
        self.s.look().color = hexc
        self._paint_swatch()
        self._changed()

    def _pick_color(self):
        c = QColorDialog.getColor(QColor(self.s.look().color), self, "Light color")
        if c.isValid():
            self._set_color(c.name())

    def _paint_swatch(self):
        lk = self.s.look()
        bg = rainbow_brush(self._phase) if is_rainbow(lk) else lk.color
        self._style(self.swatch, f"QPushButton {{ background: {bg}; border: 1px solid {T.BORDER_HI}; }}"
                                 f"QPushButton:hover {{ border-color: {T.CYAN}; }}")

    @staticmethod
    def _style(w, css):
        if w.styleSheet() != css:           # restyling is the costly part; skip when nothing changed
            w.setStyleSheet(css)

    def _rainbow_tick(self):
        """rainbow areas drift their indicator colors, like the lights in the game"""
        if not self.isVisible() or not any(lk.on and is_rainbow(lk) for lk in self.s.looks.values()):
            return
        self._phase = (self._phase + 0.025) % 1.0
        self._paint_areas()
        self._paint_title()
        self._paint_swatch()

    def _on_slider(self, key, v):
        self._slider_text(key)
        if self._loading:
            return
        setattr(self.s.look(), key, int(v))
        self._changed()

    def _on_sens(self, v):
        self.s.sens = int(v)
        self._changed()

    def _slider_text(self, key):
        sl, val, suffix = self.sliders[key]
        val.setText(f"{sl.value()}{suffix}")

    def _on_beat(self, text):
        if self._loading:
            return
        self.s.look().beat_color = text
        self._changed()

    def _ensure_meter(self):
        if self.meter is None:
            self.meter = ll.AudioMeter()

    def _fill_sources(self):
        apps = self.meter.apps() if self.meter else []
        if self.s.source and self.s.source not in apps:
            apps.append(self.s.source)          # remembered app that isn't playing right now
        self.source_box.blockSignals(True)
        self.source_box.clear()
        self.source_box.addItem("whole PC (everything you hear)", "")
        for a in apps:
            nice = "Retro Rewind (the game's own sound)" if a.startswith("retrorewind") \
                else a.removesuffix(".exe").replace("_", " ").title()
            self.source_box.addItem(nice, a)
        i = self.source_box.findData(self.s.source)
        self.source_box.setCurrentIndex(max(i, 0))
        self.source_box.blockSignals(False)

    def _on_source(self, _i):
        self.s.source = self.source_box.currentData() or ""
        say("LIGHTS", f"music sync listens to: {self.s.source or 'the whole PC'}")
        self._changed()

    # ----- state -----

    def _paint_areas(self):
        counts = self.status.areas if self.status.connected else {}
        for a, b in self.area_btns.items():
            lk = self.s.looks[a]
            short = ll.AREAS[ll.AREA_IDS.index(a)][1]
            text = f"{'●' if lk.on else '○'} {short}"
            if b.text() != text:
                b.setText(text)
            if lk.on and is_rainbow(lk):          # rainbow areas: the dot + name in a drifting rainbow
                col = rainbow_brush(self._phase + ll.AREA_IDS.index(a) * 0.07)
                self._style(b, f"QPushButton#seg {{ color: {col}; }}")
            else:
                self._style(b, f"QPushButton#seg:!checked {{ color: {lk.color if lk.on else T.MUTED}; }}")
            tip = AREA_TIPS.get(a, f"expansion {short} of your store")
            if a in counts:
                tip += f"  ·  {counts[a]} light(s)"
            if self.status.owns(a) is False:
                tip += "  ·  not bought yet"
            b.setToolTip(tip)

    def _paint_title(self):
        live, area, lk = self.status, self.s.area, self.s.look()
        n = live.areas.get(area) if live.connected else None
        owns = live.owns(area)
        extra = ""
        if n is not None:
            extra += f" <span style='color:{T.MUTED}'>· {n} light(s)</span>"
        if owns is False:
            extra += f" <span style='color:{T.WARN}'>· not bought yet</span>"
        name = ll.AREA_NAMES[area]
        if lk.on and is_rainbow(lk):
            head = f"<b>{rainbow_html(name, self._phase)}</b>"
        else:
            head = f"<b style='color:{lk.color if lk.on else T.MUTED}'>{escape(name)}</b>"
        html = head + extra
        if self.area_title.text() != html:
            self.area_title.setText(html)

    def _sync(self):
        st, live = self.info.state, self.status
        running = self.win.game_running
        if st == "no_game":
            text, col, btn, can = "game folder not found -- set it in ⚙ MODS", T.WARN, "⬇ INSTALL LIGHT MOD", False
        elif st == "no_ue4ss":
            text, col, btn, can = ("not installed (UE4SS, the mod loader, comes with it)", T.MUTED,
                                   "⬇ INSTALL LIGHT MOD", not running)
        elif st == "missing":
            text, col, btn, can = "not installed", T.MUTED, "⬇ INSTALL LIGHT MOD", not running
        elif st == "old":
            text, col, btn, can = (f"an older version (v{self.info.version}) is installed: update it (game closed) "
                                   f"for the per-area colors", T.WARN, "⬆ UPDATE LIGHT MOD", not running)
        elif live.connected and live.errors:
            text, col, btn, can = (f"● LIVE, but the mod reported {live.errors} error(s): "
                                   f"{escape(live.last_error[:140])}", T.WARN, "✓ INSTALLED", False)
        elif live.connected:
            text, col, btn, can = (f"● LIVE · {live.level or '?'} · {live.lights} light(s)", T.OK,
                                   "✓ INSTALLED", False)
        elif running:
            text, col, btn, can = ("installed, but the game isn't answering yet. If this stays, restart the game "
                                   "(mods load when it starts)", T.WARN, "✓ INSTALLED", False)
        else:
            text, col, btn, can = "installed · start the game (▶ PLAY SOLO) to use it", T.CYAN, "✓ INSTALLED", False
        self.mod_state.setText(f"<span style='color:{col}'>{text}</span>")
        self.mod_btn.setText(btn)
        self.mod_btn.setEnabled(can and not self.win.writing)
        self.mod_btn.setToolTip("close the game first" if running and st in ("no_ue4ss", "missing", "old") else "")

        self.on_btn.setText("◉ LIGHTS ON" if self.s.on else "○ LIGHTS OFF")
        self.on_btn.setObjectName("primary" if self.s.on else "")
        self.on_btn.style().unpolish(self.on_btn)
        self.on_btn.style().polish(self.on_btn)
        a = live.areas
        store_n = sum(a.get(x, 0) for x in ll.STORE_AREAS)
        if st not in ("ready", "old"):
            self.live.setText("")
        elif not live.connected:
            self.live.setText(f"<span style='color:{T.MUTED}'>saved for next time you play</span>")
        elif not store_n:
            self.live.setText(f"<span style='color:{T.WARN}'>your store's lights show up once you're in "
                              f"the store</span>")
        else:
            self.live.setText(f"<span style='color:{T.OK}'>live</span> <span style='color:{T.MUTED}'>· "
                              f"coloring {live.applied} of {live.lights}</span>")
        self._paint_areas()
        brights = {self.s.looks[a].bright for a in ll.INTERIOR_AREAS}
        for pct, b in self.level_btns.items():
            b.setChecked(brights == {pct})          # lit only while every inside area is at that level

        self._paint_title()
        self._paint_swatch()

        lk = self.s.look()
        m = lk.mode
        music_rainbow = m == "MUSIC" and lk.beat_color == "RAINBOW"
        self.sliders["speed"][0].setEnabled(m in ("RAINBOW", "BREATHE") or music_rainbow)
        self.sliders["spread"][0].setEnabled(m == "RAINBOW" or music_rainbow)
        self.music_card.setEnabled(m == "MUSIC")
        if m == "MUSIC" and self.meter and not self.meter.ok:
            self.music_hint.setText(f"Music sync isn't available here: {self.meter.error}")

    def _tick(self):
        folder = self.info.folder if self.info.state in ("ready", "old") else None
        music = self.s.any_music()
        peak = self.meter.peak(self.s.source) if music and self.meter else None
        frame = self.engine.frame(self.s, peak)
        self.level_bar.setValue(int(self.engine.level * 100) if music else 0)
        if folder is None:
            return
        # only music changes every tick. game closed = a still color, not a frozen level
        if music and not self.status.connected:
            frame = self.engine.frame(self.s, None, still=True)
        text = frame.text()
        if text != self._last_sent and ll.write_control(folder, frame):
            self._last_sent = text

    def shutdown(self):
        self.timer.stop()
        self.rainbow_timer.stop()
        self.status_timer.stop()
        self.win.settings.set(ll.SETTINGS_KEY, self.s.to_dict())
        folder = self.info.folder if self.info.state in ("ready", "old") else None
        if folder is not None and self.s.any_music():
            ll.write_control(folder, self.engine.frame(self.s, None, still=True))   # music needs the editor
