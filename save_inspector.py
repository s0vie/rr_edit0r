"""read-only every-field scanner for inspect (classic + ue 5.4 complete type name tags)"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass

TYPES = (
    "IntProperty", "Int64Property", "UInt32Property", "UInt64Property", "Int16Property", "UInt16Property",
    "Int8Property", "FloatProperty", "DoubleProperty", "BoolProperty", "StrProperty", "NameProperty",
    "TextProperty", "EnumProperty", "ByteProperty", "StructProperty", "ArrayProperty", "MapProperty",
    "SetProperty", "ObjectProperty", "SoftObjectProperty",
)

_TYPE_RE = re.compile(rb"(?:" + rb"|".join(re.escape(t.encode()) for t in TYPES) + rb")\x00")

_NUM = {
    "IntProperty": "<i", "Int64Property": "<q", "UInt32Property": "<I", "UInt64Property": "<Q",
    "Int16Property": "<h", "UInt16Property": "<H", "Int8Property": "<b", "FloatProperty": "<f",
    "DoubleProperty": "<d",
}
MAX_VALUE_CHARS = 160
COMPLETE_TYPE_NAME_VERSION = 1012   # EUnrealEngineObjectUE5Version::PROPERTY_TAG_COMPLETE_TYPE_NAME

_F_ARRAY_INDEX = 0x01
_F_GUID = 0x02
_F_EXTENSIONS = 0x04
_F_BOOL_TRUE = 0x10


@dataclass
class PropEntry:
    offset: int
    name: str
    type: str
    value: str
    size: int


@dataclass
class SaveHeader:
    save_game_version: int
    ue4_version: int
    ue5_version: int | None
    engine: str
    branch: str
    save_class: str

    @property
    def complete_type_names(self) -> bool:
        return (self.ue5_version or 0) >= COMPLETE_TYPE_NAME_VERSION


def _i32(data: bytes, pos: int) -> int:
    return struct.unpack_from("<i", data, pos)[0]


def _fstring(data: bytes, pos: int) -> tuple[str, int]:
    n = _i32(data, pos)
    pos += 4
    if n == 0:
        return "", pos
    if n < 0:
        if -n > 500_000:
            raise ValueError("bad string length")
        raw = data[pos:pos + (-n) * 2]
        return raw[:-2].decode("utf-16-le", errors="replace"), pos + (-n) * 2
    if n > 1_000_000:
        raise ValueError("bad string length")
    raw = data[pos:pos + n]
    return raw[:-1].decode("utf-8", errors="replace"), pos + n


def read_header(data: bytes) -> SaveHeader | None:
    """gvas header: magic, versions, engine, custom versions, save class"""
    try:
        if data[:4] != b"GVAS":
            return None
        p = 4
        sgv = _i32(data, p); p += 4
        ue4 = _i32(data, p); p += 4
        ue5 = None
        if sgv >= 3:
            ue5 = _i32(data, p); p += 4
        major, minor, patch = struct.unpack_from("<HHH", data, p); p += 6
        build = struct.unpack_from("<I", data, p)[0]; p += 4
        branch, p = _fstring(data, p)
        p += 4                                  # custom version format
        n = _i32(data, p); p += 4
        if not 0 <= n < 10_000:
            return None
        p += n * 20                             # (guid, int32) pairs
        save_class, p = _fstring(data, p)
        return SaveHeader(sgv, ue4, ue5, f"{major}.{minor}.{patch}-{build}", branch, save_class)
    except (struct.error, ValueError, IndexError):
        return None


def _name_before(data: bytes, end: int) -> tuple[int, str] | None:
    """the FString that ends exactly at `end` (where the type's length prefix starts)"""
    if end < 6 or data[end - 1] != 0:
        return None
    r = end - 2
    lo = max(4, end - 300)
    while r >= lo and 0x20 <= data[r] < 0x7F:
        r -= 1
    for s in range(r + 1, end - 1):
        if _i32(data, s - 4) == end - s:
            return s - 4, data[s:end - 1].decode("ascii")
    return None


def _short(t: str) -> str:
    return t.replace("Property", "")


def _fmt_num(v) -> str:
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    return f"{v:,}"


def _text_value(data: bytes, p: int) -> str:
    """ftext: flags, history type, then (none) bool + string or (base) namespace / key / source"""
    p += 4
    hist = struct.unpack_from("<b", data, p)[0]
    p += 1
    if hist == -1:
        has = _i32(data, p)
        p += 4
        return _fstring(data, p)[0] if has else ""
    if hist == 0:
        _ns, p = _fstring(data, p)
        _key, p = _fstring(data, p)
        return _fstring(data, p)[0]
    return f"<text, history {hist}>"


# the store's name as typed in game: StoreName -> Name_N_<hash> (TextProperty)
_STORE_RE = re.compile(rb"\x0a\x00\x00\x00StoreName\x00\x0f\x00\x00\x00StructProperty\x00")
_STORE_TEXT_RE = re.compile(rb"Name_\d+_[0-9A-Fa-f]{32}\x00(?=\x0d\x00\x00\x00TextProperty\x00)")


def store_name(data: bytes) -> str | None:
    m = _STORE_RE.search(data)
    if not m:
        return None
    n = _STORE_TEXT_RE.search(data, m.end(), m.end() + 4096)
    if not n:
        return None
    header = read_header(data)
    decode = _decode_v2 if (header and header.complete_type_names) else _decode_v1
    try:
        _t, value, _size = decode(data, n.end())
    except (struct.error, IndexError, ValueError, UnicodeDecodeError):
        return None
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]          # the decoder quotes text values for the inspector table
    if value.startswith("<text"):
        return None
    value = value.strip()
    return value or None


