import tempfile
import unittest
from pathlib import Path

from a2qlinux import proton

CUSTOM = '''"compatibilitytools"
{
  "compat_tools"
  {
    "%s"
    {
      "install_path" "%s"
      "display_name" "shown in Steam, not used by protontricks"
      "from_oslist"  "windows"
      "to_oslist"    "linux"
    }
  }
}
'''

MANIFEST = '''"AppState"
{
	"appid"		"%s"
	"name"		"%s"
	"installdir"		"%s"
}
'''


class ProtonTest(unittest.TestCase):
    """Proton folders laid out as Steam and the Proton packages lay them out, in a temp directory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tools = self.root / "compatibilitytools.d"
        self.common = self.root / "library" / "steamapps" / "common"
        self.common.mkdir(parents=True)
        self.compat = self.root / "library" / "steamapps" / "compatdata" / "3393110"
        (self.compat / "pfx").mkdir(parents=True)
        proton._told[0] = None              # what the process logged last; each test starts with nothing

    def tearDown(self):
        self.tmp.cleanup()

    def custom(self, folder, key, install_path="."):
        (self.tools / folder).mkdir(parents=True)
        (self.tools / folder / "compatibilitytool.vdf").write_text(CUSTOM % (key, install_path))
        return self.tools / folder

    def valve(self, appid, name, installdir):
        (self.common / installdir).mkdir()
        (self.common.parent / f"appmanifest_{appid}.acf").write_text(MANIFEST % (appid, name, installdir))
        return self.common / installdir

    def last_ran(self, folder):
        (self.compat / "config_info").write_text(f"11.0-100\n{folder}/files/share/fonts/\n{folder}/files/lib/\n")

    # Names, as protontricks gives them (the values it lists as valid for PROTON_VERSION, 17 December 2026).

    def test_a_custom_tool_is_named_by_its_key_not_its_folder(self):
        self.assertEqual(proton.tool_name(self.custom("UMU-Proton-10.0-4", "UMU-Proton-10.0-4-proton")),
                         "UMU-Proton-10.0-4-proton")
        self.assertEqual(proton.tool_name(self.custom("proton-cachyos-slr", "proton-cachyos-slr")),
                         "proton-cachyos-slr")

    def test_the_key_keeps_its_case(self):
        self.assertEqual(proton.tool_name(self.custom("ge", "GE-Proton11-6-x86_64")), "GE-Proton11-6-x86_64")

    def test_a_manifest_beside_the_folder_that_points_into_it(self):
        self.tools.mkdir()
        (self.tools / "Proton-Tkg").mkdir()
        (self.tools / "tkg.vdf").write_text(CUSTOM % ("proton_tkg_11", "Proton-Tkg"))
        self.assertEqual(proton.tool_name(self.tools / "Proton-Tkg"), "proton_tkg_11")

    def test_only_the_manifest_that_points_into_the_folder_counts(self):
        self.tools.mkdir()
        (self.tools / "Other").mkdir()
        (self.tools / "Mine").mkdir()
        (self.tools / "aaa.vdf").write_text(CUSTOM % ("other_tool", "Other"))     # read first, not ours
        (self.tools / "zzz.vdf").write_text(CUSTOM % ("mine_tool", "Mine"))
        self.assertEqual(proton.tool_name(self.tools / "Mine"), "mine_tool")

    def test_of_two_entries_the_first_is_the_name_as_in_protontricks(self):
        (self.tools / "two").mkdir(parents=True)
        (self.tools / "two" / "compatibilitytool.vdf").write_text(
            '"compatibilitytools" { "compat_tools" { "first_tool" { "install_path" "." } '
            '"second_tool" { "install_path" "." } } }')
        self.assertEqual(proton.tool_name(self.tools / "two"), "first_tool")

    def test_a_steam_proton_is_named_by_its_manifest_not_its_folder(self):
        self.assertEqual(proton.tool_name(self.valve(1493710, "Proton Experimental", "Proton - Experimental")),
                         "Proton Experimental")
        self.assertEqual(proton.tool_name(self.valve(2348590, "Proton 9.0", "Proton 9.0 (Beta)")), "Proton 9.0")

    def test_a_folder_protontricks_would_not_list_has_no_name(self):
        (self.tools / "empty").mkdir(parents=True)
        self.assertIsNone(proton.tool_name(self.tools / "empty"))
        self.assertIsNone(proton.tool_name(self.root / "gone"))
        self.assertIsNone(proton.tool_name(self.common / "Proton 8.0"))       # no manifest for it

    # Where the folder comes from.

    def test_the_folder_in_the_game_command(self):
        command = ["/steam/SteamLinuxRuntime_4/_v2-entry-point", "--verb=waitforexitandrun", "--",
                   "/usr/share/steam/compatibilitytools.d/proton-cachyos-slr/proton", "waitforexitandrun",
                   "/games/AION2/AION2.exe", "-steam"]
        self.assertEqual(proton.folder_from_command(command),
                         Path("/usr/share/steam/compatibilitytools.d/proton-cachyos-slr"))
        self.assertIsNone(proton.folder_from_command(["/games/AION2/AION2.exe", "proton"]))

    def test_the_folder_reaches_the_launcher_without_spaces_and_unchanged(self):
        folder = Path("/home/u/.steam/steam/steamapps/common/Proton - Experimental")
        option = proton.game_proton_option(folder)
        self.assertNotIn(" ", option)
        self.assertEqual(proton.game_proton_folder(option.split("=", 1)[1]), folder)
        odd = Path("/games/Proton 9.0 (Beta)/100% sure")
        self.assertEqual(proton.game_proton_folder(proton.game_proton_option(odd).split("=", 1)[1]), odd)

    def test_config_info_seen_from_inside_the_runtime_container(self):
        (self.compat / "config_info").write_text(
            "CachyOS-11.0-100\n/run/host/usr/share/steam/compatibilitytools.d/proton-cachyos-slr/files/lib/\n")
        self.assertEqual(proton.folder_from_config_info(self.compat / "pfx", host_root=self.root),
                         self.root / "usr/share/steam/compatibilitytools.d/proton-cachyos-slr")

    # The order: the player's, the one starting now, the one that ran last.

    def test_the_proton_that_last_ran_the_game(self):
        self.last_ran(self.valve(3658110, "Proton 11.0", "Proton 11.0"))
        self.assertEqual(proton.choose(self.compat / "pfx"),
                         ("Proton 11.0", "the Proton that last ran AION 2"))

    def test_the_proton_steam_is_starting_wins_over_the_last_one(self):
        # The player switched Proton in Steam; config_info still names the old one until the game starts.
        self.last_ran(self.valve(3658110, "Proton 11.0", "Proton 11.0"))
        starting = self.custom("proton-cachyos-slr", "proton-cachyos-slr")
        self.assertEqual(proton.choose(self.compat / "pfx", starting)[0], "proton-cachyos-slr")

    def test_the_players_own_setting_wins(self):
        self.last_ran(self.valve(3658110, "Proton 11.0", "Proton 11.0"))
        self.assertEqual(proton.choose(self.compat / "pfx", player="GE-Proton11-6")[0],
                         "GE-Proton11-6")

    def test_an_unusable_game_command_falls_back_and_says_so(self):
        self.last_ran(self.valve(3658110, "Proton 11.0", "Proton 11.0"))
        self.assertEqual(proton.choose(self.compat / "pfx", self.root / "odd")[0], "Proton 11.0")

    def test_nothing_to_go_by_says_why(self):
        name, why = proton.choose(self.compat / "pfx")
        self.assertIsNone(name)
        self.assertIn("config_info", why)
        self.last_ran(self.root / "removed-proton")
        name, why = proton.choose(self.compat / "pfx")
        self.assertIsNone(name)
        self.assertIn("removed-proton", why)

    def test_use_sets_the_variable_and_logs_it(self):
        self.last_ran(self.custom("proton-cachyos-slr", "proton-cachyos-slr"))
        env, logged = {}, []
        self.assertEqual(proton.use_for_protontricks(self.compat / "pfx", None, logged.append, env, player=None),
                         "proton-cachyos-slr")
        self.assertEqual(env, {"PROTON_VERSION": "proton-cachyos-slr"})
        self.assertIn("proton-cachyos-slr", logged[0])

    def test_a_value_set_here_is_not_taken_for_the_players_next_time(self):
        # Asked again before a later start of Questlog: the game now runs on another Proton.
        self.last_ran(self.custom("proton-cachyos-slr", "proton-cachyos-slr"))
        env, logged = {}, []
        proton.use_for_protontricks(self.compat / "pfx", None, logged.append, env, player=None)
        now = self.valve(3658110, "Proton 11.0", "Proton 11.0")
        self.assertEqual(proton.use_for_protontricks(self.compat / "pfx", now, logged.append, env, player=None),
                         "Proton 11.0")
        self.assertEqual(env["PROTON_VERSION"], "Proton 11.0")

    def test_the_same_choice_is_logged_once(self):
        self.last_ran(self.custom("proton-cachyos-slr", "proton-cachyos-slr"))
        env, logged = {}, []
        for _ in range(3):
            proton.use_for_protontricks(self.compat / "pfx", None, logged.append, env, player=None)
        self.assertEqual(len(logged), 1)

    def test_use_without_a_name_leaves_the_variable_unset_and_says_what_to_do(self):
        env, logged = {}, []
        self.assertIsNone(proton.use_for_protontricks(self.compat / "pfx", None, logged.append, env, player=None))
        self.assertEqual(env, {})
        self.assertIn("Start AION 2 once from Steam", logged[0])


if __name__ == "__main__":
    unittest.main()
