"""play co-op, game side: the co-op mod (geckomacabre's rewind together) + its json files"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import coop_update
import mod_manager as mm
from coop_steam import parse_steam_id
from save_editor import info, warn

MOD_NAME = "RewindTogether"
CREDIT_URL = "https://github.com/Geckomacabre/RewindTogether"
SLOTS = 5                       # the game's own save screen has five
STALE_S = 6
# old rr_coop builds + their test mods: they hook the same things
OLD_MODS = ("RRCoop", "RRCoopProbe")
JOIN_FILE = mm.LIB_DIR.parent / "coop_join.txt"     # a second editor started with --join hands it over here


def shipped_dir() -> Path:
    """the co-op mod inside this editor"""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / "rr_coop" / MOD_NAME


def _version_of(folder: Path) -> str | None:
    try:
        return str(json.loads((folder / "mod.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def bundled_dir() -> Path:
    """the co-op mod host / join install: a newer one from the site, else the shipped one"""
    return coop_update.active_dir(_version_of(shipped_dir()) or "") or shipped_dir()


def bundled_version() -> str:
    return _version_of(bundled_dir()) or "?"


def check_updates() -> str | None:
    """fetch a newer co-op mod if there is one -> its version or None. blocks, never raises"""
    return coop_update.check(_version_of(shipped_dir()) or "")


def steam_dll(layout: mm.GameLayout) -> Path:
    return (layout.install / "Engine/Plugins/Marketplace/SteamCorePro_5.4/Source/ThirdParty/SteamLibrary"
            / "redistributable_bin/win64/steam_api64.dll")


# ----- the mod in the game folder -----

@dataclass
class Setup:
    """what PLAY CO-OP still has to do before a session can start"""
    game: bool = False
    ue4ss: bool = False
    version: str | None = None      # of the copy in the game, None = not there
    enabled: bool = False
    old_mods: tuple = ()

    @property
    def ready(self) -> bool:
        return self.game and self.ue4ss and self.enabled and self.version == bundled_version() and not self.old_mods

    def todo(self) -> list[str]:
        out = []
        if not self.ue4ss:
            out.append("switch UE4SS on (the mod loader, downloaded from its official GitHub if you don't have it)")
        if self.version is None:
            out.append(f"install the co-op mod {bundled_version()}")
        elif self.version != bundled_version():
            out.append(f"update the co-op mod {self.version} → {bundled_version()}")
        elif not self.enabled:
            out.append("switch the co-op mod on")
        if self.old_mods:
            out.append(f"switch off {', '.join(self.old_mods)} (the old RR_COOP, it clashes with this one)")
        return out


def _is_on(folder: Path) -> bool:
    return (folder / "enabled.txt").exists()


def setup_state(layout: mm.GameLayout | None) -> Setup:
    if layout is None:
        return Setup()
    if not layout.lua_mods:
        return Setup(game=True)
    folder = layout.lua_mods / MOD_NAME
    return Setup(True, True, _version_of(folder), _is_on(folder),
                 tuple(n for n in OLD_MODS if _is_on(layout.lua_mods / n)))


def _entry(layout) -> mm.Mod | None:
    return next((m for m in mm.list_mods(layout) if m.kind == "lua" and m.name == MOD_NAME), None)


def _config_version(config: Path) -> str | None:
    try:
        m = re.search(r"(?m)^Config\.ConfigVersion\s*=\s*(\d+)", config.read_text(encoding="utf-8", errors="replace"))
        return m.group(1) if m else None
    except OSError:
        return None


def set_up(layout: mm.GameLayout) -> mm.GameLayout:
    """do everything Setup.todo() lists (game closed) -> the fresh layout"""
    if not layout.ue4ss_installed:
        lib = mm.ue4ss_entry(mm.list_mods(layout))
        if lib:
            mm.enable(lib.id, layout)
        else:
            mm.install_ue4ss(layout)
        layout = mm.game_layout(layout.install)
        if not layout.lua_mods:
            raise mm.ModError("UE4SS was installed but can't be found in the game folder -- see the console.")

    for name in OLD_MODS:
        folder = layout.lua_mods / name
        if _is_on(folder):
            os.replace(folder / "enabled.txt", folder / "enabled.txt.off")
            mm._mods_txt_set(layout, name, None)
            info("COOP", f"switched off {name} (it clashes with the co-op mod; its files are untouched)")

    folder = layout.lua_mods / MOD_NAME
    old = _entry(layout)
    if _version_of(folder) == bundled_version() and old is not None and old.status == "external" and not _is_on(folder):
        (folder / "enabled.txt").touch()
    elif old is not None and old.status == "off" and _version_of(old.payload / MOD_NAME) == bundled_version():
        mm.enable(old.id, layout)
    elif _version_of(folder) != bundled_version() or not _is_on(folder):
        # the player's own config.lua survives an update, unless its format changed
        config = folder / "Scripts" / "config.lua"
        if not config.exists() and old is not None and old.managed:
            config = old.payload / MOD_NAME / "Scripts" / "config.lua"
        kept = None
        if _config_version(config) and _config_version(config) == \
                _config_version(bundled_dir() / "Scripts" / "config.lua"):
            kept = config.read_bytes()
        if old is not None:
            if old.status == "external":
                mm.uninstall(old, layout)
            elif old.enabled:
                mm.disable(old.id, layout)
        mm.install_paths([bundled_dir()], layout)
        if kept and folder.exists():
            (folder / "Scripts" / "config.lua").write_bytes(kept)
    if not setup_state(layout).ready:
        raise mm.ModError("The co-op mod couldn't be switched on -- the console says why.")
    write_exe_path(layout)
    info("COOP", f"co-op mod {bundled_version()} is on")
    return layout


def switch_off(layout: mm.GameLayout | None) -> bool:
    """for PLAY SOLO: the plain game, without the co-op mod. Returns whether it was on"""
    if layout is None or not layout.lua_mods or not _is_on(layout.lua_mods / MOD_NAME):
        return False
    mod = _entry(layout)
    if mod is None:
        return False
    if mod.status == "external":
        mod = mm.adopt(mod, layout)
    mm.disable(mod.id, layout)
    cancel_request(layout)
    return True


# ----- requests + status -----

def _file(layout, name: str) -> Path:
    return layout.win64 / f"RewindTogether.{name}"


def _write(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def request(layout, action: str, **fields):
    """the mod's json reader: one flat object, plain strings + numbers, no \\u escapes"""
    clean = {k: re.sub(r"[\x00-\x1f\x7f]", "", v).strip() if isinstance(v, str) else v
             for k, v in fields.items() if v not in (None, "")}
    _write(_file(layout, "launch.json"),
           json.dumps({"action": action, **clean, "written": int(time.time())}, ensure_ascii=False))


