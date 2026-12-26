#!/usr/bin/env python3
"""Run Questlog Desktop for AION 2 under Proton, fed with live game traffic.

Questlog captures game traffic by calling libpcap functions in
C:\\Windows\\System32\\Npcap\\wpcap.dll. Npcap is a Windows driver that cannot
work under Wine, so this launcher puts our own wpcap.dll there (built from
bridge/wpcap_bridge.c) and feeds it from dumpcap on the Linux side:

    dumpcap per interface (TCP 13328) -> BridgeServer on 127.0.0.1 -> wpcap.dll -> Questlog

Questlog then runs its normal live capture loop, as on Windows, and picks
the interface whose address its game connection uses (Captures).

Run it as your normal user (dumpcap through the `wireshark` group). Questlog
opens at once, game or not.

While Questlog runs, its tray icon is ours (a2qlinux/tray.py, drawn by KDE):
Questlog's own icon is hidden because under Wine its menu opens only once.
"Quit Questlog" there ends Questlog once it has saved: at once if no game
data reached it in the last SAVE_WAIT seconds, else hidden at once and ended
SAVE_WAIT seconds after the last data; asking for it again before then keeps it running.
The desktop entry asks this launcher through signals (the PID is in the lock
file): SIGUSR1 = open Questlog's window, SIGUSR2 = keep Questlog running.
"""

import argparse
import collections
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

from . import APP_NAME, ICON, config, frame, proton, shown_version
from . import update as questlog_update
from .focus import FocusFollower
from .pcap_bridge import BridgeServer, read_records

APPID = 3393110
GAME_PORT = 13328
# The Windows parts, built by bridge/build.sh and shipped in the package.
BIN = Path(__file__).resolve().parent / "bin"
BRIDGE_DLL = BIN / "wpcap.dll"
# Marks our DLL in the prefix (kept from the project's first name: changing it
# would make install_bridge_dll take an installed build for a foreign file).
BRIDGE_SIGNATURE = b"questlog-proton bridge"
FOCUS_DLL = BIN / "version.dll"          # bridge/focus_hook.c (§6.12)
FOCUS_SIGNATURE = b"a2qlinux focus hook"


LAUNCHER_LOG_LIMIT = 1_000_000   # bytes per file; one older file is kept, so at most twice this on disk


class LogFile:
    """The status window's lines, kept in proton-stream/launcher.log with the time.

    The status window closes by itself when the launcher ends normally, and
    with it the only record of what the launcher did. Lines logged before the
    file is opened (settings problems) are kept and written once it is. When
    the file passes LAUNCHER_LOG_LIMIT it becomes launcher.log.1 (replacing
    the previous one) and a new file starts, so the log never grows without
    bound. A file that cannot be written is said once in the window; the
    launcher runs on without it.
    """

    def __init__(self, limit=LAUNCHER_LOG_LIMIT, say=None):
        self.limit = limit
        self.say = say or (lambda text: print(f"[a2qlinux] {text}", flush=True))
        self.lock = threading.Lock()
        self.path = None
        self.file = None
        self.size = 0
        self.pending = []
        self.broken = False

    def open(self, path):
        with self.lock:
            self.path = Path(path)
            pending, self.pending = self.pending, []
            for line in pending:
                self._write(line)

    def write(self, message):
        now = time.time()
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))}.{int(now % 1 * 1000):03d} {message}\n"
        with self.lock:
            if self.path is None:
                self.pending.append(line)
            else:
                self._write(line)

    def _write(self, line):
        if self.broken:
            return
        data = line.encode("utf-8", "replace")
        try:
            if self.file is None:
                self.file = open(self.path, "ab")
                self.size = self.file.tell()
            if self.size and self.size + len(data) > self.limit:
                self.file.close()
                os.replace(self.path, self.path.with_name(self.path.name + ".1"))
                self.file = open(self.path, "ab")
                self.size = 0
            self.file.write(data)
            self.file.flush()
            self.size += len(data)
        except OSError as error:
            self.broken = True
            self.say(f"Cannot write {self.path} ({error}); this run's messages are only in this window.")


LOG_FILE = LogFile()


def log(message):
    print(f"[a2qlinux] {message}", flush=True)
    LOG_FILE.write(message)


# ---------------------------------------------------------------- processes

def _read(path, limit=262144):
    try:
        with open(path, "rb") as stream:
            return stream.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return ""


def program_name(pid):
    """Lower-case file name of the program a process runs, from its command line.

    Wine puts the Windows path of the .exe in argv[0]. The kernel's `comm`
    is no use here: Chromium renames its processes (CrBrowserMain,
    CrGpuMain, ...), so Questlog never shows up under its own name there.
    """
    return exe_name(_read(f"/proc/{pid}/cmdline", 4096).split("\0", 1)[0])


def exe_name(argv0):
    """Lower-case file name in a Windows or Linux path."""
    return argv0.replace("\\", "/").rsplit("/", 1)[-1].lower()


def process_environment(pid):
    return dict(item.split("=", 1) for item in _read(f"/proc/{pid}/environ").split("\0") if "=" in item)


def process_prefix(env):
    if env.get("WINEPREFIX"):
        path = Path(env["WINEPREFIX"])
    elif env.get("STEAM_COMPAT_DATA_PATH"):
        path = Path(env["STEAM_COMPAT_DATA_PATH"]) / "pfx"
    else:
        return None
    return path.resolve() if path.is_absolute() else None


def _matches_appid(env, appid, *, strict=False):
    keys = ("SteamAppId", "STEAM_APPID", "SteamGameId", "STEAM_COMPAT_APP_ID")
    ids = {env[key] for key in keys if env.get(key)}
    if strict and ids:
        return ids == {str(appid)}
    return str(appid) in ids or Path(env.get("STEAM_COMPAT_DATA_PATH", "/")).name == str(appid)


def _compat_prefix(env):
    compat = Path(env.get("STEAM_COMPAT_DATA_PATH", ""))
    return (compat / "pfx").resolve() if compat.is_absolute() else None


def _steam_helper_matches(env, appid, prefix):
    # Conflicting paths or app IDs cannot authorize a signal.
    return (process_prefix(env) == prefix and _matches_appid(env, appid, strict=True)
            and (not env.get("STEAM_COMPAT_DATA_PATH") or _compat_prefix(env) == prefix))


def questlog_worker(pid):
    """Find a live Questlog task when the thread group leader has exited.

    Linux then reports a zombie with empty cmdline and environ, even though
    other threads in the same process can still own the X11 window. Use the
    task directory under the leader so a reused thread ID cannot point away.
    """
    status = _read(f"/proc/{pid}/status")
    if "State:\tZ" not in status or "Threads:\t1\n" in status:
        return None
    try:
        for tid in os.listdir(f"/proc/{pid}/task"):
            if not tid.isdigit() or tid == str(pid):
                continue
            task = f"{pid}/task/{tid}"
            if program_name(task) != "questlog.exe":
                continue
            info = _read(f"/proc/{task}/status")
            if f"Tgid:\t{pid}\n" in info and re.search(rf"^Uid:\s+{os.getuid()}\b", info, re.M):
                return task
    except OSError:
        pass
    return None


def game_processes(appid, names, prefix=None, *, include_unknown_game=False):
    """PIDs of this user's processes in the game's Proton prefix, by program name.

    Before prefix selection use Steam's app ID. Afterwards match the resolved
    prefix, requiring the app ID as well for a steam.exe we might terminate.
    An unknown prefix must block Questlog recovery and Steam helper termination
    without making a game in another prefix drive our normal launch/exit logic.
    """
    found = {name: set() for name in names}
    uid = str(os.getuid())
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        name = program_name(entry.name)
        worker = None
        if not name and "questlog.exe" in found:
            worker = questlog_worker(entry.name)
            if worker:
                name = "questlog.exe"
        if name not in found:
            continue
        status = dict(line.split(":", 1) for line in _read(f"/proc/{entry.name}/status").splitlines() if ":" in line)
        owner = status.get("Uid", "").split()[:1]
        if not worker and status.get("State", "").strip()[:1] in {"Z", "X"}:
            continue
        if owner != [uid]:
            if not owner and include_unknown_game and name == "aion2.exe":
                found[name].add(int(entry.name))
            continue
        env = process_environment(worker or entry.name)
        if prefix is None:
            in_game = _matches_appid(env, appid)
        elif name == "steam.exe":
            in_game = _steam_helper_matches(env, appid, prefix)
        else:
            actual = process_prefix(env)
            in_game = actual == prefix or (name == "questlog.exe" and actual is None)
            if include_unknown_game and name == "aion2.exe":
                in_game |= actual is None or not actual.is_dir()
                if env.get("STEAM_COMPAT_DATA_PATH"):
                    in_game |= _compat_prefix(env) != actual
        if in_game:
            found[name].add(int(entry.name))
    return found


FLATPAK_STEAM = Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"


def steam_roots(home=None):
    """Native Steam installations, each once.

    Valve's launcher keeps ~/.steam/steam (and ~/.steam/root) pointing at the
    installation, wherever the user or the distribution put it; the usual
    folders are listed after them for an installation without those links.
    """
    home = Path(home) if home else Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    roots = []
    for candidate in (home / ".steam" / "steam", home / ".steam" / "root", data / "Steam", home / "Steam"):
        root = candidate.resolve()
        if root.is_dir() and root not in roots:
            roots.append(root)
    return roots


def game_prefix(appid, roots=None):
    """The game's Wine prefix.

    Read from a running AION2.exe's environment when there is one; otherwise
    looked up in Steam's library folders, the way Steam itself lays it out.
    """
    for pid in game_processes(appid, ["aion2.exe"])["aion2.exe"]:
        env = process_environment(pid)
        if env.get("STEAM_COMPAT_DATA_PATH"):
            prefix = Path(env["STEAM_COMPAT_DATA_PATH"]) / "pfx"
            if not prefix.is_absolute() or process_prefix(env) != prefix.resolve():
                raise RuntimeError("The running game's Wine prefix does not match Steam's compatdata path.")
            # Proton needs the compatdata directory even when pfx is a symlink.
            return prefix
        if env.get("WINEPREFIX"):
            return Path(env["WINEPREFIX"])
    roots = steam_roots() if roots is None else roots
    lists = [root / "steamapps" / "libraryfolders.vdf" for root in roots]
    for libraries in lists:
        for library in [Path(m) for m in re.findall(r'"path"\s+"([^"]+)"', _read(libraries))]:
            prefix = library / "steamapps" / "compatdata" / str(appid) / "pfx"
            if (prefix / "drive_c").is_dir():
                return prefix
    if not roots and FLATPAK_STEAM.is_dir():
        raise RuntimeError(f"Only a Flatpak Steam was found ({FLATPAK_STEAM}). A2Qlinux needs Steam from "
                           "the distribution's packages or from Valve; see docs/INSTALL.md.")
    looked = ", ".join(map(str, lists)) or "no Steam installation found"
    raise RuntimeError(f"AION 2's Wine prefix was not found in Steam's libraries ({looked}). "
                       "Start the game once from Steam so the prefix exists. A2Qlinux supports AION 2 "
                       "from Steam only; other launchers (PURPLE, Lutris, Heroic) are not supported yet.")


