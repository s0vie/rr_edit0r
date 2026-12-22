"""mod manager (ue 5.4): .pak + lua mods + ue4ss. never deletes outside the game folder"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import uuid
import zipfile
from dataclasses import dataclass, field, asdict
from pathlib import Path

from save_editor import SaveEditorError, info, detail, warn

LIB_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "s0vie" / "RetroReEdit0r" / "mods"

PAK_EXTS = {".pak", ".utoc", ".ucas"}
UNSUPPORTED_ARCHIVES = {".7z", ".rar", ".tar", ".gz"}
MAX_EXTRACT_BYTES = 4 * 1024 ** 3
MAX_FILES = 50_000

# mods that ship inside UE4SS itself -- not shown in the list
UE4SS_BUILTINS = {
    "shared", "bpmodloadermod", "bpml_genericfunctions", "consolecommandsmod", "consoleenablermod",
    "cheatmanagerenablermod", "keybinds", "linetracemod", "splitscreenmod", "jsbluaprofilermod",
    "actordumpermod",
}


class ModError(SaveEditorError):
    pass


# ----- game layout -----

@dataclass
class GameLayout:
    install: Path
    project: Path          # <install>/<ProjectName>
    name: str
    win64: Path
    paks: Path
    ue4ss_dir: Path | None
    lua_mods: Path | None

    @property
    def mods_paks(self) -> Path:
        return self.paks / "~mods"

    @property
    def ue4ss_installed(self) -> bool:
        return self.ue4ss_dir is not None

    def describe_ue4ss(self) -> str:
        if not self.ue4ss_dir:
            return "not installed"
        return "installed (v3 layout)" if self.ue4ss_dir.name.lower() == "ue4ss" else "installed (v2 layout)"


def game_layout(install: Path) -> GameLayout:
    install = Path(install)
    exe = next(iter(install.glob("*/Binaries/Win64/*-Win64-Shipping.exe")), None)
    if exe is None:
        exe = next(iter(install.rglob("*-Win64-Shipping.exe")), None)
    if exe is None:
        raise ModError(f"Couldn't find the game's *-Win64-Shipping.exe under {install}.")
    win64 = exe.parent
    project = win64.parent.parent
    ue4ss_dir = lua = None
    if (win64 / "ue4ss" / "UE4SS.dll").exists():
        ue4ss_dir, lua = win64 / "ue4ss", win64 / "ue4ss" / "Mods"
    elif (win64 / "UE4SS.dll").exists():
        ue4ss_dir, lua = win64, win64 / "Mods"
    return GameLayout(install, project, exe.name[: -len("-Win64-Shipping.exe")], win64,
                      project / "Content" / "Paks", ue4ss_dir, lua)


# ----- library -----

@dataclass
class Mod:
    id: str
    name: str
    kind: str                 # pak | lua | loader
    source: str               # what was dropped
    added: str
    files: list[str]          # payload-relative paths (forward slashes)
    size: int
    enabled: bool = False
    deployed: list[str] = field(default_factory=list)   # absolute paths placed in the game
    managed: bool = True      # false = found in the game folder, not installed through the editor
    status: str = ""          # filled by list_mods: on / off / missing / external

    @property
    def folder(self) -> Path:
        return LIB_DIR / self.id

    @property
    def payload(self) -> Path:
        return self.folder / "payload"


def _manifest_path() -> Path:
    return LIB_DIR / "library.json"


def _load() -> list[Mod]:
    try:
        raw = json.loads(_manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    mods = []
    for d in raw.get("mods", []):
        try:
            d.pop("status", None)
            mods.append(Mod(**d))
        except TypeError:
            continue
    return mods


def _save(mods: list[Mod]):
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    data = {"format": "rr-mods", "version": 1,
            "mods": [{k: v for k, v in asdict(m).items() if k != "status"} for m in mods if m.managed]}
    tmp = _manifest_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, _manifest_path())


def _dir_size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def _rel_files(root: Path) -> list[str]:
    return sorted(f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file())


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


# ----- listing (library + what's already in the game) -----

def _is_base_pak(layout: GameLayout, f: Path) -> bool:
    if f.parent != layout.paks:
        return False
    n = f.name.lower()
    return n.startswith(layout.name.lower() + "-") or n.startswith("global.")


def list_mods(layout: GameLayout | None) -> list[Mod]:
    mods = _load()
    deployed = set()
    for m in mods:
        deployed.update(str(Path(p)).lower() for p in m.deployed)
        if m.enabled:
            missing = [p for p in m.deployed if not Path(p).exists()]
            m.status = "missing" if missing or not m.deployed else "on"
        else:
            m.status = "off"
    if layout is None:
        return mods

    # pak files already in the game that the editor didn't put there
    if layout.paks.exists():
        groups: dict[Path, list[Path]] = {}
        for f in layout.paks.rglob("*"):
            if f.is_file() and f.suffix.lower() in PAK_EXTS and not _is_base_pak(layout, f) \
                    and str(f).lower() not in deployed:
                groups.setdefault(f.with_suffix(""), []).append(f)
        for stem, files in sorted(groups.items()):
            mods.append(Mod(f"ext:{stem}", stem.name, "pak", "found in the game folder", "",
                            [f.name for f in files], sum(f.stat().st_size for f in files), True,
                            [str(f) for f in files], managed=False, status="external"))
    # lua mods already in the game
    if layout.lua_mods and layout.lua_mods.exists():
        for d in sorted(layout.lua_mods.iterdir()):
            if not d.is_dir() or d.name.lower() in UE4SS_BUILTINS or str(d).lower() in deployed:
                continue
            mods.append(Mod(f"ext:{d}", d.name, "lua", "found in the game folder", "",
                            _rel_files(d), _dir_size(d), (d / "enabled.txt").exists(), [str(d)],
                            managed=False, status="external"))
    return mods


# ----- installing dropped files -----

def _safe_extract(zip_path: Path, dest: Path):
    dest = dest.resolve()
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        if len(infos) > MAX_FILES:
            raise ModError(f"{zip_path.name} has too many files ({len(infos):,}).")
        for i in infos:
            name = i.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p]
            if not parts or name.startswith("/") or ".." in parts or ":" in parts[0]:
                raise ModError(f"{zip_path.name} contains an unsafe path ({i.filename}) -- refusing to unpack it.")
            target = dest.joinpath(*parts)
            if not _inside(target, dest):
                raise ModError(f"{zip_path.name} contains an unsafe path ({i.filename}) -- refusing to unpack it.")
            total += i.file_size
            if total > MAX_EXTRACT_BYTES:
                raise ModError(f"{zip_path.name} unpacks to more than 4 GB -- refusing.")
            if i.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    detail("MOD", f"unpacked {len(infos):,} entries from {zip_path.name}")


def _stage(item: Path, staging: Path) -> Path:
    """copy one dropped thing into staging/<n>. Returns the staged root"""
    root = staging / uuid.uuid4().hex[:8]
    root.mkdir(parents=True)
    suffix = item.suffix.lower()
    if item.is_dir():
        shutil.copytree(item, root / item.name)
        detail("MOD", f"copied folder {item.name} ({_dir_size(item):,} bytes)")
    elif suffix == ".zip":
        _safe_extract(item, root)
    elif suffix in UNSUPPORTED_ARCHIVES:
        raise ModError(f"{item.name}: .7z / .rar can't be opened here. Extract it first, then drop the folder.")
    elif suffix in PAK_EXTS:
        shutil.copy2(item, root / item.name)
    else:
        raise ModError(f"{item.name} isn't a mod file. Drop a .pak (with its .utoc/.ucas), a .zip, "
                       "or a mod folder.")
    return root


@dataclass
class _Found:
    kind: str
    name: str
    root: Path          # for loader/lua: folder to copy; for pak: unused
    files: list[Path]   # for pak: the pak files


def _classify(root: Path, default_name: str) -> list[_Found]:
    all_files = [f for f in root.rglob("*") if f.is_file()]
    lower = {f: f.relative_to(root).as_posix().lower() for f in all_files}
    claimed: set[Path] = set()
    found: list[_Found] = []

    # UE4SS itself
    dll = [f for f in all_files if f.name.lower() == "ue4ss.dll"]
    if dll:
        proxy = [f for f in all_files if f.name.lower() in ("dwmapi.dll", "xinput1_3.dll")]
        base = proxy[0].parent if proxy else dll[0].parent
        files = [f for f in all_files if _inside(f, base)]
        claimed.update(files)
        found.append(_Found("loader", "UE4SS (script loader)", base, files))

    # lua / C++ UE4SS mods
    roots = []
    for f in all_files:
        if f in claimed:
            continue
        l = lower[f]
        if l.endswith("scripts/main.lua") or l.endswith("dlls/main.dll"):
            roots.append(f.parent.parent)
    for r in sorted(set(roots), key=lambda p: len(p.parts)):
        if any(_inside(r, o) and r != o for o in roots):
            continue
        files = [f for f in all_files if _inside(f, r) and f not in claimed]
        claimed.update(files)
        # a zip with Scripts/ at its top is named after the zip
        found.append(_Found("lua", default_name if r == root else r.name, r, files))

    # paks
    paks = [f for f in all_files if f not in claimed and f.suffix.lower() in PAK_EXTS]
    if paks:
        names = [p.name.lower() for p in paks]
        if len(names) != len(set(names)):
            raise ModError("That drop has two pak files with the same name in different folders -- "
                           "install them one at a time.")
        found.append(_Found("pak", default_name, root, paks))
    return found


def install_paths(paths: list[Path], layout: GameLayout | None) -> list[Mod]:
    """add dropped files / folders / zips to the library + enable them -> the new mods"""
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    staging = LIB_DIR / ".staging" / uuid.uuid4().hex[:8]
    staging.mkdir(parents=True)
    added: list[Mod] = []
    try:
        loose_paks = [Path(p) for p in paths if Path(p).is_file() and Path(p).suffix.lower() in PAK_EXTS]
        others = [Path(p) for p in paths if Path(p) not in loose_paks]
        jobs: list[tuple[str, Path]] = []
        if loose_paks:
            # .pak + .utoc + .ucas dropped together are one mod
            root = staging / "loose"
            root.mkdir()
            for p in loose_paks:
                shutil.copy2(p, root / p.name)
            stems = sorted({p.stem for p in loose_paks if p.suffix.lower() == ".pak"} or {loose_paks[0].stem})
            jobs.append((stems[0] if len(stems) == 1 else f"{stems[0]} +{len(stems) - 1}", root))
        for item in others:
            info("MOD", f"reading {item.name}…")
            jobs.append((item.stem if item.is_file() else item.name, _stage(item, staging)))

        library = _load()
        for default_name, root in jobs:
            found = _classify(root, default_name)
            if not found:
                raise ModError(f"No mod files in {default_name}: expected a .pak, a UE4SS mod folder "
                               "(Scripts/main.lua) or UE4SS itself.")
            for fnd in found:
                mod = _add_to_library(library, fnd, default_name)
                info("MOD", f"added '{mod.name}' to the library ({mod.kind}, {len(mod.files)} file(s), "
                            f"{mod.size / 1048576:.2f} MB)")
                added.append(mod)
        _save(library)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    # loader first, so Lua mods in the same drop find UE4SS
    added.sort(key=lambda m: {"loader": 0, "pak": 1, "lua": 2}[m.kind])
    for mod in added:
        if layout is None:
            warn("MOD", f"'{mod.name}' is in the library but the game folder is unknown -- enable it later")
            continue
        try:
            enable(mod.id, layout)
        except ModError as e:
            warn("MOD", f"'{mod.name}' added but not enabled: {e}")
        if mod.kind == "loader":
            layout = game_layout(layout.install)
    return added


def _add_to_library(library: list[Mod], fnd: _Found, default_name: str) -> Mod:
    # same name + kind already in the library -> this is an update: replace it
    for old in [m for m in library if m.name.lower() == fnd.name.lower() and m.kind == fnd.kind]:
        if old.enabled:
            raise ModError(f"'{old.name}' is already installed and enabled. Disable it first to update it.")
        info("MOD", f"replacing the older copy of '{old.name}' in the library")
        shutil.rmtree(old.folder, ignore_errors=True)
        library.remove(old)

    mid = f"{re.sub(r'[^A-Za-z0-9_-]+', '_', fnd.name)[:40]}_{uuid.uuid4().hex[:6]}"
    payload = LIB_DIR / mid / "payload"
    payload.mkdir(parents=True)
    if fnd.kind == "pak":
        for f in fnd.files:
            shutil.copy2(f, payload / f.name)
    elif fnd.kind == "lua":
        shutil.copytree(fnd.root, payload / fnd.name)
    else:
        shutil.copytree(fnd.root, payload, dirs_exist_ok=True)
    mod = Mod(mid, fnd.name, fnd.kind, default_name, datetime.datetime.now().isoformat(timespec="seconds"),
              _rel_files(payload), _dir_size(payload))
    library.append(mod)
    return mod


# ----- enable / disable / uninstall -----

def _find(library: list[Mod], mod_id: str) -> Mod:
    m = next((m for m in library if m.id == mod_id), None)
    if m is None:
        raise ModError("That mod isn't in the library any more -- press REFRESH.")
    return m


def _mods_txt_set(layout: GameLayout, name: str, on: bool | None):
    """set '<name> : 1/0' in UE4SS's mods.txt, or remove the line (on=None)"""
    if not layout.lua_mods:
        return
    path = layout.lua_mods / "mods.txt"
    # never create mods.txt, ue4ss would skip its built-ins. enabled.txt is enough
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    pat = re.compile(rf"^\s*{re.escape(name)}\s*:\s*[01]\s*$", re.IGNORECASE)
    kept = [l for l in lines if not pat.match(l)]
    if on is not None:
        # keep UE4SS's own Keybinds line last, as its template does
        idx = next((i for i, l in enumerate(kept) if l.strip().lower().startswith("keybinds")), len(kept))
        kept.insert(idx, f"{name} : {1 if on else 0}")
    if kept != lines:
        path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        detail("MOD", f"mods.txt: {name} -> {'removed' if on is None else (1 if on else 0)}")


