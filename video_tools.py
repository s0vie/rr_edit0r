"""custom tv videos: one library video, converted + swapped in as RR_Channel_Public.mp4"""
from __future__ import annotations

import datetime
import filecmp
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, asdict, fields
from pathlib import Path

from save_editor import SaveEditorError, info, detail

APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "s0vie" / "RetroReEdit0r"
VIDEO_DIR = APP_DIR / "videos"
ORIGINALS_DIR = VIDEO_DIR / "_originals"
PREVIEW_DIR = VIDEO_DIR / "_preview"
SEGMENT_DIR = VIDEO_DIR / "_segments"
CHANNELS_JSON = VIDEO_DIR / "channels.json"
PUBLIC_JSON = VIDEO_DIR / "public.json"
PUBLIC = "Public"
SEG_VERSION = 1                 # bump to throw away every cached segment
BIN_DIR = APP_DIR / "bin"
YTDL_BIN = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "s0vie" / "yt_dl" / "bin"

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".gif"}
SIZE = 512                      # the game's channel videos are all 512x512
MAX_FPS = 30
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TOOL_ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
TMP_SUFFIX = ".rr_tmp.mp4"


class VideoError(SaveEditorError):
    pass


class Canceled(VideoError):
    def __init__(self):
        super().__init__("Stopped.")


# ----- tools -----

def _bundle_bin() -> Path | None:
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "bin" if base else None


def _first(*cands) -> Path | None:
    for c in cands:
        if c and Path(c).is_file():
            return Path(c)
    return None


def find_ffmpeg() -> Path | None:
    b = _bundle_bin()
    return _first(b and b / "ffmpeg.exe", BIN_DIR / "ffmpeg.exe", shutil.which("ffmpeg"))


def find_ytdlp() -> Path | None:
    # reuse the yt_dl app's self-updating copy in appdata if it's there
    b = _bundle_bin()
    return _first(b and b / "yt-dlp.exe", BIN_DIR / "yt-dlp.exe", YTDL_BIN / "yt-dlp.exe", shutil.which("yt-dlp"))


# ----- get video tools: official builds, sha256-checked -----
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
YTDLP_SUMS = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS"
# btbn 8.1 gpl (libx264 for the tv's h264), shared = half the static download
FFMPEG_ZIP = "ffmpeg-n8.1-latest-win64-gpl-shared-8.1.zip"
FFMPEG_URL = f"https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/{FFMPEG_ZIP}"
FFMPEG_SUMS = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/checksums.sha256"


def _http(url: str):
    import urllib.request
    from save_editor import EDITOR_VERSION
    req = urllib.request.Request(url, headers={"User-Agent": f"RetroReEdit0r/{EDITOR_VERSION}"})
    return urllib.request.urlopen(req, timeout=30)


def _sums(url: str) -> dict[str, str]:
    with _http(url) as r:
        text = r.read().decode("utf-8", "replace")
    return {m.group(2): m.group(1).lower()
            for m in re.finditer(r"^([0-9a-fA-F]{64})\s+\*?(\S+)\s*$", text, re.M)}


