"""A Questlog that is half dead or does not end is seen and stopped (docs/ARCHITECTURE.md §6.16).

The scan reads a real child process under an app id no game has. Nothing here
signals a process: os.kill is replaced wherever the stopping code runs.
"""

import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from a2qlinux import launcher as q

APP = "999999001"      # not AION 2's, so the user's own Questlog is never found
CHILD = """
import ctypes, sys, threading, time
threading.Thread(target=time.sleep, args=(60,)).start()
print("ready", flush=True)
if "--dead" in sys.argv:
    ctypes.CDLL(None).pthread_exit(None)
time.sleep(60)
"""


class HalfDeadProcessTest(unittest.TestCase):
    def start(self, program, *args, bridge=True):
        env = dict(os.environ, SteamAppId=APP)
        env.pop("QUESTLOG_PROTON_BRIDGE", None)
        if bridge:
            env["QUESTLOG_PROTON_BRIDGE"] = "test"
        child = subprocess.Popen([f"Z:\\games\\{program}", "-c", CHILD, *args], executable=sys.executable,
                                 env=env, stdout=subprocess.PIPE)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        child.stdout.readline()
        if "--dead" in args:
            deadline = q.time.monotonic() + 5
            while "State:\tZ" not in q._read(f"/proc/{child.pid}/status"):
                self.assertLess(q.time.monotonic(), deadline, "the main thread did not end")
                q.time.sleep(0.01)
        return child.pid

    def scan(self, name):
        return q.game_processes(APP, [name])[name]

    def test_questlog_with_a_dead_main_thread_is_still_running(self):
        pid = self.start("Questlog.exe", "--dead")
        self.assertEqual(q._read(f"/proc/{pid}/cmdline"), "")
        self.assertEqual(self.scan("questlog.exe"), {pid})

    def test_it_is_recognised_as_started_by_a2qlinux(self):
        self.assertEqual(q.running_questlog_state({self.start("Questlog.exe", "--dead")}), "orphaned")
        self.assertEqual(q.running_questlog_state({self.start("Questlog.exe", "--dead", bridge=False)}), "outside")

    def test_its_kind_is_read_from_a_live_thread(self):
        main, helper = self.start("Questlog.exe", "--dead"), self.start("Questlog.exe", "--dead", "--type=renderer")
        with mock.patch.object(q, "APPID", APP):
            self.assertEqual({pid: kind for pid, kind, _ in q.questlog_process_states()}, {main: False, helper: True})

    def test_other_programs_keep_the_plain_rule(self):
        self.start("AION2.exe", "--dead")
        self.assertEqual(q.game_processes(APP, ["aion2.exe", "questlog.exe"]),
                         {"aion2.exe": set(), "questlog.exe": set()})

    def test_a_process_that_has_ended_is_not_running(self):
        child = subprocess.Popen(["Questlog.exe", "-c", ""], executable=sys.executable, env=dict(os.environ, SteamAppId=APP))
        self.addCleanup(child.wait)
        deadline = q.time.monotonic() + 5
        while "State:\tZ" not in q._read(f"/proc/{child.pid}/status"):
            self.assertLess(q.time.monotonic(), deadline)
            q.time.sleep(0.01)
        self.assertEqual(self.scan("questlog.exe"), set())