# ----- ue 5.4+ complete type name tags -----

def _type_tree(data: bytes, pos: int, depth: int = 0):
    name, pos = _fstring(data, pos)
    n = _i32(data, pos)
    pos += 4
    if not 0 <= n <= 8 or depth > 8:
        raise ValueError("bad type tree")
    kids = []
    for _ in range(n):
        kid, pos = _type_tree(data, pos, depth + 1)
        kids.append(kid)
    return (name, kids), pos


def _decode_v2(data: bytes, type_off: int) -> tuple[str, str, int]:
    (t, kids), p = _type_tree(data, type_off)
    size = _i32(data, p)
    flags = data[p + 4]
    p += 5
    if flags & _F_ARRAY_INDEX:
        p += 4
    if flags & _F_GUID:
        p += 16
    if flags & _F_EXTENSIONS:
        ext = data[p]
        p += 1
        if ext & 0x02:      # overridable-operation info
            p += 1
    kid = kids[0][0] if kids else ""
    if t in _NUM:
        return t, _fmt_num(struct.unpack_from(_NUM[t], data, p)[0]), size
    if t == "BoolProperty":
        return t, "true" if flags & _F_BOOL_TRUE else "false", size
    if t == "TextProperty":
        return t, f'"{_text_value(data, p)}"', size
    if t in ("StrProperty", "NameProperty", "ObjectProperty", "SoftObjectProperty"):
        s, _ = _fstring(data, p)
        return t, (f'"{s}"' if t == "StrProperty" else s), size
    if t == "EnumProperty":
        s, _ = _fstring(data, p)
        return t, s, size
    if t == "ByteProperty":
        if kids and kid != "None":
            s, _ = _fstring(data, p)
            return t, s, size
        return t, str(data[p]), size
    if t == "StructProperty":
        return t, f"<{kid}>  {size:,} B", size
    if t == "ArrayProperty":
        inner = kids[0][1][0][0] if kid == "StructProperty" and kids[0][1] else _short(kid)
        return t, f"[{inner}] x {_i32(data, p):,}", size
    if t == "SetProperty":
        return t, f"{{{_short(kid)}}} x {_i32(data, p + 4):,}", size
    if t == "MapProperty":
        k = _short(kids[0][0]) if kids else "?"
        v = _short(kids[1][0]) if len(kids) > 1 else "?"
        return t, f"{{{k} -> {v}}} x {_i32(data, p + 4):,}", size
    return t, f"<{size:,} B>", size


# ----- classic tags -----

def _decode_v1(data: bytes, type_off: int) -> tuple[str, str, int]:
    t, pos = _fstring(data, type_off)
    size = _i32(data, pos)
    p = pos + 8

    def skip_guid(q):
        return q + 1 + (16 if data[q] else 0)

    if t in _NUM:
        p = skip_guid(p)
        return t, _fmt_num(struct.unpack_from(_NUM[t], data, p)[0]), size
    if t == "BoolProperty":
        return t, "true" if data[p] else "false", size
    if t == "TextProperty":
        return t, f'"{_text_value(data, skip_guid(p))}"', size
    if t in ("StrProperty", "NameProperty", "ObjectProperty", "SoftObjectProperty"):
        s, _ = _fstring(data, skip_guid(p))
        return t, (f'"{s}"' if t == "StrProperty" else s), size
    if t == "EnumProperty":
        _enum, p = _fstring(data, p)
        s, _ = _fstring(data, skip_guid(p))
        return t, s, size
    if t == "ByteProperty":
        enum, p = _fstring(data, p)
        p = skip_guid(p)
        if enum == "None":
            return t, str(data[p]), size
        s, _ = _fstring(data, p)
        return t, s, size
    if t == "StructProperty":
        sname, _ = _fstring(data, p)
        return t, f"<{sname}>  {size:,} B", size
    if t == "ArrayProperty":
        inner, p = _fstring(data, p)
        return t, f"[{_short(inner)}] x {_i32(data, skip_guid(p)):,}", size
    if t == "SetProperty":
        inner, p = _fstring(data, p)
        return t, f"{{{_short(inner)}}} x {_i32(data, skip_guid(p) + 4):,}", size
    if t == "MapProperty":
        k, p = _fstring(data, p)
        v, p = _fstring(data, p)
        return t, f"{{{_short(k)} -> {_short(v)}}} x {_i32(data, skip_guid(p) + 4):,}", size
    return t, f"<{size:,} B>", size


def scan(data: bytes) -> list[PropEntry]:
    header = read_header(data)
    decode = _decode_v2 if (header and header.complete_type_names) else _decode_v1
    out = []
    for m in _TYPE_RE.finditer(data):
        tstart = m.start()
        tname = m.group(0)[:-1].decode()
        if tstart < 4 or _i32(data, tstart - 4) != len(tname) + 1:
            continue
        found = _name_before(data, tstart - 4)
        if found is None:
            continue
        name_off, name = found
        if not name or name == "None":
            continue
        try:
            _t, value, size = decode(data, tstart - 4)
        except (struct.error, IndexError, ValueError, UnicodeDecodeError):
            value, size = "?", 0
        if len(value) > MAX_VALUE_CHARS:
            value = value[:MAX_VALUE_CHARS - 1] + "…"
        out.append(PropEntry(name_off, name, _short(tname), value, size))
    return out
