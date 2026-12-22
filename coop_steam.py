"""steam side of play co-op: friends, invites, the tunnel. a port of rewind together's launcher"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from ctypes import (POINTER, Structure, byref, c_bool, c_char_p, c_int, c_uint8, c_uint16, c_uint32,
                    c_uint64, c_void_p, create_string_buffer, string_at)
from dataclasses import dataclass, field
from pathlib import Path

APP_ID = 3552140
CHANNEL = 7                  # the original launcher's channel
MAX_UNRELIABLE = 1200        # steam's limit for an unreliable packet; bigger ones go reliable
UNRELIABLE, RELIABLE = 0, 2
GAME_PORT = 27015
GUEST_PORT = 27016
MAX_GUESTS = 3               # config.MaxPlayers is 4, host included
IDLE_S = 30.0
FRIENDS_WAIT_S = 2.5
FRIEND_FLAG = 0x04           # k_EFriendFlagImmediate: real friends only
PRESENCE_KEYS = ("rt_ver", "rt_cmods", "rt_cnames", "rt_smods", "rt_snames", "rt_nexus")

CB_RICH_PRESENCE, CB_JOIN_REQUESTED, CB_P2P_REQUEST, CB_P2P_FAIL = 336, 337, 1202, 1203


class SteamError(Exception):
    """steam didn't come up. The message is for the user"""


def parse_steam_id(text) -> int | None:
    """a 17-digit SteamID64, or a steamcommunity.com/profiles/<id> link"""
    s = str(text or "").strip()
    if "/profiles/" in s.lower():
        s = s[s.lower().index("/profiles/") + 10:].strip("/")
    return int(s) if len(s) == 17 and s.startswith("7656119") and s.isascii() and s.isdigit() else None


# ----- steam_api64.dll -----

class _CallbackMsg(Structure):
    _fields_ = [("user", c_int), ("callback", c_int), ("param", c_void_p), ("size", c_int)]


class _FriendGameInfo(Structure):
    _fields_ = [("game_id", c_uint64), ("ip", c_uint32), ("port", c_uint16), ("query_port", c_uint16),
                ("lobby", c_uint64)]


class _SessionState(Structure):
    _fields_ = [("active", c_uint8), ("connecting", c_uint8), ("error", c_uint8), ("relay", c_uint8),
                ("bytes_queued", c_int), ("packets_queued", c_int), ("ip", c_uint32), ("port", c_uint16)]


