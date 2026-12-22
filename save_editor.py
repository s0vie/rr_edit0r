"""save file logic: ue gvas .sav files in %LOCALAPPDATA%\\<project>\\Saved\\SaveGames"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import time
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from SavConverter.SavReader import SavReader

EDITOR_VERSION = "2.5.1"

log = logging.getLogger("rr")


def _say(level: int, tag: str, msg: str):
    log.log(level, msg, extra={"tag": tag})


def info(tag: str, msg: str):
    _say(logging.INFO, tag, msg)


def detail(tag: str, msg: str):
    _say(logging.DEBUG, tag, msg)


def warn(tag: str, msg: str):
    _say(logging.WARNING, tag, msg)


# ----- game constants -----

MAX_LEVEL = 24  # confirmed level cap for Retro Rewind: Video Store Simulator
MIN_LEVEL = 1

STEAM_APP_ID = "3552140"
DEFAULT_PROJECT = "RetroRewind"

# money = Money64_, in cents (the game x100s every change)
# StoreValue_ matched on one save and did nothing in game. that field can suck my balls
MONEY_IS_STORED_IN_CENTS = True

# fields = <Name>_<n>_<32 hex>, matched by prefix: an update can change the suffix
_PROPERTY_NAME_RE = re.compile(rb"[A-Za-z0-9]+_\d+_[0-9A-Fa-f]{32}")

LEVEL_PREFIX = "Level_"
MONEY_PREFIX = "Money64_"
EXPERIENCE_PREFIX = "Experience_"

# StoreValue_ = the save menu's preview only, synced so it doesn't lie (optional)
MONEY_DISPLAY_PREFIX = "StoreValue_"

# 28-day seasons. Day_2_ = today, Dayspassed_ = the real clock, both move together
# a day only really starts when you sleep into it. this calendar kicked my ass twice
SEASON_DAY_PREFIX = "Day_2_"
DAYS_PASSED_PREFIX = "Dayspassed_"
SEASON_LENGTH = 28

# Level_ and Experience_ are independent, any level 1..MAX_LEVEL is safe

_INT_TYPE_WIDTH = {
    "IntProperty": 4,
    "Int64Property": 8,
}
_INT_LIMITS = {
    4: (-(2 ** 31), 2 ** 31 - 1),
    8: (-(2 ** 63), 2 ** 63 - 1),
}

GVAS_MAGIC = b"GVAS"
KEEP_LAST_N_BACKUPS = 10   # editor backups per save slot; older ones are auto-deleted
MAX_TAPE_BYTES = 256 * 1024 * 1024
TAPE_FORMAT = "rr-tape"

_SLOT_RE = re.compile(r"^Player_Save(\d+)\.sav$", re.IGNORECASE)


@dataclass(frozen=True)
class Field:
    key: str
    prefix: str
    label: str


FIELDS = (
    Field("level", LEVEL_PREFIX, "level"),
    Field("experience", EXPERIENCE_PREFIX, "experience"),
    Field("money", MONEY_PREFIX, "money"),
    Field("display", MONEY_DISPLAY_PREFIX, "menu preview"),
    Field("season_day", SEASON_DAY_PREFIX, "season day"),
    Field("days_passed", DAYS_PASSED_PREFIX, "days played"),
)
ALL_PREFIXES = tuple(f.prefix for f in FIELDS)


class SaveEditorError(Exception):
    """raised for anything that should stop an edit and be shown to the user"""


class InsufficientFunds(SaveEditorError):
    def __init__(self, current_dollars: float, requested_dollars: float):
        self.current_dollars = current_dollars
        self.requested_dollars = requested_dollars
        super().__init__(
            f"Can't remove ${requested_dollars:,.2f} -- this save only has ${current_dollars:,.2f}.\n"
            "Use SET $0 to empty it instead."
        )


@dataclass
class SaveSlot:
    name: str          # e.g. "Player_Save4"
    path: Path
    size_bytes: int
    modified: datetime.datetime

    @property
    def number(self) -> int:
        m = re.search(r"(\d+)$", self.name)
        return int(m.group(1)) if m else 0


@dataclass
class SaveStats:
    level: int | None
    experience: int | None
    money: float | None          # dollars (raw save value is cents; see MONEY_IS_STORED_IN_CENTS)
    display_money: float | None = None   # what the save-select menu shows, dollars
    season_day: int | None = None        # 1..SEASON_LENGTH
    days_passed: int | None = None


@dataclass
class FieldCheck:
    key: str
    label: str
    prefix: str
    status: str            # "ok" | "warn" | "error"
    message: str
    name: str | None = None
    type: str | None = None
    value: int | None = None


@dataclass
class SlotReport:
    stats: SaveStats
    checks: list[FieldCheck]
    names: dict[str, str]          # prefix -> full property name found
    size_bytes: int
    engine: str | None = None
    save_class: str | None = None
    store_name: str | None = None     # the store's name as typed in-game

    @property
    def status(self) -> str:
        states = {c.status for c in self.checks}
        return "error" if "error" in states else "warn" if "warn" in states else "ok"

    def check(self, key: str) -> FieldCheck | None:
        return next((c for c in self.checks if c.key == key), None)


@dataclass
class BackupInfo:
    path: Path
    kind: str                     # "editor" (made by this tool) | "game" (the game's own rotation)
    label: str
    when: datetime.datetime
    size_bytes: int


@dataclass
class MoneyResult:
    mode: str
    old: float
    new: float
    backup_path: Path
    display: tuple[float, float] | None   # menu preview old/new, if present


@dataclass
class TapeInfo:
    source: Path
    data: bytes
    manifest: dict | None
    report: SlotReport
    sha256: str = ""


@dataclass
class _Current:
    prefix: str
    name: str
    type: str
    width: int
    length_prefix_offset: int
    value_offset: int
    value: int


# ----- small helpers -----

def _dollars(raw: int | None) -> float | None:
    if raw is None:
        return None
    return raw / 100 if MONEY_IS_STORED_IN_CENTS else float(raw)


def _raw(cents: int) -> int:
    return cents if MONEY_IS_STORED_IN_CENTS else round(cents / 100)


def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.2f} MB"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hex(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def parse_amount(text: str) -> int:
    """'$1,250.50' -> 125050 cents (Decimal, no float error). anything else raises"""
    cleaned = (text or "").strip().replace(",", "").replace("$", "").replace(" ", "")
    if not cleaned:
        raise SaveEditorError("Type an amount first.")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise SaveEditorError("Enter a number, e.g. 1000 or 10.50.") from None
    if not value.is_finite():
        raise SaveEditorError("Enter a normal number.")
    if value < 0:
        raise SaveEditorError("Enter a positive amount -- pick REMOVE to take money away.")
    if value != value.quantize(Decimal("0.01")):
        raise SaveEditorError("Money only goes down to cents (2 decimal places).")
    if value > Decimal("1000000000000"):
        raise SaveEditorError("That amount is way too large.")
    return int(value * 100)


# ----- finding the save folder -----

def _steam_roots() -> list[Path]:
    roots = []
    try:
        import winreg
        for hive, key, value in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        ):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(Path(winreg.QueryValueEx(k, value)[0]))
            except OSError:
                pass
    except ImportError:
        pass
    roots.append(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam")
    seen, out = set(), []
    for r in roots:
        key = str(r).lower().replace("/", "\\").rstrip("\\")
        if key not in seen and r.exists():
            seen.add(key)
            out.append(r)
    return out


def _steam_libraries(root: Path) -> list[Path]:
    libs = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    try:
        text = vdf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return libs
    for m in re.finditer(r'"path"\s+"([^"]+)"', text):
        p = Path(m.group(1).replace("\\\\", "\\"))
        if p not in libs:
            libs.append(p)
    return libs


def find_game_install() -> Path | None:
    """find the Retro Rewind install folder through Steam's library list"""
    info("LOCATE", "looking for Retro Rewind in your Steam libraries...")
    for root in _steam_roots():
        libs = _steam_libraries(root)
        detail("LOCATE", f"steam at {root} -> {len(libs)} librar{'y' if len(libs) == 1 else 'ies'}")
        for lib in libs:
            acf = lib / "steamapps" / f"appmanifest_{STEAM_APP_ID}.acf"
            if not acf.exists():
                detail("LOCATE", f"  {lib}: not here")
                continue
            installdir = "RetroRewind"
            try:
                m = re.search(r'"installdir"\s+"([^"]+)"', acf.read_text(encoding="utf-8", errors="replace"))
                if m:
                    installdir = m.group(1)
            except OSError:
                pass
            game = lib / "steamapps" / "common" / installdir
            if game.exists():
                info("LOCATE", f"found game (app {STEAM_APP_ID}) at {game}")
                return game
    for root in _steam_roots():
        for lib in _steam_libraries(root):
            game = lib / "steamapps" / "common" / "RetroRewind"
            if game.exists():
                info("LOCATE", f"found game folder at {game}")
                return game
    warn("LOCATE", "couldn't find the game through Steam")
    return None


