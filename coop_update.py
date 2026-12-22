"""co-op mod updates: an ed25519-signed feed on s0vie.online (made by rr_coop's make_update.py)"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import mod_manager as mm
from save_editor import EDITOR_VERSION, info, warn

FEED = os.environ.get("RR_COOP_FEED") or "https://s0vie.online/code/rrcoop/latest.json"   # the variable is for tests
PUBLIC_KEY = "127d6d582952f23ca34fac8661d5080a95c458062719d3c33f28fb7c9df08fc2"
MOD_NAME = "RewindTogether"
DIR = mm.LIB_DIR.parent / "coop_updates"
MAX_FEED = 64 * 1024
MAX_ZIP = 30 * 1024 * 1024
FRESH_S = 600           # a good answer is good for this long
RETRY_S = 60            # after a failed one, don't make HOST wait for the site again right away


class UpdateError(Exception):
    pass


# ----- ed25519 (rfc 8032), verify only -----

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P


def _recover_x(y: int, sign: int) -> int | None:
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * pow(2, (P - 1) // 4, P) % P
    if (x * x - x2) % P:
        return None
    return P - x if x & 1 != sign else x


BY = 4 * pow(5, P - 2, P) % P
BX = _recover_x(BY, 0)
BASE = (BX, BY, 1, BX * BY % P)


def _add(a, b):
    A, B = (a[1] - a[0]) * (b[1] - b[0]) % P, (a[1] + a[0]) * (b[1] + b[0]) % P
    C, E = 2 * a[3] * b[3] * D % P, 2 * a[2] * b[2] % P
    e, f, g, h = B - A, E - C, E + C, B + A
    return e * f % P, g * h % P, f * g % P, e * h % P


def _mul(k: int, p):
    q = (0, 1, 1, 0)
    while k:
        if k & 1:
            q = _add(q, p)
        p = _add(p, p)
        k >>= 1
    return q


def _point(raw: bytes):
    y = int.from_bytes(raw, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


def verify(public: bytes, message: bytes, sig: bytes) -> bool:
    if len(public) != 32 or len(sig) != 64:
        return False
    a, r, s = _point(public), _point(sig[:32]), int.from_bytes(sig[32:], "little")
    if a is None or r is None or s >= L:
        return False
    h = int.from_bytes(hashlib.sha512(sig[:32] + public + message).digest(), "little") % L
    left, right = _mul(s, BASE), _add(r, _mul(h, a))
    return not ((left[0] * right[2] - right[0] * left[2]) % P or (left[1] * right[2] - right[1] * left[2]) % P)


# ----- the feed -----

def vkey(version) -> tuple[int, ...]:
    """'9.0.10' -> (9, 0, 10), for comparing"""
    n = [int(x) for x in re.findall(r"\d+", str(version or ""))[:4]]
    return tuple(n + [0] * (4 - len(n)))


def _is_version(v) -> bool:
    return isinstance(v, str) and re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", v) is not None


def _is_https(url) -> bool:
    """https only; plain http just for a test server on this PC"""
    try:
        u = urllib.parse.urlsplit(url)
    except (ValueError, TypeError, AttributeError):
        return False
    return u.scheme == "https" or (u.scheme == "http" and u.hostname == "127.0.0.1")


def read_feed(raw: bytes) -> dict:
    """the payload, if it's really ours and makes sense. Raises UpdateError"""
    try:
        doc = json.loads(raw.decode("utf-8"))
        payload, sig = doc["payload"].encode("utf-8"), bytes.fromhex(doc["sig"])
    except (ValueError, KeyError, TypeError, AttributeError):
        raise UpdateError("the update file isn't readable") from None
    if not verify(bytes.fromhex(PUBLIC_KEY), payload, sig):
        raise UpdateError("the update file isn't signed by s0vie, so it was ignored")
    try:
        d = json.loads(payload)
        mod, ed = d["mod"], d.get("editor") or {}
        ok = (d["format"] == 1 and type(d["serial"]) is int
              and _is_version(mod["version"]) and _is_version(mod["min_editor"])
              and re.fullmatch(r"[A-Za-z0-9._-]{1,100}\.zip", mod["file"])
              and type(mod["size"]) is int and 0 < mod["size"] <= MAX_ZIP
              and re.fullmatch(r"[0-9a-f]{64}", mod["sha256"])
              and all(_is_version(v) for v in d.get("pulled") or [])
              and (not ed or (_is_version(ed["version"]) and _is_https(ed["url"]))))
    except (ValueError, KeyError, TypeError, AttributeError):
        ok = False
    if not ok:
        raise UpdateError("the update file is for a newer editor, or incomplete")
    return d


