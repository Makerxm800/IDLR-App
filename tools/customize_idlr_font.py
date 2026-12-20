#!/usr/bin/env python3
"""Build IDLR Sans / IDLR Mono by customizing Space Grotesk + Space Mono.

Source: official google/fonts repository (SIL Open Font License 1.1)
  ofl/spacegrotesk/SpaceGrotesk[wght].ttf   (Florian Karsten / Colophon Foundry)
  ofl/spacemono/SpaceMono-{Regular,Bold}.ttf (Colophon Foundry)
Neither family declares a Reserved Font Name, so the modified versions are
renamed IDLR Sans / IDLR Mono as the OFL requires for modified versions.
Full OFL text + copyright notices ship in assets/fonts/LICENSE.txt.

IDLR customizations (visible but tasteful, grotesk look kept):
  * renamed family/full/PostScript names, version 5.000
  * slashed zero is the default zero (Space Grotesk 'zero.zero' cut)
  * sans advances tightened 1% for UI density
  * ExtraBold (800) synthesized by outline expansion of Bold (Space
    Grotesk stops at 700); Mono Medium interpolated Regular<->Bold
  * drawn ★ ✓ ⚠ symbols added (missing upstream, used by the app)

Usage: python3 tools/customize_idlr_font.py [source_dir]
Without source_dir the sources are downloaded from google/fonts.
Requires: fonttools, brotli, skia-pathops.
"""
import copy
import math
import os
import sys
import urllib.request

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.pens.recordingPen import DecomposingRecordingPen

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "fonts")
BASE = "https://raw.githubusercontent.com/google/fonts/main/"
SOURCES = {
    "SpaceGrotesk[wght].ttf": "ofl/spacegrotesk/SpaceGrotesk%5Bwght%5D.ttf",
    "SpaceMono-Regular.ttf": "ofl/spacemono/SpaceMono-Regular.ttf",
    "SpaceMono-Bold.ttf": "ofl/spacemono/SpaceMono-Bold.ttf",
    "OFL-grotesk.txt": "ofl/spacegrotesk/OFL.txt",
    "OFL-mono.txt": "ofl/spacemono/OFL.txt",
}
VERSION = "5.000"


def fetch(src_dir):
    os.makedirs(src_dir, exist_ok=True)
    for name, rel in SOURCES.items():
        path = os.path.join(src_dir, name)
        if not os.path.exists(path):
            urllib.request.urlretrieve(BASE + rel, path)
    return src_dir


def rename(font, family, style, weight):
    full = f"{family} {style}"
    ps = family.replace(" ", "") + "-" + style.replace(" ", "")
    name = font["name"]
    values = {
        1: family, 2: style, 3: f"{VERSION};IDLR;{ps}", 4: full,
        6: ps, 16: family, 17: style,
        0: "Copyright 2020 The Space Grotesk Project Authors; "
           "Copyright 2016 The Space Mono Project Authors. "
           "Modified for IDLR App.",
        7: "Space Grotesk / Space Mono by Florian Karsten, Colophon Foundry",
        8: "IDLR App", 9: "Florian Karsten, Colophon Foundry",
        11: "https://github.com/floriankarsten/space-grotesk",
        13: "Licensed under the SIL Open Font License, Version 1.1.",
        14: "https://scripts.sil.org/OFL",
        5: f"Version {VERSION}",
    }
    for nid, val in values.items():
        name.setName(val, nid, 3, 1, 0x409)
        name.setName(val, nid, 1, 0, 0)
    font["head"].fontRevision = float(VERSION)
    font["OS/2"].usWeightClass = weight
    font["OS/2"].fsSelection &= ~(0x20 | 0x40)
    font["head"].macStyle &= ~0x1
    if weight >= 700:
        font["OS/2"].fsSelection |= 0x20
        font["head"].macStyle |= 0x1
    elif weight == 400:
        font["OS/2"].fsSelection |= 0x40
    if "post" in font:
        font["post"].formatType = 2.0