def default_saves_dir(project: str = DEFAULT_PROJECT) -> Path | None:
    p = Path.home() / "AppData" / "Local" / project / "Saved" / "SaveGames"
    return p if p.exists() else None


def resolve_saves_dir(game_install_path: str) -> Path:
    """a pasted path (install folder, anything in it, or SaveGames) -> the SaveGames folder"""
    root = Path(game_install_path.strip().strip('"'))
    if not root.exists():
        raise SaveEditorError(f"That path doesn't exist:\n{root}")
    if root.is_file():
        root = root.parent

    # pointed straight at a folder that holds the saves
    if any(_SLOT_RE.match(f.name) for f in root.glob("Player_Save*.sav")):
        info("LOCATE", f"path is a save folder: {root}")
        return root

    info("LOCATE", f"searching {root} for the game's *-Win64-Shipping.exe...")
    shipping_exe = None
    for candidate in root.rglob("*-Win64-Shipping.exe"):
        shipping_exe = candidate
        break

    if shipping_exe is None:
        raise SaveEditorError(
            "Couldn't find a *-Win64-Shipping.exe under that path.\n"
            "Make sure this is the RetroRewind install folder "
            "(the one containing RetroRewind.exe), or point it at the SaveGames folder."
        )

    project_name = shipping_exe.name[: -len("-Win64-Shipping.exe")]
    detail("LOCATE", f"shipping exe: {shipping_exe}")
    info("LOCATE", f"unreal project name: {project_name}")

    saves_dir = Path.home() / "AppData" / "Local" / project_name / "Saved" / "SaveGames"
    if not saves_dir.exists():
        raise SaveEditorError(
            f"Found project '{project_name}' but no saves at the expected "
            f"location:\n{saves_dir}\n\nHas the game been run at least once?"
        )
    info("LOCATE", f"save folder: {saves_dir}")
    return saves_dir