class SteamApi:
    """signed in to the local Steam client as Retro Rewind. Use from one thread"""

    def __init__(self, dll_path: str):
        if not os.path.isfile(dll_path):
            raise SteamError("The game's Steam file (steam_api64.dll) is missing. In Steam: right-click Retro Rewind > "
                             "Properties > Installed Files > Verify integrity of game files.")
        os.environ["SteamAppId"] = os.environ["SteamGameId"] = str(APP_ID)
        try:
            self._dll = ctypes.CDLL(dll_path)
        except OSError as e:
            raise SteamError(f"The game's Steam file couldn't be loaded: {e}") from e

        def fn(name, res, *args):
            f = getattr(self._dll, name)
            f.restype, f.argtypes = res, list(args)
            return f

        P, U64 = c_void_p, c_uint64
        if not fn("SteamAPI_IsSteamRunning", c_bool)():
            raise SteamError("Steam isn't running. Start Steam and sign in, then try again.")
        err = create_string_buffer(1024)
        code = fn("SteamAPI_InitFlat", c_int, c_char_p)(err)
        if code:
            why = {2: "Steam isn't running, or isn't signed in",
                   3: "your Steam client is out of date; restart it so it can update"}.get(
                code, err.value.decode("utf-8", "replace") or f"code {code}")
            raise SteamError(f"Steam wouldn't connect ({why}). Make sure you're signed in to the account that owns "
                             "Retro Rewind and that Steam isn't in Offline Mode.")
        fn("SteamAPI_ManualDispatch_Init", None)()
        self._shutdown = fn("SteamAPI_Shutdown", None)
        self._pipe = fn("SteamAPI_GetHSteamPipe", c_int)()
        user = fn("SteamAPI_SteamUser_v023", P)()
        self._friends = fn("SteamAPI_SteamFriends_v017", P)()
        self._net = fn("SteamAPI_SteamNetworking_v006", P)()
        if not (user and self._friends and self._net):
            self._shutdown()
            raise SteamError("Steam started but its friends / networking services didn't. Restart Steam and try again.")

        self._run_frame = fn("SteamAPI_ManualDispatch_RunFrame", None, c_int)
        self._next_cb = fn("SteamAPI_ManualDispatch_GetNextCallback", c_bool, c_int, POINTER(_CallbackMsg))
        self._free_cb = fn("SteamAPI_ManualDispatch_FreeLastCallback", None, c_int)
        F, N = "SteamAPI_ISteamFriends_", "SteamAPI_ISteamNetworking_"
        self._f_count = fn(F + "GetFriendCount", c_int, P, c_int)
        self._f_by_index = fn(F + "GetFriendByIndex", U64, P, c_int, c_int)
        self._f_name = fn(F + "GetFriendPersonaName", c_char_p, P, U64)
        self._f_state = fn(F + "GetFriendPersonaState", c_int, P, U64)
        self._f_game = fn(F + "GetFriendGamePlayed", c_bool, P, U64, POINTER(_FriendGameInfo))
        self._f_presence = fn(F + "GetFriendRichPresence", c_char_p, P, U64, c_char_p)
        self._f_ask_presence = fn(F + "RequestFriendRichPresence", None, P, U64)
        self._f_set_presence = fn(F + "SetRichPresence", c_bool, P, c_char_p, c_char_p)
        self._f_has = fn(F + "HasFriend", c_bool, P, U64, c_int)
        self._f_invite = fn(F + "InviteUserToGame", c_bool, P, U64, c_char_p)
        self._n_send = fn(N + "SendP2PPacket", c_bool, P, U64, c_void_p, c_uint32, c_int, c_int)
        self._n_avail = fn(N + "IsP2PPacketAvailable", c_bool, P, POINTER(c_uint32), c_int)
        self._n_read = fn(N + "ReadP2PPacket", c_bool, P, c_void_p, c_uint32, POINTER(c_uint32), POINTER(U64), c_int)
        self._n_accept = fn(N + "AcceptP2PSessionWithUser", c_bool, P, U64)
        self._n_close = fn(N + "CloseP2PSessionWithUser", c_bool, P, U64)
        self._n_state = fn(N + "GetP2PSessionState", c_bool, P, U64, POINTER(_SessionState))
        # without the relay, two players behind ordinary routers never connect
        fn(N + "AllowP2PPacketRelay", c_bool, P, c_bool)(self._net, True)

        self._buf = create_string_buffer(1 << 20)
        self._size, self._from = c_uint32(), c_uint64()
        self.steam_id = fn("SteamAPI_ISteamUser_GetSteamID", U64, P)(user)
        self.name = (fn(F + "GetPersonaName", c_char_p, P)(self._friends) or b"").decode("utf-8", "replace")

    def run_frame(self, on_callback):
        self._run_frame(self._pipe)
        msg = _CallbackMsg()
        while self._next_cb(self._pipe, byref(msg)):
            try:
                on_callback(msg.callback, string_at(msg.param, msg.size) if msg.param and msg.size > 0 else b"")
            finally:
                self._free_cb(self._pipe)

    def friends(self) -> list[tuple[int, str, int, int]]:
        """(id, name, persona state, app id being played)"""
        out = []
        for i in range(max(0, self._f_count(self._friends, FRIEND_FLAG))):
            fid = self._f_by_index(self._friends, i, FRIEND_FLAG)
            if fid:
                g = _FriendGameInfo()
                app = g.game_id & 0xFFFFFF if self._f_game(self._friends, fid, byref(g)) else 0
                out.append((fid, self.friend_name(fid), self._f_state(self._friends, fid), app))
        return out

    def friend_name(self, fid: int) -> str:
        return (self._f_name(self._friends, fid) or b"").decode("utf-8", "replace")

    def ask_presence(self, fid: int):
        self._f_ask_presence(self._friends, fid)

    def presence(self, fid: int, key: str) -> str:
        return (self._f_presence(self._friends, fid, key.encode()) or b"").decode("utf-8", "replace")

    def set_presence(self, key: str, value: str):
        self._f_set_presence(self._friends, key.encode(), value.encode("utf-8"))

    def is_friend(self, fid: int) -> bool:
        return self._f_has(self._friends, fid, FRIEND_FLAG)

    def invite(self, fid: int, connect: str) -> bool:
        return self._f_invite(self._friends, fid, connect.encode())

    def read(self) -> tuple[int, bytes] | None:
        if not self._n_avail(self._net, byref(self._size), CHANNEL):
            return None
        if not self._n_read(self._net, self._buf, len(self._buf), byref(self._size), byref(self._from), CHANNEL):
            return None
        return self._from.value, string_at(self._buf, self._size.value)

    def send(self, fid: int, data: bytes) -> bool:
        mode = RELIABLE if len(data) > MAX_UNRELIABLE else UNRELIABLE
        return self._n_send(self._net, fid, data, len(data), mode, CHANNEL)

    def accept(self, fid: int):
        self._n_accept(self._net, fid)

    def close_session(self, fid: int):
        self._n_close(self._net, fid)

    def link(self, fid: int) -> str:
        s = _SessionState()
        if not self._n_state(self._net, fid, byref(s)):
            return "no session"
        if s.active:
            return "relay" if s.relay else "direct"
        return "connecting" if s.connecting else f"error {s.error}" if s.error else "no session"

    def shutdown(self):
        self._shutdown()


