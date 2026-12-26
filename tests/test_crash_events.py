"""Ordering of a Questlog exit, tray requests, renderer cleanup and an update deadline."""

from unittest import mock

from a2qlinux import launcher as q
from tests import test_questlog_recovery as recovery


class CrashRestartTest(recovery.QuestlogRecoveryFixture):
    def test_restart_queued_when_poll_observes_the_crash(self):
        def poll():
            self.request_restart()
            return self.crash()

        self.first.poll.side_effect = poll
        self.assertEqual(q.main(), 0)
        self.assertEqual(q.launch_questlog.call_count, 2)
        q.questlog_update.rollback.assert_not_called()

    def test_restart_queued_during_renderer_cleanup(self):
        def stop_renderer(*args, **kwargs):
            self.request_restart()
            self.signal_questlog(*args, **kwargs)

        self.first.poll.side_effect = self.crash
        q.signal_questlog.side_effect = stop_renderer
        self.assertEqual(q.main(), 0)
        self.assertEqual(q.launch_questlog.call_count, 2)
        q.questlog_update.rollback.assert_not_called()


class UpdateDeadlineTest(recovery.QuestlogRecoveryFixture):
    def setUp(self):
        super().setUp()
        self.now = 0.0
        q.time.monotonic.side_effect = lambda: self.now
        q.time.sleep.side_effect = self.advance

    def advance(self, seconds):
        self.now += seconds

    def crash(self):
        self.advance(self.age_at_exit)
        return super().crash()

    def test_crash_inside_trial_still_rolls_back_after_slow_cleanup(self):
        def rollback(*args, **kwargs):
            self.assertFalse(self.alive, "changing installed files while the renderer is still running")
            self.assertGreater(self.now, q.UPDATE_TRIAL)
            return True

        self.age_at_exit = q.UPDATE_TRIAL - 1
        q.questlog_update.rollback.side_effect = rollback
        result = self.run_update_trial()
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(result, 0)
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_crash_after_trial_never_rolls_back(self):
        self.age_at_exit = q.UPDATE_TRIAL + 1
        self.assertNotEqual(self.run_update_trial(), 0)
        q.questlog_update.rollback.assert_not_called()
        self.assertEqual(q.launch_questlog.call_count, 1)

    def test_trial_crash_with_restart_already_requested_rolls_back_first(self):
        def request_before_crash():
            q.Captures.call_args.args[3]["last_packet"] = self.now
            self.request_restart()
            self.first.poll.side_effect = self.crash

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        self.age_at_exit = 2
        self.first.poll.side_effect = request_before_crash
        self.assertEqual(q.main(), 0)
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_trial_crash_while_stopping_tray_for_an_immediate_restart(self):
        def stop_tray():
            if self.MAIN in self.alive:
                self.first.poll.return_value = self.crash()

        def rollback(*args, **kwargs):
            self.assertFalse(self.alive)
            self.assertEqual(q.launch_questlog.call_count, 1, "relaunched the failed update before rollback")
            return True

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        self.age_at_exit = 2
        self.first.poll.side_effect = self.request_restart  # No recent packets, so restart is due immediately.
        self.first.wait.side_effect = lambda timeout: self.first.returncode
        q.Tray.return_value.stop.side_effect = stop_tray
        q.run_ctl.side_effect = lambda *args: 1  # Only the renderer remains. No main window to close.
        q.questlog_update.rollback.side_effect = rollback
        self.assertEqual(q.main(), 0)
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_delayed_handover_during_intentional_restart_is_not_a_trial_failure(self):
        def open_and_restart():
            q.Tray.call_args.args[0].put("open")
            self.request_restart()

        def window(start_again, pending, *, session):
            task = q.WindowHandover(mock.Mock(), session)
            task.process.wait.side_effect = [q.subprocess.TimeoutExpired("handover", 5), 0]
            return task

        def end(session, command, log_path, *, expected=None):
            if command == "end-session":
                self.first.poll.return_value = self.first.returncode = 0
            return self.control(session, command, log_path)

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        self.first.poll.side_effect = open_and_restart
        q.show_questlog_window.side_effect = window
        q.run_ctl.side_effect = end
        follow_up = mock.Mock(returncode=0)
        follow_up.poll.side_effect = lambda: self.advance(q.UPDATE_TRIAL + 1) or 0

        def launch(*args, **kwargs):
            if q.launch_questlog.call_count == 1:
                return self.launch(*args, **kwargs)
            return follow_up

        q.launch_questlog.side_effect = launch
        self.assertEqual(q.main(), 0)
        q.questlog_update.rollback.assert_not_called()
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_trial_crash_during_window_handover_before_an_immediate_restart(self):
        def open_and_restart():
            self.advance(q.UPDATE_TRIAL - 2)
            q.Tray.call_args.args[0].put("open")
            self.request_restart()

        def finish_handover():
            self.first.poll.return_value = self.crash()
            return True

        def rollback(*args, **kwargs):
            self.assertFalse(self.alive)
            self.assertEqual(q.launch_questlog.call_count, 1, "relaunched the failed update before rollback")
            return True

        self.settings.auto_update = True
        q.prepare_questlog.side_effect = [True, False]
        self.age_at_exit = 1
        self.first.poll.side_effect = open_and_restart
        handover = q.show_questlog_window.return_value
        handover.finish.side_effect = finish_handover
        q.run_ctl.side_effect = lambda *args: 1  # Only the renderer remains.
        q.questlog_update.rollback.side_effect = rollback
        self.assertEqual(q.main(), 0)
        handover.finish.assert_called_once()
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_renderer_exiting_after_classification_does_not_block_rollback(self):
        def read_proc(path, *args):
            value = self.read_proc(path, *args)
            if path == f"/proc/{self.RENDERER}/status" and self.RENDERER in self.alive:
                self.alive.remove(self.RENDERER)
                self.events.append("renderer exited")
            return value

        self.age_at_exit = 3
        with mock.patch.object(q, "_read", side_effect=read_proc):
            self.assertEqual(self.run_update_trial(), 0)
        self.assertIn("renderer exited", self.events)
        q.questlog_update.rollback.assert_called_once()
        self.assertEqual(q.launch_questlog.call_count, 2)

    def test_quit_received_during_crash_cleanup_does_not_restart_the_trial(self):
        def closing(*args, **kwargs):
            q.Tray.call_args.args[0].put("quit")
            self.signal_questlog(*args, **kwargs)

        q.signal_questlog.side_effect = closing
        self.age_at_exit = 1
        self.assertEqual(self.run_update_trial(), 0)
        q.questlog_update.rollback.assert_not_called()
        self.assertEqual(q.launch_questlog.call_count, 1)
