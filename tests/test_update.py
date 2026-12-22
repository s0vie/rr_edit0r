"""co-op mod updates without the site, game or steam: py -3.11 tests\\test_update.py [shots]"""
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="coop_upd_"))
os.environ["LOCALAPPDATA"] = str(TMP / "AppData" / "Local")
os.environ["USERPROFILE"] = str(TMP)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
SAVES = TMP / "AppData/Local/RetroRewind/Saved/SaveGames"
SAVES.mkdir(parents=True)
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

site: dict[str, object] = {}        # path -> bytes, or ("redirect", url)
asked: list[str] = []


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        asked.append(self.path)
        r = site.get(self.path)
        if isinstance(r, tuple):
            self.send_response(302)
            self.send_header("Location", r[1])
            self.end_headers()
            return
        self.send_response(200 if r is not None else 404)
        self.send_header("Content-Length", str(len(r or b"")))
        self.end_headers()
        self.wfile.write(r or b"")

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}/c/"
os.environ["RR_COOP_FEED"] = BASE + "latest.json"

import coop_link as cl
import coop_update as cu
import mod_manager as mm

assert str(cu.DIR).startswith(str(TMP))
fails = []


def check(name, ok, info=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   {info}" if not ok else ""))
    if not ok:
        fails.append(name)


# ----- signing (tests only) -----

def enc(p):
    z = pow(p[2], cu.P - 2, cu.P)
    return (p[1] * z % cu.P | (p[0] * z % cu.P & 1) << 255).to_bytes(32, "little")


def keys(seed):
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little") & ((1 << 254) - 8) | (1 << 254)
    return a, h[32:], enc(cu._mul(a, cu.BASE))


def sign(seed, msg):
    a, prefix, pub = keys(seed)
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % cu.L
    rr = enc(cu._mul(r, cu.BASE))
    return rr + ((r + int.from_bytes(hashlib.sha512(rr + pub + msg).digest(), "little") * a) % cu.L).to_bytes(32, "little")


print("signatures (RFC 8032's own examples)")
VECTORS = (
    ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
    ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
     "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"))
for i, (pub, msg, sig) in enumerate(VECTORS):
    pub, msg, sig = bytes.fromhex(pub), bytes.fromhex(msg), bytes.fromhex(sig)
    s2 = (int.from_bytes(sig[32:], "little") + cu.L).to_bytes(32, "little")
    check(f"example {i + 1} passes, and changed ones don't", cu.verify(pub, msg, sig) and not cu.verify(pub, msg + b"x", sig)
          and not cu.verify(pub, msg, sig[:-1] + bytes([sig[-1] ^ 1])) and not cu.verify(pub, msg, sig[:32] + s2)
          and not cu.verify(VECTORS[i - 1][0] and bytes.fromhex(VECTORS[i - 1][0]), msg, sig))
check("the editor's real key is a usable one", cu._point(bytes.fromhex(cu.PUBLIC_KEY)) is not None)

SEED, OTHER = b"\x01" * 32, b"\x02" * 32
cu.PUBLIC_KEY = keys(SEED)[2].hex()
SHIPPED = cl._version_of(cl.shipped_dir())
warnings = []
cu.warn = lambda tag, msg: warnings.append(msg)


def entry(name):
    """a fixed date, so the same version zips to the same bytes (and the same folder)"""
    i = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    i.compress_type = zipfile.ZIP_DEFLATED
    i.external_attr = (0o40775 << 16 | 0x10) if name.endswith("/") else 0o600 << 16
    return i


