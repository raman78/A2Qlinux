"""Windows programs in AION 2's prefix, run on the game's own Proton the way Steam runs them (§5.3).

Questlog and its helper (questlog_ctl.exe) join the game's Wine
session in the game's prefix, so they must run on the Proton the game runs
on, inside the Steam Linux Runtime that Proton asks for. A2Qlinux builds that
command itself, in the shape Steam uses for the programs it runs beside a
game (its install-script evaluator, for one):

    <runtime>/_v2-entry-point --verb=run -- <proton folder>/proton runinprefix <program> <args>

- `runinprefix` is the verb of Proton's own `proton` script that runs `wine
  <program>` in the prefix and nothing more: it does not prepare or upgrade
  the prefix (only a start of the game does that) and does not put Proton's
  steam.exe in front, which would wait for every program in the session
  instead of returning when ours ends.
- The runtime is the one the Proton names (require_tool_appid in its
  toolmanifest.vdf), found through its appmanifest in Steam's libraries. A
  Proton that names none runs without a container, as Steam runs it.
- The container stays up while anything it started runs, so a Questlog that
  brought up the Wine session keeps it for the game until the session ends.
- The container shows the host's home, /mnt, /opt, /srv, /tmp and /run/media,
  but not other top-level folders (a /games, say). The folders a command
  needs are shared with it by name (PRESSURE_VESSEL_FILESYSTEMS_RW), except
  those under /usr, which the container reserves and which it shows anyway
  where Steam's Protons live: the prefix, the Proton, the program's own, and
  every Steam installation and library folder. The libraries because a
  container that brings up the Wine session also holds its wineserver, and
  the wineserver opens files for every program in the session: the game
  joining Questlog's session could not start its AION2.exe from a library
  the wineserver's container did not show.

`runinprefix` sets up Proton's environment but leaves out the DLL overrides
that Proton computes only while preparing the prefix, among them DXVK's. The
same overrides that protontricks sets (DXVK_OVERRIDES) are added, so Questlog
draws through DXVK as it always has (§9.1).

Which Proton, from what says for certain which Proton runs the game:

1. the Proton folder of the game being started or running now: from the
   command of Proton's own process, the game's parent while it runs, or from
   the Steam launch option, which hands it over as --game-proton before the
   game starts;
2. the Proton folder in config_info beside the prefix, which Proton rewrites
   whenever another Proton starts the game: the one that ran it last.

The launcher asks again before every start of Questlog, so a restart during
play, or after the game was started without the launch option (§5.2), takes
the Proton the game runs on then.
"""

import os
import re
import stat
from pathlib import Path
from urllib.parse import quote, unquote

# protontricks' own list (its util.py, _DLL_OVERRIDES), each set only when the Proton ships that DLL and
# the environment does not name it already - what Questlog ran with while it was started by protontricks.
DXVK_OVERRIDES = {
    "dxgi": "n", "d3d9": "n", "d3d10core": "n", "d3d11": "n",      # DXVK
    "d3d12": "n", "d3d12core": "n",                                 # vkd3d-proton
    "nvapi": "n", "nvapi64": "n", "nvofapi64": "n", "nvcuda": "b",  # dxvk-nvapi
}
# Variables that would make Proton treat the program as a Steam game, with that game's workarounds.
GAME_VARIABLES = ("SteamAppId", "SteamGameId", "STEAM_COMPAT_APP_ID")
ENTRY_POINT = "_v2-entry-point"
SHARED_VARIABLE = "PRESSURE_VESSEL_FILESYSTEMS_RW"   # host folders the runtime container is to show
# What the container Steam starts the game in shows of the host, besides the user's home and Steam's
# libraries (Steam Linux Runtime 4, read from the game's own processes on 22 December 2026).
GAME_CONTAINER_SHOWS = ("/mnt", "/opt", "/srv", "/run/media", "/tmp")


def folder_from_command(command):
    """The Proton folder in a game's launch command (the folder of its `…/proton` script), or None."""
    for word in command:
        path = Path(word)
        if path.name == "proton" and path.is_absolute():
            return path.parent
    return None


def game_proton_option(folder):
    """a2qlinux-steam's --game-proton=<folder> for the launcher, percent-encoded.

    It reaches the launcher through the status window's terminal, and a
    terminal reached as `x-terminal-emulator -e` may join its words into one
    string: encoded, a folder such as "Proton - Experimental" holds no space.
    """
    return "--game-proton=" + quote(str(folder), safe="/")


def game_proton_folder(value):
    """The launcher's reading of --game-proton (argparse type)."""
    return Path(unquote(value))


def folder_from_config_info(prefix, host_root="/"):
    """The folder of the Proton that last ran this prefix, from config_info beside it; None if unknown.

    config_info's first line is the prefix's format version; the lines below
    are paths inside the Proton's folder (`<folder>/files/…`, `<folder>/dist/…`
    in old builds), as Steam's runtime container sees them: /run/host/... is
    the host's /...
    """
    try:
        lines = (Path(prefix).parent / "config_info").read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines[1:]:
        for marker in ("/files/", "/dist/"):
            if marker in line:
                folder = line.split(marker, 1)[0]
                if folder.startswith("/run/host/"):
                    folder = folder[len("/run/host"):]
                return Path(host_root) / folder.lstrip("/")
    return None


