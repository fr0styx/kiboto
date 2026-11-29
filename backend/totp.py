"""
Kiboto - RFC 6238 TOTP (Time-Based One-Time Password) & Emergency Recovery Codes.

Zero-dependency standard library implementation:
- RFC 6238 (TOTP) / RFC 4226 (HOTP)
- Base32 secret generation and validation
- Dynamic truncation with HMAC-SHA1
- Anti-replay cache with rolling timestep expiration
- Cryptographically secure single-use recovery codes
- Compact pure-Python QR code generator generating standalone SVG data URIs
"""

import base64
import hashlib
import hmac
import os
import secrets
import struct
import threading
import time
import urllib.parse
from typing import Optional

from backend import legacy_names
from backend.config import logger

# Anti-replay cache: (user_id_or_secret, timestep) -> expiration_timestamp
_REPLAY_CACHE: dict[tuple[str, int], float] = {}
_REPLAY_LOCK = threading.RLock()


def generate_totp_secret(length: int = 32) -> str:
    """Generate a cryptographically secure 160-bit (32 character) Base32 secret string."""
    random_bytes = secrets.token_bytes(20)
    return base64.b32encode(random_bytes).decode("ascii").rstrip("=")


def _clean_base32(secret: str) -> bytes:
    """Normalize and decode a Base32 string, handling padding gracefully."""
    cleaned = secret.strip().replace(" ", "").upper()
    missing_padding = len(cleaned) % 8
    if missing_padding:
        cleaned += "=" * (8 - missing_padding)
    return base64.b32decode(cleaned, casefold=True)


