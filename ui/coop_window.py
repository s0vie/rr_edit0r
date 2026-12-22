"""play co-op: host your store or join a friend's (game side = coop_link, steam = coop_steam)"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from html import escape

from PySide6.QtCore import Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QComboBox, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QAbstractItemView, QHeaderView)

import coop_link as cl
import coop_steam as cs
import coop_update as cu
import save_editor as se
from . import theme as T
from .widgets import NeonDialog, VcrOsd, card, label

log = logging.getLogger("rr")


def say(msg, level=logging.INFO):
    log.log(level, msg, extra={"tag": "COOP"})


class CoopWindow(QDialog):
    agent_event = Signal(object, object)      # (the AgentProcess it came from, event); emitted off the GUI thread
    update_checked = Signal(object)           # version of a co-op mod that was just downloaded, or None; also off it

    def __init__(self, win, icon_path: str):
        super().__init__(win, Qt.WindowType.Window)
        self.win = win
        self.session = None         # none / "host" / "join" (Steam) / "direct" (address)
        self.busy = False           # setting up, before the session starts
        self.agent: cs.AgentProcess | None = None
        self.agent_ready = False
        self.agent_failed = False
        self.presence_on = False
        self.saw_game = False
        self.was_in = False
        self.started = 0.0
        self.asked_at = None        # when the mod was asked to host / join
        self.slot = None            # "Player_SaveN" being hosted, None = the player picks in the game
        self.target = (0, "")       # who we're joining: (steam id, name)
        self.target_checked = False
        self.friends: list[dict] = []
        self.friends_busy = False
        self.pending_join = None    # a Steam invite that arrived before the game folder was known
        self.checking = False       # asking the site for a newer co-op mod
        self.agent_event.connect(self._on_agent)
        self.update_checked.connect(self._on_update_checked)

        self.setWindowTitle("PLAY CO-OP")
        self.setWindowIcon(QIcon(icon_path))
        self.setMinimumSize(880, 600)
        self.setObjectName("root")
        self.setStyleSheet(f"QDialog#root {{ background: {T.BG}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(10)

        top = QHBoxLayout()
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(label("▶ PLAY CO-OP", "bigPink"))
        head.addWidget(label("run one store together, over Steam", "muted"))
        top.addLayout(head)
        top.addStretch(1)
        self.osd = VcrOsd()
        top.addWidget(self.osd)
        lay.addLayout(top)

        self.phase = label("", "preview", wrap=True)
        lay.addWidget(self.phase)

        self.setup_card, sl = card("⚙ FIRST TIME SETUP")
        srow = QHBoxLayout()
        self.setup_text = label("", "muted", wrap=True)
        srow.addWidget(self.setup_text, 1)
        self.setup_btn = win._btn("SET UP NOW", lambda: self._prepare(None), "primary")
        srow.addWidget(self.setup_btn)
        sl.addLayout(srow)
        lay.addWidget(self.setup_card)

        erow = QHBoxLayout()            # only there when a newer editor is out
        self.editor_text = label("", "muted")
        self.editor_text.setTextFormat(Qt.TextFormat.PlainText)
        erow.addWidget(self.editor_text, 1)
        self.editor_btn = QPushButton("GET THE NEW EDITOR")
        self.editor_btn.setObjectName("mini")
        self.editor_btn.setToolTip("opens the download page in your browser")
        self.editor_btn.clicked.connect(self._get_editor)
        erow.addWidget(self.editor_btn)
        self.editor_text.hide()
        self.editor_btn.hide()
        lay.addLayout(erow)

        cols = QHBoxLayout()
        cols.setSpacing(10)
        cols.addWidget(self._build_host(), 1)
        cols.addWidget(self._build_join(), 1)
        lay.addLayout(cols, 1)

        foot = QHBoxLayout()
        foot.addWidget(label("in the store:  F4 your character  ·  F6 connection check  ·  Esc pause menu / unstuck", "hint"), 1)
        credit = QPushButton("built on Rewind Together by Geckomacabre")
        credit.setObjectName("mini")
        credit.setToolTip("credits and license")
        credit.setAutoDefault(False)
        credit.clicked.connect(self._credits)
        foot.addWidget(credit)
        lay.addLayout(foot)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)         # enter in a text box must not press HOST

        self._set_phase("Host your own store, or visit a friend's.", "idle")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self.refresh()

    # ----- layout -----

    def _build_host(self):
        frame, l = card("⌂ HOST YOUR STORE")
        l.addWidget(label("SAVE", "fieldLabel"))
        self.slot_box = QComboBox()
        l.addWidget(self.slot_box)
        self.host_btn = self.win._btn("▶ HOST MY STORE", self._host_or_stop, "primary")
        self.host_btn.setMinimumHeight(40)
        l.addWidget(self.host_btn)
        l.addWidget(label("Starts the game, loads that save and opens it to your Steam friends. The save is backed up "
                          "first: ◀◀ REWIND can put it back.", "hint", wrap=True))
        l.addSpacing(4)
        l.addWidget(label("GUESTS", "fieldLabel"))
        self.guests = label("nobody yet", "muted", wrap=True)
        self.guests.setTextFormat(Qt.TextFormat.RichText)
        l.addWidget(self.guests)
        l.addStretch(1)
        l.addWidget(label("INVITE A FRIEND", "fieldLabel"))
        row = QHBoxLayout()
        self.invite_box = QComboBox()
        self.invite_box.setPlaceholderText("open your store first")
        row.addWidget(self.invite_box, 1)
        self.invite_btn = self.win._btn("INVITE", self._invite, tip="send a Steam invite")
        row.addWidget(self.invite_btn)
        l.addLayout(row)
        row = QHBoxLayout()
        self.my_id = label("", "hint")
        row.addWidget(self.my_id, 1)
        self.copy_btn = QPushButton("COPY MY STEAM ID")
        self.copy_btn.setObjectName("mini")
        self.copy_btn.clicked.connect(self._copy_id)
        row.addWidget(self.copy_btn)
        l.addLayout(row)
        return frame

    def _build_join(self):
        frame, l = card("☺ VISIT A FRIEND")
        row = QHBoxLayout()
        row.addWidget(label("FRIENDS WITH THEIR STORE OPEN", "fieldLabel"), 1)
        self.refresh_btn = self.win._btn("⟳ REFRESH", self._refresh_friends, tip="ask Steam who is hosting")
        row.addWidget(self.refresh_btn)
        l.addLayout(row)
        t = self.friend_table = QTableWidget(0, 1)
        t.horizontalHeader().setVisible(False)
        t.verticalHeader().setVisible(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setShowGrid(False)
        t.itemSelectionChanged.connect(self._sync)
        t.itemDoubleClicked.connect(lambda _i: self._join_selected())
        l.addWidget(t, 1)
        self.friend_note = label("press ⟳ REFRESH to see who's hosting", "hint", wrap=True)
        l.addWidget(self.friend_note)
        self.join_btn = self.win._btn("▶ JOIN", self._join_selected, "primary")
        self.join_btn.setMinimumHeight(34)
        l.addWidget(self.join_btn)
        l.addSpacing(4)
        l.addWidget(label("OR TYPE THEIR STEAM ID / ADDRESS", "fieldLabel"))
        row = QHBoxLayout()
        self.join_edit = QLineEdit(str(self.win.settings.get("coop_join") or ""))
        self.join_edit.setPlaceholderText("7656119…  or  100.64.0.12")
        self.join_edit.setToolTip("A 17-digit Steam ID connects through Steam.\n"
                                  "An address is for the same network or a VPN like Tailscale.")
        self.join_edit.returnPressed.connect(self._join_typed)
        row.addWidget(self.join_edit, 1)
        self.typed_btn = self.win._btn("JOIN", self._join_typed)
        row.addWidget(self.typed_btn)
        l.addLayout(row)
        l.addWidget(label("You don't need a save of your own, and yours aren't touched while you visit. You both need the "
                          "same game version and the same co-op mod version (the mod updates by itself).", "hint", wrap=True))
        return frame

    def _credits(self):
        pick = NeonDialog.ask(
            self, "CREDITS", "The co-op mod is a <b>modified version of Rewind Together</b> by Geckomacabre, and the Steam "
            "connection here is a Python version of its launcher's.<br><br>Required Notice: Copyright (c) 2026 Geckomacabre "
            f"({cl.CREDIT_URL})<br><br>It's under the PolyForm Noncommercial License 1.0.0: free to use and share, not to "
            "sell.", [("git", "ORIGINAL ON GITHUB", ""), ("lic", "READ THE LICENSE", ""), ("ok", "OK", "primary")])
        if pick == "git":
            QDesktopServices.openUrl(QUrl(cl.CREDIT_URL))
        elif pick == "lic":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(cl.bundled_dir().parent / "LICENSE.txt")))

    def open(self):
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()
        self._check_updates()

    # ----- updates -----

    def _check_updates(self):
        """check for a newer co-op mod while the player looks around (host / join ask too)"""
        if self.checking or self.busy or self.session:
            return
        self.checking = True

        def ask():
            got = cl.check_updates()
            try:
                self.update_checked.emit(got)
            except RuntimeError:
                pass                    # the editor was closed meanwhile

        threading.Thread(target=ask, daemon=True).start()

    def _on_update_checked(self, got):
        self.checking = False
        if got and not self.session and not self.busy:
            notes = cu.notes()
            self._set_phase(f"Co-op mod {got} is out" + (f": {notes}" if notes else "."), "idle")
        self.refresh()

    def _get_editor(self):
        ed = cu.new_editor()
        if ed:
            QDesktopServices.openUrl(QUrl(ed["url"]))

    def showEvent(self, e):
        super().showEvent(e)
        try:
            for attr, val in ((20, 1), (35, T.colorref(T.BG)), (36, T.colorref(T.PINK)), (34, T.colorref(T.PINK_DK))):
                v = ctypes.c_int(val)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), attr, ctypes.byref(v), 4)
        except Exception:
            pass

    # ----- what's on screen -----

    def refresh(self):
        """saves + setup state, after every save scan and mod reload"""
        keep = self.slot_box.currentData() if self.slot_box.count() else \
            (self.win.settings.get("coop_slot") or (self.win.selected.name if self.win.selected else None))
        self.slot_box.clear()
        folder = se.default_saves_dir()         # the game only ever loads from here
        for n in range(1, cl.SLOTS + 1):
            name = f"Player_Save{n}"
            path = folder / f"{name}.sav" if folder else None
            if path and path.exists():
                rep = self.win.reports.get(str(path))
                store = (rep.store_name if rep else None) or name
                when = time.strftime("%b %d", time.localtime(path.stat().st_mtime))
                self.slot_box.addItem(f"{store}  ·  slot {n}  ·  played {when}", name)
            else:
                self.slot_box.addItem(f"slot {n}  ·  empty (starts a new store)", name)
        self.slot_box.addItem("I'll pick the save in the game", "")
        i = self.slot_box.findData(keep)
        if i < 0 or not (folder and (folder / f"{keep}.sav").exists()):
            full = [k for k in range(cl.SLOTS) if folder and (folder / f"Player_Save{k + 1}.sav").exists()]
            i = i if keep == "" else full[0] if full else self.slot_box.count() - 1
        self.slot_box.setCurrentIndex(i)

        ed = cu.new_editor()
        self.editor_text.setVisible(ed is not None)
        self.editor_btn.setVisible(ed is not None)
        if ed:
            what = f"⇪ RR_edit0r v{ed['version']} is out, you have v{se.EDITOR_VERSION}. {ed.get('notes') or ''}".strip()
            self.editor_text.setText(what if len(what) <= 100 else what[:99] + "…")
            self.editor_text.setToolTip(escape(what))
        st = cl.setup_state(self.win.layout_g)
        self.setup_card.setVisible(not st.ready)
        if not st.game:
            self.setup_text.setText("The game folder isn't known yet. Pick it in ⚙ MODS → GAME FOLDER… first.")
        else:
            self.setup_text.setText("HOST and JOIN do this by themselves: " + "; ".join(st.todo()) + ".")
        if self.pending_join and self.win.layout_g:
            host, self.pending_join = self.pending_join, None
            self.join_steam(host, "")
        self._sync()

    def _set_phase(self, text, tone):
        self.phase.setText(text)
        osd, col = {"idle": ("stop", T.MUTED), "wait": ("search", T.CYAN), "on": ("play", T.OK),
                    "bad": ("stop", T.ERR)}[tone]
        self.phase.setStyleSheet(f"color: {T.ERR if tone == 'bad' else T.OK if tone == 'on' else T.OSD};")
        self.osd.set_state(osd, {"idle": "NO SESSION", "wait": "GETTING READY…", "on": "CO-OP IS ON",
                                 "bad": "NOT CONNECTED"}[tone], col)

    def _sync(self):
        free = not self.busy and self.win.layout_g is not None and not self.win.writing
        hosting = self.session == "host"
        self.host_btn.setText("■ STOP HOSTING" if hosting else "■ STOP" if self.session else "▶ HOST MY STORE")
        self.host_btn.setObjectName("danger" if self.session else "primary")
        T.repolish(self.host_btn)
        self.host_btn.setEnabled(bool(self.session) or free)
        self.slot_box.setEnabled(not self.session and not self.busy)
        can_join = free and not self.session
        self.join_btn.setEnabled(can_join and self._picked() is not None)
        self.typed_btn.setEnabled(can_join)
        self.setup_btn.setEnabled(can_join)
        self.refresh_btn.setEnabled(not self.friends_busy and not self.busy and self.win.layout_g is not None)
        self.invite_btn.setEnabled(self.presence_on and self.invite_box.count() > 0)
        self.invite_box.setEnabled(self.presence_on)
        self.copy_btn.setVisible(bool(self.my_id.text()))

    def _problem(self, title, text):
        say(text, logging.ERROR)
        NeonDialog.error(self if self.isVisible() else self.win, title, text)

    # ----- getting ready -----

    def _prepare(self, then, backup_slot=None):
        """set the mod up if needed (and back a save up), then call then()"""
        layout = self.win.layout_g
        if self.busy or self.win.writing:
            return
        if layout is None:
            self._problem("GAME NOT FOUND", "Pick the game folder in ⚙ MODS → GAME FOLDER… first.")
            return
        running = se.is_game_running(self.win.project)
        self.win._set_game_running(running)
        st = cl.setup_state(layout)
        if running and not st.ready:
            self._problem("CLOSE THE GAME FIRST", (
                f"The game is running with co-op mod {st.version}, and {cl.bundled_version()} is ready to go in. Close it, then "
                "try again: you and your friends need the same version." if st.enabled and st.version and not st.old_mods else
                "The game is running without the co-op mod. Close it, then try again: the mod is loaded when the game starts."))
            return
        helper, self.agent = self.agent, None       # a friends-list helper must be gone before the game starts
        self.agent_ready = self.friends_busy = False
        save = None
        if backup_slot and not running and (folder := se.default_saves_dir()):
            save = folder / f"{backup_slot}.sav"
        self.busy = True
        self._set_phase("Getting ready…", "wait")

        def work():
            if helper:
                helper.stop()
            if save and save.exists():
                se._backup(save, "CoopHost")
            if not running:
                cl.check_updates()          # no new game session on an old mod; offline = the one that's here
                if not cl.setup_state(layout).ready:
                    return cl.set_up(layout), True
            cl.write_exe_path(layout)       # the exe may have been moved since
            return layout, False

        def done(result):
            self.busy = False
            self.win.layout_g, changed = result
            if changed:
                self.win._load_mods()
            self._set_phase("Ready.", "idle")
            self.refresh()
            if then:
                then()

        def failed(exc):
            self.busy = False
            self._set_phase("Setup didn't finish.", "bad")
            self.refresh()
            self._problem("CO-OP SETUP FAILED", str(exc))

        self.win._run(work, done, kind="write", failed=failed, label="SETTING UP CO-OP")
        self._sync()

    def _begin(self, kind):
        self.session, self.started = kind, time.monotonic()
        self.saw_game = self.win.game_running
        self.was_in = self.presence_on = self.agent_failed = self.target_checked = False
        self.asked_at = None
        self.guests.setText("nobody yet")
        self._sync()

    def _launch(self):
        if self.win.game_running:
            return
        self._set_phase("Starting the game through Steam…", "wait")
        self.win._launch_game()

    def _ask_mod(self, action, **fields) -> bool:
        try:
            cl.request(self.win.layout_g, action, **fields)
        except OSError as e:
            self.end(None)
            self._set_phase("Couldn't write to the game folder.", "bad")
            self._problem("THAT DIDN'T WORK", f"The game folder couldn't be written to: {e}")
            return False
        self.asked_at = time.monotonic()
        return True

    # ----- host -----

    def _host_or_stop(self):
        if self.session:
            hosting = self.session == "host"
            self.end("You stopped hosting." if hosting else "Stopped.")
            if hosting and self.win.game_running:
                say("friends can't join any more. anyone already in your store stays until you quit to the menu")
            return
        slot = self.slot_box.currentData()
        self.win.settings.set("coop_slot", slot)

        def go():
            st = cl.read_status(self.win.layout_g)
            if st and st.visiting:
                self._problem("YOU'RE IN A FRIEND'S STORE", "Go back to the main menu in the game first, then host.")
                return
            self._begin("host")
            self.slot = slot or None
            if not (st and st.hosting) and not self._ask_mod("host", slot=slot):
                return
            say(f"hosting {self.slot_box.currentText()}")
            self._launch()
            self._tick()

        self._prepare(go, backup_slot=slot)

    def _invite(self):
        fid = self.invite_box.currentData()
        if fid and self.agent:
            self.agent.send("invite", friend=fid)

    def _copy_id(self):
        QGuiApplication.clipboard().setText(self.my_id.text().split()[-1])
        self.copy_btn.setText("COPIED ✓")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("COPY MY STEAM ID"))

    # ----- join -----

    def _picked(self) -> dict | None:
        row = self.friend_table.currentRow()
        it = self.friend_table.item(row, 0) if row >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _refresh_friends(self):
        if self.friends_busy or self.win.layout_g is None:
            return
        self.friends_busy = True
        self.friend_note.setText("asking Steam…")
        self._sync()
        if self.agent and self.agent_ready:
            self.agent.send("friends")
        elif not self.agent:
            self._start_agent()         # _on_agent asks for the list as soon as it's ready

    def _join_selected(self):
        f = self._picked()
        if f and self.join_btn.isEnabled() and self._same_mods(f):
            self.join_steam(int(f["id"]), f["name"], checked=True)

    def _join_typed(self):
        if not self.typed_btn.isEnabled():
            return
        text = self.join_edit.text().strip()
        host = cs.parse_steam_id(text)
        if host is None:
            try:
                text = cl.clean_address(text)
            except ValueError as e:
                self._problem("CHECK THAT ADDRESS", str(e))
                return
        self.win.settings.set("coop_join", text)
        if host:
            self.join_steam(host, "")
            return

        def go():
            self._begin("direct")
            self.target = (0, text)
            if self._ask_mod("join", address=text):
                self._launch()

        self._prepare(go)

    def join_steam(self, host: int, name: str, checked=False):
        """also the way in for an invite accepted in Steam"""
        if self.win.layout_g is None:
            self.pending_join = host
            return
        if self.session == "host":
            self._problem("YOU'RE HOSTING", "A friend's store was opened from Steam, but you're hosting. Stop hosting "
                                            "first, then join them.")
            return
        if self.session:
            if self.target[0] == host:
                return
            self.end(None)

        def go():
            self._begin("join")
            self.target, self.target_checked = (host, name), checked
            self._launch()
            self._tick()

        self._prepare(go)

    def _same_mods(self, friend: dict) -> bool:
        """ask before joining a host whose mods are different"""
        who = friend.get("name") or "Your friend"
        diff = cl.differences(cl.fingerprint(self.win.layout_g), friend.get("mods") or {}, who)
        if not diff:
            return True
        body = "<br><br>".join(escape(d) for d in diff)
        return NeonDialog.ask(self, "DIFFERENT MODS", body, [("go", "JOIN ANYWAY", "danger"), ("no", "CANCEL", "")],
                              default="no") == "go"

    # ----- session -----

    def end(self, message):
        """stop the Steam side and forget the session. The game itself is left alone"""
        self.session = self.asked_at = None
        self.presence_on = False
        if self.win.layout_g:
            cl.cancel_request(self.win.layout_g)
        self._drop_agent()
        self.guests.setText("nobody yet")
        if message:
            say(message)
            self._set_phase(message, "idle")
        self._sync()

    def on_game(self, running: bool):
        """the main window noticed the game start or close"""
        if running:
            self.saw_game = True
        elif self.session and self.saw_game:
            self.end("The game closed, so the session ended.")

    def _tick(self):
        if not self.session or self.win.layout_g is None:
            return
        running = self.win.game_running
        st = cl.read_status(self.win.layout_g) if running else None
        who = self.target[1] or "your friend"
        waited = time.monotonic() - (self.asked_at or self.started)
        if running and self.session != "direct" and not self.agent and not self.agent_failed:
            self._start_agent()

        if not running:
            if waited > 180:
                self._set_phase("Still waiting for the game. Start Retro Rewind from Steam if it didn't open.", "wait")
        elif self.session == "host":
            # no status for a moment (a long loading hitch) isn't a closed store
            want = self.agent_ready and (st.hosting if st else self.presence_on)
            if self.agent and want != self.presence_on:
                self.agent.send("presence", on=want, mods=cl.fingerprint(self.win.layout_g) if want else {})
                self.presence_on = want
                if want:
                    say("your store is open: friends can join from their editor, or with Join Game in Steam")
                    self.agent.send("friends")      # for the invite list
                self._sync()
            if st is None and self.presence_on:
                pass
            elif st and st.hosting:
                self._set_phase("Your store is open. Friends can join." if self.presence_on else
                                "Your store is open, but only by address: Steam isn't connected." if self.agent_failed else
                                "Your store is open. Connecting to Steam…", "on")
            elif st and st.last_error:
                self._set_phase(st.last_error, "bad")
            elif st is None and waited > 90:
                self._set_phase("The co-op mod isn't answering. Check that UE4SS is on in ⚙ MODS, then restart the game.",
                                "bad")
            else:
                self._set_phase("Loading your save. It opens to friends by itself." if self.slot else
                                "Load your save and walk into your store. It opens to friends by itself.", "wait")
        elif st and st.visiting:
            self.was_in = True
            self._set_phase(f"You're in {who}'s store." if self.session == "join" else f"You're in the store at {who}.", "on")
        elif self.was_in and st:
            self.end(f"You left {who}'s store.")
        elif st and st.last_error:
            self._set_phase(st.last_error, "bad")
        elif self.asked_at and waited > 45:
            self._set_phase("The game hasn't picked the join up. Go back to its main menu."
                            if cl.request_pending(self.win.layout_g) else
                            f"Still no answer from {who}. Check that their store is open, then stop and try again.", "bad")
        elif self.asked_at:
            self._set_phase(f"Joining {who}…", "wait")

    # ----- the Steam helper -----

    def _start_agent(self):
        dll = cl.steam_dll(self.win.layout_g)
        box: list = []
        try:
            agent = cs.AgentProcess(str(dll), lambda evt: self.agent_event.emit(box, evt))
        except OSError as e:
            self.agent_failed, self.friends_busy = True, False
            self._problem("STEAM HELPER", f"The Steam helper couldn't start: {e}")
            return
        box.append(agent)
        self.agent, self.agent_ready = agent, False

    def _drop_agent(self):
        agent, self.agent, self.agent_ready, self.friends_busy = self.agent, None, False, False
        if agent:
            threading.Thread(target=agent.stop, daemon=True).start()

    def _on_agent(self, box, evt):
        if not box or box[0] is not self.agent:
            return                      # from a helper we already let go
        kind = evt.get("evt")
        if kind == "ready":
            self.agent_ready = True
            self.my_id.setText(f"your Steam ID  {evt.get('id', '')}")
            if self.friends_busy or (self.session == "join" and not self.target_checked):
                self.agent.send("friends")
            elif self.session == "join":
                self._reach_host()
            elif self.session == "host":
                self.agent.send("host")
            if self.session == "host" and self.friends_busy:
                self.agent.send("host")
            self._tick()
        elif kind == "friends":
            self._show_friends(evt.get("friends") or [])
            if self.session == "join" and not self.target_checked:
                self.target_checked = True
                f = next((f for f in self.friends if f["id"] == str(self.target[0])), None)
                if f:
                    self.target = (self.target[0], f["name"])
                if f and not self._same_mods(f):
                    self.end("Stopped.")
                    return
                self._reach_host()
            elif not self.session:
                self._drop_agent()      # only needed for the list; Steam thinks the game runs while it's up
        elif kind == "listening" and self.session == "join":
            name = self.target[1] or evt.get("name") or ""
            self.target = (self.target[0], name)
            self._ask_mod("join", address=f"127.0.0.1:{int(evt.get('port') or cs.GUEST_PORT)}", host_name=name)
        elif kind == "stats" and evt.get("mode") == "host":
            links = {"relay": "through Steam", "direct": "direct", "connecting": "connecting…"}
            self.guests.setText("<br>".join(
                f"<span style='color:{T.OK}'>●</span> <span style='color:{T.OSD}'>{escape(p.get('name') or p.get('id', ''))}"
                f"</span> · {escape(links.get(p.get('link'), str(p.get('link'))))}" for p in evt.get("peers") or [])
                or "nobody yet")
        elif kind == "peer":
            joined = evt.get("state") == "joined"
            say(f"{evt.get('name') or 'a guest'} " + ("walked into your store" if joined else f"left ({evt.get('reason')})"))
        elif kind == "invited":
            say(f"invite sent to {evt.get('name')}" if evt.get("ok") else f"Steam didn't send the invite to {evt.get('name')}")
        elif kind == "join_request":
            host = cs.parse_steam_id(evt.get("host"))
            if host:
                self.join_steam(host, evt.get("name") or "")
        elif kind in ("log", "error"):
            say(str(evt.get("message")), logging.WARNING)
        elif kind == "join_failed":
            self.end(None)
            self._set_phase("Couldn't join.", "bad")
            self._problem("COULDN'T JOIN", str(evt.get("message")))
        elif kind in ("fatal", "exited"):
            self._drop_agent()
            self.agent_failed, self.presence_on = True, False
            text = str(evt.get("message") or "The Steam helper closed unexpectedly. Stop, then try again.")
            self.friend_note.setText(text)
            if self.session == "join":
                self.end(None)
                self._set_phase("Couldn't connect through Steam.", "bad")
                self._problem("STEAM", text)
            elif self.session == "host":
                self._problem("STEAM ISN'T CONNECTED", text + "\n\nYour store still opens for players on your own network or "
                                                              "VPN. To let Steam friends in, fix this, then stop and host again.")
        self._sync()

    def _reach_host(self):
        self._set_phase(f"Connecting to {self.target[1] or 'your friend'} through Steam…", "wait")
        self.agent.send("join", host=str(self.target[0]))

    def _show_friends(self, friends):
        self.friends, self.friends_busy = friends, False
        hosting = [f for f in friends if f.get("hosting")]
        self.friend_table.setRowCount(0)
        for i, f in enumerate(hosting):
            it = QTableWidgetItem(f"●  {f.get('name')}")
            it.setData(Qt.ItemDataRole.UserRole, f)
            self.friend_table.insertRow(i)
            self.friend_table.setItem(i, 0, it)
        if len(hosting) == 1:
            self.friend_table.selectRow(0)
        playing = sum(bool(f.get("in_game")) for f in friends) - len(hosting)
        self.friend_note.setText(
            f"updated {time.strftime('%H:%M')}" if hosting else
            f"{playing} friend{'s are' if playing != 1 else ' is'} in the game, but nobody has their store open"
            if playing > 0 else "nobody is hosting right now. ask a friend to press HOST MY STORE, then refresh")
        self.invite_box.clear()
        for f in friends:
            if not f.get("hosting"):
                self.invite_box.addItem(str(f.get("name")), f.get("id"))
        self.invite_box.setPlaceholderText("no friends online")
        self.invite_box.setCurrentIndex(0 if self.invite_box.count() else -1)     # a placeholder keeps it at -1

    def shutdown(self):
        """the editor is closing: let go of Steam before it exits"""
        self.timer.stop()
        if self.session and self.win.layout_g:
            cl.cancel_request(self.win.layout_g)
        agent, self.agent, self.session = self.agent, None, None
        if agent:
            agent.stop(3.0)
