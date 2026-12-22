"""play co-op without the game or steam: py -3.11 tests\\test_coop.py [screenshot folder]"""
import json
import os
import queue
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="coop_test_"))
os.environ["LOCALAPPDATA"] = str(TMP / "AppData" / "Local")
os.environ["USERPROFILE"] = str(TMP)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["RR_COOP_FEED"] = "http://127.0.0.1:9/latest.json"     # nobody there: tests/test_update.py does updates
SAVES = TMP / "AppData/Local/RetroRewind/Saved/SaveGames"
SAVES.mkdir(parents=True)
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import coop_link as cl
import coop_steam as cs
import mod_manager as mm

assert str(mm.LIB_DIR).startswith(str(TMP))
fails = []


def check(name, ok, info=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   {info}" if not ok else ""))
    if not ok:
        fails.append(name)


A, B, C = 76561190000000001, 76561190000000002, 76561190000000003


class Net:
    """steam's P2P, in memory"""
    def __init__(self):
        self.boxes = {i: [] for i in (A, B, C)}


class FakeSteam:
    def __init__(self, net, me, friends=(), hosting=()):
        self.net, self.steam_id, self.name = net, me, f"player{me % 10}"
        self._friends, self._hosting = set(friends), set(hosting)
        self.keys, self.invited, self.sent_sizes, self.callbacks, self.down = {}, [], [], [], False

    def run_frame(self, cb):
        while self.callbacks:
            cb(*self.callbacks.pop(0))

    def friends(self): return [(f, self.friend_name(f), 1, cs.APP_ID if f in self._hosting else 0) for f in self._friends]
    def friend_name(self, f): return f"player{f % 10}"
    def ask_presence(self, f): pass
    def presence(self, f, k): return {"rt_host": "1", "rt_ver": "9.0.0"}.get(k, "") if f in self._hosting else ""
    def set_presence(self, k, v): self.keys[k] = v
    def is_friend(self, f): return f in self._friends
    def invite(self, f, c): self.invited.append((f, c)); return True
    def accept(self, f): pass
    def close_session(self, f): pass
    def link(self, f): return "relay"
    def shutdown(self): self.down = True
    def read(self): return self.net.boxes[self.steam_id].pop(0) if self.net.boxes[self.steam_id] else None
    def send(self, f, d): self.net.boxes[f].append((self.steam_id, d)); self.sent_sizes.append(len(d)); return True


print("ids and addresses")
check("steam id", cs.parse_steam_id(" 76561190000000001 ") == A)
check("profile link", cs.parse_steam_id("https://steamcommunity.com/profiles/76561190000000001/") == A)
check("junk ids refused", not any(cs.parse_steam_id(s) for s in ("", None, "123", "x6561190000000001", "76561190000000001 & calc")))
check("addresses", [cl.clean_address(a) for a in ("1.2.3.4", " pc-2:27015 ")] == ["1.2.3.4", "pc-2:27015"])
for bad in ("", "1.2.3", "1.2.3.4:", "1.2.3.4:99999", "a b", "host;rm", "-x"):
    try:
        cl.clean_address(bad)
        check(f"refuses {bad!r}", False)
    except ValueError:
        check(f"refuses {bad!r}", True)

print("tunnel: game <-> guest helper <-> host helper <-> store")
net, events = Net(), []
store = cs.local_socket()
hs, gs, xs = FakeSteam(net, A, [B]), FakeSteam(net, B, [A]), FakeSteam(net, C, [A])
host = cs.HostTunnel(hs, lambda e, **k: events.append((e, k)), store.getsockname()[1])
guest = cs.GuestTunnel(gs, A, 0)
game = cs.local_socket()


def pump(n=5):
    for _ in range(n):
        guest.pump(); host.pump(); time.sleep(0.002)


payloads = [b"hello", os.urandom(1200), os.urandom(1201), os.urandom(9000)]
for p in payloads:
    game.sendto(p, ("127.0.0.1", guest.port))
pump()
got = list(cs._drain(store))
check("store gets every packet intact, in order", [d for d, _ in got] == payloads)
store.sendto(b"welcome", got[0][1])
pump()
check("the reply reaches the game", [d for d, _ in cs._drain(game)] == [b"welcome"])
check("host told a friend joined", events and events[0][0] == "peer" and events[0][1]["state"] == "joined")
xs.send(A, b"let me in")
pump()
check("a stranger is refused, and never reaches the store",
      not list(cs._drain(store)) and len(host.peers) == 1 and any("refused" in str(e) for e in events))
spoof = cs.local_socket()
spoof.sendto(b"fake", ("127.0.0.1", host.peers[B].sock.getsockname()[1]))
pump()
check("another program can't speak as the store", not list(cs._drain(game)))
host.max_guests = 1
hs._friends.add(C)
xs.send(A, b"me too")
pump()
check("no more guests than the limit", len(host.peers) == 1)
host.peers[B].last_in = host.peers[B].last_out = time.monotonic() - 60
host.pump()
check("a silent guest is dropped", not host.peers and events[-1][1]["state"] == "left")
try:
    cs.local_socket(guest.port, exclusive=True)
    check("a busy port is noticed", False)
except OSError:
    check("a busy port is noticed", True)
for s in (store, game, spoof):
    s.close()
guest.close()

print("helper process logic")


def run_agent(steam, commands):
    out, q = [], queue.Queue()
    a = cs.Agent(lambda: steam, iter(q.get, None), lambda line: out.append(json.loads(line)))
    import threading
    t = threading.Thread(target=a.run)
    t.start()
    for c in commands:
        if callable(c):
            c()
        else:
            q.put(json.dumps(c))
        time.sleep(0.08)
    q.put(None)         # the editor went away
    t.join(5)
    return a, out, not t.is_alive()


st = FakeSteam(Net(), A, [B, C], hosting=[B])
_, out, ended = run_agent(st, [{"cmd": "friends"}, lambda: st.callbacks.append((cs.CB_RICH_PRESENCE, B.to_bytes(8, "little"))),
                               {"cmd": "host", "port": 1}, {"cmd": "presence", "on": True, "mods": {"rt_ver": "9.0.0", "rt_cnames": "x" * 300}},
                               {"cmd": "invite", "friend": str(C)}])
evts = [e["evt"] for e in out]
fr = next((e for e in out if e["evt"] == "friends"), {"friends": []})["friends"]
check("says who we are", out[0] == {"evt": "ready", "id": str(A), "name": "player1"})
check("friends list shows who hosts", [(f["id"], f["hosting"]) for f in fr] == [(str(B), True), (str(C), False)], fr)
check("invite carries our id", st.invited == [(C, f"+rt_join {A}")])
check("stats every second while hosting", "stats" in evts)
check("ends, clears presence and lets go of Steam when the editor goes away",
      ended and st.down and st.keys["rt_host"] == "" and st.keys["connect"] == "")
st = FakeSteam(Net(), A, [B])
_, out, _ = run_agent(st, [{"cmd": "join", "host": str(A)}, {"cmd": "join", "host": "nope"},
                           lambda: st.callbacks.append((cs.CB_JOIN_REQUESTED, B.to_bytes(8, "little") + f"+rt_join {B}".encode() + b"\0" * 50)),
                           lambda: st.callbacks.append((cs.CB_P2P_FAIL, B.to_bytes(8, "little") + b"\x02"))])
check("can't join yourself or junk", [e["evt"] for e in out].count("join_failed") == 2)
check("Steam's Join Game is passed on", any(e["evt"] == "join_request" and e["host"] == str(B) for e in out))
check("connection trouble is explained", any(e["evt"] == "error" and "don't own" in e["message"] for e in out))


def no_steam():
    raise cs.SteamError("Steam isn't running.")


out = []
code = cs.Agent(no_steam, iter(()), lambda l: out.append(json.loads(l))).run()
check("no Steam = a clear message", code == 2 and out == [{"evt": "fatal", "message": "Steam isn't running."}])
p_events = queue.Queue()
proc = cs.AgentProcess(str(TMP / "missing.dll"), p_events.put)
first, last = p_events.get(timeout=20), p_events.get(timeout=20)
check("real helper process: starts, reports, exits", first["evt"] == "fatal" and "Verify integrity" in first["message"]
      and last["evt"] == "exited" and proc.proc.wait(10) == 2, first)

print("installing the mod")
GAME = TMP / "game"
W = GAME / "RetroRewind/Binaries/Win64"
(W / "ue4ss/Mods").mkdir(parents=True)
(GAME / "RetroRewind/Content/Paks").mkdir(parents=True)
(W / "RetroRewind-Win64-Shipping.exe").write_bytes(b"MZ")
(W / "ue4ss/Mods/mods.txt").write_text("BPModLoaderMod : 1\nKeybinds : 1\n")


def fake_mod(name):
    (W / "ue4ss/Mods" / name / "Scripts").mkdir(parents=True)
    (W / "ue4ss/Mods" / name / "Scripts/main.lua").write_text("-- test")
    (W / "ue4ss/Mods" / name / "enabled.txt").touch()


check("no UE4SS is noticed", "UE4SS" in cl.setup_state(mm.game_layout(GAME)).todo()[0])
(W / "ue4ss/UE4SS.dll").write_bytes(b"MZ")
fake_mod("RRCoop")
fake_mod("RRLights")
lay = mm.game_layout(GAME)
s = cl.setup_state(lay)
check("missing mod and the old RR_COOP are noticed", not s.ready and s.old_mods == ("RRCoop",) and len(s.todo()) == 2, s.todo())
cl.set_up(lay)
M = W / "ue4ss/Mods"
cfg = M / cl.MOD_NAME / "Scripts/config.lua"
check("installed and on", cl.setup_state(lay).ready and (M / cl.MOD_NAME / "native/RewindNative.dll").exists())
check("old RR_COOP off, other mods left alone", not (M / "RRCoop/enabled.txt").exists() and (M / "RRCoop/Scripts/main.lua").exists()
      and (M / "RRLights/enabled.txt").exists())
cfg.write_bytes(cfg.read_bytes() + b"\n-- mine\n")
check("PLAY SOLO switches it off", cl.switch_off(lay) and not (M / cl.MOD_NAME).exists() and not cl.switch_off(lay))
cl.set_up(lay)
check("back on with the player's settings", cl.setup_state(lay).ready and cfg.read_bytes().endswith(b"-- mine\n"))
mj = M / cl.MOD_NAME / "mod.json"
mj.write_text(mj.read_text().replace(cl.bundled_version(), "8.0.0"))
check("an older mod is noticed", "8.0.0" in cl.setup_state(lay).todo()[0])
cl.set_up(lay)
check("updated, settings kept", cl.setup_state(lay).ready and cfg.read_bytes().endswith(b"-- mine\n"))
mm.uninstall(cl._entry(lay), lay)
shutil.copytree(cl.bundled_dir(), M / cl.MOD_NAME)
cl.set_up(lay)
check("a copy put there by hand is switched on", cl.setup_state(lay).ready)
check("... and PLAY SOLO can switch that off too", cl.switch_off(lay) and not cl.setup_state(lay).enabled)
cl.set_up(lay)
check("... and on again", cl.setup_state(lay).ready)

print("requests, status, mods compared")
cl.request(lay, "host", slot="Player_Save3")
d = json.loads((W / "RewindTogether.launch.json").read_text("utf-8"))
check("host request", d["action"] == "host" and d["slot"] == "Player_Save3" and abs(d["written"] - time.time()) < 5)
cl.request(lay, "join", address="127.0.0.1:27016", host_name='Zoë "x"\n\\')
raw = (W / "RewindTogether.launch.json").read_bytes()
check("names stay readable, control characters go", "Zoë".encode() in raw and json.loads(raw)["host_name"] == 'Zoë "x"\\')
check("pending until the mod takes it", cl.request_pending(lay))
cl.cancel_request(lay)
check("cancelled", not cl.request_pending(lay))
SF = W / "RewindTogether.status.json"


def status(**kw):
    SF.write_text(json.dumps({"version": "9.0.0", "mode": "Standalone", "in_store": False, "players": 1, "last_error": "",
                              "updated": int(time.time()), **kw}), encoding="utf-8")


check("no status = not running", cl.read_status(lay) is None)
status(mode="ListenServer")
check("hosting", cl.read_status(lay).hosting)
status(updated=int(time.time()) - 60)
check("old status ignored", cl.read_status(lay) is None)
SF.write_text('{"mode":')
check("half-written status ignored", cl.read_status(lay) is None)
SF.unlink()
fp = cl.fingerprint(lay)
check("our script mods are listed, the co-op mod isn't", fp["rt_snames"] == "RRLights" and fp["rt_ver"] == cl.bundled_version(), fp)
check("same mods = no question", cl.differences(fp, dict(fp), "Sam") == [])
check("different paks and version are explained", len(cl.differences(fp, {**fp, "rt_ver": "8", "rt_cmods": "1:x", "rt_cnames": "BigTV"}, "Sam")) == 2)
check("a join is handed over once", (cl.hand_over_join(B), cl.take_join(), cl.take_join())[1:] == (B, None))

print("the window")
(SAVES / "Player_Save2.sav").write_bytes(b"GVAS" + b"\0" * 64)
from PySide6.QtWidgets import QApplication
from types import SimpleNamespace
import save_editor as se
from ui import theme as T, coop_window as cw
from ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(T.stylesheet())
running = [False]
launched, agents, boxes = [], [], []
se.is_game_running = lambda *_a: running[0]
se.find_game_install = lambda: GAME
MainWindow._launch_game = lambda self: launched.append(1)
cw.NeonDialog.error = classmethod(lambda cls, p, t, m: boxes.append((t, m)))
cw.NeonDialog.ask = classmethod(lambda cls, p, t, b, bt, *a, **k: boxes.append((t, b)) or bt[0][0])


class FakeAgent:
    def __init__(self, dll, on_event):
        self.sent, self.stopped, self.on_event = [], False, on_event
        agents.append(self)
    def send(self, cmd, **kw): self.sent.append((cmd, kw))
    def stop(self, wait=4): self.stopped = True


cw.cs.AgentProcess = FakeAgent


def spin(s=0.6, until=None):
    end = time.time() + (10 if until else s)
    while time.time() < end and not (until and until()):
        app.processEvents()
        time.sleep(0.01)


def game_runs(on):
    running[0] = on
    win._set_game_running(on)


win = MainWindow(SimpleNamespace(saves_dir=str(SAVES), no_boot=True, join=None))
win.start()
spin(until=lambda: win.layout_g is not None and not win.reading)
spin()
co = win.coop
check("two buttons", win.play_btn.text() == "▶ PLAY SOLO" and win.coop_btn.text() == "☺ PLAY CO-OP")
win.coop_btn.click()
spin(0.2)
check("the co-op window opens on the save that exists", co.isVisible() and co.slot_box.currentData() == "Player_Save2")
shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None


def shot(name, w):
    if shots:
        w.grab().save(str(shots / f"{name}.png"))


shot("main", win); shot("coop_idle", co)
co.host_btn.click()
spin(until=lambda: co.session)
check("HOST asks the mod for that save, then starts the game",
      json.loads((W / "RewindTogether.launch.json").read_text())["slot"] == "Player_Save2" and launched == [1])
check("the save is backed up first", len(list(SAVES.glob("Player_Save2_preCoopHost_*.sav"))) == 1)
check("Steam waits for the game", not agents)
game_runs(True); co._tick()
check("then the helper starts", len(agents) == 1)
ag = agents[0]
ag.on_event({"evt": "ready", "id": str(A), "name": "me"}); spin(0.1)
check("tunnel up, not advertised yet", ("host", {}) in ag.sent and not co.presence_on)
status(mode="ListenServer"); co._tick()
check("advertised once the store is open", co.presence_on and "Friends can join" in co.phase.text())
ag.on_event({"evt": "friends", "friends": [{"id": str(B), "name": "Sam", "in_game": False, "hosting": False}]})
ag.on_event({"evt": "stats", "mode": "host", "peers": [{"id": str(C), "name": "Al<b>ex", "link": "relay", "in": 1, "out": 1}]})
spin(0.1)
check("guests shown, names can't inject markup", "Al&lt;b&gt;ex" in co.guests.text())
co.invite_btn.click()
check("invite", ("invite", {"friend": str(B)}) in ag.sent)
shot("coop_hosting", co)
game_runs(False)
spin(0.2)
check("closing the game ends it", co.session is None and ag.stopped and not cl.request_pending(lay))
SF.unlink()

co.refresh_btn.click()
ag = agents[-1]
ag.on_event({"evt": "ready", "id": str(A), "name": "me"})
ag.on_event({"evt": "friends", "friends": [{"id": str(B), "name": "Sam", "in_game": True, "hosting": True, "mods": {**fp, "rt_ver": "8.1"}}]})
spin(0.3)
check("refresh lists the host and lets go of Steam", co.friend_table.rowCount() == 1 and ag.stopped and co.agent is None)
shot("coop_friends", co)
boxes.clear(); launched.clear()
co.join_btn.click()
spin(until=lambda: co.session)
check("different versions are asked about before joining", boxes and "DIFFERENT" in boxes[0][0] and co.session == "join" and launched == [1])
game_runs(True); co._tick()
ag = agents[-1]
ag.on_event({"evt": "ready", "id": str(A), "name": "me"}); spin(0.1)
check("connects to that friend", ("join", {"host": str(B)}) in ag.sent)
ag.on_event({"evt": "listening", "port": 27016, "name": "Sam"}); spin(0.1)
check("then tells the game to join", json.loads((W / "RewindTogether.launch.json").read_text())["address"] == "127.0.0.1:27016")
status(mode="Client"); co._tick()
check("shows we're in", "Sam's store" in co.phase.text())
status(); co._tick(); spin(0.2)
check("leaving ends it", co.session is None and ag.stopped)
game_runs(False)

launched.clear()
cl.hand_over_join(B); win._watch_game()
spin(until=lambda: co.session)
check("a Steam invite starts a join", co.session == "join" and co.target[0] == B and launched == [1])
agents.clear(); game_runs(True); co._tick()
boxes.clear(); agents[-1].on_event({"evt": "fatal", "message": "Steam isn't running."}); spin(0.2)
check("no Steam: says so and stops", co.session is None and boxes and "Steam isn't running" in boxes[0][1])
co.join_edit.setText("1.2.3"); boxes.clear(); co.typed_btn.click()
check("a half address is refused", boxes and co.session is None)
co.join_edit.setText("192.168.1.20"); co.typed_btn.click(); spin(until=lambda: co.session)
check("joining by address needs no Steam", co.session == "direct" and agents[-1:] != [] and len(agents) == 1)
co.host_btn.click()
check("STOP", co.session is None)
game_runs(False)
launched.clear(); win.play_btn.click()
spin(until=lambda: launched)
check("PLAY SOLO starts without the co-op mod", launched == [1] and not cl.setup_state(lay).enabled)
spin(1.5)
game_runs(True)
co.host_btn.click(); spin(0.2)
check("HOST with a plain game running: asks to close it", "CLOSE THE GAME" in boxes[-1][0] and co.session is None)
game_runs(False)
spin(1.5)
win.close()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else 'FAILED: ' + '; '.join(fails)}")
sys.exit(1 if fails else 0)
