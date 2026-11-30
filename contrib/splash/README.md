# Kib startup and shutdown animations (proposal)

Artwork and a file format for an animated splash on a 640x172 front screen: Kib wakes up
while the NAS starts, counts down on a flip clock when the dashboard is ready, and goes to
bed at shutdown.

**This proposal does not install or activate any animation.** It adds no player, service,
installer, boot or initramfs configuration, display or framebuffer access, and it changes
nothing in the application or the container image. It is the foundation that such work
could later use.

## Watch the animations

**Startup** - Kib wakes, waits, counts down and cheers. This preview repeats the waiting
section twice; runtime readiness will control it in the future integration.

![Startup animation: Kib wakes up and counts down](previews/startup.gif)

**Shutdown** - Kib leaves the computer, walks to bed and falls asleep.

![Shutdown animation: Kib goes to bed](previews/shutdown.gif)

These browser-friendly GIFs use 15 fps and a reduced colour palette. The 30 fps lossless
playback assets are unchanged. Generate the GIFs with `python3 -m contrib.splash.preview --gif`;
the committed previews are copies of `build/preview/startup.gif` and `shutdown.gif`.

<details>
<summary>Storyboard stills</summary>

Startup: asleep, yawn, hop, waiting, 5, flip, 0.

![Asleep](stills/startup-intro-0000.png)
![Yawn](stills/startup-intro-0066.png)
![Out of bed](stills/startup-intro-0108.png)
![Waiting](stills/startup-waiting-0000.png)
![Countdown shows five](stills/startup-finale-0030.png)
![Flip to two](stills/startup-finale-0098.png)
![Cheer at zero](stills/startup-finale-0185.png)

Shutdown: working, yawn, walk, climb in, asleep.

![At the computer](stills/shutdown-0000.png)
![Yawn](stills/shutdown-0060.png)
![Walking to bed](stills/shutdown-0108.png)
![Climbing in](stills/shutdown-0144.png)
![Asleep](stills/shutdown-0209.png)

</details>

To generate local previews from the assets (needs only Pillow):

```bash
python3 -m contrib.splash.preview            # add --frames for every frame as a PNG
```

This decodes the committed assets into `contrib/splash/build/preview/`: `startup.png` and
`shutdown.png` are animated PNGs (open them in a web browser), plus a contact sheet per
segment. `startup.png` plays the intro, two waiting loops and the finale.

## Segments and timing

All are 640x172 at 30 frames per second. The four files are about 4.8 MB together
(4,796,926 bytes).

| Asset | Length | Frames | Playback |
|---|---|---|---|
| `startup-intro` | 5.2 s | 156 | once |
| `startup-waiting` | 3.0 s | 90 | loop until the dashboard is ready |
| `startup-finale` | 6.2 s | 186 | once, hold the last frame, then hand over |
| `shutdown` | 7.0 s | 210 | once, hold the last frame |

- **Finale:** 6.2 s in all. The clock shows a complete 5 from 0.30 s and a complete 0 from
  5.30 s, one number per second. Nothing moves after 5.7 s. A player that follows this
  order therefore delays the dashboard by 6.2 s after it is ready; whether that is
  acceptable is a decision for the follow-up work.
- **Joins:** the last intro frame, the first waiting frame and the first finale frame are
  pixel-identical.
- **Leaving the loop:** `manifest.json` lists the waiting frames that show that same pose
  (`finale_can_start_after_frames`). After showing one of them a player can start the
  finale without a jump; the longest wait for one is 39 frames (1.3 s). If the dashboard
  is ready during the intro, finish the intro and go to the finale: 11.4 s at the least
  from the first frame.
- **Shutdown:** nothing moves after 6.9 s.

## What is here

| Path | Contents |
|---|---|
| `storyboard.py` | The approved drawings, as SVG |
| `rig.py`, `scenes.py` | Moving parts and the four timelines |
| `build.py`, `raster.py` | Build entry point and SVG rasterising |
| `preview.py` | Previews from the committed assets |
| `assets/`, `manifest.json` | The four playback files with sizes, hashes and join information |
| `stills/` | Twelve storyboard frames for review |
| `previews/` | Browser-friendly animated GIFs decoded from the playback assets |
| `FORMAT.md`, `kbsa.py` | KBSA v1 specification, encoder and reference decoder |
| `kbsa_check.c` | Offline C decoder: verify, or dump frames to a new file |
| `tests/` | Codec, asset, source and checker tests |
| [`PROVENANCE.md`](PROVENANCE.md) | Origin of the material, AI assistance, licence |