def list_save_slots(saves_dir: Path) -> list[SaveSlot]:
    """only primary Player_SaveN.sav files -- skip _backup* copies, Settings/, etc"""
    slots = []
    for f in saves_dir.glob("Player_Save*.sav"):
        if not _SLOT_RE.match(f.name):
            continue  # excludes Player_SaveN_backup*.sav and our _pre*_ backups
        stat = f.stat()
        slots.append(
            SaveSlot(
                name=f.stem,
                path=f,
                size_bytes=stat.st_size,
                modified=datetime.datetime.fromtimestamp(stat.st_mtime),
            )
        )
    slots.sort(key=lambda s: s.number)
    info("SCAN", f"{len(slots)} save slot(s) in {saves_dir}")
    return slots


def project_name_from_saves_dir(saves_dir: Path) -> str:
    # .../<ProjectName>/Saved/SaveGames
    if saves_dir.parent.name.lower() == "saved":
        return saves_dir.parent.parent.name
    return DEFAULT_PROJECT


# ----- running-process guard -----

def is_game_running(project_name: str = DEFAULT_PROJECT) -> bool:
    """is the game running? exact image names (our own exe's name has RetroRewind in it)"""
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except Exception:
        # if we can't check, don't block the user -- just don't claim safety
        return False

    candidates = {f"{project_name}.exe".lower(), f"{project_name}-Win64-Shipping.exe".lower()}
    for line in result.stdout.splitlines():
        # CSV format: "ImageName","PID","SessionName","Session#","MemUsage"
        first_field = line.split('","')[0].strip('"').lower()
        if first_field in candidates:
            return True
    return False


# ----- low-level lookup / patch -----

def _find_all(data: bytes, prefixes) -> dict[str, list[tuple[int, str]]]:
    """one pass: every property starting with a prefix -> {prefix: [(len_offset, name)]}"""
    hits: dict[str, list[tuple[int, str]]] = {p: [] for p in prefixes}
    encoded = [(p, p.encode("ascii")) for p in prefixes]
    for m in _PROPERTY_NAME_RE.finditer(data):
        text = m.group(0)
        # the length prefix's low byte can pass for a letter, so try one byte later too
        for k in (0, 1):
            name = text[k:]
            pos = m.start() + k
            lpo = pos - 4
            if lpo < 0 or int.from_bytes(data[lpo:pos], "little", signed=True) != len(name) + 1:
                continue
            for p, pb in encoded:
                if name.startswith(pb):
                    hits[p].append((lpo, name.decode("ascii")))
                    break
            break
    return hits


def _one(hits: list[tuple[int, str]], prefix: str) -> tuple[int, str] | None:
    if not hits:
        return None
    if len(hits) > 1:
        names = ", ".join(name for _, name in hits)
        raise SaveEditorError(
            f"Found {len(hits)} properties matching '{prefix}*', expected 1 "
            f"({names}). Refusing to guess which one to edit."
        )
    return hits[0]


def _find_property(data: bytes, prefix: str) -> tuple[int, str] | None:
    """exactly one property starting with prefix -> (len_offset, name) | None. more = raise"""
    return _one(_find_all(data, [prefix])[prefix], prefix)


