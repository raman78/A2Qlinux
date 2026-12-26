"""Optional static Encode Sans for Questlog under Proton (docs/ARCHITECTURE.md §6.14)."""

from hashlib import sha256
from pathlib import Path
import re
import shutil
import tempfile


SUBSETS = ("latin", "latin-ext", "vietnamese")
WEIGHTS = range(100, 901, 100)
STATIC_URL_PREFIX = b"../fonts/a2qlinux/EncodeSans-"


def _filename(subset, weight):
    return f"EncodeSans-{subset}-{weight}.ttf"


def _stylesheet(original):
    """Expand only the three known faces. Both CSS files sit one level below aion-2."""
    seen = set()

    def expand(match):
        rule = match[0]
        if not re.search(r"""font-family:\s*['"]?Encode Sans['"]?\s*;""", rule):
            return rule    # in particular, leave "Encode Sans fallback" alone
        src = re.search(r"""src:\s*url\(['"]?(?:\.\./fonts/|\./)Encode_Sans-normal-100_900-"""
                        r"""([a-z-]+)(?:\.[\w-]+)?\.woff2['"]?\)\s*format\(['"]woff2['"]\)\s*;""", rule)
        if (not src or src[1] not in SUBSETS or src[1] in seen
                or not re.search(r"font-style:\s*normal;", rule)
                or not re.search(r"font-weight:\s*100 900;", rule)
                or not re.search(r"font-stretch:\s*75% 125%;", rule)):
            raise ValueError("unrecognised Encode Sans rule")
        subset = src[1]
        seen.add(subset)
        rules = []
        for weight in WEIGHTS:
            url = f"../fonts/a2qlinux/{_filename(subset, weight)}"
            face = rule.replace(src[0], f'src: url("{url}") format("truetype");')
            face = re.sub(r"font-weight:\s*100 900;", f"font-weight: {weight};", face)
            rules.append(re.sub(r"font-stretch:\s*75% 125%;", "font-stretch: 100%;", face))
        return "\n".join(rules)

    css = re.sub(r"@font-face\s*\{[^{}]*\}", expand, original.decode("utf-8"))
    if seen != set(SUBSETS):
        raise ValueError("expected three Encode Sans subsets")
    return css.encode("utf-8")


def _generate(source, target):
    # Only needed once per Questlog installation, never for restoring the originals.
    try:
        import brotli  # WOFF2 support in FontTools
        from fontTools.ttLib import TTFont
        from fontTools.varLib.instancer import instantiateVariableFont
    except ImportError as error:
        raise RuntimeError("run 'pipx inject a2qlinux fonttools brotli' and restart A2Qlinux") from error

    for subset in SUBSETS:
        with TTFont(source / f"Encode_Sans-normal-100_900-{subset}.woff2") as font:
            for weight in WEIGHTS:
                instance = instantiateVariableFont(font, {"wght": weight, "wdth": 100}, updateFontNames=True)
                if ("fvar" in instance or instance["OS/2"].usWeightClass != weight
                        or instance["OS/2"].usWidthClass != 5):
                    raise ValueError(f"unexpected Encode Sans axes for {subset}, weight {weight}")
                instance.flavor = None   # save as TrueType, not the source's WOFF2
                instance.save(target / _filename(subset, weight))


def _checksums(directory, names):
    """Verify the generated files without loading FontTools on every start."""
    return b"".join(sha256((directory / name).read_bytes()).digest() for name in names)


def _ensure_fonts(cache, log):
    names = [_filename(subset, weight) for subset in SUBSETS for weight in WEIGHTS]
    manifest = "checksums"
    try:
        if (cache / manifest).read_bytes() == _checksums(cache, names):
            return
    except FileNotFoundError:
        pass
    log("Preparing static Encode Sans for Questlog.")
    with tempfile.TemporaryDirectory(dir=cache.parent) as work:
        build = Path(work) / "fonts"
        build.mkdir()
        _generate(cache.parent, build)
        (build / manifest).write_bytes(_checksums(build, names))
        if cache.exists():
            # Publish the checksums last. An interrupted repair is retried at the next start.
            for name in [*names, manifest]:
                (build / name).replace(cache / name)
        else:
            build.rename(cache)