# ----- tunnels (udp <-> steam) -----

def _no_reset(sock: socket.socket):
    """SIO_UDP_CONNRESET off: a packet to a closed port must not break later reads"""
    try:
        off, got = c_uint32(0), c_uint32(0)
        ctypes.WinDLL("ws2_32").WSAIoctl(c_void_p(sock.fileno()), c_uint32(0x9800000C), byref(off), 4, None, 0,
                                         byref(got), None, None)
    except (OSError, AttributeError):
        pass        # reads below also survive a ConnectionResetError


def local_socket(port: int = 0, exclusive: bool = False) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if exclusive:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        _no_reset(s)
        s.setblocking(False)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        s.bind(("127.0.0.1", port))
        return s
    except OSError:
        s.close()
        raise


def _drain(sock: socket.socket, limit: int = 1024):
    """every datagram waiting on a socket, up to `limit`"""
    for _ in range(limit):
        try:
            yield sock.recvfrom(65536)
        except ConnectionResetError:
            continue
        except OSError:             # BlockingIOError: nothing left
            return


@dataclass
class Peer:
    id: int
    sock: socket.socket | None = None
    packets_in: int = 0
    packets_out: int = 0
    last_in: float = field(default_factory=time.monotonic)
    last_out: float = field(default_factory=time.monotonic)

    def sent(self, ok: bool):
        if ok:
            self.packets_out += 1
            self.last_out = time.monotonic()

    def received(self):
        self.packets_in += 1
        self.last_in = time.monotonic()


