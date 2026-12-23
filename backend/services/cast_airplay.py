"""AirPlay receivers (Apple TV and TVs with AirPlay): the HTTP video protocol.

Kiboto asks the receiver to fetch the film itself: POST /play with its address and where to
start, /rate to pause and play, /scrub to seek, GET /playback-info for where it is, /stop. The
receiver stops the film when the connection that sent /play closes, so a cast keeps its own
connection open and asks for /playback-info on it every few seconds. A photo of a slideshow goes
with PUT /photo (the picture itself in the request) on a connection kept the same way.

Receivers that ask to be paired (AirPlay 2 with "Require password" or HomeKit access control)
answer 401, 403 or 470, which is said as such: an administrator pairs such an Apple TV once, and
from then on its films go through cast_appletv.py (pyatv). AirPlay speakers without a screen take
sound over a different protocol (RAOP) and are not listed. The volume of a film sent this way is
the receiver's own.
"""

from __future__ import annotations

import http.client
import plistlib
import uuid
from typing import Any

PORT = 7000
TIMEOUT_S = 8.0
VIDEO_BIT = 0  # features bit 0: the receiver plays video by address
HLS_BIT = 4  # features bit 4: it plays HTTP Live Streaming
VIDEO_V2_BIT = 49  # features bit 49: AirPlay 2 video, which only a paired session (pyatv) sends
PAIRING = (401, 403, 470)


class AirPlayError(RuntimeError):
    """The receiver refused or did not answer; `pairing` when it asks to be paired first."""

    def __init__(self, message: str, pairing: bool = False):
        super().__init__(message)
        self.pairing = pairing


def _number(value: Any) -> float:
    """A number the receiver sent; AirPlayError for anything else (a plist string, a list)."""
    try:
        return float(value or 0.0)
    except (TypeError, ValueError) as e:
        raise AirPlayError("the receiver sent something unreadable") from e


def features(txt: dict[str, str]) -> int:
    """The receiver's features bit mask ("0x5A7FFFF7,0x1E": low word, then high word)."""
    raw = (txt.get("features") or "").split(",")
    try:
        low = int(raw[0], 16) if raw and raw[0] else 0
        high = int(raw[1], 16) if len(raw) > 1 and raw[1] else 0
    except ValueError:
        return 0
    return low | high << 32


def plays_video(txt: dict[str, str]) -> bool:
    return bool(features(txt) >> VIDEO_BIT & 1)


def plays_video_v2_only(txt: dict[str, str]) -> bool:
    """A TV that plays video over AirPlay 2 only (no bit 0): Kiboto reaches it once it is paired."""
    f = features(txt)
    return not f >> VIDEO_BIT & 1 and bool(f >> HLS_BIT & 1) and bool(f >> VIDEO_V2_BIT & 1)


def needs_password(txt: dict[str, str]) -> bool:
    return (txt.get("pw") or "").lower() in ("1", "true", "yes")


class Session:
    """One film on one receiver over one kept connection."""

    def __init__(self, ip: str, port: int = PORT, conn: Any = None):
        self.conn = conn or http.client.HTTPConnection(ip, port, timeout=TIMEOUT_S)
        self.session_id = str(uuid.uuid4()).upper()

    def _call(
        self, method: str, path: str, body: bytes | None = None, ctype: str = "", more: dict[str, str] | None = None
    ) -> tuple[int, bytes]:
        headers = {"User-Agent": "MediaControl/1.0", "X-Apple-Session-ID": self.session_id, **(more or {})}
        if ctype:
            headers["Content-Type"] = ctype
        try:
            self.conn.request(method, path, body=body, headers=headers)
            res = self.conn.getresponse()
            data = res.read(256 * 1024)
        except (OSError, http.client.HTTPException) as e:
            raise AirPlayError(f"the receiver did not answer: {e}") from e
        if res.status in PAIRING:
            raise AirPlayError("the receiver asks to be paired first", pairing=True)
        if res.status >= 300:
            raise AirPlayError(f"the receiver answered {res.status}")
        return res.status, data

    def play(self, url: str, start_fraction: float = 0.0) -> None:
        body = f"Content-Location: {url}\nStart-Position: {max(0.0, min(1.0, start_fraction)):.6f}\n"
        self._call("POST", "/play", body.encode("utf-8"), "text/parameters")

    def photo(self, jpeg: bytes) -> None:
        """Shows a picture (a photo slideshow): PUT /photo with the JPEG itself, faded in."""
        self._call("PUT", "/photo", jpeg, "image/jpeg", {"X-Apple-Transition": "Dissolve"})

    def command(self, action: str, value: float | None = None) -> None:
        if action == "play":
            self._call("POST", "/rate?value=1.000000")
        elif action == "pause":
            self._call("POST", "/rate?value=0.000000")
        elif action == "seek":
            self._call("POST", f"/scrub?position={max(0.0, float(value or 0)):.6f}")
        elif action == "stop":
            self._call("POST", "/stop")
        else:
            raise AirPlayError(f"unknown action {action}")

    def status(self) -> dict[str, Any]:
        _st, data = self._call("GET", "/playback-info")
        try:
            info = plistlib.loads(data) if data else {}
        except (plistlib.InvalidFileException, ValueError) as e:
            raise AirPlayError("the receiver sent something unreadable") from e
        info = info if isinstance(info, dict) else {}
        rate = _number(info.get("rate"))
        if not info.get("readyToPlay", True) or "duration" not in info:
            state = "buffering"
        else:
            state = "playing" if rate > 0 else "paused"
        return {
            "state": state,
            "position": _number(info.get("position")),
            "duration": _number(info.get("duration")) or None,
        }

    def close(self) -> None:
        self.conn.close()
