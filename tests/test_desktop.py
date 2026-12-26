import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from a2qlinux import config, desktop as d


class LauncherPidTest(unittest.TestCase):
    """The desktop entry signals only a process that really is the launcher."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved_lock = d.LOCK
        d.LOCK = Path(self.tmp.name) / ".lock"

    def tearDown(self):
        d.LOCK = self.saved_lock
        self.tmp.cleanup()

    def test_pid_of_a_running_launcher(self):
        launcher = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "-m", "a2qlinux.launcher"])
        try:
            # Until the child has exec'd, its /proc cmdline is still this runner's.
            deadline = time.monotonic() + 2
            while (b"a2qlinux.launcher" not in Path(f"/proc/{launcher.pid}/cmdline").read_bytes()
                   and time.monotonic() < deadline):
                time.sleep(0.01)
            d.LOCK.write_text(f"{launcher.pid}\n")
            self.assertEqual(d.launcher_pid(), launcher.pid)
        finally:
            launcher.kill()
            launcher.wait()

    def test_pid_of_a_launcher_started_as_a2qlinux_run(self):
        script = Path(self.tmp.name) / "bin" / "a2qlinux-run"
        script.parent.mkdir()
        script.write_text("import time\ntime.sleep(30)\n")
        launcher = subprocess.Popen([sys.executable, str(script)])
        try:
            deadline = time.monotonic() + 2
            while (b"a2qlinux-run" not in Path(f"/proc/{launcher.pid}/cmdline").read_bytes()
                   and time.monotonic() < deadline):
                time.sleep(0.01)
            d.LOCK.write_text(f"{launcher.pid}\n")
            self.assertEqual(d.launcher_pid(), launcher.pid)
        finally:
            launcher.kill()
            launcher.wait()

    def test_pid_of_another_program_is_refused(self):
        d.LOCK.write_text(f"{os.getpid()}\n")       # this test runner, not the launcher
        self.assertIsNone(d.launcher_pid())

    def test_empty_or_missing_lock_gives_none(self):
        self.assertIsNone(d.launcher_pid())
        d.LOCK.write_text("")                        # what launchers before the PID was written leave
        self.assertIsNone(d.launcher_pid())


class TerminalTest(unittest.TestCase):
    """The status window opens in the first terminal found, with that terminal's own option."""

    def which(self, *installed):
        return lambda name: f"/usr/bin/{name}" if name in installed else None

    def test_konsole_first_when_several_are_installed(self):
        command = d.terminal_command(["bash", "-c", "x"], self.which("xterm", "gnome-terminal", "konsole"))
        self.assertEqual(command, ["/usr/bin/konsole", "-e", "bash", "-c", "x"])

    def test_each_terminal_gets_its_own_option(self):
        for name, option in d.TERMINALS:
            with self.subTest(name):
                self.assertEqual(d.terminal_command(["prog", "arg"], self.which(name)),
                                 [f"/usr/bin/{name}", *option, "prog", "arg"])

    def test_gnome_terminal_and_ptyxis_take_the_program_after_a_double_dash(self):
        self.assertEqual(d.terminal_command(["prog"], self.which("ptyxis"))[1:], ["--", "prog"])
        self.assertEqual(d.terminal_command(["prog"], self.which("gnome-terminal"))[1:], ["--", "prog"])

    def test_none_without_a_terminal(self):
        self.assertIsNone(d.terminal_command(["prog"], self.which()))


class DesktopStartTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = root / "config.toml"
        load = config.load
        self.enterContext(patch.object(config, "load", lambda: load(self.settings)))
        self.enterContext(patch.object(d, "LOCK", root / ".lock"))
        self.enterContext(patch.object(sys, "argv", ["a2qlinux"]))
        self.enterContext(patch.dict(os.environ, PATH=str(root)))  # no terminal installed
        self.refresh = self.enterContext(patch("a2qlinux.setup_desktop.refresh_entries"))
        self.execute = self.enterContext(patch.object(os, "execv"))
        self.notify = self.enterContext(patch.object(d, "notify"))

    def test_without_a_terminal_the_user_is_told_which_to_install_by_default(self):
        with patch.object(sys, "stderr"):
            self.assertEqual(d.main(), 1)
        self.execute.assert_not_called()
        message, = self.notify.call_args.args
        self.assertIn("konsole", message)
        self.assertIn("xterm", message)

    def test_menu_starts_the_launcher_directly_when_the_terminal_is_disabled(self):
        self.settings.write_text("show_terminal = false\n")
        d.main()
        self.execute.assert_called_once_with(sys.executable, [sys.executable, "-m", "a2qlinux.launcher"])

    def test_steam_keeps_launcher_options_but_consumes_for_game(self):
        self.settings.write_text("show_terminal = false\n")
        options = ["--close-with-game", "--game-proton=/opt/Proton%20Experimental"]
        sys.argv.extend(["--for-game", *options])
        d.main()
        self.execute.assert_called_once_with(sys.executable, [sys.executable, "-m", "a2qlinux.launcher", *options])

    def test_an_existing_launcher_still_receives_the_menu_or_steam_signal(self):
        self.settings.write_text("show_terminal = false\n")
        for options, expected in (([], signal.SIGUSR1), (["--for-game"], signal.SIGUSR2)):
            with (self.subTest(options=options),
                  patch.object(d, "launcher_running", return_value=True),
                  patch.object(d, "launcher_pid", return_value=1234),
                  patch.object(d, "HANDOVER_WAIT", 0),
                  patch.object(os, "kill") as send):
                sys.argv[1:] = options
                self.assertEqual(d.main(), 0)
                send.assert_called_once_with(1234, expected)
                self.execute.assert_not_called()

    def test_diagnose_stays_read_only_when_the_terminal_is_disabled(self):
        self.settings.write_text("show_terminal = false\n")
        sys.argv.append("--diagnose")
        with patch("a2qlinux.diagnose.main", return_value=0) as diagnose:
            self.assertEqual(d.main(), 0)
            diagnose.assert_called_once_with(["--diagnose"])
        self.refresh.assert_not_called()
        self.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
