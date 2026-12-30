import io
import os
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from a2qlinux import launcher as q


class InstallBridgeDllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prefix = Path(self.tmp.name)
        self.target = self.prefix / "drive_c" / "windows" / "system32" / "Npcap" / "wpcap.dll"
        self.target.parent.parent.mkdir(parents=True)
        # A stand-in for the built DLL, so the tests do not depend on bridge/build.sh having run.
        self.ours = b"MZ current build " + q.BRIDGE_SIGNATURE + b" ..."
        self.saved_dll = q.BRIDGE_DLL
        q.BRIDGE_DLL = Path(self.tmp.name) / "built-wpcap.dll"
        q.BRIDGE_DLL.write_bytes(self.ours)

    def tearDown(self):
        q.BRIDGE_DLL = self.saved_dll
        self.tmp.cleanup()

    def test_installs_when_missing(self):
        q.install_bridge_dll(self.prefix)
        self.assertEqual(self.target.read_bytes(), self.ours)

    def test_replaces_empty_marker(self):
        self.target.parent.mkdir()
        self.target.touch()
        q.install_bridge_dll(self.prefix)
        self.assertEqual(self.target.read_bytes(), self.ours)

    def test_replaces_older_build_of_ours(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"MZ old build " + q.BRIDGE_SIGNATURE + b" ...")
        q.install_bridge_dll(self.prefix)
        self.assertEqual(self.target.read_bytes(), self.ours)

    def test_leaves_foreign_dll_alone(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"MZ real npcap")
        with self.assertRaises(RuntimeError):
            q.install_bridge_dll(self.prefix)
        self.assertEqual(self.target.read_bytes(), b"MZ real npcap")


class InstallFocusDllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.questlog = Path(self.tmp.name) / "Questlog"
        self.questlog.mkdir()
        self.target = self.questlog / "version.dll"
        self.ours = b"MZ current build " + q.FOCUS_SIGNATURE + b" ..."
        self.saved = q.FOCUS_DLL, q.log
        self.logged = []
        q.log = self.logged.append
        q.FOCUS_DLL = Path(self.tmp.name) / "built-version.dll"
        q.FOCUS_DLL.write_bytes(self.ours)

    def tearDown(self):
        q.FOCUS_DLL, q.log = self.saved
        self.tmp.cleanup()

    def test_installs_and_replaces_an_older_build(self):
        self.assertTrue(q.install_focus_dll(self.questlog))
        self.assertEqual(self.target.read_bytes(), self.ours)
        self.target.write_bytes(b"MZ old " + q.FOCUS_SIGNATURE)
        self.assertTrue(q.install_focus_dll(self.questlog))
        self.assertEqual(self.target.read_bytes(), self.ours)
        self.assertEqual(self.logged, [])

    def test_leaves_a_foreign_version_dll_alone_and_says_so(self):
        self.target.write_bytes(b"MZ someone else's")
        self.assertFalse(q.install_focus_dll(self.questlog))
        self.assertEqual(self.target.read_bytes(), b"MZ someone else's")
        self.assertIn("not A2Qlinux's", self.logged[-1])

    def test_a_missing_build_is_reported(self):
        q.FOCUS_DLL.unlink()
        self.assertFalse(q.install_focus_dll(self.questlog))
        self.assertFalse(self.target.exists())
        self.assertIn("bridge/build.sh", self.logged[-1])


class QuitControlTest(unittest.TestCase):
    def setUp(self):
        self.control = q.QuitControl(save_wait=10.5)

    def test_without_game_data_quit_is_immediate(self):
        self.assertEqual(self.control.handle("quit", 100.0, last_data=None), ["tray-off"])
        self.assertTrue(self.control.due(100.0))

    def test_old_game_data_does_not_delay_the_quit(self):
        self.assertEqual(self.control.handle("quit", 100.0, last_data=80.0), ["tray-off"])
        self.assertTrue(self.control.due(100.0))

    def test_recent_game_data_hides_now_and_ends_after_the_save_wait(self):
        self.assertEqual(self.control.handle("quit", 100.0, last_data=99.0), ["tray-off", "close-window"])
        self.assertFalse(self.control.due(109.4))
        self.assertTrue(self.control.due(109.5))

    def test_second_quit_changes_nothing(self):
        self.control.handle("quit", 100.0, last_data=99.0)
        self.assertEqual(self.control.handle("quit", 105.0, last_data=104.0), [])
        self.assertTrue(self.control.due(109.5))

    def test_open_while_quitting_calls_the_quit_off_and_shows_the_window(self):
        self.control.handle("quit", 100.0, last_data=99.0)
        self.assertEqual(self.control.handle("open", 103.0), ["tray-on", "show-window"])
        self.assertFalse(self.control.due(200.0))

    def test_keep_while_quitting_calls_the_quit_off_without_a_window(self):
        self.control.handle("quit", 100.0, last_data=99.0)
        self.assertEqual(self.control.handle("keep", 103.0), ["tray-on"])
        self.assertFalse(self.control.due(200.0))

    def test_open_and_keep_when_running(self):
        self.assertEqual(self.control.handle("open", 1.0), ["show-window"])
        self.assertEqual(self.control.handle("keep", 1.0), [])
        self.assertFalse(self.control.due(100.0))

    def test_unknown_request_is_refused(self):
        with self.assertRaises(ValueError):
            self.control.handle("reboot", 1.0)


class RequestsTest(unittest.TestCase):
    def test_take_returns_in_order_and_empties(self):
        requests = q.Requests()
        requests.put("quit")
        requests.put("open")
        self.assertEqual(requests.take(), ["quit", "open"])
        self.assertEqual(requests.take(), [])


class SessionLockTest(unittest.TestCase):
    def test_lock_holds_our_pid_and_refuses_a_second_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / ".lock").write_text("99999999\nleftover from an older run\n")
            fd = q.session_lock(directory)
            try:
                self.assertEqual((directory / ".lock").read_text(), f"{q.os.getpid()}\n")
                child = q.subprocess.run([q.sys.executable, "-c",
                                          "import sys; from a2qlinux import launcher as q; from pathlib import Path\n"
                                          "try: q.session_lock(Path(sys.argv[1]))\n"
                                          "except RuntimeError: sys.exit(3)", tmp], cwd=Path(q.__file__).parents[1])
                self.assertEqual(child.returncode, 3)
            finally:
                q.os.close(fd)


# An app id no Steam game has: the test's stand-in steam.exe carries it, so a
# real AION 2 running meanwhile is never touched (with the real id, the test
# ended the running game's own steam.exe on 8 November 2026).
FAKE_APPID = 999999901


class GameSteamHelperTest(unittest.TestCase):
    """Only a steam.exe carrying the game's app id is ended."""

    def setUp(self):
        self.saved_appid = q.APPID
        q.APPID = FAKE_APPID

    def tearDown(self):
        q.APPID = self.saved_appid

    def test_ends_the_games_steam_exe_and_nothing_else(self):
        def start(appid):
            return q.subprocess.Popen(["bash", "-c", "exec -a 'c:\\windows\\system32\\steam.exe' sleep 30"],
                                      env={"SteamAppId": appid, "PATH": "/usr/bin:/bin"})
        ours, other = start(str(q.APPID)), start("12345")
        try:
            for _ in range(50):                           # until both have exec'd under the new name
                if ours.pid in q.game_processes(q.APPID, ["steam.exe"])["steam.exe"]:
                    break
                q.time.sleep(0.02)
            self.assertEqual(q.end_game_steam_helper("in a test"), 1)
            self.assertIsNotNone(ours.wait(timeout=5))
            self.assertIsNone(other.poll())
        finally:
            for process in (ours, other):
                if process.poll() is None:
                    process.kill()
                    process.wait()


# Process tables shaped like those seen with the real game (20 October 2026):
# {pid: (parent, kernel name, argv[0])}.
STEAM_CLIENT = {1215: (1, "systemd", "/usr/lib/systemd/systemd"),
                5000: (1215, "steam", "/home/u/.local/share/Steam/ubuntu12_32/steam")}
GAME_LAUNCH = {   # reaper -> container -> Proton's script -> steam.exe
    83705: (5000, "reaper", "/home/u/.local/share/Steam/ubuntu12_32/reaper"),
    83709: (83705, "srt-bwrap", "/home/u/Games/steamapps/common/SteamLinuxRuntime_4/.../srt-bwrap"),
    83778: (83709, "pv-adverb", "/usr/lib/pressure-vessel/from-host/libexec/steam-runtime-tools-0/pv-adverb"),
    83811: (83778, "python3", "python3"),
    83812: (83811, "steam.exe", "c:\\windows\\system32\\steam.exe"),
}
QUESTLOG_LAUNCH = {   # a launcher of the container, holding the session's wineserver and Questlog
    80900: (1215, "pv-adverb", "/usr/lib/pressure-vessel/from-host/bin/pv-adverb"),
    80960: (80900, "pv-adverb", "/usr/lib/pressure-vessel/from-host/libexec/steam-runtime-tools-0/pv-adverb"),
    81141: (80960, "wineserver", "/run/host/usr/share/steam/compatibilitytools.d/proton-cachyos-slr/files/bin/wineserver"),
    81148: (80960, "winedevice.exe", "C:\\windows\\system32\\winedevice.exe"),
    81195: (80960, "CrBrowserMain", "Z:\\home\\u\\Games\\Questlog\\Questlog.exe"),
}


