"""Questlog recovery must never cross Wine prefixes or launcher sessions."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from a2qlinux import launcher as q


class OwnershipTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prefix = self.home / "pfx"
        self.prefix.mkdir()
        self.alias = self.home / "link"
        self.alias.symlink_to(self.prefix)
        self.wine = mock.Mock(prefix=self.prefix)
        self.session = q.QuestlogSession(self.wine, self.home)
        self.bridge = "127.0.0.1:1234:one"
        self.session.claim(self.bridge)

    def test_pending_proton_blocks_only_its_own_executable(self):
        exe = self.home / "Questlog.exe"
        proc = {"status": f"Uid:\t{os.getuid()}\n", "environ": f"WINEPREFIX={self.prefix}\0",
                "cmdline": f"python3\0/steam/proton\0runinprefix\0{exe}\0"}
        with mock.patch.object(q.os, "scandir", return_value=[Path("123")]), \
                mock.patch.object(q, "_read", side_effect=lambda path, *a: proc[Path(path).name]):
            self.assertTrue(self.session.previous_proton_running(exe))
            proc["cmdline"] = "pressure-vessel\0" + proc["cmdline"]
            self.assertTrue(self.session.previous_proton_running(exe))
            self.assertFalse(self.session.previous_proton_running(self.home / "other.exe"))

    def test_another_folder_cannot_launch_over_an_unfinished_command_or_close_it(self):
        directory = self.home / "other"
        directory.mkdir()
        other = q.QuestlogSession(self.wine, directory)
        marker = self.home / "proton-stream" / "questlog-1-2.exit"
        marker.parent.mkdir()
        marker.touch()
        files = {
            "cmdline": f"/bin/sh\0-c\0run\0{marker}\0/steam/proton\0runinprefix\0{self.home}/Questlog.exe\0",
            "status": f"Uid:\t{os.getuid()}\nState:\tS\n",
            "environ": f"WINEPREFIX={self.alias}\0QUESTLOG_PROTON_BRIDGE={self.bridge}\0",
        }
        def pending():
            return other.previous_proton_running(directory / "Questlog.exe")
        with mock.patch.object(q.os, "scandir", return_value=[Path("123")]), \
                mock.patch.object(q, "_read", side_effect=lambda path, *a: files[Path(path).name]):
            self.assertTrue(pending())
            other.claim("another-bridge")
            self.assertTrue(pending())
            self.assertFalse(other.owns(123))
            files["environ"] = f"WINEPREFIX={directory}\0"
            self.assertFalse(pending())
            files["environ"] = f"WINEPREFIX={self.prefix}\0"
            marker.write_text("0\n")
            self.assertFalse(pending())
            marker.unlink()
            self.assertFalse(pending())

    def test_prefix_lock_excludes_other_installations_and_releases(self):
        fd = q.prefix_lock(self.alias)
        try:
            with self.assertRaises(RuntimeError):
                q.prefix_lock(self.prefix)
        finally:
            os.close(fd)
        os.close(q.prefix_lock(self.prefix))
        self.assertFalse(list(self.prefix.iterdir()))

    def test_only_the_previous_bridge_and_prefix_can_be_recovered(self):
        path = self.home / ".bridge-id"
        self.assertNotIn(self.bridge, path.read_text())
        env = f"QUESTLOG_PROTON_BRIDGE={self.bridge}\0WINEPREFIX={self.alias}/\0"
        with mock.patch.object(q, "_read", return_value=env) as read:
            self.assertTrue(q.QuestlogSession(self.wine, self.home).owns(123))
            self.assertFalse(q.QuestlogSession(self.wine, self.prefix).owns(123))
            path.write_text("invalid")
            self.assertFalse(q.QuestlogSession(self.wine, self.home).owns(123))
            self.assertTrue(self.session.owns(123))
            read.return_value = env.replace("one", "two")
            self.assertFalse(self.session.owns(123))
            read.return_value = env.replace(str(self.alias), str(self.home))
            self.assertFalse(self.session.owns(123))
            read.return_value = env.split("WINEPREFIX")[0] + f"SteamAppId={q.APPID}\0"
            self.assertFalse(self.session.owns(123))
            read.return_value += f"STEAM_COMPAT_DATA_PATH={self.home}\0"
            self.assertTrue(self.session.owns(123))

    def test_wine_only_copy_in_this_prefix_blocks_cleanup(self):
        with mock.patch.object(q, "APPID", 999999901):
            child = q.subprocess.Popen(["Questlog.exe", "30"], executable="/usr/bin/sleep",
                                       env={"WINEPREFIX": str(self.alias)})
            try:
                self.assertIn(child.pid, self.session.pids())
                with self.assertRaises(RuntimeError):
                    q.run_ctl(self.session, "end-session", self.home / "log")
                self.wine.command.assert_not_called()
            finally:
                child.kill()
                child.wait()

    def simulate_surviving_renderer(self, main_env=None):
        processes = {
            "101": {"cmdline": "Questlog.exe\0--type=renderer\0",
                    "environ": f"WINEPREFIX={self.prefix}\0QUESTLOG_PROTON_BRIDGE={self.bridge}\0"}
        }
        if main_env is not None:
            processes["102"] = {"cmdline": "Questlog.exe\0", "environ": main_env}
        for files in processes.values():
            files["status"] = f"Uid:\t{os.getuid()}\nState:\tS\nThreads:\t12\n"

        def read(path, limit=262144):
            path = Path(path)
            return processes[path.parent.name][path.name]

        self.enterContext(mock.patch.object(q.os, "scandir", return_value=[Path(pid) for pid in processes]))
        self.enterContext(mock.patch.object(q, "_read", side_effect=read))
        self.enterContext(mock.patch.object(q, "log"))
        self.enterContext(mock.patch.object(q.subprocess, "run", return_value=mock.Mock(stdout=b"ok", returncode=0)))

    def test_unreadable_main_environment_blocks_end_session_even_with_our_renderer(self):
        self.simulate_surviving_renderer(main_env="")
        with self.assertRaises(RuntimeError):
            q.run_ctl(self.session, "end-session", self.home / "log")
        self.wine.command.assert_not_called()

    def test_unknown_main_prefix_blocks_end_session_even_with_our_renderer(self):
        self.simulate_surviving_renderer(main_env=f"QUESTLOG_PROTON_BRIDGE={self.bridge}\0")
        with self.assertRaises(RuntimeError):
            q.run_ctl(self.session, "end-session", self.home / "log")
        self.wine.command.assert_not_called()

    def test_our_renderer_alone_cannot_authorise_end_session(self):
        self.simulate_surviving_renderer()
        self.assertEqual(self.session.pids(), {101})
        self.assertTrue(self.session.owns(101))
        q.run_ctl(self.session, "end-session", self.home / "log")
        self.wine.command.assert_not_called()

    def test_owner_is_checked_again_after_wait_before_kill(self):
        with mock.patch.object(self.session, "pids", return_value={123}), \
                mock.patch.object(self.session, "owns", side_effect=[True, False]), \
                mock.patch.object(q, "signal_questlog") as stop:
            with self.assertRaises(RuntimeError):
                q.stop_remaining_questlog({123}, self.session)
            stop.assert_called_once_with({123}, q.signal.SIGTERM, self.session)

    def test_cutoff_precedes_the_pid_scan_for_all_native_window_commands(self):
        order = []
        def clock():
            order.append("cutoff")
            return 100
        def pids():
            order.append("scan")
            return {123}
        with mock.patch.object(q.time, "time_ns", side_effect=clock), \
                mock.patch.object(self.session, "pids", side_effect=pids), \
                mock.patch.object(q, "_read", return_value="Questlog.exe\0"), \
                mock.patch.object(self.session, "owns", return_value=True), mock.patch.object(q, "log"), \
                mock.patch.object(q.subprocess, "run", return_value=mock.Mock(stdout=b"ok", returncode=0)):
            for command in ("end-session", "close-window", "show-tray", "hide-tray", "window-margin"):
                order.clear()
                q.run_ctl(self.session, command, self.home / "log")
                self.assertEqual(order, ["cutoff", "scan"])
                self.wine.command.assert_called_with(q.CTL, command, f"--before={q.UNIX_EPOCH_FILETIME + 1}")

    def test_an_original_main_lost_during_the_ownership_scan_cannot_be_substituted(self):
        with mock.patch.object(self.session, "pids", return_value={101, 103}), \
                mock.patch.object(self.session, "require_owned", return_value={103}), \
                mock.patch.object(q, "questlog_main", return_value=True), \
                mock.patch.object(q.subprocess, "run", return_value=mock.Mock(stdout=b"OK", returncode=0)) as run:
            q.run_ctl(self.session, "end-session", self.home / "log", expected={101})
            run.assert_not_called()
