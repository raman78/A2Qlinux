import tempfile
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


class WindowFrameTest(unittest.TestCase):
    def test_a_failed_start_cannot_attach_to_the_next_window(self):
        session = mock.Mock()
        session.pids.side_effect = [{234}, {345}]
        with mock.patch.object(q.threading, "Thread") as thread, mock.patch.object(q.time, "sleep"):
            q.hide_questlog_tray_icon(session, None, borderless=True)
            thread.call_args.kwargs["target"]()
            session.wine.command.assert_not_called()

    def test_only_follow_the_measured_window_when_enabled(self):
        result = mock.Mock(stdout=b"hide-tray: hidden\nborderless: X11 window 32, margin 3.\n", returncode=0)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(q.time, "sleep"), mock.patch.object(q, "log"), \
                mock.patch.object(q.threading, "Thread") as thread, \
                mock.patch.object(q.subprocess, "run", return_value=result), \
                mock.patch.object(q.frame, "watch", side_effect=OSError("display closed")) as watch:
            for enabled in (False, True):
                q.hide_questlog_tray_icon(mock.Mock(**{"pids.return_value": {234}}), Path(tmp) / "questlog.log", borderless=enabled)
                thread.call_args.kwargs["target"]()
                if not enabled:
                    watch.assert_not_called()
            watch.assert_called_once_with(32, 3, {234}, mock.ANY)
            self.assertIn("display closed", q.log.call_args.args[0])

    def test_borderless_flag_uses_the_existing_tray_helper_only_when_enabled(self):
        wine = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(q.time, "time_ns", return_value=1700000000123456789), \
                mock.patch.object(q.time, "sleep"), mock.patch.object(q, "log"), \
                mock.patch.object(q.threading, "Thread") as thread, \
                mock.patch.object(q.subprocess, "run", return_value=mock.Mock(stdout=b"ok", returncode=0)):
            for options, args in [({}, ()), ({"borderless": True}, ("--borderless",))]:
                wine.reset_mock()
                q.hide_questlog_tray_icon(mock.Mock(wine=wine, **{"pids.return_value": {234}}), Path(tmp) / "questlog.log", **options)
                thread.call_args.kwargs["target"]()
                wine.command.assert_called_once_with(q.CTL, "hide-tray", *args, "--before=133444736001234567")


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

    def test_restart_waits_for_saving_and_open_does_not_cancel_it(self):
        self.assertEqual(self.control.handle("restart", 100, last_data=99), ["tray-off"])
        self.assertTrue(self.control.restarting)
        self.assertEqual(self.control.handle("open", 101), [])
        self.assertEqual(self.control.handle("keep", 102), [])
        self.assertFalse(self.control.due(109.4))
        self.assertTrue(self.control.due(109.5))
        self.control.reset()
        self.assertFalse(self.control.restarting)
        self.assertFalse(self.control.quitting)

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

    def test_restart_from_the_tray_reaches_the_launcher(self):
        requests = q.Requests()
        process = mock.Mock(stdout=[b"restart\n"])
        tray = q.Tray(requests)
        tray.stopping = True
        tray._read(process)
        self.assertEqual(requests.take(), ["restart"])

    def test_stop_drains_the_reader_after_the_tray_process_exits(self):
        requests = q.Requests()
        tray = q.Tray(requests)
        ended = q.threading.Event()

        def last_action():
            if ended.wait(2):
                yield b"restart\n"

        process = mock.Mock(stdout=last_action())
        process.wait.side_effect = lambda **kwargs: ended.set()
        with mock.patch.object(q.subprocess, "Popen", return_value=process):
            tray.start()
            tray.stop()
        self.assertFalse(tray.reader.is_alive())
        self.assertEqual(requests.take(), ["restart"])