class GameLaunchStateTest(unittest.TestCase):
    """Whose launch holds the Wine session decides between ending steam.exe and restarting Questlog."""

    def test_game_joined_questlogs_session_only_steam_exe_left(self):
        table = {**STEAM_CLIENT, **GAME_LAUNCH, **QUESTLOG_LAUNCH}
        self.assertEqual(q.game_launch_state(table, {83812}), ("release", {83812}))

    def test_game_programs_still_ending(self):
        table = {**STEAM_CLIENT, **GAME_LAUNCH, **QUESTLOG_LAUNCH,
                 84458: (83778, "EpicWebHelper.e", "Z:/home/u/Games/steamapps/common/AION2/Engine/EpicWebHelper.exe")}
        self.assertEqual(q.game_launch_state(table, {83812}), ("wait", ["epicwebhelper.exe"]))

    def test_session_started_by_the_game(self):
        table = {**STEAM_CLIENT, **GAME_LAUNCH,
                 83900: (83778, "wineserver", "/run/host/usr/share/steam/.../bin/wineserver"),
                 83901: (83778, "explorer.exe", "C:\\windows\\system32\\explorer.exe"),
                 81195: (80960, "CrBrowserMain", "Z:\\home\\u\\Games\\Questlog\\Questlog.exe")}
        state, _ = q.game_launch_state(table, {83812})
        self.assertEqual(state, "restart")

    def test_steam_exe_without_a_reaper_is_not_ended(self):
        table = {**STEAM_CLIENT, 83812: (1215, "steam.exe", "c:\\windows\\system32\\steam.exe")}
        state, _ = q.game_launch_state(table, {83812})
        self.assertEqual(state, "restart")

    def test_no_steam_exe_left(self):
        self.assertEqual(q.game_launch_state({**STEAM_CLIENT, **QUESTLOG_LAUNCH}, set()), ("free", None))


class AfterGameTest(unittest.TestCase):
    def test_steam_exe_is_ended_once_it_has_been_alone_for_the_settle_time(self):
        after = q.AfterGame(exited_at=100.0, settle=2)
        self.assertIsNone(after.next("wait", 100.5))
        self.assertIsNone(after.next("release", 101.0))
        self.assertIsNone(after.next("release", 102.5))
        self.assertEqual(after.next("release", 103.0), "release")

    def test_settle_time_starts_again_when_other_programs_reappear(self):
        after = q.AfterGame(exited_at=100.0, settle=2)
        after.next("release", 101.0)
        after.next("wait", 102.0)
        self.assertIsNone(after.next("release", 103.5))
        self.assertEqual(after.next("release", 105.5), "release")

    def test_restart_waits_until_the_last_data_is_saved(self):
        after = q.AfterGame(exited_at=100.0, save_wait=10.5)
        self.assertIsNone(after.next("restart", 105.0, last_data=99.0))
        self.assertEqual(after.next("restart", 109.5, last_data=99.0), "restart")

    def test_restart_at_once_without_recent_data(self):
        after = q.AfterGame(exited_at=100.0, save_wait=10.5)
        self.assertEqual(after.next("restart", 100.0, last_data=50.0), "restart")
        self.assertEqual(q.AfterGame(exited_at=100.0).next("restart", 100.0), "restart")

    def test_free_needs_nothing(self):
        self.assertEqual(q.AfterGame(exited_at=100.0).next("free", 100.0), "free")


class StartWatchTest(unittest.TestCase):
    MAIN = (100, False, 50)
    GPU = (101, True, 20)
    STUCK = (102, False, 1)

    def test_up_once_a_helper_process_is_there(self):
        watch = q.StartWatch(wait=30)
        watch.started()
        self.assertIsNone(watch.check([self.MAIN], 10.0))
        self.assertEqual(watch.check([self.MAIN, self.GPU], 11.0), "up")
        self.assertIsNone(watch.check([self.MAIN], 100.0))   # one answer per start

    def test_wait_counts_from_the_main_process_not_from_the_start(self):
        watch = q.StartWatch(wait=30)
        watch.started()
        self.assertIsNone(watch.check([], 10.0))             # Wine session still coming up
        self.assertIsNone(watch.check([self.MAIN], 20.0))
        self.assertIsNone(watch.check([self.MAIN], 49.9))
        self.assertEqual(watch.check([self.MAIN], 50.0), "retry")

    def test_a_stuck_copy_is_a_hang_after_the_short_wait(self):
        watch = q.StartWatch(wait=30, stuck_wait=3)
        watch.started()
        self.assertIsNone(watch.check([self.MAIN], 0.0))
        self.assertIsNone(watch.check([self.MAIN, self.STUCK], 1.0))
        self.assertIsNone(watch.check([self.MAIN, self.STUCK], 3.9))
        self.assertEqual(watch.check([self.MAIN, self.STUCK], 4.0), "retry")

    def test_copies_that_come_and_go_are_not_a_hang(self):
        watch = q.StartWatch(wait=30, stuck_wait=3)
        watch.started()
        watch.check([self.MAIN, (102, False, 1)], 0.0)
        watch.check([self.MAIN, (103, False, 1)], 2.0)      # another copy, not the same one stuck
        self.assertIsNone(watch.check([self.MAIN, (104, False, 1)], 4.0))
        self.assertIsNone(watch.check([self.MAIN], 6.0))

    def test_a_main_process_without_its_threads_yet_is_no_stuck_copy(self):
        watch = q.StartWatch(wait=30, stuck_wait=3)
        watch.started()
        watch.check([(100, False, 1)], 0.0)
        self.assertIsNone(watch.check([(100, False, 1)], 10.0))
        self.assertEqual(q.stuck_copies([(100, False, 1)]), set())
        self.assertEqual(q.stuck_copies([(100, False, 1), (101, True, 1)]), set())
        self.assertEqual(q.stuck_copies([self.MAIN, self.STUCK, self.GPU]), {102})

    def test_second_hang_in_a_row_gives_up(self):
        watch = q.StartWatch(wait=30, attempts=2)
        watch.started()
        watch.check([self.MAIN], 0.0)
        self.assertEqual(watch.check([self.MAIN], 30.0), "retry")
        watch.started(hidden=True)
        watch.check([self.MAIN], 40.0)
        self.assertEqual(watch.check([self.MAIN], 70.0), "give-up")
        self.assertTrue(watch.hidden)

    def test_a_good_start_resets_the_count(self):
        watch = q.StartWatch(wait=30, attempts=2)
        watch.started()
        watch.check([self.MAIN], 0.0)
        self.assertEqual(watch.check([self.MAIN], 30.0), "retry")
        watch.started()
        self.assertEqual(watch.check([self.MAIN, self.GPU], 31.0), "up")
        watch.started()
        watch.check([self.MAIN], 100.0)
        self.assertEqual(watch.check([self.MAIN], 130.0), "retry")

    def test_not_watching_before_a_start(self):
        self.assertIsNone(q.StartWatch(wait=0).check([self.MAIN], 1000.0))


class QuestlogProcessStatesTest(unittest.TestCase):
    def setUp(self):
        self.saved = q.game_processes, q._read
        files = {
            "/proc/7/cmdline": "Z:\\Q\\Questlog.exe\0--no-sandbox\0",
            "/proc/7/status": "Name:\tCrBrowserMain\nThreads:\t53\n",
            "/proc/8/cmdline": "Z:\\Q\\Questlog.exe\0--type=gpu-process\0--no-sandbox\0",
            "/proc/8/status": "Name:\tCrGpuMain\nThreads:\t24\n",
            "/proc/9/cmdline": "Z:\\Q\\Questlog.exe\0--no-sandbox\0--note=--type=x\0",
            "/proc/9/status": "Name:\tThreadPoolSingl\nThreads:\t1\n",
        }
        q.game_processes = lambda appid, names: {"questlog.exe": {7, 8, 9}}
        q._read = lambda path, limit=262144: files.get(path, "")

    def tearDown(self):
        q.game_processes, q._read = self.saved

    def test_helpers_by_type_argument_and_thread_counts(self):
        self.assertEqual(sorted(q.questlog_process_states()), [(7, False, 53), (8, True, 24), (9, False, 1)])


