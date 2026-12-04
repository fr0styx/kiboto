"""The YuNet + SFace face model for People in photos (face_model.FaceModel).

Loaded only by face_fetch.load(), in the worker that reads faces, after every downloaded file was
checked; OpenCV and NumPy come from the verified wheels in `<DATA_DIR>/models/faces/site`, so
importing this module needs neither (they are imported when the model is made).

- YuNet finds the faces in the index's small picture (at most 224 pixels on the long side) and
  gives each a box, five landmarks and a score;
- SFace aligns each face by its landmarks and gives a 128-number vector; two faces are the same
  person from a cosine similarity of about 0.363 (OpenCV's documented threshold for SFace).
"""

from __future__ import annotations

import importlib
import threading
from typing import Any

from backend.services.face_model import Face

NAME = "yunet-2023mar-sface-2021dec"
THRESHOLD = 0.363
MIN_SCORE = 0.8  # YuNet's own confidence below which a face is not kept
NMS = 0.3
TOP_K = 50
MAX_FACES = 20  # faces kept from one picture


def _clip(v: float) -> float:
    return min(1.0, max(0.0, v))


class YuNetSFace:
    name = NAME
    threshold = THRESHOLD

    def __init__(self, detector: str, recogniser: str) -> None:
        self._cv2: Any = importlib.import_module("cv2")
        self._np: Any = importlib.import_module("numpy")
        cv2 = self._cv2
        if not hasattr(cv2, "FaceDetectorYN") or not hasattr(cv2, "FaceRecognizerSF"):
            raise RuntimeError("this OpenCV has no YuNet or SFace")
        self._detector = cv2.FaceDetectorYN.create(detector, "", (320, 320), MIN_SCORE, NMS, TOP_K)
        self._recogniser = cv2.FaceRecognizerSF.create(recogniser, "")
        self._lock = threading.Lock()  # one OpenCV network is not safe to use from two threads at once

    def faces(self, image: bytes) -> list[Face]:
        cv2, np = self._cv2, self._np
        img = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("not a picture OpenCV can read")
        h, w = int(img.shape[0]), int(img.shape[1])
        if h < 8 or w < 8:
            return []
        try:
            with self._lock:
                return self._read(img, w, h)
        except cv2.error as e:
            raise RuntimeError(str(e)) from e

    def _read(self, img: Any, w: int, h: int) -> list[Face]:
        self._detector.setInputSize((w, h))
        _n, found = self._detector.detect(img)
        if found is None:
            return []
        out: list[Face] = []
        for row in list(found)[:MAX_FACES]:
            vec = self._recogniser.feature(self._recogniser.alignCrop(img, row)).flatten()
            x, y, fw, fh = (float(v) for v in row[:4])
            left, top = _clip(x / w), _clip(y / h)
            box = (left, top, _clip((x + fw) / w) - left, _clip((y + fh) / h) - top)
            out.append(Face(box=box, score=float(row[-1]), vector=[float(v) for v in vec]))
        return out