def swap_slashed_zero(font):
    glyf = font["glyf"]
    if "zero.zero" in glyf and "zero" in glyf:
        glyf["zero"] = copy.deepcopy(glyf["zero.zero"])


def tighten(font, factor=0.99):
    for gname, (adv, lsb) in list(font["hmtx"].metrics.items()):
        font["hmtx"].metrics[gname] = (round(adv * factor), lsb)


def add_symbols(font, weight):
    """Draw ★ (U+2605), ✓ (U+2713), ⚠ (U+26A0) if missing."""
    cmap = font.getBestCmap()
    glyf, hmtx = font["glyf"], font["hmtx"]
    stem = 70 + (weight - 400) / 400 * 55
    shapes = {}
    star = []
    for i in range(10):
        r = 330 if i % 2 == 0 else 140
        a = math.pi / 2 + i * math.pi / 5
        star.append((340 + r * math.cos(a), 350 + r * math.sin(a)))
    shapes[0x2605] = ("star", [star], 680)
    s = stem
    check = [(90, 300), (250, 140), (590, 560), (590 - s, 560),
             (250, 140 + s * 1.4), (90 + s * 0.8, 300 + s * 0.8)]
    shapes[0x2713] = ("checkmark", [check], 680)
    tri = [(340, 680), (650, 60), (30, 60)]
    bar = [(340 - s / 2, 470), (340 + s / 2, 470), (340 + s / 2, 240),
           (340 - s / 2, 240)]
    dot = [(340 - s / 2, 190), (340 + s / 2, 190), (340 + s / 2, 110),
           (340 - s / 2, 110)]
    shapes[0x26A0] = ("warning", [tri, bar, dot], 680)
    for cp, (gname, contours, adv) in shapes.items():
        if cp in cmap:
            continue
        pen = TTGlyphPen(None)
        for pts in contours:
            pen.moveTo(pts[0])
            for p in pts[1:]:
                pen.lineTo(p)
            pen.closePath()
        glyph = pen.glyph()
        # warning triangle is an outline: punch inner triangle via reverse
        if cp == 0x26A0:
            pen2 = TTGlyphPen(None)
            outer = [(340, 680), (650, 60), (30, 60)]
            inner = [(340, 680 - s * 1.5), (650 - s * 1.35, 60 + s),
                     (30 + s * 1.35, 60 + s)]
            for pts in (outer, list(reversed(inner)), bar, dot):
                pen2.moveTo(pts[0])
                for p in pts[1:]:
                    pen2.lineTo(p)
                pen2.closePath()
            glyph = pen2.glyph()
        if gname not in glyf:
            font.getGlyphOrder().append(gname)
        glyf[gname] = glyph
        hmtx[gname] = (adv, 30)
        for table in font["cmap"].tables:
            if table.isUnicode():
                table.cmap[cp] = gname


def embolden(font, expand=16):
    """Expand every outline by `expand` units (synthesized heavier weight)."""
    import pathops
    glyf = font["glyf"]
    glyph_set = font.getGlyphSet()
    for gname in font.getGlyphOrder():
        glyph = glyf[gname]
        if glyph.numberOfContours == 0:
            continue
        rec = DecomposingRecordingPen(glyph_set)
        glyph_set[gname].draw(rec)
        path = pathops.Path()
        pen = path.getPen()
        rec.replay(pen)
        path.reverse()  # glyf winding -> pathops winding, else union rings
        stroked = pathops.Path(path)
        stroked.stroke(expand * 2, pathops.LineCap.ROUND_CAP,
                       pathops.LineJoin.ROUND_JOIN, 4)
        path.convertConicsToQuads()
        stroked.convertConicsToQuads()
        merged = pathops.Path()
        try:
            pathops.union([path, stroked], merged.getPen())
        except Exception:
            continue  # keep Bold outline for glyphs pathops cannot simplify
        merged.fillType = pathops.FillType.EVEN_ODD
        try:
            merged.simplify()
        except Exception:
            pass
        merged.convertConicsToQuads()
        tpen = TTGlyphPen(None)
        merged.draw(tpen)
        glyf[gname] = tpen.glyph()