def enable(mod_id: str, layout: GameLayout) -> Mod:
    library = _load()
    mod = _find(library, mod_id)
    info("MOD", f"enabling '{mod.name}' ({mod.kind})")
    placed: list[str] = []
    try:
        if mod.kind == "pak":
            dest_dir = layout.mods_paks
            dest_dir.mkdir(parents=True, exist_ok=True)
            for rel in mod.files:
                dest = dest_dir / Path(rel).name
                if dest.exists() and str(dest) not in mod.deployed:
                    raise ModError(f"{dest.name} is already in ~mods (put there by something else).")
                shutil.copy2(mod.payload / rel, dest)
                placed.append(str(dest))
                detail("MOD", f"  + {dest}")
        elif mod.kind == "lua":
            if not layout.lua_mods:
                raise ModError("UE4SS isn't installed, and Lua mods need it. Turn UE4SS on at the top of "
                               "⚙ MODS first.")
            dest = layout.lua_mods / mod.name
            if dest.exists() and str(dest) not in mod.deployed:
                raise ModError(f"A mod folder called {mod.name} is already in UE4SS's Mods folder.")
            shutil.copytree(mod.payload / mod.name, dest, dirs_exist_ok=True)
            (dest / "enabled.txt").touch()
            _mods_txt_set(layout, mod.name, True)
            placed.append(str(dest))
            detail("MOD", f"  + {dest}\\ (with enabled.txt)")
        else:
            for rel in mod.files:
                dest = layout.win64 / rel
                if dest.exists() and str(dest) not in mod.deployed:
                    raise ModError("UE4SS is already installed in the game folder (not by the editor). "
                                   "Remove that copy first, or leave it and just add Lua mods.")
            for rel in mod.files:
                dest = layout.win64 / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(mod.payload / rel, dest)
                placed.append(str(dest))
            detail("MOD", f"  + {len(placed)} UE4SS file(s) in {layout.win64}")
    except Exception:
        for p in placed:          # roll back a half-finished enable
            _remove_path(Path(p), layout)
        raise
    mod.enabled = True
    mod.deployed = placed
    _save(library)
    info("MOD", f"'{mod.name}' is ON ({len(placed)} item(s) placed)")
    return mod


