# KBSA v1 ("Kiboto Boot Splash Animation")

Lossless delta and run-length coded frames, simple enough to decode one frame at a time
with a single frame of memory. `kbsa.py` is the encoder and reference decoder;
`kbsa_check.c` is an offline decoder for the one geometry of the shipped assets.

All integers are unsigned and little-endian.

## Pixels

A pixel is four bytes in the order **B, G, R, X** (XRGB8888 as a little-endian word).
Pixels are bytes, not host integers: a decoder copies them unchanged whatever its byte
order. Writers set X to `0xFF`; decoders pass it through without checking it.

Frames are row-major, top-left first, `width * height * 4` bytes, with no row padding.
The shipped assets are 640x172 in logical landscape orientation. The format says nothing
about how a panel is mounted; rotation is a player's job.

## Header (32 bytes)

| Offset | Type | Field | Value |
|---|---|---|---|
| 0 | char[4] | magic | `KBSA` |
| 4 | u16 | version | 1 |
| 6 | u16 | header size | 32 |
| 8 | u16 | width | pixels |
| 10 | u16 | height | pixels |
| 12 | u16 | fps numerator | |
| 14 | u16 | fps denominator | |
| 16 | u32 | frame count | |
| 20 | u32 | flags | exactly 1 (play once, hold the last frame) or 2 (loop) |
| 24 | u32 | body size | bytes after the header |
| 28 | u32 | CRC-32 | of the body (zlib / IEEE 802.3, reflected, polynomial `0xEDB88320`) |

The CRC covers the body only. It detects accidental damage; it is not a signature, and a
valid CRC says nothing about who made the file. The header fields are protected only by
the range checks below.

## Body

For each frame: a u32 payload length, then that many bytes of operations. Each operation
starts with a u16: bits 15-14 are the type, bits 13-0 are `count - 1` (so 1 to 16384
pixels). Operations continue from where the previous one in the frame ended.

| Type | Name | Data after the u16 | Effect |
|---|---|---|---|
| 0 | SKIP | none | `count` pixels keep their value from the previous frame |
| 1 | FILL | one pixel | the pixel is repeated `count` times |
| 2 | COPY | `count` pixels | the pixels are copied |
| 3 | reserved | | the file is invalid |

The operations of a frame cover exactly `width * height` pixels. Frame 0 has no SKIP, so
it is complete on its own and a loop can restart from it. There are no further key frames.

## Limits

| Value | Allowed |
|---|---|
| width, height | 1 to 4096 each, and `width * height` at most 4194304 |
| frame rate | numerator and denominator not zero, at most 120 frames per second |
| frame count | 1 to 18000 |
| body size | at most 33554432 bytes (32 MiB) |
| frame payload length | at most `6 * width * height` and the bytes left in the body |

## What a decoder must refuse

- a file shorter than the header, or whose length is not `32 + body size`
- wrong magic, version or header size, any value outside the limits, other flags
- a CRC mismatch
- a frame length, operation or pixel data cut short
- the reserved type, SKIP in frame 0
- an operation running past the screen, or a frame not covering it
- bytes left over after the last frame

Check sizes before allocating. Do not show any frame of a file that has not been
validated as a whole: `kbsa.decode` validates first and then renders, and a streaming
player has to make a complete checking pass before its first frame (`kbsa_check --dump`
does the same before it creates its output).

`kbsa_check` additionally accepts only 640x172.