def interpolate_mono(src_dir, t=0.5):
    a = TTFont(os.path.join(src_dir, "SpaceMono-Regular.ttf"))
    b = TTFont(os.path.join(src_dir, "SpaceMono-Bold.ttf"))
    for gname in a.getGlyphOrder():
        ga, gb = a["glyf"][gname], b["glyf"][gname]
        if ga.numberOfContours <= 0 or ga.numberOfContours != gb.numberOfContours:
            continue
        ca, ea, fa = ga.getCoordinates(a["glyf"])
        cb, eb, fb = gb.getCoordinates(b["glyf"])
        if len(ca) != len(cb):
            continue
        from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates
        ga.coordinates = GlyphCoordinates(
            [(x + (x2 - x) * t, y + (y2 - y) * t)
             for (x, y), (x2, y2) in zip(ca, cb)])
        ga.endPtsOfContours = ea
        ga.flags = fa
        ga.recalcBounds(a["glyf"])
    return a


def save(font, filename):
    font.flavor = None
    font.save(os.path.join(OUT, filename + ".ttf"))
    font.flavor = "woff2"
    font.save(os.path.join(OUT, filename + ".woff2"))
    print("wrote", filename)


def main():
    src_dir = fetch(sys.argv[1] if len(sys.argv) > 1 else "/tmp/spacefonts")
    os.makedirs(OUT, exist_ok=True)
    sans = [(400, "Regular"), (500, "Medium"), (600, "SemiBold"),
            (700, "Bold"), (800, "ExtraBold")]
    for weight, style in sans:
        font = TTFont(os.path.join(src_dir, "SpaceGrotesk[wght].ttf"))
        instantiateVariableFont(font, {"wght": min(weight, 700)}, inplace=True)
        if weight == 800:
            embolden(font, expand=15)
        swap_slashed_zero(font)
        tighten(font)
        add_symbols(font, weight)
        rename(font, "IDLR Sans", style, weight)
        save(font, f"IDLRSans-{style}")
    mono = [(400, "Regular"), (500, "Medium"), (700, "Bold")]
    for weight, style in mono:
        if style == "Medium":
            font = interpolate_mono(src_dir)
        else:
            font = TTFont(os.path.join(src_dir, f"SpaceMono-{style}.ttf"))
        swap_slashed_zero(font)
        add_symbols(font, weight)
        rename(font, "IDLR Mono", style, weight)
        font["post"].isFixedPitch = 1
        save(font, f"IDLRMono-{style}")
    header = (
        "IDLR Sans and IDLR Mono\n"
        "=======================\n\n"
        "IDLR Sans is a modified version of Space Grotesk and IDLR Mono is\n"
        "a modified version of Space Mono, both designed by Florian Karsten\n"
        "and Colophon Foundry. Modifications for IDLR App: renamed family,\n"
        "slashed zero by default, tightened sans spacing, synthesized\n"
        "ExtraBold / Mono Medium weights, added star/check/warning symbols.\n"
        "Licensed under the SIL Open Font License, Version 1.1 (below).\n\n"
        "----------------------------------------------------------------\n"
        "Space Grotesk license\n"
        "----------------------------------------------------------------\n\n")
    with open(os.path.join(src_dir, "OFL-grotesk.txt")) as fh:
        grotesk = fh.read()
    with open(os.path.join(src_dir, "OFL-mono.txt")) as fh:
        mono_lic = fh.read()
    with open(os.path.join(OUT, "LICENSE.txt"), "w") as fh:
        fh.write(header + grotesk + "\n\n"
                 "----------------------------------------------------------------\n"
                 "Space Mono license\n"
                 "----------------------------------------------------------------\n\n" + mono_lic)
    print("wrote LICENSE.txt")


if __name__ == "__main__":
    main()
