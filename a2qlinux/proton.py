"""Which Proton runs AION 2, named so that protontricks takes it (docs/ARCHITECTURE.md §5.3).

Questlog has to run on the same Proton as the game: the two share one Wine
session in one prefix. protontricks finds a game's Proton in Steam's app info
cache (appcache/appinfo.vdf), a file Steam changes without notice: the
client of December 2026 splits it into appcache/appinfo/appinfo_*.vdf, and
protontricks 1.14 and 1.15 then stop with FileNotFoundError before running
anything. protontricks also reads $PROTON_VERSION, the name of a Proton, and
skips that lookup entirely when it is set. So A2Qlinux names the Proton
itself, from what says for certain which Proton runs the game:

1. $PROTON_VERSION set by the player before A2Qlinux started (PLAYER_SETTING,
   read once, so that a value set here is never taken for theirs): left as it is;
2. the Proton folder of the game being started or running now: from the
   command of Proton's own process, the game's parent while it runs, or from
   the Steam launch option, which hands it over as --game-proton before the
   game starts;
3. the Proton folder in config_info beside the prefix, which Proton rewrites
   whenever another Proton starts the game: the one that ran it last.

The launcher asks again before every start of Questlog, so a restart during
play, or after the game was started without the launch option (§5.2), takes
the Proton the game runs on then.

A folder is named as protontricks names it (protontricks' steam.py):

- a Proton installed outside Steam (compatibilitytools.d): the first key under
  compatibilitytools/compat_tools of its compatibilitytool.vdf, whose
  install_path, relative to that file's folder, is the Proton's folder;
- a Proton installed by Steam (steamapps/common/<installdir>): the `name`
  in that library's appmanifest_<appid>.acf with that installdir (older
  manifests: userconfig/name).
"""

import os
from pathlib import Path
from urllib.parse import quote, unquote

PLAYER_SETTING = os.environ.get("PROTON_VERSION") or None
_told = [None]          # the last choice logged, so that a repeated one is not logged again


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


def _vdf(path, lower_keys):
    from .diagnose import parse_vdf
    return parse_vdf(Path(path).read_text(encoding="utf-8", errors="replace"), lower_keys=lower_keys)


def tool_name(folder):
    """protontricks' name for the Proton in this folder, or None when it is not one protontricks would list."""
    folder = Path(folder)
    try:
        target = folder.resolve()
    except OSError:
        return None
    # Outside Steam: compatibilitytool.vdf in the folder, or any *.vdf beside it pointing in.
    for manifest in [folder / "compatibilitytool.vdf", *sorted(folder.parent.glob("*.vdf"))]:
        try:
            tree = _vdf(manifest, lower_keys=False)
        except OSError:
            continue
        tools = {k.lower(): v for k, v in tree.items()}.get("compatibilitytools", {})
        tools = {k.lower(): v for k, v in tools.items()}.get("compat_tools", {}) if isinstance(tools, dict) else {}
        if not isinstance(tools, dict) or not tools:
            continue
        name, info = next(iter(tools.items()))          # protontricks takes the first entry only
        info = {k.lower(): v for k, v in info.items()} if isinstance(info, dict) else {}
        if "install_path" in info and (manifest.parent / info["install_path"]).resolve() == target:
            return name
    # Installed by Steam: steamapps/common/<installdir>, described in steamapps/appmanifest_*.acf.
    if folder.parent.name == "common":
        for manifest in sorted(folder.parent.parent.glob("appmanifest_*.acf")):
            try:
                state = _vdf(manifest, lower_keys=True).get("appstate", {})
            except OSError:
                continue
            if isinstance(state, dict) and state.get("installdir") == folder.name:
                return state.get("name") or state.get("userconfig", {}).get("name") or None
    return None


def choose(prefix, game_folder=None, player=None):
    """(name or None, how it was found, or why not), following the order in the module's docstring."""
    if player:
        return player, "PROTON_VERSION was set before A2Qlinux started"
    tried = []
    if game_folder:
        name = tool_name(game_folder)
        if name:
            return name, "the Proton Steam is starting AION 2 with"
        tried.append(f"{game_folder}, from the game's command, is not a Proton protontricks lists")
    if prefix is not None:
        folder = folder_from_config_info(prefix)
        if folder is None:
            tried.append(f"{Path(prefix).parent / 'config_info'} names no Proton (the game not started yet?)")
        else:
            name = tool_name(folder)
            if name:
                return name, "the Proton that last ran AION 2"
            tried.append(f"{folder}, which last ran AION 2, is not a Proton protontricks lists (removed?)")
    return None, "; ".join(tried) or "the game's prefix is not known"


def use_for_protontricks(prefix, game_folder=None, log=print, env=os.environ, player=PLAYER_SETTING):
    """Set PROTON_VERSION for every protontricks call this process makes; log which Proton and why.

    Returns the name, or None when it could not be told: protontricks then
    looks the Proton up itself, which fails with Steam's split app info cache.
    A name told before stays set in that case, as the best one known.
    """
    name, how = choose(prefix, game_folder, player)
    if name:
        env["PROTON_VERSION"] = name
        if _told[0] != (name, how):
            _told[0] = (name, how)
            log(f"Proton for Questlog: {name} ({how}).")
    else:
        log(f"Could not tell which Proton runs AION 2: {how}. protontricks will look it up in Steam's own "
            "files, which fails with Steam clients from December 2026 on. Start AION 2 once from Steam, "
            "then start A2Qlinux again.")
    return name