## Checking a file in C

```bash
cc -std=c11 -O2 -Wall -Wextra -Werror -o kbsa_check contrib/splash/kbsa_check.c
./kbsa_check --verify contrib/splash/assets/shutdown.kbsa
./kbsa_check --dump contrib/splash/assets/shutdown.kbsa shutdown.bgrx    # about 92 MB
```

It reads one regular file and writes at most one new file. It refuses an output path that
already exists, so it cannot overwrite a file or write to a device. It accepts 640x172
only, needs a POSIX system and is not a player: it has no timing, rotation or display code.

## Rebuilding from the sources

Needed on a build computer only, never on a NAS:

- Python 3.12 or newer
- Pillow (the version in `requirements.txt`)
- a headless Chromium: `CHROME=/path/to/binary`, otherwise the newest Playwright headless
  shell (`python3 -m playwright install chromium-headless-shell`), otherwise a Chromium on
  `PATH`

The build needs no video tools, installed fonts or network connection.

```bash
python3 -m contrib.splash.build                        # render into contrib/splash/build/
python3 -m contrib.splash.build --require-identical    # also fail if any animation asset hash differs
python3 -m contrib.splash.build --write                # replace assets, manifest and stills
```

The build checks that every file decodes to the rendered pixels, that held endings stop
moving, that the segments join, and that the waiting pose and both final poses match the
storyboard drawings pixel for pixel. It then compares the hashes with `manifest.json`.

### Rebuilds are not guaranteed to be byte-identical

Anti-aliasing belongs to the browser. The committed assets were reproduced byte for byte
with the Chrome for Testing headless shell 149.0.7827.55 and 151.0.7922.34 on macOS arm64.
Other browser versions or platforms may draw edges differently, which changes the pixels
and so the files. The committed assets are the approved reference: the tests pin their
hashes, and CI does not render. After `--write`, look at the previews and update the pinned
values in `tests/test_splash_assets.py` on purpose.

`manifest.json` also records a hash of each segment's SVG text, which does not depend on a
browser. The tests use it to notice sources that changed without a rebuild.

## Tests

With the development dependencies installed, from the repository root:

```bash
python3 -m pytest contrib/splash/tests
```

The checker tests compile `kbsa_check.c` with AddressSanitizer and
UndefinedBehaviorSanitizer. They are skipped when there is no C compiler, unless
`SPLASH_REQUIRE_CC=1`. `.github/workflows/splash.yml` runs the tests and Ruff when this
directory changes.

## Brand review needed

Kib here is an adaptation of [the mark and Kib](../../docs/BRAND.md), and it goes beyond
what that page allows or describes. A maintainer should decide whether it may be used:

- Kib has **arms, legs, feet, slippers and a nightcap**, which makes a full character of a
  mark that is the front of a NAS (the brand page says Kib is not a robot head).
- Kib is **squashed, stretched and tilted** as it moves; the brand page says not to
  stretch the mark.
- The **eyes** differ: asleep, blinking, yawning and cheering shapes besides the four
  documented expressions, eyes that move, and an open eye of 7x12.4 units against the
  mark's 6.5x11.
- **Colours**: the dark-theme teal `#33cdb8` for the body, `#6ff0da` for the eyes (the mark
  file uses `#4fd8c4`), and new warm colours for the room.
- The brand page already offers a still boot screen,
  [lcd-boot-640x172.svg](../../docs/img/lcd-boot-640x172.svg); whether an animation
  replaces, follows or leaves it is open.

## Not included: lifecycle integration

Each of these is follow-up work, to be designed, reviewed and tested separately:

- a player (decoding, frame pacing, looping, the switch to the finale)
- display output and ownership (DRM/KMS or framebuffer), panel rotation and row pitch,
  and the handover to the application's own screen renderer without two writers
- headless behaviour: a missing screen must change nothing and report no errors
- startup: how early it begins (initramfs or later), what "ready" means, and what happens
  when the dashboard is slow or never ready
- shutdown and reboot: whether they may wait up to 7 s, without ever blocking or
  triggering a power action
- an opt-in setting with translations, installation, removal and rollback
- tests on real hardware: speed, processor use, tearing, colour and brightness

This proposal has no integrated hardware runner. Playback, startup timing and shutdown
behaviour must be validated when lifecycle integration is added.
