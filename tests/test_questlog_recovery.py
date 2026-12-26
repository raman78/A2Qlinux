"""Exercise the launcher loop with a running game and a simulated Questlog."""

import io
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

from a2qlinux import launcher as q


class QuestlogRecoveryFixture(unittest.TestCase):
    MAIN, RENDERER = 101, 102
    BRIDGE = "127.0.0.1:1234:test"

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "proton-stream").mkdir()
        self.alive = set()
        self.stuck = False
        self.events = []
        self.first = mock.Mock(returncode=None)
        self.first.poll.return_value = None
        self.first.wait.side_effect = lambda timeout: self.events.append("wait") or 0
        self.settings = SimpleNamespace(questlog_dir=folder, interface=(), auto_update=False,
                                        after_game="keep", after_game_delay=15, update_check_hours=6,
                                        show_terminal=False, borderless_window=False)
        self.enterContext(mock.patch.multiple(q.sys, argv=["a2qlinux-run"], stderr=io.StringIO()))
        self.enterContext(mock.patch.object(Path, "is_file", return_value=True))
        self.enterContext(mock.patch.object(q.config, "load", return_value=(self.settings, [])))
        self.enterContext(mock.patch.object(q.signal, "signal"))
        self.enterContext(mock.patch.object(q.proton, "Wine"))
        self.enterContext(mock.patch.multiple(q.questlog_update, installed_version=mock.DEFAULT, rollback=mock.DEFAULT))
        boundaries = ("LOG_FILE log notify shown_version prefix_lock session_lock game_prefix steam_roots running_game_proton "
                      "system_dumpcap BridgeServer FocusFollower Captures Tray install_bridge_dll start_questlog_log "
                      "prepare_questlog install_focus_dll require_session_sees hide_questlog_tray_icon launch_questlog "
                      "run_ctl run_ctl_async show_questlog_window end_game_steam_helper threading time os")
        self.enterContext(mock.patch.multiple(q, **{name: mock.DEFAULT for name in boundaries.split()}))
        self.enterContext(mock.patch.multiple(q, game_processes=self.processes, _read=self.read_proc))
        self.enterContext(mock.patch.object(q, "signal_questlog", side_effect=self.signal_questlog))
        q.time.monotonic.side_effect = range(500)  # Bound waits and catch accidental endless loops.
        q.proton.Wine.return_value.prefix = q.game_prefix.return_value = folder / "pfx"
        q.os.geteuid.return_value = 1000
        q.BridgeServer.return_value.environment_value.return_value = self.BRIDGE
        q.prepare_questlog.return_value = False
        q.launch_questlog.side_effect = self.launch
        q.run_ctl.side_effect = self.control

    def processes(self, appid, names, prefix=None):
        self.assertEqual(appid, q.APPID)
        found = {"aion2.exe": {201}, "steam.exe": {202}, "questlog.exe": self.alive}
        return {name: found[name].copy() for name in names}

    def read_proc(self, path, limit=262144):
        pid = int(Path(path).parent.name)
        if pid not in self.alive:
            return ""
        command = "Questlog.exe\0" + ("--type=renderer\0" if pid == self.RENDERER else "")
        return {"cmdline": command, "status": "Threads:\t12\n",
                "environ": f"QUESTLOG_PROTON_BRIDGE={self.BRIDGE}\0WINEPREFIX={q.game_prefix.return_value}\0"}.get(Path(path).name, "")

    def signal_questlog(self, pids, signum, session):
        self.assertLessEqual(set(pids), {self.RENDERER})
        if not self.stuck:
            self.alive.difference_update(pids)

    def launch(self, executable, server, wine, log_path, hidden=False):
        self.assertIs(server, q.BridgeServer.return_value)
        self.assertFalse(self.alive, "started a second copy while the first still had processes")
        self.events.append("launch")
        if q.launch_questlog.call_count == 1:
            self.alive.update((self.MAIN, self.RENDERER))
            return self.first
        return mock.Mock(returncode=0, **{"poll.return_value": 0})

    def control(self, session, command, log_path, *, expected=None):
        if command == "end-session":
            self.events.append(command)
            self.alive.clear()
        return 0

    def request_restart(self):
        q.Tray.call_args.args[0].put("restart")
        self.first.poll.side_effect = None

    def crash(self):
        self.alive.discard(self.MAIN)
        self.first.returncode = -9
        return -9

    def tearDown(self):
        q.end_game_steam_helper.assert_not_called()
        q.os.kill.assert_not_called()

    def run_update_trial(self):
        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        q.questlog_update.rollback.return_value = True
        self.first.poll.side_effect = self.crash
        return q.main()


