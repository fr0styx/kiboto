"""THE FACE MODEL INTERFACE for the Photos app's people grouping (photo_faces.py).

Kiboto's image carries no face model. When an administrator turns People on and agrees, face_fetch.py
downloads YuNet and SFace with OpenCV (fixed addresses, fixed SHA-256 pins) and face_yunet.py
implements `FaceModel` with them; the worker that reads faces loads it and calls `register()`. Until
then `current()` answers None and the Photos app says the face model is not here yet. Everything
around the model (which photos are read, kids left out, grouping, names, forgetting) is built and
tested against this interface.

What a model must do, all on the NAS (no picture ever leaves it):
- `faces(image)`: find the faces in one small picture (the index's stored thumbnail, WebP or JPEG
  bytes, at most 224 pixels on the long side, so no drive is woken) and give each a box (left,
  top, width, height as fractions of the picture), a confidence 0..1 and a vector that is close
  for the same person and far for different people;
- `threshold`: the cosine similarity from which two vectors count as the same person;
- `name`: a short id; vectors of different models are never mixed (a new model starts over).

The downloaded model: OpenCV's YuNet face detector (MIT, about 230 kB) with the SFace recogniser
(Apache-2.0, about 37 MB, 128-number vectors, same person from a cosine of about 0.363), run with
opencv-python-headless (Apache-2.0) and NumPy (BSD-3-Clause) wheels for Linux on x86-64 or ARM64.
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


class ReaderGone(RuntimeError):
    """The model's reader stopped (it did not answer in time, crashed or was ended for memory): no
    picture can be read until the model is loaded again, so the photos not read yet stay to be
    read. `stored` is how many photos of the batch were kept before it stopped."""

    stored = 0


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
    """The face model on this NAS, or None until one was registered."""
    with _LOCK:
        return _MODEL