class OpenWindowTest(unittest.TestCase):
    def setUp(self):
        self.launch = mock.Mock()
        self.find = self.enterContext(mock.patch.object(q, "find_questlog_window", return_value=None))
        self.activate = self.enterContext(mock.patch.object(q, "activate_questlog_window"))
        self.run = self.enterContext(mock.patch.object(q.subprocess, "run"))
        self.enterContext(mock.patch.object(q, "notify"))
        self.enterContext(mock.patch.object(q, "log"))
        self.states = self.enterContext(mock.patch.object(q, "questlog_process_states",
                                                         return_value=[(101, False, 24), (102, True, 16)]))

    def test_an_existing_window_is_raised_without_launching_another_copy(self):
        self.find.return_value = 123
        q.show_questlog_window(self.launch)
        self.launch.assert_not_called()
        self.assertEqual(self.run.call_args.args[0], ["xdotool", "windowactivate", "123"])

    def test_a_failed_activation_or_handover_does_not_stop_the_launcher(self):
        self.run.side_effect = OSError("no xdotool")
        self.find.return_value = 123
        self.assertIsNone(q.show_questlog_window(self.launch))
        self.launch.assert_not_called()
        self.find.return_value = None
        self.launch.side_effect = OSError("cannot start Proton")
        self.assertIsNone(q.show_questlog_window(self.launch))
        self.launch.assert_called_once_with({101})

    def test_a_failed_window_lookup_does_not_launch_a_second_copy(self):
        self.find.side_effect = OSError("no X server")
        self.assertIsNone(q.show_questlog_window(self.launch))
        self.launch.assert_not_called()

    def test_a_renderer_without_a_main_process_cannot_accept_a_handover(self):
        self.states.return_value = [(102, True, 16)]
        q.show_questlog_window(self.launch)
        self.launch.assert_not_called()

    def test_a_hidden_window_is_shown_by_a_single_handover(self):
        import threading
        unblocked = threading.Event()
        self.launch.return_value.wait.side_effect = lambda: unblocked.wait(2)
        task = q.show_questlog_window(self.launch)
        try:
            self.assertIs(q.show_questlog_window(self.launch, task), task)
        finally:
            unblocked.set()
            task.join(2)
        self.launch.assert_called_once_with({101})
        self.activate.assert_called_once_with(None, task.cancelled)

    def test_a_slow_handover_is_reaped_without_reactivating_the_window(self):
        session = mock.Mock(**{"pids.return_value": set()})
        handover = q.WindowHandover(self.launch, session)
        self.launch.wait.side_effect = [q.subprocess.TimeoutExpired("handover", 5), 0]
        self.assertFalse(handover.finish())
        self.assertTrue(handover.finish())
        self.assertEqual(self.launch.wait.call_count, 2)
        self.assertTrue(handover.cancelled.is_set())
        self.launch.wait.side_effect = None
        handover.run()
        self.activate.assert_not_called()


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


class LeftoverProcessTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.session = q.QuestlogSession(mock.Mock(prefix=self.home), self.home)
        self.session.claim("127.0.0.1:1:test")

    def test_a_delayed_launch_blocks_a_restart_even_without_any_visible_pids(self):
        launch = mock.Mock()
        launch.wait.side_effect = [q.subprocess.TimeoutExpired("Questlog", 5), 0]
        with mock.patch.object(self.session, "pids", return_value=set()), mock.patch.object(q, "log"):
            q.finish_previous_launch(launch, self.session)
        self.assertEqual(launch.wait.call_count, 2)

    def test_a_visible_process_blocks_restart_even_after_the_exit_marker(self):
        with mock.patch.object(self.session, "pids", return_value={101}), self.assertRaises(RuntimeError):
            q.finish_previous_launch(mock.Mock(), self.session)

    def test_an_external_copy_appearing_during_the_save_delay_blocks_end_session(self):
        with mock.patch.object(self.session, "pids", return_value={101}), \
                mock.patch.object(self.session, "owns", return_value=False):
            with self.assertRaises(RuntimeError):
                q.run_ctl(self.session, "end-session", mock.Mock())
        self.session.wine.command.assert_not_called()

    def test_only_questlog_with_our_bridge_in_our_prefix_can_be_stopped(self):
        self.enterContext(mock.patch.object(q, "APPID", FAKE_APPID))
        children = []
        try:
            for name, prefix, bridge in [("Questlog.exe", self.home, "test"),
                                         ("Questlog.exe", self.home, None),
                                         ("Questlog.exe", self.home, "foreign"),
                                         ("Questlog.exe", self.home / "other", "test"),
                                         ("Questlog.exe", None, "test"),
                                         ("Aion2.exe", self.home, "test")]:
                env = {"SteamAppId": str(FAKE_APPID)}
                if prefix:
                    env["WINEPREFIX"] = str(prefix)
                if bridge:
                    env["QUESTLOG_PROTON_BRIDGE"] = "127.0.0.1:1:" + bridge
                children.append(q.subprocess.Popen([name, "30"], executable="/usr/bin/sleep", env=env))
            q.signal_questlog({child.pid for child in children}, q.signal.SIGTERM, self.session)
            self.assertEqual(children[0].wait(timeout=2), -q.signal.SIGTERM)
            self.assertTrue(all(child.poll() is None for child in children[1:]))
        finally:
            for child in children:
                child.kill()
                child.wait()

    def test_a_survivor_after_termination_is_reported_instead_of_starting_twice(self):
        with mock.patch.object(self.session, "pids", return_value={101}), \
                mock.patch.object(self.session, "owns", return_value=True), \
                mock.patch.object(q, "signal_questlog") as stop, mock.patch.object(q, "log"):
            with self.assertRaises(RuntimeError):
                q.wait_for_questlog_exit("saved", self.session)
            self.assertEqual([call.args[1] for call in stop.call_args_list], [q.signal.SIGTERM, q.signal.SIGKILL])


