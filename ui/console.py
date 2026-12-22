"""the behind-the-scenes console: the rr logger, color-coded (debug = byte detail)"""

from __future__ import annotations

import datetime
import html
import logging

from PySide6.QtCore import Qt, QObject, Signal, QRectF
from PySide6.QtGui import QPainter, QPixmap, QGuiApplication
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QPlainTextEdit, QCheckBox,
                               QFileDialog)

from . import theme as T
from .widgets import BlinkDot

TAG_COLORS = {
    "READ": T.CYAN, "SCAN": T.CYAN, "CHECK": T.CYAN, "LOCATE": T.CYAN, "INSPECT": T.CYAN,
    "PATCH": T.PINK, "EDIT": T.PINK, "BACKUP": T.WARN, "WRITE": T.PINK, "VERIFY": T.OK,
    "REWIND": T.WARN, "TAPE": T.PINK, "GAME": T.WARN, "UPDATE": T.WARN, "UI": T.MUTED, "DONE": T.OK,
}
LEVEL_COLORS = {logging.DEBUG: T.MUTED, logging.INFO: T.TEXT, logging.WARNING: T.WARN, logging.ERROR: T.ERR}


class _Bridge(QObject):
    record = Signal(int, str, str)


class QtLogHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.bridge = _Bridge()

    def emit(self, record):
        try:
            self.bridge.record.emit(record.levelno, getattr(record, "tag", "") or record.name.upper(),
                                    record.getMessage())
        except RuntimeError:
            pass   # window already gone during shutdown


