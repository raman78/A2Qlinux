"""Launcher decisions when two Steam installations have the same game's app ID."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from a2qlinux import launcher as q


class PrefixScopeTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ours = root / "A" / str(q.APPID) / "pfx"
        self.other = root / "B" / str(q.APPID) / "pfx"
        for prefix in (self.ours, self.other):
            prefix.mkdir(parents=True)

        # Model only our stand-ins. Neither scanning /proc nor signalling real
        # processes is safe in a test that uses the actual game ID.
        self.session = q.QuestlogSession(q.proton.Wine(self.ours, []), self.ours.parent)
        self.files = {}
        self.enterContext(mock.patch.object(q, "_read", side_effect=self.read))
        self.enterContext(mock.patch.object(q, "os", wraps=os))
        q.os.scandir.side_effect = lambda _: [Path(pid) for pid in self.files]
        q.os.pidfd_open.return_value = 47
        q.os.close = mock.Mock()
        self.enterContext(mock.patch.object(q, "log"))
        self.enterContext(mock.patch.object(q, "STEAM_HELPER_WAIT", 0))
        self.send = self.enterContext(mock.patch.object(q.signal, "pidfd_send_signal"))

    def read(self, path, limit=262144):
        path = Path(path)
        return self.files[path.parent.name][path.name]

    def process(self, pid, args, **env):
        self.files[str(pid)] = {
            "cmdline": "\0".join(args) + "\0",
            "status": f"Uid:\t{os.getuid()}\nState:\tS\n",
            "environ": "".join(f"{key}={value}\0" for key, value in env.items()),
        }

    def test_only_steam_in_the_selected_prefix_may_request_a_shutdown(self):
        self.process(101, ["python3", "/B/proton", "waitforexitandrun", "/B/AION2.exe"],
                     STEAM_COMPAT_DATA_PATH=self.other.parent, SteamAppId=q.APPID)
        self.assertFalse(q.steam_launch_pending(q.APPID, self.ours))
        self.assertIsNone(q.running_game_proton(q.APPID, self.ours))
        self.process(102, ["python3", "/A/proton", "waitforexitandrun", "/A/AION2.exe"],
                     STEAM_COMPAT_DATA_PATH=self.ours.parent)
        self.process(103, ["AION2.exe"], WINEPREFIX=self.other, SteamAppId=q.APPID)
        self.assertTrue(q.steam_launch_pending(q.APPID, self.ours))
        self.assertEqual(q.running_game_proton(q.APPID, self.ours), Path("/A"))
        self.process(104, ["AION2.exe"], WINEPREFIX=self.ours)
        self.assertFalse(q.steam_launch_pending(q.APPID, self.ours))

    def test_proton_uses_compatdata_even_if_it_inherited_a_wine_prefix(self):
        self.process(101, ["python3", "/B/proton", "waitforexitandrun", "/B/AION2.exe"],
                     STEAM_COMPAT_DATA_PATH=self.other.parent, WINEPREFIX=self.ours)
        self.assertFalse(q.steam_launch_pending(q.APPID, self.ours))

    def test_only_the_expected_steam_app_and_executable_can_request_a_shutdown(self):
        self.process(101, ["python3", "/A/proton", "waitforexitandrun", "/A/AION2.exe"],
                     STEAM_COMPAT_DATA_PATH=self.ours.parent, SteamAppId="999999901")
        self.process(102, ["python3", "/A/proton", "waitforexitandrun", "/A/FakeAION2.exe"],
                     STEAM_COMPAT_DATA_PATH=self.ours.parent)
        self.assertFalse(q.steam_launch_pending(q.APPID, self.ours))

    def test_wait_cancels_when_only_another_installation_has_started(self):
        self.process(101, ["AION2.exe"], WINEPREFIX=self.other, SteamAppId=q.APPID)
        with mock.patch.object(q, "time") as clock:
            clock.monotonic.side_effect = [0, 10]
            q.wait_for_game_or_cancel(q.APPID, self.ours)
            clock.sleep.assert_called_once_with(0.5)

    def test_same_app_in_another_prefix_cannot_delay_release(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.other, SteamAppId=q.APPID)
        with mock.patch.object(q, "wine_session_running", return_value=False) as running:
            self.assertTrue(q.release_steam_after_questlog(self.session))
            running.assert_not_called()
        self.send.assert_not_called()

    def test_only_a_verified_steam_helper_counts_for_release(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId=q.APPID)
        self.process(102, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId="999999901")
        self.process(103, ["steam.exe"], SteamAppId=q.APPID)
        self.process(104, ["steam.exe"], WINEPREFIX=self.other, SteamAppId=q.APPID)
        self.process(105, ["steam.exe"], STEAM_COMPAT_DATA_PATH=self.ours.parent, SteamAppId="999999901")
        self.process(106, ["steam.exe"], STEAM_COMPAT_DATA_PATH=self.other.parent, WINEPREFIX=self.ours)
        self.assertEqual(q.game_processes(q.APPID, ["steam.exe"], self.ours)["steam.exe"], {101})

    def test_game_with_no_app_id_or_no_readable_environment_vetoes_signal(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId=q.APPID)
        for env in ({"WINEPREFIX": self.ours}, {}, {"SteamAppId": "999999901"},
                    {"WINEPREFIX": self.other, "STEAM_COMPAT_DATA_PATH": self.ours.parent},
                    {"WINEPREFIX": self.ours.parent / "missing"}):
            with self.subTest(env=env):
                self.send.reset_mock()
                self.process(102, ["AION2.exe"], **env)
                q.end_game_steam_helper("after session end", {101}, self.session)
                self.send.assert_not_called()

    def test_game_appearing_while_helper_is_being_pinned_vetoes_signal(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId=q.APPID)

        def pin(pid):
            self.process(102, ["AION2.exe"])
            self.files["102"]["status"] = ""
            return 47

        q.os.pidfd_open.side_effect = pin
        q.end_game_steam_helper("after session end", {101}, self.session)
        q.os.pidfd_open.assert_called_once_with(101)
        self.send.assert_not_called()

    def test_game_in_another_prefix_does_not_prevent_releasing_this_one(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId=q.APPID)
        self.process(102, ["AION2.exe"], WINEPREFIX=self.other, SteamAppId=q.APPID)
        q.end_game_steam_helper("after session end", {101}, self.session)
        self.send.assert_called_once_with(47, q.signal.SIGTERM)

    def test_game_prefix_keeps_steams_link_to_the_actual_wine_directory(self):
        relocated = self.ours.parents[1] / "relocated"
        self.ours.rename(relocated)
        self.ours.symlink_to(relocated)
        self.process(102, ["AION2.exe"], WINEPREFIX=relocated, STEAM_COMPAT_DATA_PATH=self.ours.parent)
        self.assertEqual(q.game_prefix(q.APPID), self.ours)

    def test_running_game_cannot_select_two_different_prefixes(self):
        self.process(102, ["AION2.exe"], WINEPREFIX=self.other, STEAM_COMPAT_DATA_PATH=self.ours.parent)
        with self.assertRaises(RuntimeError):
            q.game_prefix(q.APPID)

    def test_no_helper_signal_without_a_verified_prefix(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId=q.APPID)
        q.end_game_steam_helper("after session end", {101}, None)
        self.send.assert_not_called()

    def test_inherited_prefix_cannot_hide_a_pending_questlog_command(self):
        self.process(101, ["python3", "/game/proton", "runinprefix", "/B/Questlog.exe"],
                     STEAM_COMPAT_DATA_PATH=self.ours.parent, WINEPREFIX=self.other)
        session = q.QuestlogSession(mock.Mock(prefix=self.ours), self.ours.parent)
        with self.assertRaises(RuntimeError):
            session.require_idle(Path("/A/Questlog.exe"))

    def test_same_path_replaced_after_helper_selection_blocks_signal(self):
        self.process(101, ["steam.exe"], WINEPREFIX=self.ours, SteamAppId=q.APPID)

        def replace(pid):
            self.ours.rename(self.ours.with_name("old"))
            self.ours.mkdir()
            return 47

        q.os.pidfd_open.side_effect = replace
        q.end_game_steam_helper("after session end", {101}, self.session)
        self.send.assert_not_called()

    def test_following_a_moved_prefix_cannot_authorize_its_replacement(self):
        relocated = self.ours.with_name("relocated")
        self.ours.rename(relocated)
        self.ours.symlink_to(relocated)
        session = q.QuestlogSession(q.proton.Wine(self.ours, []), self.ours.parent)
        self.process(101, ["steam.exe"], WINEPREFIX=relocated, SteamAppId=q.APPID)
        destination = self.ours.with_name("moved")
        relocated.rename(destination)
        relocated.mkdir()
        self.ours.unlink()
        self.ours.symlink_to(destination)
        q.end_game_steam_helper("after session end", {101}, session)
        self.send.assert_not_called()
