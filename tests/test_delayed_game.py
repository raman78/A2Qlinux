"""A game can start or stop while Proton has yet to create Questlog.exe."""

from unittest import mock

from a2qlinux import launcher as q
from tests.test_questlog_recovery import QuestlogRecoveryFixture


class DelayedGameTest(QuestlogRecoveryFixture):
    def setUp(self):
        super().setUp()
        self.game_running = False
        self.now = 0.0
        self.ready_at = self.settings.after_game_delay + 2
        q.time.monotonic.side_effect = lambda: self.now
        q.time.sleep.side_effect = self.advance
        self.proton_processes = self.enterContext(mock.patch.object(q, "game_proton_processes", return_value=[]))

    def processes(self, appid, names, prefix=None):
        found = super().processes(appid, names, prefix)
        if not self.game_running:
            for name in ("aion2.exe", "steam.exe"):
                if name in found:
                    found[name].clear()
        return found

    def launch(self, *args, **kwargs):
        launch = super().launch(*args, **kwargs)
        if launch is self.first:
            self.game_running = False
            self.alive.clear()
        return launch

    def advance(self, seconds):
        previous = self.now
        self.now += seconds
        self.assertLess(self.now, 60, "launcher never closed the delayed Questlog")
        if previous < self.ready_at <= self.now:
            q.os.close.assert_not_called()
            self.assertEqual(q.launch_questlog.call_count, 1)
            self.events.append("ready")
            self.alive.update((self.MAIN, self.RENDERER))

    def control(self, session, command, log_path, *, expected=None):
        if command == "end-session":
            self.assertIn(self.MAIN, self.alive, "tried to close Questlog before Proton started it")
            self.first.returncode = self.first.poll.return_value = 0
        return super().control(session, command, log_path)

    def test_waitforexitandrun_waits_for_questlog_before_yielding_to_steam(self):
        def wait_for_game(appid, prefix=None):
            self.assertEqual(prefix, q.game_prefix.return_value.resolve())
            self.assertFalse(self.alive)
            self.events.append("game")
            self.game_running = True

        self.proton_processes.return_value = [(301, ["python3", "/game/proton", "waitforexitandrun"])]
        with mock.patch.object(q, "wait_for_game_or_cancel", side_effect=wait_for_game):
            self.assertEqual(q.main(), 0)
        self.assertEqual(self.events, ["launch", "ready", "end-session", "wait", "game", "launch"])

    def test_close_with_game_still_closes_questlog_when_it_appears_after_the_grace_period(self):
        q.sys.argv.append("--close-with-game")
        self.game_running = True
        self.assertEqual(q.main(), 0)
        self.assertEqual(self.events[:3], ["launch", "ready", "end-session"])
        self.assertFalse(self.alive)
        self.assertEqual(q.launch_questlog.call_count, 1)

    def test_keep_received_during_automatic_shutdown_reopens_questlog(self):
        def keep(session, command, log_path, *, expected=None):
            if command == "end-session":
                q.Tray.call_args.args[0].put("keep")
            return self.control(session, command, log_path)

        q.sys.argv.append("--close-with-game")
        self.game_running = True
        q.run_ctl.side_effect = keep
        self.assertEqual(q.main(), 0)
        self.assertEqual(self.events, ["launch", "ready", "end-session", "wait", "launch"])

    def test_keep_during_automatic_shutdown_survives_a_late_exit_marker(self):
        def keep(session, command, log_path, *, expected=None):
            if command == "end-session":
                q.Tray.call_args.args[0].put("keep")
                # All processes disappear before Proton reports the exit on the next poll.
                self.first.poll.side_effect = [None, 0]
            return self.control(session, command, log_path)

        q.sys.argv.append("--close-with-game")
        self.game_running = True
        q.run_ctl.side_effect = keep
        self.assertEqual(q.main(), 0)
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_only_steam_in_the_selected_prefix_can_interrupt_questlog(self):
        def pending_elsewhere(appid, prefix=None):
            if prefix == q.game_prefix.return_value.resolve():
                return []
            return [(301, ["python3", "/game/proton", "waitforexitandrun"])]

        def exit_normally():
            if self.now >= 2:
                self.first.returncode = 0
                return 0

        self.proton_processes.side_effect = pending_elsewhere
        self.first.poll.side_effect = exit_normally
        self.assertEqual(q.main(), 0)
        self.assertEqual(self.events, ["launch"])
        self.proton_processes.assert_called_with(q.APPID, q.game_prefix.return_value.resolve())
        q.running_game_proton.assert_called_with(q.APPID, q.game_prefix.return_value.resolve())
        self.assertEqual(q.proton.Wine.call_args.kwargs["prefix_fd"], q.prefix_lock.return_value)