def _fetch(url: str, dest: Path, what: str, progress, cancel, part: tuple[float, float]) -> str:
    """stream url to dest -> sha256. part = (start, share) of the progress bar"""
    import hashlib
    h = hashlib.sha256()
    with _http(url) as r, open(dest, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while chunk := r.read(1 << 16):
            if cancel is not None and cancel.is_set():
                raise Canceled()
            out.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if progress and total:
                progress(part[0] + part[1] * got / total, f"{what} {got / 1048576:.0f} / {total / 1048576:.0f} MB")
    return h.hexdigest()


def _verified(url: str, sums_url: str, name: str, dest: Path, what: str, progress, cancel, part) -> Path:
    # latest can move mid-download: one retry with fresh checksums
    for attempt in (1, 2):
        sums = _sums(sums_url)
        if name not in sums:
            raise VideoError(f"{name} isn't listed in its release's checksum file -- not installing it.")
        got = _fetch(url, dest, what, progress, cancel, part)
        if got == sums[name]:
            info("VIDEO", f"{name}: sha256 OK")
            return dest
        info("VIDEO", f"{name}: checksum didn't match (attempt {attempt}), the release may have just updated")
    dest.unlink(missing_ok=True)
    raise VideoError(f"{name} didn't match its published checksum twice -- not installing it.")


def install_tools(progress=None, cancel: threading.Event | None = None) -> tuple[Path, Path]:
    """download yt-dlp + ffmpeg into BIN_DIR. Returns (ffmpeg, yt-dlp)"""
    import zipfile
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    tmp = BIN_DIR / ".download"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        info("VIDEO", f"downloading yt-dlp from {YTDLP_URL}")
        y = _verified(YTDLP_URL, YTDLP_SUMS, "yt-dlp.exe", tmp / "yt-dlp.exe", "yt-dlp", progress, cancel,
                      (0.0, 0.2))
        info("VIDEO", f"downloading ffmpeg from {FFMPEG_URL}")
        z = _verified(FFMPEG_URL, FFMPEG_SUMS, FFMPEG_ZIP, tmp / FFMPEG_ZIP, "ffmpeg", progress, cancel,
                      (0.2, 0.75))
        if progress:
            progress(0.96, "unpacking ffmpeg")
        unpacked = tmp / "ffmpeg"
        unpacked.mkdir()
        with zipfile.ZipFile(z) as zf:
            for m in zf.infolist():
                parts = m.filename.replace("\\", "/").split("/")
                # only bin/ffmpeg.exe + its dlls, flattened
                if len(parts) == 3 and parts[1] == "bin" and (parts[2] == "ffmpeg.exe" or parts[2].endswith(".dll")):
                    with zf.open(m) as src, open(unpacked / parts[2], "wb") as out:
                        shutil.copyfileobj(src, out)
        if not (unpacked / "ffmpeg.exe").is_file():
            raise VideoError("The ffmpeg download didn't contain bin/ffmpeg.exe.")
        for f in unpacked.iterdir():
            os.replace(f, BIN_DIR / f.name)
        os.replace(y, BIN_DIR / "yt-dlp.exe")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if progress:
        progress(1.0, "done")
    info("VIDEO", f"video tools installed in {BIN_DIR}")
    return BIN_DIR / "ffmpeg.exe", BIN_DIR / "yt-dlp.exe"


def tool_version(exe: Path | None, ffmpeg=False) -> str:
    if not exe:
        return ""
    try:
        r = subprocess.run([str(exe), "-version" if ffmpeg else "--version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WINDOW, env=TOOL_ENV)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = r.stdout.strip()
    if ffmpeg:
        m = re.search(r"ffmpeg version (\S+)", out)
        return m.group(1) if m else "?"
    return out.splitlines()[-1] if out else ""


def _kill(proc):
    if proc and proc.poll() is None:
        # yt-dlp.exe is a launcher + child process, so kill the whole tree
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, creationflags=NO_WINDOW)


def _run(cmd, on_line=None, cancel: threading.Event | None = None, err_lines=None):
    """run a tool, stdout lines -> on_line, stderr collected. Canceled or the returncode"""
    detail("CMD", subprocess.list2cmdline([Path(cmd[0]).name] + [str(c) for c in cmd[1:]]))
    proc = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=TOOL_ENV, bufsize=1)
    errs = err_lines if err_lines is not None else []

    def pump():
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                errs.append(line)
                detail("TOOL", line)
    t = threading.Thread(target=pump, daemon=True)
    t.start()
    watcher = None
    if cancel is not None:
        def watch():
            while proc.poll() is None:
                if cancel.wait(0.2):
                    _kill(proc)
                    return
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    for line in proc.stdout:
        if on_line:
            on_line(line.rstrip("\n"))
    proc.wait()
    t.join(2)
    if cancel is not None and cancel.is_set():
        raise Canceled()
    return proc.returncode


def _need_ffmpeg() -> Path:
    ff = find_ffmpeg()
    if not ff:
        raise VideoError("ffmpeg wasn't found. It's needed to convert videos for the game.")
    return ff


# ----- probing -----

@dataclass
class Probe:
    duration: float | None
    width: int | None
    height: int | None
    fps: float | None
    has_audio: bool


def probe(path: Path) -> Probe:
    ff = _need_ffmpeg()
    r = subprocess.run([str(ff), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60, creationflags=NO_WINDOW)
    txt = r.stderr
    dur = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    w = h = fps = None
    for line in txt.splitlines():
        if "Video:" in line and w is None:
            m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if m:
                w, h = int(m.group(1)), int(m.group(2))
            m = re.search(r"(\d+(?:\.\d+)?) fps", line)
            if m:
                fps = float(m.group(1))
    if w is None:
        raise VideoError(f"{path.name} doesn't look like a video ffmpeg can read.")
    return Probe(dur, w, h, fps, "Audio:" in txt)


# ----- effects -----

@dataclass
class Effects:
    """every amount 0..1. frame: fit (letterbox), fill (crop square), tv43 (crop 4:3 + letterbox)"""
    soft: float = 0.0        # low-res tape blur
    bleed: float = 0.0       # red/blue color smear
    faded: float = 0.0       # washed-out warm 80s color
    static: float = 0.0      # moving snow
    scanlines: float = 0.0
    curve: float = 0.0       # tube bulge
    vignette: float = 0.0    # dark corners
    audio: float = 0.0       # tinny TV speaker + hiss
    frame: str = "fit"

    @classmethod
    def from_dict(cls, d) -> "Effects":
        names = {f.name for f in fields(cls)}
        e = cls(**{k: v for k, v in (d or {}).items() if k in names})
        for f in fields(cls):
            if f.name != "frame":
                setattr(e, f.name, max(0.0, min(1.0, float(getattr(e, f.name)))))
        if e.frame not in ("fit", "fill", "tv43"):
            e.frame = "fit"
        return e


PRESETS = {
    "CLEAN":      Effects(),
    "VHS TAPE":   Effects(soft=0.55, bleed=0.6, faded=0.5, static=0.2, scanlines=0.2, curve=0.0, vignette=0.3, audio=0.35),
    "OLD CRT":    Effects(soft=0.3, bleed=0.25, faded=0.2, static=0.1, scanlines=0.65, curve=0.6, vignette=0.6, audio=0.3),
    "BAD SIGNAL": Effects(soft=0.6, bleed=0.85, faded=0.65, static=0.8, scanlines=0.35, curve=0.25, vignette=0.4, audio=0.7),
}

EFFECT_LABELS = (
    ("soft", "TAPE BLUR"), ("bleed", "COLOR BLEED"), ("faded", "FADED COLOR"), ("static", "STATIC"),
    ("scanlines", "SCANLINES"), ("curve", "TUBE CURVE"), ("vignette", "DARK CORNERS"), ("audio", "TINNY AUDIO"),
)


def video_filter(e: Effects, src_fps: float | None = None, const_fps=False) -> str:
    """the effect chain minus the scanlines (_graph overlays them once, way faster)"""
    S = SIZE
    v = []
    if e.frame == "fill":
        v.append(f"scale={S}:{S}:force_original_aspect_ratio=increase,crop={S}:{S}")
    else:
        if e.frame == "tv43":
            v.append("crop='min(iw,ih*4/3)':'min(ih,iw*3/4)'")
        v.append(f"scale={S}:{S}:force_original_aspect_ratio=decrease:force_divisible_by=2")
        v.append(f"pad={S}:{S}:(ow-iw)/2:(oh-ih)/2:black")
    v.append("setsar=1")
    if e.soft > 0:
        # VHS loses much more horizontal detail than vertical
        lw = max(96, int(S * (1 - 0.78 * e.soft)) // 2 * 2)
        lh = max(160, int(S * (1 - 0.45 * e.soft)) // 2 * 2)
        v.append(f"scale={lw}:{lh}:flags=area,scale={S}:{S}:flags=bilinear")
    if e.faded > 0:
        f = e.faded
        v.append(f"eq=saturation={1 - 0.55 * f:.3f}:contrast={1 - 0.22 * f:.3f}:brightness={0.03 * f:.3f}"
                 f":gamma_r={1 + 0.12 * f:.3f}:gamma_g={1 + 0.02 * f:.3f}:gamma_b={1 - 0.12 * f:.3f}")
    if e.bleed > 0:
        px = 1 + round(3 * e.bleed)
        v.append(f"rgbashift=rh={px}:bh={-px}")
    if e.curve > 0:
        k = 0.30 * e.curve
        v.append(f"lenscorrection=cx=0.5:cy=0.5:k1={k:.3f}:k2={k / 2:.3f}")
    if e.vignette > 0:
        v.append(f"vignette=angle={0.25 + 0.75 * e.vignette:.3f}")
    if const_fps or (src_fps and src_fps > MAX_FPS + 0.5):
        # segments that get joined all need the same frame rate
        v.append(f"fps={MAX_FPS}")
    v.append("format=yuv420p")
    return ",".join(v)


def _video_graph(e: Effects, fps: float | None, const_fps=False) -> str:
    chain = video_filter(e, fps, const_fps)
    noise = f"noise=alls={int(6 + 44 * e.static)}:allf=t+u," if e.static > 0 else ""
    if e.scanlines <= 0:
        return f"[0:v]{chain}" + (f",{noise[:-1]}" if noise else "") + "[v]"
    alpha = int(255 * (0.12 + 0.55 * e.scanlines))
    lines = (f"color=c=black:s={SIZE}x{SIZE}:d=1,format=yuva420p,"
             f"geq=lum=0:cb=128:cr=128:a='if(eq(mod(Y\\,3)\\,0)\\,{alpha}\\,0)',loop=-1:1:0[sl]")
    return (f"{lines};[0:v]{chain}[m];[m][sl]overlay=shortest=1:format=yuv420,{noise}format=yuv420p[v]")


def _graph(e: Effects, p: Probe, video_only=False, const_fps=False) -> str:
    g = _video_graph(e, p.fps, const_fps)
    if video_only:
        return g
    if not p.has_audio:
        return g + ";anullsrc=r=48000:cl=stereo[a]"
    a = "aresample=48000,aformat=channel_layouts=stereo"
    if e.audio <= 0:
        return g + f";[0:a]{a}[a]"
    hp = int(80 + 520 * e.audio)
    lp = int(16000 - 12500 * e.audio)
    hiss = 0.002 + 0.02 * e.audio
    return (g + f";[0:a]{a},highpass=f={hp},lowpass=f={lp}[a0]"
                f";anoisesrc=c=pink:r=48000:a={hiss:.4f},aformat=channel_layouts=stereo[n]"
                f";[a0][n]amix=inputs=2:duration=first:normalize=0[a]")


# ----- library -----

@dataclass
class Video:
    id: str
    name: str
    source: str          # url or original file path
    added: str
    file: str            # file name inside the video's folder
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    fx: dict | None = None    # this video's own effects (None = not set yet)
    preset: str = ""

    @property
    def folder(self) -> Path:
        return VIDEO_DIR / self.id

    @property
    def path(self) -> Path:
        return self.folder / self.file

    @property
    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    @property
    def from_web(self) -> bool:
        return self.source.startswith(("http://", "https://"))


def _save_meta(v: Video):
    (v.folder / "video.json").write_text(json.dumps(asdict(v), indent=2), encoding="utf-8")


def set_video_effects(v: Video, e: Effects, preset: str):
    v.fx, v.preset = dict(e.__dict__), preset
    _save_meta(v)


def list_videos() -> list[Video]:
    out = []
    if not VIDEO_DIR.is_dir():
        return out
    names = {f.name for f in fields(Video)}
    for d in VIDEO_DIR.iterdir():
        meta = d / "video.json"
        if d.name.startswith("_") or not meta.is_file():
            continue
        try:
            v = Video(**{k: val for k, val in json.loads(meta.read_text(encoding="utf-8")).items() if k in names})
        except (ValueError, TypeError, OSError):
            continue
        if v.path.is_file():
            out.append(v)
    out.sort(key=lambda v: v.added, reverse=True)
    return out


def _new_folder() -> tuple[str, Path]:
    vid = uuid.uuid4().hex[:10]
    d = VIDEO_DIR / vid
    d.mkdir(parents=True, exist_ok=True)
    return vid, d


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def import_file(src: Path) -> Video:
    src = Path(src)
    if src.suffix.lower() not in VIDEO_EXTS:
        raise VideoError(f"{src.name} isn't a video file the editor knows ({', '.join(sorted(VIDEO_EXTS))}).")
    p = probe(src)
    vid, d = _new_folder()
    dst = d / f"source{src.suffix.lower()}"
    info("VIDEO", f"importing {src.name} ({src.stat().st_size / 1048576:.1f} MB) into the library")
    shutil.copyfile(src, dst)
    v = Video(vid, src.stem, str(src), _now(), dst.name, p.duration, p.width, p.height)
    _save_meta(v)
    info("VIDEO", f"added '{v.name}' ({_fmt_dur(p.duration)}, {p.width}x{p.height})")
    return v


def delete_video(v: Video):
    if v.folder.parent != VIDEO_DIR or v.folder.name.startswith("_"):
        raise VideoError("Refusing to delete something outside the video library.")
    shutil.rmtree(v.folder, ignore_errors=True)
    info("VIDEO", f"deleted '{v.name}' from the library")


def looks_like_url(text: str) -> bool:
    return bool(re.match(r"^https?://\S+$", text.strip()))


_PRG = ("download:PRG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
        "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s")


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def download(url: str, progress=None, cancel: threading.Event | None = None) -> Video:
    """download a video (anything yt-dlp handles) into the library. progress(frac|None, text)"""
    yt = find_ytdlp()
    if not yt:
        raise VideoError("yt-dlp wasn't found, so links can't be downloaded. Add a video file instead.")
    ff = _need_ffmpeg()
    vid, d = _new_folder()
    title, dur, final = None, None, None
    stream = [1, 0.0]     # which stream (video, then audio) and the last byte count seen

    def on_line(line):
        nonlocal title, dur, final
        if line.startswith("RRINFO|"):
            body = line[len("RRINFO|"):]
            t, _, ds = body.rpartition("|")
            title, dur = t or body, _num(ds)
            info("VIDEO", f"found '{title}' ({_fmt_dur(dur)})")
        elif line.startswith("RRFILE|"):
            final = line[len("RRFILE|"):].strip()
        elif line.startswith("PRG|"):
            p = line.split("|")
            if len(p) >= 6:
                got, total, est, speed, eta = _num(p[1]), _num(p[2]), _num(p[3]), _num(p[4]), _num(p[5])
                total = total or est
                if got is not None:
                    if got < stream[1] * 0.5:
                        stream[0] += 1     # the byte count restarted: next stream
                    stream[1] = got
                frac = got / total if got and total else None
                mb = lambda b: f"{b / 1048576:.1f}"
                parts = [("video" if stream[0] == 1 else "audio") + " stream"]
                if got and total:
                    parts.append(f"{mb(got)} / {mb(total)} MB")
                if speed:
                    parts.append(f"{mb(speed)} MB/s")
                if eta is not None and frac is not None and frac < 1:
                    parts.append(f"about {_fmt_dur(eta)} left")
                if progress:
                    progress(frac, " · ".join(parts))
        elif line.strip():
            detail("YTDLP", line.strip())

    info("VIDEO", f"downloading {url}")
    if progress:
        progress(None, "asking YouTube for the video…")
    cmd = [yt, "--no-color", "--newline", "--no-playlist", "--progress", "--progress-template", _PRG,
           # the tv shows 512x512: 480p is plenty, h264 decodes fastest
           "-f", "bv*[height<=480][vcodec^=avc1]+ba/bv*[height<=480]+ba/b[height<=480]/bv*+ba/b",
           "--merge-output-format", "mkv", "--ffmpeg-location", str(ff.parent),
           "--retries", "5", "--fragment-retries", "10", "--no-mtime", "--no-part",
           "-o", str(d / "source.%(ext)s"),
           "--print", "before_dl:RRINFO|%(title)s|%(duration)s",
           "--print", "after_move:RRFILE|%(filepath)s", url]
    errs = []
    try:
        code = _run(cmd, on_line, cancel, errs)
    except Canceled:
        shutil.rmtree(d, ignore_errors=True)
        raise
    path = Path(final) if final else next((f for f in d.iterdir() if f.name.startswith("source.")), None)
    if code != 0 or not path or not path.is_file():
        shutil.rmtree(d, ignore_errors=True)
        msg = next((e for e in reversed(errs) if e.lower().startswith("error")), f"yt-dlp exited with code {code}")
        raise VideoError("The download didn't work: " + msg.replace("ERROR: ", ""))
    p = probe(path)
    v = Video(vid, title or "video", url, _now(), path.name, p.duration or dur, p.width, p.height)
    _save_meta(v)
    info("VIDEO", f"downloaded '{v.name}' ({path.stat().st_size / 1048576:.1f} MB, {p.width}x{p.height})")
    return v


def _fmt_dur(s) -> str:
    if not s:
        return "?:??"
    s = int(round(s))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


fmt_duration = _fmt_dur


# ----- rendering -----

# bitrate cap (the game's channels: 0.4-10 mbps). uncapped static made a 3.5 min clip 470 mb
_RATE = ["-maxrate", "3M", "-bufsize", "6M"]
_ENC_ARGS = {
    "libx264":    ["-preset", "veryfast", "-crf", "21", *_RATE],
    "h264_nvenc": ["-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "2M", *_RATE],
    "h264_amf":   ["-quality", "speed", "-rc", "vbr_peak", "-b:v", "2M", *_RATE],
    "h264_qsv":   ["-preset", "veryfast", "-b:v", "2M", *_RATE],
}
ENCODER_NAMES = {"libx264": "CPU (x264)", "h264_nvenc": "NVIDIA GPU (NVENC)", "h264_amf": "AMD GPU (AMF)",
                 "h264_qsv": "Intel GPU (Quick Sync)"}
_gpu_cache: list = []


def gpu_encoder() -> str | None:
    """first hardware h264 encoder that works on this pc (tested once, cached)"""
    if _gpu_cache:
        return _gpu_cache[0]
    found = None
    ff = find_ffmpeg()
    if ff:
        for enc in ("h264_nvenc", "h264_amf", "h264_qsv"):
            try:
                r = subprocess.run([str(ff), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                                    "-i", f"color=s={SIZE}x{SIZE}:d=0.2", "-c:v", enc, "-f", "null", "-"],
                                   capture_output=True, timeout=20, creationflags=NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0:
                found = enc
                break
    _gpu_cache.append(found)
    detail("VIDEO", f"hardware encoder: {ENCODER_NAMES.get(found, 'none found, using the CPU')}")
    return found


def render(src: Path, out: Path, e: Effects, progress=None, cancel=None, start: float | None = None,
           length: float | None = None, fast=False, use_gpu=True, encoders: list[str] | None = None,
           const_fps=False, label="converting"):
    """src -> 512x512 h264 / aac mp4, effects baked in. gpu first, cpu fallback -> the encoder"""
    ff = _need_ffmpeg()
    p = probe(src)
    total = length or ((p.duration - (start or 0)) if p.duration else None)
    if encoders is None:
        gpu = gpu_encoder() if use_gpu else None
        encoders = [gpu, "libx264"] if gpu else ["libx264"]
    for n, enc in enumerate(encoders):
        cmd = [ff, "-hide_banner", "-nostats", "-loglevel", "error", "-y", "-progress", "pipe:1"]
        if start:
            cmd += ["-ss", f"{start:.2f}"]
        cmd += ["-i", src]
        if length:
            cmd += ["-t", f"{length:.2f}"]
        enc_args = list(_ENC_ARGS[enc])
        if fast and enc == "libx264":
            enc_args[1] = "ultrafast"
        cmd += ["-filter_complex", _graph(e, p, const_fps=const_fps), "-map", "[v]", "-map", "[a]",
                "-c:v", enc, *enc_args, "-profile:v", "high", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart"]
        if not p.has_audio and total:
            cmd += ["-t", f"{total:.2f}"]
        cmd += ["-f", "mp4", out]
        fields_ = {}
        who = "GPU" if enc != "libx264" else "CPU"

        def on_line(line):
            k, _, val = line.strip().partition("=")
            fields_[k] = val
            if k == "progress" and progress:
                t = (_num(fields_.get("out_time_us")) or 0) / 1e6
                frac = 1.0 if val == "end" else (min(1.0, t / total) if total else None)
                spd = fields_.get("speed", "").strip()
                eta = ""
                sp = _num(spd.rstrip("x")) if spd else None
                if sp and total and val != "end":
                    eta = f" · about {_fmt_dur(max(0.0, total - t) / sp)} left"
                progress(frac, f"{label} on the {who} · {_fmt_dur(t)} / {_fmt_dur(total)}"
                               + (f" · {spd}" if spd else "") + eta)

        info("VIDEO", f"encoding with {ENCODER_NAMES[enc]}")
        errs = []
        try:
            code = _run(cmd, on_line, cancel, errs)
        except Canceled:
            Path(out).unlink(missing_ok=True)
            raise
        if code == 0 and Path(out).is_file():
            return enc
        Path(out).unlink(missing_ok=True)
        if n + 1 < len(encoders):
            info("VIDEO", f"{ENCODER_NAMES[enc]} failed ({errs[-1] if errs else code}) -- trying the CPU instead")
            continue
        raise VideoError("ffmpeg couldn't convert the video: " + (errs[-1] if errs else f"exit code {code}"))


def preview_frame(src: Path, e: Effects, at: float) -> bytes:
    """one 512x512 frame with the effects, as PNG bytes"""
    ff = _need_ffmpeg()
    p = probe(src)
    at = max(0.0, min(at, (p.duration or at + 1) - 0.1))
    cmd = [str(ff), "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(src),
           "-filter_complex", _graph(e, p, video_only=True), "-map", "[v]", "-frames:v", "1",
           "-f", "image2pipe", "-c:v", "png", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=NO_WINDOW)
    if r.returncode != 0 or not r.stdout:
        raise VideoError("Couldn't make a preview frame: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
    return r.stdout


def preview_clip(src: Path, e: Effects, at: float, seconds=5.0, progress=None, cancel=None) -> Path:
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    for old in PREVIEW_DIR.glob("preview_*.mp4"):
        try:
            old.unlink()
        except OSError:
            pass   # still open in a player
    out = PREVIEW_DIR / f"preview_{uuid.uuid4().hex[:6]}.mp4"
    render(src, out, e, progress, cancel, start=at, length=seconds, fast=True)
    return out


# ----- channels -----

@dataclass
class Channel:
    name: str            # folder name, e.g. "Public"
    path: Path           # the mp4 the game plays
    status: str          # original | yours | changed
    video_name: str = ""  # what the editor put there
    effects: str = ""

    @property
    def backup(self) -> Path:
        return ORIGINALS_DIR / self.name / self.path.name


def _records() -> dict:
    try:
        return json.loads(CHANNELS_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_records(r: dict):
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    CHANNELS_JSON.write_text(json.dumps(r, indent=2), encoding="utf-8")


def _stamp(path: Path):
    st = path.stat()
    return [st.st_size, st.st_mtime_ns]


def channels_root(project: Path) -> Path:
    return Path(project) / "Content" / "Movies" / "VHS"


def _channel(d: Path, rec: dict) -> Channel | None:
    mp4s = [f for f in d.glob("*.mp4") if not f.name.endswith(TMP_SUFFIX)]
    if len(mp4s) != 1:
        return None
    f = mp4s[0]
    ch = Channel(d.name, f, "original")
    r = rec.get(d.name)
    try:
        if r and r.get("stamp") == _stamp(f):
            ch.status = "yours"
            ch.video_name = ", ".join(r.get("videos") or [r.get("video", "")])
            ch.effects = r.get("effects", "")
        elif ch.backup.is_file() and not filecmp.cmp(ch.backup, f, shallow=False):
            ch.status = "changed"     # a game update, Steam file check, or a hand-made swap
    except OSError:
        pass
    return ch


def public_channel(project: Path) -> Channel | None:
    """the one channel the editor writes to"""
    d = channels_root(project) / PUBLIC
    return _channel(d, _records()) if d.is_dir() else None


def legacy_channels(project: Path) -> list[Channel]:
    """genre channels an older editor put a video on (only ones with a kept original)"""
    root = channels_root(project)
    if not root.is_dir():
        return []
    rec, out = _records(), []
    for d in sorted(root.iterdir(), key=lambda d: d.name.lower()):
        if not d.is_dir() or d.name.lower() == PUBLIC.lower():
            continue
        ch = _channel(d, rec)
        if ch and ch.status != "original" and ch.backup.is_file():
            out.append(ch)
    return out


# ----- which videos are ON TV -----

def _public_state() -> dict:
    try:
        return json.loads(PUBLIC_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def enabled_ids() -> list[str]:
    return list(_public_state().get("enabled") or [])


def set_enabled(ids: list[str]):
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    s = _public_state()
    s["enabled"] = list(dict.fromkeys(ids))
    PUBLIC_JSON.write_text(json.dumps(s, indent=2), encoding="utf-8")


def video_effects(v: Video, default: Effects) -> Effects:
    return Effects.from_dict(v.fx) if v.fx is not None else Effects.from_dict(default.__dict__)


def segment_key(v: Video, e: Effects) -> str:
    """changes whenever the converted segment would come out different"""
    import hashlib
    blob = json.dumps([SEG_VERSION, v.id, v.size, e.__dict__], sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def on_air() -> dict | None:
    """what the editor last wrote to Public: {"ids", "keys", "videos", ...}"""
    return _records().get(PUBLIC)


def _keep_original(ch: Channel):
    if ch.backup.is_file():
        return
    if ch.status == "yours":
        raise VideoError(f"The game's original {ch.name} video is missing from the library, so it couldn't be "
                         "put back later. Run Steam's 'verify files' to get it back first.")
    ch.backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ch.path, ch.backup)
    info("VIDEO", f"kept the game's original {ch.name} video -> {ch.backup}")


def _swap_in(tmp: Path, ch: Channel):
    try:
        os.replace(tmp, ch.path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise VideoError(f"Windows wouldn't let the editor replace {ch.path.name}. The game is probably playing it "
                         "right now. Close the game (or switch the TV channel) and try again.")


def build_public(project: Path, items: list[tuple[Video, Effects, str]], progress=None, cancel=None) -> dict:
    """items (video, effects, name) -> segments, joined, swapped in as RR_Channel_Public.mp4"""
    ch = public_channel(project)
    if ch is None:
        raise VideoError(f"Couldn't find the Public channel's video under {channels_root(project) / PUBLIC}.")
    if not items:
        raise VideoError("No video is switched ON TV.")
    if len(items) > 1:
        raise VideoError("The Public channel only plays one video. Switch all but one off TV.")
    _keep_original(ch)
    SEGMENT_DIR.mkdir(parents=True, exist_ok=True)
    keys = [segment_key(v, e) for v, e, _ in items]
    gpu = gpu_encoder()

    def seg_path(i, enc):
        return SEGMENT_DIR / f"{items[i][0].id}_{keys[i]}_{enc}.mp4"

    def scaled(base, share):
        # one segment's 0..1 progress -> its slice of the whole job
        def p(frac, text):
            if progress:
                progress(None if frac is None else min(0.97, 0.97 * (base + share * frac)), text)
        return p

    # joining without re-encoding needs one encoder: the gpu's, else redo the lot on the cpu
    for enc in ([gpu, "libx264"] if gpu else ["libx264"]):
        todo = [i for i in range(len(items)) if not seg_path(i, enc).is_file()]
        total = sum(items[i][0].duration or 60 for i in todo) or 1
        done_s = 0.0
        try:
            for n, i in enumerate(todo):
                v, e, _ = items[i]
                part = scaled(done_s / total, (v.duration or 60) / total)
                out = seg_path(i, enc)
                tmp = out.with_name(out.stem + TMP_SUFFIX)
                info("VIDEO", f"converting '{v.name}' ({n + 1}/{len(todo)}) for the Public channel")
                render(v.path, tmp, e, part, cancel, encoders=[enc], const_fps=True,
                       label=f"converting {n + 1}/{len(todo)} '{v.name}'" if len(todo) > 1 else "converting")
                os.replace(tmp, out)
                done_s += v.duration or 60
            break
        except Canceled:
            raise
        except VideoError as err:
            if enc == "libx264":
                raise
            info("VIDEO", f"{ENCODER_NAMES[enc]} failed ({err}) -- converting on the CPU instead")
    segs = [seg_path(i, enc) for i in range(len(items))]

    tmp = ch.path.with_name(ch.path.stem + TMP_SUFFIX)
    if len(segs) == 1:
        shutil.copyfile(segs[0], tmp)
    else:
        if progress:
            progress(0.98, f"joining {len(segs)} videos")
        lst = SEGMENT_DIR / "join.txt"
        quote = lambda s: s.as_posix().replace("'", "'\\''")
        lst.write_text("".join(f"file '{quote(s)}'\n" for s in segs), encoding="utf-8")
        errs = []
        code = _run([_need_ffmpeg(), "-hide_banner", "-nostats", "-loglevel", "error", "-y", "-f", "concat",
                     "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", "-f", "mp4", tmp],
                    None, cancel, errs)
        lst.unlink(missing_ok=True)
        if code != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise VideoError("ffmpeg couldn't join the videos: " + (errs[-1] if errs else f"exit code {code}"))
    _swap_in(tmp, ch)

    # only the segments that are on air now stay cached
    keep = {s.name for s in segs}
    for f in SEGMENT_DIR.glob("*.mp4"):
        if f.name not in keep:
            f.unlink(missing_ok=True)

    rec = _records()
    rec[PUBLIC] = {"videos": [v.name for v, _, _ in items], "ids": [v.id for v, _, _ in items], "keys": keys,
                   "effects": ", ".join(dict.fromkeys(n for _, _, n in items)), "stamp": _stamp(ch.path),
                   "when": _now()}
    _save_records(rec)
    if progress:
        progress(1.0, "done")
    info("VIDEO", f"Public channel: {len(items)} video(s) on air ({ch.path.stat().st_size / 1048576:.1f} MB)")
    return rec[PUBLIC]


def restore_channel(ch: Channel):
    if not ch.backup.is_file():
        raise VideoError(f"There's no saved original for the {ch.name} channel. Steam's 'verify files' "
                         "will put the game's video back.")
    tmp = ch.path.with_name(ch.path.stem + TMP_SUFFIX)
    shutil.copy2(ch.backup, tmp)
    try:
        os.replace(tmp, ch.path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise VideoError(f"Windows wouldn't let the editor replace {ch.path.name}. Close the game and try again.")
    rec = _records()
    rec.pop(ch.name, None)
    _save_records(rec)
    info("VIDEO", f"put the game's original video back on the {ch.name} channel")