class HostTunnel:
    """one local socket per guest, so the game sees separate players"""

    def __init__(self, steam, emit, game_port=GAME_PORT, max_guests=MAX_GUESTS):
        self.steam, self.emit, self.max_guests = steam, emit, max_guests
        self.game = ("127.0.0.1", game_port)
        self.peers: dict[int, Peer] = {}
        self._refused: set[int] = set()

    def _admit(self, fid: int) -> str:
        """'' = let them in, else why not"""
        if fid in self.peers:
            return ""
        if not self.steam.is_friend(fid):
            return "not on your Steam friends list"
        return f"the store is full ({self.max_guests} guests)" if len(self.peers) >= self.max_guests else ""

    def on_request(self, fid: int):
        if not self._admit(fid):
            self.steam.accept(fid)

    def pump(self) -> bool:
        work = False
        for _ in range(1024):
            got = self.steam.read()
            if got is None:
                break
            work = True
            fid, data = got
            peer = self.peers.get(fid)
            if peer is None:
                why = self._admit(fid)
                if why:
                    if fid not in self._refused:
                        self._refused.add(fid)
                        self.emit("log", message=f"refused a connection from {self.steam.friend_name(fid) or fid}: {why}")
                    continue
                try:
                    peer = self.peers[fid] = Peer(fid, local_socket())
                except OSError as e:
                    self.emit("log", message=f"couldn't open a local socket for a guest: {e}")
                    continue
                self.steam.accept(fid)
                self.emit("peer", id=str(fid), name=self.steam.friend_name(fid), state="joined")
            try:
                peer.sock.sendto(data, self.game)
            except OSError:
                pass                # the store isn't open yet; the game sends again
            peer.received()
        for peer in self.peers.values():
            for data, addr in _drain(peer.sock):
                if addr == self.game:       # only the game may speak through a guest's port
                    work = True
                    peer.sent(self.steam.send(peer.id, data))
        now = time.monotonic()
        for peer in [p for p in self.peers.values() if now - max(p.last_in, p.last_out) > IDLE_S]:
            self.drop(peer.id, "connection lost")
        return work

    def drop(self, fid: int, reason: str):
        peer = self.peers.pop(fid, None)
        if peer:
            peer.sock.close()
            self.steam.close_session(fid)
            self.emit("peer", id=str(fid), name=self.steam.friend_name(fid), state="left", reason=reason)

    def close(self):
        for fid in list(self.peers):
            self.drop(fid, "hosting stopped")

    def stats(self) -> list[Peer]:
        return list(self.peers.values())


class GuestTunnel:
    """plays the host on 127.0.0.1:<port>, the game joins that"""

    def __init__(self, steam, host: int, port: int = GUEST_PORT):
        self.steam = steam
        self.peer = Peer(host, local_socket(port, exclusive=True))
        self.port = self.peer.sock.getsockname()[1]
        self.game: tuple | None = None
        steam.accept(host)

    def on_request(self, fid: int):
        if fid == self.peer.id:
            self.steam.accept(fid)

    def pump(self) -> bool:
        work = False
        for data, addr in _drain(self.peer.sock):
            work = True
            self.game = addr
            self.peer.sent(self.steam.send(self.peer.id, data))
        for _ in range(1024):
            got = self.steam.read()
            if got is None:
                break
            work = True
            fid, data = got
            if fid != self.peer.id:
                continue
            self.peer.received()
            if self.game:
                try:
                    self.peer.sock.sendto(data, self.game)
                except OSError:
                    pass
        return work

    def close(self):
        self.peer.sock.close()
        self.steam.close_session(self.peer.id)

    def stats(self) -> list[Peer]:
        return [self.peer]


# ----- the helper process -----