def _check_unchanged(path, expected):
    if path.resolve() != path or path.read_bytes() != expected:
        raise OSError(f"{path.name} changed while preparing fonts")


def _save_originals(backup, originals):
    """Keep the original stylesheets with this renderer, separate from the generated fonts."""
    with tempfile.TemporaryDirectory(dir=backup.parent) as work:
        saved = Path(work) / "originals"
        saved.mkdir()
        for path, data in originals.items():
            (saved / path.name).write_bytes(data)
        saved.rename(backup)


def _replace(root, current, desired, first_backup=None):
    """Prepare both writes and their undo before replacing either live stylesheet."""
    with tempfile.TemporaryDirectory(dir=root) as work:
        work = Path(work)
        pending = [path for path in desired if current[path] != desired[path]]
        for path in pending:
            for suffix, contents in ((".old", current[path]), (".new", desired[path])):
                copy = work / (path.name + suffix)
                copy.write_bytes(contents)
                shutil.copymode(path, copy)
        for path, data in current.items():
            _check_unchanged(path, data)
        if first_backup:
            _save_originals(first_backup, current)
        changed = []
        try:
            for path in pending:
                _check_unchanged(path, current[path])
                (work / (path.name + ".new")).replace(path)
                changed.append(path)
        except OSError:
            for path in changed:
                if path.resolve() == path and path.read_bytes() == desired[path]:
                    (work / (path.name + ".old")).replace(path)
                else:
                    first_backup = None  # A separate edit prevented the rollback. Keep its original.
            # A fully rolled-back first attempt must not freeze a stale snapshot.
            # Keep it if either sheet still uses our fonts or the backup changed.
            if first_backup and not any(STATIC_URL_PREFIX in p.read_bytes() for p in current):
                copies = {first_backup / p.name: data for p, data in current.items()}
                if set(first_backup.iterdir()) == set(copies):
                    for path, data in copies.items():
                        _check_unchanged(path, data)
                    first_backup.rename(work / "unused")
            raise


def configure(questlog_dir, enabled, log):
    """Apply the setting after any folder swap, while the launcher alone holds the lock."""
    try:
        root = Path(questlog_dir).resolve() / "resources/renderer/aion-2"
        cache = root / "fonts/a2qlinux"
        backup = root / ".a2qlinux-original-css"
        saved = backup.exists()
        # Earlier builds kept the two CSS files alongside the generated fonts.
        legacy = not saved and (cache / "nuxt-google-fonts.css").exists()
        if not enabled and not saved and not legacy:
            return
        entries = list(root.glob("_nuxt/entry.*.css"))
        if len(entries) != 1:
            raise ValueError("expected one _nuxt/entry.*.css")
        paths = (root / "css/nuxt-google-fonts.css", entries[0])
        if any(p.resolve() != p for p in (*paths, cache, backup)):
            raise ValueError("unexpected symbolic link in Questlog's renderer")
        current = {p: p.read_bytes() for p in paths}
        source = backup if saved else cache
        originals = {p: (source / p.name).read_bytes() for p in paths} if saved or legacy else current
        patched = {p: _stylesheet(originals[p]) for p in paths}
        if legacy:
            # The old originals are valid even if the live sheets were edited.
            _save_originals(backup, originals)
        for path in paths:
            if current[path] not in (originals[path], patched[path]):
                # The edited sheets may still use our fonts. Repair those files only.
                if enabled and any(STATIC_URL_PREFIX in css for css in current.values()):
                    _ensure_fonts(cache, log)
                raise ValueError(f"{path.name} was edited separately")
        if enabled:
            try:
                _ensure_fonts(cache, log)
            except Exception:
                # An incomplete cache may already be referenced by a previous run.
                if current != originals:
                    _replace(root, current, originals)
                raise
        desired = patched if enabled else originals
        if current != desired:
            _replace(root, current, desired, first_backup=None if saved or legacy else backup)
            log("Using static Encode Sans in Questlog." if enabled else "Restored Questlog's original stylesheets.")
    except Exception as error:
        # Even a font parser error on a new release must not stop Questlog starting.
        log(f"Could not apply static_fonts: {error}. Starting Questlog anyway.")
