#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Give the Leptron wordmark its script r, so leptron is not read as lepton.

The r of "eptron" becomes the bold script small r (U+1D4C7) of Erewhon Math
Bold (SIL Open Font License), in the sphere's teal. It is scaled to the
wordmark's x-height and thickened with a stroke of its own colour, and the
o and n move right to keep the spacing. The logos grow by the same amount;
where a logo is embedded (social preview, wallpaper), it stays centred at
the same height. Run once from a checkout; a second run changes nothing.

  python3 extra/artwork/utilities/make-logo-r.py
Then export the PNGs: logos at their current sizes, the social preview at
1280 x 640, the wallpaper at 2560 x 1600 (and copy it to the image overlay).
"""
from pathlib import Path
import re
import sys

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

ARTWORK = Path(__file__).resolve().parent.parent
FONT = Path("/usr/share/fonts/texlive-erewhon-math/Erewhon-Math-Bold.otf")
TEAL = "#0FA992"            # the sphere's mid-teal (field-shading stop 0.35)
X_HEIGHT = 88.0             # the wordmark's x-height in logo units
STROKE = 7.0                # thickening, in logo units, to match the wordmark
GAP = 6.0
BASELINE = 243.68
R_X = 535.28                # where the old r started
R_ADVANCE = 63.66           # old r to o
FILES = ["leptron-logo-dark.svg", "leptron-logo-light.svg", "leptron-logo-black.svg",
         "leptron-social-preview.svg", "leptron-wallpaper.svg"]


def script_r():
    font = TTFont(FONT)
    glyphs = font.getGlyphSet()
    name = font.getBestCmap()[0x1D4C7]
    pen, bounds = SVGPathPen(glyphs), BoundsPen(glyphs)
    glyphs[name].draw(pen)
    glyphs[name].draw(bounds)
    return pen.getCommands(), bounds.bounds


def convert(text, d, bounds):
    x0, y0, x1, y1 = bounds
    scale = X_HEIGHT / y1
    old = re.search(r'<path id="eptron-3" inkscape:label="r" [^>]*/>', text)
    if not old:
        return text, 0.0
    new = (f'<path id="eptron-3" inkscape:label="r (script, Erewhon Math Bold)" d="{d}" '
           f'transform="translate({R_X - x0 * scale:.2f} {BASELINE}) scale({scale:.6f} {-scale:.6f})" '
           f'fill="{TEAL}" stroke="{TEAL}" stroke-width="{STROKE / scale:.2f}" stroke-linejoin="round"/>')
    text = text.replace(old.group(0), new)
    delta = (x1 - x0) * scale + GAP - R_ADVANCE
    for i in (4, 5):
        el = re.search(rf'<path id="eptron-{i}"[^>]*/>', text).group(0)
        text = text.replace(el, re.sub(r'translate\(([\d.]+) ',
                                       lambda m: f'translate({float(m.group(1)) + delta:.2f} ', el))
    return text, delta


def widen(text, delta):
    # A standalone logo: the root's width and viewBox.
    root = re.search(r'width="(\d+)" height="320" viewBox="0 0 (\d+) 320"', text)
    if root:
        w = round(int(root.group(2)) + delta)
        return text.replace(root.group(0), f'width="{w}" height="320" viewBox="0 0 {w} 320"', 1)
    # An embedded logo: keep its height and centre.
    inner = re.search(r'<svg x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)" '
                      r'viewBox="0 0 (\d+) 320">', text)
    assert inner, "logo not found"
    x, y, w, h, vb = (float(v) for v in inner.groups())
    nvb = round(vb + delta)
    nw = w * nvb / vb
    nx = x + (w - nw) / 2
    return text.replace(inner.group(0), f'<svg x="{nx:.1f}" y="{inner.group(2)}" width="{nw:.1f}" '
                                        f'height="{inner.group(4)}" viewBox="0 0 {nvb} 320">', 1)


def main():
    d, bounds = script_r()
    for name in FILES:
        path = ARTWORK / name
        text, delta = convert(path.read_text(encoding="utf-8"), d, bounds)
        if delta:
            text = text.replace("followed by the outlined letters eptron",
                                "followed by the outlined letters eptron (a teal script r)")
            path.write_text(widen(text, delta), encoding="utf-8")
            print(f"{name}: script r, {delta:+.1f} units")
        else:
            print(f"{name}: already done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
