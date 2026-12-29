"""The words of the boot menu's entries as pictures, in Kiboto's own type.

With Secure Boot on, GRUB loads no font file but it does show pictures, so each entry of the menu's
first page is one picture (packaging/brand/grub/pictures.txt). The general ones come with the release
(packaging/brand/grub/icons, drawn by scripts/brand_images.py with the same code). What only this
machine knows is drawn here, as root, beside them: the version that runs, and the version and day of
the newest copy of the system. GRUB takes the general picture where one of these is missing, and its
own plain titles where that is missing too, so nothing here can keep a machine from starting.

The root service runs it as a process of its own: `python -m backend.services.boot_pictures`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import Image

FOLDER = "/boot/grub/themes/kiboto/icons"
MENU_SCRIPT = "/etc/grub.d/42_kiboto_boot_envs"  # lists the copies; boot_environments.py writes it
COPY = "kiboto-copy"  # GRUB's class of the newest copy; its general picture is icons/kiboto-copy.png
NOW = "kiboto-now"  # the running version, for the first entry (its general picture: kiboto-main)
SIZE = (640, 60)  # pictures.txt: icon_width, icon_height
INK, MUTED = "#e6efef", "#a9c7c2"
NOTE = "# kiboto picture: "

# Every word on these pictures, in one place: (title, second line) by GRUB class
WORDS = {
    "kiboto-main": ("Kiboto OS", ""),
    COPY: ("Kiboto as it was before the last update", ""),
    "kiboto-more": ("More", "Other saved copies, recovery mode"),
    "kiboto-rescue": ("More", "Recovery mode"),  # on a machine without copies to start from
    "kiboto-bios": ("Open this machine\u2019s BIOS", ""),
}
VERSION = "Version {version}"
SAVED = "saved {day}"
# (never the system's language, which the words around them are not in)
MONTHS = ("January", "February", "March", "April", "May", "June", "July")
MONTHS += ("August", "September", "October", "November", "December")


def copy_words(made_at: float, version: str = "") -> dict[str, str]:
    """What the menu says of the newest copy: its version, where it could be read, and its day."""
    t = time.localtime(made_at)
    saved = SAVED.format(day=f"{t.tm_mday} {MONTHS[t.tm_mon - 1]} {t.tm_year}")
    second = f"{VERSION.format(version=version)}, {saved}" if version else saved[0].upper() + saved[1:]
    return {"title": WORDS[COPY][0], "second": second, "short": f"{version + ', ' if version else ''}{_day(t)}"}


def _day(t: time.struct_time) -> str:
    return time.strftime("%Y-%m-%d", t)


def plain(words: dict[str, str]) -> str:
    """The same as GRUB's own title, where there are no pictures (kept short: 80 characters a line)."""
    return f"{words['title']} ({words['short']})"


def copy_picture(name: str) -> str:
    """The class (and file name) of one copy's picture: a picture never stands for another copy."""
    return f"{COPY}-{re.sub(r'[^A-Za-z0-9._-]', '-', name.lstrip('@'))}"


def note(picture: str, words: dict[str, str]) -> str:
    """The line in the menu's script that says what the picture of its newest copy shows."""
    return NOTE + json.dumps({"picture": picture, "title": words["title"], "second": words["second"]})


def draw(title: str, second: str, font_file: str) -> Image.Image:
    from PIL import Image, ImageDraw, ImageFont

    picture = Image.new("RGBA", SIZE, (0, 0, 0, 0))

    def words(y: int, text: str, px: int, colour: str, weight: int) -> None:
        # These fixed English GRUB labels were shipped with Pillow's basic
        # layout. An optional libraqm on the build host must not change them.
        font = ImageFont.truetype(font_file, px, layout_engine=ImageFont.Layout.BASIC)
        font.set_variation_by_axes([weight])
        mask = Image.new("L", SIZE, 0)  # each colour through its own mask: clean edges on any ground
        ImageDraw.Draw(mask).text((24, y), text, 255, font, "ls")
        picture.paste(Image.new("RGBA", SIZE, colour), (0, 0), mask)

    words(26 if second else 37, title, 21, INK, 600)
    if second:
        words(48, second, 17, MUTED, 400)
    return picture


def _save(picture: Image.Image, path: str) -> None:
    """Whole or not at all, and only when it differs."""
    import io

    data = io.BytesIO()
    picture.save(data, "PNG")
    if os.path.exists(path):
        with open(path, "rb") as f:
            if f.read() == data.getvalue():
                return
    with open(path + ".part", "wb") as f:
        f.write(data.getvalue())
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".part", path)


def _noted(script: str) -> dict[str, Any]:
    try:
        with open(script, encoding="utf-8") as f:
            line = next((x for x in f if x.startswith(NOTE)), "")
        said = json.loads(line[len(NOTE) :]) if line else {}
    except (OSError, ValueError):
        return {}
    return said if isinstance(said, dict) and re.fullmatch(COPY + r"-[A-Za-z0-9._-]+", str(said.get("picture"))) else {}


def refresh(version: str, font_file: str, script: str, folder: str = FOLDER) -> bool:
    """Draws the two pictures only this machine can have, and takes away those of earlier copies.
    False where this machine has no menu of Kiboto's (or its files are of an earlier look)."""
    if not os.path.isfile(os.path.join(folder, "kiboto-main.png")):
        return False
    if version:
        _save(draw(WORDS["kiboto-main"][0], VERSION.format(version=version), font_file), f"{folder}/{NOW}.png")
    said = _noted(script)
    if said:
        _save(draw(str(said["title"]), str(said["second"]), font_file), os.path.join(folder, f"{said['picture']}.png"))
    for name in os.listdir(folder):
        if name.startswith(COPY + "-") and name != f"{said.get('picture')}.png":
            os.remove(os.path.join(folder, name))
    return True


def refresh_apart() -> None:
    """refresh() in a process of its own, so that the root service never keeps the drawing library.
    What goes wrong is only logged: the general pictures stand in."""
    from backend import machine_key
    from backend.config import logger

    if not os.path.isdir(FOLDER):
        return
    code, _out, err = machine_key.run([sys.executable, "-m", "backend.services.boot_pictures"], timeout=60)
    if code != 0:
        logger.warning("[Look] the boot menu's own pictures could not be drawn: %s", err[-300:])


def main() -> int:
    from backend.services import release_floor

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    font = os.path.join(root, "packaging", "brand", "fonts", "AtkinsonHyperlegibleNext.ttf")
    refresh(release_floor.shown(release_floor.running()), font, MENU_SCRIPT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