class QuestlogRecoveryTest(QuestlogRecoveryFixture):
    def test_tray_restart_waits_for_the_old_launch_and_keeps_the_game_running(self):
        self.settings.borderless_window = True
        live = []
        q.hide_questlog_tray_icon.side_effect = lambda *a, **kw: live.append(kw["current"]())
        self.first.poll.side_effect = self.request_restart
        self.assertEqual(q.main(), 0)
        self.assertEqual(live, [True, True])
        self.assertEqual(self.events, ["launch", "end-session", "wait", "launch"])
        self.assertEqual([call.kwargs["borderless"] for call in q.hide_questlog_tray_icon.call_args_list],
                         [True, True])
        first, second = q.hide_questlog_tray_icon.call_args_list
        self.assertFalse(first.kwargs["current"]())
        self.assertFalse(second.kwargs["current"]())

    def test_crash_cleans_up_the_renderer_and_notifies_without_restarting(self):
        self.first.poll.side_effect = self.crash
        self.assertNotEqual(q.main(), 0)
        self.assertFalse(self.alive)
        self.assertEqual(q.launch_questlog.call_count, 1)
        q.notify.assert_called()

    def test_a_failed_update_can_relaunch_once_the_renderer_has_gone(self):
        self.assertEqual(self.run_update_trial(), 0)
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_a_stuck_renderer_blocks_relaunch_even_after_an_update(self):
        self.stuck = True
        self.assertNotEqual(self.run_update_trial(), 0)
        self.assertEqual(q.launch_questlog.call_count, 1)
        self.assertEqual(self.alive, {self.RENDERER})

    def test_restart_before_proton_starts_waits_for_the_first_copy(self):
        def slow_start():
            self.alive.clear()
            self.request_restart()
            self.first.poll.side_effect = ready

        def ready():
            self.events.append("ready")
            self.alive.add(self.MAIN)
            self.first.poll.side_effect = None

        self.first.poll.side_effect = slow_start
        self.assertEqual(q.main(), 0)
        self.assertEqual(self.events, ["launch", "ready", "end-session", "wait", "launch"])

    def test_delayed_window_handover_keeps_locks_until_restart_is_safe(self):
        def pending_open(start_again, pending, *, session):
            task = q.WindowHandover(mock.Mock(), session)
            task.process.wait.side_effect = wait
            return task

        def wait(timeout):
            q.os.close.assert_not_called()
            self.assertEqual(q.launch_questlog.call_count, 1)
            q.questlog_update.rollback.assert_not_called()
            if "pending" not in self.events:
                self.events.append("pending")
                raise q.subprocess.TimeoutExpired("handover", timeout)
            self.events.append("finished")
            return 0

        def open_before_crash():
            q.Tray.call_args.args[0].put("open")
            self.first.poll.side_effect = self.crash_and_restart

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        q.show_questlog_window.side_effect = pending_open
        self.first.poll.side_effect = open_before_crash
        self.assertEqual(q.main(), 0)
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(self.events, ["launch", "pending", "finished", "launch"])
        self.assertEqual(q.os.close.call_count, 2)

    def test_unverified_handover_blocks_restart_and_rollback(self):
        def open_before_crash():
            q.Tray.call_args.args[0].put("open")
            self.first.poll.side_effect = self.crash_and_restart

        self.settings.auto_update = True
        q.prepare_questlog.return_value = True
        self.first.poll.side_effect = open_before_crash
        pending = q.show_questlog_window.return_value
        pending.finish.side_effect = RuntimeError("Could not verify the surviving process")
        self.assertNotEqual(q.main(), 0)
        pending.finish.assert_called_once()
        q.questlog_update.rollback.assert_not_called()
        self.assertEqual(q.launch_questlog.call_count, 1)

    def crash_and_restart(self):
        self.request_restart()
        return self.crash()

    def test_old_questlog_appearing_during_preparation_keeps_its_fingerprint(self):
        state = self.settings.questlog_dir / "proton-stream"
        q.QuestlogSession(q.proton.Wine.return_value, state).claim(self.BRIDGE)
        q.BridgeServer.return_value.environment_value.return_value = "new-bridge"
        q.prepare_questlog.side_effect = lambda *a: self.alive.add(self.MAIN)
        self.first.poll.side_effect = self.crash
        self.assertNotEqual(q.main(), 0)
        q.launch_questlog.assert_not_called()
        self.assertTrue(q.QuestlogSession(q.proton.Wine.return_value, state).owns(self.MAIN))

    def test_pending_launch_prevents_replacing_files_during_rollback(self):
        with mock.patch.object(q.QuestlogSession, "previous_proton_running",
                               side_effect=lambda exe: bool(self.events)):
            self.assertNotEqual(self.run_update_trial(), 0)
        q.questlog_update.rollback.assert_not_called()
        self.assertEqual(self.events, ["launch"])

    def test_failed_tray_restoration_still_stops_capture_bridge_and_focus(self):
        q.run_ctl.side_effect = RuntimeError("The Wine prefix was replaced")
        self.first.poll.side_effect = self.request_restart
        self.assertEqual(q.main(), 1)
        q.Captures.return_value.stop.assert_called_once()
        q.BridgeServer.return_value.stop.assert_called_once()
        q.FocusFollower.return_value.stop.assert_called_once()