def _read_int_property(data: bytes, length_prefix_offset: int):
    """parse one IntProperty/Int64Property at a known offset using SavConverter"""
    reader = SavReader(data)
    reader.offset = length_prefix_offset
    prop = reader.read_property()
    if prop.type not in _INT_TYPE_WIDTH:
        raise SaveEditorError(f"Expected an int property, got {prop.type} for {prop.name}")
    width = _INT_TYPE_WIDTH[prop.type]
    value_offset = reader.offset - width
    return prop, value_offset, width


def _locate(data: bytes, prefixes) -> dict[str, _Current]:
    hits = _find_all(data, prefixes)
    out = {}
    for prefix in prefixes:
        found = _one(hits[prefix], prefix)
        if found is None:
            detail("SCAN", f"{prefix}* -> not in this save")
            continue
        lpo, name = found
        prop, value_offset, width = _read_int_property(data, lpo)
        out[prefix] = _Current(prefix, name, prop.type, width, lpo, value_offset, prop.value)
        detail("SCAN", f"{name} -> {prop.type} @ 0x{lpo:08X}, value bytes @ 0x{value_offset:08X} "
                       f"= {_hex(data[value_offset:value_offset + width])} ({prop.value})")
    return out


def _atomic_write(path: Path, data: bytes):
    """temp file + swap: a crash mid-write can't leave half a save"""
    tmp = path.with_name(path.name + ".rrtmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise SaveEditorError(f"Couldn't write {path.name}: {e}\nIs the game (or Steam Cloud) still using it?") from e
    info("WRITE", f"wrote {len(data):,} bytes -> {path.name} (temp file + swap)")


_EDITOR_BACKUP_RE_TMPL = r"^{stem}_pre(?P<tag>[A-Za-z]+)_(?P<ts>\d{{8}}_\d{{6}})\.sav$"
_GAME_BACKUP_RE_TMPL = r"^{stem}_backup\d*\.sav$"

TAG_LABELS = {
    "LevelEdit": "before level edit",
    "MoneyEdit": "before money edit",
    "MoneySync": "before menu sync",
    "Restore": "before a rewind",
    "Import": "before a tape import",
    "SeasonSkip": "before a season skip",
    "DayEdit": "before a day edit",
    "CoopHost": "before a co-op session",
}


def _our_backup_pattern(save_path: Path) -> re.Pattern:
    # only this tool's backups (_preX_<stamp>), never the game's own _backupN
    return re.compile(_EDITOR_BACKUP_RE_TMPL.format(stem=re.escape(save_path.stem)), re.IGNORECASE)


def _editor_backups(save_path: Path) -> list[tuple[datetime.datetime, Path, str]]:
    pattern = _our_backup_pattern(save_path)
    out = []
    for f in save_path.parent.glob(f"{save_path.stem}_pre*.sav"):
        m = pattern.match(f.name)
        if not m:
            continue
        try:
            when = datetime.datetime.strptime(m.group("ts"), "%Y%m%d_%H%M%S")
        except ValueError:
            continue
        out.append((when, f, m.group("tag")))
    out.sort(key=lambda t: t[0])   # by timestamp -- sorting by name would sort by edit type first
    return out


def _prune_backups(save_path: Path, keep: int = KEEP_LAST_N_BACKUPS, protect=()) -> None:
    protected = {Path(p).resolve() for p in protect}
    backups = _editor_backups(save_path)
    old = backups[:-keep] if keep > 0 else backups
    for _when, f, _tag in old:
        if f.resolve() in protected:
            continue
        try:
            f.unlink()
            detail("BACKUP", f"pruned old backup {f.name} (keeping the last {keep})")
        except OSError:
            pass  # never let cleanup failure block/mask a successful edit


def _backup(save_path: Path, tag: str, protect=()) -> Path:
    def name_for_now():
        return save_path.with_name(f"{save_path.stem}_pre{tag}_{datetime.datetime.now():%Y%m%d_%H%M%S}.sav")

    backup_path = name_for_now()
    while backup_path.exists():
        # 2 edits in one second: wait for the next one, never a future stamp (rewind order)
        time.sleep(0.2)
        backup_path = name_for_now()
    shutil.copyfile(save_path, backup_path)
    info("BACKUP", f"backed up current save -> {backup_path.name}")
    _prune_backups(save_path, protect=(*protect, backup_path))
    return backup_path


def _patch(save_path: Path, prefixes, compute, tag: str):
    """edit pipeline: read, locate, compute, back up, patch the bytes, write, re-read + verify"""
    data = save_path.read_bytes()
    info("READ", f"read {save_path.name} ({len(data):,} bytes)")
    if not data.startswith(GVAS_MAGIC):
        raise SaveEditorError(f"{save_path.name} isn't an Unreal save file (no GVAS header).")

    current = _locate(data, prefixes)
    new_values = compute(current)

    mutable = bytearray(data)
    for prefix, new_value in new_values.items():
        cur = current[prefix]
        lo, hi = _INT_LIMITS[cur.width]
        if not lo <= new_value <= hi:
            raise SaveEditorError(f"{cur.name}: {new_value} doesn't fit in a {cur.type}.")
        packed = struct.pack("<i" if cur.width == 4 else "<q", new_value)
        info("PATCH", f"{cur.name.split('_')[0]}: {cur.value:,} -> {new_value:,}")
        detail("PATCH", f"  0x{cur.value_offset:08X}: {_hex(data[cur.value_offset:cur.value_offset + cur.width])}"
                        f"  ->  {_hex(packed)}")
        mutable[cur.value_offset:cur.value_offset + cur.width] = packed

    backup_path = _backup(save_path, tag)
    _atomic_write(save_path, bytes(mutable))

    verify_data = save_path.read_bytes()
    if len(verify_data) != len(data):
        raise SaveEditorError(f"File size changed after writing. A backup was made at {backup_path}.")
    for prefix, new_value in new_values.items():
        cur = current[prefix]
        verify_prop, _, _ = _read_int_property(verify_data, cur.length_prefix_offset)
        if verify_prop.value != new_value:
            raise SaveEditorError(
                f"Wrote the file but verification failed for {cur.name}: expected "
                f"{new_value}, got {verify_prop.value}. A backup was made at {backup_path}."
            )
        info("VERIFY", f"re-read from disk: {cur.name.split('_')[0]} = {verify_prop.value:,}  OK")
    if verify_data != bytes(mutable):
        raise SaveEditorError(f"The file on disk doesn't match what was written. A backup was made at {backup_path}.")
    width = sum(current[p].width for p in new_values)
    detail("VERIFY", f"whole file matches: only {width} value byte(s) touched, length unchanged")
    return current, new_values, backup_path


# ----- reading stats / health check -----

def _header_info(data: bytes) -> tuple[str | None, str | None]:
    # SavConverter's header reader predates this game's ue5 gvas v3 header
    from save_inspector import read_header
    h = read_header(data)
    if h is None:
        return None, None
    return f"{h.engine} {h.branch}".strip(), h.save_class


def _report_from_bytes(data: bytes, label: str | None = "save") -> SlotReport:
    if not data.startswith(GVAS_MAGIC):
        return SlotReport(
            SaveStats(None, None, None, None),
            [FieldCheck("file", "file", "", "error", "not an Unreal save file (no GVAS header)")],
            {}, len(data),
        )
    hits = _find_all(data, ALL_PREFIXES)
    checks, names, values = [], {}, {}
    for f in FIELDS:
        found = hits[f.prefix]
        if not found:
            if f.key == "level":
                msg, status = "level field not found -- a game update may have renamed it", "error"
            elif f.key == "money":
                msg, status = "no money field yet (brand-new saves get one after the first day)", "warn"
            else:
                msg, status = f"{f.label} field not found", "warn"
            checks.append(FieldCheck(f.key, f.label, f.prefix, status, msg))
            continue
        if len(found) > 1:
            checks.append(FieldCheck(f.key, f.label, f.prefix, "error",
                                     f"{len(found)} fields match {f.prefix}* -- edits refused"))
            continue
        lpo, name = found[0]
        try:
            prop, _vo, _w = _read_int_property(data, lpo)
        except Exception as e:
            checks.append(FieldCheck(f.key, f.label, f.prefix, "error", f"couldn't read {name}: {e}", name))
            continue
        names[f.prefix] = name
        values[f.key] = prop.value
        checks.append(FieldCheck(f.key, f.label, f.prefix, "ok", f"{prop.type} = {prop.value:,}",
                                 name, prop.type, prop.value))
        if label:
            detail("CHECK", f"{label}: {name} ({prop.type} @ 0x{lpo:08X}) = {prop.value:,}")

    engine, save_class = _header_info(data)
    from save_inspector import store_name
    name = store_name(data)
    if label and name:
        detail("CHECK", f"{label}: in-game store name \"{name}\"")
    stats = SaveStats(
        level=values.get("level"),
        experience=values.get("experience"),
        money=_dollars(values.get("money")),
        display_money=_dollars(values.get("display")),
        season_day=values.get("season_day"),
        days_passed=values.get("days_passed"),
    )
    return SlotReport(stats, checks, names, len(data), engine, save_class, name)


def check_save(save_path: Path) -> SlotReport:
    """read a save once, report every field the editor needs (post-update check)"""
    data = save_path.read_bytes()
    detail("READ", f"read {save_path.name} ({_mb(len(data))})")
    report = _report_from_bytes(data, save_path.stem)
    bad = [c for c in report.checks if c.status != "ok"]
    if not bad:
        info("CHECK", f"{save_path.stem}: all {len(report.checks)} fields found")
    for c in bad:
        (warn if c.status == "warn" else _error)("CHECK", f"{save_path.stem}: {c.message}")
    return report


def _error(tag, msg):
    _say(logging.ERROR, tag, msg)


def get_stats(save_path: Path) -> SaveStats:
    return _report_from_bytes(save_path.read_bytes(), None).stats


# ----- edits -----

def set_level(save_path: Path, level: int):
    """Level_ = level (1..MAX_LEVEL) -> (old, new, backup)"""
    level = int(level)
    if not MIN_LEVEL <= level <= MAX_LEVEL:
        raise SaveEditorError(f"Level has to be between {MIN_LEVEL} and {MAX_LEVEL}.")
    info("EDIT", f"{save_path.stem}: set level -> {level}")

    def compute(cur):
        if LEVEL_PREFIX not in cur:
            raise SaveEditorError("No level field found in this save.")
        return {LEVEL_PREFIX: level}

    current, new, backup_path = _patch(save_path, [LEVEL_PREFIX], compute, "LevelEdit")
    return current[LEVEL_PREFIX].value, new[LEVEL_PREFIX], backup_path


def apply_max_level(save_path: Path, max_level: int = MAX_LEVEL):
    """sets the Level_ property to max_level. Returns (old, new, backup_path)"""
    return set_level(save_path, max_level)


def set_season_day(save_path: Path, day: int, tag: str = "DayEdit"):
    """move today forward to `day`, Day_2_ + Dayspassed_ together -> (old, new, backup)"""
    day = int(day)
    if not 1 <= day <= SEASON_LENGTH:
        raise SaveEditorError(f"The day has to be between 1 and {SEASON_LENGTH}.")
    info("EDIT", f"{save_path.stem}: move today forward to day {day} of the season")

    def compute(cur):
        d = cur.get(SEASON_DAY_PREFIX)
        if d is None:
            if DAYS_PASSED_PREFIX in cur:
                raise SaveEditorError("It's day 1 of the season. The game leaves the day out of the save on day 1, "
                                      "so it can't be changed yet. Sleep once in-game, then try again.")
            raise SaveEditorError("No season-day field in this save (a game update may have renamed it).")
        if not 1 <= d.value <= SEASON_LENGTH:
            raise SaveEditorError(f"Season day reads {d.value}, which isn't 1..{SEASON_LENGTH} -- not touching it.")
        if d.value == day:
            raise SaveEditorError(f"It's already day {day}. Sleep once in-game to start day {day + 1}.")
        if day < d.value:
            raise SaveEditorError(f"Days only go forward: today is day {d.value}. Going back would confuse the "
                                  "game's releases and rentals. Use ◀◀ REWIND to go back to an earlier save instead.")
        new = {SEASON_DAY_PREFIX: day}
        p = cur.get(DAYS_PASSED_PREFIX)
        if p is not None:
            new[DAYS_PASSED_PREFIX] = p.value + (day - d.value)
        else:
            warn("EDIT", "no days-played field found -- only the day changes")
        return new

    current, new, backup_path = _patch(save_path, [SEASON_DAY_PREFIX, DAYS_PASSED_PREFIX], compute, tag)
    return current[SEASON_DAY_PREFIX].value, new[SEASON_DAY_PREFIX], backup_path


def wake_up_on_day(save_path: Path, day: int):
    """the night before `day`, so one sleep lands on it -> (old, night before, backup)"""
    day = int(day)
    if not 2 <= day <= SEASON_LENGTH:
        raise SaveEditorError(f"Pick a day from 2 to {SEASON_LENGTH}. For day 1 of the next season, use "
                              "SKIP TO SEASON END and sleep.")
    info("EDIT", f"{save_path.stem}: set up the night before day {day} (sleep once in-game to wake up on it)")
    return set_season_day(save_path, day - 1)


def skip_to_season_end(save_path: Path):
    """today = day 28, the next sleep rolls into the next season -> (old, new, backup)"""
    info("EDIT", f"{save_path.stem}: skip to the last day of the season")
    return set_season_day(save_path, SEASON_LENGTH, tag="SeasonSkip")


MONEY_MODES = ("add", "remove", "set")


def change_money(save_path: Path, mode: str, amount_cents: int) -> MoneyResult:
    """money add / remove / set in cents. Money64_ required, StoreValue_ synced, never negative"""
    if mode not in MONEY_MODES:
        raise SaveEditorError(f"Unknown money mode {mode!r}.")
    amount_cents = int(amount_cents)
    if amount_cents < 0:
        raise SaveEditorError("Amount can't be negative.")
    if mode != "set" and amount_cents == 0:
        raise SaveEditorError("Amount must be more than $0.00.")
    info("EDIT", f"{save_path.stem}: {mode} money ${amount_cents / 100:,.2f}")
    amount = _raw(amount_cents)

    def compute(cur):
        m = cur.get(MONEY_PREFIX)
        if m is None:
            raise SaveEditorError(
                "This save has no money field yet. Brand-new saves get one after the first day -- "
                "play a bit, save, then try again."
            )
        old = m.value
        if mode == "add":
            new = old + amount
        elif mode == "remove":
            if amount > old:
                raise InsufficientFunds(_dollars(old), amount_cents / 100)
            new = old - amount
        else:
            new = amount
        out = {MONEY_PREFIX: new}
        d = cur.get(MONEY_DISPLAY_PREFIX)
        if d is not None:
            hi = _INT_LIMITS[d.width][1]
            shown = max(0, min(new, hi))
            if shown != new:
                warn("PATCH", f"menu preview capped at {shown:,} -- the field can't hold {new:,}; it's only a preview")
            if d.value != old:
                info("PATCH", f"menu preview had drifted ({d.value:,} vs real {old:,}) -- syncing it to the new total")
            out[MONEY_DISPLAY_PREFIX] = shown
        else:
            detail("PATCH", "no menu-preview field in this save -- only the real money changes")
        return out

    current, new, backup_path = _patch(save_path, [MONEY_PREFIX, MONEY_DISPLAY_PREFIX], compute, "MoneyEdit")
    display = None
    if MONEY_DISPLAY_PREFIX in new:
        display = (_dollars(current[MONEY_DISPLAY_PREFIX].value), _dollars(new[MONEY_DISPLAY_PREFIX]))
    return MoneyResult(mode, _dollars(current[MONEY_PREFIX].value), _dollars(new[MONEY_PREFIX]),
                       backup_path, display)


def add_money(save_path: Path, amount_dollars: float):
    """back-compat wrapper. Returns (old_dollars, new_dollars, backup_path)"""
    r = change_money(save_path, "add", round(amount_dollars * 100))
    return r.old, r.new, r.backup_path


def remove_money(save_path: Path, amount_dollars: float):
    r = change_money(save_path, "remove", round(amount_dollars * 100))
    return r.old, r.new, r.backup_path


def sync_money_display(save_path: Path):
    """StoreValue_ (menu preview) = Money64_ again -> (old $, new $, backup). needs both"""
    info("EDIT", f"{save_path.stem}: sync menu preview to real money")

    def compute(cur):
        if MONEY_PREFIX not in cur:
            raise SaveEditorError("This save has no money field -- nothing to sync.")
        if MONEY_DISPLAY_PREFIX not in cur:
            raise SaveEditorError("This save has no menu-preview field -- nothing to sync.")
        d = cur[MONEY_DISPLAY_PREFIX]
        target = cur[MONEY_PREFIX].value
        hi = _INT_LIMITS[d.width][1]
        if target > hi:
            warn("PATCH", f"real money is bigger than the preview field can hold -- preview set to its max")
            target = hi
        return {MONEY_DISPLAY_PREFIX: max(0, target)}

    current, new, backup_path = _patch(save_path, [MONEY_PREFIX, MONEY_DISPLAY_PREFIX], compute, "MoneySync")
    return _dollars(current[MONEY_DISPLAY_PREFIX].value), _dollars(new[MONEY_DISPLAY_PREFIX]), backup_path


# ----- rewind: listing / restoring backups -----

def list_backups(save_path: Path) -> list[BackupInfo]:
    """every backup of this slot, newest first: ours (_preX_stamp) + the game's (_backupN)"""
    out = []
    for when, f, tag in _editor_backups(save_path):
        try:
            size = f.stat().st_size
        except OSError:
            continue
        out.append(BackupInfo(f, "editor", TAG_LABELS.get(tag, f"before {tag}"), when, size))
    game_re = re.compile(_GAME_BACKUP_RE_TMPL.format(stem=re.escape(save_path.stem)), re.IGNORECASE)
    for f in save_path.parent.glob(f"{save_path.stem}_backup*.sav"):
        if not game_re.match(f.name):
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        out.append(BackupInfo(f, "game", "game's own autosave backup",
                              datetime.datetime.fromtimestamp(st.st_mtime), st.st_size))
    out.sort(key=lambda b: b.when, reverse=True)
    info("REWIND", f"{save_path.stem}: {len(out)} backup(s) on the shelf")
    return out


def restore_backup(save_path: Path, backup_path: Path) -> Path:
    """put a backup back. the current save is backed up first, so a rewind can be rewound"""
    backup_path = Path(backup_path)
    known = {b.path.resolve() for b in list_backups(save_path)}
    if backup_path.resolve() not in known:
        raise SaveEditorError(f"{backup_path.name} isn't a backup of {save_path.name}.")
    info("REWIND", f"rewinding {save_path.stem} to {backup_path.name}")
    data = backup_path.read_bytes()
    info("READ", f"read backup {backup_path.name} ({len(data):,} bytes, sha256 {_sha(data)[:12]})")
    if not data.startswith(GVAS_MAGIC):
        raise SaveEditorError(f"{backup_path.name} isn't an Unreal save file (no GVAS header).")

    safety = _backup(save_path, "Restore", protect=(backup_path,))
    _atomic_write(save_path, data)
    if _sha(save_path.read_bytes()) != _sha(data):
        raise SaveEditorError(f"Verification failed after the rewind. Your previous save is at {safety}.")
    info("VERIFY", f"live save now matches {backup_path.name} byte-for-byte  OK")
    return safety


# ----- tapes: export / import a slot -----

def export_slot(save_path: Path, dest: Path) -> Path:
    """pack one slot into a .zip "tape" with a small manifest (stats + sha256)"""
    dest = Path(dest)
    data = save_path.read_bytes()
    info("TAPE", f"recording {save_path.stem} ({_mb(len(data))}) to {dest.name}")
    report = _report_from_bytes(data, save_path.stem)
    s = report.stats
    manifest = {
        "format": TAPE_FORMAT,
        "format_version": 1,
        "slot": save_path.stem,
        "store_name": report.store_name,
        "exported_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "editor_version": EDITOR_VERSION,
        "size_bytes": len(data),
        "sha256": _sha(data),
        "level": s.level,
        "experience": s.experience,
        "money": s.money,
        "menu_preview": s.display_money,
    }
    tmp = dest.with_name(dest.name + ".rrtmp")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr(f"{save_path.stem}.sav", data)
            z.writestr("tape.json", json.dumps(manifest, indent=2))
        os.replace(tmp, dest)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise SaveEditorError(f"Couldn't write the tape: {e}") from e
    info("TAPE", f"tape saved: {dest} ({_mb(dest.stat().st_size)} compressed)")
    detail("TAPE", f"sha256 {manifest['sha256']}")
    return dest


def read_tape(path: Path) -> TapeInfo:
    """load a tape (.zip) or a raw .sav, checked to be a real retro rewind save"""
    path = Path(path)
    info("TAPE", f"loading {path.name}")
    manifest = None
    if path.suffix.lower() == ".sav":
        if path.stat().st_size > MAX_TAPE_BYTES:
            raise SaveEditorError("That file is far too big to be a save.")
        data = path.read_bytes()
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            savs = [i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".sav")]
            if len(savs) != 1:
                raise SaveEditorError(f"A tape should hold exactly one .sav file -- this one has {len(savs)}.")
            if savs[0].file_size > MAX_TAPE_BYTES:
                raise SaveEditorError("The save inside that tape is far too big.")
            data = z.read(savs[0])   # read into memory only -- nothing is extracted to disk
            detail("TAPE", f"inside: {savs[0].filename} ({len(data):,} bytes)")
            if "tape.json" in z.namelist() and z.getinfo("tape.json").file_size < 64 * 1024:
                try:
                    manifest = json.loads(z.read("tape.json").decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    warn("TAPE", "tape.json is unreadable -- ignoring it")
    else:
        raise SaveEditorError("Pick a .zip tape exported by this editor, or a .sav file.")

    if not data.startswith(GVAS_MAGIC):
        raise SaveEditorError("That isn't an Unreal save file (no GVAS header).")
    sha = _sha(data)
    if manifest and manifest.get("sha256") and manifest["sha256"] != sha:
        raise SaveEditorError("This tape is damaged: the save inside doesn't match its checksum.")
    report = _report_from_bytes(data, path.stem)
    if report.check("level") is None or report.check("level").status != "ok":
        raise SaveEditorError("That doesn't look like a Retro Rewind player save (no level field).")
    info("TAPE", f"tape OK: level {report.stats.level}, money "
                 f"{'$%s' % format(report.stats.money, ',.2f') if report.stats.money is not None else '-'}")
    return TapeInfo(path, data, manifest, report, sha)


def import_tape(tape: TapeInfo, saves_dir: Path, slot_number: int) -> tuple[Path, Path | None]:
    """a tape -> Player_Save<n>.sav, an existing slot is backed up first"""
    slot_number = int(slot_number)
    if slot_number < 1:
        raise SaveEditorError("Slot number must be 1 or higher.")
    target = Path(saves_dir) / f"Player_Save{slot_number}.sav"
    info("TAPE", f"importing {tape.source.name} -> {target.name}")
    backup = _backup(target, "Import") if target.exists() else None
    if backup is None:
        info("TAPE", f"{target.name} is a new slot -- nothing to back up")
    _atomic_write(target, tape.data)
    if _sha(target.read_bytes()) != tape.sha256:
        raise SaveEditorError(f"Verification failed after import." + (f" Previous save is at {backup}." if backup else ""))
    info("VERIFY", f"{target.name} matches the tape byte-for-byte  OK")
    return target, backup