class StopTest(unittest.TestCase):
    """Stopping, on stand-in PIDs: `survives` says which signals each one ignores."""

    def setUp(self):
        self.now, self.logged, self.sent, self.survives = 0.0, [], [], {}
        clock = self.enterContext(mock.patch.object(q, "time"))
        clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = self.advance
        self.enterContext(mock.patch.object(q, "log", self.logged.append))
        self.enterContext(mock.patch.object(q.os, "kill", self.kill))
        self.enterContext(mock.patch.object(q, "game_processes", self.scan))
        self.helpers = set()
        self.enterContext(mock.patch.object(
            q, "questlog_process_states", lambda: [(pid, pid in self.helpers, 5) for pid in self.survives]))

    def advance(self, seconds):
        self.now += seconds

    def scan(self, appid, names):
        self.assertEqual((appid, names), (q.APPID, ["questlog.exe"]))
        return {"questlog.exe": set(self.survives)}

    def kill(self, pid, signum):
        self.sent.append((pid, signum))
        if signum not in self.survives[pid]:
            del self.survives[pid]

    def test_sigterm_is_enough(self):
        self.survives = {1: (), 2: ()}
        self.assertTrue(q.stop_questlog_processes())
        self.assertEqual(sorted(self.sent), [(1, signal.SIGTERM), (2, signal.SIGTERM)])

    def test_only_what_ignores_sigterm_is_killed(self):
        self.survives = {1: (), 2: (signal.SIGTERM,)}
        self.assertTrue(q.stop_questlog_processes())
        self.assertEqual(self.sent[2:], [(2, signal.SIGKILL)])
        self.assertGreaterEqual(self.now, q.HUNG_END_WAIT)

    def test_a_process_nothing_ends_is_reported_with_its_pid(self):
        self.survives = {77: (signal.SIGTERM, signal.SIGKILL)}
        self.assertFalse(q.stop_questlog_processes())
        self.assertIn("could not be stopped", self.logged[-1])
        self.assertIn("77", self.logged[-1])

    def test_quit_stops_a_questlog_that_ignores_everything_gentle(self):
        self.survives = {1: (signal.SIGTERM,)}
        q.wait_for_questlog_exit("test")
        self.assertEqual(self.survives, {})
        self.assertIn((1, signal.SIGKILL), self.sent)

    def test_helpers_left_after_a_crash_are_stopped(self):
        self.survives, self.helpers = {1: (), 2: ()}, {1, 2}
        q.end_leftover_helpers()
        self.assertEqual(self.survives, {})
        self.assertGreaterEqual(self.now, q.HUNG_END_WAIT)
        self.assertIn("left 2 of its helper processes", self.logged[0])

    def test_a_questlog_that_started_itself_again_is_left_alone(self):
        self.survives, self.helpers = {1: (), 2: ()}, {2}
        q.end_leftover_helpers()
        self.assertEqual(self.sent, [])

    def test_nothing_left_means_no_wait(self):
        q.end_leftover_helpers()
        self.assertEqual((self.now, self.sent, self.logged), (0.0, [], []))


class LauncherEndTest(unittest.TestCase):
    """The launcher's own main(), with everything that reaches Wine, the network or the desktop replaced."""

    def test_when_questlog_ends_by_itself_its_leftovers_are_cleared(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        executable = folder / "Questlog.exe"
        executable.touch()
        (folder / "proton-stream").mkdir()
        logged = []
        ended = mock.Mock(returncode=1)
        ended.poll.return_value = 1
        settings = q.config.load(folder / "no-config.toml")
        from a2qlinux import focus, pcap_bridge, proton, update
        for target, name, value in (
                (q.config, "load", lambda: settings),
                (q, "log", logged.append), (q, "session_lock", mock.Mock()), (q, "LOG_FILE", mock.Mock()),
                (q.signal, "signal", mock.Mock()), (proton, "Wine", mock.Mock()),
                (q.os, "geteuid", lambda: 1000),      # CI runs as root, which the launcher refuses
                (q, "game_prefix", lambda _: folder), (q, "running_game_proton", lambda _: None),
                (q, "system_dumpcap", mock.Mock()), (pcap_bridge, "BridgeServer", mock.Mock()),
                (focus, "FocusFollower", mock.Mock()), (q, "Captures", mock.Mock()), (q, "Tray", mock.Mock()),
                (q, "game_processes", lambda _, names: {name: set() for name in names}),
                (q, "install_bridge_dll", mock.Mock()), (q, "install_focus_dll", mock.Mock()),
                (q, "start_questlog_log", mock.Mock()), (q, "require_session_sees", mock.Mock()),
                (q, "hide_questlog_tray_icon", mock.Mock()), (q, "launch_questlog", lambda *_, **__: ended),
                (update, "disable_builtin_updater", mock.Mock()), (update, "installed_version", lambda _: "1")):
            self.enterContext(mock.patch.object(target, name, value))
        cleared = self.enterContext(mock.patch.object(q, "end_leftover_helpers"))
        self.assertEqual(q.main(["--exe", str(executable), "--no-auto-update"]), 0)
        cleared.assert_called_once_with()
        self.assertTrue(any("Questlog has exited (code 1)" in line for line in logged), logged)


if __name__ == "__main__":
    unittest.main()
