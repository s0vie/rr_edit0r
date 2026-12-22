"""vhs chrome: glitch title, vcr osd, crt overlay, boot screen, dialogs, web badge"""

from __future__ import annotations

import os
import random
import time

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QSize, QUrl, Signal, QEvent
from PySide6.QtGui import (QPainter, QColor, QPen, QBrush, QRadialGradient, QFontMetricsF, QPixmap, QMovie,
                           QDesktopServices)
from PySide6.QtWidgets import QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame

from . import theme as T

AL = Qt.AlignmentFlag


class Animated(QWidget):
    """widget with its own frame timer that only runs while visible"""

    def __init__(self, parent=None, interval=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(interval or T.ANIM_MS)
        self._timer.timeout.connect(self._on_timer)
        self._clock = time.perf_counter()
        self.t = random.random() * 10

    def showEvent(self, e):
        self._clock = time.perf_counter()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _on_timer(self):
        now = time.perf_counter()
        dt = min(now - self._clock, 0.25)
        self._clock = now
        self.t += dt
        self.tick(dt)
        self.update()

    def tick(self, dt):
        pass


def shadow_text(p: QPainter, pos: QPointF, text: str, color: str, shadow: int = 2, alpha: int = 255):
    """VCR-OSD style text: hard black drop shadow under a solid color"""
    p.setPen(QColor(0, 0, 0, min(255, alpha)))
    p.drawText(QPointF(pos.x() + shadow, pos.y() + shadow), text)
    p.setPen(T.qc(color, alpha))
    p.drawText(pos, text)


# ----- title -----

class GlitchTitle(Animated):
    """magenta / cyan split title with tracking-glitch bursts"""

    def __init__(self, kicker, text, sub, parent=None):
        super().__init__(parent, 40)
        self.kicker, self.text, self.sub = kicker, text, sub
        self.next_glitch = 2.5
        self.glitch_until = 0.0
        fm = QFontMetricsF(T.font(21, bold=True))
        self.setFixedHeight(72)
        self.setMinimumWidth(int(max(fm.horizontalAdvance(text), QFontMetricsF(T.font(8)).horizontalAdvance(sub)) + 30))
        self.setToolTip("click me")

    def mousePressEvent(self, e):
        self.glitch_until = self.t + 0.6

    def kick(self):
        self.glitch_until = self.t + 0.35

    def tick(self, dt):
        if self.t > self.next_glitch:
            self.glitch_until = self.t + random.uniform(0.1, 0.3)
            self.next_glitch = self.t + random.uniform(4, 9)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        x = 6.0
        glitch = self.t < self.glitch_until
        p.setFont(T.font(8, bold=True))
        p.setPen(T.qc(T.CYAN))
        p.drawText(QPointF(x + 2, 16), self.kicker)

        f = T.font(21, bold=True)
        p.setFont(f)
        base = 45.0
        split = 2.0 + (random.uniform(1, 4) if glitch else 0.6 * abs((self.t * 0.7) % 2 - 1))
        p.setPen(T.qc(T.PINK, 190))
        p.drawText(QPointF(x - split, base), self.text)
        p.setPen(T.qc(T.CYAN, 170))
        p.drawText(QPointF(x + split, base + (1 if glitch else 0)), self.text)
        p.setPen(T.qc(T.OSD))
        p.drawText(QPointF(x, base), self.text)
        if glitch:
            for _ in range(3):
                y = random.uniform(20, base + 4)
                h = random.uniform(2, 7)
                p.save()
                p.setClipRect(QRectF(0, y, self.width(), h))
                p.fillRect(QRectF(0, y, self.width(), h), T.qc(T.BG))
                p.setPen(T.qc(random.choice((T.PINK, T.CYAN, T.OSD))))
                p.drawText(QPointF(x + random.uniform(-10, 10), base), self.text)
                p.restore()

        p.setFont(T.font(8))
        p.setPen(T.qc(T.MUTED))
        p.drawText(QPointF(x + 2, 64), self.sub)


# ----- vcr on-screen display -----

class VcrOsd(Animated):
    """a vcr's corner osd: stop, play (locked), search (reading), rec (writing)"""

    LABELS = {"stop": "■ STOP", "play": "▶ PLAY", "search": "▶▶ SEARCH", "rec": "● REC"}

    def __init__(self, parent=None):
        super().__init__(parent, 100)
        self.state = "stop"
        self.sub = "SAFE TO EDIT"
        self.sub_color = T.OK
        self.start = time.monotonic()
        self.setFixedSize(310, 62)

    def set_state(self, state, sub, sub_color):
        if (state, sub, sub_color) != (self.state, self.sub, self.sub_color):
            self.state, self.sub, self.sub_color = state, sub, sub_color
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w = self.width()
        label = self.LABELS.get(self.state, "■ STOP")
        p.setFont(T.font(17, bold=True))
        if self.state == "rec":
            blink = int(self.t * 2.5) % 2 == 0
            shadow_text(p, QPointF(4, 30), "●" if blink else " ", T.ERR)
            shadow_text(p, QPointF(4 + QFontMetricsF(T.font(17, bold=True)).horizontalAdvance("● "), 30),
                        "REC", T.OSD)
        else:
            col = T.OSD
            if self.state == "search":
                col = T.CYAN
            shadow_text(p, QPointF(4, 30), label, col)

        el = int(time.monotonic() - self.start)
        counter = f"{el // 3600}:{el % 3600 // 60:02d}:{el % 60:02d}"
        p.setFont(T.font(9, bold=True))
        shadow_text(p, QPointF(w - 30, 13), "SP", T.OSD, 1)
        p.setFont(T.font(14, bold=True))
        cw = QFontMetricsF(T.font(14, bold=True)).horizontalAdvance(counter)
        shadow_text(p, QPointF(w - cw - 4, 32), counter, T.OSD)

        p.setFont(T.font(8, bold=True))
        shadow_text(p, QPointF(6, 52), self.sub, self.sub_color, 1)


# ----- crt overlay -----

class CrtOverlay(QWidget):
    """scanlines + vignette + a rolling tracking band, snow while writing (set_static)"""

    SNOW_W, SNOW_H = 640, 450      # noise is generated at this size and scaled up (chunky grain)
    SNOW_FRAMES = 6
    SNOW_OPACITY = 0.30
    STATIC_MIN_S = 0.6             # a quick edit still gets a visible burst, not a one-frame flicker
    STATIC_TAIL_S = 0.5            # linger after the work ends (DONE), the last refresh happens under the snow

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.tile = QPixmap(4, 3)
        self.tile.fill(Qt.GlobalColor.transparent)
        tp = QPainter(self.tile)
        tp.fillRect(0, 2, 4, 1, QColor(0, 0, 0, 62))
        tp.end()
        self.band_y = None
        self.band_h = 26
        self.band_speed = 0.0
        self._band_timer = QTimer(self)
        self._band_timer.setInterval(30)
        self._band_timer.timeout.connect(self._step)
        self.static = False
        self._static_since = 0.0
        self._static_off_pending = False
        self._snow: list[QPixmap] = []
        self._roll_y = 0.0
        self.static_text = ""
        self.static_sub = ""
        self.static_done = False
        self._static_timer = QTimer(self)
        self._static_timer.setInterval(45)
        self._static_timer.timeout.connect(self._static_tick)
        self._schedule()
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
            self.raise_()
        return False

    def _schedule(self):
        QTimer.singleShot(int(random.uniform(9, 18) * 1000), self._auto_roll)

    def _auto_roll(self):
        self.roll()
        self._schedule()

    # ----- static / snow -----
    def _make_snow(self):
        from PySide6.QtGui import QImage
        w, h = self.SNOW_W, self.SNOW_H
        for _ in range(self.SNOW_FRAMES):
            raw = os.urandom(w * h)
            img = QImage(raw, w, h, w, QImage.Format.Format_Grayscale8).copy()   # copy: own the bytes
            self._snow.append(QPixmap.fromImage(img))

    def set_static_text(self, text: str, sub: str = "", done: bool = False):
        self.static_text, self.static_sub, self.static_done = text, sub, done

    def set_static(self, on: bool):
        if on:
            self._static_off_pending = False
            if self.static:
                return
            if not self._snow:
                self._make_snow()
            self.static = True
            self._static_since = time.monotonic()
            self.band_y = None              # the tracking band steps aside for the snow
            self._band_timer.stop()
            self._static_timer.start()
            self.raise_()
            self.update()
            return
        if not self.static or self._static_off_pending:
            return
        left = max(self.STATIC_MIN_S - (time.monotonic() - self._static_since), self.STATIC_TAIL_S)
        self._static_off_pending = True
        QTimer.singleShot(int(left * 1000), self._delayed_off)

    def _delayed_off(self):
        if self._static_off_pending:        # cleared if another write started in the meantime
            self._turn_static_off()

    def _turn_static_off(self):
        self._static_off_pending = False
        self.static = False
        self._static_timer.stop()
        self.update()

    def _static_tick(self):
        self._roll_y = (self._roll_y + self.height() * 0.045) % max(1, self.height() + 120)
        self.update()

    def roll(self, fast=False):
        if self.band_y is not None or self.static:
            return
        self.band_h = random.randint(14, 34)
        self.band_y = -float(self.band_h)
        self.band_speed = random.uniform(18, 26) if fast else random.uniform(9, 15)
        self._band_timer.start()

    def _step(self):
        old = self.band_y
        self.band_y += self.band_speed
        if self.band_y > self.height():
            self.band_y = None
            self._band_timer.stop()
        self.update(0, int(old) - 4, self.width(), self.band_h + int(self.band_speed) + 12)
        if self.band_y is not None:
            self.update(0, int(self.band_y) - 4, self.width(), self.band_h + 12)

    def paintEvent(self, e):
        p = QPainter(self)
        r = e.rect()
        p.drawTiledPixmap(r, self.tile, r.topLeft())
        w, h = self.width(), self.height()
        g = QRadialGradient(w / 2, h / 2, max(w, h) * 0.78)
        g.setColorAt(0.62, QColor(0, 0, 0, 0))
        g.setColorAt(1.0, QColor(0, 0, 0, 120))
        p.fillRect(r, QBrush(g))
        if self.static and self._snow:
            self._paint_static(p, w, h)
            return
        if self.band_y is not None:
            y0 = int(self.band_y)
            p.fillRect(QRectF(0, y0, w, self.band_h), QColor(255, 255, 255, 10))
            for yy in range(y0, y0 + self.band_h, 2):
                for _ in range(random.randint(1, 4)):
                    x = random.uniform(0, w)
                    ln = random.uniform(8, 120)
                    p.fillRect(QRectF(x, yy, ln, 1), QColor(255, 255, 255, random.randint(18, 70)))
            p.fillRect(QRectF(0, y0 - 1, w, 1), T.qc(T.PINK, 60))
            p.fillRect(QRectF(0, y0 + self.band_h, w, 1), T.qc(T.CYAN, 60))

    def _paint_static(self, p: QPainter, w: int, h: int):
        # a random noise frame, shifted each tick so the grain never repeats
        frame = random.choice(self._snow)
        sw, sh = self.SNOW_W, self.SNOW_H
        ox, oy = random.randint(0, sw // 3), random.randint(0, sh // 3)
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.setOpacity(self.SNOW_OPACITY)
        src = QRectF(ox, oy, sw - sw // 3, sh - sh // 3)
        p.drawPixmap(QRectF(0, 0, w, h), frame, src)
        p.setOpacity(1.0)
        # slow rolling dark bar, like a VCR losing sync
        bar_h = max(40, h * 0.12)
        y = self._roll_y - 120
        p.fillRect(QRectF(0, y, w, bar_h), QColor(0, 0, 0, 55))
        p.fillRect(QRectF(0, y + bar_h, w, 2), QColor(255, 255, 255, 40))
        # a few bright tear lines
        for _ in range(random.randint(2, 5)):
            ty = random.uniform(0, h)
            p.fillRect(QRectF(random.uniform(-w * 0.2, w * 0.5), ty, random.uniform(w * 0.2, w), 1),
                       QColor(255, 255, 255, random.randint(35, 90)))
        if self.static_text:
            self._paint_static_text(p, w, h)
        p.restore()

    def _paint_static_text(self, p: QPainter, w: int, h: int):
        """vcr-osd status in the middle of the snow: what the editor is doing"""
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        big = T.font(22, bold=True)
        small = T.font(9, bold=True)
        fm = QFontMetricsF(big)
        done = self.static_done
        text = self.static_text.upper()
        # fixed-width dot slot so the text doesn't jitter as the dots animate
        dots = "" if done else "." * (int(time.monotonic() * 3) % 4)
        tw = fm.horizontalAdvance(text + "...")
        x = (w - tw) / 2
        y = h / 2
        band = QRectF(0, y - fm.ascent() - 22, w, fm.height() + 52)
        p.fillRect(band, QColor(0, 0, 0, 150))
        p.fillRect(QRectF(0, band.top(), w, 1), T.qc(T.PINK, 120))
        p.fillRect(QRectF(0, band.bottom(), w, 1), T.qc(T.CYAN, 120))
        p.setFont(big)
        jitter = random.uniform(-1.5, 1.5) if not done else 0
        p.setPen(T.qc(T.PINK, 170))
        p.drawText(QPointF(x - 2.5 + jitter, y), text + dots)
        p.setPen(T.qc(T.CYAN, 150))
        p.drawText(QPointF(x + 2.5 - jitter, y), text + dots)
        shadow_text(p, QPointF(x, y), text + dots, T.OK if done else T.OSD, 3)
        if self.static_sub:
            p.setFont(small)
            sw = QFontMetricsF(small).horizontalAdvance(self.static_sub)
            blink = done or int(time.monotonic() * 2.5) % 2 == 0
            shadow_text(p, QPointF((w - sw) / 2, y + 24), self.static_sub,
                        T.OK if done else (T.ERR if self.static_sub.startswith("●") and blink else T.MUTED), 1)


# ----- boot: tape loading -----

class BootOverlay(Animated):
    """full-window tape loading screen with a typed boot log, click to skip"""
    finished = Signal()

    def __init__(self, parent, title, sub, lines):
        super().__init__(parent, 16)
        self.title, self.sub = title, sub
        self.lines = lines          # [(tag, text)]
        self.chars = 0.0
        self.total = sum(len(t) + 8 for _, t in lines)
        self.state = "typing"
        self.done_at = 0.0
        self.fade = 1.0
        self.start = time.monotonic()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def tick(self, dt):
        self._tick(dt)
        if self.state == "fade" and self.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent):
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)   # let the app show through

    def mousePressEvent(self, e):
        if self.state == "typing":
            self.chars = self.total
            self.state = "linger"
            self.done_at = self.t

    def _tick(self, dt):
        if self.state == "typing":
            self.chars += dt * 300
            if self.chars >= self.total:
                self.state = "linger"
                self.done_at = self.t
        elif self.state == "linger":
            if self.t - self.done_at > 0.8:
                self.state = "fade"
        elif self.state == "fade":
            self.fade -= dt * 3
            if self.fade <= 0:
                self._timer.stop()
                self.hide()
                self.finished.emit()
                self.deleteLater()

    def paintEvent(self, e):
        p = QPainter(self)
        a = max(0.0, min(1.0, self.fade))
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), T.qc(T.BG, int(255 * a)))
        p.setOpacity(a)
        # static
        for _ in range(140):
            x, y = random.uniform(0, w), random.uniform(0, h)
            p.fillRect(QRectF(x, y, random.uniform(1, 3), 1), QColor(255, 255, 255, random.randint(10, 45)))
        if self.state == "typing" and random.random() < 0.25:
            y = random.uniform(0, h)
            p.fillRect(QRectF(0, y, w, random.uniform(3, 12)), QColor(255, 255, 255, 14))

        p.setFont(T.font(16, bold=True))
        shadow_text(p, QPointF(34, 46), "▶ PLAY", T.OSD)
        p.setFont(T.font(11, bold=True))
        shadow_text(p, QPointF(w - 64, 44), "SP", T.OSD)
        el = time.monotonic() - self.start
        counter = f"0:00:{int(el):02d}"
        p.setFont(T.font(14, bold=True))
        cw = QFontMetricsF(T.font(14, bold=True)).horizontalAdvance(counter)
        shadow_text(p, QPointF(w - cw - 34, h - 34), counter, T.OSD)

        x, y = 40.0, 120.0
        f = T.font(24, bold=True)
        p.setFont(f)
        split = 3 + random.uniform(-1, 1) * (1 if self.state == "typing" else 0)
        p.setPen(T.qc(T.PINK, 190))
        p.drawText(QPointF(x - split, y), self.title)
        p.setPen(T.qc(T.CYAN, 170))
        p.drawText(QPointF(x + split, y), self.title)
        p.setPen(T.qc(T.OSD))
        p.drawText(QPointF(x, y), self.title)
        p.setFont(T.font(9))
        p.setPen(T.qc(T.MUTED))
        p.drawText(QPointF(x + 2, y + 22), self.sub)

        y += 64
        f = T.font(10)
        fm = QFontMetricsF(f)
        p.setFont(f)
        left = int(self.chars)
        for tag, text in self.lines:
            if left <= 0:
                break
            shown = text[:max(0, left - 8)]
            if left >= 8:
                col = {"OK": T.OK, "WARN": T.WARN, "INFO": T.CYAN, "FAIL": T.ERR}.get(tag, T.OK)
                p.setPen(T.qc(T.MUTED))
                p.drawText(QPointF(x, y), "[")
                p.setPen(T.qc(col))
                p.drawText(QPointF(x + fm.horizontalAdvance("["), y), f"{tag:^4}")
                p.setPen(T.qc(T.MUTED))
                p.drawText(QPointF(x + fm.horizontalAdvance("[    "), y), "]")
            p.setPen(T.qc(T.TEXT))
            p.drawText(QPointF(x + fm.horizontalAdvance("[    ]  "), y), shown)
            left -= len(text) + 8
            y += fm.height() + 4
        if int(self.t * 3) % 2 == 0:
            p.fillRect(QRectF(x, y - fm.ascent() + 2, 9, fm.ascent()), T.qc(T.PINK))
        p.setFont(T.font(8))
        p.setPen(T.qc(T.MUTED))
        p.drawText(QPointF(40, h - 34), "click to skip")


