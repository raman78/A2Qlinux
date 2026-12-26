"""Small copies of the two CSS layouts, without any of Questlog's assets."""

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from a2qlinux import fonts, launcher, update


FALLBACK = "@font-face{font-family:Encode Sans fallback;src:local(Roboto)}"
SUBSETS = ("latin", "latin-ext", "vietnamese")


def make_renderer(folder, build):
    root = folder / "resources/renderer/aion-2"
    plain = root / "css/nuxt-google-fonts.css"
    entry = root / f"_nuxt/entry.{build}.css"
    for name in ("css", "_nuxt", "fonts"):
        (root / name).mkdir(parents=True)
    (folder / "Questlog.exe").touch()
    css = bundled = FALLBACK + "\r\n"
    for subset in SUBSETS:
        stem = f"Encode_Sans-normal-100_900-{subset}"
        (root / "fonts" / f"{stem}.woff2").write_bytes(b"variable")
        css += ("@font-face {\n  font-family: 'Encode Sans'; font-style: normal;\n"
                "  font-weight: 100 900; font-stretch: 75% 125%; font-display: swap;\n"
                f"  src: url('../fonts/{stem}.woff2') format('woff2'); unicode-range: U+1234;\n}}\n")
        bundled += ("@font-face{font-family:Encode Sans;font-style:normal;font-weight:100 900;"
                    "font-stretch:75% 125%;font-display:swap;"
                    f'src:url(./{stem}.abc_12.woff2)format("woff2");unicode-range:U+1234}}')
    plain.write_text(css)
    entry.write_text(bundled + f"/* {build} */")
    return plain, entry


def generate(source, target):
    # FontTools and its WOFF2 decoder are optional. Exercise all the file handling without them.
    for subset in SUBSETS:
        for weight in range(100, 901, 100):
            (target / f"EncodeSans-{subset}-{weight}.ttf").write_bytes(b"static")


class StaticFontsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name) / "Questlog"
        self.plain, self.entry = make_renderer(self.app, "First")
        self.cache = self.plain.parents[1] / "fonts/a2qlinux"
        self.before = self.files()
        self.logged = []

    def files(self):
        return {p: p.read_bytes() for p in self.app.rglob("*") if p.is_file()}

    def configure(self, enabled=True):
        fonts.configure(self.app, enabled, self.logged.append)

    def test_disabled_leaves_a_fresh_installation_alone(self):
        self.configure(False)
        self.assertEqual(self.files(), self.before)
        self.assertEqual(self.logged, [])

    def test_each_stylesheet_gets_all_weights_and_keeps_fallback_and_ranges(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
        for path in (self.plain, self.entry):
            text = path.read_text()
            self.assertIn(FALLBACK, text)
            self.assertEqual(text.count("U+1234"), 27, self.logged)
            self.assertNotIn(".woff2", text)
            for subset in SUBSETS:
                for weight in range(100, 901, 100):
                    url = f"../fonts/a2qlinux/EncodeSans-{subset}-{weight}.ttf"
                    face, = [rule for rule in text.split("}") if url in rule]
                    self.assertRegex(face, rf"font-weight:\s*{weight};")
                    self.assertRegex(face, r"font-stretch:\s*100%;")
                    self.assertIn('format("truetype")', face)
                    self.assertEqual((path.parent / url).read_bytes(), b"static")

    def test_next_start_reuses_fonts_and_disabling_restores_exact_originals(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
        self.assertNotEqual(self.plain.read_bytes(), self.before[self.plain])
        modified = {p: p.stat().st_mtime_ns for p in self.files()}
        self.logged.clear()
        self.configure()
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.files()}, modified)
        self.assertEqual(self.logged, [])
        self.configure(False)
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_a_missing_weight_is_rebuilt_before_launch(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
            regular = self.cache / "EncodeSans-latin-400.ttf"
            regular.unlink()
            self.configure()
        self.assertTrue(regular.is_file())
        self.assertIn(regular.name, self.entry.read_text())

    def test_losing_the_whole_cache_does_not_lose_the_originals(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
            shutil.rmtree(self.cache)
            self.configure()
        self.assertEqual(len(list(self.cache.glob("*.ttf"))), 27, self.logged)
        shutil.rmtree(self.cache)
        self.configure(False)
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data)

    def install_previous_version(self):
        self.cache.mkdir()
        generate(self.cache.parent, self.cache)
        for path in (self.plain, self.entry):
            (self.cache / path.name).write_bytes(self.before[path])
            path.write_bytes(fonts._stylesheet(self.before[path]))

    def test_previous_installation_migrates_backups_out_of_the_cache(self):
        self.install_previous_version()
        with patch.object(fonts, "_generate", generate):
            self.configure()
        self.assertIn("EncodeSans-latin-400.ttf", self.entry.read_text())
        shutil.rmtree(self.cache)
        self.configure(False)
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_a_separate_edit_does_not_prevent_backup_migration(self):
        self.install_previous_version()
        edited = self.entry.read_bytes() + b"/* custom */"
        self.entry.write_bytes(edited)
        with patch.object(fonts, "_generate", generate):
            self.configure()
            shutil.rmtree(self.cache)
            self.configure()
        self.assertEqual(self.entry.read_bytes(), edited)
        self.assertEqual(len(list(self.cache.glob("*.ttf"))), 27, self.logged)
        self.entry.write_bytes(fonts._stylesheet(self.before[self.entry]))
        self.configure(False)
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_repairs_a_truncated_or_same_size_corrupt_font(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
            regular = self.cache / "EncodeSans-latin-400.ttf"
            for damaged in (b"s", b"broken"):
                with self.subTest(damaged=damaged):
                    regular.write_bytes(damaged)
                    self.configure()
                    self.assertEqual(regular.read_bytes(), b"static", self.logged)

    def test_a_concurrent_edit_during_conversion_preserves_both_sheets(self):
        def edit(source, target):
            generate(source, target)
            self.entry.write_bytes(self.before[self.entry] + b"/* saved while converting */")

        with patch.object(fonts, "_generate", edit):
            self.configure()
        self.assertEqual(self.entry.read_bytes(), self.before[self.entry] + b"/* saved while converting */")
        self.assertEqual(self.plain.read_bytes(), self.before[self.plain])
        self.assertIn(self.entry.name, " ".join(self.logged))
        # A later successful conversion and restore must include the saved edit.
        with patch.object(fonts, "_generate", generate):
            self.configure()
        self.assertIn("EncodeSans-latin-400.ttf", self.entry.read_text())
        self.configure(False)
        self.assertEqual(self.entry.read_bytes(), self.before[self.entry] + b"/* saved while converting */")

    def test_an_edit_between_replacements_rolls_back_only_our_change(self):
        replace = Path.replace
        edited = self.before[self.entry] + b"/* custom */"

        def edit_after_first(path, destination):
            result = replace(path, destination)
            if destination == self.plain:
                self.entry.write_bytes(edited)
            return result

        with patch.object(fonts, "_generate", generate), patch.object(Path, "replace", edit_after_first):
            self.configure()
        self.assertEqual(self.entry.read_bytes(), edited)
        self.assertEqual(self.plain.read_bytes(), self.before[self.plain])
        self.assertIn(self.entry.name, " ".join(self.logged))
        self.configure()
        self.assertIn("EncodeSans-latin-400.ttf", self.entry.read_text())
        self.configure(False)
        self.assertEqual(self.entry.read_bytes(), edited)

    def test_an_edit_of_the_first_patched_sheet_keeps_its_original(self):
        replace = Path.replace
        patched = fonts._stylesheet(self.before[self.plain])

        def edit_and_fail(path, destination):
            if destination == self.entry:
                self.plain.write_bytes(patched + b"/* custom */")
                raise OSError("read-only entry")
            return replace(path, destination)

        with patch.object(fonts, "_generate", generate), patch.object(Path, "replace", edit_and_fail):
            self.configure()
        self.assertEqual(self.plain.read_bytes(), patched + b"/* custom */")
        self.plain.write_bytes(patched)
        self.configure(False)
        self.assertEqual(self.plain.read_bytes(), self.before[self.plain])

    def test_an_incomplete_cache_without_the_converter_reverts_to_variable_fonts(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
        (self.cache / "EncodeSans-latin-400.ttf").write_bytes(b"")
        with patch.dict("sys.modules", {"fontTools.ttLib": None}):
            self.configure()
        self.assertIn("pipx inject", " ".join(self.logged))
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_shared_renderer_is_left_untouched(self):
        root = self.plain.parents[1]
        shared = root.with_name("shared")
        root.rename(shared)
        root.symlink_to(shared)
        with patch.object(fonts, "_generate", generate):
            self.configure()
        self.assertEqual(self.plain.read_bytes(), self.before[self.plain])
        self.assertFalse((shared / "fonts/a2qlinux").exists())
        self.assertTrue(self.logged)

    def test_an_unreadable_cache_cannot_prevent_startup(self):
        with patch.object(Path, "exists", side_effect=PermissionError("cannot read cache")):
            self.configure(False)
        self.assertEqual(self.files(), self.before)

    def test_new_build_and_rollback_keep_their_own_styles(self):
        state = self.app / "proton-stream"
        staged = state / "update/new/app"
        make_renderer(staged, "Second")
        update.write_state(state, {"fits": True, "app": str(staged), "version": "2"})
        with patch.object(fonts, "_generate", generate), patch.object(launcher, "log", self.logged.append):
            self.assertFalse(launcher.prepare_questlog(self.app, state, auto_update=False, static_fonts=True))
            self.assertIn("EncodeSans-latin-400.ttf", self.entry.read_text())
            self.assertTrue(launcher.prepare_questlog(self.app, state, auto_update=True, static_fonts=True))
        second = self.entry.with_name("entry.Second.css")
        self.assertIn("EncodeSans-latin-400.ttf", second.read_text())
        self.assertIn("/* Second */", second.read_text())
        self.assertTrue(update.rollback(self.app, state, self.logged.append))
        self.assertIn("EncodeSans-latin-400.ttf", self.entry.read_text())
        self.configure(False)
        self.assertEqual(self.entry.read_bytes(), self.before[self.entry])

    def test_an_unknown_rule_in_either_file_leaves_both_alone(self):
        self.entry.write_text(self.entry.read_text().replace("75% 125%", "80% 130%", 1))
        before = self.files()
        with patch.object(fonts, "_generate", generate):
            self.configure()
        self.assertEqual(self.files(), before)
        self.assertTrue(self.logged)

    def test_a_failed_conversion_leaves_no_partial_changes(self):
        def fail(source, target):
            (target / "partial.ttf").write_bytes(b"partial")
            raise ValueError("bad font")

        with patch.object(fonts, "_generate", fail):
            self.configure()
        self.assertEqual(self.files(), self.before)
        self.assertIn("bad font", " ".join(self.logged))

    def test_manual_changes_after_conversion_are_never_overwritten(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
        self.entry.write_text("custom")
        current = self.files()
        self.logged.clear()
        self.configure(False)
        self.assertEqual(self.files(), current)
        self.assertTrue(self.logged)

    def test_an_independent_edit_does_not_prevent_repair_of_referenced_fonts(self):
        with patch.object(fonts, "_generate", generate):
            self.configure()
            edited = self.entry.read_bytes() + b"/* custom */"
            self.entry.write_bytes(edited)
            shutil.rmtree(self.cache)
            self.configure()
        self.assertEqual(self.entry.read_bytes(), edited)
        self.assertEqual(len(list(self.cache.glob("*.ttf"))), 27)
        self.assertIn(self.entry.name, " ".join(self.logged))

    def test_failure_writing_second_sheet_restores_first(self):
        replace = Path.replace

        def fail_on_entry(path, destination):
            if destination == self.entry:
                raise OSError("read-only entry")
            return replace(path, destination)

        with patch.object(fonts, "_generate", generate), patch.object(Path, "replace", fail_on_entry):
            self.configure()
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertIn("read-only entry", " ".join(self.logged))