def _remove_path(p: Path, layout: GameLayout):
    if not _inside(p, layout.project):
        warn("MOD", f"refusing to delete {p} -- it's outside the game folder")
        return
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    elif p.exists():
        p.unlink()
    # tidy up empty folders the mod created (never the project folder itself)
    parent = p.parent
    while parent != layout.project and _inside(parent, layout.project) and parent.exists():
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def disable(mod_id: str, layout: GameLayout) -> Mod:
    library = _load()
    mod = _find(library, mod_id)
    info("MOD", f"disabling '{mod.name}'")
    if mod.kind == "lua":
        for p in mod.deployed:
            if Path(p).is_dir():
                # keep any settings the mod wrote while it was running
                shutil.rmtree(mod.payload / mod.name, ignore_errors=True)
                shutil.copytree(p, mod.payload / mod.name, ignore=shutil.ignore_patterns("enabled.txt"))
                mod.files = _rel_files(mod.payload)
                detail("MOD", "  copied the mod's current files back to the library")
        _mods_txt_set(layout, mod.name, None)
    for p in mod.deployed:
        _remove_path(Path(p), layout)
        detail("MOD", f"  - {p}")
    mod.enabled = False
    mod.deployed = []
    _save(library)
    info("MOD", f"'{mod.name}' is OFF (kept in the library)")
    return mod


