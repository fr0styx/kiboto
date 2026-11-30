# Provenance and licence

## Licence

Everything in this directory is offered under the MIT licence of this repository
([LICENSE](../../LICENSE)), Copyright (c) 2026 Kiboto Authors. Source files carry an
`SPDX-License-Identifier: MIT` line.

## AI assistance

The drawing code, timelines, codec, checker, tests and these documents were written with
AI coding assistants working under a contributor's direction. The contributor approved
the storyboard and the animation previews. Review them as you would any contribution.

## Where the material comes from

| Files | Origin |
|---|---|
| Kib's body in `storyboard.py` (`BODY`), the display rectangle and the position of the status light | Taken from Kiboto's mark, [docs/img/kiboto-mark.svg](../../docs/img/kiboto-mark.svg) (MIT, Kiboto Authors) |
| Primary teal, amber and dark background colours | The dark theme in [docs/BRAND.md](../../docs/BRAND.md) |
| Eyes and expressions, nightcap, arms, legs, feet, slippers | New drawings, adapting the mark into a character (see "Brand review" in the README) |
| Bed, pillow, blanket, flip clock and its digits, chair, desk, computer | New drawings, written as SVG paths and basic shapes |
| `rig.py`, `scenes.py` | New: moving parts and timelines |
| `kbsa.py`, `kbsa_check.c`, `FORMAT.md` | New: a format made for this; no third-party code |
| `assets/*.kbsa`, `stills/*.png` | Generated from the sources above by `build.py`, using a headless Chromium to rasterise the SVG |
| `previews/*.gif` | Generated from those playback assets by `preview.py --gif`, at 15 fps with a reduced colour palette |

No vendor or ZettOS artwork, fonts, code or firmware material is included. The drawings
use only SVG paths, rectangles, circles, ellipses, groups and clip paths, with no embedded
or linked images, fonts or text; a test checks this. The clock digits are hand-written
paths, not a font.

Build and preview tools (Python, Pillow, Chromium) are used, not redistributed here.
`preview.py` labels its contact sheets with Pillow's built-in font; those sheets are not
committed.
