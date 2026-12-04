"""Small pictures and fake camera files for the picture viewer's tests (made with Pillow and struct)."""

import io
import struct

from PIL import Image


def jpeg(w=64, h=48, color=(200, 30, 30), orientation=None, exif=None, quality=90):
    """JPEG bytes; `orientation` sets the EXIF tag, `exif` an Image.Exif to start from."""
    img = Image.new("RGB", (w, h), color)
    for x in range(min(w, 8)):  # a corner mark, so turns can be told apart
        img.putpixel((x, 0), (0, 0, 0))
    ex = exif if exif is not None else Image.Exif()
    if orientation:
        ex[0x0112] = orientation
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, exif=ex.tobytes() if len(ex) else b"")
    return buf.getvalue()


def lossless_jpeg(w=4000, h=3000):
    """Bytes that start like a lossless JPEG (SOF3), the kind a CR2 keeps its sensor data in."""
    sof = b"\xff\xc3\x00\x0b\x0c" + struct.pack(">HH", h, w) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + sof + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x55" * 64 + b"\xff\xd9"


class Tiff:
    """A little-endian TIFF built by hand: blobs, directories, then the header's first offset."""

    def __init__(self, magic=42):
        self.data = bytearray(b"II" + struct.pack("<H", magic) + b"\0\0\0\0")

    def blob(self, raw):
        pos = len(self.data)
        self.data.extend(raw)
        if len(self.data) % 2:
            self.data.append(0)
        return pos

    def ifd(self, entries, nxt=0):
        """entries: (tag, type, values) with values a list of ints, or bytes for type 7."""
        resolved = []
        for tag, typ, vals in entries:
            if typ == 7:
                raw, count = bytes(vals), len(vals)
            else:
                raw, count = struct.pack("<" + {3: "H", 4: "I"}[typ] * len(vals), *vals), len(vals)
            value = struct.pack("<I", self.blob(raw)) if len(raw) > 4 else raw.ljust(4, b"\0")
            resolved.append((tag, typ, count, value))
        pos = len(self.data)
        self.data.extend(struct.pack("<H", len(resolved)))
        for tag, typ, count, value in sorted(resolved):
            self.data.extend(struct.pack("<HHI", tag, typ, count) + value)
        self.data.extend(struct.pack("<I", nxt))
        return pos

    def finish(self, first):
        self.data[4:8] = struct.pack("<I", first)
        return bytes(self.data)


def jpeg_entries(t, raw, w=None, h=None, how="strip", compression=6):
    off = t.blob(raw)
    e = [(259, 3, [compression]), (277, 3, [3])]
    if w:
        e += [(256, 4, [w]), (257, 4, [h])]
    e += [(273, 4, [off]), (279, 4, [len(raw)])] if how == "strip" else [(513, 4, [off]), (514, 4, [len(raw)])]
    return e


def nef(big, small, orientation=1):
    """IFD0: an uncompressed thumbnail; sub-directories: the JpgFromRaw (no size tags) and the RAW."""
    t = Tiff()
    jpg = t.ifd(jpeg_entries(t, big, how="jpeg"))
    raw = t.ifd([(254, 4, [0]), (256, 4, [6000]), (257, 4, [4000]), (258, 3, [14]), (259, 3, [34713])])
    thumb = t.blob(b"\0" * 64)
    first = t.ifd(
        [
            (256, 4, [160]),
            (257, 4, [120]),
            (259, 3, [1]),
            (273, 4, [thumb]),
            (279, 4, [64]),
            (274, 3, [orientation]),
            (330, 4, [jpg, raw]),
        ]
    )
    return t.finish(first)


def cr2(big, small):
    """IFD0: the full-size JPEG (strip), IFD1: a thumbnail, IFD3: lossless sensor data."""
    t = Tiff()
    ifd3 = t.ifd(jpeg_entries(t, lossless_jpeg(), how="strip"))
    ifd1 = t.ifd(jpeg_entries(t, small, how="jpeg"), nxt=ifd3)
    first = t.ifd(jpeg_entries(t, big, 400, 300, "strip") + [(274, 3, [8])], nxt=ifd1)
    return t.finish(first)


def orf(big):
    t = Tiff(magic=0x4F52)
    return t.finish(t.ifd(jpeg_entries(t, big, 400, 300, "strip") + [(274, 3, [1])]))


def rw2(big):
    t = Tiff(magic=0x55)
    return t.finish(t.ifd([(256, 4, [5000]), (257, 4, [4000]), (0x2E, 7, big), (274, 3, [1])]))


def raf(big):
    head = b"FUJIFILMCCD-RAW 0201FF129502".ljust(84, b"\0")
    offset = 100
    return head + struct.pack(">II", offset, len(big)) + b"\0" * (offset - 92) + big + b"\0" * 32


def box(typ, payload):
    return struct.pack(">I", 8 + len(payload)) + typ + payload


CANON = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")
PREVIEW = bytes.fromhex("eaf42b5e1c984b88b9fbb7dc406e4d16")


def cr3(full, mid, thumb):
    """ftyp, moov (Canon's box with THMB, a track whose first sample is the full JPEG), the PRVW
    box, then mdat holding the full-size JPEG."""
    ftyp = box(b"ftyp", b"crx \0\0\0\1crx isom")
    prvw = box(b"uuid", PREVIEW + b"\0" * 8 + box(b"PRVW", b"\0" * 16 + mid))

    def moov(mdat_at):
        stsz = box(b"stsz", b"\0\0\0\0" + struct.pack(">II", 0, 1) + struct.pack(">I", len(full)))
        co64 = box(b"co64", b"\0\0\0\0" + struct.pack(">I", 1) + struct.pack(">Q", mdat_at))
        trak = box(b"trak", box(b"mdia", box(b"minf", box(b"stbl", stsz + co64))))
        canon = box(b"uuid", CANON + box(b"THMB", b"\0" * 16 + thumb))
        return box(b"moov", canon + trak + box(b"trak", b""))

    size = len(ftyp) + len(moov(0)) + len(prvw) + 8
    return ftyp + moov(size) + prvw + box(b"mdat", full)


def x3f(big):
    data = bytearray(b"FOVb" + b"\0" * 60)
    sec_at = len(data)
    data += b"SECi" + struct.pack("<IIIIII", 0x20000, 2, 18, 400, 300, 0) + big
    dir_at = len(data)
    data += b"SECd" + struct.pack("<II", 0x20000, 1) + struct.pack("<II4s", sec_at, len(big) + 28, b"IMA2")
    data += struct.pack("<I", dir_at)
    return bytes(data)


def with_exif_thumbnail(big, thumb):
    """`big` with an EXIF block that carries `thumb` (a JPEG inside a JPEG)."""
    payload = b"Exif\0\0II*\0\x08\0\0\0\0\0\0\0\0\0" + thumb
    app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return big[:2] + app1 + big[2:]


def mrw(big, small):
    """No structure Kiboto parses: a header, a JPEG with a nested thumbnail, junk, a small JPEG."""
    return b"\0MRM\0\0\0\x40" + b"\x11" * 56 + with_exif_thumbnail(big, small) + b"\x22" * 100 + small + b"\x33" * 50


def size_of(data):
    with Image.open(io.BytesIO(data)) as img:
        return img.size


def read(path):
    with open(path, "rb") as f:
        return f.read()


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()
