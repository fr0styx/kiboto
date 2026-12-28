"""A code to scan (QR, ISO/IEC 18004) for a short web address: bytes, error correction M, versions 1
to 5 (up to 84 bytes). Small on purpose: the machine's own screen needs one address and no library."""

from __future__ import annotations

# version: (error correction bytes per block, data bytes of each block, the row of its alignment mark)
SIZES = {
    1: (10, (16,), 0),
    2: (16, (28,), 18),
    3: (26, (44,), 22),
    4: (18, (32, 32), 26),
    5: (24, (43, 43), 30),
}
MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)
Grid = list[list[int]]


def _times(a: int, b: int) -> int:
    """The product of two bytes in GF(256), as QR codes count (0x11D)."""
    out = 0
    while b:
        if b & 1:
            out ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return out


def _correction(data: list[int], count: int) -> list[int]:
    """The error correction bytes of one block (Reed-Solomon)."""
    poly, root = [1], 1
    for _ in range(count):
        poly = [a ^ _times(b, root) for a, b in zip([*poly, 0], [0, *poly], strict=True)]
        root = _times(root, 2)
    rest = data + [0] * count
    for i in range(len(data)):
        lead = rest[i]
        for j in range(count + 1):
            rest[i + j] ^= _times(poly[j], lead)
    return rest[-count:]


def _words(text: str) -> tuple[int, list[int]]:
    """(version, every byte of the code in the order it is placed)."""
    raw = text.encode()
    version = next((v for v, (_, blocks, _a) in SIZES.items() if len(raw) + 2 <= sum(blocks)), 0)
    if not version:
        raise ValueError("too long for this code")
    count, blocks, _ = SIZES[version]
    room = sum(blocks)
    bits = f"0100{len(raw):08b}" + "".join(f"{b:08b}" for b in raw)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(room - len(data))]
    parts, at = [], 0
    for size in blocks:
        parts.append(data[at : at + size])
        at += size
    fix = [_correction(p, count) for p in parts]
    out = [p[i] for i in range(max(blocks)) for p in parts if i < len(p)]
    return version, out + [f[i] for i in range(count) for f in fix]


def _marks(version: int) -> tuple[Grid, list[list[bool]]]:
    """The code's fixed marks, and which modules are taken by them (the format's places included)."""
    n = 17 + 4 * version
    grid = [[0] * n for _ in range(n)]
    taken = [[False] * n for _ in range(n)]

    def put(r: int, c: int, on: bool) -> None:
        if 0 <= r < n and 0 <= c < n:
            grid[r][c], taken[r][c] = int(on), True

    for i in range(n):  # the two dotted lines
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):  # the three corners, with the light edge around them
        for r in range(-1, 8):
            for c in range(-1, 8):
                far = max(abs(r - 3), abs(c - 3))
                put(top + r, left + c, far in (0, 1, 3))
    mark = SIZES[version][2]
    for r in range(-2, 3) if mark else ():
        for c in range(-2, 3):
            put(mark + r, mark + c, max(abs(r), abs(c)) != 1)
    for i in range(9):
        for r, c in ((8, i), (i, 8), (8, n - 1 - i), (n - 1 - i, 8)):
            if not taken[r][c] and (i < 8 or r < 9 and c < 9):
                taken[r][c] = True
    put(n - 8, 8, True)
    return grid, taken


def _format(grid: Grid, mask: int) -> None:
    """Which mask and error correction the code uses, written twice (level M is 0)."""
    n, left = len(grid), mask << 10
    for i in range(14, 9, -1):
        if left >> i & 1:
            left ^= 0x537 << (i - 10)
    bits = (mask << 10 | left) ^ 0x5412
    for i in range(15):
        on = bits >> i & 1
        # beside the top left corner, then below it and beside the other two
        grid[i if i < 6 else i + 1 if i < 8 else 8][8 if i < 8 else 7 if i == 8 else 14 - i] = on
        grid[8 if i < 8 else n - 15 + i][n - 1 - i if i < 8 else 8] = on


def _ugly(grid: Grid) -> int:
    """How hard the code is to read: long runs, blocks of one colour, false corners, an uneven mix."""
    n, out = len(grid), 0
    lines = ["".join(map(str, row)) for row in grid] + ["".join(map(str, col)) for col in zip(*grid, strict=True)]
    for line in lines:
        run = 1
        for a, b in zip(line, line[1:] + "x", strict=True):
            if a == b:
                run += 1
            else:
                out += run - 2 if run >= 5 else 0
                run = 1
        out += 40 * sum(line.startswith(("10111010000", "00001011101"), i) for i in range(n - 10))
    for r in range(n - 1):
        for c in range(n - 1):
            out += 3 * (grid[r][c] == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1])
    dark = sum(map(sum, grid)) * 100 // (n * n)
    return out + 10 * (abs(dark - 50) // 5)


def encode(text: str) -> Grid:
    """The code for `text`: rows of 1 (dark) and 0, without the light edge around it."""
    version, words = _words(text)
    base, taken = _marks(version)
    n = len(base)
    bits = "".join(f"{w:08b}" for w in words)
    free, up, col = [], True, n - 1
    while col > 0:
        if col == 6:  # the dotted line has this column to itself
            col -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        free += [(r, c) for r in rows for c in (col, col - 1) if not taken[r][c]]
        up, col = not up, col - 2
    best: Grid = []
    least = -1
    for number, mask in enumerate(MASKS):
        grid = [row[:] for row in base]
        for i, (r, c) in enumerate(free):
            grid[r][c] = int(i < len(bits) and bits[i] == "1") ^ int(mask(r, c))
        _format(grid, number)
        ugly = _ugly(grid)
        if least < 0 or ugly < least:
            best, least = grid, ugly
    return best
