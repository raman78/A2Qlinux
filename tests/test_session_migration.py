"""Questlog and its window requests when the game leaves its Wine session."""

from unittest import mock

from a2qlinux import launcher as q
from tests.test_questlog_recovery import QuestlogRecoveryFixture


class SessionMigrationTest(QuestlogRecoveryFixture):
    LATE_MAIN = 103

    def setUp(self):
        super().setUp()
        self.now = 0.0
        self.late_open = False
        self.during_release = None
        q.time.monotonic.side_effect = lambda: self.now
        q.time.sleep.side_effect = self.advance
        self.enterContext(mock.patch.object(q, "process_table", return_value={}))
        self.enterContext(mock.patch.object(q, "find_questlog_window", return_value=None))
        self.enterContext(mock.patch.object(q, "wine_session_running", side_effect=self.wine_running))
        self.enterContext(mock.patch.object(q, "game_proton_processes", return_value=[]))

    def advance(self, seconds):
        self.now += seconds
        self.assertLess(self.now, 120, "timed out waiting for the old Wine session")

    def processes(self, appid, names, prefix=None):
        found = super().processes(appid, names, prefix)
        # AION was running at startup. Its steam.exe still waits after it exits.
        if "aion2.exe" in found and "launch" in self.events:
            found["aion2.exe"].clear()
        if "steam.exe" in found and "released" in self.events:
            found["steam.exe"].clear()
        if self.late_open and "questlog.exe" in found and "end-session" in self.events and not self.alive:
            # The first snapshot confirms the original process is gone. Before
            # the next one, the outstanding Open invocation becomes the main.
            self.late_open = False
            self.alive.add(self.LATE_MAIN)
            self.events.append("late main")
        return found

    def control(self, session, command, log_path, *, expected=None):
        if command == "end-session":
            self.first.returncode = self.first.poll.return_value = 0
        return super().control(session, command, log_path)

    def wine_running(self, prefix):
        if self.during_release:
            q.Tray.call_args.args[0].put(self.during_release)
            self.during_release = None
        return bool(self.alive)

    def run_after_game(self):
        def release(why, pids, session):
            self.assertEqual(session.prefix, q.game_prefix.return_value.resolve())
            self.assertFalse(self.alive, "released Steam while Questlog still held the session")
            self.assertEqual(set(pids), {202})
            self.events.append("released")
            return 1

        with mock.patch.object(q, "end_game_steam_helper", side_effect=release):
            self.assertEqual(q.main(), 0)

    def check_late_handover(self, *, quit_from_tray=False, close_with_game=False):
        def ask_for_window():
            requests = q.Tray.call_args.args[0]
            requests.put("open")
            if quit_from_tray:
                requests.put("quit")
            self.first.poll.side_effect = None

        def wait(timeout):
            if self.late_open or self.LATE_MAIN in self.alive:
                self.advance(timeout)
                raise q.subprocess.TimeoutExpired("handover", timeout)
            self.events.append("handover exited")
            return 0

        def show(start_again, pending, *, session):
            task = q.WindowHandover(mock.Mock(), session)
            task.is_alive = mock.Mock(return_value=True)
            task.process.wait.side_effect = wait
            return task

        self.late_open = True
        if close_with_game:
            self.settings.after_game = "close"
        self.first.poll.side_effect = ask_for_window
        q.show_questlog_window.side_effect = show
        self.run_after_game()
        self.assertIn("late main", self.events)
        self.assertIn("released", self.events)
        self.assertLess(self.events.index("handover exited"), self.events.index("released"))
        self.assertEqual(q.launch_questlog.call_count, 1 if quit_from_tray or close_with_game else 2)

    def test_quit_waits_for_the_late_handover_before_releasing_steam(self):
        self.check_late_handover(quit_from_tray=True)

    def test_automatic_close_waits_for_the_late_handover_before_releasing_steam(self):
        self.check_late_handover(close_with_game=True)

    def test_migration_waits_for_the_late_handover_before_releasing_steam(self):
        self.check_late_handover()
        self.assertFalse(q.launch_questlog.call_args.kwargs["hidden"])

    def test_hidden_window_stays_hidden_without_a_request(self):
        self.run_after_game()
        self.assertEqual(q.launch_questlog.call_count, 2)
        self.assertTrue(q.launch_questlog.call_args.kwargs["hidden"])

    def test_open_during_migration_shows_the_previously_hidden_window(self):
        self.during_release = "open"
        self.run_after_game()
        self.assertEqual(q.launch_questlog.call_count, 2)
        self.assertFalse(q.launch_questlog.call_args.kwargs["hidden"])

    def test_restart_during_migration_launches_once_with_a_visible_window(self):
        self.during_release = "restart"
        self.run_after_game()
        self.assertEqual(q.launch_questlog.call_count, 2)
        self.assertFalse(q.launch_questlog.call_args.kwargs["hidden"])

    def test_quit_during_migration_cancels_the_relaunch(self):
        self.during_release = "quit"
        self.run_after_game()
        self.assertEqual(q.launch_questlog.call_count, 1)

    def test_steam_keep_during_migration_preserves_a_hidden_window(self):
        self.during_release = "keep"
        self.run_after_game()
        self.assertEqual(q.launch_questlog.call_count, 2)
        self.assertTrue(q.launch_questlog.call_args.kwargs["hidden"])

    def test_renderer_left_by_finished_handover_is_cleaned_before_release(self):
        def open_and_quit():
            requests = q.Tray.call_args.args[0]
            requests.put("open")
            requests.put("quit")
            self.first.poll.side_effect = None

        def wait(timeout):
            if "end-session" not in self.events:
                raise q.subprocess.TimeoutExpired("handover", timeout)
            self.alive.add(self.RENDERER)
            self.events.append("handover exited")
            return 0

        task = q.WindowHandover(mock.Mock(), None)
        task.process.wait.side_effect = wait
        q.show_questlog_window.return_value = task
        self.first.poll.side_effect = open_and_quit
        self.run_after_game()
        self.assertFalse(self.alive)
        self.assertEqual(self.events[-1], "released")

    def crash_during_automatic_shutdown(self, request=None):
        def stop_tray():
            if self.MAIN not in self.alive:
                return
            self.crash()
            self.events.append("crash")
            if request:
                q.Tray.call_args.args[0].put(request)
            exit_at = self.now + 0.5
            self.first.poll.side_effect = lambda: -9 if self.now >= exit_at else None

        def release(why, pids, session):
            self.assertFalse(self.alive)
            self.assertEqual(pids, {202})
            self.events.append("released")

        self.settings.after_game = "close"
        q.Tray.return_value.stop.side_effect = stop_tray
        with mock.patch.object(q, "end_game_steam_helper", side_effect=release):
            self.assertEqual(q.main(), 0 if request else 1)
        self.assertEqual(self.events, ["launch", "crash", "released"] + (["launch"] if request else []))
        q.show_questlog_window.assert_not_called()

    def test_auto_close_crash_releases_steam_after_cleaning_the_renderer(self):
        self.crash_during_automatic_shutdown()

    def test_open_waits_for_the_crash_marker_during_auto_close(self):
        self.crash_during_automatic_shutdown("open")

    def test_keep_waits_for_the_crash_marker_during_auto_close(self):
        self.crash_during_automatic_shutdown("keep")