def generate_totp_code(
    secret: str,
    for_time: float | None = None,
    digits: int = 6,
    interval: int = 30,
) -> str:
    """Generate RFC 6238 TOTP code for a given timestamp."""
    key = _clean_base32(secret)
    t = time.time() if for_time is None else float(for_time)
    counter = int(t // interval)
    msg = struct.pack(">Q", counter)
    h = hmac.new(key, msg, hashlib.sha1).digest()
    offset = h[-1] & 0x0F
    code_int = (struct.unpack(">I", h[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return f"{code_int:0{digits}d}"


def verify_totp_code(
    secret: str,
    candidate_code: str,
    digits: int = 6,
    interval: int = 30,
    window: int = 1,
    user_id: str | None = None,
) -> bool:
    """
    Verify candidate TOTP code with clock-drift window (+/- 1 timestep) and anti-replay protection.
    """
    if not secret or not candidate_code:
        return False

    candidate = candidate_code.strip().replace(" ", "").replace("-", "")
    if len(candidate) != digits or not candidate.isdigit():
        return False

    now = time.time()
    current_counter = int(now // interval)

    # Clean expired replay entries
    with _REPLAY_LOCK:
        expired = [k for k, exp in _REPLAY_CACHE.items() if exp < now]
        for k in expired:
            _REPLAY_CACHE.pop(k, None)

    for offset in range(-window, window + 1):
        step = current_counter + offset
        try:
            expected = generate_totp_code(secret, for_time=step * interval, digits=digits, interval=interval)
        except Exception as e:
            logger.warning(f"[TOTP] Generation failed: {e}")
            return False

        if hmac.compare_digest(candidate, expected):
            # Check anti-replay
            cache_key = (user_id or secret, step)
            with _REPLAY_LOCK:
                if cache_key in _REPLAY_CACHE:
                    logger.warning("[TOTP] Replay attempt detected for step %s", step)
                    return False
                # Store until the window has elapsed
                _REPLAY_CACHE[cache_key] = now + ((window + 2) * interval)
            return True

    return False


def generate_recovery_codes(count: int = 8) -> list[str]:
    """Generate human-readable, high-entropy emergency recovery codes in 'xxxx-xxxx' format."""
    alphabet = "23456789abcdefghjkmnpqrstuvwxyz"  # Base32 crockford (no ambiguous chars 0, 1, i, l, o)
    codes = []
    for _ in range(count):
        part1 = "".join(secrets.choice(alphabet) for _ in range(4))
        part2 = "".join(secrets.choice(alphabet) for _ in range(4))
        codes.append(f"{part1}-{part2}")
    return codes


def normalize_recovery_code(code: str) -> str:
    """Normalize recovery code by stripping dashes and whitespace and converting to lowercase."""
    return code.strip().replace("-", "").replace(" ", "").lower()


def _recovery_material(code: str, start: str = "kiboto:recovery:") -> str:
    return f"{start}{normalize_recovery_code(code)}"


def hash_recovery_code(code: str) -> str:
    """A recovery code hashed like a password (Argon2id): a code has about 40 bits, which a fast
    hash would give up in minutes to anyone holding the user database (CodeQL weak hashing)."""
    from backend.passwords import hash_password

    return hash_password(_recovery_material(code))


def _legacy_recovery_hash(code: str) -> str:
    """How codes made before were stored (SHA-256); still accepted, and replaced when used."""
    return hashlib.sha256(_recovery_material(code, legacy_names.OLD_RECOVERY_START).encode()).hexdigest()


def _recovery_matches(stored: str, code: str) -> bool:
    """A code made now, or one made before the rebrand (whose hash holds the words of then: a hash
    can't be made again without the code, so those stay accepted until used or made anew)."""
    from backend.passwords import verify_password

    if len(stored) == 64 and all(ch in "0123456789abcdef" for ch in stored):
        return hmac.compare_digest(stored, _legacy_recovery_hash(code))
    return verify_password(_recovery_material(code), stored) or verify_password(
        _recovery_material(code, legacy_names.OLD_RECOVERY_START), stored
    )


def verify_and_consume_recovery_code(
    stored_hashes: list[str],
    candidate_code: str,
) -> tuple[bool, list[str]]:
    """
    Verify candidate against a list of stored recovery code hashes.
    If valid, returns (True, updated_hashes) with the consumed code removed.
    """
    if not candidate_code or not stored_hashes:
        return False, stored_hashes

    matched_idx = None
    for idx, stored in enumerate(stored_hashes):
        if _recovery_matches(str(stored), candidate_code):
            matched_idx = idx
            break

    if matched_idx is not None:
        updated = list(stored_hashes)
        updated.pop(matched_idx)
        return True, updated

    return False, stored_hashes


def get_otpauth_uri(username: str, secret: str, issuer: str = "Kiboto") -> str:
    """Generate standardized RFC 6238 key URI for authenticator applications.
    Uses clean minimal format (omitting default algorithm/digits/period) to fit compact QR matrix.
    """
    encoded_issuer = urllib.parse.quote(issuer.strip() or "Kiboto")
    encoded_user = urllib.parse.quote(username.strip())
    clean_secret = secret.strip().replace(" ", "").upper()
    return f"otpauth://totp/{encoded_user}?secret={clean_secret}&issuer={encoded_issuer}"


# ==============================================================================
# Pure-Python Standalone SVG QR Code Generator (Zero-Dependency)
# ==============================================================================


def _reed_solomon_compute_remainder(data: list[int], num_ec: int) -> list[int]:
    """Compute Reed-Solomon error correction codewords using standard Galois Field GF(256)."""
    # GF(256) log and exp tables with primitive polynomial 0x11D (285)
    exp_table = [0] * 512
    log_table = [0] * 256
    x = 1
    for i in range(255):
        exp_table[i] = x
        exp_table[i + 255] = x
        log_table[x] = i
        x = (x << 1) ^ (0x11D if (x & 0x80) else 0)

    # Generate generator polynomial
    gen = [1]
    for i in range(num_ec):
        root = exp_table[i]
        new_gen = [0] * (len(gen) + 1)
        for j, c in enumerate(gen):
            new_gen[j] ^= c
            new_gen[j + 1] ^= exp_table[(log_table[c] + log_table[root]) % 255] if c and root else 0
        gen = new_gen

    # Division
    remainder = [0] * num_ec
    for b in data:
        factor = b ^ remainder[0]
        remainder = remainder[1:] + [0]
        if factor != 0:
            log_factor = log_table[factor]
            for j in range(num_ec):
                remainder[j] ^= exp_table[(log_factor + log_table[gen[j + 1]]) % 255]
    return remainder


def _qr_init_matrix(width: int) -> tuple[list[list[bool]], list[list[bool]]]:
    """Initializes a Version-4 QR matrix with finder, alignment, timing, and reserved zones."""
    modules = [[False] * width for _ in range(width)]
    reserved = [[False] * width for _ in range(width)]

    def set_finder(r0: int, c0: int) -> None:
        for r in range(7):
            for c in range(7):
                modules[r0 + r][c0 + c] = r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4)
                reserved[r0 + r][c0 + c] = True
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= r0 + r < width and 0 <= c0 + c < width and not reserved[r0 + r][c0 + c]:
                    reserved[r0 + r][c0 + c] = True

    set_finder(0, 0)
    set_finder(0, width - 7)
    set_finder(width - 7, 0)

    for r in range(22, 27):
        for c in range(22, 27):
            modules[r][c] = r in (22, 26) or c in (22, 26) or (r == 24 and c == 24)
            reserved[r][c] = True

    for i in range(8, width - 8):
        modules[6][i] = i % 2 == 0
        reserved[6][i] = True
        modules[i][6] = i % 2 == 0
        reserved[i][6] = True

    modules[4 * 4 + 9][8] = True
    reserved[4 * 4 + 9][8] = True

    for i in range(9):
        reserved[8][i] = True
        reserved[i][8] = True
        reserved[8][width - 1 - i] = True
        reserved[width - 1 - i][8] = True
    return modules, reserved


def _qr_encode_interleaved_bits(data_bytes: bytes) -> list[int]:
    """Encodes payload bytes into interleaved Version 4-M data + Reed-Solomon EC bits."""
    bit_stream = [0, 1, 0, 0]
    for bit_idx in range(7, -1, -1):
        bit_stream.append((len(data_bytes) >> bit_idx) & 1)
    for b in data_bytes:
        for bit_idx in range(7, -1, -1):
            bit_stream.append((b >> bit_idx) & 1)

    bit_stream.extend([0] * min(4, 512 - len(bit_stream)))
    while len(bit_stream) % 8 != 0:
        bit_stream.append(0)

    codewords: list[int] = []
    for i in range(0, len(bit_stream), 8):
        byte_val = 0
        for b in bit_stream[i : i + 8]:
            byte_val = (byte_val << 1) | b
        codewords.append(byte_val)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < 64:
        codewords.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    b1, b2 = codewords[:32], codewords[32:64]
    ec1 = _reed_solomon_compute_remainder(b1, 18)
    ec2 = _reed_solomon_compute_remainder(b2, 18)

    interleaved: list[int] = []
    for i in range(32):
        interleaved.append(b1[i])
        interleaved.append(b2[i])
    for i in range(18):
        interleaved.append(ec1[i])
        interleaved.append(ec2[i])

    final_bits: list[int] = []
    for byte in interleaved:
        for bit_idx in range(7, -1, -1):
            final_bits.append((byte >> bit_idx) & 1)
    return final_bits


def _qr_fill_and_format_matrix(
    modules: list[list[bool]], reserved: list[list[bool]], final_bits: list[int], width: int
) -> None:
    """Places masked data bits in 2-column zig-zag order and writes BCH format information."""
    bit_ptr = 0
    right = width - 1
    upward = True
    while right > 0:
        if right == 6:
            right -= 1
        cols = (right, right - 1)
        rows = range(width - 1, -1, -1) if upward else range(width)
        for r in rows:
            for c in cols:
                if not reserved[r][c]:
                    b = final_bits[bit_ptr] if bit_ptr < len(final_bits) else 0
                    if (r + c) % 2 == 0:
                        b ^= 1
                    modules[r][c] = bool(b)
                    bit_ptr += 1
        upward = not upward
        right -= 2

    format_bits = 0x5412
    coords_tl = [
        (8, 0),
        (8, 1),
        (8, 2),
        (8, 3),
        (8, 4),
        (8, 5),
        (8, 7),
        (8, 8),
        (7, 8),
        (5, 8),
        (4, 8),
        (3, 8),
        (2, 8),
        (1, 8),
        (0, 8),
    ]
    coords_split = [
        (8, width - 1),
        (8, width - 2),
        (8, width - 3),
        (8, width - 4),
        (8, width - 5),
        (8, width - 6),
        (8, width - 7),
        (8, width - 8),
        (width - 7, 8),
        (width - 6, 8),
        (width - 5, 8),
        (width - 4, 8),
        (width - 3, 8),
        (width - 2, 8),
        (width - 1, 8),
    ]
    for bit_idx, (r, c) in enumerate(coords_tl):
        modules[r][c] = bool((format_bits >> bit_idx) & 1)
    for bit_idx, (r, c) in enumerate(coords_split):
        modules[r][c] = bool((format_bits >> bit_idx) & 1)


def _qr_render_svg(modules: list[list[bool]], width: int, size: int) -> str:
    """Renders a QR boolean matrix into a compact standalone SVG path string."""
    box_size = 8
    border = 4
    total_size = (width + (border * 2)) * box_size
    path_d = [
        f"M{(c + border) * box_size},{(r + border) * box_size}h{box_size}v{box_size}h-{box_size}z"
        for r in range(width)
        for c in range(width)
        if modules[r][c]
    ]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_size} {total_size}" '
        f'width="{size}" height="{size}" style="border-radius:12px;background:#ffffff;padding:8px;box-sizing:border-box;">'
        f'<path d="{" ".join(path_d)}" fill="#0f172a" />'
        f"</svg>"
    )


def generate_qr_svg(text: str, size: int = 240) -> str:
    """
    Generate a clean, standalone, responsive SVG string for a QR code.
    Encodes text into a standard QR Code matrix (Version 4, Medium EC) with zero external dependencies.
    """
    data_bytes = text.encode("utf-8")
    if len(data_bytes) > 62:
        if "otpauth://" in text and "&issuer=" in text:
            data_bytes = text.split("&issuer=")[0].encode("utf-8")[:62]
        else:
            data_bytes = data_bytes[:62]

    width = 33
    modules, reserved = _qr_init_matrix(width)
    final_bits = _qr_encode_interleaved_bits(data_bytes)
    _qr_fill_and_format_matrix(modules, reserved, final_bits, width)
    return _qr_render_svg(modules, width, size)
