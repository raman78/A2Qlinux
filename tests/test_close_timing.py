"""A late exit marker must not turn a crash into a deliberate shutdown."""

from unittest import mock

from a2qlinux import launcher as q
from tests.test_questlog_recovery import QuestlogRecoveryFixture


class CloseTimingTest(QuestlogRecoveryFixture):
    def setUp(self):
        self.run_ctl = q.run_ctl
        self.show_window = q.show_questlog_window
        super().setUp()
        self.now = 0.0
        self.game_running = True
        q.time.monotonic.side_effect = (self.now for _ in range(1000))
        q.time.sleep.side_effect = self.advance
        self.enterContext(mock.patch.object(q, "game_proton_processes", return_value=[]))

    def advance(self, seconds):
        self.now += seconds
        self.assertLess(self.now, 120, "launcher never finished handling the crash")

    def processes(self, appid, names, prefix=None):
        found = super().processes(appid, names, prefix)
        if not self.game_running:
            for name in ("aion2.exe", "steam.exe"):
                if name in found:
                    found[name].clear()
        return found

    def start_after_game(self):
        self.game_running = False
        self.first.poll.side_effect = None

    def check_trial_crash(self, marker_delay):
        def stop_tray():
            if self.MAIN not in self.alive:
                return
            self.alive.remove(self.MAIN)
            self.events.append("crash")
            marker_at = self.now + marker_delay

            def poll():
                if self.now >= marker_at:
                    self.first.returncode = -9
                return self.first.returncode

            def wait(timeout):
                self.advance(max(0, marker_at - self.now))
                return poll()

            self.first.poll.side_effect = poll
            self.first.wait.side_effect = wait

        def rollback(*args, **kwargs):
            self.assertFalse(self.alive, "renderer still running during rollback")
            self.events.append("rollback")
            return True

        def launch(*args, **kwargs):
            started = self.launch(*args, **kwargs)
            if started is not self.first:
                self.assertIn("rollback", self.events, "relaunched the failed update")
            return started

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        q.questlog_update.rollback.side_effect = rollback
        q.launch_questlog.side_effect = launch
        q.Tray.return_value.stop.side_effect = stop_tray
        # Exercise the real check for a surviving renderer without a main window.
        q.run_ctl.side_effect = self.run_ctl
        with mock.patch.object(q.subprocess, "run", side_effect=AssertionError("unexpected Wine command")):
            self.assertEqual(q.main(), 0)
        self.assertEqual(self.events[:3], ["launch", "crash", "rollback"])

    def test_immediate_restart_with_a_late_exit_marker_rolls_back_first(self):
        self.first.poll.side_effect = self.request_restart
        self.check_trial_crash(0.01)
        self.assertEqual(self.events.count("launch"), 2)

    def steam_start(self, marker_delay):
        self.game_running = False
        with mock.patch.object(q, "steam_launch_pending", return_value=True), \
                mock.patch.object(q, "wait_for_game_or_cancel"):
            self.check_trial_crash(marker_delay)

    def test_crash_while_yielding_to_steam_rolls_back(self):
        self.steam_start(0)

    def test_crash_while_yielding_to_steam_with_a_late_exit_marker_rolls_back(self):
        self.steam_start(0.01)

    def close_with_game(self, marker_delay):
        q.sys.argv.append("--close-with-game")
        self.first.poll.side_effect = self.start_after_game
        self.check_trial_crash(marker_delay)

    def test_crash_while_closing_with_game_rolls_back(self):
        self.close_with_game(0)

    def test_crash_while_closing_with_game_with_a_late_exit_marker_rolls_back(self):
        self.close_with_game(0.01)

    def test_explicit_restart_survives_the_game_close_deadline_during_cleanup(self):
        def crash_before_deadline():
            self.game_running = False
            if self.now >= 14.5:
                self.request_restart()
                return self.crash()

        def launch(*args, **kwargs):
            started = self.launch(*args, **kwargs)
            if started is not self.first:
                self.assertGreater(self.now, 15, "cleanup must cross the deadline")
                self.alive.add(self.MAIN)
                self.exit_at = self.now + 3
                started.poll.side_effect = second_poll
            return started

        def second_poll():
            if self.MAIN not in self.alive or self.now >= self.exit_at:
                self.alive.clear()
                return 0

        q.sys.argv.append("--close-with-game")
        q.launch_questlog.side_effect = launch
        self.first.poll.side_effect = crash_before_deadline
        self.assertEqual(q.main(), 0)
        self.assertEqual(self.events, ["launch", "launch"])

    def test_renderer_only_before_trial_deadline_and_marker_after_it(self):
        def restart_on_last_tick():
            self.now = q.UPDATE_TRIAL - 0.05
            self.request_restart()

        self.first.poll.side_effect = restart_on_last_tick
        self.check_trial_crash(0.06)

    def test_trial_crash_in_tray_stop_precedes_a_slow_open(self):
        def restart_on_last_tick():
            self.now = q.UPDATE_TRIAL - 0.05
            q.Tray.call_args.args[0].put("open")
            self.request_restart()

        self.first.poll.side_effect = restart_on_last_tick
        q.show_questlog_window.return_value.finish.side_effect = lambda: self.advance(0.5) or True
        self.check_trial_crash(0.01)

    def test_late_main_cannot_masquerade_as_original_during_trial_restart(self):
        def request():
            q.Tray.call_args.args[0].put("open")
            self.request_restart()

        def crash():
            if self.MAIN in self.alive:
                self.alive.remove(self.MAIN)
                self.events.append("crash")
                self.first.poll.side_effect = lambda: -9 if self.now >= 6 else None
                self.first.wait.side_effect = lambda timeout: self.advance(max(0, 6 - self.now)) or -9

        def wait(timeout):
            if "late main" not in self.events:
                self.alive.add(103)
                self.events.append("late main")
                self.advance(timeout)
                raise q.subprocess.TimeoutExpired("handover", timeout)
            return 0

        def launch(*args, **kwargs):
            if self.events:
                q.questlog_update.rollback.assert_called_once()
            return self.launch(*args, **kwargs)

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        self.first.poll.side_effect = request
        q.Tray.return_value.stop.side_effect = crash
        task = q.WindowHandover(mock.Mock(), None)
        task.process.wait.side_effect = wait
        q.show_questlog_window.return_value = task
        q.launch_questlog.side_effect = launch
        self.assertEqual(q.main(), 0)
        self.assertIn("late main", self.events)
        self.assertEqual(self.events.count("launch"), 2)

    def test_first_main_only_seen_by_open_cannot_be_replaced_during_startup(self):
        def open_before_main():
            self.alive.clear()
            q.Tray.call_args.args[0].put("open")
            self.first.poll.side_effect = lambda: -9 if self.now >= 6 else None

        def find(session):
            # The first scan saw no PID. Only Open sees the original main.
            self.alive.add(self.MAIN)
            return None

        def wait(timeout):
            if self.now < 6:
                self.advance(timeout)
                raise q.subprocess.TimeoutExpired("handover", timeout)
            return 0

        def launch(*args, **kwargs):
            if q.launch_questlog.call_count == 2:
                self.assertEqual(self.alive, {self.MAIN})
                self.alive = {103, self.RENDERER}
                q.Tray.call_args.args[0].put("restart")
                return mock.Mock(**{"wait.side_effect": wait})
            if self.events:
                q.questlog_update.rollback.assert_called_once()
            return self.launch(*args, **kwargs)

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        self.first.poll.side_effect = open_before_main
        q.show_questlog_window.side_effect = self.show_window
        q.launch_questlog.side_effect = launch
        with mock.patch.object(q, "find_questlog_window", side_effect=find), \
                mock.patch.object(q.WindowHandover, "start"):
            self.assertEqual(q.main(), 0)
        self.assertEqual(q.launch_questlog.call_count, 3)