def install_bridge_dll(prefix):
    """Put our wpcap.dll at C:\\Windows\\System32\\Npcap\\wpcap.dll in the game prefix.

    Replaces only what this project put there: the empty marker earlier
    versions created, or an older build of our DLL (recognised by its
    signature string). Any other file - a real Npcap, say - is left alone and
    reported, since overwriting it is not ours to decide.
    """
    if not BRIDGE_DLL.is_file():
        raise RuntimeError(f"{BRIDGE_DLL} is missing; in a source checkout build it with: bash bridge/build.sh")
    ours = BRIDGE_DLL.read_bytes()
    target = prefix / "drive_c" / "windows" / "system32" / "Npcap" / "wpcap.dll"
    if target.exists():
        current = target.read_bytes()
        if current == ours:
            return
        if current and BRIDGE_SIGNATURE not in current:
            raise RuntimeError(f"{target} is not ours (a real Npcap?); not replacing it. "
                               "Move it away if Questlog should use the Linux capture bridge.")
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_bytes(ours)
    temporary.replace(target)
    log(f"Installed the capture bridge DLL at {target}.")


def install_focus_dll(questlog_dir):
    """Put our version.dll beside Questlog.exe (§6.12); True when ours is there.

    Questlog's folder is replaced by every Questlog update, so this runs
    before every start. A version.dll that is not ours (recognised by its
    signature string) is left alone and reported, and the override is not
    set; Wine may still load that file, as it loads a version.dll beside the
    program by default (§6.12).
    """
    target = Path(questlog_dir) / "version.dll"
    if not FOCUS_DLL.is_file():
        log(f"{FOCUS_DLL} is missing; Questlog's overlays stay over other programs when the game is not "
            "in front (in a source checkout build it with: bash bridge/build.sh).")
        return False
    try:
        ours = FOCUS_DLL.read_bytes()
        if target.exists():
            current = target.read_bytes()
            if current == ours:
                return True
            if FOCUS_SIGNATURE not in current:
                log(f"{target} is not A2Qlinux's; leaving it. Questlog's overlays stay over other programs "
                    "when the game is not in front.")
                return False
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(ours)
        temporary.replace(target)
    except OSError as error:
        log(f"Could not put version.dll beside Questlog ({error}); Questlog's overlays stay over other "
            "programs when the game is not in front.")
        return False
    return True


def focus_dll_ours(questlog_dir):
    """Whether the version.dll beside Questlog.exe is ours, so Wine may load it (version=n,b)."""
    try:
        return FOCUS_SIGNATURE in (Path(questlog_dir) / "version.dll").read_bytes()
    except OSError:
        return False


def game_proton_processes(appid, prefix=None):
    """[(pid, args)] of Proton's own processes starting or running this game, this user's.

    Proton's process is `python3 <folder>/proton <verb> <...>AION2.exe`, the
    game's parent for as long as it runs; <verb> is `waitforexitandrun` as
    Steam starts it, or `run` once a2qlinux-steam has switched it. Steam's
    reaper and the runtime container carry the original command line too, so
    only that exact shape counts.
    """
    found, uid = [], str(os.getuid())
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        args = _read(f"/proc/{entry.name}/cmdline", 8192).split("\0")
        if len(args) < 4 or not Path(args[0]).name.startswith("python") or not args[1].endswith("/proton") \
                or args[2] not in ("waitforexitandrun", "run") or exe_name(args[3]) != "aion2.exe":
            continue
        status = dict(line.split(":", 1) for line in _read(f"/proc/{entry.name}/status").splitlines() if ":" in line)
        if status.get("Uid", "").split()[:1] != [uid]:
            continue
        env = process_environment(entry.name)
        if not _matches_appid(env, appid, strict=prefix is not None):
            continue
        # Proton derives its prefix from compatdata, replacing any inherited WINEPREFIX.
        if prefix is not None and _compat_prefix(env) != prefix:
            continue
        found.append((int(entry.name), args))
    return found


def running_game_proton(appid, prefix=None):
    """The Proton folder the game is being started or runs with now, or None (a2qlinux.proton)."""
    for _, args in game_proton_processes(appid, prefix):
        return Path(args[1]).parent
    return None


def steam_launch_pending(appid, prefix=None):
    """True while Steam is starting the game and Proton waits for a free prefix.

    Steam starts the game with Proton's `waitforexitandrun` verb, which first
    waits (`wineserver -w`) until nothing runs in the game's Wine prefix any
    more. A Questlog started before the game keeps that prefix busy, so the
    game would wait for as long as Questlog runs. That Proton process stays
    on as the game's parent once the game runs, so a running AION2.exe means
    the launch is no longer pending.
    """
    if game_processes(appid, ["aion2.exe"], prefix)["aion2.exe"]:
        return False
    # Only Proton's own process still waiting counts; one switched to "run" is not waiting.
    return any(args[2] == "waitforexitandrun" for _, args in game_proton_processes(appid, prefix))


def wait_for_game_or_cancel(appid, prefix=None):
    """After yielding to Steam: wait for the game, or for Steam to give up."""
    quiet_since = None
    while not game_processes(appid, ["aion2.exe"], prefix)["aion2.exe"]:
        if steam_launch_pending(appid, prefix):
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= 10:
            log("Steam is no longer starting AION 2; reopening Questlog without the game.")
            return
        time.sleep(0.5)
    time.sleep(2)
    log("AION 2 is running; reopening Questlog.")


# ------------------------------------------------------------------ capture

def system_dumpcap():
    found = shutil.which("dumpcap")
    if not found:
        raise RuntimeError("dumpcap is missing. Run a2qlinux-setup, which names the package to install.")
    path = Path(found).resolve(strict=True)
    info = path.stat()
    if info.st_uid != 0 or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise RuntimeError(f"{path} is not the root-owned dumpcap from the distribution.")
    return path


def interface_address(name):
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        result = fcntl.ioctl(sock.fileno(), 0x8915, name.encode()[:15].ljust(256, b"\0"))
    return socket.inet_ntoa(result[20:24])


def usable_interfaces():
    """{name: IPv4 address} of every interface besides lo that has one."""
    usable = {}
    for _, name in socket.if_nameindex():
        if name == "lo":
            continue
        try:
            usable[name] = interface_address(name)
        except OSError:
            continue
    return usable


def start_dumpcap(dumpcap, interface, address):
    command = [str(dumpcap), "-i", interface, "-p", "-F", "pcap", "-q", "-s", "262144", "-B", "8",
               "--update-interval", "20", "-f", f"tcp and host {address} and port {GAME_PORT}", "-w", "-"]
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)


# What dumpcap writes to stderr on every start, even with -q: the interface it
# opened and where the packets go ("-" = its stdout, the pipe to this launcher).
# Our own "Capturing on <name> (<address>)" line says the same, so these two are
# not repeated; read bare, "File: -" looks like a file being sent somewhere.
DUMPCAP_START_LINES = (re.compile(r"Capturing on '.*'"), re.compile(r"File: -"))


def relay_dumpcap_messages(name, stream, log=log):
    """Thread body: pass one dumpcap's own messages on, marked with its interface.

    Everything but the start banner is passed on: error messages (why a capture
    ended) and the counts dumpcap writes when it stops, dropped packets included.
    """
    for raw in stream:
        line = raw.decode("utf-8", "replace").rstrip()
        if line and not any(pattern.fullmatch(line) for pattern in DUMPCAP_START_LINES):
            log(f"dumpcap on {name}: {line}")


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


# Link types Questlog's frame decoder reads (Ethernet; BSD loopback; raw IP, as
# on WireGuard and OpenVPN tun); frames of any other type it skips without a word.
QUESTLOG_LINKTYPES = {1: "Ethernet", 0: "loopback", 108: "loopback", 12: "raw IP", 101: "raw IP"}


def pump_records(name, stream, server, status, capture, log=log):
    """Thread body: hand one interface's packets to the bridge; record how it ended."""
    try:
        for header, record in read_records(stream):
            if header is not None:
                linktype = struct.unpack("<I", header[20:24])[0]
                if linktype not in QUESTLOG_LINKTYPES:
                    log(f"Interface {name} delivers link type {linktype}, which Questlog cannot read "
                        f"(it reads {', '.join(sorted(set(QUESTLOG_LINKTYPES.values())))}); "
                        "game traffic on it will not be counted.")
            server.publish(name, header, record)
            if record is not None:
                status["packets"] += 1
                status["last_packet"] = time.monotonic()
        capture["error"] = "dumpcap stopped"
    except (ValueError, OSError) as error:
        capture["error"] = f"capture stream unreadable: {error}"


CAPTURE_SCAN_EVERY = 3   # s between looks at which interfaces are up (a VPN coming up or going down)
CAPTURE_RETRY_EVERY = 30  # s before a dumpcap that failed on an interface still up is tried again


def interface_index(name):
    """The kernel's index of an interface, or None when it is gone. An interface
    deleted and created again under the same name (a VPN switching servers)
    gets a new index, while a link going down and up keeps it."""
    try:
        return socket.if_nametoindex(name)
    except OSError:
        return None


