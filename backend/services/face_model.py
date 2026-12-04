"""THE FACE MODEL INTERFACE for the Photos app's people grouping (photo_faces.py).

Kiboto ships NO face model today, so people grouping stays unavailable even when an administrator
turns it on: `current()` answers None and the Photos app says a face model is missing. Everything
around the model (which photos are read, kids left out, grouping, names, forgetting) is built and
tested against this interface, so adding a model is one module that implements `FaceModel` and
calls `register()` at import.

What a model must do, all on the NAS (no picture ever leaves it):
- `faces(image)`: find the faces in one small picture (the index's stored thumbnail, WebP or JPEG
  bytes, at most 224 pixels on the long side, so no drive is woken) and give each a box (left,
  top, width, height as fractions of the picture), a confidence 0..1 and a vector that is close
  for the same person and far for different people;
- `threshold`: the cosine similarity from which two vectors count as the same person;
- `name`: a short id; vectors of different models are never mixed (a new model starts over).

Suggested model (not included; its files and library are not in the image): OpenCV's YuNet face
detector (MIT, about 230 kB) with the SFace recogniser (Apache-2.0, about 37 MB, 128-number
vectors, same person from a cosine of about 0.36), run with opencv-python-headless (Apache-2.0,
about 50 MB wheel for linux amd64/arm64).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class Face:
    box: tuple[float, float, float, float]  # left, top, width, height: fractions of the picture
    score: float
    vector: list[float] = field(repr=False)


@runtime_checkable
class FaceModel(Protocol):
    name: str
    threshold: float

    def faces(self, image: bytes) -> list[Face]: ...


_LOCK = threading.Lock()
_MODEL: FaceModel | None = None


def register(model: FaceModel | None) -> None:
    """Makes `model` the one people grouping uses (None takes it away again)."""
    global _MODEL
    if model is not None and not isinstance(model, FaceModel):
        raise TypeError("a face model needs name, threshold and faces(image)")
    with _LOCK:
        _MODEL = model


def current() -> FaceModel | None:
    """The face model on this NAS, or None (today: always None unless one was registered)."""
    with _LOCK:
        return _MODEL