def adopt(mod: Mod, layout: GameLayout) -> Mod:
    """take a mod found in the game folder into the library, so it can be switched off + on"""
    library = _load()
    mid = f"{re.sub(r'[^A-Za-z0-9_-]+', '_', mod.name)[:40]}_{uuid.uuid4().hex[:6]}"
    payload = LIB_DIR / mid / "payload"
    payload.mkdir(parents=True)
    if mod.kind == "pak":
        for p in mod.deployed:
            shutil.copy2(p, payload / Path(p).name)
    else:
        src = Path(mod.deployed[0])
        shutil.copytree(src, payload / src.name, ignore=shutil.ignore_patterns("enabled.txt"))
    new = Mod(mid, mod.name, mod.kind, "adopted from the game folder",
              datetime.datetime.now().isoformat(timespec="seconds"), _rel_files(payload), _dir_size(payload),
              enabled=True, deployed=list(mod.deployed))
    library.append(new)
    _save(library)
    info("MOD", f"adopted '{mod.name}' into the library")
    return new


# ----- ue4ss: one click, a pinned official build -----
# 3.0.1 experimental from re-ue4ss's github, pinned by size + sha256 (a moved tag is refused)
UE4SS_BUILD = "3.0.1-1212"
UE4SS_FILE = "UE4SS_v3.0.1-1212-gd4aebbf0.zip"
UE4SS_URLS = [f"https://github.com/UE4SS-RE/RE-UE4SS/releases/download/{tag}/{UE4SS_FILE}"
              for tag in ("experimental-latest", "experimental2")]