def mod_zip(version, extra=None, leave_out=(), inside=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in cl.shipped_dir().rglob("*"):
            if p.is_file() and p.name != "mod.json":
                z.write(p, "RewindTogether/" + p.relative_to(cl.shipped_dir()).as_posix())
        z.writestr(entry("RewindTogether/mod.json"), json.dumps({"id": "x", "version": inside or version}))
        for n in ("LICENSE.txt", "CREDITS.md"):
            if n not in leave_out:
                z.write(cl.shipped_dir().parent / n, n)
        for n, d in (extra or {}).items():
            z.writestr(entry(n), d)
    return buf.getvalue()


serial = 100


def release(version, data=None, seed=SEED, editor=None, pulled=(), serial_=None, min_editor="2.5.1", patch=None, notes="Fixes things."):
    """put a version on the site"""
    global serial
    serial += 1
    data = mod_zip(version) if data is None else data
    d = {"format": 1, "serial": serial_ or serial, "pulled": list(pulled), "editor": editor or {},
         "mod": {"version": version, "file": f"m-{version}.zip", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                 "notes": notes, "min_editor": min_editor}}
    if patch:
        patch(d)
    payload = json.dumps(d)
    site[f"/c/m-{version}.zip"] = data
    site["/c/latest.json"] = json.dumps({"payload": payload, "sig": sign(seed, payload.encode()).hex()}).encode()


def ask(restart=False):
    """check now, whatever was asked before. restart = as if the editor just started"""
    cu._next = 0.0
    warnings.clear()
    if restart:
        cu._feed, cu._loaded = None, False
    return cl.check_updates()


print("which version")
check("9.0.10 is newer than 9.0.9", cu.vkey("9.0.10") > cu.vkey("9.0.9") and cu.vkey("2.5") == cu.vkey("2.5.0") < cu.vkey("2.5.1"))
check("nothing on the site yet: the mod in the editor is used", ask() is None and warnings and cl.bundled_dir() == cl.shipped_dir())
release(SHIPPED)
asked.clear()
check("the same version isn't downloaded", ask() is None and asked == ["/c/latest.json"] and cl.bundled_version() == SHIPPED)
asked.clear()
check("asking twice in a row asks the site once", cl.check_updates() is None and not asked)
release("8.0.0")
check("an older one isn't used", ask() is None and cl.bundled_version() == SHIPPED)

print("refused, and the mod here keeps working")


def refused(name, why, **kw):
    release(**{"version": "99.0.0", **kw})
    got = ask()
    check(name, got is None and cl.bundled_version() == SHIPPED and any(why in w for w in warnings)
          and not [d for d in cu.DIR.glob("*") if d.name.startswith((".new", "99"))], (got, warnings))


refused("signed with another key", "isn't signed", seed=OTHER)
release("99.0.0")
doc = json.loads(site["/c/latest.json"])
site["/c/latest.json"] = json.dumps({**doc, "payload": doc["payload"].replace("Fixes", "Breaks")}).encode()
check("changed after signing", ask() is None and "isn't signed" in warnings[0])
for junk in (b"", b"<html>404</html>", b"[]", b'{"payload": 5, "sig": "00"}', b'{"payload": "{}", "sig": "zz"}', b"\xff\xfe", b"[" * 60000):
    site["/c/latest.json"] = junk
    check(f"junk: {junk[:24]!r}", ask() is None and len(warnings) == 1 and cl.bundled_version() == SHIPPED)
site["/c/latest.json"] = b" " * (cu.MAX_FEED + 1)
check("a giant update file", ask() is None and "bigger" in warnings[0])
refused("another format", "newer editor", patch=lambda d: d.update(format=2))
refused("a path as the file name", "newer editor", patch=lambda d: d["mod"].update(file="../x.zip"))
refused("another site as the file name", "newer editor", patch=lambda d: d["mod"].update(file="http://evil.example/x.zip"))
refused("a download page that isn't https", "newer editor", editor={"version": "9.9", "url": "file:///c:/x.exe"})
refused("a replay of an old update file", "older than", serial_=5)
refused("a zip that was swapped", "checksum", patch=lambda d: d["mod"].update(sha256="0" * 64))
refused("a zip that's longer than it says", "bigger", patch=lambda d: d["mod"].update(size=1000))
refused("a zip that isn't one", "", data=b"not a zip at all")
refused("a zip that writes outside its folder", "unsafe path", data=mod_zip("99.0.0", {"../../evil.txt": "x"}))
check("... and nothing was written there", not list(TMP.rglob("evil.txt")))
refused("a zip with another version inside", "isn't the co-op mod", data=mod_zip("99.0.0", inside="98.0.0"))
refused("a zip without the license", "isn't the co-op mod", data=mod_zip("99.0.0", leave_out=("LICENSE.txt",)))
release("99.0.0")
site["/c/m-99.0.0.zip"] = ("redirect", "http://example.invalid/x.zip")
check("sent on to a site without https", ask() is None and cl.bundled_version() == SHIPPED, warnings)
release("99.0.0", min_editor="3.0")
check("a mod that needs a newer editor waits for it", ask() is None and cl.bundled_version() == SHIPPED and not warnings)

print("an update")
release("99.0.1")
check("a newer one is downloaded and used", ask() == "99.0.1" and cl.bundled_version() == "99.0.1" and cu.notes() == "Fixes things.", warnings)
check("its license is next to it", (cl.bundled_dir().parent / "LICENSE.txt").is_file())
asked.clear()
check("and downloaded once", ask() is None and asked == ["/c/latest.json"])
site_was, site_now = dict(site), site.clear()
check("offline after a restart: still used", ask(restart=True) is None and cl.bundled_version() == "99.0.1" and warnings)
site.update(site_was)
raw = (cu.DIR / "latest.json").read_bytes()
(cu.DIR / "latest.json").write_bytes(raw.replace(b"99.0.1", b"99.9.9"))
cu._feed, cu._loaded = None, False
check("the saved update file was changed: ignored", cl.bundled_version() == SHIPPED)
check("... and repaired by the next check", ask() is None and cl.bundled_version() == "99.0.1", warnings)
(cl.bundled_dir() / "mod.json").unlink()
check("a damaged copy isn't used, and is fetched again", cl.bundled_version() == SHIPPED and ask() == "99.0.1" and cl.bundled_version() == "99.0.1")
release("99.0.2"); ask()
release("99.0.3"); ask()
check("only the last two are kept", sorted(d.name[:6] for d in cu.DIR.iterdir() if d.is_dir()) == ["99.0.2", "99.0.3"])

print("taking one back")
release("99.0.2", pulled=["99.0.3"])
check("the site goes back a version: so does the editor", ask() is None and cl.bundled_version() == "99.0.2", warnings)
release("8.0.0", pulled=[SHIPPED])
check("even from the one inside the editor", ask() == "8.0.0" and cl.bundled_version() == "8.0.0")
release(SHIPPED)
ask()
check("and forward again", cl.bundled_version() == SHIPPED)

print("the window")
GAME = TMP / "game"
W = GAME / "RetroRewind/Binaries/Win64"
(W / "ue4ss/Mods").mkdir(parents=True)
(GAME / "RetroRewind/Content/Paks").mkdir(parents=True)
(W / "RetroRewind-Win64-Shipping.exe").write_bytes(b"MZ")
(W / "ue4ss/UE4SS.dll").write_bytes(b"MZ")
(W / "ue4ss/Mods/mods.txt").write_text("Keybinds : 1\n")
(SAVES / "Player_Save2.sav").write_bytes(b"GVAS" + b"\0" * 64)
lay = mm.game_layout(GAME)
cl.set_up(lay)
cfg = W / "ue4ss/Mods/RewindTogether/Scripts/config.lua"
cfg.write_bytes(cfg.read_bytes() + b"\n-- mine\n")

from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
import save_editor as se
from ui import theme as T, coop_window as cw
from ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(T.stylesheet())
running, launched, boxes, opened = [False], [], [], []
se.is_game_running = lambda *_a: running[0]
se.find_game_install = lambda: GAME
MainWindow._launch_game = lambda self: launched.append(cl._version_of(W / "ue4ss/Mods/RewindTogether"))
cw.NeonDialog.error = classmethod(lambda cls, p, t, m: boxes.append((t, m)))
cw.QDesktopServices.openUrl = lambda u: opened.append(u.toString())


def spin(until=None, s=0.3):
    end = time.time() + (15 if until else s)
    while time.time() < end and not (until and until()):
        app.processEvents()
        time.sleep(0.01)


win = MainWindow(SimpleNamespace(saves_dir=str(SAVES), no_boot=True, join=None))
win.start()
spin(lambda: win.layout_g is not None and not win.reading)
spin()
co = win.coop
asked.clear()
check("starting the editor asks nobody anything", not asked)
release("99.1.0", notes="Friends can wave.", editor={"version": "9.9", "url": "https://s0vie.online/x", "notes": "<b>New</b> tab."})
cu._next = 0.0
win.coop_btn.click()
check("the window opens without waiting for the site", co.isVisible())
spin(lambda: not co.checking)
check("it says what's new", "99.1.0" in co.phase.text() and "wave" in co.phase.text(), co.phase.text())
check("HOST will install it", f"{SHIPPED} → 99.1.0" in co.setup_text.text(), co.setup_text.text())
check("a new editor is announced, as plain text", co.editor_btn.isVisible() and "v9.9 is out" in co.editor_text.text()
      and co.editor_text.textFormat() == cw.Qt.TextFormat.PlainText)
if len(sys.argv) > 1:
    spin()
    co.grab().save(str(Path(sys.argv[1]) / "coop_update.png"))
co._get_editor()
check("GET IT opens the page", opened == ["https://s0vie.online/x"])
running[0] = True
co.host_btn.click(); spin()
check("a running game has to be closed first, and it says why", boxes and "99.1.0 is ready" in boxes[-1][1] and not co.session, boxes)
running[0] = False
win._set_game_running(False)
co.host_btn.click()
spin(lambda: co.session)
check("HOST puts it in before the game starts", launched == ["99.1.0"], launched)
check("the player's settings are kept", cfg.read_bytes().endswith(b"-- mine\n"))
co.end(None)
release("99.2.0"); cu._next = 0.0; launched.clear()
co.host_btn.click()
spin(lambda: co.session)
check("one that came out since the window opened goes in too", launched == ["99.2.0"], launched)
co.end(None)
site.clear(); cu._next = 0.0; launched.clear()
co.host_btn.click()
spin(lambda: co.session)
check("site down: HOST works with the mod that's here", launched == ["99.2.0"] and len(boxes) == 1, (launched, boxes))
co.end(None)
win.close()
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'ALL PASS' if not fails else 'FAILED: ' + '; '.join(fails)}")
sys.exit(1 if fails else 0)