class Agent:
    def __init__(self, connect, lines, write):
        """connect() -> SteamApi, lines = commands in, write(str) = one event line out"""
        self._connect, self._lines, self._write = connect, lines, write
        self.commands: queue.Queue = queue.Queue()
        self.steam = None
        self.tunnel = None
        self.presence_on = False
        self.stop = False
        self._asked: dict | None = None      # a friends query waiting for rich presence
        self._next_stats = 0.0

    def emit(self, evt: str, **kw):
        try:
            self._write(json.dumps({"evt": evt, **kw}))
        except (OSError, ValueError):
            self.stop = True

    def _read_commands(self):
        try:
            for line in self._lines:
                try:
                    cmd = json.loads(line)
                except ValueError:
                    continue
                if isinstance(cmd, dict):
                    self.commands.put(cmd)
        except (OSError, ValueError):
            pass
        self.commands.put({"cmd": "stop"})      # the editor is gone: never outlive it

    def run(self) -> int:
        try:
            self.steam = self._connect()
        except (SteamError, OSError, AttributeError) as e:      # AttributeError: an export is missing
            self.emit("fatal", message=str(e) if isinstance(e, SteamError) else f"The Steam helper couldn't start: {e}")
            return 2
        self.emit("ready", id=str(self.steam.steam_id), name=self.steam.name)
        threading.Thread(target=self._read_commands, daemon=True).start()
        try:
            while not self.stop:
                if not self.step():
                    time.sleep(0.001)
        except Exception as e:      # say so instead of vanishing
            self.emit("fatal", message=f"The Steam helper stopped: {e!r}")
        finally:
            if self.presence_on:
                self._set_presence(False)
            if self.tunnel:
                self.tunnel.close()
            self.steam.shutdown()
        return 0

    def step(self) -> bool:
        self.steam.run_frame(self._on_callback)
        work = False
        while not self.stop:
            try:
                cmd = self.commands.get_nowait()
            except queue.Empty:
                break
            work = True
            self._handle(cmd)
        if self.tunnel:
            work |= self.tunnel.pump()
        now = time.monotonic()
        if self._asked and (not self._asked["waiting"] or now >= self._asked["until"]):
            self._finish_friends()
        if self.tunnel and now >= self._next_stats:
            self._next_stats = now + 1.0
            self.emit("stats", mode="host" if isinstance(self.tunnel, HostTunnel) else "guest", peers=[
                {"id": str(p.id), "name": self.steam.friend_name(p.id), "link": self.steam.link(p.id),
                 "in": p.packets_in, "out": p.packets_out} for p in self.tunnel.stats()])
        return work

    def _handle(self, cmd: dict):
        c = cmd.get("cmd")
        if c == "stop":
            self.stop = True
        elif c == "friends":
            friends = [f for f in self.steam.friends() if f[2] != 0]        # online
            waiting = {f[0] for f in friends if f[3] == APP_ID}
            for fid in waiting:
                self.steam.ask_presence(fid)
            self._asked = {"friends": friends, "waiting": waiting, "until": time.monotonic() + FRIENDS_WAIT_S}
        elif c == "host":
            if self.tunnel is None:
                self.tunnel = HostTunnel(self.steam, self.emit, int(cmd.get("port") or GAME_PORT))
                self.emit("hosting")
        elif c == "join":
            host = parse_steam_id(cmd.get("host"))
            if host is None or host == self.steam.steam_id:
                self.emit("join_failed", message="That's your own Steam ID." if host else "That isn't a Steam ID.")
                return
            if self.tunnel:
                self.tunnel.close()
                self.tunnel = None
            try:
                self.tunnel = GuestTunnel(self.steam, host, int(cmd.get("port") or GUEST_PORT))
            except OSError:
                self.emit("join_failed", message=f"Port {GUEST_PORT} on this PC is in use. Close anything else that is "
                                                 "connecting you to a store, then try again.")
                return
            self.emit("listening", port=self.tunnel.port, name=self.steam.friend_name(host))
        elif c == "presence":
            self._set_presence(bool(cmd.get("on")), cmd.get("mods") or {})
        elif c == "invite":
            fid = parse_steam_id(cmd.get("friend"))
            if fid:
                ok = self.steam.invite(fid, f"+rt_join {self.steam.steam_id}")
                self.emit("invited", ok=ok, name=self.steam.friend_name(fid))

    def _set_presence(self, on: bool, mods: dict | None = None):
        s = self.steam
        s.set_presence("rt_host", "1" if on else "")        # an empty value deletes the key
        s.set_presence("connect", f"+rt_join {s.steam_id}" if on else "")
        s.set_presence("status", "Hosting a co-op store" if on else "")
        for key in PRESENCE_KEYS:
            s.set_presence(key, str((mods or {}).get(key, ""))[:255] if on else "")
        self.presence_on = on

    def _finish_friends(self):
        out = []
        for fid, name, _state, app in sorted(self._asked["friends"], key=lambda f: f[1].lower()):
            hosting = app == APP_ID and self.steam.presence(fid, "rt_host") == "1"
            out.append({"id": str(fid), "name": name, "in_game": app == APP_ID, "hosting": hosting,
                        "mods": {k: self.steam.presence(fid, k) for k in PRESENCE_KEYS} if hosting else {}})
        self._asked = None
        self.emit("friends", friends=out)

    def _on_callback(self, cb: int, data: bytes):
        if len(data) < 8:
            return
        fid = int.from_bytes(data[:8], "little")
        if cb == CB_P2P_REQUEST and self.tunnel:
            self.tunnel.on_request(fid)
        elif cb == CB_P2P_FAIL and len(data) > 8:
            why = {2: "they don't own Retro Rewind on this Steam account",
                   4: "the connection timed out; is their store still open?"}.get(data[8], f"Steam error {data[8]}")
            self.emit("error", message=f"Couldn't connect to {self.steam.friend_name(fid) or fid}: {why}.")
        elif cb == CB_RICH_PRESENCE and self._asked:
            self._asked["waiting"].discard(fid)
        elif cb == CB_JOIN_REQUESTED:
            text = data[8:].split(b"\0")[0].decode("utf-8", "replace")
            target = parse_steam_id(text.split("+rt_join", 1)[1].split()[0]) if "+rt_join " in text and \
                text.split("+rt_join", 1)[1].split() else fid
            if target:
                self.emit("join_request", host=str(target), name=self.steam.friend_name(target))


