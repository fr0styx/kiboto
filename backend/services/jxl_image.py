"""JPEG XL photos for Pillow, decoded by libjxl (BSD-3-Clause) through ctypes.

Debian 13's libjxl0.11 is in Kiboto's image and on Kiboto OS (packaging/install.sh), so no Python
package is needed. register() adds a Pillow format "JXL" for .jxl files when the library loads;
without it nothing is registered and a JPEG XL file keeps its icon (photo_formats.jxl_decoder).

Opening a file reads its header only (size, alpha, orientation, colour profile); load() decodes
the first frame at 8 bits per channel. libjxl turns the picture upright by the orientation in its
header, so the EXIF copied into info["exif"] says orientation 1 (as pillow-heif does), and a lossy
(XYB) picture comes out in sRGB. EXIF and XMP come from the file's Exif and xml boxes (a
Brotli-packed box is left out); the EXIF date is also read by exifread, which knows JPEG XL.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
import logging
from typing import Any, Literal

from PIL import Image, ImageFile

logger = logging.getLogger("kiboto.jxl_image")

FORMAT = "JXL"
MIME = "image/jxl"
CODESTREAM = b"\xff\x0a"  # a bare JPEG XL codestream
CONTAINER = b"\x00\x00\x00\x0cJXL \r\n\x87\n"  # the ISO box format around it
# Debian 13 has 0.11; the others are what a later or older Debian, or a Mac, would name it
SONAMES = ("libjxl.so.0.11", "libjxl.so.0.12", "libjxl.so.0.10", "libjxl.so.0.9", "libjxl.0.11.dylib", "libjxl.dylib")
THREAD_SONAMES = tuple(name.replace("libjxl", "libjxl_threads") for name in SONAMES)
MAX_FILE = 512 * 1024 * 1024  # a file is read whole (its EXIF may follow the picture); none is this big
THREADS = 2  # per picture; thumbnails already run a few at a time

# JxlDecoderStatus (jxl/decode.h)
SUCCESS, NEED_IMAGE_OUT_BUFFER = 0, 5
BASIC_INFO, COLOR_ENCODING, FULL_IMAGE = 0x40, 0x100, 0x1000
TYPE_UINT8, NATIVE_ENDIAN = 2, 0
TARGET_DATA = 1  # JxlColorProfileTarget: the profile of the pixels the decoder gives


class JxlBasicInfo(ctypes.Structure):
    _fields_ = [
        ("have_container", ctypes.c_int),
        ("xsize", ctypes.c_uint32),
        ("ysize", ctypes.c_uint32),
        ("bits_per_sample", ctypes.c_uint32),
        ("exponent_bits_per_sample", ctypes.c_uint32),
        ("intensity_target", ctypes.c_float),
        ("min_nits", ctypes.c_float),
        ("relative_to_max_display", ctypes.c_int),
        ("linear_below", ctypes.c_float),
        ("uses_original_profile", ctypes.c_int),
        ("have_preview", ctypes.c_int),
        ("have_animation", ctypes.c_int),
        ("orientation", ctypes.c_int),
        ("num_color_channels", ctypes.c_uint32),
        ("num_extra_channels", ctypes.c_uint32),
        ("alpha_bits", ctypes.c_uint32),
        ("alpha_exponent_bits", ctypes.c_uint32),
        ("alpha_premultiplied", ctypes.c_int),
        ("preview_xsize", ctypes.c_uint32),
        ("preview_ysize", ctypes.c_uint32),
        ("tps_numerator", ctypes.c_uint32),
        ("tps_denominator", ctypes.c_uint32),
        ("num_loops", ctypes.c_uint32),
        ("have_timecodes", ctypes.c_int),
        ("intrinsic_xsize", ctypes.c_uint32),
        ("intrinsic_ysize", ctypes.c_uint32),
        ("padding", ctypes.c_uint8 * 100),
    ]


class JxlPixelFormat(ctypes.Structure):
    _fields_ = [
        ("num_channels", ctypes.c_uint32),
        ("data_type", ctypes.c_int),
        ("endianness", ctypes.c_int),
        ("align", ctypes.c_size_t),
    ]


class JxlColorEncoding(ctypes.Structure):
    _fields_ = [
        ("color_space", ctypes.c_int),
        ("white_point", ctypes.c_int),
        ("white_point_xy", ctypes.c_double * 2),
        ("primaries", ctypes.c_int),
        ("primaries_red_xy", ctypes.c_double * 2),
        ("primaries_green_xy", ctypes.c_double * 2),
        ("primaries_blue_xy", ctypes.c_double * 2),
        ("transfer_function", ctypes.c_int),
        ("gamma", ctypes.c_double),
        ("rendering_intent", ctypes.c_int),
    ]


def srgb(gray: bool) -> JxlColorEncoding:
    """sRGB (or grey with sRGB's curve), D65, relative intent: what a lossy picture is turned into."""
    return JxlColorEncoding(
        color_space=1 if gray else 0, white_point=1, primaries=1, transfer_function=13, rendering_intent=1
    )


_P, _SZ, _I = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int
_SIGNATURES: dict[str, tuple[Any, list[Any]]] = {
    "JxlDecoderVersion": (ctypes.c_uint32, []),
    "JxlDecoderCreate": (_P, [_P]),
    "JxlDecoderDestroy": (None, [_P]),
    "JxlDecoderSubscribeEvents": (_I, [_P, _I]),
    "JxlDecoderSetUnpremultiplyAlpha": (_I, [_P, _I]),
    "JxlDecoderSetParallelRunner": (_I, [_P, _P, _P]),
    "JxlDecoderSetInput": (_I, [_P, ctypes.c_char_p, _SZ]),
    "JxlDecoderCloseInput": (None, [_P]),
    "JxlDecoderProcessInput": (_I, [_P]),
    "JxlDecoderGetBasicInfo": (_I, [_P, ctypes.POINTER(JxlBasicInfo)]),
    "JxlDecoderSetPreferredColorProfile": (_I, [_P, ctypes.POINTER(JxlColorEncoding)]),
    "JxlDecoderImageOutBufferSize": (_I, [_P, ctypes.POINTER(JxlPixelFormat), ctypes.POINTER(_SZ)]),
    "JxlDecoderSetImageOutBuffer": (_I, [_P, ctypes.POINTER(JxlPixelFormat), _P, _SZ]),
}


def _load(names: tuple[str, ...], short: str) -> ctypes.CDLL | None:
    for name in (*names, ctypes.util.find_library(short)):
        if not name:
            continue
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


@functools.cache
def library() -> ctypes.CDLL | None:
    """libjxl with the functions the plugin calls typed; None when it is not on this machine."""
    lib = _load(SONAMES, "jxl")
    if lib is None:
        return None
    try:
        for name, (restype, argtypes) in _SIGNATURES.items():
            func = getattr(lib, name)
            func.restype, func.argtypes = restype, argtypes
        extra = [_P] if _old_icc(lib) else []
        lib.JxlDecoderGetICCProfileSize.restype = _I
        lib.JxlDecoderGetICCProfileSize.argtypes = [_P, *extra, _I, ctypes.POINTER(_SZ)]
        lib.JxlDecoderGetColorAsICCProfile.restype = _I
        lib.JxlDecoderGetColorAsICCProfile.argtypes = [_P, *extra, _I, _P, _SZ]
    except AttributeError:
        logger.warning("This libjxl lacks functions JPEG XL decoding needs", exc_info=True)
        return None
    return lib


def _old_icc(lib: Any) -> bool:
    """libjxl before 0.9: its colour profile calls take an unused pixel format after the decoder."""
    return int(lib.JxlDecoderVersion()) < 9000


@functools.cache
def runner() -> tuple[ctypes.CDLL, int] | None:
    """libjxl_threads and its runner function, to decode a picture on THREADS threads; None: one."""
    lib = _load(THREAD_SONAMES, "jxl_threads")
    if lib is None:
        return None
    try:
        lib.JxlThreadParallelRunnerCreate.restype = _P
        lib.JxlThreadParallelRunnerCreate.argtypes = [_P, _SZ]
        lib.JxlThreadParallelRunnerDestroy.restype = None
        lib.JxlThreadParallelRunnerDestroy.argtypes = [_P]
        func = ctypes.cast(lib.JxlThreadParallelRunner, _P).value
    except AttributeError:
        return None
    return (lib, func) if func else None


class Decoded:
    """What a decode found: the header (size, channels, orientation), the colour profile of the
    pixels and, when asked for, the pixels (rows of 8-bit samples, the picture upright)."""

    def __init__(self) -> None:
        self.info = JxlBasicInfo()
        self.icc: bytes | None = None
        self.pixels: bytearray | None = None

    @property
    def channels(self) -> int:
        return (1 if self.info.num_color_channels == 1 else 3) + (1 if self.info.alpha_bits else 0)

    @property
    def mode(self) -> str:
        return {1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[self.channels]

    @property
    def size(self) -> tuple[int, int]:
        """Width and height as shown: libjxl turns the picture by its orientation."""
        w, h = int(self.info.xsize), int(self.info.ysize)
        return (h, w) if int(self.info.orientation) >= 5 else (w, h)


def _icc(lib: Any, dec: Any) -> bytes | None:
    extra = [None] if _old_icc(lib) else []
    size = ctypes.c_size_t(0)
    if lib.JxlDecoderGetICCProfileSize(dec, *extra, TARGET_DATA, ctypes.byref(size)) != SUCCESS or not size.value:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if lib.JxlDecoderGetColorAsICCProfile(dec, *extra, TARGET_DATA, buf, size.value) != SUCCESS:
        return None
    return buf.raw


def _out_buffer(lib: Any, dec: Any, found: Decoded) -> tuple[bytearray, Any]:
    fmt = JxlPixelFormat(found.channels, TYPE_UINT8, NATIVE_ENDIAN, 0)
    size = ctypes.c_size_t(0)
    if lib.JxlDecoderImageOutBufferSize(dec, ctypes.byref(fmt), ctypes.byref(size)) != SUCCESS:
        raise SyntaxError("libjxl gave no picture size")
    w, h = found.size
    if size.value != w * h * found.channels:
        raise SyntaxError("the picture's size does not match its header")
    out = bytearray(size.value)
    view = (ctypes.c_char * size.value).from_buffer(out)
    if lib.JxlDecoderSetImageOutBuffer(dec, ctypes.byref(fmt), ctypes.addressof(view), size.value) != SUCCESS:
        raise SyntaxError("libjxl refused the picture buffer")
    return out, view


def decode(data: bytes, pixels: bool) -> Decoded:
    """The header of a JPEG XL file and, with `pixels`, its first frame. SyntaxError: not a
    picture libjxl reads."""
    lib = library()
    if lib is None:
        raise OSError("libjxl is not installed")
    dec = lib.JxlDecoderCreate(None)
    if not dec:
        raise MemoryError("libjxl could not start a decoder")
    threads = runner() if pixels else None
    pool = threads[0].JxlThreadParallelRunnerCreate(None, THREADS) if threads else None
    found, view = Decoded(), None
    try:
        events = BASIC_INFO | COLOR_ENCODING | (FULL_IMAGE if pixels else 0)
        if lib.JxlDecoderSubscribeEvents(dec, events) != SUCCESS:
            raise SyntaxError("libjxl refused the decoding steps")
        lib.JxlDecoderSetUnpremultiplyAlpha(dec, 1)  # Pillow's RGBA is not premultiplied
        if pool and threads:
            lib.JxlDecoderSetParallelRunner(dec, threads[1], pool)
        lib.JxlDecoderSetInput(dec, data, len(data))
        lib.JxlDecoderCloseInput(dec)
        while True:
            status = lib.JxlDecoderProcessInput(dec)
            if status == BASIC_INFO:
                if lib.JxlDecoderGetBasicInfo(dec, ctypes.pointer(found.info)) != SUCCESS:
                    raise SyntaxError("libjxl could not read the header")
            elif status == COLOR_ENCODING:
                if not found.info.uses_original_profile:  # lossy (XYB): asked for in sRGB
                    lib.JxlDecoderSetPreferredColorProfile(
                        dec, ctypes.pointer(srgb(found.info.num_color_channels == 1))
                    )
                found.icc = _icc(lib, dec)
                if not pixels:
                    return found
            elif status == NEED_IMAGE_OUT_BUFFER:
                found.pixels, view = _out_buffer(lib, dec, found)
            elif status in (FULL_IMAGE, SUCCESS) and found.pixels is not None:
                return found  # the first frame: an animation shows as its first picture
            else:
                raise SyntaxError("not a JPEG XL picture libjxl can read")
    finally:
        del view
        lib.JxlDecoderDestroy(dec)
        if pool and threads:
            threads[0].JxlThreadParallelRunnerDestroy(pool)


def boxes(data: bytes, wanted: tuple[bytes, ...] = (b"Exif", b"xml ")) -> dict[bytes, bytes]:
    """The first box of each `wanted` type in a JPEG XL container ({} for a bare codestream)."""
    out: dict[bytes, bytes] = {}
    if not data.startswith(CONTAINER):
        return out
    pos = 0
    while pos + 8 <= len(data):
        size, kind, head = int.from_bytes(data[pos : pos + 4], "big"), data[pos + 4 : pos + 8], 8
        if size == 1:
            size, head = int.from_bytes(data[pos + 8 : pos + 16], "big"), 16
        elif size == 0:
            size = len(data) - pos  # the last box runs to the end
        if size < head or pos + size > len(data):
            break
        if kind in wanted and kind not in out:
            out[kind] = data[pos + head : pos + size]
        pos += size
    return out


def upright_exif(payload: bytes) -> bytes | None:
    """An Exif box's TIFF data as Pillow's info["exif"], with its orientation set to 1 (the pixels
    are already turned); None when it is not TIFF data."""
    if len(payload) < 4:
        return None
    tiff = bytearray(payload[4 + int.from_bytes(payload[:4], "big") :])
    marks: dict[bytes, Literal["little", "big"]] = {b"II": "little", b"MM": "big"}
    order = marks.get(bytes(tiff[:2]))
    if order is None or len(tiff) < 8:
        return None
    ifd = int.from_bytes(tiff[4:8], order)
    count = int.from_bytes(tiff[ifd : ifd + 2], order) if ifd + 2 <= len(tiff) else 0
    for i in range(count):
        entry = ifd + 2 + 12 * i
        if entry + 12 > len(tiff):
            break
        if int.from_bytes(tiff[entry : entry + 2], order) == 0x0112:  # Orientation, one SHORT
            tiff[entry + 8 : entry + 10] = (1).to_bytes(2, order)
    return b"Exif\x00\x00" + bytes(tiff)


def _accept(prefix: bytes) -> bool:
    return prefix.startswith(CODESTREAM) or prefix.startswith(CONTAINER)


class JxlImageFile(ImageFile.ImageFile):
    format = FORMAT
    format_description = "JPEG XL"
    _close_exclusive_fp_after_loading = True

    def _open(self) -> None:
        assert self.fp is not None
        data = self.fp.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise SyntaxError("too large a JPEG XL file")
        try:
            found = decode(data, pixels=False)
        except (OSError, MemoryError) as err:
            raise SyntaxError(str(err)) from None
        self._size = found.size
        self._mode = found.mode
        if found.icc:
            self.info["icc_profile"] = found.icc
        meta = boxes(data)
        exif = upright_exif(meta.get(b"Exif", b""))
        if exif:
            self.info["exif"] = exif
        if meta.get(b"xml "):
            self.info["xmp"] = meta[b"xml "]
        self._jxl_data: bytes | None = data
        self.tile = []

    def load(self) -> Any:
        data = getattr(self, "_jxl_data", None)
        if data is not None:
            self._jxl_data = None
            try:
                found = decode(data, pixels=True)
            except (SyntaxError, MemoryError) as err:
                raise OSError(f"cannot decode this JPEG XL picture: {err}") from None
            if found.size != self.size or found.mode != self.mode or found.pixels is None:
                raise OSError("libjxl read the JPEG XL picture differently the second time")
            self.load_prepare()
            self.frombytes(found.pixels, "raw", self.mode)
            if self.fp and getattr(self, "_exclusive_fp", False) and hasattr(self.fp, "close"):
                self.fp.close()
            self.fp = None
        return super().load()


def register() -> bool:
    """Lets Pillow open .jxl files; False (nothing registered) when libjxl is not installed."""
    if library() is None:
        return False
    Image.register_open(FORMAT, JxlImageFile, _accept)
    Image.register_extension(FORMAT, ".jxl")
    Image.register_mime(FORMAT, MIME)
    return True
