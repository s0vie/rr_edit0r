"""editor side of the rrlights mod: effects run here, the lua only applies a color a frame"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, field, asdict, replace
from pathlib import Path

import mod_manager as mm
from save_editor import info, warn

MOD_NAME = "RRLights"
CONNECTED_SECS = 6.0          # status.txt younger than this = the game is running the mod
DEFAULT_SKIP = ["Player_Character_C"]   # the player's head flashlight
GROUP_NAMES = {"Player_Character_C": "player head flashlight", "SpotLight": "ceiling / spot lights",
               "PointLight": "point lights", "RectLight": "panel lights", "DirectionalLight": "sun / moon",
               "SlushMachine_C": "slush machine"}
MODES = ("STATIC", "RAINBOW", "BREATHE", "MUSIC")
BEAT_COLORS = ("FIXED COLOR", "NEW COLOR ON BEAT", "RAINBOW")

# areas: id, button text, the game's expansion label (None = always yours)
AREAS = [("main", "MAIN FLOOR", None), ("counter", "COUNTER", None), ("back", "BACK ROOMS", None), ("xs", "EXTRA STORAGE", "Extra Storage"),
         ("out", "MY BUILDING", None), ("street", "STREET", None), ("sky", "SKY + SUN", None),
         ("a", "A", "A"), ("b", "B", "B"), ("c", "C", "C"), ("d", "D", "D"), ("e", "E", "E"), ("f", "F", "F"),
         ("g", "G", "G")]
AREA_IDS = [a[0] for a in AREAS]
AREA_NAMES = {a[0]: (f"EXPANSION {a[1]}" if len(a[1]) == 1 else a[1]) for a in AREAS}
AREA_NAMES["out"] = "OUTSIDE · MY BUILDING"
EXPANSION_OF = {a[0]: a[2] for a in AREAS if a[2]}
STORE_AREAS = ["main", "counter", "back", "xs", "a", "b", "c", "d", "e", "f", "g", "out"]   # your building, inside + out
INTERIOR_AREAS = [a for a in STORE_AREAS if a != "out"]
INTERIOR_LEVELS = [("DIM", 25), ("MED", 55), ("HIGH", 100)]     # one-click brightness for every inside area
SETTINGS_KEY = "lights_areas"   # not "lights": an older editor still writes its one-color settings there
# light types the mod can leave out per area (category() in main.lua)
TYPES = [("ceiling", "CEILING"), ("lamps", "SPOTS + LAMPS"), ("signs", "SIGNS + NEON"), ("shelves", "SHELVES"),
         ("machines", "MACHINES + FRIDGES"), ("deco", "DECO"), ("other", "EVERYTHING ELSE"),
         ("player", "YOUR FLASHLIGHT")]


def bundled_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / "rr_lights" / MOD_NAME


def _version_of(main_lua: Path) -> str | None:
    try:
        m = re.search(r'local VERSION = "([^"]+)"', main_lua.read_text(encoding="utf-8", errors="replace"))
        return m.group(1) if m else None
    except OSError:
        return None


def bundled_version() -> str | None:
    return _version_of(bundled_dir() / "Scripts" / "main.lua")


# ----- the mod in the game folder -----

@dataclass
class ModInfo:
    state: str            # no_game / no_ue4ss / missing / old / ready
    folder: Path | None
    version: str | None


def mod_info(layout: mm.GameLayout | None) -> ModInfo:
    if layout is None:
        return ModInfo("no_game", None, None)
    if not layout.lua_mods:
        return ModInfo("no_ue4ss", None, None)
    folder = layout.lua_mods / MOD_NAME
    main = folder / "Scripts" / "main.lua"
    if not main.exists() or not (folder / "enabled.txt").exists():
        return ModInfo("missing", folder, None)
    ver = _version_of(main)
    return ModInfo("ready" if ver == bundled_version() else "old", folder, ver)


def install_mod(layout: mm.GameLayout) -> mm.Mod:
    """copy the bundled rrlights into the library + switch it on"""
    if not layout.lua_mods:
        raise mm.ModError("The light mod runs on UE4SS. Turn UE4SS on in ⚙ MODS first.")
    # keep the game's last settings: an update doesn't reset the lights
    ctl = layout.lua_mods / MOD_NAME / "control.txt"
    try:
        kept = ctl.read_text(encoding="utf-8")
    except OSError:
        kept = None
    for old in [m for m in mm.list_mods(layout) if m.kind == "lua" and m.name == MOD_NAME]:
        if old.status == "external":
            mm.uninstall(old, layout)
        elif old.enabled:
            mm.disable(old.id, layout)
    added = mm.install_paths([bundled_dir()], layout)
    mod = next((m for m in added if m.name == MOD_NAME), None)
    if mod is None or not (layout.lua_mods / MOD_NAME / "enabled.txt").exists():
        raise mm.ModError("The light mod was added to the library but couldn't be switched on -- see the console.")
    if kept and not ctl.exists():
        try:
            ctl.write_text(kept, encoding="utf-8")
        except OSError:
            pass
    info("LIGHTS", f"light mod v{bundled_version()} installed: restart the game to load it")
    return mod


@dataclass
class Status:
    connected: bool = False
    age: float | None = None
    version: str = ""
    level: str = ""
    lights: int = 0
    applied: int = 0
    errors: int = 0
    last_error: str = ""
    groups: dict[str, int] = field(default_factory=dict)
    areas: dict[str, int] = field(default_factory=dict)
    expansions: dict[str, int] = field(default_factory=dict)    # the game's label -> 1 bought / 0 not

    def owns(self, area: str) -> bool | None:
        """has this store bought the area's expansion? None = can't tell (game not live)"""
        exp = EXPANSION_OF.get(area)
        if exp is None:
            return True
        if not self.connected or exp not in self.expansions:
            return None
        return bool(self.expansions[exp])


def _counts(raw: str) -> dict[str, int]:
    out = {}
    for part in (raw or "").split(","):
        name, _, n = part.rpartition(":")
        if name and n.isdigit():
            out[name] = int(n)
    return out


def read_status(folder: Path | None) -> Status:
    if folder is None:
        return Status()
    p = folder / "status.txt"
    try:
        age = time.time() - p.stat().st_mtime
        kv = dict(re.findall(r"^(\w+)=(.*)$", p.read_text(encoding="utf-8", errors="replace"), re.M))
    except OSError:
        return Status()
    num = lambda k: int(kv.get(k) or 0) if (kv.get(k) or "0").isdigit() else 0
    return Status(age < CONNECTED_SECS, age, kv.get("version", ""), kv.get("level", ""), num("lights"),
                  num("applied"), num("errors"), kv.get("last_error", ""), _counts(kv.get("groups", "")),
                  _counts(kv.get("areas", "")), _counts(kv.get("expansions", "")))


@dataclass
class Frame:
    """one control.txt: on / music level + one look per area. only music changes every tick"""
    on: bool
    lvl: float           # music level 0..1
    hue: float           # music beat hue offset 0..1
    looks: dict          # area id -> Look

    def text(self) -> str:
        out = [f"on={int(self.on)}", f"lvl={self.lvl:.3f}", f"hue={self.hue:.3f}"]
        for area, lk in self.looks.items():
            r, g, b = _hex_rgb(lk.color)
            p = f"a_{area}_"
            out += [f"{p}on={int(lk.on)}", f"{p}mode={lk.mode.lower()}", f"{p}r={r:.4f}", f"{p}g={g:.4f}",
                    f"{p}b={b:.4f}", f"{p}mix={lk.mix / 100:.3f}", f"{p}bright={lk.bright / 100:.3f}",
                    f"{p}speed={lk.speed / 100:.3f}", f"{p}spread={float(lk.spread):.1f}",
                    f"{p}beat={BEAT_KEYS.get(lk.beat_color, 'beat')}", f"{p}types_off={','.join(lk.types_off)}"]
        return "\n".join(out) + "\n"


def write_control(folder: Path, frame: Frame) -> bool:
    """atomic write. False = the game had the file open, the next frame retries"""
    tmp = folder / "control.tmp"
    try:
        tmp.write_text(frame.text(), encoding="utf-8")
        os.replace(tmp, folder / "control.txt")
        return True
    except OSError:
        return False


# ----- effects -----

# old british keys (colour), read as the new ones
_OLD_KEYS = (("colour", "color"), ("beat_colour", "beat_color"))
_OLD_BEAT = {"FIXED COLOUR": "FIXED COLOR", "NEW COLOUR ON BEAT": "NEW COLOR ON BEAT"}


def _old_spelling(d: dict | None) -> dict:
    d = dict(d or {})
    for old, new in _OLD_KEYS:
        if old in d and new not in d:
            d[new] = d.pop(old)
    if d.get("beat_color") in _OLD_BEAT:
        d["beat_color"] = _OLD_BEAT[d["beat_color"]]
    return d


@dataclass
class Look:
    """how one area is lit"""
    on: bool = True
    mode: str = "STATIC"
    color: str = "#ff2bd6"        # VHS magenta
    bright: int = 100             # % of each light's own brightness
    mix: int = 85                 # % of the chosen color mixed into the light's own color
    speed: int = 30               # rainbow / breathe speed, 1..100
    spread: int = 0               # rainbow chase: hue degrees between lights
    beat_color: str = "NEW COLOR ON BEAT"
    types_off: list[str] = field(default_factory=lambda: ["player"])

    @classmethod
    def from_dict(cls, d: dict | None) -> "Look":
        d = _old_spelling(d)
        lk = cls()
        for k, v in d.items():
            if hasattr(lk, k) and type(v) is type(getattr(lk, k)):
                setattr(lk, k, v)
        if lk.mode not in MODES:
            lk.mode = "STATIC"
        if lk.beat_color not in BEAT_COLORS:
            lk.beat_color = "NEW COLOR ON BEAT"
        lk.types_off = [t for t in lk.types_off if t in dict(TYPES)]
        return lk

    def copy(self) -> "Look":
        return Look.from_dict(asdict(self))


@dataclass
class LightSettings:
    on: bool = False
    source: str = ""              # "" = whole PC, else a process name (spotify.exe)
    sens: int = 60                # music sensitivity 1..100
    area: str = "main"            # the area the tab is editing
    looks: dict[str, Look] = field(default_factory=dict)

    def __post_init__(self):
        for a in AREA_IDS:
            if a not in self.looks:
                self.looks[a] = Look(on=a in STORE_AREAS)

    def look(self, area: str | None = None) -> Look:
        return self.looks[area or self.area]

    @property
    def mode(self) -> str:        # the edited area's mode (the music card follows it)
        return self.look().mode

    def any_music(self) -> bool:
        return self.on and any(lk.on and lk.mode == "MUSIC" for lk in self.looks.values())

    @classmethod
    def from_dict(cls, d: dict | None) -> "LightSettings":
        d = d or {}
        s = cls()
        for k in ("on", "source", "sens", "area"):
            if k in d and type(d[k]) is type(getattr(s, k)):
                setattr(s, k, d[k])
        if s.area not in AREA_IDS:
            s.area = "main"
        if isinstance(d.get("looks"), dict):
            for a in AREA_IDS:
                if isinstance(d["looks"].get(a), dict):
                    s.looks[a] = Look.from_dict(d["looks"][a])
            if "counter" not in d["looks"]:          # saved before the counter had its own area
                s.looks["counter"] = s.looks["main"].copy()
        elif d:
            # one look from an older editor -> every area its inside / outside / everything covered
            old = Look.from_dict(d)
            old.types_off = ["player"] if "Player_Character_C" in (d.get("skip") or DEFAULT_SKIP) else []
            everything = d.get("scope") == "ALL"
            for a in AREA_IDS:
                lk = old.copy()
                if a == "out":
                    lk.on = everything or bool(d.get("outside", True))
                elif a in STORE_AREAS:
                    lk.on = everything or bool(d.get("inside", True))
                else:
                    lk.on = everything
                s.looks[a] = lk
        return s

    def to_dict(self) -> dict:
        return {"on": self.on, "source": self.source, "sens": self.sens, "area": self.area,
                "looks": {a: asdict(lk) for a, lk in self.looks.items()}}


def _hex_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    try:
        return int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255
    except (ValueError, IndexError):
        return 1.0, 0.17, 0.84


BEAT_KEYS = {"FIXED COLOR": "fixed", "NEW COLOR ON BEAT": "beat", "RAINBOW": "rainbow"}


class Engine:
    """settings + music level -> a Frame. the animation runs in the game"""

    def __init__(self):
        self.env = 0.0            # smoothed music level
        self.agc = 0.05           # running peak, so quiet and loud songs both fill the range
        self.avg = 0.0
        self.last_beat = 0.0
        self.beat_hue = 0.0
        self.level = 0.0          # 0..1 shown on the meter

    def frame(self, s: LightSettings, peak: float | None, still: bool = False) -> Frame:
        """still = MUSIC areas become STATIC (music needs the editor running)"""
        looks = {a: lk for a, lk in s.looks.items()}
        if still:
            looks = {a: (replace(lk, mode="STATIC") if lk.mode == "MUSIC" else lk) for a, lk in looks.items()}
            return Frame(s.on, 0.0, 0.0, looks)
        music = s.any_music()
        lvl = round(self._music(peak or 0.0, s.sens, time.monotonic()), 3) if music else 0.0
        return Frame(s.on, lvl, round(self.beat_hue, 3) if music else 0.0, looks)

    def _music(self, peak: float, sens: int, now: float) -> float:
        # fast attack, slow release: snaps on hits, fades between them
        self.env = peak if peak > self.env else self.env * 0.86 + peak * 0.14
        self.agc = max(self.agc * 0.997, self.env, 0.02)
        self.avg = self.avg * 0.96 + self.env * 0.04
        gain = 0.6 + (sens / 100) * 1.4
        x = min(1.0, (self.env / self.agc) * gain) ** 1.6
        if self.env > self.avg * 1.35 and x > 0.55 and now - self.last_beat > 0.22:
            self.last_beat = now
            self.beat_hue = (self.beat_hue + 0.13 + 0.2 * (sens / 100)) % 1.0
        self.level = x
        return x


# ----- music: windows' per-app volume meters -----

class AudioMeter:
    """peak level (0..1) of the pc or one app. one thread only (the gui's)"""

    def __init__(self):
        self.ok = False
        self.error = ""
        self._master = None
        self._sessions: dict[str, list] = {}     # process name -> meters
        self._scanned = 0.0
        try:
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            from comtypes import CLSCTX_ALL
            self._AU, self._IM, self._ALL = AudioUtilities, IAudioMeterInformation, CLSCTX_ALL
            self._open_master()
            self.ok = True
        except Exception as e:        # no audio device, or pycaw missing in a dev setup
            self.error = str(e) or type(e).__name__
            warn("LIGHTS", f"music sync unavailable: {self.error}")

    def _open_master(self):
        dev = self._AU.GetSpeakers()
        raw = getattr(dev, "_dev", dev)
        self._master = raw.Activate(self._IM._iid_, self._ALL, None).QueryInterface(self._IM)

    def apps(self) -> list[str]:
        """process names that currently have an audio session (playing or not)"""
        if not self.ok:
            return []
        self._rescan()
        return sorted(self._sessions)

    def _rescan(self):
        self._scanned = time.monotonic()
        found: dict[str, list] = {}
        try:
            for s in self._AU.GetAllSessions():
                try:
                    if not s.Process:
                        continue
                    name = s.Process.name().lower()
                    found.setdefault(name, []).append(s._ctl.QueryInterface(self._IM))
                except Exception:
                    continue
        except Exception as e:
            warn("LIGHTS", f"couldn't list audio apps: {e}")
        self._sessions = found

    def peak(self, source: str) -> float:
        if not self.ok:
            return 0.0
        try:
            if not source:
                return float(self._master.GetPeakValue())
            if source not in self._sessions or time.monotonic() - self._scanned > 5:
                self._rescan()       # the app may have started playing since
            return max((float(m.GetPeakValue()) for m in self._sessions.get(source, [])), default=0.0)
        except Exception:
            # device changed (headphones unplugged...): reopen next time
            try:
                self._open_master()
                self._sessions = {}
            except Exception:
                pass
            return 0.0