def request_pending(layout) -> bool:
    return _file(layout, "launch.json").exists()


def cancel_request(layout):
    try:
        _file(layout, "launch.json").unlink(missing_ok=True)
    except OSError:
        pass


@dataclass
class Status:
    version: str = ""
    mode: str = ""              # standalone / ListenServer / Client
    in_store: bool = False
    players: int = 1
    last_error: str = ""

    @property
    def hosting(self):
        return self.mode == "ListenServer"

    @property
    def visiting(self):
        return self.mode == "Client"


def read_status(layout) -> Status | None:
    """none = the mod isn't running (or it's mid-rewrite: ask again in a second)"""
    try:
        d = json.loads(_file(layout, "status.json").read_text(encoding="utf-8", errors="replace"))
        if time.time() - float(d["updated"]) > STALE_S:
            return None
        return Status(str(d.get("version", "")), str(d.get("mode", "")), d.get("in_store") is True,
                      int(d.get("players", 1)), str(d.get("last_error", "")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def write_exe_path(layout):
    """built exe only: the mod starts it with --join after steam's join game"""
    if not getattr(sys, "frozen", False):
        return
    path = str(Path(sys.executable).resolve())
    if not path.isascii():              # the mod opens it through Lua's ANSI file functions
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024) and buf.value.isascii():
            path = buf.value
    try:
        _write(_file(layout, "launcher.txt"), path)
    except OSError as e:
        warn("COOP", f"couldn't note the editor's path for Steam invites: {e}")


def clean_address(text: str) -> str:
    """'1.2.3.4', '1.2.3.4:27015' or a pc name. bad input = ValueError with a sentence for the user"""
    s = text.strip()
    host, _, port = s.partition(":")
    if not host:
        raise ValueError("Type your friend's address first, for example 100.64.0.12.")
    if port and not (port.isascii() and port.isdigit() and 1 <= int(port) <= 65535) or s.endswith(":"):
        raise ValueError("The part after the colon has to be a port number (1 to 65535).")
    if re.fullmatch(r"[\d.]+", host):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise ValueError(f"{host} isn't a complete IP address (four numbers with dots).") from None
    elif not re.fullmatch(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))*", host):
        raise ValueError(f"\"{host}\" isn't an IP address or a computer name.")
    return s


