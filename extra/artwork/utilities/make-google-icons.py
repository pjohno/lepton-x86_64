#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Make the Google utility icons (GApps bundles) from the plus-badge icon.

Each is the Leptron symbol with two badges cut into it, like the other
utility icons: a white G in a navy badge at the top left, and the tool's
function in the usual blue badge at the bottom right. Every variant (light,
dark, black) is derived from leptron-add-VARIANT.svg, so colours, geometry
and the badge cut stay identical to the family. PNGs are exported at
640 x 640 with rsvg-convert, as the other icons are.

  python3 extra/artwork/utilities/make-google-icons.py
"""
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
NAVY = "#14307A"  # the G badge: navy, distinct from the blue function badge
STROKE = 'fill="none" stroke="#FFFFFF" stroke-linecap="round" stroke-linejoin="round"'
# The function badges, drawn in the 56-radius badge at (260, 260).
FUNCTIONS = {
    "google-add": ("plus", f'<path d="M-26,0 H26 M0,-26 V26" {STROKE} stroke-width="13"/>'),
    "google-signin": ("person", '<circle cy="-13" r="13" fill="#FFFFFF"/>'
                                '<path d="M-26,28 C-26,4 26,4 26,28 Z" fill="#FFFFFF"/>'),
    "google-play": ("play triangle", '<path d="M-13,-25 L25,0 L-13,25 Z" fill="#FFFFFF" stroke="#FFFFFF" '
                                     'stroke-linejoin="round" stroke-width="7"/>'),
    "google-artwork": ("picture", f'<rect x="-27" y="-21" width="54" height="42" rx="7" {STROKE} '
                                  'stroke-width="8"/><circle cx="10" cy="-6" r="6" fill="#FFFFFF"/>'
                                  '<path d="M-20,15 L-6,-1 L4,9 L10,4 L20,15 Z" fill="#FFFFFF" '
                                  'stroke="#FFFFFF" stroke-linejoin="round" stroke-width="3"/>'),
}
# The G: an open ring with its bar, in the 56-radius badge at (60, 60).
G_BADGE = (f'<g id="google-badge" inkscape:label="07 · Badge: G" transform="translate(60 60)">'
           f'<circle r="56" fill="{NAVY}"/>'
           f'<path d="M18,-18 A25,25 0 1 0 25,1 H3" {STROKE} stroke-width="11"/></g>')


def make(variant, name, label, glyph):
    text = (HERE / f"leptron-add-{variant}.svg").read_text(encoding="utf-8")
    text = text.replace(", plus badge</title>", f", Google G and {label} badges</title>")
    cut = '<circle cx="260" cy="260" r="66" fill="#000000"/>'
    assert cut in text
    text = text.replace(cut, cut + '<circle cx="60" cy="60" r="66" fill="#000000"/>')
    badge = re.search(r'  <g id="badge" .*?\n  </g>\n', text, re.S)
    assert badge
    text = (text[:badge.start()] +
            f'  <g id="badge" inkscape:label="06 · Badge: {label}" transform="translate(260 260)">\n'
            f'    <circle r="56" fill="#0866FF"/>\n    {glyph}\n  </g>\n  {G_BADGE}\n' + text[badge.end():])
    svg = HERE / f"leptron-{name}-{variant}.svg"
    svg.write_text(text, encoding="utf-8")
    subprocess.run(["rsvg-convert", "-w", "640", "-h", "640", str(svg), "-o", str(svg.with_suffix(".png"))],
                   check=True)


def main():
    for name, (label, glyph) in FUNCTIONS.items():
        for variant in ("light", "dark", "black"):
            make(variant, name, label, glyph)
    return 0


if __name__ == "__main__":
    sys.exit(main())