def game_connection_addresses(path="/proc/net/tcp"):
    """Local IPv4 addresses of established connections to the game's port, from the kernel's table."""
    addresses = set()
    for line in _read(path, limit=4 << 20).splitlines()[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[3] != "01":                # 01 = ESTABLISHED
            continue
        local, remote = fields[1], fields[2]
        if int(remote.split(":")[1], 16) != GAME_PORT:
            continue
        addresses.add(socket.inet_ntoa(struct.pack("<I", int(local.split(":")[0], 16))))
    return addresses


class Captures:
    """One dumpcap per usable interface, kept in step with the interfaces that are up.

    Each interface is a channel of the bridge; Questlog chooses among them by
    the address of its game connection (pcap_findalldevs), so whichever one
    the game uses - the network card, a VPN - is the one it reads. `wanted`
    (settings `interface`, --interface) limits capture to those names; empty
    means every interface with an IPv4 address besides lo.
    """

    def __init__(self, dumpcap, server, wanted, status, log=log, notify=None, interfaces=usable_interfaces,
                 start=None, game_addresses=game_connection_addresses, index_of=interface_index):
        self.dumpcap = dumpcap
        self.server = server
        self.wanted = tuple(wanted)
        self.status = status
        self.log = log
        self.notify = notify or (lambda text: None)
        self.interfaces = interfaces
        self.start = start or start_dumpcap
        self.game_addresses = game_addresses
        self.index_of = index_of
        self.reported = set()   # (name, address) whose failure was reported: once per launcher run
        self.told_uncaptured = set()
        self.running = {}       # name -> {"address", "index", "process", "error"}
        self.failed = {}        # name -> (address, retry at): dumpcap failed there; retried at that time,
                                # or at once when the address changes
        self.told_missing = set()
        self.told_none = False
        self.next_scan = 0.0

    def scan(self, now=None):
        now = time.monotonic() if now is None else now
        if now < self.next_scan:
            return
        self.next_scan = now + CAPTURE_SCAN_EVERY
        up = self.interfaces()
        every_address = set(up.values())     # before the settings' filter: which addresses exist at all
        if self.wanted:
            for name in self.wanted:
                if name not in up and name not in self.told_missing:
                    self.log(f"Interface {name} (from the settings) is not up or has no IPv4 address; "
                             f"capture starts on it when it comes up. Up now: {', '.join(up) or 'none'}.")
                    self.told_missing.add(name)
                elif name in up:
                    self.told_missing.discard(name)
            up = {name: address for name, address in up.items() if name in self.wanted}
        for name, capture in list(self.running.items()):
            if name not in up:
                self._stop(name)
                self.log(f"Interface {name} is gone (a VPN switched off?); capture there stopped.")
            elif up[name] != capture["address"]:
                self._stop(name)
                self.log(f"Interface {name} changed its address from {capture['address']} to {up[name]}; "
                         "capturing there again.")
            elif self.index_of(name) != capture["index"]:
                # Deleted and created again between two scans (a VPN switching servers takes
                # under a second): dumpcap ended with the old interface; not a failure.
                self._stop(name)
                self.log(f"Interface {name} was created anew (a VPN reconnecting?); capturing there again.")
            elif capture["process"].poll() is not None:
                self._stop(name)
                self.failed[name] = (capture["address"], now + CAPTURE_RETRY_EVERY)
                if (name, capture["address"]) in self.reported:
                    continue
                self.reported.add((name, capture["address"]))
                # dumpcap's own message is meant to stand above ours: let its relay finish.
                capture["messages"].join(timeout=1)
                reason = capture["error"] or "dumpcap stopped"
                self.log(f"Capture on {name} ({capture['address']}) ended: {reason} "
                         f"(dumpcap exit code {capture['process'].returncode}; its own message, if any, is above). "
                         "Run a2qlinux-setup, which tests capture permission and says what to do. "
                         f"{name} is tried again every {CAPTURE_RETRY_EVERY} s, and at once when its "
                         "address changes; this is not reported again.")
                self.notify(f"Capture on {name} stopped, so Questlog gets no game data from it. "
                            "See proton-stream/launcher.log for details.")
        for name in [n for n, (address, retry_at) in self.failed.items()
                     if address != up.get(n) or now >= retry_at]:
            del self.failed[name]
        for name, address in up.items():
            if name in self.running or name in self.failed:
                continue
            self.server.add_interface(name, address)
            capture = {"address": address, "index": self.index_of(name),
                       "process": self.start(self.dumpcap, name, address), "error": None}
            self.running[name] = capture
            threading.Thread(target=pump_records, args=(name, capture["process"].stdout, self.server,
                                                         self.status, capture, self.log), daemon=True).start()
            capture["messages"] = threading.Thread(target=relay_dumpcap_messages, daemon=True,
                                                   args=(name, capture["process"].stderr, self.log))
            capture["messages"].start()
            self.log(f"Capturing on {name} ({address}), TCP port {GAME_PORT}.")
        if not up and not self.told_none:
            self.log("No network interface with an IPv4 address is up" + (" among those in the settings"
                     if self.wanted else "") + "; capture starts as soon as one is.")
            self.told_none = True
        elif up:
            self.told_none = False
        self._check_game_connection(every_address)

    def _check_game_connection(self, every_address):
        """Say so when the game's connection uses an address no capture covers: Questlog would get nothing."""
        captured = {capture["address"]: name for name, capture in self.running.items()}
        uncaptured = self.game_addresses() - set(captured)
        for address in uncaptured - self.told_uncaptured:
            if address not in every_address:
                # The kernel keeps a connection "established" after its address has gone (a VPN
                # switched off) until the game gives up on it; nothing passes there meanwhile.
                self.log(f"AION 2's connection to its server still uses {address}, which no network interface "
                         "has any more (a VPN switched off?). Nothing can pass on that connection: the game "
                         "has to reconnect, and Questlog follows it once it has.")
                self.notify(f"AION 2's connection lost its network ({address} is gone, a VPN switched off?); "
                            "the game has to reconnect.")
                continue
            why = (f"the setting 'interface' limits capture to {', '.join(self.wanted)}" if self.wanted
                   else "no capture runs on its interface")
            self.log(f"AION 2's connection to its server uses {address}, which A2Qlinux does not capture on "
                     f"({why}), so Questlog gets no game data. Capturing on: "
                     f"{', '.join(f'{n} ({a})' for a, n in captured.items()) or 'nothing'}.")
            self.notify(f"AION 2 uses {address}, which A2Qlinux does not capture on. See proton-stream/launcher.log.")
        self.told_uncaptured = uncaptured

    def _stop(self, name):
        capture = self.running.pop(name)
        self.server.remove_interface(name)
        stop_process(capture["process"])

    def stop(self):
        for name in list(self.running):
            self._stop(name)


# ------------------------------------------------------------------- session

def session_lock(directory):
    """Hold a lock for as long as this launcher runs; refuse a second launcher.

    A second launcher would start a second bridge and a second Questlog launch
    that hands over to the running one, which stays on the first bridge. The lock is released by
    the kernel when this process ends, however it ends.
    """
    import fcntl
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory / ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeError("A2Qlinux is already running in another window; use that one.") from None
    # The desktop entry signals this PID (SIGUSR1/SIGUSR2) instead of starting a second launcher.
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
    return fd


def prefix_lock(prefix):
    """Serialize launchers using different Questlog folders in one Wine session."""
    import fcntl
    fd = os.open(prefix, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        os.close(fd)
        if isinstance(error, BlockingIOError):
            raise RuntimeError("Another A2Qlinux is using the game's Wine prefix.") from None
        raise
    return fd


def proton_invocations():
    """This user's runinprefix commands, including the scope, runtime and inner shell."""
    uid = str(os.getuid())
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        args = _read(f"/proc/{entry.name}/cmdline", 8192).split("\0")
        if "runinprefix" not in args:
            continue
        i = args.index("runinprefix")
        if not i or i + 1 >= len(args) or not args[i-1].endswith("/proton"):
            continue
        status = _read(f"/proc/{entry.name}/status")
        if not any(line.startswith("Uid:") and line.split()[1:2] == [uid] for line in status.splitlines()):
            continue
        # Proton's interpreter no longer carries the shell's $0 in argv.
        # Its inherited marker still identifies exactly this invocation.
        marker = (args[i-2] if i >= 2 and args[i-2].endswith(".exit")
                  else process_environment(entry.name).get("A2QLINUX_QUESTLOG_EXIT"))
        yield entry.name, Path(args[i+1]), Path(marker) if marker else None


class QuestlogSession:
    """The last bridge in this installation, then our own, under both locks."""

    def __init__(self, wine, directory):
        self.wine = wine
        self.prefix = wine.prefix.resolve()
        self.log_path = directory / "questlog.log"
        self.path = directory / ".bridge-id"
        try:
            self.digest = self.path.read_bytes().strip()
        except FileNotFoundError:
            self.digest = None

    @staticmethod
    def fingerprint(bridge):
        return hashlib.sha256(bridge.encode()).hexdigest().encode()

    def previous_proton_running(self, executable):
        """Any pending Questlog in our prefix blocks startup, even from a different folder.

        This check never authorizes shutdown. Only owns() can do that.
        """
        for pid, program, marker in proton_invocations():
            if program != executable and not (exe_name(str(program)) == exe_name(str(executable)) == "questlog.exe"):
                continue
            env = process_environment(pid)
            # Even an older launcher can have leaked an unrelated WINEPREFIX
            # into a wrapper. Proton uses the compatdata directory.
            target = _compat_prefix(env) if env.get("STEAM_COMPAT_DATA_PATH") else process_prefix(env)
            if target not in (None, self.prefix):
                continue
            # The runtime may still be hosting the game after the shell
            # reported Questlog's exit and the launcher consumed the marker.
            if marker and marker.parent in (program.parent / "proton-stream", self.path.parent):
                try:
                    if marker.stat().st_size:
                        continue
                except FileNotFoundError:
                    continue
            return True
        return False

    def require_idle(self, executable):
        if self.previous_proton_running(executable) or self.pids():
            raise RuntimeError("The previous Questlog is still running. Another copy will not be started.")

    def claim(self, bridge):
        # Only the fingerprint survives a crash. Never write the bridge credential.
        digest = self.fingerprint(bridge)
        if digest == self.digest:
            return
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as out:
            out.write(digest)
        Path(out.name).replace(self.path)
        self.digest = digest

    def owns(self, pid, *, marker=None):
        env = process_environment(pid)
        if not env and (worker := questlog_worker(pid)):
            env = process_environment(worker)
        if marker is not None and env.get("A2QLINUX_QUESTLOG_EXIT") != str(marker):
            return False
        bridge = env.get("QUESTLOG_PROTON_BRIDGE")
        return bool(bridge and self.digest == self.fingerprint(bridge) and process_prefix(env) == self.prefix)

    def pids(self, timeout=0):
        return remaining_questlog(timeout, self.prefix)

    def require_owned(self, pids):
        # A renderer can exit between enumeration and reading its environment.
        unknown = {pid for pid in pids if not self.owns(pid)}
        if unknown and unknown.intersection(self.pids()):
            raise RuntimeError("Questlog is running outside this launcher or its ownership could not be verified. "
                               "Close that copy and start A2Qlinux again.")
        return pids - unknown


# ----------------------------------------------------------- tray and quit

CTL = BIN / "questlog_ctl.exe"
UNIX_EPOCH_FILETIME = 116444736000000000   # 100 ns ticks between the Windows and Unix epochs
SAVE_WAIT = 10.5   # s after the last game data before Questlog may be ended: it saves pending data within 10 s


class Requests:
    """What the user asked for: from our tray icon (a reader thread) and the desktop entry (signals).

    A deque, because its append and popleft are atomic and take no lock that
    a signal handler could interrupt.
    """

    def __init__(self):
        self._items = collections.deque()

    def put(self, item):
        self._items.append(item)

    def take(self):
        items = []
        while self._items:
            items.append(self._items.popleft())
        return items


class QuitControl:
    """Quitting from our tray icon, and the requests that call it off.

    Electron's session end - the only way to end Questlog from outside - skips
    Questlog's own saving, and Questlog writes pending data within 10 s of
    receiving it. So Questlog is ended SAVE_WAIT seconds after the last game
    data reached it: at once if that was long enough ago (no game, or the game
    closed), otherwise hidden at once - our icon goes, its window closes to the
    background - and ended when the time is up. Opening it again before then
    (SIGUSR1, our icon) or the game being started from Steam (SIGUSR2) calls
    the quit off.

    handle() returns the actions to carry out, in order:
      tray-off / tray-on   stop / start our tray icon
      close-window         hide Questlog's main window (only when ending is not immediate)
      show-window          show Questlog's main window
    """

    def __init__(self, save_wait=SAVE_WAIT):
        self.save_wait = save_wait
        self.reset()

    @property
    def quitting(self):
        return self.due_at is not None

    def handle(self, request, now, last_data=None):
        """last_data: monotonic time of the last game data Questlog received, or None."""
        if self.restarting:
            return []  # Open and Steam's keep request are satisfied by the new launch.
        if request in ("quit", "restart"):
            if self.quitting:
                return []
            self.restarting = request == "restart"
            self.due_at = max(now, last_data + self.save_wait) if last_data is not None else now
            if self.restarting or self.due_at <= now:
                return ["tray-off"]
            return ["tray-off", "close-window"]
        if request == "open":
            if self.quitting:
                self.due_at = None
                return ["tray-on", "show-window"]
            return ["show-window"]
        if request == "keep":
            if self.quitting:
                self.due_at = None
                return ["tray-on"]
            return []
        raise ValueError(f"unknown request {request!r}")

    def due(self, now):
        return self.quitting and now >= self.due_at

    def reset(self):
        self.due_at = None
        self.restarting = False


def questlog_main(pid):
    command = _read(f"/proc/{pid}/cmdline", 4096)
    return exe_name(command.split("\0", 1)[0]) == "questlog.exe" and "\0--type=" not in command


def run_ctl(session, command, log_path, *options, output=None, expected=None, cutoff=None):
    """Check all owners before calling Wine. Return None if no session end could be sent."""
    if cutoff is None:
        cutoff = UNIX_EPOCH_FILETIME + time.time_ns() // 100
    pids = session.pids()
    if not pids or (expected is not None and not expected.intersection(pids)):
        return None if command == "end-session" else 0
    try:
        owned = session.require_owned(pids)
    except RuntimeError as error:
        if command == "end-session":
            raise
        log(f"Skipping {command}: {error}")
        return -1
    eligible = owned if expected is None else owned.intersection(expected)
    if not eligible or (command in ("end-session", "close-window") and not any(map(questlog_main, eligible))):
        return None if command == "end-session" else 0
    wine = session.wine
    options = (*options, f"--before={cutoff}")
    timeout = 15 if command == "end-session" else 120
    with log_path.open("ab") as wine_log:
        try:
            done = subprocess.run(wine.command(CTL, command, *options), env=wine.environment(share=[CTL.parent]),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=wine_log,
                                  timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            log(f"questlog_ctl.exe {command} did not finish within {timeout} s.")
            return -1
    lines = [line for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
    if output is not None:
        output.extend(lines)
    for line in lines:
        log(f"Questlog control: {line}")
    if not lines:
        log(f"questlog_ctl.exe {command} printed nothing (exit code {done.returncode}); "
            f"Wine's output is in {log_path}.")
    return done.returncode


def run_ctl_async(session, command, log_path):
    cutoff = UNIX_EPOCH_FILETIME + time.time_ns() // 100
    threading.Thread(target=run_ctl, args=(session, command, log_path),
                     kwargs={"cutoff": cutoff}, daemon=True).start()


def hide_questlog_tray_icon(session, log_path, timeout=60, *, borderless=False, current=lambda: True):
    """Hide Questlog's own tray icon and optionally remove its main window frame once it runs.

    Not at the same moment as Questlog's launch: with no Wine session running
    yet, two launches starting together can bring up two
    separate sessions in the prefix, and questlog_ctl.exe would then look for
    the icon in one where Questlog does not run.
    """
    def measure(pids):
        lines = []
        run_ctl(session, "window-margin", log_path, output=lines, expected=pids)
        return frame.measurement(lines)

    def hide():
        deadline = time.monotonic() + timeout
        while not (pids := session.pids()):
            if not current():
                return
            if time.monotonic() > deadline:
                log(f"Questlog did not start within {timeout} s; its own tray icon was not hidden.")
                return
            time.sleep(0.5)
        time.sleep(2)
        if not current():
            return
        if not borderless:
            run_ctl(session, "hide-tray", log_path, expected=pids)
            return
        lines = []
        run_ctl(session, "hide-tray", log_path, "--borderless", output=lines, expected=pids)
        target = frame.measurement(lines)
        if target and current():
            try:
                frame.watch(*target, pids, lambda: measure(pids))
            except Exception as error:  # XWayland or the window may have disappeared.
                log(f"Could not follow Questlog's window frame: {error}")
    threading.Thread(target=hide, daemon=True).start()


class Tray:
    """Our tray icon (a2qlinux/tray.py); what is chosen there goes into requests.

    It runs in its own session, so a Ctrl+C meant for this launcher does not
    reach it; it ends when its stdin closes. If it ends by itself, "tray-died"
    is put into requests so that Questlog's own icon can be shown again.

    news: a callable giving update.update_news's (short, full) or None; sent
    to the icon when it starts and on refresh(), so the menu carries a
    refused or staged Questlog version for as long as that holds.
    """

    def __init__(self, requests, news=lambda: None):
        self.requests = requests
        self.news = news
        self.process = None
        self.stopping = False
        self.writing = threading.Lock()     # refresh() runs in the update thread

    def start(self):
        if self.process and self.process.poll() is None:
            return
        self.stopping = False
        self.process = subprocess.Popen([sys.executable, "-m", "a2qlinux.tray"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, start_new_session=True)
        self.reader = threading.Thread(target=self._read, args=(self.process,), daemon=True)
        self.reader.start()
        self.refresh()

    def refresh(self):
        """Send the current news to the icon (update.update_news); nothing when it does not run."""
        try:
            news = self.news()
        except Exception as error:       # the news must never stop the launcher; say why it is missing
            log(f"Could not work out the update news for the tray icon: {error!r}")
            return
        line = "news" if not news else "news " + "\t".join(part.replace("\t", " ").replace("\n", " ")
                                                           for part in news)
        with self.writing:
            process = self.process
            if not process or process.poll() is not None:
                return
            try:
                process.stdin.write((line + "\n").encode())
                process.stdin.flush()
            except (OSError, ValueError):
                pass                     # it is ending (stop() may have closed the pipe); _read reports that

    def _read(self, process):
        for line in process.stdout:
            word = line.decode("utf-8", "replace").strip()
            if word in ("open", "restart", "quit"):
                self.requests.put(word)
        code = process.wait()
        if not self.stopping:
            log(f"Our tray icon stopped by itself (exit code {code}).")
            self.requests.put("tray-died")

    def stop(self):
        process, self.process = self.process, None
        if not process:
            return
        self.stopping = True
        try:
            process.stdin.close()
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=3)
        # Drain actions already written by the old icon before deciding
        # whether a crash should end the launcher.
        self.reader.join(timeout=3)


def find_questlog_window(session=None):
    """X window id of Questlog's main window while it is shown, else None.

    Shown windows are in the window manager's _NET_CLIENT_LIST; a hidden one
    is not. Recognised by title "Questlog" and a _NET_WM_PID that is one of
    Questlog's processes (overlay windows are not managed, so not listed).
    """
    from Xlib import X, display
    screen = display.Display()
    try:
        pids = session.pids() if session else remaining_questlog()
        if session:
            session.require_owned(pids)
        listed = screen.screen().root.get_full_property(screen.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
        pid_atom = screen.intern_atom("_NET_WM_PID")
        for wid in (listed.value if listed else []):
            window = screen.create_resource_object("window", wid)
            try:
                name = window.get_wm_name()
                pid = window.get_full_property(pid_atom, X.AnyPropertyType)
            except Exception:      # the window went away meanwhile
                continue
            if isinstance(name, bytes):
                name = name.decode("utf-8", "replace")
            if name == "Questlog" and pid and pid.value[0] in pids:
                return wid
        return None
    finally:
        screen.close()


def activate_questlog_window(session, cancelled, timeout=15):
    """Bring Questlog's main window to the front once it is shown.

    Questlog shows it itself when it is started a second time, but Wine does
    not let it take the focus (no recent user input in its process;
    docs/ARCHITECTURE.md §6.3), so KWin is asked instead, through
    _NET_ACTIVE_WINDOW (xdotool).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cancelled.is_set():
            return False
        wid = find_questlog_window(session)
        if wid and not cancelled.is_set():
            subprocess.run(["xdotool", "windowactivate", str(wid)], check=False, timeout=3)
            return True
        time.sleep(0.3)
    log(f"Questlog's window did not appear within {timeout} s of asking for it.")
    return False


class WindowHandover(threading.Thread):
    """A second Electron invocation can still become a main process if the first dies."""

    def __init__(self, process, session):
        super().__init__(daemon=True)
        self.process = process
        self.session = session
        self.cancelled = threading.Event()

    def run(self):
        try:
            self.process.wait()
            if not self.cancelled.is_set():
                activate_questlog_window(self.session, self.cancelled)
        except Exception as error:
            log(f"Could not activate Questlog: {error}")

    def finish(self):
        self.cancelled.set()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return False
        return True


def ready_main_pids(processes):
    return {pid for pid, helper, threads in processes if not helper and threads > 1}


def show_questlog_window(start_again, pending=None, *, session=None):
    """Raise an existing window. Only a hidden, running copy needs Electron's handover."""
    if pending and pending.is_alive():
        return pending
    try:
        wid = find_questlog_window(session)
    except Exception as error:
        log(f"Could not check the Questlog window: {error}")
        notify("Cannot check Questlog's window. Choose Restart Questlog from the tray if it is stuck.")
        return None
    try:
        if wid:
            subprocess.run(["xdotool", "windowactivate", str(wid)], check=True, timeout=3)
            return None
        mains = ready_main_pids(questlog_process_states(session))
        if not mains:
            log("No Questlog main process to show.")
            notify("Questlog is not ready. If it stays stuck, choose Restart Questlog from the tray.")
            return None
        handover = start_again(mains)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        log(f"Could not open Questlog's window: {error}")
        return None

    task = WindowHandover(handover, session)
    task.start()
    return task


# ------------------------------------------------------------------- launch

UPDATE_CHECK_EVERY = 6 * 3600   # s between checks for a new Questlog; set from config (update_check_hours)
# Bytes/s a Questlog download may use while AION 2 runs (0.1.54, 129 MB: 123 s measured), so that
# it never takes a line's whole bandwidth from the game's connection.
UPDATE_RATE_DURING_GAME = 1 << 20
UPDATE_TRIAL = 60               # s: a just-updated Questlog that exits sooner is rolled back


def notify(text):
    """Desktop notification, for what the user should know even with the terminal hidden."""
    try:
        subprocess.run(["notify-send", f"--app-name={APP_NAME}", f"--icon={ICON}", APP_NAME, text],
                       check=False, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        log(f"Could not show a notification: {error}")


def update_rate_limit():
    """The download limit right now: UPDATE_RATE_DURING_GAME while AION 2 runs, else none."""
    return UPDATE_RATE_DURING_GAME if game_processes(APPID, ["aion2.exe"])["aion2.exe"] else None


def notify_unless_playing(text):
    """notify(), except while AION 2 runs: then the line in the status window and the log is enough.

    For news that asks nothing of the player ("Questlog X is ready", which
    installs by itself at the next start), so that no popup comes up over
    the game.
    """
    if not game_processes(APPID, ["aion2.exe"])["aion2.exe"]:
        notify(text)


def check_for_updates(questlog_dir, state_dir, checked=lambda: None):
    """Thread body: stage new Questlog versions, 60 s after the start and then every UPDATE_CHECK_EVERY.

    Also while the game runs, with the download slowed (update_rate_limit):
    deferring it to a moment without the game meant that a player who starts
    Questlog with the game and closes it with the game was never checked for.
    """
    time.sleep(60)
    while True:
        questlog_update.stage(questlog_dir, state_dir, log, notify, rate_limit=update_rate_limit,
                              notify_ready=notify_unless_playing)
        checked()
        time.sleep(UPDATE_CHECK_EVERY)


GAME_EXIT_GRACE = 15      # s without AION2.exe before Questlog closes with the game; set from config (after_game_delay)
QUESTLOG_QUIT_WAIT = 20   # s for Questlog to quit after the session end


def remaining_questlog(timeout=0, prefix=None):
    """Wait for Questlog only. Its container can keep the game's Wine session alive."""
    deadline = time.monotonic() + timeout
    while True:
        pids = game_processes(APPID, ["questlog.exe"], prefix)["questlog.exe"]
        if not pids or time.monotonic() >= deadline:
            return pids
        time.sleep(0.2)


def signal_questlog(pids, signum, session):
    """Pin each process before rechecking its identity. Never signal a reused PID."""
    for pid in pids:
        try:
            fd = os.pidfd_open(pid)
            try:
                if pid in session.pids() and session.owns(pid):
                    signal.pidfd_send_signal(fd, signum)
            finally:
                os.close(fd)
        except ProcessLookupError:
            pass


def stop_remaining_questlog(pids, session):
    """After a save or a failed start, stop only this set of Questlog processes."""
    pids = session.require_owned(pids)
    if pids:
        signal_questlog(pids, signal.SIGTERM, session)
    left = session.pids(HUNG_END_WAIT)
    if left & pids:
        survivors = session.require_owned(left) & pids
        if survivors:
            signal_questlog(survivors, signal.SIGKILL, session)
        left = session.pids(2)
    if left:
        raise RuntimeError("Questlog could not be closed. Another copy will not be started.")
    log("Questlog closed.")


def wait_for_questlog_exit(saved_note, session):
    """Allow a graceful exit first, then verify that any leftovers actually went away."""
    left = session.pids(QUESTLOG_QUIT_WAIT)
    if left:
        log(f"Questlog did not quit within {QUESTLOG_QUIT_WAIT} s. Stopping its remaining processes ({saved_note}).")
        stop_remaining_questlog(left, session)
    else:
        log("Questlog closed.")


def release_questlog_start(launch, session):
    """Release Wine's start.exe /exec only after its Questlog has ended.

    A stuck waiter prevents Proton from writing the exit marker. The parent
    command, both environments and the per-invocation marker must all agree.
    """
    for parent, program, marker in list(proton_invocations()):
        if not marker or marker != launch.exit_file or program != launch.executable:
            continue
        args = _read(f"/proc/{parent}/cmdline").split("\0")
        if (len(args) < 4 or not args[1].endswith("/proton")
                or args[2:4] != ["runinprefix", str(program)]):
            continue
        for child in _read(f"/proc/{parent}/task/{parent}/children").split():
            if not child.isdigit():
                continue
            try:
                fd = os.pidfd_open(int(child))
                try:
                    cmd = _read(f"/proc/{child}/cmdline").split("\0")
                    if (exe_name(cmd[0]) != "start.exe" or cmd[1:3] != ["/exec", str(program)]
                            or f"PPid:\t{parent}\n" not in _read(f"/proc/{child}/status")):
                        continue
                    if not all(session.owns(pid, marker=marker) for pid in (parent, child)):
                        continue
                    if session.pids() or session.wine.check_prefix() != session.prefix or marker.stat().st_size:
                        return
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
                    log("Stopped the Wine start.exe still waiting for the closed Questlog.")
                    return
                finally:
                    os.close(fd)
            except (FileNotFoundError, ProcessLookupError):
                continue


def wait_for_invocation(launch, session, *, finished=False):
    """Keep both locks while a late Proton command could still produce a new main process."""
    warned = False
    while True:
        try:
            launch.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            if not warned:
                log("Still waiting for the previous Questlog command to exit. No other copy will be started.")
                warned = True
            # A handover can itself become a main process after the original exits.
            if session.pids():
                clean_up_after_exit(session, session.log_path)
            if finished:
                release_questlog_start(launch, session)


def finish_previous_launch(questlog, session):
    """Wait for Questlog's exit marker or launch failure, not the lifetime of the Wine session."""
    wait_for_invocation(questlog, session, finished=True)
    # A handover may have finished, leaving renderers just like a full launch.
    clean_up_after_exit(session, session.log_path)
    if session.pids():
        raise RuntimeError("The previous Questlog is still running. Another copy will not be started.")


def session_wineserver(prefix):
    """PID of this user's wineserver serving the game's prefix (WINEPREFIX, else STEAM_COMPAT_DATA_PATH/pfx), or None."""
    prefix = Path(prefix).resolve()
    uid = str(os.getuid())
    with os.scandir("/proc") as entries:
        for entry in entries:
            if not entry.name.isdigit() or _read(f"/proc/{entry.name}/comm").strip() != "wineserver":
                continue
            status = dict(line.split(":", 1) for line in _read(f"/proc/{entry.name}/status").splitlines() if ":" in line)
            if status.get("Uid", "").split()[:1] != [uid]:
                continue
            env = process_environment(entry.name)
            served = env.get("WINEPREFIX") or (env.get("STEAM_COMPAT_DATA_PATH", "") + "/pfx")
            if served and Path(served).resolve() == prefix:
                return int(entry.name)
    return None


def wine_session_running(prefix):
    """True while a wineserver serves the game's prefix."""
    return session_wineserver(prefix) is not None


def hidden_from_session(prefix, paths, find=session_wineserver, proc="/proc"):
    """Those of `paths` that the running Wine session's wineserver cannot see; [] with no session.

    The wineserver opens every file of the session from the container it
    runs in (a2qlinux.proton), and /proc/<pid>/root is that container's view
    of the file system. None when that view cannot be read.
    """
    pid = find(prefix)
    if pid is None:
        return []
    root = Path(proc) / str(pid) / "root"
    if not os.access(root, os.R_OK | os.X_OK):
        return None
    return [Path(path) for path in paths if not (root / str(Path(path).resolve()).lstrip("/")).exists()]


def require_session_sees(prefix, folders, find=session_wineserver, proc="/proc", log=log):
    """Raise RuntimeError, saying what to do, when the running Wine session cannot see one of `folders`.

    A session the game brought up runs in Steam's container for the game,
    which shows only some of the host's folders; Questlog cannot join it
    from one that container does not show (docs/ARCHITECTURE.md §5.3).
    """
    unseen = hidden_from_session(prefix, folders, find, proc)
    if unseen is None:
        log("Could not read what the running Wine session sees (/proc/<wineserver>/root); starting Questlog "
            "without checking that it can reach its folder.")
    elif unseen:
        raise RuntimeError(
            "AION 2's Wine session was started by the game, and the container Steam runs it in does not show "
            f"{', '.join(map(str, unseen))}, so Questlog cannot join it. That container shows your home folder, "
            + ", ".join(proton.GAME_CONTAINER_SHOWS) + " and Steam's libraries: move Questlog into one of "
            f"them (questlog_dir in {config.CONFIG_PATH}, then a2qlinux-setup), or start A2Qlinux before the "
            "game, as the Steam launch option does.")


SESSION_END_WAIT = 30   # s for the game's Wine session to close once Questlog has gone
STEAM_HELPER_WAIT = 5   # s for the game's steam.exe to end after SIGTERM
RELEASE_SETTLE = 2      # s the game's steam.exe must be alone in its launch before it is ended


def process_table():
    """{pid: (parent pid, kernel name, argv[0])} of this user's processes."""
    table = {}
    uid = str(os.getuid())
    with os.scandir("/proc") as entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            status = dict(line.split(":", 1) for line in _read(f"/proc/{entry.name}/status").splitlines() if ":" in line)
            if status.get("Uid", "").split()[:1] != [uid] or status.get("State", "").strip()[:1] in {"Z", "X"}:
                continue
            table[int(entry.name)] = (int(status.get("PPid", "0").strip() or 0), status.get("Name", "").strip(),
                                      _read(f"/proc/{entry.name}/cmdline", 4096).split("\0", 1)[0])
    return table


def is_windows_program(argv0):
    """Wine puts the program's Windows path (C:\\…, Z:/…) in argv[0]."""
    return bool(re.match(r"[A-Za-z]:[\\/]", argv0))


def game_launch_state(table, steam_pids):
    """What is left of Steam's launch of the game once AION2.exe has gone: (state, detail).

    Steam counts the game as running until its `reaper` for the game ends,
    and that waits for every process below it (the runtime container's
    pv-adverb is a subreaper and lets nothing go). Below it are Proton's
    script and steam.exe, which waits until no ordinary program is left in
    the Wine session (docs/ARCHITECTURE.md §6.7). Whose launch started the
    session's wineserver decides what can be done:

      "free"     no steam.exe of the game is left: Steam already sees the game as closed
      "release"  only steam.exe is left in the game's launch: ending it releases Steam;
                 Questlog's session is elsewhere and stays (detail: steam.exe PIDs)
      "wait"     other Windows programs of the game's launch still run (detail: their names)
      "restart"  the Wine session itself was started by the game's launch, so it lives in
                 the launch until Questlog leaves it; or the launch cannot be told
                 (detail: why)
    """
    if not steam_pids:
        return "free", None
    reapers = set()
    for pid in steam_pids:
        ancestor = table.get(pid, (0,))[0]
        while ancestor in table and table[ancestor][1] != "reaper":
            ancestor = table[ancestor][0]
        if ancestor not in table:
            return "restart", f"steam.exe {pid} has no Steam reaper above it"
        reapers.add(ancestor)
    children = collections.defaultdict(list)
    for pid, (parent, _, _) in table.items():
        children[parent].append(pid)
    below, todo = [], list(reapers)
    while todo:
        pid = todo.pop()
        for child in children[pid]:
            below.append(child)
            todo.append(child)
    if any(table[pid][1] == "wineserver" for pid in below):
        return "restart", "the game's launch started the Wine session Questlog runs in"
    others = sorted({exe_name(table[pid][2]) for pid in below
                     if is_windows_program(table[pid][2]) and pid not in steam_pids})
    if others:
        return "wait", others
    return "release", set(steam_pids)


class AfterGame:
    """What to do after the game has exited, from game_launch_state, polled.

    next() returns one action, or None while there is nothing to do yet:
      "free"     Steam sees the game as closed already; Questlog stays as it is
      "release"  end the game's steam.exe; Questlog stays as it is
      "restart"  move Questlog out of the game's session and start it again

    steam.exe must have been alone for `settle` seconds before it is ended:
    a game that restarts itself goes through it. A restart ends Questlog
    without letting it save, so it waits until `save_wait` after the last
    game data reached Questlog (with the game closed, that is about when it
    closed).
    """

    def __init__(self, exited_at, save_wait=SAVE_WAIT, settle=RELEASE_SETTLE):
        self.exited_at = exited_at
        self.save_wait = save_wait
        self.settle = settle
        self.alone_since = None

    def restart_at(self, last_data=None):
        return max(self.exited_at, last_data + self.save_wait) if last_data is not None else self.exited_at

    def next(self, state, now, last_data=None):
        if state == "free":
            return "free"
        if state != "release":
            self.alone_since = None
            return "restart" if state == "restart" and now >= self.restart_at(last_data) else None
        if self.alone_since is None:
            self.alone_since = now
        return "release" if now - self.alone_since >= self.settle else None


def end_game_steam_helper(why, pids, session):
    """End only the selected steam.exe processes in the locked session. Returns how many were ended.

    SIGTERM ends it and, with it, Proton's script, the runtime container and
    Steam's reaper, exactly as Steam's own Stop does. Tested both after the
    game's Wine session had closed (where steam.exe was seen sleeping on in
    ntsync waits the server's exit does not wake) and with Questlog's session
    still running, which it leaves alone (§6.7).
    """
    if session is None:
        return 0
    prefix = session.prefix

    def helpers():
        return game_processes(APPID, ["steam.exe"], prefix)["steam.exe"]

    orphans = set()
    for pid in pids:
        try:
            fd = os.pidfd_open(pid)
            try:
                current = game_processes(APPID, ["aion2.exe", "steam.exe"], prefix, include_unknown_game=True)
                if current["aion2.exe"] or pid not in current["steam.exe"]:
                    continue
                if not _steam_helper_matches(process_environment(pid), APPID, prefix):
                    continue
                # A path can name a different directory after a rename, even
                # though the lock is still held on the original directory.
                try:
                    if session.wine.check_prefix() != prefix:
                        log("Leaving Steam running because the selected prefix has moved.")
                        continue
                except RuntimeError as error:
                    log(f"Leaving Steam running: {error}")
                    continue
                signal.pidfd_send_signal(fd, signal.SIGTERM)
                orphans.add(pid)
            finally:
                os.close(fd)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + STEAM_HELPER_WAIT
    while orphans and time.monotonic() < deadline and helpers() & orphans:
        time.sleep(0.2)
    left = helpers() & orphans
    if orphans:
        log(f"Ended {len(orphans) - len(left)} of {len(orphans)} steam.exe left over from the game's launch "
            f"{why}; Steam sees AION 2 as closed now."
            + (f" Still running: {sorted(left)} - use Stop in Steam." if left else ""))
    return len(orphans) - len(left)


def start_questlog_log(path):
    """Begin this launcher run's questlog.log; the previous run's becomes questlog.log.1.

    One log per launcher run (relaunches within it append). The previous one
    is kept because a player who restarts A2Qlinux after a problem would
    otherwise empty the log that shows it, before making a report.
    """
    path = Path(path)
    try:
        if path.stat().st_size:
            os.replace(path, path.with_name(path.name + ".1"))
    except FileNotFoundError:
        pass
    path.write_bytes(b"")


def end_orphaned_questlog(session, log_path, wait=SAVE_WAIT):
    """End a Questlog whose launcher has gone, so that this launcher can start it with its own bridge.

    Its tray icon was hidden by that launcher and ours went with it, so the
    player cannot quit it. It is ended like a quit (end-session: Questlog's
    window only, the game is not touched), after `wait` seconds in which
    Questlog saves what it received before its bridge went away. A Questlog
    that does not answer (its window hung) is stopped by wait_for_questlog_exit.

    Each launch has its own exit file. An old launch can report its exit later.
    """
    log("Questlog is still running from an A2Qlinux that has ended (its status window was closed?), so it "
        f"gets no game traffic. Closing it in {wait:.0f} s, once it has saved, and starting it again.")
    time.sleep(wait)
    if run_ctl(session, "end-session", log_path) != 0:
        log(f"Questlog did not take the session end; its processes are stopped within {QUESTLOG_QUIT_WAIT} s.")
    wait_for_questlog_exit(f"it had {wait:.0f} s to save", session)
    if session.pids():
        raise RuntimeError("Questlog keeps running from an A2Qlinux that has ended and could not be closed. "
                           "End its Questlog.exe processes (System Monitor), then start A2Qlinux again.")


def release_steam_after_questlog(session, then=""):
    """Once Questlog has been ended with the game gone: let Steam see the game end. True if it does.

    Ending Questlog lets the game's Wine session close, but the game's
    steam.exe was seen sleeping on after that, never woken (§6.7, step 3b),
    and Steam then shows AION 2 as running for hours. So wait for the session
    to close and end any steam.exe of the game left over. Nothing to do, and
    no wait, while the game runs or when no steam.exe of it is left.
    """
    prefix = session.prefix
    initial = game_processes(APPID, ["aion2.exe", "steam.exe"], prefix)
    if initial["aion2.exe"] or not initial["steam.exe"]:
        return True
    deadline = time.monotonic() + SESSION_END_WAIT
    while time.monotonic() < deadline:
        if not wine_session_running(prefix):
            # Play may have started a new session during this wait.
            current = game_processes(APPID, ["aion2.exe", "steam.exe"], prefix)
            left = initial["steam.exe"] & current["steam.exe"]
            if left and not current["aion2.exe"]:
                end_game_steam_helper("after its Wine session had closed", left, session)
            return True
        time.sleep(0.5)
    log(f"The game's Wine session is still open {SESSION_END_WAIT} s after Questlog left it: another "
        "program in the prefix keeps it (e.g. a second meter), and Steam shows AION 2 as running "
        f"until that program ends. {then}".rstrip())
    return False


def close_questlog(session, log_path, main_pids):
    """False if the original main process vanished before we could ask it to close."""
    result = run_ctl(session, "end-session", log_path, expected=main_pids)
    if result is None or (result != 0 and not any(map(questlog_main, main_pids & session.pids()))):
        return False
    wait_for_questlog_exit("Questlog did not respond to the session end", session)
    return True


class QuestlogLaunch:
    """Questlog started so that its launch outlives it while the Wine session is in use (§5.1).

    Questlog's launch usually brings up the prefix's Wine session -
    wineserver, services, explorer.exe - inside its Steam Runtime container,
    and the game joins it; a launch that ended with Questlog would take the
    game's session along and freeze the game. The container waits until
    everything started in it has ended, so the launch lasts as long as the
    session. A shell in the container writes Questlog's own exit code to
    exit_file as soon as Questlog ends (a2qlinux.proton.Wine.command).
    poll(), wait() and returncode follow Questlog itself - the exit file - or
    the failed launch once no child is left to write the exit file.
    """

    def __init__(self, process, exit_file, executable):
        self.executable = executable
        self.process = process
        self.exit_file = Path(exit_file)
        self.returncode = None
        self._lock = threading.Lock()

    def poll(self):
        # The window activation thread and the launcher can wait concurrently.
        with self._lock:
            if self.returncode is not None:
                return self.returncode
            text = _read(self.exit_file).strip()
            if not text:
                if self.process.poll() is None:
                    return None
                # Preserve the pending marker until the last child exits. The
                # shell may have reported its status during the process scan.
                if any(marker == self.exit_file for _, _, marker in proton_invocations()):
                    return None
                text = _read(self.exit_file).strip()
            if text:
                self.returncode = int(text) if text.lstrip("-").isdigit() else -1
            else:
                self.returncode = self.process.returncode
            try:
                self.exit_file.unlink(missing_ok=True)
            except OSError as error:
                log(f"Could not remove the exit file: {error}")
            return self.returncode

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("Questlog", timeout)
            time.sleep(0.2)
        return self.returncode


START_WAIT = 30     # s for a started Questlog to start its first own process (1 s when measured)
STUCK_WAIT = 3       # s a stuck copy of Questlog's main process must last to count as a hang
START_ATTEMPTS = 2   # starts in a row that may hang before the launcher gives up


def questlog_process_states(session=None):
    """Questlog's processes in the game prefix, as (pid, helper, threads) each.

    helper: Chromium's own processes (GPU, renderers, utilities) carry
    `--type=` on their command line. Questlog's main process does not, nor
    does a copy of it that Wine has forked to start a new process but that
    has not yet become that program - which has a single thread.
    """
    states = []
    pids = session.pids() if session else remaining_questlog()
    for pid in pids:
        command = _read(f"/proc/{pid}/cmdline", 4096)
        # A dead leader's remaining threads cannot accept a window request.
        helper = not command or "\0--type=" in command
        threads = next((int(line.split(":", 1)[1]) for line in _read(f"/proc/{pid}/status").splitlines()
                        if line.startswith("Threads:")), 0)
        states.append((pid, helper, threads))
    return states


def stuck_copies(states):
    """PIDs that look like a forked copy of Questlog's main process: no `--type=`, one thread.

    Only beside a main process with threads of its own, so that a main
    process that has not started its threads yet is never taken for one.
    """
    if not any(not helper and threads > 1 for _, helper, threads in states):
        return set()
    return {pid for pid, helper, threads in states if not helper and threads == 1}


class StartWatch:
    """Whether a started Questlog came up, or hung at its start (§6.9).

    A healthy Questlog starts its GPU process about a second after its main
    process appears, and its other processes right after. Once Wine's start
    of that first process hung - the forked copy stuck in libc's environment
    lock before it could become the new program - and Questlog waited for it
    for ever, with no window and no capture. check() answers once per start:
    "up" when any of Questlog's own processes is there; "retry" when the same
    stuck copy has lasted `stuck_wait` seconds (a copy lives for a fraction
    of a second normally), or when none of Questlog's own processes came
    within `wait` seconds of its main process (some other hang, or a very
    slow start: hence the long wait); "give-up" instead of "retry" once that
    has happened `attempts` times in a row.
    """

    def __init__(self, wait=START_WAIT, stuck_wait=STUCK_WAIT, attempts=START_ATTEMPTS):
        self.wait = wait
        self.stuck_wait = stuck_wait
        self.attempts = attempts
        self.hung = 0              # hung starts in a row
        self.watching = False
        self.main_since = None
        self.stuck_since = {}      # PID of a stuck-looking copy -> when it was first seen
        self.hidden = False        # how the watched start was made, for its retry

    def started(self, hidden=False):
        self.watching = True
        self.main_pids = set()
        self.main_since = None
        self.stuck_since = {}
        self.hidden = hidden

    def observe_mains(self, mains):
        """Either the startup scan or Open may see the original main first."""
        if not self.main_pids:
            self.main_pids = mains
        return not self.main_pids.isdisjoint(mains)

    def check(self, processes, now):
        if not self.watching:
            return None
        if self.observe_mains(ready_main_pids(processes)) and any(helper for _, helper, _ in processes):
            self.watching = False
            self.hung = 0
            return "up"
        if not processes:          # not there yet (the Wine session coming up), or gone
            self.main_since = None
            self.stuck_since = {}
            return None
        if self.main_since is None:
            self.main_since = now
        stuck = stuck_copies(processes)
        self.stuck_since = {pid: self.stuck_since.get(pid, now) for pid in stuck}
        if now - self.main_since < self.wait \
                and not any(now - since >= self.stuck_wait for since in self.stuck_since.values()):
            return None
        self.watching = False
        self.hung += 1
        return "retry" if self.hung < self.attempts else "give-up"


HUNG_END_WAIT = 5    # s for a hung Questlog's processes to go after SIGTERM, before SIGKILL


def end_hung_questlog(session):
    """End a Questlog that hung at its start: SIGTERM to all its processes, SIGKILL after HUNG_END_WAIT.

    It has not got to any game data yet, so nothing is waiting to be saved,
    and the session end of §6.4 is no use here: sent to a Questlog still
    starting, it was ignored for the whole QUESTLOG_QUIT_WAIT (measured).
    Questlog only (I2): the game's session is held by Questlog's launch (§5.1).
    """
    stop_remaining_questlog(session.pids(), session)


def clean_up_after_exit(session, log_path):
    """The launch ended, but Chromium may still own windows. Never stack a new copy on top."""
    left = session.pids(2)
    if not left:
        return
    session.require_owned(left)
    if any(not helper for _, helper, _ in questlog_process_states(session)):
        # Only the wrapper exited. Give a live browser time to save its data.
        end_orphaned_questlog(session, log_path)
    else:
        log("Cleaning up leftover Questlog helpers after the main process exited.")
        stop_remaining_questlog(left, session)


def prepare_questlog(questlog_dir, state_dir, auto_update):
    """Prepare the installed files before a full start. Return whether to start an update trial."""
    questlog_update.disable_builtin_updater(questlog_dir, log)
    installed = auto_update and questlog_update.install_staged(questlog_dir, state_dir, log)
    return bool(installed)


def launch_questlog(executable, server, wine, log_path, hidden=False):
    """Track every invocation separately, including a request to show a hidden window.

    Even a handover can start Wine if the original Questlog exits in the meantime.
    Its exit file lets us wait for the program while the game keeps the runtime alive.
    """
    # Wine ships a builtin wpcap.dll and loads it instead of ours even when
    # Questlog names our file by full path; "n" makes it take the native file.
    # version=n,b: our version.dll beside Questlog.exe instead of Wine's (§6.12); only when it is ours.
    focus = ["version=n,b"] if focus_dll_ours(executable.parent) else []
    env = wine.environment(overrides=["wpcap=n"] + focus, share=[executable.parent])
    env["QUESTLOG_PROTON_BRIDGE"] = server.environment_value()
    env["PWD"] = str(executable.parent)
    # Proton turns all of Wine's messages off unless WINEDEBUG is set. Wine's errors stay in questlog.log
    # for problem reports; its fixme lines (DwmGetWindowAttribute, ten a second from Questlog's check of
    # the foreground window) do not.
    env.setdefault("WINEDEBUG", "fixme-all")
    # Inside Steam's container (pressure-vessel) Chromium cannot set up its
    # Windows sandbox: the GPU process fails with error 39 and the renderers
    # never start, so Questlog quits or shows no pages. Wine does not enforce
    # the Windows security boundaries that sandbox relies on in any case.
    # --hidden is Questlog's own switch: start with its window hidden, tray only.
    extra = ["--hidden"] if hidden else []

    def start(command):
        with log_path.open("ab") as output:
            return subprocess.Popen(command, cwd=str(executable.parent), env=env, start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)

    # The old Proton command may write its status after a restart.
    exit_file = log_path.with_name(f"questlog-{os.getpid()}-{time.monotonic_ns()}.exit")
    env["A2QLINUX_QUESTLOG_EXIT"] = str(exit_file)
    call = wine.command(executable, "--no-sandbox", *extra, exit_file=exit_file)
    # A scope of its own: whatever ends the launcher - a quit, or the
    # systemd-run service the Steam launch option starts it in - must not take
    # the session along. The launch stays this process's child either way.
    if shutil.which("systemd-run"):
        call = ["systemd-run", "--user", "--scope", "--quiet", "--collect",
                f"--unit=questlog-{os.getpid()}-{time.monotonic_ns()}", *call]
    # Publish a pending marker before the command can outlive this launcher.
    exit_file.touch(exist_ok=False)
    try:
        return QuestlogLaunch(start(call), exit_file, executable)
    except OSError:
        exit_file.unlink(missing_ok=True)
        raise


def main():
    global GAME_EXIT_GRACE, UPDATE_CHECK_EVERY
    settings, config_problems = config.load()
    GAME_EXIT_GRACE = settings.after_game_delay
    UPDATE_CHECK_EVERY = settings.update_check_hours * 3600
    default_exe = settings.questlog_dir / "Questlog.exe"
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=f"Settings file: {config.CONFIG_PATH} (options here override it).")
    parser.add_argument("--exe", type=Path, default=default_exe, help=f"Questlog.exe (default {default_exe})")
    parser.add_argument("--interface", action="append", metavar="NAME",
                        help="capture only on this network interface (repeat for several; default: every "
                             "interface with an IPv4 address, and Questlog follows the game's connection)")
    parser.add_argument("--no-auto-update", action="store_true",
                        help="do not download or install new Questlog versions (default: download them "
                             "in the background and install them at the next start)")
    parser.add_argument("--close-with-game", action="store_true",
                        help=f"close Questlog {GAME_EXIT_GRACE} s after AION 2 exits "
                             "(default: Questlog stays open, e.g. to look through fights afterwards)")
    parser.add_argument("--game-proton", type=proton.game_proton_folder, metavar="FOLDER",
                        help="the Proton folder Steam is starting AION 2 with; passed by a2qlinux-steam, so "
                             "that Questlog runs on the same Proton (default: the one that last ran the game)")
    version = shown_version()
    parser.add_argument("--version", action="version", version=f"A2Qlinux {version}")
    args = parser.parse_args()
    log(f"A2Qlinux {version} (launcher PID {os.getpid()}).")
    close_with_game = args.close_with_game or settings.after_game == "close"
    auto_update = settings.auto_update and not args.no_auto_update
    for problem in config_problems:
        log(f"Settings: {problem}")
    if config_problems:
        notify(f"{len(config_problems)} problem(s) in {config.CONFIG_PATH}; defaults used for those settings. "
               "See proton-stream/launcher.log for details.")
    if os.geteuid() == 0:
        parser.error("Run as your normal user, without sudo.")
    executable = args.exe.expanduser().resolve()
    if not executable.is_file():
        message = f"{executable} not found; install Questlog there or pass --exe."
        if not settings.show_terminal:
            notify(message)
        parser.error(message)
    requests = Requests()
    # Before the PID is published in the lock file: the default action of both would end this launcher.
    signal.signal(signal.SIGUSR1, lambda *_: requests.put("open"))
    signal.signal(signal.SIGUSR2, lambda *_: requests.put("keep"))
    locks = []
    try:
        state_dir = executable.parent / "proton-stream"
        steam_prefix = game_prefix(APPID)
        prefix = steam_prefix.resolve()
        prefix_fd = prefix_lock(prefix)
        locks.append(prefix_fd)
        locks.append(session_lock(state_dir))
        # Only the launcher holding the lock writes the file; earlier lines are kept until now.
        LOG_FILE.open(state_dir / "launcher.log")
        # Windows programs run on the game's Proton (a2qlinux.proton, §5.3): it is chosen here, before the
        # first of them, and again before every Questlog start.
        wine = proton.Wine(steam_prefix, steam_roots(), log, prefix_fd=prefix_fd)
        wine.choose(running_game_proton(APPID, prefix) or args.game_proton)
        dumpcap = system_dumpcap()
        session = QuestlogSession(wine, state_dir)
        log_path = session.log_path
        clean_up_after_exit(session, log_path)
        session.require_idle(executable)
        server = BridgeServer(log)
        focus_follower = FocusFollower(server.set_focus, log)
        focus_follower.start()
        status = {"packets": 0}
        captures = Captures(dumpcap, server, args.interface or settings.interface, status, notify=notify)
        captures.scan()
        tray = None
        try:
            game_seen = bool(game_processes(APPID, ["aion2.exe"], prefix)["aion2.exe"])
            install_bridge_dll(prefix)
            if game_seen:
                log("AION 2 is running; starting Questlog.")
            else:
                log("AION 2 is not running; starting Questlog now (saved fights, database, map). "
                    "Start the game any time - its traffic then flows to Questlog.")
            start_questlog_log(log_path)
            tray = Tray(requests, news=lambda: questlog_update.update_news(executable.parent, state_dir))
            quit_control = QuitControl()

            trial_until = 0.0      # end of a just-installed update's trial run
            main_gone_at = None
            start_watch = StartWatch()

            pending_open = active_launch = None

            def finish_open(before_close=False):
                nonlocal pending_open, active_launch
                active_launch = None
                if pending_open:
                    if not pending_open.finish():
                        # Never run orphan cleanup against the live main window.
                        # If the handover is slow, close the main first and reap
                        # the outstanding command before rollback or replacement.
                        if before_close:
                            return
                        wait_for_invocation(pending_open.process, session)
                    pending_open = None

            def finish_closed_launch():
                finish_open()
                finish_previous_launch(questlog, session)
                session.require_idle(executable)

            def start_questlog(hidden=False):
                nonlocal active_launch, trial_until, main_gone_at
                main_gone_at = None
                session.require_idle(executable)
                if prepare_questlog(executable.parent, state_dir, auto_update):
                    trial_until = time.monotonic() + UPDATE_TRIAL
                install_focus_dll(executable.parent)
                # The game's Proton as it is now: a game started meanwhile, without the launch option, may
                # run on another one than at this launcher's start (a2qlinux.proton, §5.3).
                wine.choose(running_game_proton(APPID, prefix) or args.game_proton)
                require_session_sees(prefix, [executable.parent, CTL.parent])
                log(f"Starting Questlog {questlog_update.installed_version(executable.parent) or '(version unknown)'}.")
                # Preparing an update may have taken seconds. Preserve
                # the previous identity if a surviving command has caught up.
                session.require_idle(executable)
                session.claim(server.environment_value())
                started = launch_questlog(executable, server, wine, log_path, hidden=hidden)
                active_launch = started
                start_watch.started(hidden)
                tray.start()
                hide_questlog_tray_icon(session, log_path, borderless=settings.borderless_window,
                                       current=lambda: active_launch is started)
                return started

            def start_again(mains):
                if not start_watch.observe_mains(mains):
                    raise RuntimeError("The original Questlog has already exited.")
                return launch_questlog(executable, server, wine, log_path)

            def close_current(*, stop_tray=False):
                nonlocal main_gone_at
                # Before the first PID appears, keep polling without dropping
                # requests. After it disappears, only the exit path may roll back.
                if questlog.poll() is not None:
                    return False
                pids = session.pids()
                mains = start_watch.main_pids or {pid for pid in pids if questlog_main(pid)}
                if not pids and not mains:
                    time.sleep(0.2)
                    return False
                if stop_tray:
                    tray.stop()
                    pids = session.pids()
                # A pending Open can produce another main during this wait.
                # Remember an earlier loss before the trial deadline passes.
                if mains.intersection(pids):
                    finish_open(before_close=True)
                    if questlog.poll() is not None:
                        return False
                    if close_questlog(session, log_path, mains):
                        finish_closed_launch()
                        return True
                if main_gone_at is None:
                    main_gone_at = time.monotonic()
                return False

            def read_exit_requests():
                """Fold in requests received while closing or waiting for the old Wine session."""
                queued = requests.take()
                for request in queued:
                    if request != "tray-died":
                        quit_control.handle(request, time.monotonic())
                if quit_control.restarting or ("open" in queued and not quit_control.quitting):
                    return "open"
                if "keep" in queued and not quit_control.quitting:
                    return "keep"
                return None

            def reset_game():
                nonlocal game_seen, game_gone_since, after_exit
                game_seen = False
                game_gone_since = after_exit = None

            # The first visible launch satisfies desktop requests received during setup.
            requests.take()
            questlog = start_questlog()
            if auto_update:
                threading.Thread(target=check_for_updates, args=(executable.parent, state_dir, tray.refresh),
                                 daemon=True).start()
            told = False
            game_gone_since = None
            after_exit = None
            told_waiting = False
            while True:
                if questlog.poll() is not None:
                    # Cleanup can outlast the trial even when the crash was inside it.
                    exited_at = main_gone_at if main_gone_at is not None else time.monotonic()
                    failed_trial = exited_at < trial_until
                    finish_open()
                    clean_up_after_exit(session, log_path)
                    tray.stop()
                    if not quit_control.restarting and (quit_control.quitting or (
                            close_with_game and game_gone_since is not None)):
                        session.require_idle(executable)
                        release_steam_after_questlog(session)
                    restart = read_exit_requests() is not None
                    if restart and close_with_game and game_gone_since is not None:
                        reset_game()
                    if failed_trial and (not quit_control.quitting or quit_control.restarting):
                        trial_until = 0.0
                        version = questlog_update.installed_version(executable.parent)
                        log(f"Questlog {version} ended within {UPDATE_TRIAL} s of its first start after the update "
                            f"(code {questlog.returncode}); going back to the previous version.")
                        session.require_idle(executable)
                        if questlog_update.rollback(executable.parent, state_dir, log):
                            notify(f"Questlog {version} did not start under Proton; went back to the previous "
                                   "version. See proton-stream/launcher.log for details.")
                            restart = True
                    if restart:
                        quit_control.reset()
                        questlog = start_questlog()
                        told = False
                        continue
                    break
                if main_gone_at is None and start_watch.main_pids and all(
                        "State:\tZ" in _read(f"/proc/{pid}/status") or not os.path.exists(f"/proc/{pid}")
                        for pid in start_watch.main_pids):
                    main_gone_at = time.monotonic()
                if main_gone_at is not None:
                    # Keep requests queued. A dead main can strand its window,
                    # Chromium workers and Wine's waiter before any marker arrives.
                    if time.monotonic() - main_gone_at < HUNG_END_WAIT:
                        time.sleep(0.1)
                        continue
                    log("Questlog's main process exited but Proton is still waiting. Cleaning up its session.")
                    finish_open()
                    clean_up_after_exit(session, log_path)
                    finish_previous_launch(questlog, session)
                    continue
                if not quit_control.quitting and start_watch.watching:
                    states = questlog_process_states(session)
                    verdict = start_watch.check(states, time.monotonic())
                    if verdict in ("retry", "give-up"):
                        stuck = sorted(stuck_copies(states))
                        how = (f"Wine's start of its first own process hung (stuck process "
                               f"{', '.join(map(str, stuck))})" if stuck else
                               f"none of its own processes followed within {START_WAIT} s")
                        if verdict == "retry":
                            log(f"Questlog hung at its start: {how}. Ending it and starting it again.")
                        else:
                            log(f"Questlog hung at its start again ({START_ATTEMPTS} starts in a row): {how}. "
                                "Ending it; start A2Qlinux again from the menu. If this keeps happening, "
                                "file a problem report (a2qlinux --diagnose --report).")
                        tray.stop()
                        end_hung_questlog(session)
                        finish_closed_launch()
                        if verdict == "give-up":
                            notify(f"Questlog hung at its start {START_ATTEMPTS} times in a row and was ended. "
                                   "Start A2Qlinux again from the menu. See proton-stream/launcher.log.")
                            return 1
                        questlog = start_questlog(hidden=start_watch.hidden)
                        told = False
                        continue
                for request in requests.take():
                    if request == "tray-died":
                        log("Showing Questlog's own tray icon again, so it can still be quit.")
                        run_ctl_async(session, "show-tray", log_path)
                        continue
                    was_quitting = quit_control.quitting
                    for action in quit_control.handle(request, time.monotonic(), status.get("last_packet")):
                        if action == "tray-off":
                            tray.stop()
                        elif action == "tray-on":
                            tray.start()
                        elif action == "close-window":
                            run_ctl_async(session, "close-window", log_path)
                        elif action == "show-window":
                            pending_open = show_questlog_window(start_again, pending_open, session=session)
                    if quit_control.restarting:
                        if not was_quitting:
                            log("Restarting Questlog after it has had time to save.")
                        continue
                    if request == "quit" and not was_quitting:
                        left = max(0.0, quit_control.due_at - time.monotonic())
                        if left > 0.5:
                            log(f"Quitting Questlog: hidden now, ended in {left:.0f} s, once it has saved the "
                                "last game data. Open it again before then and it keeps running.")
                        else:
                            log("Quitting Questlog now (no game data in the last "
                                f"{SAVE_WAIT:.0f} s, so nothing is waiting to be saved).")
                    elif request in ("open", "keep") and was_quitting:
                        log("Quit called off: Questlog was asked for again; it keeps running.")
                    elif request == "open":
                        log("Opening Questlog's window (asked from our tray icon or its menu entry).")
                    elif request == "keep":
                        log("The game is being started from Steam; Questlog keeps running.")
                if quit_control.due(time.monotonic()):
                    if not close_current():
                        continue
                    if not quit_control.restarting:
                        release_steam_after_questlog(session)
                    if not read_exit_requests():
                        log("Questlog has quit.")
                        return 0
                    if close_with_game and game_gone_since is not None:
                        reset_game()
                    quit_control.reset()
                    log("Starting Questlog again.")
                    questlog = start_questlog()
                    told = False
                    continue
                if not game_seen and steam_launch_pending(APPID, prefix):
                    if not close_current(stop_tray=True):
                        continue
                    log("Questlog closed for Steam to start AION 2. Waiting for the game.")
                    wait_for_game_or_cancel(APPID, prefix)
                    game_seen = bool(game_processes(APPID, ["aion2.exe"], prefix)["aion2.exe"])
                    read_exit_requests()
                    if quit_control.quitting and not quit_control.restarting:
                        return 0
                    quit_control.reset()
                    questlog = start_questlog()
                    told = False
                    continue
                captures.scan()
                if not told and status["packets"] and server.client_count():
                    log("Game traffic is flowing to Questlog.")
                    told = True
                if game_processes(APPID, ["aion2.exe"], prefix)["aion2.exe"]:
                    if not game_seen:
                        log("AION 2 has started.")
                    elif game_gone_since is not None:
                        log("AION 2 is running again.")
                    game_seen = True
                    game_gone_since = None
                    after_exit = None
                elif not game_seen:
                    pass
                elif game_gone_since is None:
                    game_gone_since = time.monotonic()
                    after_exit = AfterGame(game_gone_since)
                    told_waiting = False
                    if close_with_game:
                        log(f"AION 2 has exited; closing Questlog in {GAME_EXIT_GRACE} s unless the game comes back.")
                    else:
                        log("AION 2 has exited; Questlog stays open and waits for the next start of the game.")
                elif close_with_game:
                    if time.monotonic() - game_gone_since >= GAME_EXIT_GRACE:
                        if not close_current(stop_tray=True):
                            continue
                        release_steam_after_questlog(session)
                        if not read_exit_requests():
                            return 0
                        reset_game()
                        quit_control.reset()
                        questlog = start_questlog()
                        told = False
                        continue
                elif not quit_control.quitting:
                    steam_pids = game_processes(APPID, ["steam.exe"], prefix)["steam.exe"]
                    state, detail = game_launch_state(process_table(), steam_pids)
                    action = after_exit.next(state, time.monotonic(), status.get("last_packet"))
                    if state == "wait" and not told_waiting \
                            and time.monotonic() - game_gone_since >= RELEASE_SETTLE + 3:
                        log(f"Steam shows AION 2 as running while {', '.join(detail)} from the game's launch "
                            "still runs; it is ended as soon as that program ends.")
                        told_waiting = True
                    elif state == "restart" and not told_waiting:
                        left = max(0.0, after_exit.restart_at(status.get("last_packet")) - time.monotonic())
                        log(f"Questlog restarts in {left:.0f} s, once it has saved the last game data: {detail}, "
                            "so Steam shows AION 2 as running for as long as Questlog stays in that session.")
                        told_waiting = True
                    if action == "free":
                        log("Steam sees AION 2 as closed; Questlog keeps running.")
                    elif action == "release":
                        end_game_steam_helper("- the only thing left of it, as Questlog's Wine session is "
                                              "its own; Questlog keeps running", detail, session)
                    elif action == "restart":
                        opening = pending_open is not None and pending_open.is_alive()
                        shown = opening or find_questlog_window(session) is not None
                        if not close_current():
                            continue
                        log("Moving Questlog out of the game's Wine session.")
                        release_steam_after_questlog(session, "Questlog starts again anyway.")
                        tray.stop()
                        reopen = read_exit_requests() == "open"
                        if quit_control.quitting and not quit_control.restarting:
                            return 0
                        quit_control.reset()
                        questlog = start_questlog(hidden=not (shown or reopen))
                        told = False
                    if action:
                        reset_game()
                        if action == "restart":
                            continue
                time.sleep(0.5)
            log(f"Questlog has exited (code {questlog.returncode}); its output is in {log_path}.")
            if questlog.returncode and not quit_control.quitting:
                notify(f"Questlog exited unexpectedly (code {questlog.returncode}). "
                       "Start A2Qlinux again from the menu. See proton-stream/questlog.log.")
                return 1
            return 0
        finally:
            try:
                if tray:
                    tray.stop()
                    # Give a surviving Questlog its icon back if the prefix is still safe to use.
                    run_ctl(session, "show-tray", log_path)
            except (OSError, RuntimeError) as error:
                log(f"Could not restore Questlog's tray icon: {error}")
            finally:
                captures.stop()
                server.stop()
                focus_follower.stop()
    except (OSError, RuntimeError) as error:
        print(f"a2qlinux: {error}", file=sys.stderr)
        LOG_FILE.write(f"Ended with an error: {error}")
        if not settings.show_terminal:
            notify(str(error))
        return 1
    finally:
        for fd in reversed(locks):
            os.close(fd)


def run():
    """Entry point (python -m a2qlinux.launcher, a2qlinux-run)."""
    try:
        return main()
    except KeyboardInterrupt:
        LOG_FILE.write("Stopped with Ctrl+C.")
        print("\nStopped. Questlog keeps running without live traffic; quit it from its own tray icon, "
              "which is shown again.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(run())