# ----- same mods as the host? -----

def _names(names: list[str]) -> str:
    """as many as fit in one Steam presence value (255 characters)"""
    out = ""
    for n in sorted(names, key=str.lower):
        add = ("|" if out else "") + n.replace("|", "/")
        if len((out + add).encode("utf-8")) > 255:
            break
        out += add
    return out


def _set(keys: list[str]) -> str:
    return f"{len(keys)}:{hashlib.sha256(chr(10).join(sorted(keys)).encode('utf-8')).hexdigest()[:12]}"


def fingerprint(layout) -> dict[str, str]:
    """what a host publishes over steam + a guest compares. names only, no files"""
    paks, scripts = [], []
    for m in mm.list_mods(layout):
        if m.kind == "pak" and m.status in ("on", "external"):
            for p in m.deployed:
                if p.lower().endswith(".pak") and Path(p).exists():
                    paks.append((Path(p).stem, f"Pak|{Path(p).stem.lower()}|{Path(p).stat().st_size}"))
        elif m.kind == "lua" and m.name != MOD_NAME and any(_is_on(Path(p)) for p in m.deployed):
            scripts.append((m.name, m.name.lower()))
    return {"rt_ver": (_version_of(layout.lua_mods / MOD_NAME) if layout.lua_mods else None) or "",
            "rt_cmods": _set([k for _, k in paks]), "rt_cnames": _names([n for n, _ in paks]),
            "rt_smods": _set([k for _, k in scripts]), "rt_snames": _names([n for n, _ in scripts])}


def differences(mine: dict, host: dict, who: str) -> list[str]:
    """sentences for the join anyway? dialog, empty = fine. script mods aren't compared"""
    if not host.get("rt_ver"):
        return []
    out = []
    if host["rt_ver"] != mine["rt_ver"]:
        out.append(f"{who} has co-op mod {host['rt_ver']}, you have {mine['rt_ver'] or 'none'}. You both need the same "
                   "version. Whoever has the older one: close the game and open PLAY CO-OP again, it updates by itself. "
                   "(Editors before v2.5.1 can't, they need the new editor.)")
    if host.get("rt_cmods") != mine["rt_cmods"]:
        theirs = set(filter(None, host.get("rt_cnames", "").split("|")))
        ours = set(filter(None, mine["rt_cnames"].split("|")))
        bits = []
        if theirs - ours:
            bits.append(f"{who} has and you don't: {', '.join(sorted(theirs - ours))}.")
        if ours - theirs:
            bits.append(f"You have and {who} doesn't: {', '.join(sorted(ours - theirs))}.")
        out.append("Your .pak mods are different, so some things may be missing or you may not be able to connect. "
                   + (" ".join(bits) or "The names match, but the files are different versions."))
    return out


# ----- steam join game -> the mod -> --join -> the window that's open -----

_mutex = None


def claim_single_window() -> bool:
    """true for the first editor window. The handle is kept until the process ends"""
    global _mutex
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    _mutex = k.CreateMutexW(None, False, "Local\\s0vie.RetroReEdit0r.window")
    return ctypes.get_last_error() != 183       # ERROR_ALREADY_EXISTS


def hand_over_join(steam_id: int):
    JOIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    _write(JOIN_FILE, str(steam_id))


def take_join() -> int | None:
    """the steam id another copy of the editor was asked to join in the last 2 min"""
    try:
        fresh = time.time() - JOIN_FILE.stat().st_mtime < 120
        text = JOIN_FILE.read_text(encoding="utf-8")
        JOIN_FILE.unlink()
    except (OSError, ValueError):
        return None
    return parse_steam_id(text) if fresh else None
