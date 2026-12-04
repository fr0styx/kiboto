"""The YuNet + SFace face model for People in photos (face_model.FaceModel), web side.

Made only by face_fetch.load(), in the worker that reads faces, after every downloaded file was
checked. The model itself runs in a process of its own (face_reader.py, `python -I`), which takes
OpenCV and NumPy from the verified wheels in `<DATA_DIR>/models/faces/site`: neither ever loads
into Kiboto's web process, and that folder never joins the web process's `sys.path`, so no other
`import numpy` in it can pick the downloaded copy.

The worker sends each small picture to that process and gets the faces back as JSON, one line
each, on the process's own answer channel (its first stdout, which native libraries' output never
reaches; see face_reader.py); a line that is not one answer stops the process (ReaderGone), so a
later picture can never get an earlier one's faces. When the worker has read everything, it closes the model and the process ends. A process that does not
answer in time is stopped (ReaderGone): the worker loads it again and the photos not read yet
stay to be read; only a picture that stops it twice counts as unreadable (photo_faces).
"""

from __future__ import annotations

import base64
import json
import os
import queue
import subprocess
import sys
import threading
from typing import Any

from backend.ignored_errors import ignored
from backend.services.face_model import Face, ReaderGone

NAME = "yunet-2023mar-sface-2021dec"
THRESHOLD = 0.363
READER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "face_reader.py")
START_SECS = 120.0  # loading OpenCV and SFace (37 MB) on a slow machine
READ_SECS = 60.0  # one small picture
_END = object()


class YuNetSFace:
    name = NAME
    threshold = THRESHOLD

    def __init__(self, detector: str, recogniser: str, site: str = "") -> None:
        self._lock = threading.Lock()  # one picture at a time through the pipe
        self._lines: queue.Queue[Any] = queue.Queue()
        self._err: list[str] = []
        self._proc = subprocess.Popen(
            [sys.executable, "-I", READER, site, detector, recogniser],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=os.path.dirname(detector) or None,
        )
        threading.Thread(target=self._pump, name="face-reader-out", daemon=True).start()
        threading.Thread(target=self._drain, name="face-reader-err", daemon=True).start()
        first = self._next(START_SECS)
        if not first.get("ready"):
            self.close()
            raise RuntimeError(str(first.get("detail") or self._why()))

    def _pump(self) -> None:
        out = self._proc.stdout
        try:
            for line in out if out is not None else []:
                self._lines.put(line)
        except (OSError, ValueError):
            ignored("backend.services.face_yunet.pump")  # the pipe closed with the process
        self._lines.put(_END)

    def _drain(self) -> None:
        err = self._proc.stderr
        try:
            for line in err if err is not None else []:
                self._err = [*self._err[-20:], line.rstrip()]
        except (OSError, ValueError):
            ignored("backend.services.face_yunet.drain")  # the pipe closed with the process

    def _why(self) -> str:
        return "; ".join(x for x in self._err[-3:] if x) or "the face reader stopped"

    def _next(self, timeout: float) -> dict[str, Any]:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            self._proc.kill()  # stuck: stopped at once, the next run starts a new one
            self.close()
            raise ReaderGone("the face reader did not answer in time") from None
        if line is _END:
            raise ReaderGone(self._why())
        try:
            data = json.loads(line)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            # out of step: the answer this line stood for (or the rest of it) may still come, and
            # would be read as the next picture's faces. The reader is stopped and loaded again.
            self._proc.kill()
            self.close()
            raise ReaderGone("the face reader answered something else")
        return data

    def faces(self, image: bytes) -> list[Face]:
        request = json.dumps({"image": base64.b64encode(bytes(image)).decode("ascii")}) + "\n"
        with self._lock:
            stdin = self._proc.stdin
            if stdin is None or self._proc.poll() is not None:
                raise ReaderGone(self._why())
            try:
                stdin.write(request)
                stdin.flush()
            except (OSError, ValueError) as e:
                raise ReaderGone(f"the face reader stopped: {e}") from e
            reply = self._next(READ_SECS)
        if reply.get("error") == "value":
            raise ValueError(str(reply.get("detail") or "not a picture"))
        if "faces" not in reply:
            raise RuntimeError(str(reply.get("detail") or "the face reader could not read it"))
        return [_face(f) for f in reply["faces"] if isinstance(f, dict)]

    def close(self) -> None:
        """Ends the reader process (its input closes; stopped if it does not end at once)."""
        proc = self._proc
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except (OSError, ValueError):
            ignored("backend.services.face_yunet.close")  # already closed
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    def alive(self) -> bool:
        return self._proc.poll() is None


def _face(raw: dict[str, Any]) -> Face:
    box = [float(v) for v in raw.get("box") or []][:4]
    if len(box) != 4:
        raise RuntimeError("the face reader gave a face without its box")
    return Face(
        box=(box[0], box[1], box[2], box[3]),
        score=float(raw.get("score") or 0.0),
        vector=[float(v) for v in raw.get("vector") or []],
    )
