"""A dead Chromium leader can leave a mapped X window and a blocked Wine start.exe."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from a2qlinux import launcher as q
from tests.test_questlog_recovery import QuestlogRecoveryFixture


class StrandedProcessTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prefix = root / "pfx"
        self.prefix.mkdir()
        self.session = q.QuestlogSession(q.proton.Wine(self.prefix, []), root)
        self.session.claim("test-bridge")
        self.exe = root / "Questlog.exe"
        self.marker = root / "questlog-1-2.exit"
        self.marker.touch()
        self.env = (f"WINEPREFIX={self.prefix}\0QUESTLOG_PROTON_BRIDGE=test-bridge\0"
                    f"A2QLINUX_QUESTLOG_EXIT={self.marker}\0")
        status = f"Uid:\t{os.getuid()}\n"
        self.files = {
            "/proc/101/status": status + "State:\tZ (zombie)\nThreads:\t59\n",
            "/proc/101/task/104/status": status + "State:\tS (sleeping)\nTgid:\t101\n",
            "/proc/101/task/104/cmdline": "Z:\\Games\\Questlog.exe\0",
            "/proc/101/task/104/environ": self.env,
            "/proc/201/status": status + "State:\tS (sleeping)\n",
            "/proc/201/cmdline": f"python3\0/proton/proton\0runinprefix\0{self.exe}\0--no-sandbox\0",
            "/proc/201/environ": self.env,
            "/proc/201/task/201/children": "202 ",
            "/proc/202/status": status + "State:\tS (sleeping)\nPPid:\t201\n",
            "/proc/202/cmdline": f"start.exe\0/exec\0{self.exe}\0",
            "/proc/202/environ": self.env,
        }
        self.enterContext(mock.patch.object(q, "_read", side_effect=lambda path, *a: self.files.get(str(path), "")))
        self.enterContext(mock.patch.object(q, "os", wraps=os))
        q.os.scandir.return_value = [Path(str(pid)) for pid in (101, 201, 202)]
        q.os.listdir.return_value = ["101", "104"]
        q.os.pidfd_open.return_value = 55
        q.os.close = mock.Mock()
        self.send = self.enterContext(mock.patch.object(q.signal, "pidfd_send_signal"))
        self.enterContext(mock.patch.object(q, "log"))

    def test_dead_leader_is_signalled_through_its_group_only_after_worker_verification(self):
        self.assertEqual(self.session.pids(), {101})
        self.assertTrue(self.session.owns(101))
        self.assertFalse(q.questlog_main(101))
        q.signal_questlog({101}, q.signal.SIGTERM, self.session)
        q.os.pidfd_open.assert_called_once_with(101)
        self.send.assert_called_once_with(55, q.signal.SIGTERM)

    def test_main_dying_during_failed_end_session_still_counts_as_a_crash(self):
        with mock.patch.object(q, "run_ctl", return_value=1), mock.patch.object(q, "wait_for_questlog_exit") as wait:
            self.assertFalse(q.close_questlog(self.session, self.session.log_path, {101}))
            wait.assert_not_called()

    def test_foreign_worker_blocks_recovery_without_signalling_it(self):
        self.files["/proc/101/task/104/environ"] = self.env.replace("test-bridge", "foreign")
        with self.assertRaises(RuntimeError):
            self.session.require_owned(self.session.pids())
        q.signal_questlog({101}, q.signal.SIGTERM, self.session)
        self.send.assert_not_called()

    def test_worker_losing_ownership_after_the_first_scan_is_not_signalled(self):
        def replace(pid):
            self.files["/proc/101/task/104/environ"] = self.env.replace("test-bridge", "foreign")
            return 55

        pids = self.session.require_owned(self.session.pids())
        q.os.pidfd_open.side_effect = replace
        q.signal_questlog(pids, q.signal.SIGTERM, self.session)
        self.send.assert_not_called()

    def test_no_live_worker_or_unrelated_program_is_ignored(self):
        self.files["/proc/101/task/104/cmdline"] = "AION2.exe\0"
        self.assertFalse(self.session.pids())
        self.files.pop("/proc/101/task/104/cmdline")
        self.assertFalse(self.session.pids())

    def release(self):
        self.files.pop("/proc/101/task/104/cmdline", None)
        launch = mock.Mock(executable=self.exe, exit_file=self.marker)
        launch.wait.side_effect = [q.subprocess.TimeoutExpired("Questlog", 5), 241]
        q.finish_previous_launch(launch, self.session)

    def test_only_the_finished_invocations_stuck_start_process_is_released(self):
        self.release()
        q.os.pidfd_open.assert_called_once_with(202)
        self.send.assert_called_once_with(55, q.signal.SIGTERM)

    def test_mismatched_program_parent_marker_or_owner_prevent_release(self):
        for path, before, after in [
            ("201/cmdline", "runinprefix", "run"), ("201/environ", "test-bridge", "other"),
            ("202/cmdline", "Questlog.exe", "AION2.exe"), ("202/status", "201", "999"),
            ("202/environ", "test-bridge", "other"), ("202/environ", "1-2.exit", "1-3.exit"),
            ("202/environ", str(self.prefix), "/other/pfx"),
        ]:
            key = "/proc/" + path
            with self.subTest(path=path, before=before), mock.patch.dict(
                    self.files, {key: self.files[key].replace(before, after)}):
                self.release()
                self.send.assert_not_called()

    def test_waiter_is_preserved_if_a_process_or_exit_code_appears(self):
        launch = mock.Mock(executable=self.exe, exit_file=self.marker)
        q.release_questlog_start(launch, self.session)
        self.send.assert_not_called()
        self.files.pop("/proc/101/task/104/cmdline")
        self.marker.write_text("0\n")
        q.release_questlog_start(launch, self.session)
        self.send.assert_not_called()

    def test_a_slow_open_must_be_allowed_to_start(self):
        self.files.pop("/proc/101/task/104/cmdline")
        launch = mock.Mock(executable=self.exe, exit_file=self.marker)
        launch.wait.side_effect = [q.subprocess.TimeoutExpired("Questlog", 5), 0]
        q.wait_for_invocation(launch, self.session)
        self.send.assert_not_called()


class StrandedExitTest(QuestlogRecoveryFixture):
    def check_exit(self, request):
        self.now = 0
        q.time.monotonic.side_effect = lambda: self.now

        def advance(seconds):
            self.now += seconds
            self.assertLess(self.now, 40, "launcher never recovered from the missing exit marker")

        def crash():
            self.alive.remove(self.MAIN)
            self.first.poll.side_effect = None
            if request:
                q.Tray.call_args.args[0].put(request)

        def wait(timeout):
            self.assertFalse(self.alive)
            self.first.returncode = self.first.poll.return_value = 241
            return 241

        def poll():
            # The normal startup check sees both PIDs first.
            if self.now >= 0.5:
                crash()

        q.time.sleep.side_effect = advance
        self.first.wait.side_effect = wait
        self.first.poll.side_effect = poll
        self.assertEqual(q.main(), 0 if request else 1)
        self.assertFalse(self.alive)
        self.assertEqual(q.launch_questlog.call_count, 2 if request == "restart" else 1)

    def test_quit_when_only_renderers_remain_and_proton_never_reports_exit(self):
        self.check_exit("quit")

    def test_restart_when_only_renderers_remain_and_proton_never_reports_exit(self):
        self.check_exit("restart")

    def test_a_crash_without_a_tray_action_is_detected_before_the_marker(self):
        def status(path, *args):
            if path == f"/proc/{self.MAIN}/status" and self.MAIN not in self.alive:
                return "State:\tZ (zombie)\nThreads:\t59\n"
            return self.read_proc(path, *args)

        with mock.patch.object(q, "_read", side_effect=status):
            self.check_exit(None)
        q.notify.assert_called()
