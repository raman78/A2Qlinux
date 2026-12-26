"""Exercise the real WOFF2-to-TTF conversion without distributing any fonts."""

from importlib.util import find_spec
from pathlib import Path
import tempfile
import unittest

from a2qlinux import fonts


def variable_font(path, codepoint):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib.tables.TupleVariation import TupleVariation

    pen = TTGlyphPen(None)
    pen.moveTo((0, 0))
    for point in [(0, 500), (50, 500), (50, 0)]:
        pen.lineTo(point)
    pen.closePath()
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", "bar"])
    builder.setupCharacterMap({codepoint: "bar"})
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "bar": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (500, 0), "bar": (300, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Test", "styleName": "Regular"})
    builder.setupOS2(usWeightClass=100, usWidthClass=3)
    builder.setupPost()
    builder.setupFvar([("wght", 100, 100, 900, "Weight"), ("wdth", 75, 75, 125, "Width")], [])
    builder.setupStat([
        dict(tag="wght", name="Weight", values=[dict(value=w, name=str(w)) for w in range(100, 901, 100)]),
        dict(tag="wdth", name="Width", values=[dict(value=100, name="Normal")]),
    ])
    # Weight moves the two right corners. Width moves the right phantom point
    # so the advance is 300 at 75%, 400 at normal width and 500 at 125%.
    builder.setupGvar({"bar": [
        TupleVariation({"wght": (0, 1, 1)}, [(0, 0)] * 2 + [(80, 0)] * 2 + [(0, 0)] * 4),
        TupleVariation({"wdth": (0, 1, 1)}, [(0, 0)] * 5 + [(200, 0)] + [(0, 0)] * 2),
    ]})
    builder.font.flavor = "woff2"
    builder.save(path)


@unittest.skipUnless(find_spec("fontTools") and find_spec("brotli"), "needs FontTools and Brotli")
class FontConversionTest(unittest.TestCase):
    def test_static_truetype_weights_at_normal_width_for_each_subset(self):
        from fontTools.ttLib import TTFont

        with tempfile.TemporaryDirectory() as work:
            source = Path(work)
            target = source / "static"
            target.mkdir()
            subsets = {"latin": 0x41, "latin-ext": 0x100, "vietnamese": 0x1EA0}
            for subset, codepoint in subsets.items():
                variable_font(source / f"Encode_Sans-normal-100_900-{subset}.woff2", codepoint)
            fonts._generate(source, target)
            for subset, codepoint in subsets.items():
                for weight in range(100, 901, 100):
                    path = target / f"EncodeSans-{subset}-{weight}.ttf"
                    with self.subTest(path=path.name), TTFont(path) as font:
                        self.assertIsNone(font.flavor)
                        self.assertNotIn("fvar", font)
                        self.assertNotIn("gvar", font)
                        self.assertEqual(font["OS/2"].usWeightClass, weight)
                        self.assertEqual(font["OS/2"].usWidthClass, 5)
                        self.assertEqual(font.getBestCmap(), {codepoint: "bar"})
                        self.assertEqual(font["glyf"]["bar"].xMax, 50 + (weight - 100) // 10)
                        self.assertEqual(font["hmtx"]["bar"][0], 400)