def _pipe(which: int, mode: str):
    """this process's stdin / stdout (a windowed exe's sys.stdin can be None)"""
    import msvcrt
    k = ctypes.WinDLL("kernel32")
    k.GetStdHandle.restype = c_void_p
    fd = msvcrt.open_osfhandle(k.GetStdHandle(which), os.O_RDONLY if "r" in mode else 0)
    return open(fd, mode, encoding="utf-8", newline="\n", buffering=1)


def agent_main(dll_path: str) -> int:
    """`--steam-agent <steam_api64.dll>`"""
    try:
        ctypes.WinDLL("winmm").timeBeginPeriod(1)       # so the 1 ms idle sleep really is 1 ms
    except OSError:
        pass
    stdin, stdout = _pipe(-10, "r"), _pipe(-11, "w")
    return Agent(lambda: SteamApi(dll_path), stdin, lambda line: stdout.write(line + "\n")).run()


# ----- the editor's end -----

class AgentProcess:
    """starts the helper, on_event(dict) per line on a thread. the last event is exited"""

    def __init__(self, dll_path: str, on_event):
        cmd = [sys.executable]
        if not getattr(sys, "frozen", False):
            cmd.append(str(Path(__file__).resolve().parent / "app.py"))
        self.proc = subprocess.Popen(
            cmd + ["--steam-agent", str(dll_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self._on_event = on_event
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    evt = json.loads(line)
                except ValueError:
                    continue
                if isinstance(evt, dict):
                    self._on_event(evt)
        except (OSError, ValueError):
            pass
        self._on_event({"evt": "exited"})

    def send(self, cmd: str, **kw):
        try:
            with self._lock:
                self.proc.stdin.write(json.dumps({"cmd": cmd, **kw}) + "\n")
                self.proc.stdin.flush()
        except (OSError, ValueError):
            pass                # it has exited; the "exited" event says so

    def stop(self, wait: float = 4.0):
        """ask it to stop; end it if it doesn't within `wait` seconds"""
        self.send("stop")
        try:
            self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            # the built exe is 2 processes, the inner one leaves when stdin closes
            self.proc.stdin.close()
            self.proc.kill()
            self.proc.wait()
