"""tv tab: your own videos on the in-game tv's public channel, one at a time (see video_tools)"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QObject, Signal, QRunnable, QThreadPool, QUrl
from PySide6.QtGui import QPixmap, QDesktopServices, QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton, QLineEdit,
                               QSlider, QProgressBar, QScrollArea, QButtonGroup, QFileDialog)

import video_tools as vt
from . import theme as T
from .widgets import NeonDialog, DropZone, card, label

log = logging.getLogger("rr")
PREVIEW_PX = 256


def say(tag, msg, level=logging.INFO):
    log.log(level, msg, extra={"tag": tag})


class _Signals(QObject):
    progress = Signal(object, str)
    done = Signal(object)
    failed = Signal(object)


class Task(QRunnable):
    """fn(progress, cancel) on a worker, progress throttled to the gui thread"""

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.cancel = threading.Event()
        self.signals = _Signals()
        self.setAutoDelete(False)
        self._last = 0.0

    def _progress(self, frac, text):
        now = time.monotonic()
        if frac == 1.0 or now - self._last > 0.1:
            self._last = now
            self.signals.progress.emit(frac, text)

    def run(self):
        try:
            result = self.fn(self._progress, self.cancel)
        except Exception as e:
            e.rr_traceback = traceback.format_exc()
            self.signals.failed.emit(e)
            return
        self.signals.done.emit(result)


class VideosTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        from .main_window import _table, _item   # main_window is fully imported by now
        self._item = _item
        self.pool = QThreadPool.globalInstance()
        self.project: Path | None = None
        self.public: vt.Channel | None = None
        self.legacy: list[vt.Channel] = []
        self.videos: list[vt.Video] = []
        self.enabled: list[str] = vt.enabled_ids()
        self.task: Task | None = None
        self._tasks: set[Task] = set()
        self._pv_seq = 0
        self._pv_busy = False
        self._pv_again = False
        self.ffmpeg = vt.find_ffmpeg()
        self.ytdlp = vt.find_ytdlp()
        self.gpu: str | None | bool = False     # false = still checking
        self._live = None                       # (title, frac, text) for the console bar
        # conversion speed here, x real time (measured, starts at a safe guess)
        self.speed = float(win.settings.get("video_speed") or 8.0)

        # new videos start with the last effects used, then keep their own
        saved = win.settings.get("video_fx") or {}
        self.default_fx = vt.Effects.from_dict(saved.get("fx"))
        self.default_preset = saved.get("preset") if saved.get("preset") in vt.PRESETS else ("CUSTOM" if saved else "VHS TAPE")
        if not saved:
            self.default_fx = vt.Effects.from_dict(vt.PRESETS["VHS TAPE"].__dict__)
        self.fx = vt.Effects.from_dict(self.default_fx.__dict__)
        self.preset = self.default_preset

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        self.tools_info = label("", "muted", wrap=True)
        self.tools_info.setTextFormat(Qt.TextFormat.RichText)
        trow = QHBoxLayout()
        trow.setSpacing(8)
        trow.addWidget(self.tools_info, 1)
        self.tools_btn = win._btn("⬇ GET VIDEO TOOLS", self._get_tools, "primary",
                                  "download ffmpeg (converting) + yt-dlp (links) from their official GitHub "
                                  "releases, about 110 MB, checksum-checked")
        trow.addWidget(self.tools_btn)
        lay.addLayout(trow)

        # channel: Public is the only one the editor touches
        cf, cl = card("▣ PUBLIC CHANNEL")
        row = QHBoxLayout()
        row.setSpacing(8)
        self.channel_info = label("", "muted", wrap=True)
        self.channel_info.setTextFormat(Qt.TextFormat.RichText)
        row.addWidget(self.channel_info, 1)
        self.restore_btn = win._btn("↺ RESTORE ORIGINAL", self._restore, "danger",
                                    "take your videos off and put the game's own Public video back")
        row.addWidget(self.restore_btn)
        self.folder_btn = win._btn("FOLDER", self._open_channel_folder, "mini", "open the Public channel's folder")
        row.addWidget(self.folder_btn)
        cl.addLayout(row)
        # genre channels an older version of the editor changed
        self.legacy_row = QWidget()
        lrow = QHBoxLayout(self.legacy_row)
        lrow.setContentsMargins(0, 0, 0, 0)
        lrow.setSpacing(8)
        self.legacy_info = label("", "warn", wrap=True)
        self.legacy_info.setTextFormat(Qt.TextFormat.RichText)
        lrow.addWidget(self.legacy_info, 1)
        self.legacy_btn = win._btn("↺ PUT THEM BACK", self._restore_legacy, "danger",
                                   "put the game's own videos back on those channels")
        lrow.addWidget(self.legacy_btn)
        cl.addWidget(self.legacy_row)
        self.legacy_row.hide()
        lay.addWidget(cf)

        # add
        af, al = card("▼ ADD A VIDEO")
        urow = QHBoxLayout()
        urow.setSpacing(6)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("paste a YouTube link and press Enter")
        self.url_edit.textChanged.connect(lambda *_: self._sync())
        self.url_edit.returnPressed.connect(self._get_url)
        urow.addWidget(self.url_edit, 1)
        self.get_btn = win._btn("▶ GET", self._get_url, "primary", "download it into the video library")
        urow.addWidget(self.get_btn)
        al.addLayout(urow)
        self.drop_zone = DropZone(title="DROP VIDEOS HERE", hot_title="LET GO TO ADD",
                                  kinds=".mp4  ·  .mkv  ·  .webm  ·  .mov  ·  .avi  ·  .gif", what="videos",
                                  height=84)
        self.drop_zone.clicked.connect(self._browse)
        al.addWidget(self.drop_zone)
        lay.addWidget(af)

        # library
        lf, ll = card("▤ VIDEO LIBRARY")
        one = label("The Public channel plays ONE video. Switch one video ON TV, then ● UPDATE TV. To change it, "
                    "switch that one off first.", "warn", wrap=True)
        ll.addWidget(one)
        self.table = _table(("ON TV", "NAME", "LENGTH", "SIZE", "EFFECTS", "FROM"), 1)
        self.table.setMinimumHeight(140)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellClicked.connect(self._on_cell)
        ll.addWidget(self.table)
        brow = QHBoxLayout()
        self.toggle_btn = win._btn("● ON TV", self._toggle_selected, "primary",
                                   "switch the selected video on / off the Public channel")
        self.toggle_btn.setMinimumWidth(110)
        brow.addWidget(self.toggle_btn)
        self.del_btn = win._btn("✕ DELETE", self._delete, "danger", "remove from the library")
        brow.addWidget(self.del_btn)
        brow.addStretch(1)
        brow.addWidget(win._btn("LIBRARY", lambda: self._open(vt.VIDEO_DIR), "mini", "open the video library folder"))
        ll.addLayout(brow)
        lay.addWidget(lf)

        # effects
        ef, el = card("✦ EFFECTS")
        self.fx_for = label("", "hint", wrap=True)
        self.fx_for.setTextFormat(Qt.TextFormat.RichText)
        el.addWidget(self.fx_for)
        seg = QHBoxLayout()
        seg.setSpacing(4)
        self.preset_group = QButtonGroup(self)
        self.preset_btns = {}
        for name in vt.PRESETS:
            b = QPushButton(name)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, n=name: self._apply_preset(n))
            self.preset_group.addButton(b)
            self.preset_btns[name] = b
            seg.addWidget(b, 1)
        el.addLayout(seg)

        body = QHBoxLayout()
        body.setSpacing(14)
        left = QVBoxLayout()
        left.setSpacing(6)
        self.screen = QLabel("pick a video")
        self.screen.setObjectName("tvScreen")
        self.screen.setFixedSize(PREVIEW_PX, PREVIEW_PX)
        self.screen.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self.screen)
        self.scrub = QSlider(Qt.Orientation.Horizontal)
        self.scrub.setRange(0, 1000)
        self.scrub.setValue(300)
        self.scrub.setToolTip("where in the video the preview frame is taken from")
        self.scrub.valueChanged.connect(lambda *_: self._queue_preview())
        left.addWidget(self.scrub)
        self.scrub_lbl = label("", "hint")
        left.addWidget(self.scrub_lbl)
        self.clip_btn = win._btn("▶ 5-SEC CLIP", self._clip, "", "render 5 seconds from here and play it")
        left.addWidget(self.clip_btn)
        left.addStretch(1)
        body.addLayout(left)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.sliders = {}
        self.slider_vals = {}
        for i, (key, text) in enumerate(vt.EFFECT_LABELS):
            grid.addWidget(label(text, "fieldLabel"), i, 0)
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(0, 100)
            s.valueChanged.connect(lambda v, k=key: self._on_slider(k, v))
            grid.addWidget(s, i, 1)
            val = label("", "hint")
            val.setMinimumWidth(34)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(val, i, 2)
            self.sliders[key] = s
            self.slider_vals[key] = val
        n = len(vt.EFFECT_LABELS)
        grid.addWidget(label("PICTURE", "fieldLabel"), n, 0)
        frow = QHBoxLayout()
        frow.setSpacing(4)
        self.frame_group = QButtonGroup(self)
        self.frame_btns = {}
        for key, text, tip in (("fit", "FIT", "whole picture, black bars"), ("fill", "FILL", "crop to fill the square"),
                               ("tv43", "4:3", "crop the sides to an old 4:3 TV picture")):
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._on_frame(k))
            self.frame_group.addButton(b)
            self.frame_btns[key] = b
            frow.addWidget(b, 1)
        grid.addLayout(frow, n, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid, 1)
        el.addLayout(body)
        lay.addWidget(ef)

        # go
        gf, gl = card("● ON AIR")
        prow = QHBoxLayout()
        prow.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        prow.addWidget(self.bar, 1)
        self.stop_btn = win._btn("■ STOP", self._stop, "danger", "stop the download / conversion")
        prow.addWidget(self.stop_btn)
        gl.addLayout(prow)
        self.job_lbl = label("idle", "hint", wrap=True)
        gl.addWidget(self.job_lbl)
        self.est_lbl = label("", "warn", wrap=True)
        self.est_lbl.setTextFormat(Qt.TextFormat.RichText)
        gl.addWidget(self.est_lbl)
        grow = QHBoxLayout()
        grow.addStretch(1)
        self.put_btn = win._btn("● UPDATE TV", self._put, "primary",
                                "convert the videos switched ON TV and put them on the Public channel")
        self.put_btn.setMinimumWidth(200)
        grow.addWidget(self.put_btn)
        gl.addLayout(grow)
        gl.addWidget(label("The game plays one 512×512 video on the Public channel. UPDATE TV converts the video "
                           "switched ON TV to that, bakes its effects in and swaps it onto the channel. A video is "
                           "only converted once, so switching back to an earlier one is quick. The longer the video, "
                           "the longer converting takes -- a full movie can take several minutes. The game's own "
                           "video is kept, so ↺ RESTORE ORIGINAL always puts it back (Steam's 'verify files' does "
                           "too). Close the game first, or Windows may block the swap while the TV is playing.",
                           "hint", wrap=True))
        lay.addWidget(gf)
        lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        outer.addWidget(scroll)

        self._pv_timer = QTimer(self)
        self._pv_timer.setSingleShot(True)
        self._pv_timer.setInterval(250)
        self._pv_timer.timeout.connect(self._preview)
        # keeps the console bar animating while there's no percentage yet
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(120)
        self._live_timer.timeout.connect(self._tick_live)

        self._show_fx()
        self._show_tools()
        self._load_library()
        self._sync()
        self._check_gpu()

    def _check_gpu(self):
        if not self.ffmpeg:
            return
        t = Task(lambda _p, _c: vt.gpu_encoder())

        def done(enc):
            self._tasks.discard(t)
            self.gpu = enc
            self._show_tools()
            say("VIDEO", f"video encoding: {vt.ENCODER_NAMES.get(enc) if enc else 'CPU (no usable GPU encoder)'}")

        t.signals.done.connect(done)
        t.signals.failed.connect(lambda _e: (self._tasks.discard(t), done(None)))
        self._tasks.add(t)
        self.pool.start(t)

    def _tick_live(self):
        if self._live and self._live[1] is None:
            self.win.console.set_live(*self._live)

    # ----- what's ON TV -----

    def _on_tv(self) -> list[vt.Video]:
        """the videos switched ON TV, in play order"""
        by_id = {v.id: v for v in self.videos}
        return [by_id[i] for i in self.enabled if i in by_id]

    def _items(self):
        return [(v, vt.video_effects(v, self.default_fx), v.preset or self.default_preset) for v in self._on_tv()]

    def _to_convert(self) -> list[vt.Video]:
        """ON TV videos with no converted segment for their current effects yet"""
        out = []
        for v, e, _ in self._items():
            if not any(vt.SEGMENT_DIR.glob(f"{v.id}_{vt.segment_key(v, e)}_*.mp4")):
                out.append(v)
        return out

    def _pending(self) -> bool:
        """true when the TV doesn't match what's switched on"""
        ch = self.public
        if ch is None:
            return False
        items = self._items()
        if not items:
            return ch.status == "yours"
        rec = vt.on_air()
        if ch.status != "yours" or not rec:
            return True
        return rec.get("ids") != [v.id for v, _, _ in items] or \
            rec.get("keys") != [vt.segment_key(v, e) for v, e, _ in items]

    def _estimate(self) -> float | None:
        secs = sum(v.duration or 60 for v in self._to_convert())
        return secs / self.speed if secs else None

    def _show_estimate(self):
        vids = self._on_tv()
        if not vids:
            self.est_lbl.setText("nothing is switched ON TV" if self.videos else "")
            return
        total = sum(v.duration or 0 for v in vids)
        head = f"{len(vids)} video{'s' if len(vids) != 1 else ''} ON TV · {vt.fmt_duration(total)} in all"
        if not self._pending():
            self.est_lbl.setText(f"<span style='color:{T.OK}'>✓ {head} · the TV is up to date</span>")
            return
        est = self._estimate()
        if est is None:
            when = "already converted, it's a quick swap"
        elif est < 20:
            when = "converting takes a few seconds"
        elif est < 90:
            when = f"converting takes about {int(round(est / 10) * 10)} seconds"
        else:
            when = f"converting takes about {round(est / 60)} minute{'s' if round(est / 60) != 1 else ''}"
        long_ = " -- a long one, so expect a wait" if est and est * self.speed > 15 * 60 else ""
        self.est_lbl.setText(f"⏱ {head} · not on the TV yet, press ● UPDATE TV · {when}{long_}")

    # ----- state -----

    def _show_tools(self):
        ok = lambda t, v: f"<span style='color:{T.OK}'>✓</span> {t} <span style='color:{T.MUTED}'>{v}</span>"
        bad = lambda t, why: f"<span style='color:{T.ERR}'>✕</span> {t} <span style='color:{T.WARN}'>{why}</span>"
        parts = [ok("ffmpeg", "") if self.ffmpeg else bad("ffmpeg", "not found: converting won't work"),
                 ok("yt-dlp", "") if self.ytdlp else bad("yt-dlp", "not found: links won't work, files still do")]
        if self.ffmpeg:
            if self.gpu is False:
                parts.append(f"<span style='color:{T.MUTED}'>checking for a GPU encoder…</span>")
            elif self.gpu:
                parts.append(ok("encoding on", vt.ENCODER_NAMES[self.gpu]))
            else:
                parts.append(f"<span style='color:{T.MUTED}'>encoding on the CPU (no GPU encoder found)</span>")
        self.tools_btn.setVisible(not (self.ffmpeg and self.ytdlp))
        self.tools_info.setText(" &nbsp;·&nbsp; ".join(parts))
        self.tools_info.setToolTip("\n".join(str(p) for p in (self.ffmpeg, self.ytdlp) if p))
        if self.ffmpeg:
            say("VIDEO", f"ffmpeg -> {self.ffmpeg}", logging.DEBUG)
        if self.ytdlp:
            say("VIDEO", f"yt-dlp -> {self.ytdlp}", logging.DEBUG)

    def set_project(self, project: Path | None):
        self.project = Path(project) if project else None
        self._load_channels()

    def _load_channels(self):
        self.public = vt.public_channel(self.project) if self.project else None
        self.legacy = vt.legacy_channels(self.project) if self.project else []
        if self.legacy:
            names = ", ".join(c.name.upper() for c in self.legacy)
            self.legacy_info.setText(f"An older version of the editor also changed <b>{names}</b>. Those are the "
                                     f"game's own channels now -- put their videos back?")
        self.legacy_row.setVisible(bool(self.legacy))
        self._sync()

    def _load_library(self, select_id: str | None = None):
        keep = select_id or (self._video().id if self._video() else None)
        self.videos = vt.list_videos()
        known = {v.id for v in self.videos}
        # gone from the library, or several left on tv by an older build: keep the first
        keep = [i for i in self.enabled if i in known][:1]
        if keep != self.enabled:
            self.enabled = keep
            vt.set_enabled(self.enabled)
        t = self.table
        t.blockSignals(True)
        t.setRowCount(0)
        it = self._item
        for i, v in enumerate(self.videos):
            t.insertRow(i)
            t.setItem(i, 0, it("", None, Qt.AlignmentFlag.AlignCenter, data=i))
            name = it(v.name, T.OSD)
            name.setToolTip(f"{v.name}\n{v.source}\n{v.width}x{v.height}")
            t.setItem(i, 1, name)
            t.setItem(i, 2, it(vt.fmt_duration(v.duration), T.CYAN, Qt.AlignmentFlag.AlignCenter))
            mb = v.size / 1048576
            t.setItem(i, 3, it(f"{mb:.1f} MB", T.MUTED, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            t.setItem(i, 4, it("", T.MUTED))
            t.setItem(i, 5, it("YouTube / web" if v.from_web else "file", T.PINK if v.from_web else T.MUTED))
        self._paint_rows()
        t.blockSignals(False)
        row = next((i for i, v in enumerate(self.videos) if v.id == keep), 0 if self.videos else -1)
        if row >= 0:
            t.selectRow(row)
        self._on_select()

    def _paint_rows(self):
        """ON TV + EFFECTS cells, refreshed whenever a toggle or an effect changes"""
        t = self.table
        for i, v in enumerate(self.videos):
            on, fx = t.item(i, 0), t.item(i, 4)
            if not on or not fx:
                continue
            if v.id in self.enabled:
                on.setText("● ON")
                on.setForeground(QColor(T.PINK))
                on.setToolTip("on the Public channel -- click to switch it off")
            else:
                on.setText("○ off")
                on.setForeground(QColor(T.MUTED))
                on.setToolTip("click to put it on the Public channel")
            fx.setText(v.preset or self.default_preset if v.fx is not None else f"{self.default_preset} (default)")

    def _video(self) -> vt.Video | None:
        sm = self.table.selectionModel()
        rows = sm.selectedRows() if sm else []
        if not rows:
            return None
        i = self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        return self.videos[i] if 0 <= i < len(self.videos) else None

    def _sync(self):
        busy = self.task is not None
        v = self._video()
        ch = self.public
        on = v is not None and v.id in self.enabled
        self.get_btn.setEnabled(not busy and bool(self.ytdlp and self.ffmpeg) and vt.looks_like_url(self.url_edit.text()))
        self.drop_zone.setEnabled(not busy)
        self.del_btn.setEnabled(not busy and v is not None)
        self.toggle_btn.setEnabled(not busy and v is not None)
        self.toggle_btn.setText("○ OFF TV" if on else "● ON TV")
        self.put_btn.setEnabled(not busy and ch is not None and bool(self.ffmpeg) and self._pending())
        self.put_btn.setText("↺ TAKE OFF TV" if ch is not None and not self.enabled and ch.status == "yours"
                             else "● UPDATE TV")
        self.clip_btn.setEnabled(not busy and v is not None and bool(self.ffmpeg))
        self.restore_btn.setEnabled(not busy and ch is not None and ch.status != "original" and ch.backup.is_file())
        self.folder_btn.setEnabled(ch is not None)
        self.legacy_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        self.tools_btn.setEnabled(not busy)
        if not self.project:
            self.channel_info.setText(f"<span style='color:{T.WARN}'>game folder not found</span> -- set it in "
                                      f"⚙ MODS → GAME FOLDER…")
        elif ch is None:
            self.channel_info.setText(f"<span style='color:{T.WARN}'>the Public channel's video wasn't found under "
                                      f"Content\\Movies\\VHS\\Public</span>")
        else:
            rec = vt.on_air() or {}
            n = len(rec.get("ids") or [])
            tail = {"original": "playing the game's own video (the instruction card)",
                    "yours": f"playing <b style='color:{T.PINK}'>{n} video{'s' if n != 1 else ''}</b>: "
                             f"{ch.video_name}",
                    "changed": f"<span style='color:{T.WARN}'>its video was changed outside the editor "
                               f"(game update, Steam file check, or by hand)</span>"}[ch.status]
            self.channel_info.setText(f"<span style='color:{T.MUTED}'>{ch.path.name}</span> · {tail}")
            self.channel_info.setToolTip(str(ch.path))
        self._show_estimate()

    # ----- effects -----

    def _show_fx(self):
        for key, s in self.sliders.items():
            s.blockSignals(True)
            s.setValue(round(getattr(self.fx, key) * 100))
            s.blockSignals(False)
            self.slider_vals[key].setText(f"{round(getattr(self.fx, key) * 100)}%")
        for name, b in self.preset_btns.items():
            b.setChecked(name == self.preset)
        if self.preset not in self.preset_btns:
            # a custom mix: no preset lit
            self.preset_group.setExclusive(False)
            for b in self.preset_btns.values():
                b.setChecked(False)
            self.preset_group.setExclusive(True)
        self.frame_btns[self.fx.frame].setChecked(True)

    def _fx_changed(self):
        # saved on the selected video, and remembered as the start point for new ones
        self.default_fx, self.default_preset = vt.Effects.from_dict(self.fx.__dict__), self.preset
        self.win.settings.set("video_fx", {"preset": self.preset, "fx": dict(self.fx.__dict__)})
        v = self._video()
        if v:
            try:
                vt.set_video_effects(v, self.fx, self._fx_name())
            except OSError as e:
                say("VIDEO", f"couldn't save the effects for '{v.name}': {e}", logging.WARNING)
            self._paint_rows()
            self._sync()
        self._queue_preview()

    def _load_video_fx(self):
        """show the selected video's own effects in the panel"""
        v = self._video()
        if v and v.fx is not None:
            self.fx = vt.Effects.from_dict(v.fx)
            self.preset = v.preset if v.preset in vt.PRESETS else "CUSTOM"
        else:
            self.fx = vt.Effects.from_dict(self.default_fx.__dict__)
            self.preset = self.default_preset
        self._show_fx()
        if v:
            on = (f" · <span style='color:{T.PINK}'>ON TV</span>, changes need ● UPDATE TV"
                  if v.id in self.enabled else "")
            self.fx_for.setText(f"effects for <b style='color:{T.OSD}'>{v.name}</b>{on}")
        else:
            self.fx_for.setText("pick a video in the library to set its effects")

    def _apply_preset(self, name):
        frame = self.fx.frame
        self.fx = vt.Effects.from_dict(vt.PRESETS[name].__dict__)
        self.fx.frame = frame       # the picture fit is a separate choice
        self.preset = name
        self._show_fx()
        self._fx_changed()

    def _on_slider(self, key, value):
        setattr(self.fx, key, value / 100)
        self.slider_vals[key].setText(f"{value}%")
        if self.preset != "CUSTOM":
            self.preset = "CUSTOM"
            self._show_fx()
        self._fx_changed()

    def _on_frame(self, key):
        self.fx.frame = key
        self._fx_changed()

    def _fx_name(self) -> str:
        return self.preset if self.preset in vt.PRESETS else "custom effects"

    # ----- preview -----

    def _on_select(self):
        self._load_video_fx()
        self._sync()
        self._queue_preview()

    def _at(self, v: vt.Video) -> float:
        return (v.duration or 0) * self.scrub.value() / 1000

    def _queue_preview(self):
        v = self._video()
        if v and v.duration:
            self.scrub_lbl.setText(f"frame at {vt.fmt_duration(self._at(v))} / {vt.fmt_duration(v.duration)}")
        else:
            self.scrub_lbl.setText("")
        if not v:
            self.screen.setPixmap(QPixmap())
            self.screen.setText("pick a video" if self.videos else "no videos yet")
            return
        self._pv_timer.start()

    def _preview(self):
        v = self._video()
        if not v or not self.ffmpeg:
            return
        if self._pv_busy:
            self._pv_again = True
            return
        self._pv_busy = True
        self._pv_seq += 1
        seq = self._pv_seq
        src, fx, at = v.path, vt.Effects.from_dict(self.fx.__dict__), self._at(v)
        t = Task(lambda _p, _c: vt.preview_frame(src, fx, at))

        def finish():
            self._tasks.discard(t)
            self._pv_busy = False
            if self._pv_again:
                self._pv_again = False
                self._preview()

        def done(png):
            finish()
            if seq != self._pv_seq:
                return
            pm = QPixmap()
            pm.loadFromData(png, "PNG")
            self.screen.setPixmap(pm.scaled(PREVIEW_PX, PREVIEW_PX, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))

        def failed(e):
            finish()
            self.screen.setText("no preview")
            say("VIDEO", f"preview: {e}", logging.WARNING)

        t.signals.done.connect(done)
        t.signals.failed.connect(failed)
        self._tasks.add(t)
        self.pool.start(t)

    # ----- jobs -----

    def _start(self, fn, done, what):
        """one download / conversion at a time, with progress + STOP"""
        t = Task(fn)
        self.task = t
        self._tasks.add(t)
        self.bar.setRange(0, 0)       # busy until the first real number
        self.job_lbl.setText(what)
        self._live = (what, None, "starting…")
        self.win.console.set_live(*self._live)
        self._live_timer.start()

        def progress(frac, text):
            if frac is None:
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(frac * 1000))
            self.job_lbl.setText(f"{what} · {text}" if text else what)
            self._live = (what, frac, text)
            self.win.console.set_live(*self._live)

        def finish():
            self._tasks.discard(t)
            self.task = None
            self._live = None
            self._live_timer.stop()
            self.win.console.set_live(None)
            self.bar.setRange(0, 1000)
            self._sync()

        def ok(res):
            finish()
            self.bar.setValue(1000)
            done(res)

        def bad(e):
            finish()
            self.bar.setValue(0)
            if isinstance(e, vt.Canceled):
                self.job_lbl.setText("stopped")
                say("VIDEO", f"{what}: stopped", logging.WARNING)
                return
            self.job_lbl.setText("failed -- see the console")
            if isinstance(e, vt.VideoError):
                say("ERROR", str(e), logging.ERROR)
                NeonDialog.error(self.win, "THAT DIDN'T WORK", str(e))
            else:
                say("ERROR", f"unexpected error: {e!r}", logging.ERROR)
                for line in getattr(e, "rr_traceback", "").strip().splitlines():
                    say("ERROR", line, logging.DEBUG)
                NeonDialog.error(self.win, "UNEXPECTED ERROR", f"{e}\n\nThe full traceback is in the console.")

        t.signals.progress.connect(progress)
        t.signals.done.connect(ok)
        t.signals.failed.connect(bad)
        self._sync()
        self.pool.start(t)

    def _stop(self):
        if self.task:
            self.task.cancel.set()
            self.job_lbl.setText("stopping…")

    def shutdown(self):
        for t in list(self._tasks):
            t.cancel.set()

    # ----- actions -----

    def _get_tools(self):
        if self.task:
            return
        if NeonDialog.ask(self.win, "GET VIDEO TOOLS",
                          "The TV tab uses two free tools:<br><b>ffmpeg</b> converts videos for the TV, "
                          "<b>yt-dlp</b> downloads YouTube links.<br><br>This downloads their official builds from "
                          "GitHub (about 110 MB to download, 215 MB on disk), checks each against its published "
                          "checksum, and keeps them in "
                          f"<span style='color:{T.MUTED}'>{vt.BIN_DIR}</span>.",
                          [("no", "CANCEL", ""), ("go", "⬇ DOWNLOAD", "primary")]) != "go":
            return

        def done(paths):
            self.ffmpeg, self.ytdlp = paths
            self.gpu = False
            self._show_tools()
            self._check_gpu()
            self.job_lbl.setText("✓ video tools ready -- paste a link or drop a video")
            self.win._flash("✓ ffmpeg + yt-dlp installed")
            self._sync()
            self._queue_preview()

        self._start(lambda p, c: vt.install_tools(p, c), done, "GETTING VIDEO TOOLS")

    def _get_url(self):
        url = self.url_edit.text().strip()
        if not self.get_btn.isEnabled() or not vt.looks_like_url(url):
            return

        def done(v):
            self.url_edit.clear()
            self.job_lbl.setText(f"✓ added '{v.name}' to the library -- pick its effects, switch it ● ON TV, "
                                 f"then ● UPDATE TV")
            self.win._flash(f"✓ downloaded {v.name}")
            self._load_library(v.id)

        self._start(lambda p, c: vt.download(url, p, c), done, "DOWNLOADING")

    def _browse(self):
        if self.task:
            return
        exts = " ".join(f"*{e}" for e in sorted(vt.VIDEO_EXTS))
        files, _ = QFileDialog.getOpenFileNames(self, "Pick videos to add", str(Path.home() / "Videos"),
                                                f"Videos ({exts});;All files (*.*)")
        if files:
            self.add_files([Path(f) for f in files])

    def add_files(self, paths):
        paths = [p for p in paths if p.is_file() and p.suffix.lower() in vt.VIDEO_EXTS]
        if not paths:
            return
        if self.task:
            NeonDialog.ask(self.win, "BUSY", "Wait for the current download / conversion to finish (or ■ STOP it).",
                           [("ok", "OK", "")])
            return

        def work(p, c):
            out = []
            for i, f in enumerate(paths):
                if c.is_set():
                    raise vt.Canceled()
                p(i / len(paths), f"copying {f.name}")
                out.append(vt.import_file(f))
            return out

        def done(added):
            self.job_lbl.setText(f"✓ added {len(added)} video(s) -- pick effects, switch them ● ON TV, "
                                 f"then ● UPDATE TV")
            self.win._flash(f"✓ added {len(added)} video(s)")
            self._load_library(added[-1].id if added else None)

        self._start(work, done, f"ADDING {len(paths)} VIDEO{'S' if len(paths) != 1 else ''}")

    def _delete(self):
        v = self._video()
        if not v or self.task:
            return
        tail = (" It's switched ON TV: it stays on the TV until the next ● UPDATE TV." if v.id in self.enabled
                else " Anything already on TV stays there.")
        if NeonDialog.ask(self.win, "DELETE VIDEO",
                          f"Delete <b>{v.name}</b> from the editor's library?<br><span style='color:{T.MUTED}'>"
                          f"{tail}</span>",
                          [("no", "CANCEL", ""), ("go", "✕ DELETE", "danger")]) != "go":
            return
        try:
            vt.delete_video(v)
        except vt.VideoError as e:
            NeonDialog.error(self.win, "THAT DIDN'T WORK", str(e))
        self._load_library()

    def _on_cell(self, row, col):
        if col == 0 and 0 <= row < len(self.videos):
            self._toggle(self.videos[row])

    def _toggle_selected(self):
        v = self._video()
        if v:
            self._toggle(v)

    def _toggle(self, v: vt.Video):
        if self.task:
            return
        if v.id in self.enabled:
            self.enabled.remove(v.id)
            say("VIDEO", f"'{v.name}' switched off TV (press ● UPDATE TV)")
        else:
            if self.enabled:
                # the Public channel plays one video
                cur = next((x.name for x in self.videos if x.id == self.enabled[0]), "another video")
                NeonDialog.ask(self.win, "ONE VIDEO ONLY",
                               f"The Public channel only plays <b>ONE</b> video, and "
                               f"<b style='color:{T.PINK}'>{cur}</b> is already ON TV.<br><br>"
                               f"<span style='color:{T.MUTED}'>Switch it off first, then switch "
                               f"<b>{v.name}</b> on.</span>",
                               [("ok", "FUCK YOU", "danger")])
                return
            if v.fx is None:
                # pin the effects it's going on air with
                vt.set_video_effects(v, vt.video_effects(v, self.default_fx), self.default_preset)
            self.enabled.append(v.id)
            say("VIDEO", f"'{v.name}' switched ON TV (press ● UPDATE TV)")
        vt.set_enabled(self.enabled)
        self._paint_rows()
        self._load_video_fx()
        self._sync()


    def _clip(self):
        v = self._video()
        if not v or self.task:
            return
        src, fx, at = v.path, vt.Effects.from_dict(self.fx.__dict__), self._at(v)

        def done(path):
            self.job_lbl.setText("✓ preview clip ready -- playing it in your video player")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

        self._start(lambda p, c: vt.preview_clip(src, fx, at, 5.0, p, c), done, "RENDERING PREVIEW")

    def _game_ok(self) -> bool:
        if not self.win.game_running:
            return True
        return NeonDialog.ask(self.win, "GAME IS RUNNING",
                              "RetroRewind is running. If the TV is playing this channel, Windows can block the "
                              "swap. Closing the game first is safest.",
                              [("no", "CANCEL", ""), ("go", "TRY ANYWAY", "danger")]) == "go"

    def _put(self):
        ch = self.public
        if not ch or self.task or not self._pending() or not self._game_ok():
            return
        items = self._items()
        if not items:
            # everything switched off: the game's own video goes back
            if NeonDialog.ask(self.win, "TAKE OFF TV",
                              "Nothing is switched ON TV, so the game's own Public video goes back on.",
                              [("no", "CANCEL", ""), ("go", "↺ TAKE OFF TV", "danger")]) == "go":
                self._do_restore()
            return
        est = self._estimate()
        wait = ""
        if est is not None:
            wait = (f"<br><span style='color:{T.WARN}'>⏱ converting takes about {vt.fmt_duration(max(est, 1))} "
                    f"(min:sec). The longer the video, the longer it takes.</span>")
        v0, _, fx0 = items[0]
        body = (f"<b>PUT {v0.name} ON THE PUBLIC CHANNEL?</b><br><br>"
                f"effects: <b style='color:{T.PINK}'>{fx0}</b> · {vt.fmt_duration(v0.duration)} long{wait}<br><br>"
                f"<span style='color:{T.MUTED}'>The game's original video is kept, so ↺ RESTORE ORIGINAL can put "
                f"it back. The progress shows in the console, and ■ STOP cancels.</span>")
        if NeonDialog.ask(self.win, "UPDATE TV", body, [("no", "CANCEL", ""), ("go", "● UPDATE TV", "primary")]) != "go":
            return
        secs = sum(v.duration or 0 for v in self._to_convert())
        project = self.project

        def work(p, c):
            t0 = time.monotonic()
            vt.build_public(project, items, p, c)
            return time.monotonic() - t0

        def done(took):
            if secs and took > 1:
                # remember how fast this PC converts, so the next estimate is closer
                self.speed = round(0.5 * self.speed + 0.5 * (secs / took), 2)
                self.win.settings.set("video_speed", self.speed)
            say("DONE", f"Public channel updated in {vt.fmt_duration(took)} · {len(items)} video(s) on air")
            self.job_lbl.setText(f"✓ {len(items)} video{'s are' if len(items) != 1 else ' is'} on the Public "
                                 f"channel -- load your store and tune in")
            self.win._flash("✓ the Public channel is updated")
            self.win.crt.roll(fast=True)
            self._load_channels()

        self._start(work, done, "UPDATING THE PUBLIC CHANNEL")

    def _restore(self):
        ch = self.public
        if not ch or self.task or not self._game_ok():
            return
        if NeonDialog.ask(self.win, "RESTORE ORIGINAL",
                          "Take your videos off and put the game's own video back on the <b>PUBLIC</b> channel? "
                          f"<br><span style='color:{T.MUTED}'>Everything is switched off TV too. The videos stay in "
                          f"your library.</span>",
                          [("no", "CANCEL", ""), ("go", "↺ RESTORE", "danger")]) != "go":
            return
        self.enabled = []
        vt.set_enabled(self.enabled)
        self._paint_rows()
        self._do_restore()

    def _do_restore(self):
        ch = self.public

        def done(_r):
            self.job_lbl.setText("✓ the Public channel has the game's own video again")
            self.win._flash("✓ restored the Public channel")
            self._load_channels()

        self._start(lambda p, c: vt.restore_channel(ch), done, "RESTORING PUBLIC")

    def _restore_legacy(self):
        chans = list(self.legacy)
        if not chans or self.task or not self._game_ok():
            return
        names = ", ".join(c.name.upper() for c in chans)
        if NeonDialog.ask(self.win, "PUT THEM BACK",
                          f"Put the game's own videos back on <b>{names}</b>?<br><span style='color:{T.MUTED}'>"
                          f"Your videos only go on the Public channel now.</span>",
                          [("no", "CANCEL", ""), ("go", "↺ PUT THEM BACK", "danger")]) != "go":
            return

        def work(p, c):
            for n, ch in enumerate(chans):
                p(n / len(chans), f"restoring {ch.name}")
                vt.restore_channel(ch)

        def done(_r):
            self.job_lbl.setText(f"✓ {names} have the game's own videos again")
            self.win._flash("✓ genre channels restored")
            self._load_channels()

        self._start(work, done, "RESTORING GENRE CHANNELS")

    def _open_channel_folder(self):
        if self.public:
            self._open(self.public.path.parent)

    def _open(self, d: Path):
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
