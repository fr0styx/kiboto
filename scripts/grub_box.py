"""GRUB's styled box (a theme's `*_pixmap_style = "name_*.png"`) is nine pictures: the corners nw, ne, sw,
se, the sides n, s, w, e and the centre c. GRUB loads all nine and scales the sides and the centre to the
box; a theme that ships only some of them leaves GRUB scaling a picture that is not there ("null src bitmap
in grub_video_bitmap_create_scaled"). Kiboto draws its highlight bar as three full-height pictures (left
end, middle, right end, scripts/brand_images.py); split() cuts them into the nine, so the bar GRUB puts
together looks exactly as the three pictures side by side.

GRUB fits the selected item's box inside the item: the top row (nw, n, ne) and the bottom row (sw, s, se)
are as high as their tallest piece, and w, c and e are scaled to the item height less those two rows. With
one-pixel top and bottom rows cut from the pictures themselves, w, c and e keep their height and nothing is
scaled out of shape."""

import os

from PIL import Image

PIECES = ("nw", "n", "ne", "w", "c", "e", "sw", "s", "se")


def split(folder: str, name: str, west: Image.Image, centre: Image.Image, east: Image.Image) -> list[str]:
    """Write folder/<name>_<piece>.png for all nine pieces from the bar's left end, middle and right end
    (the same height, at least three pixels); returns the paths written."""
    h = west.height
    if centre.height != h or east.height != h or h < 3:
        raise ValueError("the three pictures must be the same height, at least 3 pixels")
    written = []
    for column, picture in (("w", west), ("c", centre), ("e", east)):
        rgba = picture.convert("RGBA")
        rows = {"n": (0, 1), "": (1, h - 1), "s": (h - 1, h)}
        for row, (top, bottom) in rows.items():
            piece = (row + column) if column != "c" else (row or "c")
            path = os.path.join(folder, f"{name}_{piece}.png")
            rgba.crop((0, top, rgba.width, bottom)).save(path)
            written.append(path)
    return written