def make_wine(folder, proton_script, entry_point):
    """A real a2qlinux.proton.Wine over a stand-in Proton and runtime laid out as Steam lays them out."""
    from a2qlinux import proton
    steam = folder / "Steam"
    tool = folder / "compatibilitytools.d" / "fake-proton"
    runtime = steam / "steamapps" / "common" / "SteamLinuxRuntime_4"
    compat = steam / "steamapps" / "compatdata" / str(q.APPID)
    for made in (tool, runtime, compat / "pfx"):
        made.mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n"0"\n{{\n"path" "{steam}"\n}}\n}}\n')
    (steam / "steamapps" / "appmanifest_4183110.acf").write_text(
        '"AppState"\n{\n"appid" "4183110"\n"installdir" "SteamLinuxRuntime_4"\n}\n')
    (tool / "toolmanifest.vdf").write_text('"manifest"\n{\n"require_tool_appid" "4183110"\n}\n')
    (compat / "config_info").write_text(f"11.0-100\n{tool}/files/lib/\n")
    for path, text in ((tool / "proton", proton_script), (runtime / proton.ENTRY_POINT, entry_point)):
        path.write_text(text)
        path.chmod(0o755)
    wine = proton.Wine(compat / "pfx", [steam], log=lambda line: None)
    wine.choose()
    return wine


class QuestlogLaunchTest(unittest.TestCase):
    """Questlog's launch waits for the Wine session to end; the launcher still sees Questlog itself end."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.saved_which = q.shutil.which
        # Stand-ins: Proton's script is "Questlog", exiting with code 7; the runtime's entry point runs the
        # command, then - as the real container does while the session it brought up runs - lasts until
        # the session-end file appears (or the test's folder is gone, so a failed test leaves nothing running).
        self.session_end = self.dir / "session-ended"
        self.proton_script = '#!/bin/bash\n[ "$1" = runinprefix ] || exit 90\nexit 7\n'
        self.entry_point = ('#!/bin/bash\n[ "$1" = --verb=run ] && [ "$2" = -- ] || exit 91\nshift 2\n"$@"\n'
                            f'while [ ! -e {self.session_end} ] && [ -d {self.dir} ]; do sleep 0.05; done\n')
        q.shutil.which = lambda name: None if name == "systemd-run" else self.saved_which(name)
        self.exe = self.dir / "Questlog.exe"
        self.exe.touch()

        class Server:
            def environment_value(self):
                return "127.0.0.1:1:token"
        self.server = Server()

    def tearDown(self):
        q.shutil.which = self.saved_which
        self.session_end.touch()
        self.tmp.cleanup()

    def wine(self):
        return make_wine(self.dir, self.proton_script, self.entry_point)

    def test_questlogs_end_is_seen_while_its_launch_still_holds_the_session(self):
        launch = q.launch_questlog(self.exe, self.server, self.wine(), self.dir / "questlog.log")
        self.assertEqual(launch.wait(timeout=10), 7)
        self.assertIsNone(launch.process.poll())          # still waiting for the session to end
        self.session_end.touch()
        self.assertEqual(launch.process.wait(timeout=10), 0)

    def test_a_failed_launch_counts_as_questlog_ended(self):
        self.entry_point = "#!/bin/bash\nexit 3\n"         # the runtime did not start
        launch = q.launch_questlog(self.exe, self.server, self.wine(), self.dir / "questlog.log")
        self.assertEqual(launch.wait(timeout=10), 3)

    def test_wait_gives_up_after_its_timeout(self):
        self.proton_script = "#!/bin/bash\nsleep 5\n"
        launch = q.launch_questlog(self.exe, self.server, self.wine(), self.dir / "questlog.log")
        with self.assertRaises(q.subprocess.TimeoutExpired):
            launch.wait(timeout=0.3)
        self.session_end.touch()
        launch.process.kill()

    def test_command_and_its_scope(self):
        calls = []
        wine = self.wine()
        saved_popen = q.subprocess.Popen
        q.subprocess.Popen = lambda command, **kwargs: calls.append((command, kwargs)) or saved_popen(["true"])
        q.shutil.which = lambda name: "/usr/bin/systemd-run" if name == "systemd-run" else self.saved_which(name)
        try:
            q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log", hidden=True)
            q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log", hold_session=False)
        finally:
            q.subprocess.Popen = saved_popen
        held, handover = calls
        command, kwargs = held
        self.assertEqual(command[:3], ["systemd-run", "--user", "--scope"])
        launch = command[command.index(str(wine.runtime / "_v2-entry-point")):]
        exit_file = str(self.dir / "questlog.exit")
        self.assertEqual(launch[1:6], ["--verb=run", "--", "/bin/sh", "-c", '"$@"; echo $? > "$0"'])
        self.assertEqual(launch[6:], [exit_file, str(wine.folder / "proton"), "runinprefix", str(self.exe),
                                      "--no-sandbox", "--hidden"])
        self.assertEqual(kwargs["env"]["QUESTLOG_PROTON_BRIDGE"], "127.0.0.1:1:token")
        self.assertEqual(kwargs["env"]["STEAM_COMPAT_DATA_PATH"], str(wine.prefix.parent))
        self.assertIn(str(self.dir), kwargs["env"]["PRESSURE_VESSEL_FILESYSTEMS_RW"].split(":"))  # Questlog's folder
        self.assertIn("wpcap=n", kwargs["env"]["WINEDLLOVERRIDES"].split(";"))
        self.assertNotIn("version=", kwargs["env"]["WINEDLLOVERRIDES"])      # no version.dll of ours beside it
        self.assertEqual(kwargs["env"]["WINEDEBUG"], q.os.environ.get("WINEDEBUG", "fixme-all"))
        self.assertEqual(handover[0], wine.command(self.exe, "--no-sandbox"))  # no exit file, no scope

    def test_our_version_dll_is_loaded_only_when_it_is_ours(self):
        calls = []
        wine = self.wine()
        saved_popen = q.subprocess.Popen
        q.subprocess.Popen = lambda command, **kwargs: calls.append(kwargs["env"]) or saved_popen(["true"])
        try:
            for content in (b"MZ " + q.FOCUS_SIGNATURE, b"MZ someone else's version.dll"):
                (self.dir / "version.dll").write_bytes(content)
                q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log", hold_session=False)
        finally:
            q.subprocess.Popen = saved_popen
        self.assertIn("version=n,b", calls[0]["WINEDLLOVERRIDES"].split(";"))
        self.assertNotIn("version=n,b", calls[1]["WINEDLLOVERRIDES"].split(";"))


class ReleaseSteamAfterQuestlogTest(unittest.TestCase):
    """After Questlog is ended with the game gone, a steam.exe left over is ended once the session closes."""

    def setUp(self):
        self.saved = q.game_processes, q.wine_session_running, q.end_game_steam_helper
        self.ended = []
        q.end_game_steam_helper = lambda why, pids=None: self.ended.append(why) or 1

    def tearDown(self):
        q.game_processes, q.wine_session_running, q.end_game_steam_helper = self.saved

    def fake(self, game, steam_exe, session):
        q.game_processes = lambda appid, names: {"aion2.exe": game, "steam.exe": steam_exe}
        q.wine_session_running = lambda prefix: session

    def test_left_over_steam_exe_is_ended_once_the_session_is_gone(self):
        self.fake(game=set(), steam_exe={83812}, session=False)
        self.assertTrue(q.release_steam_after_questlog(Path("/pfx")))
        self.assertEqual(len(self.ended), 1)

    def test_nothing_while_the_game_runs(self):
        self.fake(game={83816}, steam_exe={83812}, session=False)
        self.assertTrue(q.release_steam_after_questlog(Path("/pfx")))
        self.assertEqual(self.ended, [])

    def test_no_wait_without_a_steam_exe(self):
        self.fake(game=set(), steam_exe=set(), session=True)
        started = q.time.monotonic()
        self.assertTrue(q.release_steam_after_questlog(Path("/pfx")))
        self.assertLess(q.time.monotonic() - started, 0.5)
        self.assertEqual(self.ended, [])


class WineSessionRunningTest(unittest.TestCase):
    """A process whose executable is named wineserver, as the kernel reports it, with WINEPREFIX set."""

    def test_finds_a_wineserver_by_prefix(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "wineserver"
            shutil.copy(shutil.which("sleep"), fake)
            prefix = Path(tmp) / "pfx"
            prefix.mkdir()
            server = q.subprocess.Popen([str(fake), "30"], env={"WINEPREFIX": str(prefix) + "/"})
            try:
                for _ in range(50):                       # until the kernel shows the new name
                    if q._read(f"/proc/{server.pid}/comm").strip() == "wineserver":
                        break
                    q.time.sleep(0.02)
                self.assertTrue(q.wine_session_running(prefix))
                self.assertEqual(q.session_wineserver(prefix), server.pid)
                self.assertFalse(q.wine_session_running(Path(tmp)))
            finally:
                server.kill()
                server.wait()
            self.assertFalse(q.wine_session_running(prefix))


class SessionSeesTest(unittest.TestCase):
    """A stand-in /proc whose wineserver's root holds some folders and not others."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proc = Path(self.tmp.name)
        self.root = self.proc / "4242" / "root"
        (self.root / "home" / "u" / "Questlog").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def hidden(self, *paths, pid=4242):
        return q.hidden_from_session(Path("/pfx"), [Path(p) for p in paths], lambda prefix: pid, self.proc)

    def test_folders_the_session_cannot_see_are_named(self):
        self.assertEqual(self.hidden("/home/u/Questlog", "/games/Questlog"), [Path("/games/Questlog")])

    def test_no_session_hides_nothing(self):
        self.assertEqual(self.hidden("/games/Questlog", pid=None), [])

    def test_an_unreadable_view_is_unknown_and_said(self):
        # A pid whose root cannot be opened; a missing one, since root (as in CI) reads past any mode bits.
        (self.proc / "4343").mkdir()
        self.assertIsNone(self.hidden("/games/Questlog", pid=4343))
        said = []
        q.require_session_sees(Path("/pfx"), [Path("/games/Questlog")], lambda prefix: 4343, self.proc,
                               log=said.append)
        self.assertEqual(len(said), 1)

    def test_the_start_is_refused_with_what_to_do(self):
        with self.assertRaises(RuntimeError) as caught:
            q.require_session_sees(Path("/pfx"), [Path("/home/u/Questlog"), Path("/games/Questlog")],
                                   lambda prefix: 4242, self.proc)
        message = str(caught.exception)
        self.assertIn("/games/Questlog", message)
        self.assertNotIn("/home/u/Questlog", message)
        self.assertIn("questlog_dir", message)
        self.assertIn("before the game", message)
        q.require_session_sees(Path("/pfx"), [Path("/home/u/Questlog")], lambda prefix: 4242, self.proc)