class GameSteamHelperTest(unittest.TestCase):
    """Only a steam.exe carrying the game's app id is ended."""

    def setUp(self):
        self.saved_appid = q.APPID
        q.APPID = FAKE_APPID

    def tearDown(self):
        q.APPID = self.saved_appid

    def test_helper_in_another_prefix_is_ignored_even_with_the_same_app_id(self):
        with mock.patch.object(q, "game_processes", return_value={"aion2.exe": set(), "steam.exe": {123}}), \
                mock.patch.object(q, "process_environment", return_value={"WINEPREFIX": "/other"}), \
                mock.patch.object(q.os, "pidfd_open", return_value=45), mock.patch.object(q.os, "close"), \
                mock.patch.object(q.signal, "pidfd_send_signal") as send:
            self.assertEqual(q.end_game_steam_helper("during a test", {123}, mock.Mock(prefix=Path("/pfx"))), 0)
            send.assert_not_called()

    def test_ends_the_games_steam_exe_and_nothing_else(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        prefix = root / "pfx"
        prefix.mkdir()
        session = q.QuestlogSession(q.proton.Wine(prefix, []), root)

        def start(appid):
            return q.subprocess.Popen(["bash", "-c", "exec -a 'c:\\windows\\system32\\steam.exe' sleep 30"],
                                      env={"SteamAppId": appid, "PATH": "/usr/bin:/bin", "WINEPREFIX": str(prefix)})
        ours, other = start(str(q.APPID)), start("12345")
        try:
            for _ in range(50):                           # until both have exec'd under the new name
                if ours.pid in q.game_processes(q.APPID, ["steam.exe"])["steam.exe"]:
                    break
                q.time.sleep(0.02)
            self.assertEqual(q.end_game_steam_helper("in a test", {ours.pid, other.pid}, session), 1)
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

    def test_a_surviving_renderer_alone_is_not_a_healthy_start(self):
        watch = q.StartWatch(wait=30)
        watch.started()
        self.assertIsNone(watch.check([self.GPU], 10.0))
        self.assertEqual(watch.check([self.GPU], 40.0), "retry")

    def test_handover_before_first_renderer_cannot_replace_the_original_main(self):
        watch = q.StartWatch()
        watch.started()
        watch.check([self.MAIN], 0.0)
        watch.check([(103, False, 20), self.GPU], 0.5)
        self.assertEqual(watch.main_pids, {self.MAIN[0]})
        watch.started()
        self.assertFalse(watch.main_pids)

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
        q.game_processes = lambda appid, names, prefix: {"questlog.exe": {7, 8, 9}}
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

    def test_window_open_finishes_even_when_its_runtime_hosts_the_game(self):
        launch = q.launch_questlog(self.exe, self.server, self.wine(), self.dir / "questlog.log")
        task = q.WindowHandover(launch, mock.Mock())
        try:
            with mock.patch.object(q, "activate_questlog_window"):
                task.start()
                self.assertTrue(task.finish())
                task.join(timeout=3)
                self.assertFalse(task.is_alive())
                self.assertEqual(launch.returncode, 7)
                self.assertIsNone(launch.process.poll())
        finally:
            self.session_end.touch()
            launch.process.wait(timeout=5)

    def test_a_surviving_shell_can_still_start_after_the_outer_command_exits(self):
        wine = self.wine()
        with mock.patch.object(q.subprocess, "Popen") as start:
            start.return_value.poll.return_value = start.return_value.returncode = 42
            launch = q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log")
        args = start.call_args.args[0]
        child = "\0".join(args[args.index("/bin/sh"):])
        real_read = q._read

        def read(path, limit=262144):
            if str(path) == "/proc/123/cmdline":
                return child
            if str(path) == "/proc/123/status":
                return f"Uid:\t{q.os.getuid()}\nState:\tS\n"
            if str(path) == "/proc/123/environ":
                return f"STEAM_COMPAT_DATA_PATH={wine.prefix.parent}\0"
            return real_read(path, limit)

        with mock.patch.object(q.os, "scandir", return_value=[Path("123")]), \
                mock.patch.object(q, "_read", side_effect=read):
            self.assertIsNone(launch.poll())
            self.assertEqual(launch.exit_file.read_text(), "")
            launch.exit_file.write_text("7\n")
            self.assertEqual(launch.poll(), 7)
            self.assertFalse(launch.exit_file.exists())

    def test_proton_without_its_shell_still_belongs_to_the_pending_launch(self):
        wine = self.wine()
        with mock.patch.object(q.subprocess, "Popen") as start:
            start.return_value.poll.return_value = start.return_value.returncode = 42
            launch = q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log")
        command = start.call_args.args[0]
        child = command[command.index("runinprefix") - 1:]
        environment = start.call_args.kwargs["env"]
        proc = {"cmdline": "\0".join(["python3", *child]), "status": f"Uid:\t{q.os.getuid()}\n",
                "environ": "\0".join(f"{key}={value}" for key, value in environment.items())}
        read = q._read

        def lookup(path, *args):
            if str(path).startswith("/proc/123/"):
                return proc[Path(path).name]
            return read(path, *args)

        with mock.patch.object(q.os, "scandir", return_value=[Path("123")]) as scan, \
                mock.patch.object(q, "_read", side_effect=lookup):
            self.assertIsNone(launch.poll())
            self.assertTrue(launch.exit_file.exists())
            scan.return_value = []
            self.assertEqual(launch.poll(), 42)
            self.assertFalse(launch.exit_file.exists())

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
        launch.process.wait(timeout=5)

    def test_command_and_its_scope(self):
        self.enterContext(mock.patch.dict(q.os.environ, WINEPREFIX="/other/pfx"))
        calls = []
        wine = self.wine()
        saved_popen = q.subprocess.Popen
        q.subprocess.Popen = lambda command, **kwargs: calls.append((command, kwargs)) or mock.Mock()
        q.shutil.which = lambda name: "/usr/bin/systemd-run" if name == "systemd-run" else self.saved_which(name)
        try:
            q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log", hidden=True)
            q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log")
        finally:
            q.subprocess.Popen = saved_popen
        held, handover = calls
        command, kwargs = held
        self.assertEqual(command[:3], ["systemd-run", "--user", "--scope"])
        launch = command[command.index(str(wine.runtime / "_v2-entry-point")):]
        exit_file = launch[6]
        self.assertEqual(Path(exit_file).parent, self.dir)
        self.assertTrue(Path(exit_file).is_file())
        self.assertEqual(q.process_prefix(kwargs["env"]), wine.prefix.resolve())
        self.assertEqual(q.process_prefix(handover[1]["env"]), wine.prefix.resolve())
        session = q.QuestlogSession(wine, self.dir)
        session.claim(self.server.environment_value())
        proc = {"status": f"Uid:\t{q.os.getuid()}\n", "environ": f"WINEPREFIX={wine.prefix}\0"}
        with mock.patch.object(q.os, "scandir", return_value=[Path("123")]), \
                mock.patch.object(q, "_read", side_effect=lambda path, *a: proc[Path(path).name]):
            for wrapper in (command, launch, launch[3:], handover[0]):
                proc["cmdline"] = "\0".join(wrapper)
                self.assertTrue(session.previous_proton_running(self.exe))
            proc["cmdline"] = "\0".join(command)
            Path(exit_file).write_text("0\n")
            self.assertFalse(session.previous_proton_running(self.exe))
            Path(exit_file).unlink()
            self.assertFalse(session.previous_proton_running(self.exe))
        self.assertRegex(Path(exit_file).name, r"^questlog-\d+-\d+\.exit$")
        self.assertEqual(launch[1:6], ["--verb=run", "--", "/bin/sh", "-c", '"$@"; echo $? > "$0"'])
        self.assertEqual(launch[6:], [exit_file, str(wine.folder / "proton"), "runinprefix", str(self.exe),
                                      "--no-sandbox", "--hidden"])
        self.assertEqual(kwargs["env"]["QUESTLOG_PROTON_BRIDGE"], "127.0.0.1:1:token")
        self.assertEqual(kwargs["env"]["STEAM_COMPAT_DATA_PATH"], str(wine.prefix.parent))
        self.assertIn(str(self.dir), kwargs["env"]["PRESSURE_VESSEL_FILESYSTEMS_RW"].split(":"))  # Questlog's folder
        self.assertIn("wpcap=n", kwargs["env"]["WINEDLLOVERRIDES"].split(";"))
        self.assertNotIn("version=", kwargs["env"]["WINEDLLOVERRIDES"])      # no version.dll of ours beside it
        self.assertEqual(kwargs["env"]["WINEDEBUG"], q.os.environ.get("WINEDEBUG", "fixme-all"))
        self.assertEqual(handover[0][:3], ["systemd-run", "--user", "--scope"])
        open_exit = handover[0][handover[0].index("runinprefix") - 2]
        self.assertNotEqual(open_exit, exit_file)
        self.assertTrue(Path(open_exit).is_file())

    def test_a_late_exit_marker_cannot_end_the_next_launch(self):
        wine = self.wine()
        with mock.patch.object(q.subprocess, "Popen") as start:
            start.return_value.poll.return_value = None
            previous = q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log")
            current = q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log")
            previous.exit_file.write_text("9\n")
            self.assertIsNone(current.poll())
            current.exit_file.write_text("0\n")
            self.assertEqual(current.poll(), 0)
            self.assertFalse(current.exit_file.exists())

    def test_our_version_dll_is_loaded_only_when_it_is_ours(self):
        calls = []
        wine = self.wine()
        saved_popen = q.subprocess.Popen
        q.subprocess.Popen = lambda command, **kwargs: calls.append(kwargs["env"]) or mock.Mock()
        try:
            for content in (b"MZ " + q.FOCUS_SIGNATURE, b"MZ someone else's version.dll"):
                (self.dir / "version.dll").write_bytes(content)
                q.launch_questlog(self.exe, self.server, wine, self.dir / "questlog.log")
        finally:
            q.subprocess.Popen = saved_popen
        self.assertIn("version=n,b", calls[0]["WINEDLLOVERRIDES"].split(";"))
        self.assertNotIn("version=n,b", calls[1]["WINEDLLOVERRIDES"].split(";"))


class ReleaseSteamAfterQuestlogTest(unittest.TestCase):
    """After Questlog is ended with the game gone, a steam.exe left over is ended once the session closes."""

    def setUp(self):
        self.saved = q.game_processes, q.wine_session_running, q.end_game_steam_helper
        self.ended = []
        self.session = mock.Mock(prefix=Path("/pfx"))
        q.end_game_steam_helper = lambda why, pids, session: self.ended.append(why) or 1

    def tearDown(self):
        q.game_processes, q.wine_session_running, q.end_game_steam_helper = self.saved

    def fake(self, game, steam_exe, session):
        q.game_processes = lambda appid, names, prefix=None, **kw: {"aion2.exe": game, "steam.exe": steam_exe}
        q.wine_session_running = lambda prefix: session

    def test_left_over_steam_exe_is_ended_once_the_session_is_gone(self):
        self.fake(game=set(), steam_exe={83812}, session=False)
        self.assertTrue(q.release_steam_after_questlog(self.session))
        self.assertEqual(len(self.ended), 1)

    def test_relaunched_game_cannot_lose_its_steam_helper_during_session_wait(self):
        self.fake(game=set(), steam_exe={83812}, session=False)

        def session_gone(prefix):
            self.fake(game={94012}, steam_exe={94011}, session=False)
            return False

        q.wine_session_running = session_gone
        self.assertTrue(q.release_steam_after_questlog(self.session))
        self.assertEqual(self.ended, [])

    def test_nothing_while_the_game_runs(self):
        self.fake(game={83816}, steam_exe={83812}, session=False)
        self.assertTrue(q.release_steam_after_questlog(self.session))
        self.assertEqual(self.ended, [])

    def test_no_wait_without_a_steam_exe(self):
        self.fake(game=set(), steam_exe=set(), session=True)
        started = q.time.monotonic()
        self.assertTrue(q.release_steam_after_questlog(self.session))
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
        self.assertIn("only in this window", self.said[0])


class OrphanedQuestlogTest(unittest.TestCase):
    """A Questlog left by a launcher that ended (status window closed) is ended and started again."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmp.name) / "questlog.log"
        self.calls, self.logged, self.alive = [], [], {101, 102}
        self.session = q.QuestlogSession(mock.Mock(prefix=Path(self.tmp.name)), Path(self.tmp.name))
        self.session.claim("127.0.0.1:1:test")
        self.ctl_result = 0
        self.wait_stops = False                  # wait_for_questlog_exit's own stop of what is left
        self.patches = [
            mock.patch.object(q, "log", self.logged.append),
            mock.patch.object(q.time, "sleep", lambda s: None),
            mock.patch.object(q, "run_ctl", self.run_ctl),
            mock.patch.object(q, "wait_for_questlog_exit", self.wait_exit),
            mock.patch.object(q, "game_processes", lambda appid, names, prefix: {"questlog.exe": set(self.alive)}),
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

    def wait_exit(self, note, session):
        self.calls.append("wait")
        if self.wait_stops:
            self.alive.clear()

    def test_a_helper_with_our_bridge_does_not_authorise_closing_an_external_main(self):
        env = f"QUESTLOG_PROTON_BRIDGE=127.0.0.1:1:test\0WINEPREFIX={self.session.prefix}\0"
        with mock.patch.object(q, "_read", side_effect=lambda path, *args:
                               env if "/102/" in path else env.replace("test", "foreign")), \
                mock.patch.object(q, "remaining_questlog", return_value=self.alive):
            with self.assertRaises(RuntimeError):
                q.clean_up_after_exit(self.session, self.log_path)
        self.assertEqual(self.calls, [])

    def test_ended_like_a_quit_after_it_had_time_to_save(self):
        (self.log_path.with_name("questlog.exit")).write_text("0\n")
        q.end_orphaned_questlog(self.session, self.log_path)
        self.assertEqual(self.calls, ["end-session", "wait"])
        self.assertIn("starting it again", self.logged[0])

    def test_a_hung_orphan_is_stopped_not_left(self):
        self.ctl_result = 1                      # its window did not answer
        self.wait_stops = True
        q.end_orphaned_questlog(self.session, self.log_path)
        self.assertEqual(self.calls, ["end-session", "wait"])
        self.assertTrue(any("did not take the session end" in line for line in self.logged))

    def test_one_that_survives_is_reported(self):
        self.ctl_result = 1
        with self.assertRaises(RuntimeError) as caught:
            q.end_orphaned_questlog(self.session, self.log_path)
        self.assertIn("could not be closed", str(caught.exception))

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