UE4SS_SIZE = 8_756_935
UE4SS_SHA256 = "8196a66237dcd116051ce101659c7a73f0807cba8818dc2f798017f80a566039"
UE4SS_PAGE = "https://github.com/UE4SS-RE/RE-UE4SS/releases/tag/experimental-latest"


def ue4ss_entry(mods: list[Mod]) -> Mod | None:
    """the UE4SS copy in the editor's library, if there is one"""
    return next((m for m in mods if m.kind == "loader" and m.managed), None)


def ue4ss_state(layout: GameLayout | None, mods: list[Mod]) -> str:
    """none / off / on / missing (library copy) or manual (installed by hand)"""
    lib = ue4ss_entry(mods)
    if lib:
        return lib.status or ("on" if lib.enabled else "off")
    if layout and layout.ue4ss_installed:
        return "manual"
    return "none"


def _sha256(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_ue4ss() -> Path:
    import urllib.request
    from save_editor import EDITOR_VERSION
    dl = LIB_DIR / ".downloads"
    dl.mkdir(parents=True, exist_ok=True)
    dest = dl / UE4SS_FILE
    if dest.exists() and dest.stat().st_size == UE4SS_SIZE and _sha256(dest) == UE4SS_SHA256:
        info("MOD", f"UE4SS {UE4SS_BUILD} already downloaded, checksum OK")
        return dest
    last: Exception | None = None
    for url in UE4SS_URLS:
        tmp = dest.with_suffix(".part")
        info("MOD", f"downloading UE4SS {UE4SS_BUILD} ({UE4SS_SIZE / 1048576:.1f} MB) from {url}")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"RetroReEdit0r/{EDITOR_VERSION}"})
            n = 0
            with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as out:
                while chunk := r.read(1 << 16):
                    n += len(chunk)
                    if n > UE4SS_SIZE:
                        raise ModError("the download is bigger than the pinned UE4SS build")
                    out.write(chunk)
            got = _sha256(tmp)
            if n != UE4SS_SIZE or got != UE4SS_SHA256:
                raise ModError(f"checksum mismatch (got {got[:16]}…) -- not the pinned UE4SS build")
            os.replace(tmp, dest)
            info("MOD", f"downloaded {n:,} bytes, sha256 OK")
            return dest
        except (OSError, ModError) as e:     # URLError / HTTPError are OSErrors
            last = e
            warn("MOD", f"download failed: {e}")
            tmp.unlink(missing_ok=True)
    raise ModError(f"Couldn't download UE4SS ({last}). You can get {UE4SS_FILE} yourself from "
                   f"{UE4SS_PAGE} and drop the zip onto this window instead.")