class GamePrefixTest(unittest.TestCase):
    """Without a running game, the prefix is found through whichever native Steam installation exists."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.saved = (q.game_processes, q.FLATPAK_STEAM)
        q.game_processes = lambda appid, names: {name: set() for name in names}   # no game running
        q.FLATPAK_STEAM = self.home / "flatpak-steam"

    def tearDown(self):
        q.game_processes, q.FLATPAK_STEAM = self.saved
        self.tmp.cleanup()

    def steam(self, folder, library):
        """A Steam installation in `folder` whose library list names `library`, which holds the game's prefix."""
        (folder / "steamapps").mkdir(parents=True)
        (folder / "steamapps" / "libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n "0"\n {{\n  "path"  "{library}"\n }}\n}}\n')
        prefix = library / "steamapps" / "compatdata" / str(q.APPID) / "pfx"
        (prefix / "drive_c").mkdir(parents=True)
        return prefix

    def test_installation_outside_local_share_found_through_valves_link(self):
        installed = self.home / ".steam" / "debian-installation"
        prefix = self.steam(installed, self.home / "games")
        (self.home / ".steam" / "steam").symlink_to(installed)
        roots = q.steam_roots(self.home)
        self.assertEqual(roots, [installed.resolve()])
        self.assertEqual(q.game_prefix(q.APPID, roots), prefix)

    def test_one_installation_behind_several_links_is_listed_once(self):
        installed = self.home / ".local" / "share" / "Steam"
        installed.mkdir(parents=True)
        (self.home / ".steam").mkdir()
        (self.home / ".steam" / "steam").symlink_to(installed)
        (self.home / ".steam" / "root").symlink_to(installed)
        self.assertEqual(q.steam_roots(self.home), [installed.resolve()])

    def test_only_a_flatpak_steam_is_named_as_such(self):
        q.FLATPAK_STEAM.mkdir()
        with self.assertRaisesRegex(RuntimeError, "Flatpak"):
            q.game_prefix(q.APPID, [])

    def test_missing_prefix_names_the_lists_looked_in(self):
        installed = self.home / "Steam"
        (installed / "steamapps").mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "libraryfolders.vdf.*Start the game once"):
            q.game_prefix(q.APPID, [installed])


if __name__ == "__main__":
    unittest.main()


class FakeDumpcap:
    def __init__(self, stderr=b""):
        import io
        self.stdout = io.BytesIO(b"")      # ends at once: the pump records "dumpcap stopped"
        self.stderr = io.BytesIO(stderr) if isinstance(stderr, bytes) else stderr
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode


class FakeServer:
    def __init__(self):
        self.offered = {}

    def add_interface(self, name, address):
        self.offered[name] = address

    def remove_interface(self, name):
        self.offered.pop(name, None)

    def publish(self, name, header, record):
        pass


class CapturesTest(unittest.TestCase):
    def setUp(self):
        self.up = {"enp9s0": "10.0.4.90"}
        self.started = []
        self.messages, self.notes = [], []
        self.server = FakeServer()
        self.game = set()
        self.index = {"enp9s0": 2, "proton0": 5}

    def captures(self, wanted=(), stderr=b""):
        def start(dumpcap, name, address):
            process = FakeDumpcap(stderr)
            self.started.append((name, address, process))
            return process
        self.now = 0.0
        return q.Captures("dumpcap", self.server, wanted, {"packets": 0}, log=self.messages.append,
                          notify=self.notes.append, interfaces=lambda: dict(self.up), start=start,
                          game_addresses=lambda: set(self.game), index_of=self.index.get)

    def scan(self, captures):
        self.now += q.CAPTURE_SCAN_EVERY
        captures.scan(self.now)

    def test_every_interface_is_captured_and_offered(self):
        self.up["proton0"] = "10.2.0.2"
        captures = self.captures()
        self.scan(captures)
        self.assertEqual(self.server.offered, {"enp9s0": "10.0.4.90", "proton0": "10.2.0.2"})
        self.assertEqual(sorted(n for n, _, _ in self.started), ["enp9s0", "proton0"])

    def test_vpn_coming_up_and_going_down_is_followed(self):
        captures = self.captures()
        self.scan(captures)
        self.up["proton0"] = "10.2.0.2"
        self.scan(captures)
        self.assertIn("proton0", self.server.offered)
        vpn = self.started[-1][2]
        del self.up["proton0"]
        self.scan(captures)
        self.assertNotIn("proton0", self.server.offered)
        self.assertTrue(vpn.terminated)
        self.assertTrue(any("proton0 is gone" in m for m in self.messages))
        self.assertEqual(self.notes, [])        # a VPN switched off is no failure

    def test_address_change_restarts_the_capture(self):
        captures = self.captures()
        self.scan(captures)
        self.up["enp9s0"] = "10.0.4.91"
        self.scan(captures)
        self.assertEqual(self.server.offered, {"enp9s0": "10.0.4.91"})
        self.assertEqual([a for _, a, _ in self.started], ["10.0.4.90", "10.0.4.91"])

    def test_failed_dumpcap_is_reported_once_and_not_restarted_in_a_loop(self):
        captures = self.captures()
        self.scan(captures)
        self.started[0][2].returncode = 1
        for _ in range(3):
            self.scan(captures)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(len(self.notes), 1)
        self.assertIn("enp9s0", self.notes[0])
        self.assertNotIn("enp9s0", self.server.offered)
        self.assertTrue(any("a2qlinux-setup" in m for m in self.messages))
        self.up["enp9s0"] = "10.0.4.91"         # a new address: tried again
        self.scan(captures)
        self.assertEqual(len(self.started), 2)

    def test_dumpcap_start_banner_is_not_repeated_but_its_errors_are_shown_above_ours(self):
        # What dumpcap 4.x writes on start (measured on lo), then a failure that arrives
        # late, so the "ended" line would come first if it did not wait for the relay.
        def stderr():
            yield b"Capturing on 'Tunnel: proton0'\n"
            yield b"File: -\n"
            time.sleep(0.2)
            yield b"dumpcap: The network adapter on which the capture was being done is no longer attached.\n"
        captures = self.captures(stderr=stderr())
        self.scan(captures)
        self.started[0][2].returncode = 1
        self.scan(captures)
        own = [m for m in self.messages if m.startswith("dumpcap on enp9s0:")]
        self.assertEqual(own, ["dumpcap on enp9s0: dumpcap: The network adapter on which the capture "
                               "was being done is no longer attached."])
        ended = next(i for i, m in enumerate(self.messages) if "ended:" in m)
        self.assertLess(self.messages.index(own[0]), ended)

    def test_dumpcap_counts_on_stop_are_passed_on(self):
        lines = []
        stream = [b"Capturing on 'Loopback: lo'\n", b"File: -\n", b"Packets captured: 0\n",
                  b"Packets received/dropped on interface 'Loopback: lo': 0/0 (0.0%)\n"]
        q.relay_dumpcap_messages("lo", stream, log=lines.append)
        self.assertEqual(lines, ["dumpcap on lo: Packets captured: 0",
                                 "dumpcap on lo: Packets received/dropped on interface 'Loopback: lo': 0/0 (0.0%)"])

    def test_failed_capture_is_retried_later_and_reported_only_once(self):
        captures = self.captures()
        self.scan(captures)
        self.started[0][2].returncode = 1
        self.scan(captures)                     # failure seen
        retry_at = self.now + q.CAPTURE_RETRY_EVERY
        while self.now + q.CAPTURE_SCAN_EVERY < retry_at:
            self.scan(captures)
        self.assertEqual(len(self.started), 1)  # not before the retry time
        self.scan(captures)                     # now at the retry time
        self.assertEqual(len(self.started), 2)  # tried again
        self.started[1][2].returncode = 1       # and fails again
        self.scan(captures)
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(len([m for m in self.messages if "ended:" in m]), 1)

    def test_vpn_recreated_between_scans_is_captured_again_without_a_failure(self):
        # Proton VPN switching servers (8 November 2026): proton0 deleted and created again
        # within 0.6 s, same name, same address; dumpcap ends with the old interface.
        self.up["proton0"] = "10.2.0.2"
        captures = self.captures()
        self.scan(captures)
        old = [p for n, _, p in self.started if n == "proton0"][0]
        old.returncode = 0
        self.index["proton0"] = 6
        self.scan(captures)
        self.assertEqual([n for n, _, _ in self.started].count("proton0"), 2)
        self.assertIn("proton0", self.server.offered)
        self.assertEqual(self.notes, [])
        self.assertTrue(any("proton0 was created anew" in m for m in self.messages))

    def test_wanted_limits_capture_and_a_missing_one_is_told_once(self):
        self.up["proton0"] = "10.2.0.2"
        captures = self.captures(wanted=("proton0", "wg1"))
        self.scan(captures)
        self.scan(captures)
        self.assertEqual(self.server.offered, {"proton0": "10.2.0.2"})
        self.assertEqual(len([m for m in self.messages if "wg1" in m]), 1)

    def test_no_interface_is_told_once_and_capture_starts_later(self):
        self.up.clear()
        captures = self.captures()
        self.scan(captures)
        self.scan(captures)
        self.assertEqual(len([m for m in self.messages if "No network interface" in m]), 1)
        self.up["enp9s0"] = "10.0.4.90"
        self.scan(captures)
        self.assertEqual(self.server.offered, {"enp9s0": "10.0.4.90"})

    def test_scan_waits_between_looks(self):
        captures = self.captures()
        captures.scan(10.0)
        self.up["proton0"] = "10.2.0.2"
        captures.scan(10.5)
        self.assertNotIn("proton0", self.server.offered)
        captures.scan(10.0 + q.CAPTURE_SCAN_EVERY)
        self.assertIn("proton0", self.server.offered)

    def test_game_on_an_uncaptured_address_is_reported_once_per_occurrence(self):
        self.up["proton0"] = "10.2.0.2"
        captures = self.captures(wanted=("enp9s0",))
        self.game.add("10.2.0.2")
        self.scan(captures)
        self.scan(captures)
        self.assertEqual(len(self.notes), 1)
        self.assertIn("10.2.0.2", self.notes[0])
        self.assertTrue(any("'interface' limits capture to enp9s0" in m for m in self.messages))
        self.game.clear()
        self.scan(captures)
        self.game.add("10.2.0.2")                 # back again later: told again
        self.scan(captures)
        self.assertEqual(len(self.notes), 2)

    def test_game_on_an_address_that_no_longer_exists_is_told_as_a_lost_network(self):
        # VPN switched off (8 November 2026): the game's connection stayed "established"
        # from 10.2.0.2 after proton0 had gone, and the game froze until it reconnected.
        self.up["proton0"] = "10.2.0.2"
        captures = self.captures()
        self.game.add("10.2.0.2")
        self.scan(captures)
        del self.up["proton0"]
        self.scan(captures)
        self.scan(captures)
        self.assertEqual(len(self.notes), 1)
        self.assertIn("lost its network", self.notes[0])
        self.assertFalse(any("does not capture on" in m for m in self.messages))

    def test_game_on_a_captured_address_is_quiet(self):
        self.up["proton0"] = "10.2.0.2"
        captures = self.captures()
        self.game.add("10.2.0.2")
        self.scan(captures)
        self.assertEqual(self.notes, [])


