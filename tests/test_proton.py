import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from a2qlinux import proton

TOOLMANIFEST = '''"manifest"
{
  "version" "2"
  "commandline" "/proton %%verb%%"
  "require_tool_appid" "%s"
  "use_sessions" "1"
}
'''

MANIFEST = '''"AppState"
{
	"appid"		"%s"
	"name"		"%s"
	"installdir"		"%s"
}
'''

LIBRARIES = '''"libraryfolders"
{
	"0"
	{
		"path"		"%s"
	}
	"1"
	{
		"path"		"%s"
	}
}
'''

# Stand-ins, run for real by the tests of the command: Proton's script runs the program it is given (here a
# shell command line), and the runtime's entry point runs what follows "--", as the real ones do.
FAKE_PROTON = '#!/bin/sh\n[ "$1" = runinprefix ] || exit 90\nshift\nexec sh -c "$1"\n'
FAKE_ENTRY_POINT = '#!/bin/sh\n[ "$1" = --verb=run ] && [ "$2" = -- ] || exit 91\nshift 2\nexec "$@"\n'


class ProtonTest(unittest.TestCase):
    """Proton folders and Steam libraries laid out as Steam lays them out, in a temp directory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.steam = self.root / "Steam"                     # a Steam installation, itself a library
        self.games = self.root / "Games" / "SteamLibrary"    # a second library, holding the game
        for library in (self.steam, self.games):
            (library / "steamapps" / "common").mkdir(parents=True)
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(LIBRARIES % (self.steam, self.games))
        self.compat = self.games / "steamapps" / "compatdata" / "3393110"
        (self.compat / "pfx").mkdir(parents=True)
        self.logged = []

    def tearDown(self):
        self.tmp.cleanup()

    def make_proton(self, name, runtime="4183110", dlls=("dxgi", "d3d11", "nvapi64", "kernel32")):
        folder = self.root / "compatibilitytools.d" / name
        (folder / "files" / "lib" / "wine" / "x86_64-windows").mkdir(parents=True)
        (folder / "proton").write_text(FAKE_PROTON)
        (folder / "proton").chmod(0o755)
        if runtime:
            (folder / "toolmanifest.vdf").write_text(TOOLMANIFEST % runtime)
        for dll in dlls:
            (folder / "files" / "lib" / "wine" / "x86_64-windows" / f"{dll}.dll").write_bytes(b"MZ")
        return folder

    def make_runtime(self, library, appid="4183110", installdir="SteamLinuxRuntime_4"):
        folder = library / "steamapps" / "common" / installdir
        folder.mkdir()
        (folder / proton.ENTRY_POINT).write_text(FAKE_ENTRY_POINT)
        (folder / proton.ENTRY_POINT).chmod(0o755)
        (library / "steamapps" / f"appmanifest_{appid}.acf").write_text(
            MANIFEST % (appid, "Steam Linux Runtime 4.0", installdir))
        return folder

    def last_ran(self, folder):
        (self.compat / "config_info").write_text(f"11.0-100\n{folder}/files/share/fonts/\n{folder}/files/lib/\n")

    def wine(self):
        return proton.Wine(self.compat / "pfx", [self.steam], self.logged.append)

    # Where the folder comes from.

    def test_the_folder_in_the_game_command(self):
        command = ["/steam/SteamLinuxRuntime_4/_v2-entry-point", "--verb=waitforexitandrun", "--",
                   "/usr/share/steam/compatibilitytools.d/proton-cachyos-slr/proton", "waitforexitandrun",
                   "/games/AION2/AION2.exe", "-steam"]
        self.assertEqual(proton.folder_from_command(command),
                         Path("/usr/share/steam/compatibilitytools.d/proton-cachyos-slr"))
        self.assertIsNone(proton.folder_from_command(["/games/AION2/AION2.exe", "proton"]))

    def test_the_folder_reaches_the_launcher_without_spaces_and_unchanged(self):
        folder = Path("/home/u/.steam/steam/steamapps/common/Proton - Experimental")
        option = proton.game_proton_option(folder)
        self.assertNotIn(" ", option)
        self.assertEqual(proton.game_proton_folder(option.split("=", 1)[1]), folder)
        odd = Path("/games/Proton 9.0 (Beta)/100% sure")
        self.assertEqual(proton.game_proton_folder(proton.game_proton_option(odd).split("=", 1)[1]), odd)

    def test_config_info_seen_from_inside_the_runtime_container(self):
        (self.compat / "config_info").write_text(
            "CachyOS-11.0-100\n/run/host/usr/share/steam/compatibilitytools.d/proton-cachyos-slr/files/lib/\n")
        self.assertEqual(proton.folder_from_config_info(self.compat / "pfx", host_root=self.root),
                         self.root / "usr/share/steam/compatibilitytools.d/proton-cachyos-slr")

    # The order: the one starting now, then the one that ran last.

    def test_the_proton_that_last_ran_the_game(self):
        folder = self.make_proton("Proton 11.0")
        self.last_ran(folder)
        self.assertEqual(proton.choose(self.compat / "pfx"), (folder, "the Proton that last ran AION 2"))

    def test_the_proton_steam_is_starting_wins_over_the_last_one(self):
        # The player switched Proton in Steam; config_info still names the old one until the game starts.
        self.last_ran(self.make_proton("Proton 11.0"))
        starting = self.make_proton("proton-cachyos-slr")
        self.assertEqual(proton.choose(self.compat / "pfx", starting),
                         (starting, "the Proton Steam is starting AION 2 with"))

    def test_an_unusable_game_command_falls_back(self):
        folder = self.make_proton("Proton 11.0")
        self.last_ran(folder)
        self.assertEqual(proton.choose(self.compat / "pfx", self.root / "odd")[0], folder)

    def test_nothing_to_go_by_says_why(self):
        folder, why = proton.choose(self.compat / "pfx")
        self.assertIsNone(folder)
        self.assertIn("config_info", why)
        self.last_ran(self.root / "removed-proton")
        folder, why = proton.choose(self.compat / "pfx", self.root / "odd")
        self.assertIsNone(folder)
        self.assertIn("removed-proton", why)
        self.assertIn("odd", why)

    # The runtime the Proton asks for.

    def test_the_runtime_is_the_one_the_proton_names_found_in_any_library(self):
        self.make_runtime(self.steam, "1628350", "SteamLinuxRuntime_sniper")
        wanted = self.make_runtime(self.games, "4183110", "SteamLinuxRuntime_4")
        self.assertEqual(proton.required_runtime(self.make_proton("p")), "4183110")
        self.assertEqual(proton.runtime_folder("4183110", proton.libraries([self.steam])), wanted)

    def test_libraries_are_the_installation_and_its_listed_folders_each_once(self):
        self.assertEqual(proton.libraries([self.steam, self.root / "other"]), [self.steam, self.games, self.root / "other"])

    def test_a_runtime_without_its_entry_point_is_not_found(self):
        (self.make_runtime(self.steam) / proton.ENTRY_POINT).unlink()
        self.assertIsNone(proton.runtime_folder("4183110", [self.steam]))

    def test_a_proton_without_a_manifest_needs_no_runtime(self):
        self.assertIsNone(proton.required_runtime(self.make_proton("old", runtime=None)))

    # Choosing, as the launcher does.

    def test_choose_logs_the_proton_and_runtime_once(self):
        folder = self.make_proton("proton-cachyos-slr")
        self.make_runtime(self.steam)
        self.last_ran(folder)
        wine = self.wine()
        self.assertEqual(wine.choose(), folder)
        wine.choose()
        self.assertEqual(self.logged, [f"Proton for Questlog: {folder} (the Proton that last ran AION 2), "
                                       "in SteamLinuxRuntime_4."])

    def test_a_missing_runtime_stops_with_what_to_do(self):
        self.last_ran(self.make_proton("proton-cachyos-slr"))
        with self.assertRaisesRegex(RuntimeError, "app 4183110.*start AION 2 once from Steam"):
            self.wine().choose()

    def test_no_proton_at_all_stops_with_what_to_do(self):
        with self.assertRaisesRegex(RuntimeError, "config_info.*Start AION 2 once from Steam"):
            self.wine().choose()

    def test_a_proton_chosen_before_is_kept_when_none_can_be_told_now_and_that_is_said(self):
        folder = self.make_proton("p", runtime=None)
        self.last_ran(folder)
        wine = self.wine()
        wine.choose()
        (self.compat / "config_info").unlink()
        self.assertEqual(wine.choose(), folder)
        self.assertIn("Questlog stays on", self.logged[-1])

    # The command and its environment.

    def test_the_command_has_steams_shape(self):
        folder = self.make_proton("p")
        runtime = self.make_runtime(self.steam)
        self.last_ran(folder)
        wine = self.wine()
        wine.choose()
        self.assertEqual(wine.command("C:\\ctl.exe", "end-session"),
                         [str(runtime / "_v2-entry-point"), "--verb=run", "--",
                          str(folder / "proton"), "runinprefix", "C:\\ctl.exe", "end-session"])

    def test_the_exit_code_reaches_the_file_through_the_runtime_and_without_it(self):
        self.make_runtime(self.steam)
        for runtime in ("4183110", None):
            with self.subTest(runtime=runtime):
                folder = self.make_proton(f"p-{runtime}", runtime=runtime)
                self.last_ran(folder)
                wine = self.wine()
                wine.choose()
                exit_file = self.root / f"exit-{runtime}"
                # The fake Proton runs its "program" as a shell command line: the program exits with 7.
                done = subprocess.run(wine.command("exit 7", exit_file=exit_file), env=wine.environment())
                self.assertEqual(exit_file.read_text().strip(), "7", f"launch ended with {done.returncode}")

    def test_the_environment_names_the_prefix_and_not_the_game(self):
        folder = self.make_proton("p", runtime=None)
        self.last_ran(folder)
        wine = self.wine()
        wine.choose()
        env = wine.environment({"SteamAppId": "3393110", "SteamGameId": "3393110", "PATH": "/bin",
                                "WINEPREFIX": "/unrelated/pfx"})
        self.assertNotIn("WINEPREFIX", env)
        self.assertNotIn("SteamAppId", env)
        self.assertNotIn("SteamGameId", env)
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(self.compat))
        self.assertEqual(env["STEAM_COMPAT_CLIENT_INSTALL_PATH"], str(self.steam))
        self.assertEqual(env["PATH"], "/bin")

    def test_unrepresentable_prefix_alias_cannot_target_a_different_pfx(self):
        elsewhere = self.root / "other" / "pfx"
        elsewhere.mkdir(parents=True)
        alias = self.compat / "live"
        alias.symlink_to(elsewhere)
        with self.assertRaises(RuntimeError):
            proton.Wine(alias, [self.steam]).environment({})

    def test_prefix_replaced_between_lock_and_wine_creation_is_rejected(self):
        prefix = self.compat / "pfx"
        locked = os.open(prefix, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, locked)
        wine = proton.Wine(prefix, [self.steam], prefix_fd=locked)
        self.assertEqual(wine.environment({})["STEAM_COMPAT_DATA_PATH"], str(self.compat))
        prefix.rename(self.compat / "old")
        prefix.mkdir()
        with self.assertRaises(RuntimeError):
            proton.Wine(prefix, [self.steam], prefix_fd=locked).environment({})

    def test_steam_prefix_link_may_not_switch_targets_after_selection(self):
        folder = self.make_proton("p", runtime=None)
        self.last_ran(folder)
        linked = self.compat / "pfx"
        target = self.root / "moved"
        linked.rename(target)
        linked.symlink_to(target)
        wine = self.wine()
        wine.choose()
        self.assertEqual(wine.environment({})["STEAM_COMPAT_DATA_PATH"], str(self.compat))
        replacement = self.root / "other"
        replacement.mkdir()
        linked.unlink()
        linked.symlink_to(replacement)
        with self.assertRaises(RuntimeError):
            wine.check_prefix()
        with self.assertRaises(RuntimeError):
            wine.command("questlog_ctl.exe", "end-session")
        with self.assertRaises(RuntimeError):
            wine.environment({})

    def test_the_folders_a_command_needs_are_shared_with_the_container(self):
        folder = self.make_proton("p")
        self.make_runtime(self.steam)
        self.last_ran(folder)
        wine = self.wine()
        wine.choose()
        env = wine.environment({proton.SHARED_VARIABLE: "/players/own"},
                               share=[Path("/games/Questlog"), Path("/usr/share/steam/x")])
        # The libraries too: the session's wineserver opens the game's files from the container that started it.
        self.assertEqual(env[proton.SHARED_VARIABLE].split(":"),
                         ["/players/own", str(self.compat), str(folder), str(self.steam), str(self.games),
                          "/games/Questlog"])

    def test_only_the_hidden_target_of_a_prefix_link_needs_an_extra_share(self):
        folder = self.make_proton("p")
        self.make_runtime(self.steam)
        self.last_ran(folder)
        prefix = self.compat / "pfx"
        target = self.root / "other disk" / "moved"
        target.parent.mkdir()
        prefix.rename(target)
        prefix.symlink_to(target)
        wine = self.wine()
        wine.choose()
        # Model storage outside the folders normally exposed by Steam, even
        # though the whole fixture lives under /tmp.
        with mock.patch.object(proton, "GAME_CONTAINER_SHOWS", ()), \
                mock.patch.object(Path, "home", return_value=self.root / "home"):
            env = wine.environment({})
            self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(self.compat))
            self.assertEqual(env[proton.SHARED_VARIABLE].split(":"),
                             list(map(str, (self.compat, folder, self.steam, self.games, target))))
            covered = wine.environment({proton.SHARED_VARIABLE: str(target.parent)})
            self.assertNotIn(str(target), covered[proton.SHARED_VARIABLE].split(":"))
            with mock.patch.object(proton, "GAME_CONTAINER_SHOWS", (str(target.parent),)):
                self.assertNotIn(str(target), wine.environment({})[proton.SHARED_VARIABLE].split(":"))

    def test_a_prefix_link_cannot_add_other_mounts_with_a_colon(self):
        self.last_ran(self.make_proton("p"))
        self.make_runtime(self.steam)
        prefix = self.compat / "pfx"
        target = self.root / "disk:prefix"
        prefix.rename(target)
        prefix.symlink_to(target)
        wine = self.wine()
        wine.choose()
        with mock.patch.object(proton, "GAME_CONTAINER_SHOWS", ()), \
                mock.patch.object(Path, "home", return_value=self.root / "home"), \
                self.assertRaises(RuntimeError):
            wine.environment({})

    def test_without_a_container_nothing_is_shared(self):
        folder = self.make_proton("p", runtime=None)
        self.last_ran(folder)
        wine = self.wine()
        wine.choose()
        self.assertNotIn(proton.SHARED_VARIABLE, wine.environment({}, share=[Path("/games")]))

    def test_dxvk_overrides_only_for_what_the_proton_ships(self):
        folder = self.make_proton("p", runtime=None, dlls=("dxgi", "d3d11", "kernel32"))
        self.assertEqual(proton.shipped_dlls(folder), {"dxgi", "d3d11"})
        self.last_ran(folder)
        wine = self.wine()
        wine.choose()
        self.assertEqual(wine.environment({}, ["wpcap=n"])["WINEDLLOVERRIDES"], "wpcap=n;dxgi=n;d3d11=n")

    def test_overrides_ours_win_and_the_players_win_over_dxvks(self):
        merged = proton.merge_overrides("wpcap=b;dxgi,d3d11=b;foo=", ["wpcap=n", "version=n,b"], {"dxgi", "d3d9"})
        self.assertEqual(merged, "wpcap=n;dxgi=b;d3d11=b;foo=;version=n,b;d3d9=n")


class HiddenFromGameTest(unittest.TestCase):
    """Folders as the game's container shows them: home, the fixed host folders, Steam's libraries."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.steam = Path(self.tmp.name) / "Steam"
        (self.steam / "steamapps").mkdir(parents=True)
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(
            LIBRARIES % (self.steam, "/game-secondary/SteamLibrary"))

    def tearDown(self):
        self.tmp.cleanup()

    def hidden(self, *paths):
        return proton.hidden_from_game([Path(p) for p in paths], [self.steam], home="/home/u")

    def test_home_fixed_folders_and_libraries_are_shown(self):
        self.assertEqual(self.hidden("/home/u/Games/Questlog", "/mnt/data/Questlog", "/run/media/u/d/Q",
                                     "/game-secondary/SteamLibrary/Questlog"), [])

    def test_other_top_level_folders_are_hidden(self):
        self.assertEqual(self.hidden("/games/Questlog", "/home/other/Questlog", "/mntx/Questlog", "/usr/lib/q"),
                         [Path("/games/Questlog"), Path("/home/other/Questlog"), Path("/mntx/Questlog"),
                          Path("/usr/lib/q")])

    def test_a_link_is_judged_by_where_it_leads(self):
        link = Path(self.tmp.name) / "Questlog"         # under /tmp, itself shown
        link.symlink_to("/games/Questlog")
        self.assertEqual(self.hidden(link), [link])
        other = Path(self.tmp.name) / "Shown"
        other.symlink_to("/mnt/Questlog")
        self.assertEqual(self.hidden(other), [])


if __name__ == "__main__":
    unittest.main()