def _ue4ss_console_on(root: Path):
    """ConsoleEnabled = 1, like the nexus ue4ss guide (mod keybinds + output need it)"""
    for ini in root.rglob("UE4SS-settings.ini"):
        data = ini.read_bytes()
        new = re.sub(rb"(?m)^([ \t]*ConsoleEnabled[ \t]*=[ \t]*)0", rb"\g<1>1", data)
        if new != data:
            ini.write_bytes(new)
            detail("MOD", f"  {ini.name}: ConsoleEnabled = 1")


def install_ue4ss(layout: GameLayout) -> Mod:
    """download the pinned UE4SS build, add it to the library and switch it on"""
    if layout.ue4ss_installed:
        raise ModError("UE4SS is already in the game folder.")
    zip_path = _download_ue4ss()
    staging = LIB_DIR / ".staging" / uuid.uuid4().hex[:8]
    try:
        folder = staging / f"UE4SS_v{UE4SS_BUILD}"
        folder.mkdir(parents=True)
        _safe_extract(zip_path, folder)
        _ue4ss_console_on(folder)
        added = install_paths([folder], layout)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    mod = next((m for m in _load() if m.id in {a.id for a in added} and m.kind == "loader"), None)
    if mod is None or not mod.enabled:
        raise ModError("UE4SS was downloaded into the library but couldn't be switched on -- the console says why.")
    return mod


def ensure_ue4ss(layout: GameLayout) -> GameLayout:
    """ue4ss for co-op / the light mod: library copy on, else download (game closed) -> the fresh layout"""
    if layout.ue4ss_installed:
        return layout
    lib = ue4ss_entry(list_mods(layout))
    if lib:
        enable(lib.id, layout)
    else:
        install_ue4ss(layout)
    layout = game_layout(layout.install)
    if not layout.lua_mods:
        raise ModError("UE4SS was installed but can't be found in the game folder -- see the console.")
    return layout


def uninstall(mod: Mod, layout: GameLayout | None):
    if not mod.managed:
        if layout is None:
            raise ModError("Game folder unknown.")
        for p in mod.deployed:
            _remove_path(Path(p), layout)
        if mod.kind == "lua":
            _mods_txt_set(layout, mod.name, None)
        info("MOD", f"deleted '{mod.name}' from the game folder")
        return
    if mod.enabled:
        if layout is None:
            raise ModError("Game folder unknown -- can't remove the enabled copy.")
        disable(mod.id, layout)
    library = _load()
    library = [m for m in library if m.id != mod.id]
    shutil.rmtree(LIB_DIR / mod.id, ignore_errors=True)
    _save(library)
    info("MOD", f"uninstalled '{mod.name}' (removed from the library)")