class _LogText(QPlainTextEdit):
    """read-only log with the VHS logo as a faint watermark behind the text"""

    def __init__(self, watermark_path=None, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(6000)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(T.font(9))
        self.setStyleSheet(f"QPlainTextEdit {{ background: transparent; border: none; padding: 4px; }}")
        self.viewport().setAutoFillBackground(False)
        self._mark = None
        if watermark_path:
            pm = QPixmap(watermark_path)
            if not pm.isNull():
                self._mark = pm.scaledToWidth(min(300, pm.width()), Qt.TransformationMode.SmoothTransformation)

    def paintEvent(self, e):
        p = QPainter(self.viewport())
        p.fillRect(self.viewport().rect(), T.qc("#030207"))
        if self._mark is not None:
            vw, vh = self.viewport().width(), self.viewport().height()
            mw, mh = self._mark.width(), self._mark.height()
            if mh > vh - 10:
                m = self._mark.scaledToHeight(max(10, vh - 10), Qt.TransformationMode.SmoothTransformation)
            else:
                m = self._mark
            p.setOpacity(0.16)
            p.drawPixmap(int(vw - m.width() - 16), int((vh - m.height()) / 2), m)
        p.end()
        super().paintEvent(e)


class ConsoleView(QWidget):
    def __init__(self, watermark_path=None, parent=None):
        super().__init__(parent)
        self.entries: list[tuple[str, int, str, str]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("sourcebar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 4, 8, 4)
        bl.setSpacing(8)
        self.rec = BlinkDot()
        bl.addWidget(self.rec)
        title = QLabel("CONSOLE")
        title.setObjectName("cardTitle")
        bl.addWidget(title)
        self.count = QLabel("")
        self.count.setObjectName("hint")
        bl.addWidget(self.count)
        bl.addStretch(1)
        self.detail = QCheckBox("BYTE DETAIL")
        self.detail.setChecked(True)
        self.detail.setToolTip("show byte-level detail: offsets, raw bytes, every field located")
        self.detail.toggled.connect(self._rerender)
        bl.addWidget(self.detail)
        for text, tip, fn in (("COPY", "copy the whole log", self.copy_all),
                              ("SAVE", "save the log to a .txt file", self.save_to_file),
                              ("CLEAR", "clear the console", self.clear)):
            b = QPushButton(text)
            b.setObjectName("mini")
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            bl.addWidget(b)
        lay.addWidget(bar)

        self.text = _LogText(watermark_path)
        lay.addWidget(self.text, 1)

        # live progress strip under the log, hidden when idle
        self.live = QWidget()
        self.live.setObjectName("consoleLive")
        self.live.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        ll = QHBoxLayout(self.live)
        ll.setContentsMargins(10, 3, 10, 4)
        ll.setSpacing(10)
        self.live_tag = QLabel("")
        self.live_tag.setObjectName("liveTag")
        self.live_bar = QLabel("")
        self.live_bar.setObjectName("liveBar")
        self.live_bar.setFont(T.font(9))
        self.live_text = QLabel("")
        self.live_text.setObjectName("liveText")
        self.live_text.setFont(T.font(9))
        ll.addWidget(self.live_tag)
        ll.addWidget(self.live_bar)
        ll.addWidget(self.live_text, 1)
        self.live.hide()
        lay.addWidget(self.live)
        self._live_tick = 0

        self.handler = QtLogHandler()
        self.handler.bridge.record.connect(self.append)

    LIVE_CELLS = 30

    def set_live(self, title: str | None, frac: float | None = None, text: str = ""):
        """text progress bar under the log. title None hides it, frac None = no number yet"""
        if title is None:
            self.live.hide()
            return
        n = self.LIVE_CELLS
        if frac is None:
            # unknown length: a block sweeping back and forth
            self._live_tick += 1
            pos = self._live_tick % (2 * (n - 4))
            pos = pos if pos < n - 4 else 2 * (n - 4) - pos
            bar, pct = "░" * pos + "▓▓▓▓" + "░" * (n - 4 - pos), " …"
        else:
            frac = max(0.0, min(1.0, frac))
            full = int(round(frac * n))
            bar, pct = "█" * full + "░" * (n - full), f"{frac * 100:3.0f}%"
        self.live_tag.setText(title)
        self.live_bar.setText(f"▕{bar}▏{pct}")
        self.live_text.setText(text)
        self.live.show()

    def set_recording(self, on: bool):
        self.rec.active = on
        self.rec.update()

    def append(self, level: int, tag: str, msg: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.entries.append((ts, level, tag, msg))
        if len(self.entries) > 20000:
            self.entries = self.entries[-15000:]
        if level >= logging.INFO or self.detail.isChecked():
            self.text.appendHtml(self._html(ts, level, tag, msg))
            sb = self.text.verticalScrollBar()
            sb.setValue(sb.maximum())
        self.count.setText(f"{len(self.entries):,} lines")

    @staticmethod
    def _html(ts, level, tag, msg):
        tag_col = TAG_COLORS.get(tag, T.CYAN)
        if level >= logging.ERROR:
            tag_col = T.ERR
        msg_col = LEVEL_COLORS.get(level, T.TEXT)
        if tag == "VERIFY" and level == logging.INFO:
            msg_col = T.OK
        if tag == "DONE":
            msg_col = T.OK
        nbsp = lambda s: html.escape(s).replace(" ", "&nbsp;")
        return (f"<span style='color:{T.BORDER_HI}'>{ts}</span>&nbsp;"
                f"<span style='color:{tag_col}'>{nbsp(f'{tag:<6}')}</span>&nbsp;"
                f"<span style='color:{msg_col}'>{nbsp(msg)}</span>")

    def _rerender(self):
        self.text.clear()
        show_detail = self.detail.isChecked()
        chunk = [self._html(*e) for e in self.entries if e[1] >= logging.INFO or show_detail]
        self.text.appendHtml("<br>".join(chunk[-6000:]))
        sb = self.text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def plain(self) -> str:
        names = {logging.DEBUG: "detail", logging.INFO: "info", logging.WARNING: "WARN", logging.ERROR: "ERROR"}
        return "\n".join(f"{ts} {names.get(lv, lv):<6} [{tag}] {msg}" for ts, lv, tag, msg in self.entries)

    def copy_all(self):
        QGuiApplication.clipboard().setText(self.plain())
        self.append(logging.INFO, "UI", f"copied {len(self.entries):,} log lines to the clipboard")

    def save_to_file(self):
        name = f"rr_editor_log_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "Save console log", name, "Text files (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.plain() + "\n")
            self.append(logging.INFO, "UI", f"log saved to {path}")
        except OSError as e:
            self.append(logging.ERROR, "UI", f"couldn't save the log: {e}")

    def clear(self):
        self.entries.clear()
        self.text.clear()
        self.count.setText("")