def _vdf(path):
    from .diagnose import parse_vdf
    return parse_vdf(Path(path).read_text(encoding="utf-8", errors="replace"))


def is_proton(folder):
    return folder is not None and (Path(folder) / "proton").is_file()


def required_runtime(folder):
    """The app id of the Steam Linux Runtime this Proton runs in (its toolmanifest.vdf), or None."""
    try:
        manifest = _vdf(Path(folder) / "toolmanifest.vdf").get("manifest", {})
    except OSError:
        return None
    appid = manifest.get("require_tool_appid") if isinstance(manifest, dict) else None
    return appid if isinstance(appid, str) and appid.isdigit() else None


def libraries(roots):
    """Steam's library folders: each Steam installation, and those its libraryfolders.vdf lists; each once."""
    found = []
    for root in roots:
        try:
            text = (Path(root) / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for path in [Path(root)] + [Path(m) for m in re.findall(r'"path"\s+"([^"]+)"', text)]:
            if path not in found:
                found.append(path)
    return found


def runtime_folder(appid, library_folders):
    """The installed folder of Steam app `appid` that holds the runtime's entry point, or None."""
    for library in library_folders:
        try:
            state = _vdf(library / "steamapps" / f"appmanifest_{appid}.acf").get("appstate", {})
        except OSError:
            continue
        installdir = state.get("installdir") if isinstance(state, dict) else None
        if installdir:
            folder = library / "steamapps" / "common" / installdir
            if (folder / ENTRY_POINT).is_file():
                return folder
    return None


def hidden_from_game(paths, roots, home=None):
    """Those of `paths` that the container Steam starts the game in would not show.

    When the game starts first, its container holds the Wine session's
    wineserver, which opens every file of the session: a Questlog whose
    folder that container does not show cannot join. Symbolic links are
    followed, as the wineserver follows them.
    """
    shown = [Path(home or Path.home()).resolve(), *map(Path, GAME_CONTAINER_SHOWS),
             *(library.resolve() for library in libraries(roots))]
    hidden = []
    for path in paths:
        real = Path(path).resolve()
        if not any(real == folder or folder in real.parents for folder in shown):
            hidden.append(Path(path))
    return hidden


def choose(prefix, game_folder=None):
    """(Proton folder or None, how it was found, or why not), following the order in the module's docstring."""
    tried = []
    if game_folder:
        if is_proton(game_folder):
            return Path(game_folder), "the Proton Steam is starting AION 2 with"
        tried.append(f"{game_folder}, from the game's command, holds no proton script")
    if prefix is not None:
        folder = folder_from_config_info(prefix)
        if folder is None:
            tried.append(f"{Path(prefix).parent / 'config_info'} names no Proton (the game not started yet?)")
        elif is_proton(folder):
            return folder, "the Proton that last ran AION 2"
        else:
            tried.append(f"{folder}, which last ran AION 2, holds no proton script (removed?)")
    return None, "; ".join(tried) or "the game's prefix is not known"


def shipped_dlls(folder):
    """Which of DXVK_OVERRIDES' DLLs this Proton ships (in files/ or, in old builds, dist/)."""
    dist = next((Path(folder) / d for d in ("files", "dist") if (Path(folder) / d).is_dir()), None)
    if dist is None:
        return set()
    names = set()
    for lib in ("lib64", "lib"):
        names.update(p.stem for p in (dist / lib).glob("**/*.dll") if p.stem in DXVK_OVERRIDES)
    return names


def merge_overrides(current, ours, shipped):
    """WINEDLLOVERRIDES: `current` with ours (they win) and the DXVK ones the Proton ships (current wins)."""
    entries = {}
    for item in (current or "").split(";"):
        if "=" in item:
            names, value = item.split("=", 1)
            for name in names.split(","):
                if name:
                    entries[name] = value
    for item in ours:
        name, value = item.split("=", 1)
        entries[name] = value
    for name, value in DXVK_OVERRIDES.items():
        if name in shipped and name not in entries:
            entries[name] = value
    return ";".join(f"{name}={value}" for name, value in entries.items())


class Wine:
    """Runs Windows programs in the game's prefix on the game's Proton (see the module's docstring).

    choose() must have succeeded before command() and environment(); the
    launcher calls it again before every Questlog start.
    """

    def __init__(self, prefix, roots, log=print, *, prefix_fd=None):
        self.prefix = Path(prefix)
        # The launcher keeps the directory lock open. Standalone tools (setup)
        # have no lock and track the directory selected when creating Wine.
        self._original = os.fstat(prefix_fd) if prefix_fd is not None else self._prefix_stat(self.prefix)
        self.check_prefix()
        self.roots = [Path(r) for r in roots]
        self.log = log
        self.folder = None
        self.runtime = None
        self.shipped = set()
        self.libraries = []
        self._told = None

    @staticmethod
    def _prefix_stat(path):
        try:
            info = path.stat()
        except OSError as error:
            raise RuntimeError(f"Cannot access the Wine prefix {path}: {error}") from error
        if not path.is_absolute() or not stat.S_ISDIR(info.st_mode):
            raise RuntimeError(f"The Wine prefix must be an absolute directory: {path}")
        return info

    def check_prefix(self):
        """Return Proton's resolved prefix, or raise if it no longer points at the selected directory."""
        # Proton appends /pfx to STEAM_COMPAT_DATA_PATH. Preserve Steam's path
        # through symlinks, but never let a command follow one into another prefix.
        effective = self.prefix.parent / "pfx"
        resolved = effective.resolve()
        for path in {self.prefix, effective, resolved}:
            if not os.path.samestat(self._original, self._prefix_stat(path)):
                raise RuntimeError(f"Proton's prefix {path} no longer matches the selected prefix {self.prefix}.")
        return resolved

    def choose(self, game_folder=None):
        """Settle on the game's Proton and its runtime; log a change. Raises RuntimeError if it cannot."""
        self.check_prefix()
        folder, how = choose(self.prefix, game_folder)
        if folder is None:
            if self.folder is not None:
                self.log(f"Could not tell which Proton runs AION 2 now ({how}); Questlog stays on {self.folder}.")
                return self.folder
            raise RuntimeError(f"Could not tell which Proton runs AION 2: {how}. Start AION 2 once from Steam, "
                               "then start A2Qlinux again.")
        runtime = None
        appid = required_runtime(folder)
        if appid:
            runtime = runtime_folder(appid, libraries(self.roots))
            if runtime is None:
                raise RuntimeError(f"{folder.name} runs in Steam Linux Runtime app {appid}, which was not found in "
                                   f"Steam's libraries ({', '.join(map(str, libraries(self.roots))) or 'none'}). "
                                   "Steam installs it when a game using that Proton starts: start AION 2 once "
                                   "from Steam, then start A2Qlinux again.")
        if folder != self.folder:
            self.shipped = shipped_dlls(folder)
        self.folder, self.runtime = folder, runtime
        self.libraries = libraries(self.roots)
        if self._told != (folder, how):
            self._told = (folder, how)
            where = f"in {runtime.name}" if runtime else "without a runtime container (the Proton asks for none)"
            self.log(f"Proton for Questlog: {folder} ({how}), {where}.")
        return folder

    def command(self, program, *args, exit_file=None):
        """The command that runs `program args` in the prefix; with exit_file, its exit code is written there.

        The exit code is written by a shell in the container as soon as the
        program ends, while the container itself waits until everything it
        started has ended (the session, when the program brought it up).
        """
        if self.folder is None:
            raise RuntimeError("no Proton chosen")      # a bug: choose() comes first
        self.check_prefix()
        inner = [str(self.folder / "proton"), "runinprefix", str(program), *map(str, args)]
        if exit_file is not None:
            inner = ["/bin/sh", "-c", '"$@"; echo $? > "$0"', str(exit_file), *inner]
        if self.runtime is None:
            return inner
        return [str(self.runtime / ENTRY_POINT), "--verb=run", "--", *inner]

    def environment(self, base=None, overrides=(), share=()):
        """The environment for command(): base (default os.environ) with the prefix, Steam and DLL overrides.

        share: further folders the program needs inside the container (its own, an exit file's).
        """
        prefix = self.check_prefix()
        env = dict(os.environ if base is None else base)
        for name in GAME_VARIABLES:
            env.pop(name, None)
        # Before Proton sets WINEPREFIX, its wrappers must identify the same prefix.
        env.pop("WINEPREFIX", None)
        env["STEAM_COMPAT_DATA_PATH"] = str(self.prefix.parent)
        if self.roots:
            env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = str(self.roots[0])
        env["WINEDLLOVERRIDES"] = merge_overrides(env.get("WINEDLLOVERRIDES"), overrides, self.shipped)
        if self.runtime is not None:
            shared = [p for p in (env.get(SHARED_VARIABLE) or "").split(":") if p]
            for folder in [self.prefix.parent, self.folder, *self.libraries, *share]:
                folder = str(folder)
                if folder not in shared and not (folder == "/usr" or folder.startswith("/usr/")):
                    shared.append(folder)
            # A pfx symlink may leave Steam's libraries. Mount just its target
            # when the runtime would not already be able to follow the link.
            visible = ("/usr", *GAME_CONTAINER_SHOWS, Path.home(), *shared)
            if not any(prefix.is_relative_to(Path(folder).resolve()) for folder in visible):
                if prefix == Path("/") or ":" in str(prefix):
                    raise RuntimeError(f"Cannot safely share Wine prefix {prefix} with Steam's runtime.")
                shared.append(str(prefix))
            env[SHARED_VARIABLE] = ":".join(shared)
        return env