def _get(url: str, limit: int, timeout: float) -> bytes:
    if not _is_https(url):
        raise UpdateError("updates only come over https")
    req = urllib.request.Request(url, headers={"User-Agent": f"RetroReEdit0r/{EDITOR_VERSION}", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if not _is_https(r.geturl()):
            raise UpdateError("updates only come over https")
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("the download is bigger than it should be")
    return data


# ----- what's here -----

_lock = threading.Lock()        # one check at a time: the window's and HOST's may overlap
_feed: dict | None = None       # the last one that verified, from disk or the site
_loaded = False
_next = 0.0                     # monotonic time before which asking the site again is pointless


def _load():
    global _feed, _loaded
    if not _loaded:
        _loaded = True
        try:
            _feed = read_feed((DIR / "latest.json").read_bytes())
        except OSError:
            pass
        except UpdateError as e:
            warn("COOP", f"the saved update file was ignored: {e}")
    return _feed


def _folder(mod: dict) -> Path:
    return DIR / f"{mod['version']}-{mod['sha256'][:12]}"


def _wanted(feed: dict | None, shipped: str) -> dict | None:
    """the feed's mod, if it should be used instead of the one inside this editor"""
    if not feed:
        return None
    mod = feed["mod"]
    if vkey(mod["min_editor"]) > vkey(EDITOR_VERSION) or mod["version"] == shipped:
        return None
    if vkey(mod["version"]) > vkey(shipped) or shipped in (feed.get("pulled") or []):
        return mod
    return None


def active_dir(shipped: str) -> Path | None:
    """the downloaded mod to install, None = the one inside the editor"""
    mod = _wanted(_load(), shipped)
    if mod:
        folder = _folder(mod) / MOD_NAME
        if (folder / "mod.json").is_file() and (folder / "Scripts" / "main.lua").is_file():
            return folder
    return None


def notes() -> str:
    feed = _load()
    return str(feed["mod"].get("notes") or "")[:300] if feed else ""


def new_editor() -> dict | None:
    """{"version", "url", "notes"} when there's a newer editor than this one"""
    ed = (_load() or {}).get("editor")
    return ed if ed and vkey(ed["version"]) > vkey(EDITOR_VERSION) else None


def _unpack(mod: dict, data: bytes):
    if len(data) != mod["size"] or hashlib.sha256(data).hexdigest() != mod["sha256"]:
        raise UpdateError("the download doesn't match its checksum")
    tmp = DIR / f".new-{uuid.uuid4().hex[:8]}"
    try:
        (tmp / "x").mkdir(parents=True)
        (tmp / mod["file"]).write_bytes(data)
        mm._safe_extract(tmp / mod["file"], tmp / "x")
        try:
            inside = json.loads((tmp / "x" / MOD_NAME / "mod.json").read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError, TypeError):
            inside = None
        if inside != mod["version"] or not (tmp / "x" / "LICENSE.txt").is_file() or not (tmp / "x" / "CREDITS.md").is_file():
            raise UpdateError("the download isn't the co-op mod it says it is")
        target = _folder(mod)
        if target.exists():
            shutil.rmtree(target)           # only here when it was incomplete
        os.replace(tmp / "x", target)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check(shipped: str) -> str | None:
    """fetch a newer mod from the site -> its version. blocks, never the gui thread. offline = fine"""
    global _feed, _next
    with _lock:
        if time.monotonic() < _next:
            return None
        _next = time.monotonic() + RETRY_S
        old = _load()
        try:
            raw = _get(FEED, MAX_FEED, 6)
            feed = read_feed(raw)
            if old and feed["serial"] < old["serial"]:
                raise UpdateError("the update file is older than the one already seen")
            mod, got = _wanted(feed, shipped), None
            if mod and not (_folder(mod) / MOD_NAME / "mod.json").is_file():
                info("COOP", f"downloading co-op mod {mod['version']} ({mod['size'] / 1048576:.1f} MB)")
                _unpack(mod, _get(urllib.parse.urljoin(FEED, mod["file"]), mod["size"], 20))
                got = mod["version"]
                info("COOP", f"co-op mod {got} downloaded, signature and checksum OK")
            DIR.mkdir(parents=True, exist_ok=True)
            tmp = DIR / "latest.json.tmp"
            tmp.write_bytes(raw)
            os.replace(tmp, DIR / "latest.json")
        except (OSError, ValueError, UpdateError, mm.ModError) as e:   # URLError / HTTPError / timeouts are OSErrors
            warn("COOP", f"couldn't check for a newer co-op mod: {e}")
            return None
        except Exception as e:          # http.client's and zipfile's own errors: never a reason not to play
            warn("COOP", f"couldn't check for a newer co-op mod: {e!r}")
            return None
        _feed, _next = feed, time.monotonic() + FRESH_S
        keep = {_folder(f["mod"]).name for f in (old, feed) if f}
        for d in DIR.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
        return got