# ----- dialogs -----

class NeonDialog(QDialog):
    """frameless themed dialog. buttons: [(key, label, objectName or '')]. Esc -> None"""

    def __init__(self, parent, title, body, buttons, extra=None, width=500, default=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setModal(True)
        self.choice = None
        self._drag = None
        self.setObjectName("neon")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 18)
        lay.setSpacing(12)
        head = QLabel(f"// {title}")
        head.setObjectName("h2")
        lay.addWidget(head)
        line = QFrame()
        line.setObjectName("sep")
        line.setFixedHeight(1)
        lay.addWidget(line)
        if body:
            lbl = QLabel(body)
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lbl.setMinimumWidth(width - 44)
            lay.addWidget(lbl)
        if extra is not None:
            lay.addWidget(extra, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        default = default or (buttons[-1][0] if buttons else None)
        for key, label, obj in buttons:
            b = QPushButton(label)
            if obj:
                b.setObjectName(obj)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            row.addWidget(b)
            if key == default:
                b.setDefault(True)
                b.setFocus()
        lay.addLayout(row)
        self.setMinimumWidth(width)

    def _pick(self, key):
        self.choice = key
        self.accept()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    @classmethod
    def ask(cls, parent, title, body, buttons, extra=None, width=500, default=None):
        d = cls(parent, title, body, buttons, extra, width, default)
        d.exec()
        return d.choice

    @classmethod
    def error(cls, parent, title, message):
        from html import escape
        cls.ask(parent, title, f"<span style='color:{T.ERR}'>✕</span> " + escape(str(message)).replace("\n", "<br>"),
                [("ok", "OK", "")])


# ----- web badge -----

class WebBadge(QWidget):
    """animated 88x31 badge (pixel-scaled) that opens a URL when clicked"""

    def __init__(self, gif_path, url, scale=2, parent=None):
        super().__init__(parent)
        self.url = url
        self.hover = False
        self.movie = QMovie(gif_path) if os.path.isfile(gif_path) else None
        self.base = QSize(88, 31)
        if self.movie and self.movie.isValid():
            self.movie.frameChanged.connect(lambda _: self.update())
            self.movie.jumpToFrame(0)
            self.base = self.movie.currentImage().size()
        else:
            self.movie = None
        self.setFixedSize(self.base.width() * scale + 6, self.base.height() * scale + 6)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(url)

    def showEvent(self, e):
        try:
            if self.movie:
                self.movie.start()
        except RuntimeError:
            self.movie = None

    def hideEvent(self, e):
        try:
            if self.movie:
                self.movie.setPaused(True)
        except RuntimeError:
            self.movie = None

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            QDesktopServices.openUrl(QUrl(self.url))

    def paintEvent(self, e):
        p = QPainter(self)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        if self.hover:
            p.fillRect(self.rect(), T.qc(T.PINK, 70))
        if self.movie:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            p.drawPixmap(r.toRect(), self.movie.currentPixmap())
        else:
            p.setPen(T.qc(T.PINK))
            p.setFont(T.font(9, bold=True))
            p.drawText(r, AL.AlignCenter, "s0vie.online")
        p.setPen(QPen(T.qc(T.PINK if self.hover else T.PINK_DK), 2 if self.hover else 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))


# ----- mod drop zone -----

class DropZone(Animated):
    """dashed drop-mods-here target: lights up while dragging, click = file picker"""
    clicked = Signal()

    def __init__(self, parent=None, title="DROP MODS HERE", hot_title="LET GO TO INSTALL",
                 kinds=".pak (+ .utoc / .ucas)  ·  .zip  ·  UE4SS mod folders  ·  UE4SS itself", what="mods",
                 height=92):
        super().__init__(parent, 40)
        self.hot = False
        self.title, self.hot_title, self.kinds = title, hot_title, kinds
        self.setMinimumHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"drop {what} anywhere on the window, or click to pick files")

    def set_hot(self, on):
        self.hot = on
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        p.fillRect(r, T.qc(T.PINK_DK if self.hot else T.FIELD, 120 if self.hot else 255))
        pen = QPen(T.qc(T.PINK if self.hot else T.CYAN_DK), 2 if self.hot else 1.5, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([6, 4])
        pen.setDashOffset(-self.t * (24 if self.hot else 6))
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        p.setFont(T.font(14, bold=True))
        title = f"▼  {self.hot_title if self.hot else self.title}  ▼"
        p.setPen(T.qc(T.PINK if self.hot else T.OSD))
        top = r.y() + max(4.0, (r.height() - 78) / 2)
        p.drawText(QRectF(r.x(), top + 10, r.width(), 28), AL.AlignCenter, title)
        p.setFont(T.font(8.5))
        p.setPen(T.qc(T.MUTED))
        p.drawText(QRectF(r.x(), top + 42, r.width(), 18), AL.AlignCenter, self.kinds)
        p.drawText(QRectF(r.x(), top + 60, r.width(), 18), AL.AlignCenter,
                   "drop onto the window, or click here to browse")


# ----- small pieces -----

class BlinkDot(Animated):
    """a dot that blinks red while `active` (the console's REC light)"""

    def __init__(self, parent=None):
        super().__init__(parent, 200)
        self.active = False
        self.setFixedSize(14, 14)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.active and int(self.t * 2.5) % 2 == 0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qc(T.ERR if on else ("#3a1420" if self.active else T.BORDER)))
        p.drawEllipse(QPointF(7, 7), 4.5, 4.5)


def card(title: str, parent=None):
    """a bordered panel with a small cyan title. Returns (frame, body_layout)"""
    frame = QFrame(parent)
    frame.setObjectName("card")
    frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(14, 10, 14, 12)
    lay.setSpacing(8)
    head = QLabel(title)
    head.setObjectName("cardTitle")
    lay.addWidget(head)
    return frame, lay


def label(text: str, obj: str = "", wrap=False) -> QLabel:
    lbl = QLabel(text)
    if obj:
        lbl.setObjectName(obj)
    lbl.setWordWrap(wrap)
    return lbl
