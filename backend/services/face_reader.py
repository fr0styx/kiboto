"""Reads faces with YuNet and SFace in a process of its own (ADR 0024), for face_yunet.py.

Run by face_yunet.YuNetSFace as `python -I face_reader.py <site> <detector> <recogniser>`, after
face_fetch checked every downloaded file: OpenCV and NumPy are imported from the verified wheels in
`<site>` (put first on this process's path) and never load into Kiboto's web process, whose own
path never holds the model's folder.

One JSON line in, one JSON line out, on stdin and the stdout this process was started with. That
stdout is kept for the answers alone: file descriptor 1 is pointed at stderr first, so whatever
OpenCV, NumPy or another native library prints never lands among them (answer_channel):
- first this process answers {"ready": true}, or {"error": "load", "detail": ...} and stops;
- then, for each {"image": <base64 of the index's small picture>}, it answers
  {"faces": [{"box": [left, top, width, height], "score": s, "vector": [128 numbers]}]} or
  {"error": "value" | "runtime", "detail": ...};
- it ends when its input ends.

- YuNet finds the faces in the index's small picture (at most 512 pixels on the long side) and
  gives each a box, five landmarks and a score;
- SFace aligns each face by its landmarks and gives a 128-number vector; two faces are the same
  person from a cosine similarity of about 0.363 (OpenCV's documented threshold for SFace).

This file imports nothing from Kiboto: it runs with `python -I`, outside the app.
"""

from __future__ import annotations

import base64
import binascii
import importlib
import json
import os
import sys
from typing import Any

MIN_SCORE = 0.8  # YuNet's own confidence below which a face is not kept
NMS = 0.3
TOP_K = 50
MAX_FACES = 20  # faces kept from one picture
MAX_LINE = 4 * 1024 * 1024  # a small picture in base64 is far less


def _clip(v: float) -> float:
    return min(1.0, max(0.0, v))


class Reader:
    """YuNet and SFace, loaded once; faces(image) for one small picture."""

    def __init__(self, detector: str, recogniser: str) -> None:
        self.cv2: Any = importlib.import_module("cv2")
        self.np: Any = importlib.import_module("numpy")
        cv2 = self.cv2
        if not hasattr(cv2, "FaceDetectorYN") or not hasattr(cv2, "FaceRecognizerSF"):
            raise RuntimeError("this OpenCV has no YuNet or SFace")
        threads = getattr(cv2, "setNumThreads", None)
        if callable(threads):  # half the cores at most: Samba and the web pages keep the rest (A11-PERF-7)
            threads(max(1, (os.cpu_count() or 2) // 2))
        self.detector = cv2.FaceDetectorYN.create(detector, "", (320, 320), MIN_SCORE, NMS, TOP_K)
        self.recogniser = cv2.FaceRecognizerSF.create(recogniser, "")

    def faces(self, image: bytes) -> list[dict[str, Any]]:
        cv2, np = self.cv2, self.np
        img = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("not a picture OpenCV can read")
        h, w = int(img.shape[0]), int(img.shape[1])
        if h < 8 or w < 8:
            return []
        try:
            return self._read(img, w, h)
        except cv2.error as e:
            raise RuntimeError(str(e)) from e

    def _read(self, img: Any, w: int, h: int) -> list[dict[str, Any]]:
        self.detector.setInputSize((w, h))
        _n, found = self.detector.detect(img)
        if found is None:
            return []
        out: list[dict[str, Any]] = []
        for row in list(found)[:MAX_FACES]:
            vec = self.recogniser.feature(self.recogniser.alignCrop(img, row)).flatten()
            x, y, fw, fh = (float(v) for v in row[:4])
            left, top = _clip(x / w), _clip(y / h)
            box = [left, top, _clip((x + fw) / w) - left, _clip((y + fh) / h) - top]
            out.append({"box": box, "score": float(row[-1]), "vector": [float(v) for v in vec]})
        return out


def answer(reader: Reader, line: str) -> dict[str, Any]:
    """The reply to one request line."""
    try:
        if len(line) > MAX_LINE:
            raise ValueError("the picture is too large")
        image = base64.b64decode(json.loads(line)["image"], validate=True)
        return {"faces": reader.faces(image)}
    except (ValueError, KeyError, TypeError, binascii.Error) as e:
        return {"error": "value", "detail": str(e)[:300]}
    except RuntimeError as e:
        return {"error": "runtime", "detail": str(e)[:300]}


def _say(out: Any, data: dict[str, Any]) -> None:
    out.write(json.dumps(data) + "\n")
    out.flush()


def answer_channel() -> Any:
    """The answers' own stream: a copy of the stdout this process was started with. Then file
    descriptor 1 (and so sys.stdout and any C library's printf) goes to stderr."""
    sys.stdout.flush()
    answers = os.dup(1)
    os.dup2(2, 1)
    return os.fdopen(answers, "w", encoding="utf-8")


def main(argv: list[str], stdin: Any = None, stdout: Any = None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or answer_channel()
    site, detector, recogniser = argv[1], argv[2], argv[3]
    if site:
        sys.path.insert(0, site)
    try:
        reader = Reader(detector, recogniser)
    except (ImportError, OSError, RuntimeError, AttributeError) as e:
        _say(stdout, {"error": "load", "detail": str(e)[:500]})
        return 2
    _say(stdout, {"ready": True})
    for line in stdin:
        if line.strip():
            _say(stdout, answer(reader, line))
    return 0


def gentle() -> None:
    """This process gives way to everything else on the NAS: the lowest processor priority."""
    try:
        os.nice(19)
    except OSError:
        sys.stderr.write("face reader: the priority stays as it was\n")


if __name__ == "__main__":
    gentle()
    sys.exit(main(sys.argv))