class GameConnectionAddressesTest(unittest.TestCase):
    def test_reads_established_connections_to_the_game_port(self):
        table = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"
                 # 10.2.0.2:35886 -> 193.202.112.131:13328, ESTABLISHED
                 "   0: 0200020A:8C2E 8370CAC1:3410 01 00000000:00000000 00:00000000 00000000  1000\n"
                 # 10.0.4.90 -> :13328, CLOSE_WAIT: not counted
                 "   1: 5A04000A:8C2F 8370CAC1:3410 08 00000000:00000000 00:00000000 00000000  1000\n"
                 # 10.0.4.90 -> :443, ESTABLISHED: another port
                 "   2: 5A04000A:8C30 8370CAC1:01BB 01 00000000:00000000 00:00000000 00000000  1000\n")
        with tempfile.NamedTemporaryFile("w", suffix="tcp") as f:
            f.write(table)
            f.flush()
            self.assertEqual(q.game_connection_addresses(f.name), {"10.2.0.2"})

    def test_this_machine_now(self):
        q.game_connection_addresses()             # the real table parses (whatever it holds)


class PumpRecordsTest(unittest.TestCase):
    def test_link_type_questlog_cannot_read_is_reported(self):
        import io
        import struct
        messages = []
        for linktype, told in ((101, False), (9, True)):
            header = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, linktype)
            capture = {"error": None}
            q.pump_records("ppp0", io.BytesIO(header), FakeServer(), {"packets": 0}, capture, messages.append)
            self.assertEqual(any("link type 9" in m for m in messages), told)
            self.assertEqual(capture["error"], "dumpcap stopped")


class LogFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "launcher.log"
        self.said = []

    def tearDown(self):
        self.tmp.cleanup()

    def test_lines_before_the_file_is_opened_are_written_once_it_is(self):
        logs = q.LogFile(say=self.said.append)
        logs.write("Settings: line 3 is wrong")
        self.assertFalse(self.path.exists())
        logs.open(self.path)
        logs.write("Capturing on eth0")
        lines = self.path.read_text().splitlines()
        self.assertEqual([line.split(" ", 2)[2] for line in lines], ["Settings: line 3 is wrong", "Capturing on eth0"])

    def test_the_log_is_capped_keeping_one_older_file(self):
        logs = q.LogFile(limit=200, say=self.said.append)
        logs.open(self.path)
        for n in range(30):
            logs.write(f"line {n:02d} " + "x" * 20)
        older = self.path.with_name("launcher.log.1")
        self.assertLessEqual(self.path.stat().st_size, 200)
        self.assertLessEqual(older.stat().st_size, 200)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["launcher.log", "launcher.log.1"])
        self.assertIn("line 29", self.path.read_text())

    def test_an_unwritable_log_is_said_once_and_the_launcher_goes_on(self):
        logs = q.LogFile(say=self.said.append)
        logs.open(Path(self.tmp.name) / "missing" / "launcher.log")
        logs.write("one")
        logs.write("two")
        self.assertEqual(len(self.said), 1)
        self.assertIn("will not be saved", self.said[0])


class LauncherErrorTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = root / "config.toml"
        settings.write_text(f'show_terminal = false\nquestlog_dir = "{root}"\n')
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("QUESTLOG_DIR", None)
        self.exe = root / "Questlog.exe"
        self.exe.touch()
        self.path = root / "proton-stream" / "launcher.log"
        self.logs = q.LogFile()
        self.addCleanup(self.close_log)
        self.real_notify = q.notify
        self.notification = self.enterContext(mock.patch.object(q, "notify"))
        self.enterContext(mock.patch.object(q, "LOG_FILE", self.logs))
        self.enterContext(mock.patch.object(q.config, "load", return_value=q.config.load(settings)))
        self.enterContext(mock.patch.object(q.os, "geteuid", return_value=1000))
        self.enterContext(mock.patch.object(q.signal, "signal"))
        self.enterContext(mock.patch.object(q, "GAME_EXIT_GRACE", q.GAME_EXIT_GRACE))
        self.enterContext(mock.patch.object(q, "UPDATE_CHECK_EVERY", q.UPDATE_CHECK_EVERY))
        self.enterContext(mock.patch.object(q, "session_lock", side_effect=self.lock_session))
        self.enterContext(mock.patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(mock.patch("sys.stderr", new_callable=io.StringIO))

    lock = staticmethod(q.session_lock)

    def lock_session(self, directory, *, publish_pid=True):
        fd = self.lock(directory, publish_pid=publish_pid)
        if publish_pid:
            self.addCleanup(os.close, fd)
        return fd

    def close_log(self):
        if self.logs.file is not None:
            self.logs.file.close()

    def run_launcher(self, *args, status_window=False):
        options = [] if status_window else [f"--no-status-window={self.path.parent}"]
        with mock.patch("sys.argv", ["a2qlinux-run", *options, "--exe", str(self.exe), *args]):
            return q.run()

    def test_unexpected_error_is_logged_and_notified_without_a_status_window(self):
        with mock.patch.object(q, "game_prefix", side_effect=ValueError("test launcher exception")):
            with self.assertRaisesRegex(ValueError, "test launcher exception"):
                self.run_launcher()
        saved = self.path.read_text()
        self.assertIn("Traceback (most recent call last):", saved)
        self.assertIn("ValueError: test launcher exception", saved)
        self.notification.assert_called_once()
        self.assertIn(str(self.path), self.notification.call_args.args[0])

    def test_direct_terminal_launch_keeps_its_normal_traceback(self):
        with mock.patch.object(q, "game_prefix", side_effect=ValueError("test launcher exception")):
            with self.assertRaisesRegex(ValueError, "test launcher exception"):
                self.run_launcher(status_window=True)
        self.assertNotIn("Unexpected Python exception", self.path.read_text())
        self.notification.assert_not_called()

    def broken_pipe(self):
        reader, writer = os.pipe()
        os.close(reader)
        return self.enterContext(os.fdopen(writer, "w"))

    def test_closed_stdout_pipe_cannot_stop_a_hidden_launch(self):
        with (mock.patch("sys.stdout", self.broken_pipe()),
              mock.patch.object(q, "game_prefix", side_effect=RuntimeError("test startup failure"))):
            self.assertEqual(self.run_launcher(), 1)
        saved = self.path.read_text()
        self.assertIn("launcher PID", saved)
        self.assertIn("RuntimeError: test startup failure", saved)
        self.assertNotIn("BrokenPipeError", saved)
        self.notification.assert_called_once()

    def test_hidden_launch_keeps_status_lines_for_a_working_stdout(self):
        with (tempfile.TemporaryFile(mode="w+") as stream,
              mock.patch("sys.stdout", stream),
              mock.patch.object(q, "game_prefix", side_effect=RuntimeError("test startup failure"))):
            self.assertEqual(self.run_launcher(), 1)
            stream.seek(0)
            self.assertIn("launcher PID", stream.read())

    def test_missing_launcher_dependency_is_reported_in_hidden_mode(self):
        with mock.patch.dict(q.sys.modules, {"a2qlinux.focus": None}):
            with self.assertRaises(ModuleNotFoundError):
                self.run_launcher()
        self.assertIn("ModuleNotFoundError", self.path.read_text())
        self.notification.assert_called_once()
        self.assertIn(str(self.path), self.notification.call_args.args[0])

    def test_early_failure_logs_without_publishing_a_launcher_pid(self):
        def verify_startup_lock_is_free(_message, **kwargs):
            os.close(self.lock(self.path.parent, publish_pid=False))

        self.notification.side_effect = verify_startup_lock_is_free
        q.config.load.side_effect = ValueError("test settings exception")
        with self.assertRaisesRegex(ValueError, "test settings exception"):
            self.run_launcher()
        self.assertIn("ValueError: test settings exception", self.path.read_text())
        self.assertEqual(self.path.with_name(".lock").read_text(), "")
        self.notification.assert_called_once()
        self.assertIn(str(self.path), self.notification.call_args.args[0])

    def test_early_failure_keeps_a_fresh_install_destination_empty(self):
        for folder in (self.exe.parent / "missing", self.exe.parent / "empty"):
            if folder.name == "empty":
                folder.mkdir()
            with self.subTest(folder=folder):
                q.report_unexpected_exception(ValueError("early failure"), folder / "proton-stream")
                self.assertFalse((folder / "proton-stream").exists())
                self.assertNotIn("launcher.log", self.notification.call_args.args[0])
        self.assertEqual(self.notification.call_count, 2)

    def test_unusable_log_directory_still_allows_the_notification(self):
        q.report_unexpected_exception(ValueError("early failure"), self.path.parent / "bad\0path")
        self.notification.assert_called_once()
        self.assertNotIn("launcher.log", self.notification.call_args.args[0])

    def test_invalid_hidden_options_log_and_notify_the_parser_message(self):
        with self.assertRaises(SystemExit) as ended:
            self.run_launcher("--interface")
        self.assertEqual(ended.exception.code, 2)
        saved = self.path.read_text()
        self.assertIn("--interface", saved)
        self.assertNotIn("Traceback", saved)
        self.notification.assert_called_once()
        self.assertIn("--interface", self.notification.call_args.args[0])

    def test_closed_stderr_preserves_the_parser_exit_code_and_notification(self):
        with mock.patch("sys.stderr", self.broken_pipe()):
            with self.assertRaises(SystemExit) as ended:
                self.run_launcher("--interface")
        self.assertEqual(ended.exception.code, 2)
        self.notification.assert_called_once()
        self.assertIn("--interface", self.path.read_text())

    def test_closed_stderr_preserves_the_interrupt_exit_code(self):
        with (mock.patch("sys.stderr", self.broken_pipe()),
              mock.patch.object(q, "game_prefix", side_effect=KeyboardInterrupt)):
            self.assertEqual(self.run_launcher(), 130)
        self.notification.assert_not_called()
        self.assertIn("Stopped with Ctrl+C", self.path.read_text())

    def test_invalid_options_after_exe_use_that_installations_log(self):
        other = self.exe.parent / "other" / "Questlog.exe"
        other.parent.mkdir()
        other.touch()
        with self.assertRaises(SystemExit) as ended:
            self.run_launcher("--exe", str(other), "--interface")
        self.assertEqual(ended.exception.code, 2)
        path = other.parent / "proton-stream" / "launcher.log"
        self.assertIn("--interface", path.read_text())
        self.assertIn(str(path), self.notification.call_args.args[0])
        self.assertFalse(self.path.exists())

    def test_visible_parser_errors_and_hidden_help_do_not_notify(self):
        for option, visible, status in (("--interface", True, 2), ("--help", False, 0)):
            with self.subTest(option=option), self.assertRaises(SystemExit) as ended:
                self.run_launcher(option, status_window=visible)
            self.assertEqual(ended.exception.code, status)
        self.notification.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_missing_executable_is_reported_once_and_does_not_create_state(self):
        self.exe.unlink()
        with self.assertRaises(SystemExit) as ended:
            self.run_launcher()
        self.assertEqual(ended.exception.code, 2)
        self.notification.assert_called_once()
        self.assertIn(str(self.exe), self.notification.call_args.args[0])
        self.assertFalse(self.path.parent.exists())

    def test_failed_notification_of_an_early_error_is_recorded(self):
        self.notification.side_effect = self.real_notify
        q.config.load.side_effect = ValueError("test settings exception")
        with mock.patch.object(q.subprocess, "run", return_value=q.subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(ValueError, "test settings exception"):
                self.run_launcher()
        saved = self.path.read_text()
        self.assertIn("ValueError: test settings exception", saved)
        self.assertIn("Could not send a desktop notification", saved)

    def test_early_failure_keeps_an_active_launchers_log_intact(self):
        self.lock_session(self.path.parent)
        self.path.write_text("Active launcher\n")
        q.config.load.side_effect = ValueError("test settings exception")
        with self.assertRaisesRegex(ValueError, "test settings exception"):
            self.run_launcher()
        self.assertEqual(self.path.read_text(), "Active launcher\n")
        self.notification.assert_called_once()
        self.assertNotIn("launcher.log", self.notification.call_args.args[0])

    def test_handled_error_in_background_mode_still_logs_its_traceback(self):
        with mock.patch.object(q, "game_prefix", side_effect=RuntimeError("test startup failure")):
            self.assertEqual(self.run_launcher(), 1)
        saved = self.path.read_text()
        self.assertIn("Traceback (most recent call last):", saved)
        self.assertIn("RuntimeError: test startup failure", saved)
        self.notification.assert_called_once()
        self.assertIn(str(self.path), self.notification.call_args.args[0])

    def test_missing_notification_program_does_not_mask_the_exception(self):
        self.notification.side_effect = self.real_notify
        with (mock.patch.object(q, "game_prefix", side_effect=ValueError("test launcher exception")),
              mock.patch.object(q.subprocess, "run", side_effect=FileNotFoundError("notify-send"))):
            with self.assertRaisesRegex(ValueError, "test launcher exception"):
                self.run_launcher()
        saved = self.path.read_text()
        self.assertIn("ValueError: test launcher exception", saved)
        self.assertIn("Could not send a desktop notification", saved)

    def test_unexpected_thread_error_is_logged_and_notified(self):
        def fail_in_thread():
            raise ValueError("test worker exception")

        def start_thread(*args):
            worker = threading.Thread(target=fail_in_thread)
            worker.start()
            worker.join()
            raise RuntimeError("stop before starting Questlog")

        with (mock.patch.object(q, "game_prefix", side_effect=start_thread),
              mock.patch.object(threading, "excepthook") as previous_hook):
            self.assertEqual(self.run_launcher(), 1)
            self.assertIs(threading.excepthook, previous_hook)
            previous_hook.assert_called_once()
        self.assertIn("ValueError: test worker exception", self.path.read_text())
        self.assertTrue(any("unexpected Python error" in call.args[0] for call in self.notification.call_args_list))


class CloseQuestlogTest(unittest.TestCase):
    """Steam may need Questlog to leave a session that other programs still use."""

    def setUp(self):
        from unittest import mock
        from a2qlinux import proton
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log_path = self.root / "questlog.log"
        self.wine = proton.Wine(self.root / "pfx", [])
        self.wine.folder = self.root / "Proton"
        self.logged = []
        self.enterContext(mock.patch.object(q, "log", self.logged.append))
        self.processes = self.enterContext(mock.patch.object(q, "game_processes"))
        self.stop = self.enterContext(mock.patch.object(q.os, "kill"))
        self.stop_group = self.enterContext(mock.patch.object(q.os, "killpg"))
        self.start = self.enterContext(mock.patch.object(q.subprocess, "Popen"))
        self.helper = self.start.return_value.__enter__.return_value
        self.helper.pid = 103
        self.helper.returncode = 0

    def test_only_questlogs_main_window_gets_the_session_end(self):
        self.helper.communicate.return_value = b"end-session: sent\n", None
        self.processes.return_value = {"questlog.exe": set()}
        q.close_questlog(self.wine, self.log_path, "Steam is waiting to start AION 2")
        self.start.assert_called_once()
        self.assertEqual(self.start.call_args.args[0],
                         [str(self.wine.folder / "proton"), "runinprefix", str(q.CTL), "end-session"])
        self.processes.assert_called_once_with(q.APPID, ["questlog.exe"])
        self.stop.assert_not_called()
        self.stop_group.assert_not_called()

    def test_control_and_exit_share_one_deadline_for_automatic_closes(self):
        from unittest import mock
        for duration in (7.2, 150):
            with self.subTest(duration=duration), mock.patch.object(q, "time") as clock:
                now = 0.0

                def advance(seconds):
                    nonlocal now
                    now += seconds

                def control(*, timeout):
                    advance(min(duration, timeout))
                    if duration > timeout:
                        raise q.subprocess.TimeoutExpired("questlog_ctl.exe", timeout)
                    return b"end-session: sent\n", None

                clock.monotonic.side_effect = lambda: now
                clock.sleep.side_effect = advance
                self.helper.communicate.side_effect = control
                left, stopped_at = {101}, []
                self.processes.side_effect = lambda *_: {"questlog.exe": set(left), "other.exe": {102}}
                self.stop.reset_mock()
                self.stop.side_effect = lambda pid, _: (stopped_at.append(now), left.discard(pid))
                self.stop_group.reset_mock()
                q.close_questlog(self.wine, self.log_path, "AION 2 has been closed for 15 s")
                self.assertEqual([round(at, 6) for at in stopped_at], [20])
                self.stop.assert_called_once_with(101, q.signal.SIGTERM)
                self.assertIn("still running after 20 s", self.logged[-2])
                if duration > 20:
                    self.assertTrue(self.start.call_args.kwargs["start_new_session"])
                    self.stop_group.assert_called_once_with(103, q.signal.SIGKILL)
                else:
                    self.stop_group.assert_not_called()

    def test_questlog_gone_at_the_deadline_needs_no_stop(self):
        from unittest import mock
        self.helper.communicate.side_effect = q.subprocess.TimeoutExpired("questlog_ctl.exe", 20)
        self.processes.return_value = {"questlog.exe": set()}
        with mock.patch.object(q.time, "monotonic", side_effect=[0, 20]):
            q.close_questlog(self.wine, self.log_path, "Steam is waiting to start AION 2")
        self.assertIn("Questlog closed.", self.logged)
        self.stop.assert_not_called()

    def test_interrupted_automatic_close_cleans_up_only_the_control_group(self):
        for error in (KeyboardInterrupt, OSError):
            with self.subTest(error=error):
                self.stop_group.reset_mock()
                self.helper.communicate.side_effect = error
                with self.assertRaises(error):
                    q.close_questlog(self.wine, self.log_path, "Steam is waiting to start AION 2")
                self.stop_group.assert_called_once_with(103, q.signal.SIGKILL)
                self.stop.assert_not_called()

    def test_tray_commands_keep_the_usual_timeout_and_wrapper_cleanup(self):
        self.helper.communicate.side_effect = q.subprocess.TimeoutExpired("questlog_ctl.exe", 120)
        self.assertEqual(q.run_ctl(self.wine, "hide-tray", self.log_path), -1)
        self.helper.communicate.assert_called_once_with(timeout=120)
        self.helper.kill.assert_called_once_with()
        self.stop_group.assert_not_called()


class GameJoinTest(unittest.TestCase):
    """Play without a2qlinux-steam: only Proton's own wait is ended, so the game joins the session."""

    PREFIX = "/s/compatdata/3393110/pfx"
    GAME = "/s/AION2/AION2.exe"

    def setUp(self):
        from unittest import mock
        self.verb, self.running, self.killed, self.ends = "waitforexitandrun", set(), [], True
        self.launch = 50
        self.table = {                  # pid: (parent, command line, WINEPREFIX)
            40: (1, "/p/bin/wineserver", self.PREFIX),              # the session itself
            41: (1, "/p/bin/wineserver\0-w", self.PREFIX),          # somebody else's wait
            51: (50, "/p/bin/wineserver\0-w", self.PREFIX + "/"),
        }
        for name, value in {
                "game_proton_processes": lambda appid: [(self.launch, ["python3", "/p/proton", self.verb, self.GAME])]
                if self.launch else [],
                "game_processes": lambda appid, names: {"aion2.exe": self.running},
                "process_table": lambda: {pid: (parent, "", line.split("\0")[0])
                                          for pid, (parent, line, _) in self.table.items()},
                "_read": self.read}.items():
            self.enterContext(mock.patch.object(q, name, value))
        self.enterContext(mock.patch.object(q.os, "kill", self.kill))
        self.join = q.GameJoin()

    def read(self, path, *_):
        _, _, pid, what = path.split("/")
        return self.table[int(pid)][1] + "\0" if what == "cmdline" else f"A=b\0WINEPREFIX={self.table[int(pid)][2]}\0"

    def kill(self, pid, number):
        self.killed.append((pid, number))
        if self.ends:
            del self.table[pid]

    def check(self, now, folder="/p"):
        return self.join.check(q.APPID, self.PREFIX, folder, now)

    def test_only_protons_wait_is_ended_and_the_join_reported_once(self):
        self.assertIsNone(self.check(0))
        self.assertEqual(self.killed, [(51, signal.SIGTERM)])
        self.assertEqual(self.check(0.5), "joined")
        for now in (1, 60, 600):                        # however long the game takes to appear
            self.assertIsNone(self.check(now))
        self.assertEqual(len(self.killed), 1)

    def test_the_wait_of_protons_default_prefix_is_left_alone(self):
        self.table[51] = (50, "/p/bin/wineserver\0-w", "/p/files/share/default_pfx/")
        self.assertIsNone(self.check(0))
        self.assertEqual(self.killed, [])

    def test_a_wineserver_that_is_not_waiting_is_left_alone(self):
        self.table[51] = (50, "/p/bin/wineserver", self.PREFIX)
        self.check(0)
        self.assertEqual(self.killed, [])

    def test_a_program_named_differently_is_left_alone(self):
        self.table[51] = (50, "/p/bin/wine\0-w", self.PREFIX)
        self.check(0)
        self.assertEqual(self.killed, [])

    def test_another_proton_does_not_join(self):
        self.assertIn("another Proton", self.check(0, folder="/other"))
        self.assertEqual(self.killed, [])

    def test_a_wait_that_shows_late_is_still_ended(self):
        waiter = self.table.pop(51)
        self.assertIsNone(self.check(0))
        self.assertIsNone(self.check(q.WAITER_WAIT - 1))
        self.table[51] = waiter
        self.assertIsNone(self.check(q.WAITER_WAIT))
        self.assertEqual(self.check(q.WAITER_WAIT + 1), "joined")

    def test_a_wait_never_found_falls_back(self):
        del self.table[51]
        self.assertIsNone(self.check(0))
        self.assertIn("not found", self.check(q.WAITER_WAIT))

    def test_a_game_already_past_its_wait_does_not_fall_back(self):
        del self.table[51]
        self.table[52] = (50, r"c:\windows\system32\steam.exe", self.PREFIX)
        self.check(0)
        self.assertIsNone(self.check(q.WAITER_WAIT + 1))

    def test_a_wait_that_does_not_end_falls_back(self):
        self.ends = False
        self.assertIsNone(self.check(0))
        self.assertIsNone(self.check(q.WAITER_END_WAIT - 1))
        self.assertIn("did not end", self.check(q.WAITER_END_WAIT))
        self.assertEqual(len(self.killed), 1)

    def test_a_launch_switched_by_the_launch_option_is_left_alone(self):
        self.verb = "run"
        self.assertIsNone(self.check(0))
        self.assertEqual(self.killed, [])

    def test_a_running_game_is_left_alone(self):
        self.running = {60}
        self.assertIsNone(self.check(0))
        self.assertEqual(self.killed, [])

    def test_the_next_launch_joins_too(self):
        self.check(0), self.check(1)
        self.launch = 70
        self.table[71] = (70, "/p/bin/wineserver\0-w", self.PREFIX)
        self.assertIsNone(self.check(2))
        self.assertEqual(self.check(3), "joined")
        self.assertEqual([pid for pid, _ in self.killed], [51, 71])


class SteamKeptWaitingTest(unittest.TestCase):
    """Another program in the prefix holds up the game's start: the player is told which one."""

    GAME = "SteamAppId=3393110\0"
    TABLE = {
        11: (r"Z:\home\me\NotMeter\NotMeter.exe", GAME),
        12: (r"C:\windows\system32\services.exe", GAME),
        13: (r"Z:\home\me\Questlog\Questlog.exe", GAME),
        14: (r"Z:\home\me\Other.exe", "SteamAppId=42\0STEAM_COMPAT_DATA_PATH=/s/compatdata/42\0"),
        15: (r"C:\Tools\Plain.exe", "WINEPREFIX=/s/compatdata/3393110/pfx\0"),
        16: ("/usr/bin/python3", GAME),
    }

    def setUp(self):
        from unittest import mock
        self.now, self.table, self.told = 0.0, dict(self.TABLE), []
        self.events = {}            # time -> what happens then
        clock = self.enterContext(mock.patch.object(q, "time"))
        clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = self.sleep
        self.pending = True
        for name, value in {
                "process_table": lambda: {pid: (1, "", argv0) for pid, (argv0, _) in self.table.items()},
                "_read": lambda path, *_: self.table[int(path.split("/")[2])][1],
                "steam_launch_pending": lambda appid: self.pending,
                "game_processes": lambda appid, names: {"aion2.exe": set()},
                "notify": self.told.append, "log": lambda text: None}.items():
            self.enterContext(mock.patch.object(q, name, value))

    def sleep(self, seconds):
        self.now += seconds
        for at in [at for at in self.events if at <= self.now]:
            self.events.pop(at)()

    def wait(self, give_up=60):
        self.events[give_up] = lambda: setattr(self, "pending", False)
        q.wait_for_game_or_cancel(q.APPID)

    def test_only_other_programs_of_the_prefix_count(self):
        self.assertEqual(q.other_programs(q.APPID), {11: "NotMeter.exe", 15: "Plain.exe"})

    def test_the_player_is_told_once_which_programs(self):
        self.wait()
        self.assertEqual(len(self.told), 1)
        self.assertIn("NotMeter.exe, Plain.exe", self.told[0])

    def test_a_program_that_closes_in_time_is_not_named(self):
        self.events[5] = lambda: (self.table.pop(11), self.table.pop(15))
        self.wait()
        self.assertEqual(self.told, [])

    def test_programs_of_the_games_own_start_are_not_named(self):
        started = self.table.pop(11), self.table.pop(15)
        self.events[3] = lambda: self.table.update({21: started[0], 22: started[1]})
        self.wait()
        self.assertEqual(self.told, [])

    def test_a_later_program_is_not_named_beside_one_that_holds_steam_up(self):
        later = self.table.pop(15)
        self.events[3] = lambda: self.table.update({22: later})
        self.wait()
        self.assertEqual(len(self.told), 1)
        self.assertNotIn("Plain.exe", self.told[0])

    def test_nothing_is_said_once_steam_has_given_up(self):
        self.wait(give_up=5)
        self.assertEqual(self.told, [])


class OrphanedQuestlogTest(unittest.TestCase):
    """A Questlog left by a launcher that ended (status window closed) is ended and started again."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmp.name) / "questlog.log"
        self.calls, self.logged, self.alive = [], [], {101, 102}
        self.ctl_result = 0
        self.wait_stops = False                  # wait_for_questlog_exit's own stop of what is left
        self.patches = [
            mock.patch.object(q, "log", self.logged.append),
            mock.patch.object(q.time, "sleep", lambda s: None),
            mock.patch.object(q, "run_ctl", self.run_ctl),
            mock.patch.object(q, "wait_for_questlog_exit", self.wait_exit),
            mock.patch.object(q, "game_processes", lambda appid, names: {"questlog.exe": set(self.alive)}),
            mock.patch.object(q, "ORPHAN_EXIT_FILE_WAIT", 0.3),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()

    def run_ctl(self, wine, command, log_path):
        self.calls.append(command)
        if self.ctl_result == 0:
            self.alive.clear()
        return self.ctl_result

    def wait_exit(self, note):
        self.calls.append("wait")
        if self.wait_stops:
            self.alive.clear()

    def test_state_from_the_environment(self):
        from unittest import mock
        environ = {101: "PATH=/usr/bin\0QUESTLOG_PROTON_BRIDGE=127.0.0.1:1:t\0", 102: "PATH=/usr/bin\0"}
        with mock.patch.object(q, "_read", lambda path, limit=0: environ[int(path.split("/")[2])]):
            self.assertEqual(q.running_questlog_state({101, 102}), "orphaned")
            self.assertEqual(q.running_questlog_state({102}), "outside")
        self.assertIsNone(q.running_questlog_state(set()))

    def test_ended_like_a_quit_after_it_had_time_to_save(self):
        (self.log_path.with_name("questlog.exit")).write_text("0\n")
        q.end_orphaned_questlog(None, self.log_path)
        self.assertEqual(self.calls, ["end-session", "wait"])
        self.assertIn("starting it again", self.logged[0])

    def test_a_hung_orphan_is_stopped_not_left(self):
        self.ctl_result = 1                      # its window did not answer
        self.wait_stops = True
        q.end_orphaned_questlog(None, self.log_path)
        self.assertEqual(self.calls, ["end-session", "wait"])
        self.assertTrue(any("did not take the session end" in line for line in self.logged))

    def test_one_that_survives_is_reported(self):
        self.ctl_result = 1
        with self.assertRaises(RuntimeError) as caught:
            q.end_orphaned_questlog(None, self.log_path)
        self.assertIn("could not be closed", str(caught.exception))

    def test_waits_for_the_orphans_exit_file(self):
        import threading
        exit_file = self.log_path.with_name("questlog.exit")
        threading.Timer(0.1, lambda: exit_file.write_text("0\n")).start()
        started = time.monotonic()
        q.end_orphaned_questlog(None, self.log_path)
        self.assertTrue(exit_file.exists())
        self.assertGreaterEqual(time.monotonic() - started, 0.09)


class QuestlogLogTest(unittest.TestCase):
    def test_the_previous_run_is_kept_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "questlog.log"
            q.start_questlog_log(path)                       # first run: nothing to keep
            self.assertEqual(path.read_bytes(), b"")
            self.assertFalse(path.with_name("questlog.log.1").exists())
            path.write_text("run 1\n")
            q.start_questlog_log(path)
            self.assertEqual(path.read_bytes(), b"")
            self.assertEqual(path.with_name("questlog.log.1").read_text(), "run 1\n")
            q.start_questlog_log(path)                       # an empty run does not replace the kept one
            self.assertEqual(path.with_name("questlog.log.1").read_text(), "run 1\n")


class TrayNewsTest(unittest.TestCase):
    """Tray.refresh: the update news reaches the icon as one `news` line on its stdin."""

    class FakeProcess:
        def __init__(self):
            import io
            self.stdin, self.running = io.BytesIO(), True

        def poll(self):
            return None if self.running else 0

    def tray(self, news):
        tray = q.Tray(requests=None, news=lambda: news)
        tray.process = self.FakeProcess()
        return tray

    def test_news_is_sent_as_short_tab_full_without_line_breaks(self):
        tray = self.tray(("Questlog 0.1.56 not installed", "Why:\ta\nb"))
        tray.refresh()
        self.assertEqual(tray.process.stdin.getvalue(), b"news Questlog 0.1.56 not installed\tWhy: a b\n")

    def test_no_news_clears_the_line(self):
        tray = self.tray(None)
        tray.refresh()
        self.assertEqual(tray.process.stdin.getvalue(), b"news\n")

    def test_nothing_is_written_when_the_icon_does_not_run(self):
        tray = self.tray(("x", "y"))
        tray.process.running = False
        tray.refresh()
        self.assertEqual(tray.process.stdin.getvalue(), b"")
        tray.process = None
        tray.refresh()
